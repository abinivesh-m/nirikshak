# NIRIKSHAK — Concept Note

**NHAI Innovation Hackathon 8.0 — Automated Review of Detailed Project Reports
(DPRs) for National Highway projects**

Team leader: Abinivesh M · Email: abinivesh.1203@gmail.com · Solo submission

---

## 1. Problem

A DPR for a National Highway is a bundle of 10–15 documents (main report,
technical schedules A–D, cost estimate, alignment model, pavement design,
traffic survey) that must agree with each other and with the IRC/MoRTH codes.
Review today is manual, takes weeks, and is inconsistent. The brief asks for a
system that detects inconsistencies, missing information, technical
non-compliance and documentation errors, with **every observation linked to its
evidence** (document, chapter, page, table/drawing reference, extracted value,
code clause, suggested action) and **classified by severity**.

## 2. Approach

NIRIKSHAK treats a DPR as a bundle of documents that must agree with each
other, and separates three concerns:

1. **Extraction** — deterministic. Regex, table geometry and arithmetic turn
   the bundle into typed facts. Every fact carries a `SourceRef`
   (doc, page, section, table, row, verbatim quote, cell bbox). No model is
   involved, so nothing can hallucinate.
2. **Rules** — deterministic. Pure functions of the facts. Each rule either
   emits an observation with evidence, or records a pass. A language model never
   decides whether a requirement is met.
3. **Narration** — the only place a model may appear, and only to phrase a
   finding already decided by the rule, constrained to extracted values.

This directly answers the rubric's reliability and explainability demands, and
the brief's requirement that the tool assist, not replace, NHAI officers: every
finding is marked machine-generated and requires officer confirmation.

## 3. Sample bundle

NH-753B, GJ/MH Border–Sagbara–Dediapada–Netrang, 2-lane → 4-lane with paved
shoulder, HAM, Gujarat. Design chainage 116+670 to 172+900. 11 documents,
650 pages, 166 tables, 15 cost-estimate sheets.

## 4. What it found (7 observations)

1. **Major** — Appendix A-IV (Design Chainage corresponding to Existing
   Chainage) is empty. No structure recorded on an existing-chainage basis can be
   reconciled with the design schedules.
2. **Major** — Schedule-A Annex-I states 20 minor bridges; the inventory lists 21.
3. **Major** — Schedule-D clause 2(a) cites IRC:SP:73-2018 (two-laning manual)
   as "the manual" in a four-laning project; Annexure-I requires IRC:SP:84-2019.
4. **Major** — Schedule-B §2.6.2 tabulates clearance for VUP/LVUP/SVUP only, yet
   12 PUPs are built at 3.00 m with no stated requirement.
5. **Major** — The TCS schedule covers only 136+100 to 170+823 (34.7 km) but
   the project extent is 116+670 to 172+900 (56.2 km) — 19.4 km at the start
   and 2.1 km at the end have no assigned cross section.
6. **Minor** — 12 cattle/pedestrian underpasses carry roadway widths from 11.00 m
   to 30.00 m with no stated basis.
7. **Advisory** — Design length 56.230 km vs stated length 56.355 km (125 m),
   unreconciled, with Appendix A-IV empty.

## 5. What it validated (passes recorded, not skipped)

Cost: 13 sub-estimates sum exactly to the recapitulation total
(Rs 790,07,95,909); labour cess exactly 1.00 %; GST exactly 18.00 %.
100 horizontal curves vs the IRC minimum radius: 0 violations.
130 vertical curves vs the IRC K-value table: 0 violations.
Flyover span arrangements (9×30 = 270 m; 4×30+4×35+4×30 = 380 m) match the
stated totals. Service road (6165 m), slip road (23840 m) and separator (6905 m)
totals reconcile. All 33 structures lie inside the project extent; no duplicate
chainages; all underpass clearances meet the stated requirements. TCS schedule
has no internal gaps or overlaps.

## 6. Measured accuracy

12 known defects were injected one at a time into the extracted fact base and
the engine re-run. Result: **12/12 detected, 0 collateral observations,
100 % recall, 100 % precision.** The clean baseline (7 observations) is the
false-positive control.

## 7. Deliverables

- Working prototype: Streamlit console + CLI (`app.py`, `run.py`).
- Sample outputs: `outputs/findings.json`, `findings.md`, `review_memo.docx`,
  `accuracy.json`, plus per-observation page images with the cited cell boxed.
- Technical documentation: this note, `README.md` (architecture, rule catalogue,
  limitations), and the rule catalogue embedded in the code.
- Source code: Python, runs on a laptop with no external service.

## 8. Scalability and sustainability

- Stateless per bundle: drop in a new DPR folder and run. No database, no
  training, no API keys.
- Extraction is cached to disk and invalidated on file change; a 650-page
  bundle indexes in ~3 minutes the first time and is instant afterwards.
- Rules are pure functions of facts, so adding a check is adding a function.
  The rule set is a Python module, version-controllable and reviewable.
- Free to deploy (Streamlit Community Cloud / any Python host). Solo build.

## 9. Why this is not "a general-purpose document chatbot"

A chatbot answers questions and cannot be audited on a verdict. NIRIKSHAK
produces a review memorandum in which every observation is traceable to a
document, page, table, row, extracted value, requirement and suggested action,
with the cited region highlighted in the source PDF. That is what an NHAI
officer needs to act on a finding.

---

NIRIKSHAK — assist, never replace, the reviewing officer.
Abinivesh M · abinivesh.1203@gmail.com
