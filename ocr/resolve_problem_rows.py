"""Resolve weak/conflicting OCR rows using S10 validity, local order and OCR similarity.

Input : raw/ocr_raw.json, raw/strip_s1.json, raw/strip_s2.json, raw/row_rec.json
Output: raw/resolved_auto.json  (every row with chosen number + confidence info)

Method:
- Trust rows with >=2 sources agreeing on a checksum-valid reading, except
  anchors that break the ascending order inside a page segment.
- Between trusted anchors only a small range of S10-valid numbers is possible.
  Rank those by character similarity to all OCR reads of that row, add a bonus
  for readings that were already checksum-valid, and pick the cheapest
  increasing assignment (DP) for each gap.
- Ambiguous/low-margin choices stay flagged for visual review.
"""
import json
import os
import re
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(__file__))
import normalize as N

ROOT = os.path.dirname(__file__)
RAW = os.path.join(ROOT, "raw")
MAX_SPAN = 5000
TOP_K = 80

# seg1 ends at row 16 because rows 17-25 of page 51 belong to an earlier
# barcode block (BP128528xxx) and break ascending order.
SPLIT_5x = {(51, 17)}


def load_rows():
    rows = json.load(open(os.path.join(RAW, "sequence_dp.json"), encoding="utf-8"))
    for r in rows:
        r["sup"] = {k: list(v) for k, v in r["sup"].items()}
    return rows


def top_info(row):
    if not row["sup"]:
        return None, 0
    top = max(row["sup"].items(), key=lambda kv: len(kv[1]))
    return top[0], len(top[1])


def digit_windows(text):
    s = text.replace(":", "1").replace(";", "1").replace(")", "1").replace(">", "1")
    s = re.sub(r"[^A-Za-z0-9]", "", s).upper()
    wins = []
    for st in range(0, max(0, len(s) - 8)):
        w = s[st:st + 9]
        cost = 0.0
        ok = True
        for ch in w:
            if ch.isdigit():
                pass
            elif ch in N.CHAR_TO_DIGIT:
                cost += 0.8
            elif ch == "C":
                cost += 1.0
            elif ch in "/<≤-":
                cost += 1.4
            else:
                ok = False
                break
        if ok:
            wins.append((st, cost, w))
    return wins


def num_cost(digits, row):
    total = 0.0
    for rd in row["reads"]:
        wins = digit_windows(rd["text"])
        if not wins:
            total += 8.0
            continue
        best = 99.0
        for st, base, w in wins:
            d = 0.0
            for a, b in zip(digits, w):
                if b == a:
                    continue
                if b in N.CHAR_TO_DIGIT and str(N.CHAR_TO_DIGIT[b]) == a:
                    d += 0.5
                elif b == "C" and a == "0":
                    d += 0.7
                else:
                    d += 0.8
            d += base + 0.12 * abs(st - 2)
            best = min(best, d)
        total += best
    # bonus if an OCR decode produced this exact number
    if row["sup"]:
        for num, srcs in row["sup"].items():
            v = num[2:11]
            if v == digits:
                total -= 3.0 * len(srcs)
    return total


