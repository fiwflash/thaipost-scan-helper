"""Collect S10-valid readings per row and pick the best increasing sequence.

Every page of the manifest lists barcodes in ascending order, so we combine
multi-pass OCR candidates with a DP that maximises total source support under
strictly increasing order.  Rows without a trustworthy reading are left for the
row-level fallback/visual review.
"""
import json
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(__file__))
import normalize as N

ROOT = os.path.dirname(__file__)
RAW = os.path.join(ROOT, "raw")


def near(items, cy, tol=16.0):
    if not items:
        return None
    b = min(items, key=lambda it: abs(it["cy"] - cy))
    return b if abs(b["cy"] - cy) <= tol else None


def build_rows():
    raw = json.load(open(os.path.join(RAW, "ocr_raw.json"), encoding="utf-8"))["pages"]
    s1 = json.load(open(os.path.join(RAW, "strip_s1.json"), encoding="utf-8"))["pages"]
    s2 = json.load(open(os.path.join(RAW, "strip_s2.json"), encoding="utf-8"))["pages"]
    row_rec = json.load(open(os.path.join(RAW, "row_rec.json"), encoding="utf-8"))["targets"]
    targets = {(t["page"], t["row"]): t for t in row_rec}
    _, rows = N.first_pass(os.path.join(RAW, "ocr_raw.json"))

    allrows = []
    for pno in sorted(rows):
        for ri, it in enumerate(rows[pno], 1):
            sup = defaultdict(list)
            reads = []
            for pn, pg in (("full", raw), ("s1", s1), ("s2", s2)):
                d = near(pg[str(pno)]["items"], it["cy"])
                if d:
                    reads.append({"src": pn, "text": d["text"], "score": round(float(d["score"]), 3)})
                    hits = N.solve_text(d["text"])
                    if hits:
                        h = hits[0]
                        sup[N.format_number(h["digits"])].append({"src": pn, "text": d["text"],
                                                                    "start": h["start"], "pen": h["pen"]})
            t = targets.get((pno, ri))
            if t:
                for r in t["rec"]:
                    reads.append({"src": r["model"], "text": r["text"], "score": r["score"]})
                    hits = N.solve_text(r["text"])
                    if hits:
                        h = hits[0]
                        sup[N.format_number(h["digits"])].append({"src": r["model"], "text": r["text"],
                                                                    "start": h["start"], "pen": h["pen"]})
            allrows.append({"p": pno, "r": ri, "cy": it["cy"], "sup": dict(sup), "reads": reads})
    return allrows


def solve_sequence(allrows):
    states = {0: (0, None, None)}  # last_value -> (total_weight, prev_key, picked_num_or_None)
    back = []
    for row in allrows:
        cands = [(int(num[2:11]), len(srcs), num) for num, srcs in row["sup"].items()]
        new = {}
        for k, (w, _pk, _pick) in states.items():
            if k not in new or w > new[k][0]:
                new[k] = (w, k, None)  # skip this row
        for numval, wt, num in cands:
            bestw = None
            bestkey = None
            for k, (w, _pk, _pick) in states.items():
                if k < numval and (bestw is None or w > bestw or (w == bestw and k > bestkey)):
                    bestw = w
                    bestkey = k
            if bestw is not None:
                nw = bestw + wt
                if numval not in new or nw > new[numval][0] or (nw == new[numval][0] and bestkey > new[numval][1]):
                    new[numval] = (nw, bestkey, num)
        states = new
        back.append(new)
    cur = max(states.items(), key=lambda kv: (kv[1][0], kv[0]))[0]
    chosen = [None] * len(allrows)
    for idx in range(len(allrows) - 1, -1, -1):
        w, prev_key, pick = back[idx][cur]
        chosen[idx] = pick
        cur = prev_key
    return chosen


def main():
    allrows = build_rows()
    chosen = solve_sequence(allrows)
    for row, pick in zip(allrows, chosen):
        row["chosen"] = pick
    sel = sum(1 for r in allrows if r["chosen"])
    print("rows:", len(allrows), "selected:", sel, "still without chosen:", len(allrows) - sel)
    skipped = []
    switched = []
    for row in allrows:
        cands = sorted(row["sup"].items(), key=lambda kv: -len(kv[1]))
        top = cands[0][0] if cands else None
        if row["chosen"] and top and row["chosen"] != top:
            switched.append((row["p"], row["r"], row["chosen"], top, {k: len(v) for k, v in row["sup"].items()}))
        if not row["chosen"] and top:
            skipped.append((row["p"], row["r"], top, {k: len(v) for k, v in row["sup"].items()}))
    print("switched from top-support candidate:", len(switched))
    for x in switched:
        print("  SW", x)
    print("valid candidate exists but left unpicked:", len(skipped))
    for x in skipped:
        print("  SK", x)
    prev = 0
    bad = 0
    for row in allrows:
        if row["chosen"]:
            v = int(row["chosen"][2:11])
            if v <= prev:
                bad += 1
            prev = v
    print("monotonic violations among chosen:", bad)
    nov = [(r["p"], r["r"]) for r in allrows if not r["chosen"]]
    print("without chosen:", len(nov), nov)
    with open(os.path.join(RAW, "sequence_dp.json"), "w", encoding="utf-8") as f:
        json.dump([{k: r[k] for k in ("p", "r", "cy", "chosen", "sup", "reads")} for r in allrows], f, ensure_ascii=False)


if __name__ == "__main__":
    main()
