"""Command-line entry point for NIRIKSHAK.

Usage:
    python run.py                          # runs on the default bundle
    python run.py --bundle PATH --out OUT  # custom bundle / output folder
    python run.py --no-harness             # skip the accuracy measurement
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nirikshak.extract.bundle import build_facts
from nirikshak.harness import run_harness
from nirikshak.ingest.loader import load_bundle, attach_spreadsheets
from nirikshak.report import to_docx, to_json, to_markdown
from nirikshak.rules.engine import run_audit


DEFAULT_BUNDLE = r"C:\Users\abini\Downloads\nhai-dpr-data"
DEFAULT_OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "outputs")


def main() -> int:
    ap = argparse.ArgumentParser(description="NIRIKSHAK DPR review engine")
    ap.add_argument("--bundle", default=DEFAULT_BUNDLE,
                    help="folder containing the DPR bundle (PDFs + xlsx)")
    ap.add_argument("--out", default=DEFAULT_OUT, help="output folder")
    ap.add_argument("--no-harness", action="store_true",
                    help="skip the injected-defect accuracy measurement")
    args = ap.parse_args()

    if not os.path.isdir(args.bundle):
        print(f"bundle folder not found: {args.bundle}", file=sys.stderr)
        return 2

    os.makedirs(args.out, exist_ok=True)

    print("[1/4] Loading bundle …")
    ds = load_bundle(args.bundle)
    sheets = attach_spreadsheets(ds, args.bundle)
    print(f"       {len(ds)} documents, {ds.total_pages} pages")

    print("[2/4] Extracting facts …")
    facts = build_facts(ds, sheets)
    print(f"       structures={len(facts.structures_design) + len(facts.structures_existing)} "
          f"curves={len(facts.curves)}/{len(facts.vcurves)} "
          f"road_rows={sum(len(r.rows) for r in facts.road_tables.values())}")

    print("[3/4] Running rule engine …")
    result = run_audit(facts)
    print(f"       rules={result.rules_run} passed={result.checks_passed} "
          f"observations={len(result.observations)} "
          f"counts={result.counts}")

    # write artefacts
    json_path = os.path.join(args.out, "findings.json")
    md_path = os.path.join(args.out, "findings.md")
    docx_path = os.path.join(args.out, "review_memo.docx")
    with open(json_path, "w", encoding="utf-8") as fh:
        fh.write(to_json(result))
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(to_markdown(result))
    to_docx(result, docx_path)
    print(f"       wrote {json_path}")
    print(f"       wrote {md_path}")
    print(f"       wrote {docx_path}")

    print("[4/4] Accuracy measurement …")
    if args.no_harness:
        print("       skipped (--no-harness)")
    else:
        rep = run_harness(facts)
        acc_path = os.path.join(args.out, "accuracy.json")
        with open(acc_path, "w", encoding="utf-8") as fh:
            json.dump(rep.to_dict(), fh, indent=2)
        print(f"       injected={rep.injected} detected={rep.detected} "
              f"recall={rep.recall:.1%} precision={rep.precision:.1%} "
              f"collateral={rep.collateral}")
        print(f"       wrote {acc_path}")

    print("\nDone.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
