"""Bundle ingestion.

A DPR is not one document, it is a bundle of documents that must agree with each
other. This module loads the bundle, gives every page a stable id, and exposes
the two things the rules need:

  * ``page.text``            page text
  * ``page.tables``          detected tables, each row keeping its bbox

Bounding boxes matter: they are what lets the reviewer click an observation and
land on the exact cell in the PDF.

Indexing 650 pages takes a few seconds, so the result is cached to disk and
invalidated when a file's size/mtime changes.
"""

from __future__ import annotations

import os
import json
import hashlib
import pickle
from dataclasses import dataclass, field
from typing import Optional, Iterable

import pymupdf

CACHE_VERSION = 3


# --------------------------------------------------------------------------
# Data classes
# --------------------------------------------------------------------------

@dataclass
class Table:
    page: int
    index: int
    bbox: tuple
    rows: list[list[str]]
    label: str = ""

    @property
    def header(self) -> list[str]:
        return self.rows[0] if self.rows else []

    def clean_rows(self) -> list[list[str]]:
        """Rows with empty trailing columns dropped and whitespace collapsed."""
        out = []
        for r in self.rows:
            cells = [" ".join((c or "").split()) for c in r]
            while cells and not cells[-1]:
                cells.pop()
            out.append(cells)
        return out

    def to_dict(self):
        return {"page": self.page, "index": self.index,
                "bbox": list(self.bbox), "rows": self.rows, "label": self.label}


@dataclass
class Page:
    number: int
    text: str = ""
    blocks: list = field(default_factory=list)
    tables: list = field(default_factory=list)


@dataclass
class Document:
    doc_id: str
    name: str
    path: str
    kind: str = "text"          # text | drawing | spreadsheet
    page_count: int = 0
    pages: dict = field(default_factory=dict)
    _full_text: Optional[str] = None

    def page(self, n: int) -> Optional[Page]:
        return self.pages.get(n)

    @property
    def full_text(self) -> str:
        if self._full_text is None:
            self._full_text = "\n".join(
                self.pages[i].text for i in sorted(self.pages)
            )
        return self._full_text

    def all_tables(self) -> list[Table]:
        out = []
        for i in sorted(self.pages):
            out.extend(self.pages[i].tables)
        return out

    def find(self, pattern, flags=0) -> list[tuple[int, str]]:
        """Return (page_number, line) for every line matching ``pattern``."""
        import re
        rx = re.compile(pattern, flags)
        hits = []
        for i in sorted(self.pages):
            for line in self.pages[i].text.split("\n"):
                if rx.search(line):
                    hits.append((i, line.strip()))
        return hits


class DocumentSet:
    def __init__(self, root: str, docs: list[Document]):
        self.root = root
        self.docs = docs

    def __iter__(self):
        return iter(self.docs)

    def __len__(self):
        return len(self.docs)

    def by_name(self, needle: str) -> Optional[Document]:
        needle = needle.lower()
        for d in self.docs:
            if needle in d.name.lower():
                return d
        return None

    def require(self, needle: str) -> Document:
        d = self.by_name(needle)
        if d is None:
            raise KeyError(f"document containing {needle!r} not found in bundle")
        return d

    def text_docs(self) -> list[Document]:
        return [d for d in self.docs if d.kind == "text"]

    @property
    def total_pages(self) -> int:
        return sum(d.page_count for d in self.docs)

    def summary(self) -> list[dict]:
        return [
            {"doc_id": d.doc_id, "name": d.name, "pages": d.page_count,
             "kind": d.kind, "size_mb": round(os.path.getsize(d.path) / 1e6, 2)}
            for d in self.docs
        ]


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------

DRAWING_HINTS = ("plan & profile", "plan and profile", "furniture drawing", "gad")


def _kind_for(name: str) -> str:
    low = name.lower()
    if any(h in low for h in DRAWING_HINTS):
        return "drawing"
    return "text"


def _doc_id(name: str) -> str:
    slug = "".join(c.lower() if c.isalnum() else "-" for c in name)
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-")[:60]


