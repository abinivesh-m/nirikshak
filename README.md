# NIRIKSHAK — Automated DPR Review for NHAI

> **Every observation, with its evidence.**

NIRIKSHAK is a working prototype for the NHAI Innovation Hackathon 8.0 problem
statement *"Automated Review of Detailed Project Reports (DPRs) for National
Highways"*. It reads a DPR bundle, extracts its structured facts, and runs a
deterministic rule engine over them. Every finding it produces carries the
document, page, table, row, extracted value, the requirement it was checked
against, and a suggested compliance action.

It is **not** a document chatbot. A chatbot answers questions; NIRIKSHAK
produces an auditable review memorandum.

---

## The differentiator

Most submissions will be a RAG bot over the DPR text. That fails the rubric's
reliability and explainability demands, because a language model cannot be
audited on a verdict.

NIRIKSHAK separates two things that are usually conflated:

| Layer | What it does | Can it hallucinate? |
| --- | --- | --- |
| **Extraction** | Regex, table geometry, arithmetic. Turns the bundle into typed facts, each with a `SourceRef`. | No |
| **Rules** | Pure functions of the facts. Each rule either emits an observation with evidence or passes. | No |
| **Narration** | Phrases the finding for the officer. Constrained to values already extracted. | Only wording |

Verdicts are decided by arithmetic, stated thresholds and cross-document
comparison. A language model never decides whether a requirement is met.

## Measured accuracy

The engine's error rate is measured, not asserted. Twelve known defects were
injected one at a time into the fact base extracted from the real bundle, and
the engine re-run:

| Metric | Value |
| --- | --- |
| Defects injected | 12 |
| Detected | 12 |
| **Recall** | **100.0 %** |
| Collateral observations | 0 |
| **Precision** | **100.0 %** |

The clean baseline is itself the false-positive control: on the untouched bundle
the engine raises six observations, all of which were independently confirmed by
reading the DPR. A passing check is recorded as a pass so that an officer can
see the point was examined rather than skipped.

## What the engine found in the sample bundle

Project: NH-753B, GJ/MH Border–Sagbara–Dediapada–Netrang, 2-lane → 4-lane
with paved shoulder, HAM, Gujarat. Design chainage 116+670 to 172+900.

| # | Severity | Finding |
| --- | --- | --- |
| 1 | Major | Appendix A-IV (Design Chainage corresponding to Existing Chainage) is empty — no structure recorded on an existing-chainage basis can be reconciled with the design schedules. |
| 2 | Major | Schedule-A Annex-I states 20 minor bridges; the accompanying inventory lists 21. |
| 3 | Major | Schedule-D clause 2(a) cites IRC:SP:73-2018 (two-laning manual) as "the manual" in a four-laning project; Annexure-I requires IRC:SP:84-2019. |
| 4 | Major | Schedule-B §2.6.2 tabulates clearance for VUP/LVUP/SVUP only, yet 12 PUPs are built at 3.00 m with no stated requirement. |
| 5 | Minor | 12 cattle/pedestrian underpasses carry roadway widths from 11.00 m to 30.00 m with no stated basis for the variation. |
| 6 | Advisory | Design length 56.230 km vs stated length 56.355 km — a 125 m difference that is not reconciled, and Appendix A-IV is empty. |

## What the engine validated (passes)

- Cost: 13 sub-estimates sum exactly to the recapitulation total (Rs 790,07,95,909);
  labour cess is exactly 1.00 %; GST is exactly 18.00 %.
- 100 horizontal curves vs the IRC minimum radius tabulated in the design model: 0 violations.
- 130 vertical curves vs the IRC K-value table: 0 violations.
- Flyover span arrangements (9×30 = 270 m; 4×30+4×35+4×30 = 380 m) match the stated total lengths.
- Service road (6165 m), slip road (23840 m) and separator (6905 m) totals reconcile exactly.
- Minor-bridge inventory: no duplicate chainages; all 33 structures lie inside the project extent.
- Underpass clearances: all 19 VUP/LVUP structures meet the stated 5.50/4.00 m requirements.
- Required schedule set (A, B, C, D) present.

## Architecture

