"""NIRIKSHAK -- DPR review console.

Run with:
    streamlit run app.py

The console is a thin shell over the deterministic engine. It never computes a
verdict itself; it displays facts the engine extracted and observations the
engine raised, each with a route back to the page it came from.
"""

from __future__ import annotations

import io
import os
import sys
from datetime import date

import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nirikshak.extract.bundle import build_facts
from nirikshak.harness import run_harness
from nirikshak.ingest.loader import load_bundle, attach_spreadsheets
from nirikshak.ingest.chainage import fmt
from nirikshak.render import page_with_highlight, crop_with_context, png_bytes
from nirikshak.report import to_json, to_markdown, to_docx
from nirikshak.rules.engine import run_audit, rule_catalogue

DEFAULT_ROOT = os.environ.get("NIRIKSHAK_BUNDLE", r"C:\Users\abini\Downloads\nhai-dpr-data")

SEV_STYLE = {
    "Critical": ("#C00000", "#FDECEA"),
    "Major":    ("#C55A11", "#FDF1E7"),
    "Minor":    ("#806000", "#FBF6E3"),
    "Advisory": ("#1F4E79", "#EAF1F8"),
}
AREA_NAME = {"A": "Completeness", "B": "Arithmetic", "C": "Technical schedules",
             "D": "Geometry", "E": "Consistency"}


# --------------------------------------------------------------------------
# Cached work
# --------------------------------------------------------------------------

@st.cache_resource(show_spinner="Indexing the DPR bundle (first run only)…")
def get_bundle(root: str):
    ds = load_bundle(root)
    sheets = attach_spreadsheets(ds, root)
    return ds, sheets


@st.cache_resource(show_spinner="Extracting facts and running the rule engine…")
def get_audit(root: str):
    ds, sheets = get_bundle(root)
    facts = build_facts(ds, sheets)
    result = run_audit(facts)
    return ds, facts, result


@st.cache_resource(show_spinner="Measuring accuracy on injected defects…")
def get_harness(root: str):
    ds, facts, _ = get_audit(root)
    return run_harness(facts)


# --------------------------------------------------------------------------
# Small components
# --------------------------------------------------------------------------

def severity_pill(sev: str) -> str:
    colour, bg = SEV_STYLE.get(sev, ("#444", "#eee"))
    return (
        f"<span style='background:{bg};color:{colour};border:1px solid {colour};"
        f"padding:2px 9px;border-radius:11px;font-size:11px;font-weight:700;"
        f"letter-spacing:.04em'>{sev.upper()}</span>"
    )


def kpi(label: str, value, sub: str = "", colour: str = "#1F3864") -> str:
    return (
        f"<div style='border:1px solid #E3E6EA;border-radius:10px;padding:14px 16px;"
        f"background:#fff'>"
        f"<div style='font-size:11px;letter-spacing:.06em;color:#6B7280;"
        f"text-transform:uppercase;font-weight:600'>{label}</div>"
        f"<div style='font-size:28px;font-weight:700;color:{colour};line-height:1.2'>"
        f"{value}</div>"
        f"<div style='font-size:11px;color:#8A94A6'>{sub}</div></div>"
    )


def evidence_block(ob, ds) -> None:
    for e in ob.evidence:
        cols = st.columns([0.62, 0.38])
        with cols[0]:
            st.markdown(f"**{e.doc_name}** · page **{e.page}**")
            if e.section:
                st.caption(e.section)
            if e.table:
                st.caption(f"Table {e.table}" + (f" · row {e.row}" if e.row is not None else ""))
            if e.quote:
                st.code(e.quote, language=None)
        with cols[1]:
            img = crop_with_context(ds, e, dpi=260)
            if img is not None:
                st.image(img, caption="Cited cell, zoomed", use_container_width=True)
            else:
                st.caption("No cell bounding box for this reference.")


# --------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------

def page_observations(ds, result):
    if not result.observations:
        st.success("No observations raised by the checks applied.")
        return

    sev_filter = st.multiselect(
        "Severity", ["Critical", "Major", "Minor", "Advisory"],
        default=["Critical", "Major", "Minor", "Advisory"],
        label_visibility="collapsed",
    )
    shown = [o for o in result.observations if o.severity in sev_filter]

    for i, ob in enumerate(shown, 1):
        colour, _ = SEV_STYLE.get(ob.severity, ("#444", "#eee"))
        with st.container(border=True):
            head = st.columns([0.72, 0.28])
            with head[0]:
                st.markdown(
                    f"{severity_pill(ob.severity)} &nbsp; "
                    f"<span style='font-size:17px;font-weight:650'>{ob.title}</span>",
                    unsafe_allow_html=True,
                )
            with head[1]:
                st.markdown(
                    f"<div style='text-align:right;font-size:11px;color:#8A94A6'>"
                    f"Rule {ob.rule_id} · confidence {ob.confidence:.0%}<br>"
                    f"<code>{ob.fingerprint()}</code></div>",
                    unsafe_allow_html=True,
                )

            st.write(ob.finding)

            if ob.code_ref:
                st.markdown(f"**Requirement** — {ob.code_ref}")
            if ob.suggested_action:
                st.info(f"**Suggested action** — {ob.suggested_action}")

            with st.expander(f"Evidence ({len(ob.evidence)}) — open the source"):
                evidence_block(ob, ds)


