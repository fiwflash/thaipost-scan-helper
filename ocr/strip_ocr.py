"""Second OCR pass: sheared barcode-column strips at one or more scales.

The page table is photographed slightly rotated/perspective-shifted.  Using the
barcode text detections from the first full-page pass, we fit the barcode
column's centre line x = a*y + b, remap a narrow strip around that line so the
column becomes vertical, upscale it and run RapidOCR again.  Restricting the
image to one column removes the Thai text and table lines around it and lets
RapidOCR focus its detector on the barcode rows.

Usage:
    python strip_ocr.py <pdf> <raw_full.json> <out.json> <scale> [--pages 1,2]
"""
import argparse
import json
import sys
import time

import cv2
import numpy as np
import pymupdf
from rapidocr import RapidOCR

from normalize import solve_text

HALF_WIDTH = 55          # native pixels on each side of the fitted column centre
ROW_FILTER_MIN_DIGITS = 4


def load_page_image(doc, page_index):
    info = doc.extract_image(doc[page_index].get_images(full=True)[0][0])
    return cv2.imdecode(np.frombuffer(info["image"], dtype=np.uint8), cv2.IMREAD_COLOR)


def fit_column_line(items):
    """Robustly fit x = a*y + b to barcode boxes (valid S10 number detected)."""
    pts = []
    for it in items:
        hits = solve_text(it["text"])
        if not hits:
            continue
        h = hits[0]
        if h["start"] == 2 and h["pen"] <= 1 and it["score"] >= 0.80 and len(it["text"].strip()) >= 11:
            pts.append((it["cy"], it["cx"]))
    if len(pts) < 4:
        # Fall back to all detected long numeric strings, then just a vertical line.
        pts = [(it["cy"], it["cx"]) for it in items
               if len(it["text"]) >= 9 and sum(c.isdigit() for c in it["text"]) >= 4]
        if len(pts) < 2:
            return 0.0, float(np.median([it["cx"] for it in items]))
    ys = np.array([p[0] for p in pts], dtype=float)
    xs = np.array([p[1] for p in pts], dtype=float)
    a, b = np.polyfit(ys, xs, 1)
    for _ in range(3):
        resid = xs - (a * ys + b)
        keep = np.abs(resid) <= 12.0
        if keep.sum() < max(3, len(pts) // 2):
            break
        a, b = np.polyfit(ys[keep], xs[keep], 1)
    return float(a), float(b)


def make_strip(img, a, b, scale):
    H, W = img.shape[:2]
    out_w = int(round(2 * HALF_WIDTH * scale))
    out_h = int(round(H * scale))
    xs, ys = np.meshgrid(
        np.arange(out_w, dtype=np.float32) / scale - HALF_WIDTH,
        np.arange(out_h, dtype=np.float32) / scale,
    )
    src_x = xs + (a * ys + b)
    src_y = ys
    strip = cv2.remap(img, src_x.astype(np.float32), src_y.astype(np.float32),
                      cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return strip, out_w, out_h


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("raw_json")
    ap.add_argument("out_json")
    ap.add_argument("scale", type=float)
    ap.add_argument("--pages", default="")
    args = ap.parse_args()

    with open(args.raw_json, encoding="utf-8") as f:
        raw = json.load(f)
    raw_pages = raw["pages"]
    doc = pymupdf.open(args.pdf)
    if args.pages:
        pages = [int(x) for x in args.pages.split(",") if x.strip()]
    else:
        pages = list(range(1, doc.page_count + 1))

    ocr = RapidOCR(params={"Global.log_level": "error", "Global.use_cls": False})
    out = {"pdf": args.pdf, "scale": args.scale, "half_width": HALF_WIDTH, "pages": {}}
    total_start = time.time()
    for pno in pages:
        items = raw_pages[str(pno)]["items"]
        a, b = fit_column_line(items)
        H = int(round(doc[pno - 1].rect.height))  # not used; actual image size follows
        img = load_page_image(doc, pno - 1)
        strip, out_w, out_h = make_strip(img, a, b, args.scale)
        t0 = time.time()
        res = ocr(strip)
        elapsed = time.time() - t0
        dets = []
        if res.boxes is not None:
            for box, txt, score in zip(res.boxes, res.txts, res.scores):
                txt = str(txt)
                if len(txt) < 9 or sum(ch.isdigit() for ch in txt) < ROW_FILTER_MIN_DIGITS:
                    continue
                pts = [[round(float(p[0]) / args.scale, 2), round(float(p[1]) / args.scale, 2)] for p in box]
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                dets.append({
                    "text": txt,
                    "score": float(score),
                    "box": pts,
                    "cx": sum(xs) / len(xs),          # native-strip x (centre line ~55)
                    "cy": sum(ys) / len(ys),          # native page y
                    "x0": min(xs), "x1": max(xs), "y0": min(ys), "y1": max(ys),
                })
        dets.sort(key=lambda d: d["cy"])
        out["pages"][str(pno)] = {
            "a": a, "b": b, "scale": args.scale, "elapsed": elapsed,
            "strip_size": [out_w, out_h], "items": dets,
        }
        print("page %3d: a=%.4f b=%.1f  strip=%dx%d  dets=%2d  %.2fs" %
              (pno, a, b, out_w, out_h, len(dets), elapsed), flush=True)
    out["elapsed_total"] = time.time() - total_start
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    print("saved %s (%.1fs total)" % (args.out_json, out["elapsed_total"]))


if __name__ == "__main__":
    main()
