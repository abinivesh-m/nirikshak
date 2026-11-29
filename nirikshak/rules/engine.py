"""Deterministic rule engine.

Every rule is a pure function of BundleFacts. Rules never call a model, never
guess, and never emit an observation without at least one SourceRef. That is the
whole point: the officer can open every finding and check it.

Rules are grouped by the five areas NHAI asks for:
  A  completeness / missing information
  B  arithmetic and cost consistency
  C  technical schedule validation (cross-document)
  D  technical / geometric validation against codes
  E  documentation consistency
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Optional

from ..models import Observation, SourceRef, CheckResult
from ..extract.bundle import BundleFacts, Structure
from ..ingest.chainage import fmt, fmt_km


# --------------------------------------------------------------------------
# Result container
# --------------------------------------------------------------------------

@dataclass
class AuditResult:
    observations: list = field(default_factory=list)
    outcomes: list = field(default_factory=list)     # CheckResult per rule
    facts: Optional[BundleFacts] = None

    @property
    def counts(self) -> dict:
        c = {"Critical": 0, "Major": 0, "Minor": 0, "Advisory": 0}
        for o in self.observations:
            c[o.severity] = c.get(o.severity, 0) + 1
        return c

    @property
    def rules_run(self) -> int:
        return sum(1 for o in self.outcomes if o.ran)

    @property
    def checks_passed(self) -> int:
        return sum(1 for o in self.outcomes if o.ran and not o.observations)

    def to_dict(self) -> dict:
        return {
            "summary": {
                "rules_run": self.rules_run,
                "checks_passed": self.checks_passed,
                "observations": len(self.observations),
                "by_severity": self.counts,
            },
            "observations": [o.to_dict() for o in self.observations],
            "rules": [
                {"rule_id": o.rule_id, "ran": o.ran,
                 "checked": o.checked, "emitted": len(o.observations),
                 "skipped_reason": o.skipped_reason}
                for o in self.outcomes
            ],
        }


# --------------------------------------------------------------------------
# Rule registry
# --------------------------------------------------------------------------

RULES: list[tuple[str, str, str, Callable]] = []
# (rule_id, title, area, function)


def rule(rule_id: str, title: str, area: str):
    def deco(fn):
        RULES.append((rule_id, title, area, fn))
        return fn
    return deco


def _obs(rule_id, severity, title, finding, evidence,
         code_ref=None, action="", confidence=1.0, values=None) -> Observation:
    return Observation(
        rule_id=rule_id, severity=severity, title=title, finding=finding,
        evidence=[e for e in evidence if e is not None],
        code_ref=code_ref, suggested_action=action,
        confidence=confidence, values=values or {},
    )


# --------------------------------------------------------------------------
# A. Completeness
# --------------------------------------------------------------------------

@rule("R001", "Chainage correspondence appendix is empty", "A")
def r001_appendix_a4(f: BundleFacts) -> CheckResult:
    r = CheckResult("R001", checked=1)
    if not f.appendix_a4_empty:
        return r
    doc = f.ds.by_name("Schedule A")
    ref = SourceRef(doc_id=doc.doc_id, doc_name=doc.name, page=19,
                    section="Appendix A-IV",
                    quote="Appendix A-IV / Design Chainage Corresponding to Existing Chainage")
    r.observations.append(_obs(
        "R001", "Major",
        "Appendix A-IV (Design Chainage corresponding to Existing Chainage) contains no data",
        "Appendix A-IV is the only document in the bundle that maps existing chainage to "
        "design chainage. The page carries the heading but no table rows, so no structure, "
        "junction or utility recorded on an existing-chainage basis can be reconciled with "
        "the design-chainage schedules. Schedule-A Annex-I and Schedule-B both rely on this "
        "correspondence.",
        [ref],
        code_ref="Schedule-A Annex-III / Schedule-B Annexure-I (chainage of structures)",
        action="Obtain and insert the chainage correspondence table, or state the constant "
               "existing-to-design offset and the chainages at which it changes.",
        values={"page": 19},
    ))
    return r


@rule("R002", "Required schedule set is incomplete", "A")
def r002_required_docs(f: BundleFacts) -> CheckResult:
    r = CheckResult("R002", checked=5)
    required = {
        "Schedule A": "Schedule-A (Site of the Project)",
        "Schedule B": "Schedule-B (Development of the Project)",
        "Schedule C": "Schedule-C (Project Facilities)",
        "Schedule D": "Schedule-D (Specifications and Standards)",
    }
    missing = [label for needle, label in required.items() if not f.ds.by_name(needle)]
    if missing:
        r.observations.append(_obs(
            "R002", "Major", "Required schedule(s) missing from the bundle",
            "The following schedules referenced by the concession agreement are absent: "
            + ", ".join(missing) + ".",
            [SourceRef(doc_id="bundle", doc_name="DPR bundle")],
            action="Obtain the missing schedules before appraisal.",
        ))
    return r


# --------------------------------------------------------------------------
# B. Arithmetic and cost
# --------------------------------------------------------------------------

@rule("R003", "Cost sub-estimates do not sum to the stated civil cost", "B")
def r003_cost_sum(f: BundleFacts) -> CheckResult:
    r = CheckResult("R003")
    c = f.cost
    if not c or not c.sub_estimates or c.stated_total_civil is None:
        r.ran = False
        r.skipped_reason = "cost estimate not available"
        return r
    r.checked = 1
    diff = c.summed_total - c.stated_total_civil
    if abs(diff) > 1.0:
        r.observations.append(_obs(
            "R003", "Critical", "Sub-estimate total does not equal the stated civil cost",
            f"The {len(c.sub_estimates)} sub-estimates sum to Rs {c.summed_total:,.2f}, but the "
            f"recapitulation states Rs {c.stated_total_civil:,.2f}; a difference of "
            f"Rs {abs(diff):,.2f}.",
            [SourceRef(doc_id="cost", doc_name="Cost Estimate - Road works (R4).xlsx",
                       section=c.source_sheet, quote="RECAPULATION SHEET (HAM) — Total Civil Cost")],
            action="Reconcile the recapitulation with the sub-estimates before bid.",
            values={"summed": c.summed_total, "stated": c.stated_total_civil, "diff": diff},
        ))
    return r


@rule("R004", "Labour cess is not 1% of civil cost", "B")
def r004_cess(f: BundleFacts) -> CheckResult:
    r = CheckResult("R004")
    c = f.cost
    if not c or c.labour_cess is None or c.stated_total_civil is None:
        r.ran = False
        r.skipped_reason = "labour cess or civil cost not available"
        return r
    r.checked = 1
    expected = c.stated_total_civil * 0.01
    diff = c.labour_cess - expected
    if abs(diff) > max(1.0, expected * 0.001):
        r.observations.append(_obs(
            "R004", "Major", "Labour cess is not 1.00% of the civil cost",
            f"Labour cess is stated as Rs {c.labour_cess:,.2f}; 1% of the civil cost "
            f"(Rs {c.stated_total_civil:,.2f}) is Rs {expected:,.2f}.",
            [SourceRef(doc_id="cost", doc_name="Cost Estimate - Road works (R4).xlsx",
                       section=c.source_sheet, quote="Labour Cess @ 1%")],
            action="Recompute the cess on the corrected civil cost.",
            values={"stated": c.labour_cess, "expected": expected},
        ))
    return r


@rule("R005", "GST is not 18% of the cess-inclusive civil cost", "B")
def r005_gst(f: BundleFacts) -> CheckResult:
    r = CheckResult("R005")
    c = f.cost
    if not c or c.gst is None or c.total_a is None:
        r.ran = False
        r.skipped_reason = "GST base not available"
        return r
    r.checked = 1
    expected = c.total_a * 0.18
    diff = c.gst - expected
    if abs(diff) > max(1.0, expected * 0.001):
        r.observations.append(_obs(
            "R005", "Major", "GST is not 18.00% of the cess-inclusive civil cost",
            f"GST is stated as Rs {c.gst:,.2f}; 18% of Rs {c.total_a:,.2f} is "
            f"Rs {expected:,.2f}.",
            [SourceRef(doc_id="cost", doc_name="Cost Estimate - Road works (R4).xlsx",
                       section=c.source_sheet, quote="GST @ 18% on Civil Cost")],
            action="Recompute GST on the correct base.",
            values={"stated": c.gst, "expected": expected},
        ))
    return r


# --------------------------------------------------------------------------
# C. Technical schedule validation
# --------------------------------------------------------------------------

@rule("R006", "Structure inventory does not match the stated count", "C")
def r006_counts(f: BundleFacts) -> CheckResult:
    r = CheckResult("R006")
    actual = {}
    for s in f.structures_existing:
        actual[s.kind] = actual.get(s.kind, 0) + 1

    compared = 0
    for kind, stated in f.stated_counts.items():
        if kind not in actual:
            continue
        compared += 1
        if actual[kind] != stated:
            sample = [s for s in f.structures_existing if s.kind == kind][:3]
            r.observations.append(_obs(
                "R006", "Major",
                f"Stated count of {kind.replace('_', ' ').lower()}s does not match the inventory",
                f"Schedule-A Annex-I summary states {stated} {kind.replace('_',' ').lower()}(s); "
                f"the accompanying inventory lists {actual[kind]}. Difference: "
                f"{actual[kind] - stated:+d}.",
                [s.source for s in sample] or
                [SourceRef(doc_id="schA", doc_name="Schedule A (NH-753B).pdf",
                           section="Annex-I structure summary")],
                action="Reconcile the summary table with the structure inventory; the count "
                       "drives BOQ quantities and the construction schedule.",
                values={"stated": stated, "actual": actual[kind], "kind": kind},
            ))
    r.checked = compared
    return r


@rule("R007", "Structure lies outside the project extent", "C")
def r007_extent(f: BundleFacts) -> CheckResult:
    r = CheckResult("R007")
    if not f.design_extent:
        r.ran = False
        r.skipped_reason = "design extent not found"
        return r
    lo, hi = f.design_extent
    n = 0
    for s in f.structures_design:
        n += 1
        if not (lo <= s.chainage <= hi):
            r.observations.append(_obs(
                "R007", "Major", "Structure chainage falls outside the project extent",
                f"{s.kind} at design chainage {fmt(s.chainage)} lies outside the project "
                f"extent {fmt(lo)} to {fmt(hi)}.",
                [s.source], action="Correct the chainage or the stated project extent.",
                values={"chainage": s.chainage, "extent": [lo, hi]},
            ))
    r.checked = n
    return r


@rule("R008", "Duplicate structure chainage within a schedule", "C")
def r008_duplicates(f: BundleFacts) -> CheckResult:
    r = CheckResult("R008")
    seen = {}
    n = 0
    for s in f.structures_design:
        n += 1
        key = (s.kind, s.chainage)
        if key in seen:
            r.observations.append(_obs(
                "R008", "Major", "Two structures of the same type share a chainage",
                f"{s.kind} appears twice at design chainage {fmt(s.chainage)} "
                f"(rows {seen[key].source.row} and {s.source.row}).",
                [seen[key].source, s.source],
                action="Confirm whether these are separate structures or a duplicated row.",
                values={"kind": s.kind, "chainage": s.chainage},
            ))
        else:
            seen[key] = s
    r.checked = n
    return r


@rule("R009", "Underpass clearance or span differs from the stated requirement", "C")
def r009_clearance(f: BundleFacts) -> CheckResult:
    r = CheckResult("R009")
    if not f.clearance_spec:
        r.ran = False
        r.skipped_reason = "clearance requirement table not found"
        return r
    n = 0
    for s in f.structures_design:
        spec = f.clearance_spec.get(s.kind)
        if not spec:
            continue
        vert, horiz = spec
        n += 1
        if s.clearance_m is not None and s.clearance_m + 1e-6 < vert:
            r.observations.append(_obs(
                "R009", "Major", f"{s.kind} vertical clearance below the stated requirement",
                f"{s.kind} at {fmt(s.chainage)} provides {s.clearance_m} m vertical clearance; "
                f"Schedule-B §2.6.2 requires {vert} m for a {s.kind}.",
                [s.source],
                code_ref="Schedule-B §2.6.2 (lateral and vertical clearance at underpasses)",
                action="Increase the vertical clearance or seek a documented relaxation.",
                values={"actual": s.clearance_m, "required": vert},
            ))
        if s.span_m is not None and s.span_m + 1e-6 < horiz:
            r.observations.append(_obs(
                "R009", "Major", f"{s.kind} horizontal clearance below the stated requirement",
                f"{s.kind} at {fmt(s.chainage)} provides {s.span_m} m clear span; "
                f"Schedule-B §2.6.2 requires {horiz} m horizontal clearance.",
                [s.source],
                code_ref="Schedule-B §2.6.2",
                action="Revise the span arrangement or seek a documented relaxation.",
                values={"actual": s.span_m, "required": horiz},
            ))
    r.checked = n
    return r


@rule("R010", "Span arrangement does not equal the stated total length", "C")
def r010_span_math(f: BundleFacts) -> CheckResult:
    r = CheckResult("R010")
    n = 0
    for s in f.structures_design:
        # Only structures that print an explicit total-length column can be
        # checked here. The underpass tables do not, and their roadway-width
        # cell must never be mistaken for a length.
        if s.stated_len_m is None or s.total_len_m is None:
            continue
        n += 1
        if abs(s.stated_len_m - s.total_len_m) > 0.5:
            r.observations.append(_obs(
                "R010", "Critical", "Span arrangement and total length disagree",
                f"{s.kind} at {fmt(s.chainage)}: span arrangement '{s.span_arr}' totals "
                f"{s.total_len_m:g} m, but the schedule states {s.stated_len_m:g} m "
                f"(difference {s.stated_len_m - s.total_len_m:+.2f} m).",
                [s.source], action="Correct the span arrangement or the total length.",
                values={"computed": s.total_len_m, "stated": s.stated_len_m},
            ))
    r.checked = n
    return r


# --------------------------------------------------------------------------
# D. Geometric validation
# --------------------------------------------------------------------------

@rule("R011", "Horizontal curve radius is below the IRC minimum", "D")
def r011_curve_radius(f: BundleFacts) -> CheckResult:
    r = CheckResult("R011")
    if not f.curves:
        r.ran = False
        r.skipped_reason = "horizontal alignment model not available"
        return r
    n = 0
    for c in f.curves:
        if c.radius_m is None or c.min_radius_m is None:
            continue
        n += 1
        if c.radius_m + 1e-6 < c.min_radius_m:
            speed = f" at {c.speed_kmh:g} km/h" if c.speed_kmh else ""
            r.observations.append(_obs(
                "R011", "Critical",
                "Horizontal curve radius is below the IRC minimum radius",
                f"Curve {c.no} has a design radius of {c.radius_m:.3f} m against a minimum "
                f"radius of {c.min_radius_m:.3f} m for the applicable design speed"
                f"{speed} ({c.code_table or 'IRC table'}). The curve is under-designed by "
                f"{c.min_radius_m - c.radius_m:.3f} m.",
                [SourceRef(doc_id="curves", doc_name="Curve Reports NH-753B.xlsx",
                           section="HCR Data", row=None,
                           quote=f"Curve {c.no}: R={c.radius_m:.3f} m, "
                                 f"IRC min={c.min_radius_m:.3f} m ({c.code_table})")],
                code_ref=c.code_table or "IRC:SP:84-2019 minimum radius",
                action="Increase the radius, reduce the design speed for this section, or "
                       "record a justified relaxation.",
                values={"radius": c.radius_m, "min_radius": c.min_radius_m},
            ))
    r.checked = n
    return r


@rule("R015", "Vertical curve K value is below the IRC minimum", "D")
def r015_vertical_curve(f: BundleFacts) -> CheckResult:
    from ..extract.bundle import _criterion

    r = CheckResult("R015")
    if not f.vcurves or not f.k_values:
        r.ran = False
        r.skipped_reason = "vertical alignment model or K-value table not available"
        return r
    n = 0
    for v in f.vcurves:
        speed = int(round(v.speed_kmh))
        table = f.k_values.get(speed)
        if not table:
            continue
        crit = _criterion(v.ctype, v.sight)
        required = table.get(crit)
        if required is None:
            continue
        n += 1
        if v.k_value + 1e-6 < required:
            r.observations.append(_obs(
                "R015", "Major",
                f"{v.ctype.title()} curve K value is below the IRC minimum",
                f"Vertical curve at {v.station} ({v.ctype}, {v.sight or 'SSD'}) has "
                f"K = {v.k_value:.3f} at {speed} km/h; the DPR's own IRC K-value table "
                f"requires {required:.3f} for the {crit} criterion. Deficit "
                f"{required - v.k_value:.3f}.",
                [SourceRef(doc_id="curves", doc_name="Curve Reports NH-753B.xlsx",
                           section="VCR", row=None,
                           quote=f"{v.station} {v.ctype} K={v.k_value:.3f} "
                                 f"({speed} km/h, {v.sight})")],
                code_ref=f"IRC K-value table, {crit} sight distance, {speed} km/h",
                action="Lengthen the vertical curve or reduce the design speed locally.",
                values={"k": v.k_value, "required": required, "criterion": crit},
            ))
    r.checked = n
    return r


# --------------------------------------------------------------------------
# E. Documentation consistency
# --------------------------------------------------------------------------

@rule("R012", "Two-laning manual cited for a four-laning project", "E")
def r012_wrong_manual(f: BundleFacts) -> CheckResult:
    r = CheckResult("R012", checked=1)
    norm = [(lbl.replace(" ", "").upper(), ref) for lbl, ref in f.standards_citations]
    sp73 = [(l, ref) for l, ref in norm if "SP:73" in l]
    sp84 = [(l, ref) for l, ref in norm if "SP:84" in l]
    if not (sp73 and sp84):
        return r
    schb = f.ds.by_name("Schedule B")
    four_lane = bool(schb and re.search(r"2-lane to 4-lane|2-lane to 4-Lane|Four Lanning|four-lan",
                                        schb.full_text[:6000], re.I))
    if not four_lane:
        return r
    r.observations.append(_obs(
        "R012", "Major",
        "Schedule-D designates the two-laning manual as 'the manual' in a four-laning project",
        "Schedule-D clause 2(a) refers to IRC:SP:73-2018 (Manual of Specifications and "
        "Standards for Two Laning with Paved Shoulder) as 'the manual', while Annexure-I to "
        "Schedule-D requires IRC:SP:84-2019 (Manual for Four Laning). The project is a "
        "2-lane to 4-lane upgrade, so clause 2(a) cites the wrong manual; wherever the two "
        "manuals differ, the governing geometric requirement is ambiguous.",
        [sp73[0][1], sp84[0][1]],
        code_ref="IRC:SP:84-2019 vs IRC:SP:73-2018",
        action="Correct Schedule-D clause 2(a) to cite IRC:SP:84-2019 and delete the "
               "two-laning reference.",
        values={"cited": "IRC:SP:73-2018", "required": "IRC:SP:84-2019"},
    ))
    return r


@rule("R013", "Design and existing lengths are not reconciled", "E")
def r013_length(f: BundleFacts) -> CheckResult:
    r = CheckResult("R013", checked=1)
    if not (f.design_extent and f.existing_extent and f.stated_length_km):
        r.ran = False
        r.skipped_reason = "extent or stated length not available"
        return r
    design_km = (f.design_extent[1] - f.design_extent[0]) / 1000
    exist_km = (f.existing_extent[1] - f.existing_extent[0]) / 1000
    if abs(design_km - exist_km) < 0.005:
        return r
    delta = exist_km - design_km
    doc = f.ds.by_name("Schedule A")
    ref = SourceRef(doc_id=doc.doc_id, doc_name=doc.name, page=2,
                    section="Annex-I (Schedule-A) §1",
                    quote=f"length of {f.stated_length_km} km (from km "
                          f"{fmt(f.existing_extent[0])} to km {fmt(f.existing_extent[1])})")
    r.observations.append(_obs(
        "R013", "Advisory",
        "Design length and existing length differ, and the difference is not reconciled",
        f"The design extent {fmt(f.design_extent[0])} to {fmt(f.design_extent[1])} is "
        f"{design_km:.3f} km, while Annex-I states {f.stated_length_km:.3f} km over the "
        f"existing extent {fmt(f.existing_extent[0])} to {fmt(f.existing_extent[1])} "
        f"({exist_km:.3f} km). The {delta*1000:.0f} m difference is consistent with the "
        f"lengthening of the Dediapada bypass, but the bundle provides no reconciliation and "
        f"Appendix A-IV is empty.",
        [ref],
        action="State which length governs payment and confirm the difference against the "
               "realignment schedule.",
        confidence=0.9,
        values={"design_km": design_km, "existing_km": exist_km, "delta_m": delta * 1000},
    ))
    return r


@rule("R016", "Clearance requirement omits a structure class that is built", "A")
def r016_pup_clearance(f: BundleFacts) -> CheckResult:
    r = CheckResult("R016")
    if not f.clearance_spec:
        r.ran = False
        r.skipped_reason = "clearance requirement table not found"
        return r
    built = {}
    for s in f.structures_design:
        built.setdefault(s.kind, []).append(s)
    missing = [k for k in built if k not in f.clearance_spec
               and k in ("VUP", "LVUP", "SVUP", "PUP", "VOP")]
    if not missing:
        return r
    r.checked = len(built)
    for kind in missing:
        items = built[kind]
        vals = sorted({s.clearance_m for s in items if s.clearance_m is not None})
        doc = f.ds.by_name("Schedule B")
        ref = SourceRef(doc_id=doc.doc_id, doc_name=doc.name, page=7,
                        section="§2.6.2 minimum vertical and horizontal clearance",
                        quote="minimum vertical and horizontal clearance at the vehicular underpasses")
        r.observations.append(_obs(
            "R016", "Major",
            f"Clearance requirement is not stated for {kind}, which the design builds",
            f"Schedule-B §2.6.2 tabulates minimum vertical and horizontal clearance for "
            f"{', '.join(sorted(f.clearance_spec))} only, yet Schedule-B also provides "
            f"{len(items)} {kind}(s) at a vertical clearance of "
            f"{', '.join(f'{v:g} m' for v in vals) or 'an unstated value'}. No requirement "
            f"is stated against which those structures can be checked.",
            [ref] + [s.source for s in items[:2]],
            code_ref="Schedule-B §2.6.2",
            action=f"Add a {kind} row to the §2.6.2 clearance table stating the required "
                   f"vertical and horizontal clearance.",
            values={"kind": kind, "count": len(items), "clearance": vals},
        ))
    return r


@rule("R017", "Road length table does not sum to its stated total", "B")
def r017_road_totals(f: BundleFacts) -> CheckResult:
    r = CheckResult("R017")
    n = 0
    for kind, rt in f.road_tables.items():
        if rt.stated_total is None or not rt.rows:
            continue
        n += 1
        if abs(rt.summed_total - rt.stated_total) > 0.5:
            r.observations.append(_obs(
                "R017", "Critical",
                f"{kind.replace('_', ' ').title()} lengths do not sum to the stated total",
                f"The {len(rt.rows)} {kind.replace('_',' ').lower()} entries sum to "
                f"{rt.summed_total:,.2f} m, but the schedule states a total of "
                f"{rt.stated_total:,.2f} m (difference "
                f"{rt.summed_total - rt.stated_total:+,.2f} m).",
                [rt.rows[0].source],
                action="Correct the individual lengths or the stated total.",
                values={"summed": rt.summed_total, "stated": rt.stated_total},
            ))
    r.checked = n
    return r



@rule("R018", "TCS schedule does not cover the project extent", "C")
def r018_tcs_coverage(f: BundleFacts) -> CheckResult:
    r = CheckResult("R018")
    if not f.tcs_entries or not f.design_extent:
        r.ran = False
        r.skipped_reason = "TCS schedule or design extent not available"
        return r
    lo, hi = f.design_extent
    first_start = f.tcs_entries[0].start
    last_end = f.tcs_entries[-1].end
    n = len(f.tcs_entries)
    gaps = []
    if first_start > lo:
        gaps.append(("start", lo, first_start, first_start - lo))
    if last_end < hi:
        gaps.append(("end", last_end, hi, hi - last_end))
    prev = f.tcs_entries[0].end
    for e in f.tcs_entries[1:]:
        if e.start > prev:
            gaps.append(("internal", prev, e.start, e.start - prev))
        prev = max(prev, e.end)

    r.checked = n
    if gaps:
        detail = "; ".join(
            "{}: {} to {} ({} m)".format(g[0], fmt(g[1]), fmt(g[2]), g[3])
            for g in gaps
        )
        r.observations.append(_obs(
            "R018", "Major",
            "Typical Cross Section schedule leaves part of the project without an assigned TCS",
            "The TCS schedule contains {} entries covering {} to {} ({:.3f} km), "
            "but the project extent is {} to {} ({:.3f} km). Uncovered sections: {}. "
            "Those sections have no assigned cross section, drainage or pavement width.".format(
                n, fmt(f.tcs_entries[0].start), fmt(f.tcs_entries[-1].end),
                (last_end - first_start) / 1000.0, fmt(lo), fmt(hi),
                (hi - lo) / 1000.0, detail),
            [SourceRef(doc_id="cost", doc_name="Cost Estimate - Road works (R4).xlsx",
                       section="TCS Schedule",
                       quote="first entry {}, last entry {}".format(
                           fmt(first_start), fmt(last_end)))],
            code_ref="Schedule-B section 1.1 (typical cross section) / TCS Schedule",
            action="Extend the TCS schedule to cover the full extent, or state which "
                   "standard TCS applies to the uncovered sections.",
            values={"covered_km": (last_end - first_start) / 1000.0,
                    "extent_km": (hi - lo) / 1000.0, "gaps": gaps},
        ))
    return r


@rule("R019", "Sharp curve is not demonstrably improved to 80 km/h", "D")
def r019_sharp_curve_speed(f: BundleFacts) -> CheckResult:
    r = CheckResult("R019")
    if not f.sharp_curves or not f.curves:
        r.ran = False
        r.skipped_reason = "sharp curve list or alignment model not available"
        return r
    r.checked = len(f.sharp_curves)
    slow = [c for c in f.curves if c.speed_kmh is not None and c.speed_kmh < 80]
    if slow:
        r.observations.append(_obs(
            "R019", "Advisory",
            "Some horizontal curves are designed for less than 80 km/h",
            "{} of {} horizontal curve elements carry a design speed below 80 km/h. "
            "Schedule-B lists {} sharp curves requiring improvement to at least "
            "80 km/h; each of those locations should be checked against the "
            "alignment model to confirm the improvement is delivered.".format(
                len(slow), len(f.curves), len(f.sharp_curves)),
            [SourceRef(doc_id="curves", doc_name="Curve Reports NH-753B.xlsx",
                       section="HCR Data",
                       quote="{} curves below 80 km/h".format(len(slow)))],
            code_ref="Schedule-B sharp curve improvement requirement (>= 80 km/h)",
            action="Cross-check each Schedule-B sharp curve chainage against the "
                   "alignment model and confirm the design speed is at least 80 km/h.",
            confidence=0.7,
            values={"slow_curves": len(slow), "total_curves": len(f.curves),
                    "sharp_curves": len(f.sharp_curves)},
        ))
    return r


@rule("R014", "Same structure class has unexplained width variation", "E")
def r014_pup_widths(f: BundleFacts) -> CheckResult:
    r = CheckResult("R014")
    pups = f.design_structures_of("PUP")
    widths = [(s.width_m, s) for s in pups if s.width_m]
    if len(widths) < 3:
        r.ran = False
        r.skipped_reason = "not enough PUP rows with a roadway width"
        return r
    vals = [w for w, _ in widths]
    lo, hi = min(vals), max(vals)
    r.checked = len(vals)
    if hi - lo > 10.0:
        extremes = [s for w, s in widths if w in (lo, hi)][:2]
        r.observations.append(_obs(
            "R014", "Minor",
            "Pedestrian/cattle underpass roadway widths vary without a stated basis",
            f"{len(vals)} cattle/pedestrian underpasses carry roadway widths from {lo:.2f} m "
            f"to {hi:.2f} m with no stated basis for the variation. For the same structure "
            f"class this should follow the crossed road's width; the {hi:.2f} m entry is "
            f"{hi/lo:.1f} times the narrowest.",
            [s.source for s in extremes],
            action="State the crossed-road width against each PUP, or correct the outlier.",
            confidence=0.75,
            values={"min": lo, "max": hi},
        ))
    return r


# --------------------------------------------------------------------------
# Runner
# --------------------------------------------------------------------------

def run_audit(f: BundleFacts) -> AuditResult:
    result = AuditResult(facts=f)
    for rule_id, title, area, fn in RULES:
        try:
            res = fn(f)
        except Exception as exc:  # a broken rule must never kill the audit
            res = CheckResult(rule_id, ran=False, skipped_reason=f"{type(exc).__name__}: {exc}")
        result.outcomes.append(res)
        result.observations.extend(res.observations)
    result.observations.sort(key=lambda o: o.sort_key())
    return result


def rule_catalogue() -> list[dict]:
    return [{"rule_id": rid, "title": t, "area": a} for rid, t, a, _ in RULES]
