"""Write the final tracking-number files from raw/resolved_auto.json.

Usage:
    python ocr/export_numbers.py [output_basename]

Outputs (under ../output/):
    <basename>.txt  one tracking number per line, document order
    <basename>.csv  page,row,tracking_number,method,flagged_for_review
"""
import csv
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SOURCE = os.path.join(HERE, "raw", "resolved_auto.json")
DEFAULT_BASE = "PTM-20261119-0231_52pages_numbers"


def main():
    base = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_BASE
    rows = json.load(open(SOURCE, encoding="utf-8"))
    out_dir = os.path.join(ROOT, "output")
    os.makedirs(out_dir, exist_ok=True)

    with open(os.path.join(out_dir, base + ".txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(r["num"] for r in rows) + "\n")

    with open(os.path.join(out_dir, base + ".csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["page", "row", "tracking_number", "method", "flagged_for_review"])
        for r in rows:
            w.writerow([r["p"], r["r"], r["num"], r["method"], "yes" if r.get("flagged") else ""])

    print("wrote", len(rows), "numbers to", out_dir)


if __name__ == "__main__":
    main()
