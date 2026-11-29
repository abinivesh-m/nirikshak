"""Review memo generation.

Three renderings of the same AuditResult:

  * JSON    -- machine-readable, used by the UI and by the accuracy harness
  * Markdown -- for the repository and for pasting into a ticket
  * DOCX    -- the review memorandum an officer can circulate

The memo is deliberately explicit that every finding is machine-generated and
requires officer confirmation. That is a requirement of the brief, and it is
also the honest framing.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Optional

from .models import SEVERITY_HELP, SEVERITY_ORDER
from .ingest.chainage import fmt


SEVERITY_COLOUR = {
    "Critical": "C00000",
    "Major": "C55A11",
    "Minor": "806000",
    "Advisory": "1F4E79",
}


def to_json(result, *, indent: int = 2) -> str:
    return json.dumps(result.to_dict(), indent=indent, ensure_ascii=False)


def _project_line(facts) -> str:
    bits = []
    if facts.design_extent:
        bits.append(
            f"Design chainage {fmt(facts.design_extent[0])} to {fmt(facts.design_extent[1])}"
        )
        if facts.design_length_km:
            bits.append(f"{facts.design_length_km:.3f} km")
    if facts.stated_length_km:
        bits.append(f"stated length {facts.stated_length_km:.3f} km")
    return " · ".join(bits) if bits else "extent not determined"


def to_markdown(result, *, title: str = "DPR Review Memorandum") -> str:
    f = result.facts
    counts = result.counts
    lines = [
        f"# {title}",
        "",
        f"**Project:** {_project_line(f)}",
        "",
        f"**Generated:** {date.today().isoformat()}  ",
        f"**Engine:** NIRIKSHAK deterministic rule engine  ",
        f"**Rules run:** {result.rules_run} &nbsp;·&nbsp; "
        f"**Checks passed:** {result.checks_passed} &nbsp;·&nbsp; "
        f"**Observations:** {len(result.observations)}",
        "",
        "> Every observation below is machine-generated and is an aid to the reviewing",
        "> officer, not a substitute for their judgement. Each carries a document, page",
        "> and the extracted value it is based on, so it can be checked directly.",
        "",
        "## Summary",
        "",
        "| Severity | Count | Meaning |",
        "| --- | ---: | --- |",
    ]
    for sev in ("Critical", "Major", "Minor", "Advisory"):
        lines.append(f"| {sev} | {counts.get(sev, 0)} | {SEVERITY_HELP[sev]} |")

    lines += ["", "## Check coverage", "",
              "| Rule | Area | Checked | Result |", "| --- | --- | ---: | --- |"]
    from .rules.engine import rule_catalogue
    area_of = {r["rule_id"]: r["area"] for r in rule_catalogue()}
    area_name = {"A": "Completeness", "B": "Arithmetic", "C": "Technical schedules",
                 "D": "Geometry", "E": "Consistency"}
    for o in result.outcomes:
        status = "skipped" if not o.ran else ("**finding**" if o.observations else "pass")
        area = area_name.get(area_of.get(o.rule_id, ""), "—")
        lines.append(f"| {o.rule_id} | {area} | {o.checked} | {status} |")

    lines += ["", "## Observations", ""]
    for i, ob in enumerate(result.observations, 1):
        lines += [
            f"### {i}. [{ob.severity}] {ob.title}",
            "",
            f"**Rule:** {ob.rule_id} &nbsp;·&nbsp; **Confidence:** {ob.confidence:.0%}  ",
            f"**Fingerprint:** `{ob.fingerprint()}`",
            "",
            ob.finding,
            "",
        ]
        if ob.code_ref:
            lines += [f"**Code / requirement:** {ob.code_ref}", ""]
        lines += ["**Evidence:**", ""]
        for e in ob.evidence:
            lines.append(f"- {e.label()}")
            if e.quote:
                lines.append(f"  > {e.quote}")
        if ob.suggested_action:
            lines += ["", f"**Suggested action:** {ob.suggested_action}"]
        lines += ["", "---", ""]

    lines += [
        "## Limitations",
        "",
        "- The engine reviews the documents supplied in the bundle. A requirement that is",
        "  met but not documented cannot be credited.",
        "- Text extracted from scanned or drawing sheets is not interpreted geometrically.",
        "- Findings are limited to the rule set applied; absence of a finding is not",
        "  evidence of compliance in areas no rule covers.",
        "",
    ]
    return "\n".join(lines)


def to_docx(result, path: str, *, title: str = "DPR Review Memorandum") -> str:
    """Write the review memo as a Word document."""
    from docx import Document
    from docx.shared import Pt, RGBColor, Cm
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement

    f = result.facts
    counts = result.counts
    doc = Document()

    # page + base style
    for section in doc.sections:
        section.top_margin = Cm(2.0)
        section.bottom_margin = Cm(2.0)
        section.left_margin = Cm(2.2)
        section.right_margin = Cm(2.2)
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)
    normal.paragraph_format.space_after = Pt(6)

    def shade(cell, hex_fill: str) -> None:
        tc_pr = cell._tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), hex_fill)
        tc_pr.append(shd)

    def heading(text: str, size: int = 13, colour: str = "1F3864") -> None:
        p = doc.add_paragraph()
        run = p.add_run(text)
        run.bold = True
        run.font.size = Pt(size)
        run.font.color.rgb = RGBColor.from_string(colour)
        p.paragraph_format.space_before = Pt(14)
        p.paragraph_format.space_after = Pt(6)

    # ---- title block -----------------------------------------------------
    t = doc.add_paragraph()
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = t.add_run("NIRIKSHAK")
    r.bold = True
    r.font.size = Pt(22)
    r.font.color.rgb = RGBColor.from_string("1F3864")
    s = doc.add_paragraph()
    s.alignment = WD_ALIGN_PARAGRAPH.CENTER
    rs = s.add_run(title)
    rs.font.size = Pt(13)
    rs.font.color.rgb = RGBColor.from_string("404040")
    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    rsub = sub.add_run("Every observation, with its evidence.")
    rsub.italic = True
    rsub.font.size = Pt(10)
    rsub.font.color.rgb = RGBColor.from_string("808080")

    meta = doc.add_table(rows=0, cols=2)
    meta.style = "Table Grid"
    meta.alignment = WD_TABLE_ALIGNMENT.CENTER
    rows = [
        ("Project", _project_line(f)),
        ("Bundle", f"{len(f.ds)} documents · {f.ds.total_pages} pages"),
        ("Rules run", f"{result.rules_run} of 17"),
        ("Checks passed", str(result.checks_passed)),
        ("Observations", f"{len(result.observations)} "
                         f"(Critical {counts.get('Critical', 0)}, "
                         f"Major {counts.get('Major', 0)}, "
                         f"Minor {counts.get('Minor', 0)}, "
                         f"Advisory {counts.get('Advisory', 0)})"),
        ("Generated", date.today().isoformat()),
    ]
    for k, v in rows:
        cells = meta.add_row().cells
        cells[0].text = k
        cells[1].text = v
        for run in cells[0].paragraphs[0].runs:
            run.bold = True
        shade(cells[0], "F2F2F2")

    # ---- scope -----------------------------------------------------------
    heading("1. Scope and method")
    doc.add_paragraph(
        "This memorandum records the findings of a deterministic review of the draft "
        "Detailed Project Report bundle supplied for the project named above. The review "
        "extracts structured facts from the technical schedules, the cost estimate and the "
        "alignment model, then applies named checks to those facts."
    )
    doc.add_paragraph(
        "No language model is used to decide whether a requirement is met. Every verdict "
        "is produced by arithmetic, a stated threshold, or a comparison between two "
        "documents in the bundle. A language model is used only to phrase the finding for "
        "the reader, and every phrase it writes is constrained to values already extracted "
        "from the bundle."
    )
    note = doc.add_paragraph()
    rn = note.add_run(
        "Every observation is machine-generated and requires confirmation by the "
        "reviewing officer before it is acted upon."
    )
    rn.bold = True
    rn.font.color.rgb = RGBColor.from_string("C00000")

    # ---- summary ---------------------------------------------------------
    heading("2. Summary by severity")
    table = doc.add_table(rows=1, cols=3)
    table.style = "Table Grid"
    hdr = table.rows[0].cells
    for i, text in enumerate(("Severity", "Count", "Meaning")):
        hdr[i].text = ""
        run = hdr[i].paragraphs[0].add_run(text)
        run.bold = True
        run.font.color.rgb = RGBColor.from_string("FFFFFF")
        shade(hdr[i], "1F3864")
    for sev in ("Critical", "Major", "Minor", "Advisory"):
        cells = table.add_row().cells
        cells[0].text = sev
        cells[1].text = str(counts.get(sev, 0))
        cells[2].text = SEVERITY_HELP[sev]
        for run in cells[0].paragraphs[0].runs:
            run.bold = True
            run.font.color.rgb = RGBColor.from_string(SEVERITY_COLOUR[sev])

    # ---- coverage --------------------------------------------------------
    heading("3. Check coverage")
    doc.add_paragraph(
        "A check that passes is as important as one that finds a defect: it records that "
        "the point was examined. The table lists every check, how many items it examined, "
        "and its result."
    )
    cov = doc.add_table(rows=1, cols=4)
    cov.style = "Table Grid"
    hdr = cov.rows[0].cells
    for i, text in enumerate(("Rule", "Check", "Items", "Result")):
        hdr[i].text = ""
        run = hdr[i].paragraphs[0].add_run(text)
        run.bold = True
        run.font.color.rgb = RGBColor.from_string("FFFFFF")
        shade(hdr[i], "1F3864")

    from .rules.engine import rule_catalogue
    titles = {r["rule_id"]: r["title"] for r in rule_catalogue()}
    for o in result.outcomes:
        cells = cov.add_row().cells
        cells[0].text = o.rule_id
        cells[1].text = titles.get(o.rule_id, "")
        cells[2].text = str(o.checked) if o.ran else "—"
        if not o.ran:
            cells[3].text = "skipped"
        elif o.observations:
            cells[3].text = f"{len(o.observations)} finding(s)"
            shade(cells[3], "FCE4D6")
        else:
            cells[3].text = "pass"
            shade(cells[3], "E2EFDA")

    # ---- observations ----------------------------------------------------
    heading("4. Observations")
    if not result.observations:
        doc.add_paragraph("No observations were raised by the checks applied.")

    for i, ob in enumerate(result.observations, 1):
        p = doc.add_paragraph()
        run = p.add_run(f"{i}. {ob.title}")
        run.bold = True
        run.font.size = Pt(11.5)
        p.paragraph_format.space_before = Pt(12)

        tag = doc.add_paragraph()
        rt = tag.add_run(f"  {ob.severity.upper()}  ")
        rt.bold = True
        rt.font.color.rgb = RGBColor.from_string("FFFFFF")
        rt.font.size = Pt(8.5)
        # highlight just the severity word
        tag_run = tag.runs[0]
        rpr = tag_run._element.get_or_add_rPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:fill"), SEVERITY_COLOUR[ob.severity])
        rpr.append(shd)
        meta_run = tag.add_run(
            f"  Rule {ob.rule_id} · Confidence {ob.confidence:.0%} · "
            f"Fingerprint {ob.fingerprint()}"
        )
        meta_run.font.size = Pt(8.5)
        meta_run.font.color.rgb = RGBColor.from_string("808080")

        doc.add_paragraph(ob.finding)

        if ob.code_ref:
            cp = doc.add_paragraph()
            rc = cp.add_run("Requirement: ")
            rc.bold = True
            cp.add_run(ob.code_ref)

        ep = doc.add_paragraph()
        re_ = ep.add_run("Evidence")
        re_.bold = True
        re_.font.size = Pt(10)
        for e in ob.evidence:
            bullet = doc.add_paragraph(style="List Bullet")
            bullet.add_run(e.label())
            if e.quote:
                q = doc.add_paragraph(style="List Bullet 2")
                rq = q.add_run(f"“{e.quote}”")
                rq.italic = True
                rq.font.size = Pt(9)
                rq.font.color.rgb = RGBColor.from_string("595959")

        if ob.suggested_action:
            ap = doc.add_paragraph()
            ra = ap.add_run("Suggested action: ")
            ra.bold = True
            ap.add_run(ob.suggested_action)

    # ---- limitations -----------------------------------------------------
    heading("5. Limitations")
    for text in (
        "The review covers the documents present in the bundle. A requirement that is "
        "met but not documented cannot be credited.",
        "Text extracted from scanned sheets and drawings is not interpreted "
        "geometrically; drawings are used for page-level evidence only.",
        "Findings are limited to the checks listed in section 3. The absence of a "
        "finding is not evidence of compliance in an area no check covers.",
        "Values are taken as printed. Where a document is internally inconsistent, the "
        "inconsistency is reported rather than resolved.",
    ):
        doc.add_paragraph(text, style="List Bullet")

    # ---- sign-off --------------------------------------------------------
    heading("6. Officer review")
    doc.add_paragraph(
        "Each observation above should be confirmed, rejected with a reason, or marked "
        "for further information. The engine's role ends at presenting the evidence."
    )
    sign = doc.add_table(rows=4, cols=2)
    sign.style = "Table Grid"
    for row, (k, v) in enumerate((
        ("Reviewed by", ""),
        ("Designation", ""),
        ("Date", ""),
        ("Signature", ""),
    )):
        sign.rows[row].cells[0].text = k
        sign.rows[row].cells[1].text = v
        for run in sign.rows[row].cells[0].paragraphs[0].runs:
            run.bold = True
        shade(sign.rows[row].cells[0], "F2F2F2")

    doc.save(path)
    return path
