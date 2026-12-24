"""Run RapidOCR (PP-OCRv6 small, ONNX Runtime CPU) on every page of a PDF.

Usage:
    python run_ocr.py <input.pdf> <output.json> [--pages 1,2,3]

For this project the PDF pages are full-page images. We extract the embedded
image bytes for each page, run RapidOCR, and store every detected text box
with its text, confidence and polygon so later stages can crop/re-OCR rows
that need a second look.
"""
import argparse
import io
import json
import sys
import time

import cv2
import fitz  # PyMuPDF
import numpy as np
from rapidocr import RapidOCR


def load_page_image(doc, page):
    images = doc[page].get_images(full=True)
    if not images:
        raise RuntimeError("page %d has no embedded image" % (page + 1))
    info = doc.extract_image(images[0][0])
    arr = np.frombuffer(info["image"], dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError("could not decode image on page %d" % (page + 1))
    return img


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("out_json")
    ap.add_argument("--pages", default="", help="comma separated 1-based page numbers (default: all)")
    ap.add_argument("--no-cls", action="store_true", help="disable angle classifier")
    args = ap.parse_args()

    doc = fitz.open(args.pdf)
    if args.pages:
        pages = [int(x) for x in args.pages.split(",") if x.strip()]
    else:
        pages = list(range(1, doc.page_count + 1))

    ocr = RapidOCR(params={"Global.log_level": "error", "Global.use_cls": not args.no_cls})
    out = {"pdf": args.pdf, "page_count": doc.page_count, "pages": {}}
    total_start = time.time()
    for pno in pages:
        img = load_page_image(doc, pno - 1)
        t0 = time.time()
        res = ocr(img)
        elapsed = time.time() - t0
        items = []
        if res.boxes is not None:
            for box, txt, score in zip(res.boxes, res.txts, res.scores):
                pts = [[float(p[0]), float(p[1])] for p in box]
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                items.append({
                    "text": str(txt),
                    "score": float(score),
                    "box": pts,
                    "cx": sum(xs) / len(xs),
                    "cy": sum(ys) / len(ys),
                    "x0": min(xs), "x1": max(xs),
                    "y0": min(ys), "y1": max(ys),
                })
        out["pages"][str(pno)] = {"image_size": [img.shape[1], img.shape[0]], "elapsed": elapsed, "items": items}
        print("page %3d/%d: %2d boxes, %.2fs" % (pno, doc.page_count, len(items), elapsed), flush=True)
    out["elapsed_total"] = time.time() - total_start
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    print("saved %s (%.1fs total)" % (args.out_json, out["elapsed_total"]))


if __name__ == "__main__":
    main()