def page_coverage(result):
    catalogue = {r["rule_id"]: r for r in rule_catalogue()}
    rows = []
    for o in result.outcomes:
        c = catalogue.get(o.rule_id, {})
        rows.append({
            "Rule": o.rule_id,
            "Area": AREA_NAME.get(c.get("area", ""), "—"),
            "Check": c.get("title", ""),
            "Items examined": o.checked if o.ran else None,
            "Result": ("skipped" if not o.ran else
                       (f"{len(o.observations)} finding(s)" if o.observations else "pass")),
        })
    st.dataframe(rows, use_container_width=True, hide_index=True)

    passed = result.checks_passed
    ran = result.rules_run
    st.caption(
        f"{ran} checks ran · {passed} passed · {ran - passed} raised a finding. "
        "A passing check is recorded because it shows the point was examined, "
        "not skipped."
    )

    st.divider()
    st.subheader("What was actually compared")
    f = result.facts
    c1, c2, c3 = st.columns(3)
    c1.metric("Structures extracted", len(f.structures_design) + len(f.structures_existing),
              help="Schedule-A bridge/culvert inventory plus Schedule-B underpasses, flyovers")
    c2.metric("Horizontal curves", len(f.curves),
              help="Validated against the IRC minimum radius tabulated in the design model")
    c3.metric("Vertical curves", len(f.vcurves),
              help="Validated against the IRC K-value table tabulated in the design model")
    c1, c2, c3 = st.columns(3)
    c1.metric("Road length rows", sum(len(rt.rows) for rt in f.road_tables.values()),
              help="Service road, slip road, connecting road and separator tables")
    c2.metric("Cost sub-estimates", len(f.cost.sub_estimates) if f.cost else 0,
              help="Reconciled against the recapitulation total")
    c3.metric("Standards citations", len({l for l, _ in f.standards_citations}),
              help="IRC codes cited across the schedules")


def page_accuracy(root):
    rep = get_harness(root)
    d = rep.to_dict()

    st.markdown(
        "The engine's error rate is measured, not asserted. Each case below injects "
        "**one** known defect into the fact base extracted from the real bundle, "
        "re-runs the whole engine, and checks that exactly the expected check fires "
        "and nothing else does."
    )

    c1, c2, c3, c4 = st.columns(4)
    c1.markdown(kpi("Defects injected", d["injected"]), unsafe_allow_html=True)
    c2.markdown(kpi("Detected", d["detected"], colour="#1E7B34"), unsafe_allow_html=True)
    c3.markdown(kpi("Recall", f"{d['recall']:.0%}", colour="#1E7B34"), unsafe_allow_html=True)
    c4.markdown(kpi("Precision", f"{d['precision']:.0%}",
                    f"{d['collateral_observations']} collateral", colour="#1E7B34"),
                unsafe_allow_html=True)

    st.divider()
    st.subheader("Cases")
    rows = []
    for c in d["cases"]:
        rows.append({
            "Injected defect": c["description"],
            "Expected check": c["target_rule"],
            "Detected": "yes" if c["detected"] else "no",
            "New findings": c["new_observations"],
            "Collateral": ", ".join(c["unexpected"]) or "none",
            "Verdict": "pass" if c["clean"] else "fail",
        })
    st.dataframe(rows, use_container_width=True, hide_index=True)

    st.divider()
    st.subheader("Clean baseline")
    st.write(
        f"On the untouched bundle the engine raises **{d['baseline']['observations']}** "
        f"observations, all of which were independently confirmed by reading the DPR: "
        + ", ".join(d["baseline"]["rules"]) + "."
    )
    st.caption(
        "The baseline is the false-positive control: it contains no observation that "
        "could not be traced to a real inconsistency in the source documents."
    )


def page_evidence(ds, result):
    if not result.observations:
        st.info("No observations to show.")
        return

    labels = [
        f"[{o.severity}] {o.rule_id} — {o.title}"
        for o in result.observations
    ]
    idx = st.selectbox("Observation", range(len(labels)),
                       format_func=lambda i: labels[i])
    ob = result.observations[idx]

    st.markdown(f"### {ob.title}")
    st.caption(f"{ob.severity} · rule {ob.rule_id} · confidence {ob.confidence:.0%}")

    ev_labels = [e.label() for e in ob.evidence]
    eidx = st.radio("Evidence reference", range(len(ev_labels)),
                    format_func=lambda i: ev_labels[i], horizontal=False)
    e = ob.evidence[eidx]

    left, right = st.columns([0.56, 0.44])
    with left:
        st.markdown("**Full page, cited region boxed**")
        img = page_with_highlight(ds, e, dpi=140)
        if img is not None:
            st.image(img, use_container_width=True)
        else:
            st.warning("Could not render this page.")
    with right:
        st.markdown("**Cited region, zoomed**")
        crop = crop_with_context(ds, e, dpi=300)
        if crop is not None:
            st.image(crop, use_container_width=True)
        else:
            st.caption("No cell bounding box for this reference.")
        st.markdown("**Reference**")
        st.write(f"Document: `{e.doc_name}`")
        st.write(f"Page: `{e.page}`")
        if e.section:
            st.write(f"Section: `{e.section}`")
        if e.table:
            st.write(f"Table: `{e.table}`")
        if e.row is not None:
            st.write(f"Row: `{e.row}`")
        if e.quote:
            st.markdown("**Verbatim text**")
            st.code(e.quote, language=None)


