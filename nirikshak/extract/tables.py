"""Table classification and row extraction.

PyMuPDF gives us cell grids but not semantics. These helpers add the minimum
semantics the rules need:

  * which *kind* of table this is (from its header vocabulary)
  * which rows are data rows (not merged header fragments, not "Nil")

Data-row detection is deliberately structural rather than positional: a data row
has a serial number in the first populated cell and a parseable chainage shortly
after it. That survives the seven-row merged headers used throughout
Schedule-B.
"""

from __future__ import annotations

import re
from typing import Optional

from ..ingest.chainage import parse_chainage


def _clean(cell) -> str:
    return " ".join(str(cell or "").split())


def is_int(s: str) -> bool:
    s = s.strip().rstrip(".")
    return s.isdigit() and len(s) <= 3


def header_text(table, n_rows: int = 8) -> str:
    rows = table.clean_rows()[:n_rows]
    return " ".join(" ".join(r) for r in rows).lower()


# Vocabulary used to classify a table by its header.
CLASSIFIERS = [
    ("underpass", ("vertical", "clearance"), ("roadway", "clear span")),
    ("flyover", ("deck slab",), ("span arrangement",)),
    ("culvert", ("culvert type",), ()),
    ("bridge", ("type of structure",), ("span",)),
    ("range", ("from", "to"), ("length",)),
    ("cost", ("sub estimate",), ()),
]


def classify(table) -> str:
    h = header_text(table)
    if "culvert type" in h:
        return "culvert"
    if "deck slab" in h and "span" in h:
        return "flyover"
    if "vertical" in h and "clearance" in h:
        return "underpass"
    if "type of structure" in h:
        return "bridge"
    if "from" in h and "to" in h and "length" in h:
        return "range"
    if "chainage" in h and ("tcs" in h or "description" in h):
        return "range"
    if "sub estimate" in h:
        return "cost"
    return "other"


def _chainages_in_row(cells: list[str]) -> list[int]:
    out = []
    for c in cells:
        v = parse_chainage(c)
        if v is not None:
            out.append(v)
    return out


def structure_rows(table) -> list[dict]:
    """Rows of a structure inventory: Sr, chainage, then free cells.

    Returns dicts with ``sr``, ``chainage``, ``cells`` and ``row_index``.
    """
    out = []
    for ri, row in enumerate(table.clean_rows()):
        if len(row) < 3:
            continue
        if not is_int(row[0]):
            continue
        ch = None
        ch_col = None
        for ci in range(1, min(4, len(row))):
            v = parse_chainage(row[ci])
            if v is not None:
                ch, ch_col = v, ci
                break
        if ch is None:
            continue
        out.append({
            "sr": int(row[0].rstrip(".")),
            "chainage": ch,
            "chainage_col": ch_col,
            "cells": row,
            "row_index": ri,
        })
    return out


def range_rows(table) -> list[dict]:
    """Rows carrying a chainage range: Sr, From, To, Length, ...

    Cells are merged inconsistently across the bundle, so the two chainages are
    taken as the first two chainage-parseable cells in the row.
    """
    out = []
    for ri, row in enumerate(table.clean_rows()):
        if len(row) < 3:
            continue
        if not is_int(row[0]):
            continue
        chs = _chainages_in_row(row)
        if len(chs) < 2:
            continue
        out.append({
            "sr": int(row[0].rstrip(".")),
            "start": chs[0],
            "end": chs[1],
            "cells": row,
            "row_index": ri,
        })
    return out


def find_total(table) -> Optional[float]:
    """Numeric value on a row whose text contains TOTAL, else None."""
    for row in table.clean_rows():
        joined = " ".join(row).upper()
        if "TOTAL" in joined:
            nums = re.findall(r"[\d,]+(?:\.\d+)?", joined.replace("TOTAL", ""))
            for n in reversed(nums):
                try:
                    v = float(n.replace(",", ""))
                    if v > 0:
                        return v
                except ValueError:
                    continue
    return None


def numeric(cell: str) -> Optional[float]:
    s = _clean(cell).replace(",", "")
    m = re.fullmatch(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def numeric_with_unit(cell: str) -> Optional[float]:
    """Number at the start of a cell, ignoring a trailing unit.

    The design spreadsheets write values as ``8696.348m``, ``135.000m``,
    ``100 km/h``. ``numeric`` rejects those because it demands a full match;
    this variant takes the leading number and discards the unit.
    """
    s = _clean(cell).replace(",", "")
    if not s:
        return None
    m = re.match(r"^(-?\d+(?:\.\d+)?)", s)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def column_index(table, *needles: str, max_rows: int = 9) -> Optional[int]:
    """Index of the first column whose merged header text contains all needles.

    Headers in this bundle are merged across up to seven rows, so a column's
    meaning is spread over several rows. Scanning the first ``max_rows`` rows
    and accumulating text per column recovers the intent.
    """
    rows = table.clean_rows()[:max_rows]
    if not rows:
        return None
    width = max(len(r) for r in rows)
    merged = []
    for c in range(width):
        merged.append(" ".join(r[c] for r in rows if c < len(r)).lower())
    wanted = [n.lower() for n in needles]
    for i, text in enumerate(merged):
        if all(n in text for n in wanted):
            return i
    return None


def span_arrangement(text: str) -> tuple[Optional[int], Optional[float], Optional[float]]:
    """Parse a span arrangement string.

    Accepts ``1 x 20``, ``9x30``, ``4x30 + 4x35 + 4x30``, ``3 x 3.0 x 2.5``.
    Returns (total_spans, representative_span_m, total_length_m_if_computable).
    """
    if not text:
        return None, None, None
    s = str(text).lower().replace("×", "x").replace(" ", "")
    parts = re.findall(r"(\d+)x(\d+(?:\.\d+)?)", s)
    if not parts:
        return None, None, None
    total_spans = 0
    total_len = 0.0
    spans = []
    for nos, span in parts:
        n, l = int(nos), float(span)
        total_spans += n
        total_len += n * l
        spans.append(l)
    rep = spans[0] if len(set(spans)) == 1 else None
    return total_spans, rep, round(total_len, 3)