def valid_between(lo, hi, limit_span=MAX_SPAN):
    """All S10-valid 9-digit values v with lo < v < hi (None = open bound)."""
    if lo is None and hi is None:
        return []
    if lo is None:
        lo = hi - limit_span
    if hi is None:
        hi = lo + limit_span
    out = []
    for serial in range(max(0, lo // 10 - 1), hi // 10 + 2):
        sd = "%08d" % serial
        if len(sd) != 8:
            continue
        v = serial * 10 + N.check_digit(sd)
        if lo < v < hi:
            out.append(v)
    return out


def main():
    rows = load_rows()
    key_to_idx = {(r["p"], r["r"]): i for i, r in enumerate(rows)}

    # Initial trusted anchors: unique checksum-valid candidate with >=2 sources.
    anchor = {}
    for i, row in enumerate(rows):
        if len(row["sup"]) == 1:
            num, srcs = next(iter(row["sup"].items()))
            if len(srcs) >= 2:
                anchor[i] = int(num[2:11])
    # Flag anchors that break ascending order within each page (split page 51).
    segs = []
    cur = []
    for i, row in enumerate(rows):
        if cur and ((row["p"], row["r"]) in SPLIT_5x or row["p"] != rows[cur[-1]]["p"]):
            segs.append(cur)
            cur = []
        cur.append(i)
    segs.append(cur)
    flagged = set()
    for seg in segs:
        aks = [i for i in seg if i in anchor]
        changed = True
        while changed:
            changed = False
            vals = [anchor[i] for i in aks if i not in flagged]
            # compare consecutive unflagged anchors only
            prev = None
            for i in aks:
                if i in flagged:
                    continue
                if prev is not None and anchor[i] <= anchor[prev]:
                    flagged.add(prev)
                    flagged.add(i)
                    changed = True
                prev = i
    fixed = {i: v for i, v in anchor.items() if i not in flagged}

    resolved = {}
    for i, v in fixed.items():
        resolved[i] = {"val": v, "method": "anchor", "cost": 0.0, "margin": None, "bounds": None}

    review = []
    for seg in segs:
        fixed_idx = [i for i in seg if i in fixed]
        # Gaps: before first, between fixed, after last
        boundaries = []
        for pos, fi in enumerate(fixed_idx):
            prev_i = fixed_idx[pos - 1] if pos > 0 else None
            next_i = fi
            inner = [i for i in seg if (prev_i is None or i > prev_i) and i < next_i]
            if inner:
                boundaries.append((inner, fixed[prev_i] if prev_i is not None else None, fixed[next_i]))
        if fixed_idx:
            last = fixed_idx[-1]
            inner = [i for i in seg if i > last]
            if inner:
                boundaries.append((inner, fixed[last], None))
        else:
            boundaries.append(([i for i in seg], None, None))

        for inner, lo, hi in boundaries:
            # Candidate lists per row
            cand_lists = []
            for i in inner:
                row = rows[i]
                vals = valid_between(lo, hi)
                scored = []
                for v in vals:
                    digits = "%09d" % v
                    c = num_cost(digits, row)
                    scored.append((c, v))
                scored.sort()
                cand_lists.append(scored[:TOP_K])
            # DP for strictly increasing assignment across 'inner'
            # state: (last_val) -> (total_cost, prev_val, choice_val)
            states = {None: (0.0, None, None)}
            back = []
            for idx_in, row_i in enumerate(inner):
                cands = cand_lists[idx_in]
                new = {}
                for last, (tot, _pv, _cv) in states.items():
                    for c, v in cands:
                        if last is not None and v <= last:
                            continue
                        nt = tot + c
                        prev = new.get(v)
                        if prev is None or nt < prev[0]:
                            new[v] = (nt, last, v)
                # prune to best 400 states
                if len(new) > 400:
                    items = sorted(new.items(), key=lambda kv: kv[1][0])[:400]
                    new = dict(items)
                if not new:
                    break
                states = new
                back.append(new)
            if not states:
                # no assignment possible: fall back, mark all for review
                for i in inner:
                    review.append({"p": rows[i]["p"], "r": rows[i]["r"], "reason": "no candidate in bounds",
                                   "lo": lo, "hi": hi})
                continue
            last = min(states.items(), key=lambda kv: kv[1][0])[0]
            chosen = {}
            for idx_in in range(len(inner) - 1, -1, -1):
                tot, prev_val, choice = back[idx_in][last]
                chosen[inner[idx_in]] = tot
                last = prev_val
            # per-row assignments: re-run backwards cleanly by storing picks
            # (reconstruct from choices)
            # simpler: redo with explicit pick arrays
            # -- not needed: reconstruct below using a second DP over selections
            # Recompute with choices stored per row
            states = {None: (0.0, None, None)}
            hist = []
            for idx_in, row_i in enumerate(inner):
                new = {}
                for last, (tot, _a, _b) in states.items():
                    for c, v in cand_lists[idx_in]:
                        if last is not None and v <= last:
                            continue
                        nt = tot + c
                        prev = new.get(v)
                        if prev is None or nt < prev[0]:
                            new[v] = (nt, last, v)
                if len(new) > 400:
                    new = dict(sorted(new.items(), key=lambda kv: kv[1][0])[:400])
                states = new
                hist.append(new)
            endv = min(states.items(), key=lambda kv: kv[1][0])[0]
            assign = {}
            curv = endv
            for idx_in in range(len(inner) - 1, -1, -1):
                tot, prev_val, choice = hist[idx_in][curv]
                assign[inner[idx_in]] = (choice, tot)
                curv = prev_val
            # compute per-row cost and second-best margin
            for idx_in, row_i in enumerate(inner):
                row = rows[row_i]
                v, tot = assign[row_i]
                scored = cand_lists[idx_in]
                c_best = next(c for c, vv in scored if vv == v)
                # second best cost among values in bounds
                other = [c for c, vv in scored if vv != v]
                c_second = other[0] if other else None
                resolved[row_i] = {"val": v, "method": "gap_dp", "cost": round(c_best, 2),
                                   "margin": round((c_second - c_best), 2) if c_second is not None else None,
                                   "bounds": [lo, hi], "n_candidates": len(valid_between(lo, hi))}
                if c_second is None or (c_second - c_best) < 3.0:
                    review.append({"p": row["p"], "r": row["r"], "val": v, "cost": round(c_best, 2),
                                   "second": c_second, "bounds": [lo, hi]})

    # all rows without anything -> review
    out_rows = []
    for i, row in enumerate(rows):
        info = resolved.get(i)
        if info is None:
            top, n = top_info(row)
            out_rows.append({"p": row["p"], "r": row["r"], "num": None, "ref": top, "support": n,
                             "method": "unresolved", "flagged": True})
            continue
        v = info["val"]
        num = "BP%09dTH" % v
        flagged_row = any(x["p"] == row["p"] and x["r"] == row["r"] for x in review)
        out_rows.append({"p": row["p"], "r": row["r"], "num": num, "val": v,
                         "method": info["method"], "cost": info.get("cost"),
                         "margin": info.get("margin"), "bounds": info.get("bounds"),
                         "flagged": flagged_row, "flagged_anchor": i in flagged})
    with open(os.path.join(RAW, "resolved_auto.json"), "w", encoding="utf-8") as f:
        json.dump(out_rows, f, ensure_ascii=False, indent=1)

    # summary
    methods = defaultdict(int)
    for r in out_rows:
        methods[r["method"]] += 1
    print("resolved:", len(out_rows), dict(methods))
    print("flagged for review:", sum(1 for r in out_rows if r["flagged"]))
    for r in out_rows:
        if r["flagged"]:
            print("  REVIEW", r)
    # monotonic check per page segment
    bad = []
    prev = None
    for r in out_rows:
        if r["num"] is None:
            prev = None
            continue
        if (r["p"], r["r"]) in SPLIT_5x:
            prev = None
        if prev is not None and r["val"] <= prev[1]:
            bad.append((prev, (r["p"], r["r"], r["val"])))
        prev = (r["p"], r["r"], r["val"])
    print("order violations after resolve:", len(bad), bad[:20])


if __name__ == "__main__":
    main()