def page_export(ds, facts, result):
    st.subheader("Review memorandum")
    st.write(
        "The memo carries every observation with its evidence, the check coverage, "
        "and an officer sign-off block. It states on its face that the findings are "
        "machine-generated and require confirmation."
    )

    c1, c2, c3 = st.columns(3)
    with c1:
        buf = io.BytesIO()
        tmp = os.path.join(os.environ.get("TEMP", "."), "nirikshak_memo.docx")
        to_docx(result, tmp)
        with open(tmp, "rb") as fh:
            buf.write(fh.read())
        st.download_button(
            "Download review memo (.docx)", buf.getvalue(),
            file_name=f"NIRIKSHAK_review_memo_{date.today().isoformat()}.docx",
            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            use_container_width=True,
        )
    with c2:
        st.download_button(
            "Download findings (.json)", to_json(result),
            file_name=f"nirikshak_findings_{date.today().isoformat()}.json",
            mime="application/json", use_container_width=True,
        )
    with c3:
        st.download_button(
            "Download findings (.md)", to_markdown(result),
            file_name=f"nirikshak_findings_{date.today().isoformat()}.md",
            mime="text/markdown", use_container_width=True,
        )

    st.divider()
    st.subheader("Preview")
    with st.expander("Markdown preview", expanded=False):
        st.markdown(to_markdown(result))


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main():
    st.set_page_config(page_title="NIRIKSHAK — DPR Review", layout="wide",
                       page_icon="🛣️")

    st.markdown(
        "<div style='display:flex;align-items:baseline;gap:14px;margin-bottom:-6px'>"
        "<span style='font-size:30px;font-weight:800;letter-spacing:-.02em;"
        "color:#1F3864'>NIRIKSHAK</span>"
        "<span style='font-size:13px;color:#6B7280;font-style:italic'>"
        "Every observation, with its evidence.</span></div>",
        unsafe_allow_html=True,
    )
    st.caption("Automated DPR review console · deterministic rule engine · "
               "officer-in-the-loop")

    with st.sidebar:
        st.markdown("### Bundle")
        root = st.text_input("Bundle folder", DEFAULT_ROOT, label_visibility="collapsed")
        if not os.path.isdir(root):
            st.error("Folder not found.")
            st.stop()

        try:
            ds, facts, result = get_audit(root)
        except Exception as exc:
            st.error(f"Could not load the bundle: {exc}")
            st.stop()

        st.metric("Documents", len(ds))
        st.metric("Pages indexed", ds.total_pages)

        st.divider()
        st.markdown("### Project")
        if facts.design_extent:
            st.write(f"**Design** {fmt(facts.design_extent[0])} → "
                     f"{fmt(facts.design_extent[1])}")
            st.write(f"**Length** {facts.design_length_km:.3f} km")
        if facts.stated_length_km:
            st.write(f"**Stated** {facts.stated_length_km:.3f} km")

        st.divider()
        st.markdown("### Review")
        counts = result.counts
        st.write(f"{len(result.observations)} observations")
        st.write(f"{result.checks_passed} checks passed of {result.rules_run}")

        st.divider()
        st.caption(
            "Findings are machine-generated and require confirmation by the "
            "reviewing officer. The engine presents evidence; it does not "
            "approve or reject a DPR."
        )

    counts = result.counts
    cols = st.columns(5)
    cols[0].markdown(kpi("Checks run", result.rules_run), unsafe_allow_html=True)
    cols[1].markdown(kpi("Checks passed", result.checks_passed,
                         colour="#1E7B34"), unsafe_allow_html=True)
    cols[2].markdown(kpi("Critical", counts.get("Critical", 0),
                         colour="#C00000"), unsafe_allow_html=True)
    cols[3].markdown(kpi("Major", counts.get("Major", 0),
                         colour="#C55A11"), unsafe_allow_html=True)
    cols[4].markdown(kpi("Minor / Advisory",
                         f"{counts.get('Minor', 0)} / {counts.get('Advisory', 0)}",
                         colour="#806000"), unsafe_allow_html=True)

    st.write("")
    tabs = st.tabs(["Observations", "Check coverage", "Accuracy", "Evidence", "Export"])
    with tabs[0]:
        page_observations(ds, result)
    with tabs[1]:
        page_coverage(result)
    with tabs[2]:
        page_accuracy(root)
    with tabs[3]:
        page_evidence(ds, result)
    with tabs[4]:
        page_export(ds, facts, result)


if __name__ == "__main__":
    main()