def _cache_path(root: str) -> str:
    sig = []
    for dirpath, _, files in os.walk(root):
        for f in sorted(files):
            if f.lower().endswith(".pdf"):
                p = os.path.join(dirpath, f)
                sig.append(f"{p}:{os.path.getsize(p)}:{int(os.path.getmtime(p))}")
    h = hashlib.sha256(("\n".join(sorted(sig)) + str(CACHE_VERSION)).encode()).hexdigest()[:16]
    return os.path.join(root, f".nirikshak-cache-{h}.pkl")


def load_bundle(root: str, *, use_cache: bool = True,
                table_docs: Iterable[str] = ("schedule", "tcs schedule"),
                max_table_pages: int = 400) -> DocumentSet:
    """Load every PDF under ``root`` into a DocumentSet.

    ``table_docs`` selects which documents get table extraction (table detection
    is the expensive step and is pointless on drawing sheets).
    """
    cache = _cache_path(root)
    if use_cache and os.path.exists(cache):
        try:
            with open(cache, "rb") as f:
                data = pickle.load(f)
            docs = [Document(**d) for d in data["docs"]]
            return DocumentSet(root, docs)
        except Exception:
            pass  # stale/incompatible cache -> rebuild

    pdfs = []
    for dirpath, _, files in os.walk(root):
        for f in sorted(files):
            if f.lower().endswith(".pdf"):
                pdfs.append(os.path.join(dirpath, f))

    want_tables = [t.lower() for t in table_docs]
    docs: list[Document] = []

    for path in pdfs:
        name = os.path.basename(path)
        kind = _kind_for(name)
        doc = Document(doc_id=_doc_id(name), name=name, path=path, kind=kind)
        try:
            pdf = pymupdf.open(path)
        except Exception:
            doc.kind = "unreadable"
            docs.append(doc)
            continue

        doc.page_count = pdf.page_count
        do_tables = any(w in name.lower() for w in want_tables)
        budget = max_table_pages

        for i in range(pdf.page_count):
            page = pdf[i]
            txt = page.get_text("text") or ""
            blocks = []
            if kind == "text":
                for b in page.get_text("blocks"):
                    # b = (x0, y0, x1, y1, text, block_no, block_type)
                    blocks.append({
                        "bbox": [round(b[0], 1), round(b[1], 1), round(b[2], 1), round(b[3], 1)],
                        "text": " ".join((b[4] or "").split()),
                    })
            tables = []
            if do_tables and budget > 0 and len(txt.strip()) > 40:
                try:
                    found = page.find_tables()
                    for ti, t in enumerate(found.tables):
                        rows = [[("" if c is None else str(c)) for c in r] for r in t.extract()]
                        if len(rows) >= 2:
                            tables.append(Table(page=i + 1, index=ti,
                                                bbox=tuple(round(v, 1) for v in t.bbox),
                                                rows=rows))
                            budget -= 1
                except Exception:
                    pass
            doc.pages[i + 1] = Page(number=i + 1, text=txt, blocks=blocks, tables=tables)

        pdf.close()
        docs.append(doc)

    ds = DocumentSet(root, docs)
    if use_cache:
        try:
            with open(cache, "wb") as f:
                pickle.dump({"docs": [d.__dict__ for d in docs]}, f)
        except Exception:
            pass
    return ds


def attach_spreadsheets(ds: DocumentSet, root: str) -> dict:
    """Read every .xlsx in the bundle into {sheet_name: rows}."""
    import openpyxl
    out = {}
    for dirpath, _, files in os.walk(root):
        for f in sorted(files):
            if not f.lower().endswith((".xlsx", ".xlsm")):
                continue
            path = os.path.join(dirpath, f)
            try:
                wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
            except Exception:
                continue
            for sn in wb.sheetnames:
                ws = wb[sn]
                rows = []
                for row in ws.iter_rows(values_only=True):
                    rows.append(["" if v is None else v for v in row])
                out[f"{f}::{sn}"] = rows
            wb.close()
    return out
