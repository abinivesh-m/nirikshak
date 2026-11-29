"""Bundle-level fact extraction.

Turns a DocumentSet plus the spreadsheets into one typed object that the rules
consume. Everything here is deterministic: regex, table geometry, and arithmetic.
No model is involved, so nothing here can hallucinate.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Optional

from ..ingest.loader import DocumentSet, Document, Table
from ..ingest.chainage import parse_chainage, parse_range, fmt
from ..models import SourceRef
from . import tables as T


# --------------------------------------------------------------------------
# Typed facts
# --------------------------------------------------------------------------

@dataclass
class Structure:
    kind: str
    chainage: int
    basis: str                       # "design" | "existing"
    span_arr: str = ""
    spans: Optional[int] = None
    span_m: Optional[float] = None
    total_len_m: Optional[float] = None      # computed from the span arrangement
    stated_len_m: Optional[float] = None     # explicitly printed total-length column
    width_m: Optional[float] = None
    clearance_m: Optional[float] = None
    remark: str = ""
    source: Optional[SourceRef] = None

    def key(self) -> str:
        return f"{self.kind}@{fmt(self.chainage)}"


@dataclass
class RangeRow:
    start: int
    end: int
    length_m: Optional[float]
    width: str
    total_m: Optional[float]
    remark: str
    source: Optional[SourceRef] = None

    @property
    def span_m(self) -> int:
        return self.end - self.start


@dataclass
class RoadTable:
    name: str
    rows: list[RangeRow]
    stated_total: Optional[float]
    source_page: Optional[int]

    @property
    def summed_total(self) -> float:
        return sum(r.total_m or 0.0 for r in self.rows)

    @property
    def summed_length(self) -> float:
        return sum(r.length_m or 0.0 for r in self.rows)


@dataclass
class CostSummary:
    sub_estimates: list[tuple[str, float]] = field(default_factory=list)
    stated_total_civil: Optional[float] = None
    labour_cess: Optional[float] = None
    utility_shifting: Optional[float] = None
    total_a: Optional[float] = None
    gst: Optional[float] = None
    source_sheet: str = ""

    @property
    def summed_total(self) -> float:
        return sum(v for _, v in self.sub_estimates)


@dataclass
class Curve:
    no: str
    ctype: str
    radius_m: Optional[float]
    min_radius_m: Optional[float]
    code_table: str
    length_m: Optional[float]
    speed_kmh: Optional[float] = None

    @property
    def deficit(self) -> Optional[float]:
        if self.radius_m is None or self.min_radius_m is None:
            return None
        return self.min_radius_m - self.radius_m


@dataclass
class VerticalCurve:
    station: str
    ctype: str                  # crest | sag
    k_value: float
    speed_kmh: float
    sight: str                  # SSD | ISD | OSD | HSD
    length_m: Optional[float] = None


@dataclass
class TcsEntry:
    sr: int
    start: int
    end: int
    length_m: int
    tcs_no: str
    lane_config: str = ""
    terrain: str = ""
    tcs_type: str = ""

    @property
    def span_m(self) -> int:
        return self.end - self.start


@dataclass
class BundleFacts:
    ds: DocumentSet
    design_extent: Optional[tuple[int, int]] = None
    existing_extent: Optional[tuple[int, int]] = None
    stated_length_km: Optional[float] = None
    design_length_km: Optional[float] = None

    structures_existing: list[Structure] = field(default_factory=list)
    structures_design: list[Structure] = field(default_factory=list)
    stated_counts: dict = field(default_factory=dict)
    clearance_spec: dict = field(default_factory=dict)   # VUP -> (vert, horiz)

    road_tables: dict[str, RoadTable] = field(default_factory=dict)
    tcs_map: list[RangeRow] = field(default_factory=list)
    sharp_curves: list[RangeRow] = field(default_factory=list)
    bypasses: list[dict] = field(default_factory=list)

    cost: Optional[CostSummary] = None
    curves: list = field(default_factory=list)
    vcurves: list = field(default_factory=list)
    k_values: dict = field(default_factory=dict)
    tcs_entries: list = field(default_factory=list)
    standards_citations: list[tuple[str, SourceRef]] = field(default_factory=list)
    appendix_a4_empty: bool = False

    warnings: list[str] = field(default_factory=list)

    # ---- helpers -------------------------------------------------------
    @property
    def all_structures(self) -> list[Structure]:
        return self.structures_existing + self.structures_design

    def design_structures_of(self, kind: str) -> list[Structure]:
        return [s for s in self.structures_design if s.kind == kind]


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def _ref(doc: Document, page: int, table: Optional[Table] = None,
         section: str = "", row: Optional[int] = None, quote: str = "") -> SourceRef:
    return SourceRef(
        doc_id=doc.doc_id,
        doc_name=doc.name,
        page=page,
        bbox=tuple(table.bbox) if table is not None else None,
        section=section or None,
        table=(table.label or f"table {table.index}") if table is not None else None,
        row=row,
        quote=quote[:300] or None,
    )


def _section_above(doc: Document, page: int, y: float) -> str:
    """Nearest numbered heading above ``y`` on this page."""
    pg = doc.page(page)
    if not pg:
        return ""
    best = ""
    for b in pg.blocks:
        if b["bbox"][3] > y:
            continue
        text = b["text"]
        m = re.match(r"^(\d+(?:\.\d+)*)\s+(.{3,90})$", text)
        if m:
            best = f"§{m.group(1)} {m.group(2)}"
    return best


def _num(s: str) -> Optional[float]:
    return T.numeric(s)


# --------------------------------------------------------------------------
# Extent and stated length
# --------------------------------------------------------------------------

_EXTENT = re.compile(
    r"Design\s*Ch\.?\s*(\d{1,3}\s*[+/]\s*\d{1,3})\s*to\s*(?:Design\s*Ch\.?\s*)?(\d{1,3}\s*[+/]\s*\d{1,3})",
    re.IGNORECASE,
)
_EXIST_EXTENT = re.compile(
    r"from\s*km\.?\s*(\d{1,3}\s*[/+]\s*\d{1,3})\s*to\s*km\.?\s*(\d{1,3}\s*[/+]\s*\d{1,3})",
    re.IGNORECASE,
)
_STATED_LEN = re.compile(r"length\s*of\s*([\d.]+)\s*km", re.IGNORECASE)


def extract_extent(facts: BundleFacts) -> None:
    for doc in facts.ds.text_docs():
        for pno in sorted(doc.pages):
            txt = doc.page(pno).text
            if facts.design_extent is None:
                m = _EXTENT.search(txt)
                if m:
                    a = parse_chainage(m.group(1))
                    b = parse_chainage(m.group(2))
                    if a and b and b > a:
                        facts.design_extent = (a, b)
            if facts.existing_extent is None:
                m = _EXIST_EXTENT.search(txt)
                if m:
                    a = parse_chainage(m.group(1))
                    b = parse_chainage(m.group(2))
                    if a and b and b > a:
                        facts.existing_extent = (a, b)
            if facts.stated_length_km is None:
                m = _STATED_LEN.search(txt)
                if m:
                    try:
                        facts.stated_length_km = float(m.group(1))
                    except ValueError:
                        pass
    if facts.design_extent:
        facts.design_length_km = round(
            (facts.design_extent[1] - facts.design_extent[0]) / 1000.0, 3
        )


# --------------------------------------------------------------------------
# Structure inventories
# --------------------------------------------------------------------------

# Order matters: LVUP/SVUP must be tested before VUP, otherwise the substring
# "VUP" inside "LVUP" wins and every light underpass is mislabelled.
_KIND_RX = [
    (re.compile(r"\bLVUP\b", re.I), "LVUP"),
    (re.compile(r"\bSVUP\b", re.I), "SVUP"),
    (re.compile(r"\bVUP\b", re.I), "VUP"),
    (re.compile(r"\bVOP\b", re.I), "VOP"),
    (re.compile(r"\bPUP\b", re.I), "PUP"),
    (re.compile(r"\bFLYOVER\b|\bFLY OVER\b", re.I), "FLYOVER"),
    (re.compile(r"\bINTERCHANGE\b", re.I), "IC"),
]


def _kind_from_section(section: str) -> Optional[str]:
    if not section:
        return None
    for rx, kind in _KIND_RX:
        if rx.search(section):
            return kind
    return None


def extract_underpasses(facts: BundleFacts) -> None:
    doc = facts.ds.by_name("Schedule B")
    if not doc:
        return
    for pno in sorted(doc.pages):
        pg = doc.page(pno)
        for tb in pg.tables:
            cls = T.classify(tb)
            if cls not in ("underpass", "flyover"):
                continue
            section = _section_above(doc, pno, tb.bbox[1])
            kind = _kind_from_section(section)
            if cls == "flyover":
                kind = "FLYOVER"
            if not kind:
                continue
            # Only the flyover table prints an explicit total length. The
            # underpass tables have no such column, so R010 must not fire on
            # them -- the roadway-width cell is not a length.
            total_col = T.column_index(tb, "total", "length")
            for row in T.structure_rows(tb):
                cells = row["cells"]
                # the span-arrangement cell is not at a fixed index: merged
                # headers shift it between the underpass and flyover layouts
                span_cell = ""
                for c in cells[2:]:
                    if re.search(r"\d+\s*[x×]\s*\d+", c):
                        span_cell = c
                        break
                spans, rep_span, total_len = T.span_arrangement(span_cell)
                stated_len = None
                if total_col is not None and total_col < len(cells):
                    stated_len = _num(cells[total_col])
                width = None
                for c in cells[2:4]:
                    v = _num(c)
                    if v and 3 <= v <= 40:
                        width = v
                        break
                clearance = None
                for c in cells[6:9]:
                    v = _num(c)
                    if v and 1.5 <= v <= 10:
                        clearance = v
                        break
                remark = cells[-1] if cells else ""
                facts.structures_design.append(Structure(
                    kind=kind,
                    chainage=row["chainage"],
                    basis="design",
                    span_arr=span_cell,
                    spans=spans,
                    span_m=rep_span,
                    total_len_m=total_len,
                    stated_len_m=stated_len,
                    width_m=width,
                    clearance_m=clearance,
                    remark=remark,
                    source=_ref(doc, pno, tb, section, row["row_index"],
                                " | ".join(cells)),
                ))


def extract_culverts_and_bridges(facts: BundleFacts) -> None:
    doc = facts.ds.by_name("Schedule A")
    if not doc:
        return
    for pno in sorted(doc.pages):
        pg = doc.page(pno)
        for tb in pg.tables:
            cls = T.classify(tb)
            if cls not in ("culvert", "bridge"):
                continue
            for row in T.structure_rows(tb):
                cells = row["cells"]
                if cls == "culvert":
                    ctype = cells[2] if len(cells) > 2 else ""
                    nos = _num(cells[3]) if len(cells) > 3 else None
                    span = _num(cells[4]) if len(cells) > 4 else None
                    kind = _culvert_kind(ctype)
                    remark = cells[5] if len(cells) > 5 else ""
                    if "syphon" in remark.lower() or "siphon" in remark.lower():
                        kind = "CANAL_SYPHON"
                    facts.structures_existing.append(Structure(
                        kind=kind,
                        chainage=row["chainage"],
                        basis="existing",
                        spans=int(nos) if nos else None,
                        span_m=span,
                        remark=remark,
                        source=_ref(doc, pno, tb, "Annex-I culvert inventory",
                                    row["row_index"], " | ".join(cells)),
                    ))
                else:
                    # The major-bridge table is the only one carrying a
                    # "River" column; every other bridge table is the minor
                    # bridge inventory. The "Type of Structure" cell holds the
                    # foundation type ("Well", "Box Type"), not the class, so
                    # class has to come from the table signature.
                    is_major = "river" in T.header_text(tb)
                    stype = cells[2] if len(cells) > 2 else ""
                    span_arr = ""
                    width = None
                    for c in cells[3:]:
                        if "x" in c.lower():
                            span_arr = c
                            break
                    for c in cells[3:]:
                        v = _num(c)
                        if v and 4 <= v <= 40:
                            width = v
                    spans, rep, total = T.span_arrangement(span_arr)
                    if is_major:
                        bkind = "MAJOR_BRIDGE"
                    else:
                        # an explicit ROB / grade-separator table would say so;
                        # everything else in the bridge inventory is a minor bridge
                        bkind = _bridge_kind(stype)
                        if bkind == "BRIDGE":
                            bkind = "MINOR_BRIDGE"
                    facts.structures_existing.append(Structure(
                        kind=bkind,
                        chainage=row["chainage"],
                        basis="existing",
                        span_arr=span_arr,
                        spans=spans,
                        span_m=rep,
                        total_len_m=total,
                        width_m=width,
                        source=_ref(doc, pno, tb, "Annex-I bridge inventory",
                                    row["row_index"], " | ".join(cells)),
                    ))


def _culvert_kind(ctype: str) -> str:
    low = (ctype or "").lower()
    if "box" in low:
        return "BOX_CULVERT"
    if "pipe" in low:
        return "PIPE_CULVERT"
    if "slab" in low:
        return "SLAB_CULVERT"
    return "CULVERT"


def _bridge_kind(stype: str) -> str:
    low = (stype or "").lower()
    if "major" in low:
        return "MAJOR_BRIDGE"
    if "minor" in low:
        return "MINOR_BRIDGE"
    if "rail" in low:
        return "ROB"
    if "grade" in low:
        return "GRADE_SEPARATOR"
    return "BRIDGE"


def extract_stated_counts(facts: BundleFacts) -> None:
    doc = facts.ds.by_name("Schedule A")
    if not doc:
        return
    for pno in sorted(doc.pages):
        for tb in doc.page(pno).tables:
            for row in tb.clean_rows():
                joined = " ".join(row)
                low = joined.lower()
                if "no. of" not in low:
                    continue
                m = re.search(r"no\.\s*of\s+([a-z /]+?)\s*\|?\s*(\d+|-)", low)
                if not m:
                    nums = re.findall(r"\b(\d{1,3})\b", joined)
                    label = re.sub(r"[^a-z ]", " ", low)
                else:
                    label = m.group(1).strip()
                    nums = [m.group(2)]
                key = _count_key(label)
                if not key:
                    continue
                val = None
                for n in nums:
                    if n.strip().isdigit():
                        val = int(n)
                if val is not None:
                    facts.stated_counts[key] = val


def _count_key(label: str) -> Optional[str]:
    label = " " + label + " "
    if "major bridge" in label:
        return "MAJOR_BRIDGE"
    if "minor bridge" in label:
        return "MINOR_BRIDGE"
    if "box culvert" in label:
        return "BOX_CULVERT"
    if "pipe culvert" in label:
        return "PIPE_CULVERT"
    if "slab culvert" in label:
        return "SLAB_CULVERT"
    if "canal" in label:
        return "CANAL_SYPHON"
    if "railway" in label:
        return "ROB"
    if "grade separator" in label:
        return "GRADE_SEPARATOR"
    if "underpass" in label:
        return "UNDERPASS"
    return None


def extract_clearance_spec(facts: BundleFacts) -> None:
    doc = facts.ds.by_name("Schedule B")
    if not doc:
        return
    for pno in sorted(doc.pages):
        for tb in doc.page(pno).tables:
            h = T.header_text(tb)
            if "type of underpass" not in h:
                continue
            for row in tb.clean_rows():
                cells = [c for c in row if c]
                if len(cells) < 3:
                    continue
                kind = _kind_from_section(cells[0])
                if not kind:
                    continue
                vals = []
                for c in cells[1:]:
                    v = _num(c)
                    if v is not None:
                        vals.append(v)
                if len(vals) >= 2:
                    facts.clearance_spec[kind] = (vals[0], vals[1])


# --------------------------------------------------------------------------
# Range tables: roads, TCS, sharp curves, bypasses
# --------------------------------------------------------------------------

_ROAD_HEADINGS = [
    ("service road", "SERVICE_ROAD"),
    ("slip road", "SLIP_ROAD"),
    ("connecting road", "CONNECTING_ROAD"),
    ("separator", "SEPARATOR"),
]


def _text_above(doc: Document, page: int, y: float) -> str:
    pg = doc.page(page)
    if not pg:
        return ""
    return " ".join(b["text"] for b in pg.blocks if b["bbox"][3] <= y)


def _road_kind(section: str, above: str) -> Optional[str]:
    """Classify by the road keyword that comes *first in the heading*.

    Two naive strategies fail on this bundle:
      * token priority -- the separator heading reads "Separator between main
        carriageway and Service/Slip Road", so "service road" wins;
      * latest occurrence -- the same heading ends in "Service/Slip Road", so
        "slip road" wins.
    The section's own title is the discriminator, so strip the clause number
    and take the keyword that appears earliest in what remains.
    """
    def earliest(text: str) -> Optional[str]:
        hits = [(text.find(tok), kind) for tok, kind in _ROAD_HEADINGS if tok in text]
        if not hits:
            return None
        return min(hits)[1]

    if section:
        title = re.sub(r"^§?\s*\d+(?:\.\d+)*\s*", "", section).lower()
        found = earliest(title)
        if found:
            return found
    return earliest(above[-400:].lower())


def _is_road_table(tb: Table) -> bool:
    """Tight signature shared by exactly the service/slip/connecting/separator
    tables: a chainage range, a length column and a paved/carriageway/separator
    column. Deliberately narrow so TCS and structure tables cannot slip in."""
    h = T.header_text(tb)
    return (
        "chainage" in h
        and "length" in h
        and ("paved" in h or "carriageway" in h or "separator" in h)
        and "vertical" not in h
        and "deck slab" not in h
        and "tcs no" not in h
        and "description" not in h
    )


def extract_road_tables(facts: BundleFacts) -> None:
    doc = facts.ds.by_name("Schedule B")
    if not doc:
        return
    last_kind: Optional[str] = None
    for pno in sorted(doc.pages):
        pg = doc.page(pno)
        for tb in pg.tables:
            if not _is_road_table(tb):
                continue
            rows = T.range_rows(tb)
            if not rows:
                continue
            section = _section_above(doc, pno, tb.bbox[1])
            kind = _road_kind(section, _text_above(doc, pno, tb.bbox[1]))
            if not kind:
                # continuation tables carry no heading of their own
                kind = last_kind
            if not kind:
                continue
            last_kind = kind
            parsed = []
            for r in rows:
                cells = r["cells"]
                nums = []
                for c in cells[2:]:
                    v = _num(c)
                    if v is not None:
                        nums.append(v)
                length = nums[0] if nums else None
                total = nums[-1] if len(nums) >= 2 else None
                width = ""
                for c in cells[2:]:
                    v = _num(c)
                    if v is not None and 0.4 <= v <= 30 and abs(v - round(v)) > 1e-9:
                        width = c
                        break
                parsed.append(RangeRow(
                    start=r["start"], end=r["end"], length_m=length,
                    width=width, total_m=total,
                    remark=cells[-1] if cells else "",
                    source=_ref(doc, pno, tb, section, r["row_index"], " | ".join(cells)),
                ))
            if not parsed:
                continue
            total = T.find_total(tb)
            if kind in facts.road_tables:
                existing = {(x.start, x.end) for x in facts.road_tables[kind].rows}
                for p in parsed:
                    if (p.start, p.end) not in existing:
                        facts.road_tables[kind].rows.append(p)
                if total is not None:
                    facts.road_tables[kind].stated_total = total
            else:
                facts.road_tables[kind] = RoadTable(
                    name=kind, rows=parsed, stated_total=total, source_page=pno)


def extract_sharp_curves(facts: BundleFacts) -> None:
    doc = facts.ds.by_name("Schedule B")
    if not doc:
        return
    for pno in sorted(doc.pages):
        pg = doc.page(pno)
        if "sharp curve" not in pg.text.lower():
            continue
        for tb in pg.tables:
            if "deficiency" not in T.header_text(tb):
                continue
            for r in T.range_rows(tb):
                cells = r["cells"]
                facts.sharp_curves.append(RangeRow(
                    start=r["start"], end=r["end"], length_m=None,
                    width="", total_m=None,
                    remark=cells[-1] if cells else "",
                    source=_ref(doc, pno, tb, "§2.3 sharp curves", r["row_index"],
                                " | ".join(cells)),
                ))


def extract_bypasses(facts: BundleFacts) -> None:
    doc = facts.ds.by_name("Schedule B")
    if not doc:
        return
    for pno in sorted(doc.pages):
        pg = doc.page(pno)
        if "bypass" not in pg.text.lower():
            continue
        for tb in pg.tables:
            h = T.header_text(tb)
            if "bypass" not in h:
                continue
            for row in tb.clean_rows():
                cells = [c for c in row if c]
                if len(cells) < 5:
                    continue
                chs = []
                for c in cells:
                    v = parse_chainage(c)
                    if v is not None:
                        chs.append(v)
                if len(chs) < 4:
                    continue
                facts.bypasses.append({
                    "name": cells[1] if len(cells) > 1 else "",
                    "existing": (chs[0], chs[1]),
                    "design": (chs[2], chs[3]),
                    "stated_length_km": _num(cells[-1]) if _num(cells[-1]) else None,
                    "source": _ref(doc, pno, tb, "§2.3.3 realignments",
                                   row=None, quote=" | ".join(cells)),
                })


# --------------------------------------------------------------------------
# Standards citations
# --------------------------------------------------------------------------

_IRC = re.compile(r"IRC\s*[:\s]*\s*(SP\s*[:\-]?\s*\d+|\d+)\s*[-–—:]?\s*(\d{4})?", re.IGNORECASE)


def extract_standards(facts: BundleFacts) -> None:
    for needle in ("Schedule D", "Schedule B", "Schedule A"):
        doc = facts.ds.by_name(needle)
        if not doc:
            continue
        for pno in sorted(doc.pages):
            for line in doc.page(pno).text.split("\n"):
                for m in _IRC.finditer(line):
                    code = re.sub(r"\s+", "", m.group(1)).upper()
                    if not code.startswith("SP"):
                        code = "IRC:" + code
                    else:
                        code = "IRC:" + code
                    year = m.group(2)
                    label = f"{code}-{year}" if year else code
                    facts.standards_citations.append(
                        (label, _ref(doc, pno, None, "", None, line.strip()))
                    )


def check_appendix_a4(facts: BundleFacts) -> None:
    doc = facts.ds.by_name("Schedule A")
    if not doc:
        return
    for pno in sorted(doc.pages):
        pg = doc.page(pno)
        if "Corresponding to Existing Chainage" not in pg.text:
            continue
        body = pg.text
        for marker in ("Appendix A-IV", "Design Chainage Corresponding"):
            body = body.replace(marker, "")
        # strip header/footer boilerplate
        body = re.sub(r"National Highways Authority of India", "", body)
        body = re.sub(r"Upgradation of Existing.*?Gujarat", "", body, flags=re.S)
        body = re.sub(r"^\s*\d+\s*$", "", body, flags=re.M)
        leftover = re.sub(r"\s+", "", body)
        has_rows = bool(re.search(r"\d{1,3}\s*[+/]\s*\d{1,3}", pg.text.replace("116+670", "").replace("172+900", "")))
        if len(leftover) < 40 and not has_rows:
            facts.appendix_a4_empty = True
            facts.warnings.append(f"Appendix A-IV on {doc.name} p.{pno} has a title but no table content")


# --------------------------------------------------------------------------
# Cost estimate
# --------------------------------------------------------------------------

def extract_cost(facts: BundleFacts, sheets: dict) -> None:
    sheet_key = None
    for k in sheets:
        if "recap" in k.lower() and "ham" in k.lower():
            sheet_key = k
            break
    if sheet_key is None:
        for k in sheets:
            if "recap" in k.lower():
                sheet_key = k
                break
    if sheet_key is None:
        return

    rows = sheets[sheet_key]
    cost = CostSummary(source_sheet=sheet_key.split("::")[-1])
    for row in rows:
        if not row:
            continue
        c0 = str(row[0]).strip() if row[0] != "" else ""
        c1 = str(row[1]).strip() if len(row) > 1 and row[1] != "" else ""
        c2 = row[2] if len(row) > 2 else None
        label = f"{c0} {c1}".strip().lower()

        if c0.isdigit() and "sub estimate" in c1.lower():
            try:
                cost.sub_estimates.append((c1, float(c2)))
            except (TypeError, ValueError):
                pass
            continue

        try:
            val = float(c2) if c2 is not None else None
        except (TypeError, ValueError):
            val = None
        if val is None or val <= 0:
            continue

        # Ordered: specific labels must win before the generic "total civil cost",
        # otherwise the "(A) Total Civil Cost incl. labour cess" row is read as
        # the cess itself.
        if c0.lower().startswith("(a)"):
            if cost.total_a is None:
                cost.total_a = val
        elif "labour cess" in label:
            if cost.labour_cess is None:
                cost.labour_cess = val
        elif "utility shifting" in label and "incl" not in label:
            if cost.utility_shifting is None:
                cost.utility_shifting = val
        elif "gst" in label:
            if cost.gst is None:
                cost.gst = val
        elif "total civil cost" in label and "incl" not in label:
            if cost.stated_total_civil is None:
                cost.stated_total_civil = val

    facts.cost = cost


def _sheet_header(rows, required: tuple[str, ...], max_rows: int = 6):
    """Locate a header row containing every name in ``required``.

    Returns (row_index, {normalised_name: column_index}) or (None, {}).
    """
    for i, row in enumerate(rows[:max_rows]):
        cells = [str(c).strip().lower() if c not in (None, "") else "" for c in row]
        if all(any(r in c for c in cells) for r in required):
            idx = {}
            for j, c in enumerate(cells):
                if c and c not in idx:
                    idx[c] = j
            return i, idx
    return None, {}


def _cell(row, idx: dict, *names: str):
    """First matching column value, trying each candidate header name."""
    for name in names:
        for header, j in idx.items():
            if name in header and j < len(row):
                v = row[j]
                if v not in (None, ""):
                    return v
    return None


def extract_curves(facts: BundleFacts, sheets: dict) -> None:
    """Horizontal alignment: design radius vs the IRC minimum radius.

    Both numbers are read from the DPR's own design sheet, so the comparison
    needs no external table and cannot be disputed on threshold grounds.
    """
    key = next((k for k in sheets if "hcr data" in k.lower()), None)
    if key is None:
        return
    rows = sheets[key]

    header_idx, idx = _sheet_header(rows, ("type", "radius"))
    if header_idx is None:
        return

    for row in rows[header_idx + 1:]:
        if not row:
            continue
        ctype = str(_cell(row, idx, "type") or "").strip()
        if ctype.lower() not in ("curve", "spiral-curve-spiral"):
            continue
        radius = T.numeric_with_unit(_cell(row, idx, "radius"))
        if radius is None:
            continue
        minr = T.numeric_with_unit(_cell(row, idx, "minimum radius"))
        facts.curves.append(Curve(
            no=str(_cell(row, idx, "no.") or ""),
            ctype=ctype,
            radius_m=radius,
            min_radius_m=minr,
            code_table=str(_cell(row, idx, "minimum radius table") or ""),
            length_m=T.numeric_with_unit(_cell(row, idx, "length")),
            speed_kmh=T.numeric_with_unit(_cell(row, idx, "design speed")),
        ))


def extract_vertical_curves(facts: BundleFacts, sheets: dict) -> None:
    """Vertical alignment: design K value vs the DPR's own IRC K-value table.

    The ``K Values`` sheet tabulates the IRC minimum K for each design speed
    and sight-distance criterion; the ``VCR`` sheet gives each curve's actual
    K, speed and criterion. Comparing the two needs no external standard.
    """
    kkey = next((k for k in sheets if "k values" in k.lower()), None)
    if kkey is None:
        return
    krows = sheets[kkey]
    khdr, kidx = _sheet_header(krows, ("design speed",))
    if khdr is None:
        return

    # column roles by header vocabulary, in the order the table prints them
    roles = ("stopping", "intermediate", "overtaking", "valley")
    colmap = {}
    for header, j in kidx.items():
        for r in roles:
            if r in header and r not in colmap:
                colmap[r] = j
    if len(colmap) < 3:
        return

    for row in krows[khdr + 1:]:
        speed = T.numeric_with_unit(row[0] if row else None)
        if speed is None:
            continue
        table = {}
        for r, j in colmap.items():
            if j < len(row):
                v = T.numeric_with_unit(row[j])
                if v is not None:
                    table[r] = v
        if table:
            facts.k_values[int(round(speed))] = table

    vkey = next((k for k in sheets
                 if "vcr" in k.lower() and "data" not in k.lower()), None)
    if vkey is None:
        return
    vrows = sheets[vkey]
    vhdr, vidx = _sheet_header(vrows, ("k value", "profile curve type"))
    if vhdr is None:
        return

    for row in vrows[vhdr + 1:]:
        if not row:
            continue
        ctype = str(_cell(row, vidx, "profile curve type") or "").strip().lower()
        if ctype not in ("crest", "sag"):
            continue
        k = T.numeric_with_unit(_cell(row, vidx, "k value"))
        speed = T.numeric_with_unit(_cell(row, vidx, "design speed"))
        if k is None or speed is None:
            continue
        sight = str(_cell(row, vidx, "sight distance") or "").strip().upper()
        facts.vcurves.append(VerticalCurve(
            station=str(_cell(row, vidx, "pvi station") or ""),
            ctype=ctype,
            k_value=k,
            speed_kmh=speed,
            sight=sight,
            length_m=T.numeric_with_unit(_cell(row, vidx, "profile curve len")),
        ))


def _criterion(ctype: str, sight: str) -> str:
    """Which IRC K-value column governs this curve."""
    if ctype == "sag":
        return "valley"
    s = (sight or "").upper()
    if "OSD" in s or "OVERTAK" in s:
        return "overtaking"
    if "ISD" in s or "INTERMEDIATE" in s:
        return "intermediate"
    return "stopping"


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def extract_tcs(facts, sheets):
    key = next((k for k in sheets if 'tcs schedule' in k.lower()), None)
    if key is None:
        return
    rows = sheets[key]
    hdr_idx = None
    for i, r in enumerate(rows[:10]):
        if any('chainage' in str(c).lower() for c in r):
            hdr_idx = i
            break
    if hdr_idx is None:
        return
    for r in rows[hdr_idx + 1:]:
        if not r or str(r[0]).strip() == '':
            continue
        try:
            sr = int(str(r[0]).strip())
            frm = int(str(r[1]).strip())
            to = int(str(r[2]).strip())
            ln = int(str(r[3]).strip())
        except (ValueError, TypeError):
            continue
        tcs = str(r[4]).strip() if len(r) > 4 else ''
        lane = str(r[5]).strip() if len(r) > 5 else ''
        terrain = str(r[6]).strip() if len(r) > 6 else ''
        tcs_type = str(r[27]).strip() if len(r) > 27 else ''
        facts.tcs_entries.append(TcsEntry(
            sr=sr, start=frm, end=to, length_m=ln,
            tcs_no=tcs, lane_config=lane, terrain=terrain, tcs_type=tcs_type,
        ))


def build_facts(ds: DocumentSet, sheets: Optional[dict] = None) -> BundleFacts:
    facts = BundleFacts(ds=ds)
    extract_extent(facts)
    extract_stated_counts(facts)
    extract_clearance_spec(facts)
    extract_underpasses(facts)
    extract_culverts_and_bridges(facts)
    extract_road_tables(facts)
    extract_sharp_curves(facts)
    extract_bypasses(facts)
    extract_standards(facts)
    check_appendix_a4(facts)
    if sheets:
        extract_cost(facts, sheets)
        extract_curves(facts, sheets)
        extract_vertical_curves(facts, sheets)
        extract_tcs(facts, sheets)
    return facts
