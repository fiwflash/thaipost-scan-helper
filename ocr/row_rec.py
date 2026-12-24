"""Re-recognise only the hard rows with several models on upscaled column crops.

Targets rows where the first three passes (full page, strip x1, strip x2) gave
fewer than two agreeing S10-valid readings or gave conflicting readings.
For each target row, crop the line from a 3x upscaled barcode-column strip
(using the x2 strip detection box) and run recognition-only with three models.
"""
import json
import re
import sys
import time
from collections import Counter, defaultdict

import cv2
import numpy as np
import pymupdf
from rapidocr import RapidOCR
from rapidocr.utils.typings import LangRec, ModelType, OCRVersion

sys.path.insert(0, r"C:\Users\FiwFlash\Desktop\Portfolio_Vibe_Coding\Postofficework\autorun_post\ocr")
import normalize as N
from strip_ocr import HALF_WIDTH, fit_column_line, make_strip

PDF = r"C:\Users\FiwFlash\Downloads\PTM-20261119-0231_52pages.pdf"
ROOT = r"C:\Users\FiwFlash\Desktop\Portfolio_Vibe_Coding\Postofficework\autorun_post\ocr"


def load_page_image(doc, pno):
    info = doc.extract_image(doc[pno - 1].get_images(full=True)[0][0])
    return cv2.imdecode(np.frombuffer(info["image"], dtype=np.uint8), cv2.IMREAD_COLOR)


def nearest(items, cy, tol=16.0):
    if not items:
        return None
    best = min(items, key=lambda it: abs(it["cy"] - cy))
    return best if abs(best["cy"] - cy) <= tol else None


def decode_item(item, passname):
    if item is None:
        return None
    hits = N.solve_text(item["text"])
    if not hits:
        return None
    h = hits[0]
    return {"pass": passname, "num": N.format_number(h["digits"]), "start": h["start"],
            "pen": h["pen"], "raw": item["text"], "score": round(item["score"], 3),
            "clean": h["start"] == 2 and h["pen"] == 0 and item["score"] >= 0.8}


def main():
    raw = json.load(open(ROOT + r"\raw\ocr_raw.json", encoding="utf-8"))["pages"]
    s1 = json.load(open(ROOT + r"\raw\strip_s1.json", encoding="utf-8"))["pages"]
    s2 = json.load(open(ROOT + r"\raw\strip_s2.json", encoding="utf-8"))["pages"]
    _, rows = N.first_pass(ROOT + r"\raw\ocr_raw.json")
    doc = pymupdf.open(PDF)

    # Identify problem rows from the first three passes.
    targets = []
    for pno in sorted(rows):
        for ri, it in enumerate(rows[pno], 1):
            cands = []
            for pn, pg in (("full", raw), ("s1", s1), ("s2", s2)):
                dec = decode_item(nearest(pg[str(pno)]["items"], it["cy"]), pn)
                if dec:
                    cands.append(dec)
            votes = defaultdict(list)
            for c in cands:
                votes[c["num"]].append(c)
            if not votes or len(votes) > 1 or max(len(v) for v in votes.values()) < 2:
                targets.append((pno, ri, it["cy"], cands))
    print("target rows:", len(targets), "across pages:", len(set(t[0] for t in targets)), flush=True)

    models = {
        "small6": RapidOCR(params={"Global.log_level": "error", "Global.use_cls": False}),
        "en5": RapidOCR(params={"Global.log_level": "error", "Global.use_cls": False,
                                "Rec.lang_type": LangRec.EN, "Rec.ocr_version": OCRVersion.PPOCRV5,
                                "Rec.model_type": ModelType.MOBILE}),
        "med6": RapidOCR(params={"Global.log_level": "error", "Global.use_cls": False,
                                 "Rec.model_type": ModelType.MEDIUM}),
        "srv5": RapidOCR(params={"Global.log_level": "error", "Global.use_cls": False,
                                 "Rec.lang_type": LangRec.CH, "Rec.ocr_version": OCRVersion.PPOCRV5,
                                 "Rec.model_type": ModelType.SERVER}),
    }

    out = {"targets": []}
    current_page = None
    strip3 = None
    pdata = None
    t_all = time.time()
    for k, (pno, ri, cy, initial) in enumerate(targets, 1):
        if current_page != pno:
            current_page = pno
            pg = s2[str(pno)]
            a, b = pg["a"], pg["b"]
            img = load_page_image(doc, pno)
            strip3, _, _ = make_strip(img, a, b, 3.0)
            pdata = {"strip": strip3, "dets": pg["items"]}
        det = nearest(pdata["dets"], cy)
        recs = []
        if det is not None:
            sh, sw = pdata["strip"].shape[:2]
            x0 = max(0, int((det["x0"] - 3) * 3))
            x1 = min(sw, int((det["x1"] + 3) * 3))
            y0 = max(0, int((det["y0"] - 2) * 3))
            y1 = min(sh, int((det["y1"] + 2) * 3))
            crop = pdata["strip"][y0:y1, x0:x1]
            for mname, model in models.items():
                r = model(crop, use_det=False, use_cls=False, use_rec=True)
                txt = r.txts[0] if r.txts else ""
                score = float(r.scores[0]) if r.scores else 0.0
                hits = N.solve_text(txt)
                num = N.format_number(hits[0]["digits"]) if hits else None
                recs.append({"model": mname, "text": txt, "score": round(score, 3),
                             "num": num,
                             "start": hits[0]["start"] if hits else None,
                             "pen": hits[0]["pen"] if hits else None})
        out["targets"].append({"page": pno, "row": ri, "cy": cy, "initial": initial, "rec": recs})
        if k % 20 == 0:
            print("done %d/%d (%.1fs)" % (k, len(targets), time.time() - t_all), flush=True)

    out["elapsed"] = time.time() - t_all
    with open(ROOT + r"\raw\row_rec.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("saved row_rec.json in %.1fs" % out["elapsed"])


if __name__ == "__main__":
    main()
