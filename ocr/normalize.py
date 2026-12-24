"""Apply the first-pass checksum/confusion solver and select rows per page."""
import json
import re
import numpy as np

WEIGHTS = [8, 6, 4, 2, 3, 5, 9, 7]
CONF = {
    '0': {'O', 'Q', 'D', 'J', 'U'},
    '1': {'I', 'L', '!', '|', 'i'},
    '2': {'Z'},
    '4': {'A'},
    '5': {'S'},
    '6': {'G', 'b'},
    '7': {'T'},
    '8': {'B'},
    '9': {'g', 'q'},
}
CHAR_TO_DIGIT = {ch: int(k) for k, s in CONF.items() for ch in s}


def check_digit(digits8):
    s = sum(int(c) * w for c, w in zip(digits8, WEIGHTS))
    c = 11 - (s % 11)
    if c == 10:
        return 0
    if c == 11:
        return 5
    return c


def format_number(digits9):
    return "BP" + digits9 + "TH"


def solve_text(text):
    """Find 9-digit windows in OCR text that satisfy the S10 check digit.

    A window is rejected when it swallows a literal "BP" prefix or the "T" of a
    literal "TH" suffix (otherwise the suffix T could masquerade as digit 7 and
    produce a false hit shifted one character to the right).

    Returns hits sorted by how likely they are the real number: window expected
    to start right after the two-letter prefix (index 2), fewest confused chars.
    """
    # In this scan a digit "1" right after the prefix is sometimes read as ":".
    s = re.sub(r'[^A-Za-z0-9]', '', text.replace(":", "1").replace(";", "1")).upper()
    has_clean_prefix = s.startswith("BP")
    has_clean_suffix = s.endswith("TH")
    suffix_start = len(s) - 2
    hits = []
    for start in range(0, max(0, len(s) - 8)):
        if has_clean_prefix and start < 2:
            continue
        if has_clean_suffix and start + 9 > suffix_start:
            continue
        w = s[start:start + 9]
        digs = []
        pen = 0
        ok = True
        for ch in w:
            if ch.isdigit():
                digs.append(int(ch))
            elif ch in CHAR_TO_DIGIT:
                digs.append(CHAR_TO_DIGIT[ch])
                pen += 1
            else:
                ok = False
                break
        if not ok:
            continue
        if check_digit(digs[:8]) == digs[8]:
            hits.append({"start": start, "pen": pen, "digits": "".join(map(str, digs))})
    hits.sort(key=lambda h: (abs(h["start"] - 2), h["pen"], h["start"]))
    return hits


def select_rows(raw_pages):
    """Return {page: [item, ...]} where item is a candidate barcode box (in y order)."""
    selected = {}
    for pno in sorted(raw_pages, key=int):
        items = raw_pages[pno]["items"]
        clean = [it for it in items
                 if re.fullmatch(r'BP\d{9}TH', it["text"].strip()) and it["score"] >= 0.8
                 and solve_text(it["text"])]
        if len(clean) >= 3:
            ys = np.array([it["cy"] for it in clean])
            xs = np.array([it["cx"] for it in clean])
            a, b = np.polyfit(ys, xs, 1)
            use_line = True
        else:
            a, b = 0.0, 0.0
            use_line = False
        cands = []
        for it in items:
            t = it["text"]
            if len(t) < 9 or sum(c.isdigit() for c in t) < 4:
                continue
            if use_line and abs(it["cx"] - (a * it["cy"] + b)) > 28:
                continue
            cands.append(it)
        cands.sort(key=lambda it: it["cy"])
        selected[int(pno)] = cands
    return selected


def first_pass(raw_path):
    with open(raw_path, encoding="utf-8") as f:
        raw = json.load(f)
    return raw["pages"], select_rows(raw["pages"])
