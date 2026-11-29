"""Accuracy harness.

A review tool is only trustworthy if its error rate is measured. This module
builds a controlled test set by injecting one known defect at a time into the
fact base extracted from the real bundle, re-running the full rule engine, and
checking that exactly the expected rule fires.

Two numbers come out of it:

  * recall    -- of the injected defects, how many the engine found;
  * precision -- of the observations the engine raised, how many were the
                 injected defect rather than collateral noise.

The clean baseline is measured the same way. Its observations are the defects
found by reading the real DPR, so it doubles as the false-positive control:
an injection that changes the baseline observation set is a precision failure.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Callable, Optional

from .extract.bundle import BundleFacts
from .rules.engine import run_audit, AuditResult


# --------------------------------------------------------------------------
# Fact cloning
# --------------------------------------------------------------------------

def clone_facts(f: BundleFacts) -> BundleFacts:
    """Copy every mutable fact while sharing the (expensive) DocumentSet."""
    g = copy.copy(f)
    for name in ("structures_existing", "structures_design", "road_tables",
                 "curves", "vcurves", "k_values", "sharp_curves", "bypasses",
                 "tcs_entries"):
        setattr(g, name, copy.deepcopy(getattr(f, name)))
    g.cost = copy.deepcopy(f.cost)
    g.stated_counts = dict(f.stated_counts)
    g.clearance_spec = dict(f.clearance_spec)
    g.standards_citations = list(f.standards_citations)
    g.warnings = list(f.warnings)
    return g


# --------------------------------------------------------------------------
# Injection definitions
# --------------------------------------------------------------------------

@dataclass
class Injection:
    key: str
    description: str
    target_rule: str
    apply: Callable[[BundleFacts], None]
    severity: str = "Critical"


def _first_curve(f: BundleFacts):
    for c in f.curves:
        if c.min_radius_m is not None and c.radius_m is not None:
            return c
    return None


INJECTIONS: list[Injection] = [

    Injection(
        "cost_subestimate",
        "Increase one cost sub-estimate by Rs 1,00,00,000",
        "R003",
        lambda f: _bump_subestimate(f),
    ),
    Injection(
        "labour_cess",
        "Set labour cess to 2.00% of civil cost instead of 1.00%",
        "R004",
        lambda f: setattr(f.cost, "labour_cess", f.cost.stated_total_civil * 0.02),
        severity="Major",
    ),
    Injection(
        "gst_rate",
        "Set GST to 12% of the cess-inclusive civil cost instead of 18%",
        "R005",
        lambda f: setattr(f.cost, "gst", f.cost.total_a * 0.12),
        severity="Major",
    ),
    Injection(
        "vup_clearance",
        "Reduce one VUP vertical clearance to 4.00 m (requirement 5.50 m)",
        "R009",
        lambda f: _set_clearance(f, "VUP", 4.0),
        severity="Major",
    ),
    Injection(
        "flyover_span_total",
        "Overstate a flyover total length by 30 m against its span arrangement",
        "R010",
        lambda f: _bump_stated_len(f, 30.0),
    ),
    Injection(
        "curve_radius",
        "Reduce one horizontal curve radius to 50 m below the IRC minimum",
        "R011",
        lambda f: _set_radius(f, -50.0),
    ),
    Injection(
        "vertical_k",
        "Reduce one vertical curve K value to 10",
        "R015",
        lambda f: _set_k(f, 10.0),
        severity="Major",
    ),
    Injection(
        "structure_outside_extent",
        "Move one structure 1 km beyond the end of the project extent",
        "R007",
        lambda f: _move_outside(f),
        severity="Major",
    ),
    Injection(
        "duplicate_structure",
        "Duplicate a structure row at the same chainage",
        "R008",
        lambda f: _duplicate(f),
        severity="Major",
    ),
    Injection(
        "road_total",
        "Overstate a road length table total by 500 m",
        "R017",
        lambda f: _bump_road_total(f, 500.0),
    ),
    Injection(
        "stated_count",
        "Overstate the pipe culvert count by 3",
        "R006",
        lambda f: f.stated_counts.__setitem__(
            "PIPE_CULVERT", f.stated_counts.get("PIPE_CULVERT", 0) + 3),
        severity="Major",
    ),
    Injection(
        "tcs_coverage",
        "Drop the first 5 TCS entries to create an uncovered section",
        "R018",
        lambda f: f.tcs_entries.__delitem__(slice(0, 5)),
        severity="Major",
    ),
]


# ---- mutators -------------------------------------------------------------

def _bump_subestimate(f: BundleFacts) -> None:
    name, value = f.cost.sub_estimates[0]
    f.cost.sub_estimates[0] = (name, value + 10_000_000.0)


def _set_clearance(f: BundleFacts, kind: str, value: float) -> None:
    for s in f.structures_design:
        if s.kind == kind:
            s.clearance_m = value
            return


def _bump_stated_len(f: BundleFacts, delta: float) -> None:
    for s in f.structures_design:
        if s.stated_len_m is not None and s.total_len_m is not None:
            s.stated_len_m = s.total_len_m + delta
            return


def _set_radius(f: BundleFacts, delta: float) -> None:
    c = _first_curve(f)
    if c is not None:
        c.radius_m = c.min_radius_m + delta


def _set_k(f: BundleFacts, value: float) -> None:
    for v in f.vcurves:
        v.k_value = value
        return


def _move_outside(f: BundleFacts) -> None:
    if f.design_extent and f.structures_design:
        f.structures_design[0].chainage = f.design_extent[1] + 1000


def _duplicate(f: BundleFacts) -> None:
    if f.structures_design:
        f.structures_design.append(copy.deepcopy(f.structures_design[0]))


def _bump_road_total(f: BundleFacts, delta: float) -> None:
    for rt in f.road_tables.values():
        if rt.stated_total is not None:
            rt.stated_total += delta
            return


# --------------------------------------------------------------------------
# Measurement
# --------------------------------------------------------------------------

@dataclass
class InjectionResult:
    key: str
    description: str
    target_rule: str
    detected: bool
    new_observations: int
    unexpected: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def clean(self) -> bool:
        return self.detected and not self.unexpected


@dataclass
class HarnessReport:
    baseline_rules: list[str] = field(default_factory=list)
    baseline_observations: int = 0
    results: list[InjectionResult] = field(default_factory=list)

    @property
    def injected(self) -> int:
        return len(self.results)

    @property
    def detected(self) -> int:
        return sum(1 for r in self.results if r.detected)

    @property
    def recall(self) -> float:
        return self.detected / self.injected if self.injected else 0.0

    @property
    def collateral(self) -> int:
        return sum(len(r.unexpected) for r in self.results)

    @property
    def precision(self) -> float:
        """True findings / all findings raised across all injection runs."""
        raised = self.detected + self.collateral
        return self.detected / raised if raised else 1.0

    def to_dict(self) -> dict:
        return {
            "baseline": {
                "observations": self.baseline_observations,
                "rules": self.baseline_rules,
            },
            "injected": self.injected,
            "detected": self.detected,
            "recall": round(self.recall, 4),
            "collateral_observations": self.collateral,
            "precision": round(self.precision, 4),
            "cases": [
                {
                    "key": r.key,
                    "description": r.description,
                    "target_rule": r.target_rule,
                    "detected": r.detected,
                    "new_observations": r.new_observations,
                    "unexpected": r.unexpected,
                    "clean": r.clean,
                    "error": r.error,
                }
                for r in self.results
            ],
        }


def run_harness(facts: BundleFacts) -> HarnessReport:
    """Run the clean baseline, then one injection at a time."""
    baseline = run_audit(facts)
    report = HarnessReport(
        baseline_rules=[o.rule_id for o in baseline.observations],
        baseline_observations=len(baseline.observations),
    )

    for inj in INJECTIONS:
        mutated = clone_facts(facts)
        try:
            inj.apply(mutated)
        except Exception as exc:
            report.results.append(InjectionResult(
                key=inj.key, description=inj.description,
                target_rule=inj.target_rule, detected=False,
                new_observations=0, error=f"injection failed: {exc}",
            ))
            continue

        res = run_audit(mutated)
        baseline_fps = {o.fingerprint() for o in baseline.observations}
        new_obs = [o for o in res.observations if o.fingerprint() not in baseline_fps]
        detected = any(o.rule_id == inj.target_rule for o in new_obs)
        unexpected = sorted({o.rule_id for o in new_obs if o.rule_id != inj.target_rule})
        new_total = len(new_obs)

        report.results.append(InjectionResult(
            key=inj.key,
            description=inj.description,
            target_rule=inj.target_rule,
            detected=detected,
            new_observations=new_total,
            unexpected=unexpected,
        ))

    return report