```
  PDFs + xlsx  ──►  loader.py  ──►  DocumentSet (pages, tables, bboxes)
        │
        ▼
  chainage.py  ──►  normalised metres (116+670, 118/745, Km 172.900)
        │
        ▼
  extract/bundle.py  ──►  BundleFacts  (typed, every value has a SourceRef)
        │
        ▼
  rules/engine.py  ──►  AuditResult  (observations + check outcomes)
        │
        ▼
  render.py  ──►  page image with cited region boxed
  report.py  ──►  JSON / Markdown / DOCX memo
  harness.py ──►  injected-defect accuracy (recall / precision)
        │
        ▼
  app.py (Streamlit)  ·  run.py (CLI)
```

The `SourceRef` is the audit trail: `doc_name · page · section · table · row`,
plus a verbatim quote and, where available, the cell bounding box so the
reviewer can click an observation and land on the exact cell in the PDF.

## Rule catalogue (19 checks)

| Area | ID | Check |
| --- | --- | --- |
| Completeness | R001 | Chainage correspondence appendix (A-IV) is empty |
| Completeness | R002 | Required schedule set (A, B, C, D) present |
| Completeness | R016 | Clearance requirement omits a structure class that is built |
| Completeness | R018 | TCS schedule does not cover the project extent |
| Arithmetic | R003 | Cost sub-estimates do not sum to the stated civil cost |
| Arithmetic | R004 | Labour cess is not 1.00 % of civil cost |
| Arithmetic | R005 | GST is not 18.00 % of the cess-inclusive civil cost |
| Arithmetic | R017 | Road length table does not sum to its stated total |
| Technical schedules | R006 | Structure inventory does not match the stated count |
| Technical schedules | R007 | Structure lies outside the project extent |
| Technical schedules | R008 | Duplicate structure chainage within a schedule |
| Technical schedules | R009 | Underpass clearance or span below the stated requirement |
| Technical schedules | R010 | Span arrangement does not equal the stated total length |
| Geometry | R011 | Horizontal curve radius below the IRC minimum |
| Geometry | R015 | Vertical curve K value below the IRC minimum |
| Geometry | R019 | Sharp curve not demonstrably improved to 80 km/h |
| Consistency | R012 | Two-laning manual cited for a four-laning project |
| Consistency | R013 | Design and existing lengths not reconciled |
| Consistency | R014 | Same structure class has unexplained width variation |

## Run it

```bash
# install
pip install pymupdf streamlit python-docx reportlab pillow pandas openpyxl

# headless review + memo + accuracy report
python run.py

# interactive console
streamlit run app.py
```

The bundle path defaults to the sample data folder. Override with
`--bundle PATH` or the `NIRIKSHAK_BUNDLE` environment variable.

## Demo script (90 seconds)

1. Open the console. Show the KPI bar: 19 checks run, 12 passed, 7 observations.
2. Observations tab — the four Major findings, each with its evidence.
3. Evidence tab — click the IRC:SP:73 finding; the PDF opens at page 1 with the
   cited clause boxed, then the zoomed crop.
4. Check coverage tab — 100 horizontal curves and 130 vertical curves validated,
   cost reconciled to the rupee.
5. Accuracy tab — 11/11 injected defects, 100 % recall, 100 % precision, 0 collateral.
6. Export tab — download the review memorandum (.docx) and open it.

## Limitations (stated honestly)

- The engine reviews the documents supplied. A requirement that is met but not
  documented cannot be credited.
- Scanned sheets and drawings are used for page-level evidence only; their
  geometry is not interpreted.
- Findings are limited to the checks listed above. Absence of a finding is not
  evidence of compliance in an area no check covers.
- Values are taken as printed. Where a document is internally inconsistent, the
  inconsistency is reported rather than resolved.

## Repository layout

```
nirikshak/
  models.py            SourceRef / Fact / Observation / CheckResult
  ingest/              bundle loader (cached), chainage normalisation
  extract/             typed fact extraction (bundle, tables)
  rules/               deterministic rule engine (17 rules)
  render.py            page image with cited region boxed
  report.py            JSON / Markdown / DOCX memo
  harness.py           injected-defect accuracy measurement
app.py                 Streamlit console
run.py                 CLI entry point
```

## Contacts

NHAI hackathon contacts: amitmunjal@nhai.org, sharadsingh@nhai.org.
Registration: https://hackathon.nhai.org/Hackathon/ (proposal .zip/.rar, max 25 MB).

---

*NIRIKSHAK — assist, never replace, the reviewing officer.*
