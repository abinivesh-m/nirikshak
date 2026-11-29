"""Core data model.

Every extracted value is a Fact. Every Fact points at a SourceRef. Every
Observation is derived from Facts by a named rule. Nothing in an Observation is
allowed to exist without at least one SourceRef, which is what makes the output
auditable.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Optional
import hashlib
import json

# --------------------------------------------------------------------------
# Severity
# --------------------------------------------------------------------------

SEVERITY_ORDER = {"Critical": 0, "Major": 1, "Minor": 2, "Advisory": 3}

SEVERITY_HELP = {
    "Critical": "Affects approval or causes a quantity/cost error that would surface at execution.",
    "Major": "Material non-compliance or cross-document conflict that must be resolved before approval.",
    "Minor": "Documentation or consistency defect that should be corrected.",
    "Advisory": "Observation for the officer's attention; no compliance impact established.",
}


@dataclass(frozen=True)
class SourceRef:
    """A pointer to exactly one place in the DPR bundle."""

    doc_id: str
    doc_name: str
    page: Optional[int] = None          # 1-based page number as printed in the PDF
    bbox: Optional[tuple] = None        # (x0, y0, x1, y1) in PDF points
    section: Optional[str] = None       # e.g. "Schedule-B §2.6.2"
    table: Optional[str] = None         # table caption / classifier label
    row: Optional[int] = None           # row index within the table
    col: Optional[str] = None           # column header
    quote: Optional[str] = None         # verbatim text, <= 300 chars

    def label(self) -> str:
        bits = [self.doc_name]
        if self.page:
            bits.append(f"p.{self.page}")
        if self.section:
            bits.append(self.section)
        if self.table:
            bits.append(self.table)
        if self.row is not None:
            bits.append(f"row {self.row}")
        return " · ".join(bits)

    def to_dict(self) -> dict:
        d = asdict(self)
        if d["bbox"] is not None:
            d["bbox"] = list(d["bbox"])
        return d


@dataclass
class Fact:
    """One extracted value with provenance."""

    kind: str                 # chainage | length | width | clearance | span | quantity | amount | rate | text
    subject: str              # normalised entity key, e.g. "VUP-3" or "BOQ:2.8.2:row7"
    attribute: str            # "chainage" | "clear_span" | "vertical_clearance" | ...
    value: Any
    unit: str
    source: SourceRef
    raw: str = ""

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "subject": self.subject,
            "attribute": self.attribute,
            "value": self.value,
            "unit": self.unit,
            "raw": self.raw,
            "source": self.source.to_dict(),
        }


@dataclass
class Observation:
    """A single review observation, fully evidenced."""

    rule_id: str
    severity: str
    title: str
    finding: str
    evidence: list[SourceRef] = field(default_factory=list)
    code_ref: Optional[str] = None
    suggested_action: str = ""
    confidence: float = 1.0
    values: dict = field(default_factory=dict)
    machine_generated: bool = True

    def sort_key(self):
        return (SEVERITY_ORDER.get(self.severity, 9), self.rule_id)

    def fingerprint(self) -> str:
        payload = json.dumps(
            [self.rule_id, self.title, self.values,
             [e.label() for e in self.evidence]],
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule_id,
            "severity": self.severity,
            "title": self.title,
            "finding": self.finding,
            "code_ref": self.code_ref,
            "suggested_action": self.suggested_action,
            "confidence": round(self.confidence, 3),
            "values": self.values,
            "machine_generated": self.machine_generated,
            "fingerprint": self.fingerprint(),
            "evidence": [e.to_dict() for e in self.evidence],
        }


@dataclass
class CheckResult:
    """What a rule returns: observations plus the rule's own bookkeeping."""

    rule_id: str
    ran: bool = True
    observations: list[Observation] = field(default_factory=list)
    checked: int = 0
    skipped_reason: str = ""

    @property
    def passed(self) -> bool:
        return self.ran and not self.observations
