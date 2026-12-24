"""Core (non-GUI) logic for ThaiPost OCR Studio.

Handles:
- normalized crop rectangles, a rough template rectangle + per-page overrides
- PDF page rendering and cropping
- OCR (RapidOCR: Latin/digits PP-OCRv6 or Thai+English PP-OCRv5) on a crop
- reading-order sorting of text lines and TXT/CSV export

No tkinter imports here so this module can be unit-tested headlessly.
"""
from __future__ import annotations

import csv
import json
import os
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Tuple

import cv2
import numpy as np
import pymupdf
from PIL import Image

Rect = Tuple[float, float, float, float]   # x0, y0, x1, y1 normalized to 0..1
FULL_RECT: Rect = (0.0, 0.0, 1.0, 1.0)

ENGINE_LABELS = {
    "latin": "อังกฤษ/ตัวเลข (PP-OCRv6 small)",
    "thai": "ไทย + อังกฤษ (PP-OCRv5 Thai)",
}
DPI_CHOICES = (150, 200, 300)
SCALE_CHOICES = ("auto", "1", "2", "3")


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------
def clamp_rect(rect: Iterable[float]) -> Rect:
    x0, y0, x1, y1 = (float(v) for v in rect)
    x0 = min(max(x0, 0.0), 1.0)
    x1 = min(max(x1, 0.0), 1.0)
    y0 = min(max(y0, 0.0), 1.0)
    y1 = min(max(y1, 0.0), 1.0)
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    return (x0, y0, x1, y1)


def crop_pixel_box(rect: Rect, width: int, height: int, min_size: int = 8) -> Tuple[int, int, int, int]:
    """Convert a normalized rectangle to integer pixel bounds (x0,y0,x1,y1)."""
    x0, y0, x1, y1 = clamp_rect(rect)
    px0 = int(round(x0 * width))
    py0 = int(round(y0 * height))
    px1 = int(round(x1 * width))
    py1 = int(round(y1 * height))
    if px1 - px0 < min_size:
        if px0 + min_size <= width:
            px1 = px0 + min_size
        else:
            px0 = max(0, width - min_size)
            px1 = width
    if py1 - py0 < min_size:
        if py0 + min_size <= height:
            py1 = py0 + min_size
        else:
            py0 = max(0, height - min_size)
            py1 = height
    return px0, py0, px1, py1


def crop_pil(img: Image.Image, rect: Rect) -> Image.Image:
    box = crop_pixel_box(rect, img.width, img.height)
    return img.crop(box)


def choose_scale(width: int, height: int, mode: str) -> float:
    """Pick upscale factor for OCR. mode is 'auto', '1', '2' or '3'."""
    if mode != "auto":
        return float(mode)
    if max(width, height) < 400:
        return 3.0
    if min(width, height) < 350:
        return 2.0
    return 1.0


# ---------------------------------------------------------------------------
# Crop plan: one rough template + optional per-page fine overrides
# ---------------------------------------------------------------------------
class CropPlan:
    def __init__(self, rough: Optional[Rect] = None, overrides: Optional[Dict[int, Rect]] = None):
        self.rough: Optional[Rect] = clamp_rect(rough) if rough is not None else None
        self.overrides: Dict[int, Rect] = {}
        if overrides:
            for k, v in overrides.items():
                self.overrides[int(k)] = clamp_rect(v)

    def effective(self, page: int) -> Rect:
        """0-based page index -> rectangle to use."""
        if page in self.overrides:
            return self.overrides[page]
        if self.rough is not None:
            return self.rough
        return FULL_RECT

    def source(self, page: int) -> str:
        """'override', 'rough' or 'full'."""
        if page in self.overrides:
            return "override"
        if self.rough is not None:
            return "rough"
        return "full"

    def set_override(self, page: int, rect: Rect) -> None:
        self.overrides[int(page)] = clamp_rect(rect)

    def clear_override(self, page: int) -> bool:
        return self.overrides.pop(int(page), None) is not None

    def apply_rough(self, rect: Rect) -> None:
        """Set the rough/template rectangle and drop all per-page overrides."""
        self.rough = clamp_rect(rect)
        self.overrides.clear()

    def clear_all(self) -> None:
        self.rough = None
        self.overrides.clear()

    def to_dict(self) -> dict:
        return {
            "rough": list(self.rough) if self.rough is not None else None,
            "overrides": {str(k): list(v) for k, v in sorted(self.overrides.items())},
        }

    @classmethod
    def from_dict(cls, data: dict) -> "CropPlan":
        rough = data.get("rough")
        overrides = {int(k): tuple(v) for k, v in (data.get("overrides") or {}).items()}
        return cls(rough, overrides)

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=1)

    @classmethod
    def load(cls, path: str) -> "CropPlan":
        with open(path, encoding="utf-8") as f:
            return cls.from_dict(json.load(f))


def sidecar_path(pdf_path: str) -> str:
    return pdf_path + ".ocrstudio.json"


def load_sidecar(pdf_path: str) -> CropPlan:
    p = sidecar_path(pdf_path)
    if not os.path.exists(p):
        return CropPlan()
    try:
        return CropPlan.load(p)
    except Exception:
        return CropPlan()


def save_sidecar(pdf_path: str, plan: CropPlan) -> bool:
    try:
        plan.save(sidecar_path(pdf_path))
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# PDF rendering / crops
# ---------------------------------------------------------------------------
def open_pdf(path: str):
    return pymupdf.open(path)


def render_page_rgb(doc, page_index: int, dpi: int = 150) -> Image.Image:
    """Render a 0-based PDF page at the given DPI as an RGB PIL image."""
    pix = doc[page_index].get_pixmap(dpi=int(dpi), alpha=False)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
    return Image.fromarray(arr.copy(), "RGB")


def render_page_crop(doc, page_index: int, rect: Rect, dpi: int = 150) -> Image.Image:
    return crop_pil(render_page_rgb(doc, page_index, dpi), rect)


# ---------------------------------------------------------------------------
# OCR
# ---------------------------------------------------------------------------
@dataclass
class TextLine:
    text: str
    score: float
    box: List[List[float]]           # 4 [x,y] points relative to the *crop* (native crop px)
    x0: float
    y0: float
    x1: float
    y1: float
    cx: float
    cy: float

    @property
    def height(self) -> float:
        return max(1.0, self.y1 - self.y0)

    def to_dict(self) -> dict:
        return {"text": self.text, "score": round(self.score, 4), "box": [[round(x, 2), round(y, 2)] for x, y in self.box]}


@dataclass
class PageResult:
    page: int
    rect: Rect
    dpi: int
    scale: float
    lang: str
    crop_size: Tuple[int, int]
    lines: List[TextLine] = field(default_factory=list)
    elapsed: float = 0.0

    def plain_text(self) -> str:
        return "\n".join(l.text for l in self.lines)


def create_engine(lang: str = "latin"):
    """Load RapidOCR. lang: 'latin' (PP-OCRv6 small) or 'thai' (PP-OCRv5 Thai)."""
    from rapidocr import RapidOCR

    if lang == "thai":
        from rapidocr.utils.typings import LangRec, ModelType, OCRVersion

        params = {
            "Global.log_level": "error",
            "Global.use_cls": False,
            "Rec.lang_type": LangRec.TH,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.model_type": ModelType.MOBILE,
        }
    else:
        params = {"Global.log_level": "error", "Global.use_cls": False}
    return RapidOCR(params=params)


def _make_line(box_pts: List[List[float]], text: str, score: float) -> TextLine:
    xs = [float(p[0]) for p in box_pts]
    ys = [float(p[1]) for p in box_pts]
    return TextLine(
        text=str(text),
        score=float(score),
        box=[[float(p[0]), float(p[1])] for p in box_pts],
        x0=min(xs), x1=max(xs), y0=min(ys), y1=max(ys),
        cx=sum(xs) / len(xs), cy=sum(ys) / len(ys),
    )


def sort_reading_order(lines: List[TextLine]) -> List[TextLine]:
    """Group lines into visual rows by vertical overlap, then left-to-right."""
    if not lines:
        return []
    lines = sorted(lines, key=lambda l: (l.cy, l.x0))
    groups: List[List[TextLine]] = []
    for ln in lines:
        placed = False
        for grp in groups:
            g_cy = sum(g.cy for g in grp) / len(grp)
            g_h = sum(g.height for g in grp) / len(grp)
            if abs(ln.cy - g_cy) <= 0.55 * max(g_h, ln.height):
                grp.append(ln)
                placed = True
                break
        if not placed:
            groups.append([ln])
    groups.sort(key=lambda grp: sum(g.cy for g in grp) / len(grp))
    out: List[TextLine] = []
    for grp in groups:
        grp.sort(key=lambda l: l.x0)
        out.extend(grp)
    return out


def ocr_crop(engine, crop_img: Image.Image, scale_mode: str = "auto") -> Tuple[List[TextLine], float, float]:
    """Run OCR on one cropped PIL image.

    Returns (lines, scale_used, elapsed_seconds). Box coordinates are converted
    back to native crop pixels (i.e. divided by the upscale factor).
    """
    t0 = time.time()
    scale = choose_scale(crop_img.width, crop_img.height, scale_mode)
    arr = cv2.cvtColor(np.asarray(crop_img.convert("RGB")), cv2.COLOR_RGB2BGR)
    if scale != 1.0:
        arr = cv2.resize(arr, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    res = engine(arr)
    lines: List[TextLine] = []
    txts = getattr(res, "txts", None) or []
    scores = getattr(res, "scores", None) or []
    boxes = getattr(res, "boxes", None)
    if boxes is not None:
        for box, txt, score in zip(boxes, txts, scores):
            txt = str(txt).strip()
            if not txt:
                continue
            pts = [[float(p[0]) / scale, float(p[1]) / scale] for p in box]
            lines.append(_make_line(pts, txt, float(score)))
    lines = sort_reading_order(lines)
    return lines, scale, time.time() - t0


def run_ocr_page(doc, page_index: int, rect: Rect, engine, lang: str, dpi: int = 150,
                 scale_mode: str = "auto") -> PageResult:
    full = render_page_rgb(doc, page_index, dpi)
    crop = crop_pil(full, rect)
    lines, scale, elapsed = ocr_crop(engine, crop, scale_mode)
    return PageResult(page=page_index, rect=clamp_rect(rect), dpi=int(dpi), scale=scale,
                      lang=lang, crop_size=(crop.width, crop.height), lines=lines, elapsed=elapsed)


def run_ocr_job(pdf_path: str, jobs: List[Tuple[int, Rect]], lang: str = "latin", dpi: int = 150,
                scale_mode: str = "auto",
                on_result: Optional[Callable[[PageResult], None]] = None,
                on_progress: Optional[Callable[[int, int, str], None]] = None,
                cancel_event=None) -> List[PageResult]:
    """OCR a list of (0-based page, normalized rect). Creates its own PDF handle + engine."""
    results: List[PageResult] = []
    doc = open_pdf(pdf_path)
    total = len(jobs)
    try:
        if on_progress:
            on_progress(0, total, "กำลังโหลดโมเดล OCR...")
        engine = create_engine(lang)
        for i, (page_index, rect) in enumerate(jobs, 1):
            if cancel_event is not None and cancel_event.is_set():
                break
            if on_progress:
                on_progress(i - 1, total, "กำลังอ่านหน้า %d/%d..." % (page_index + 1, doc.page_count))
            res = run_ocr_page(doc, page_index, rect, engine, lang, dpi, scale_mode)
            results.append(res)
            if on_result:
                on_result(res)
            if on_progress:
                on_progress(i, total, "อ่านหน้า %d เสร็จ (%d บรรทัด, %.1f วิ)" % (page_index + 1, len(res.lines), res.elapsed))
    finally:
        doc.close()
    return results


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------
def sorted_results(results: Dict[int, PageResult]) -> List[PageResult]:
    return [results[k] for k in sorted(results)]


def build_plain_text(results: Dict[int, PageResult], include_page_headers: bool = False) -> str:
    chunks: List[str] = []
    for res in sorted_results(results):
        if include_page_headers:
            chunks.append("=== หน้า %d ===" % (res.page + 1))
        for ln in res.lines:
            chunks.append(ln.text)
    return "\n".join(chunks)


def export_txt(results: Dict[int, PageResult], path: str, include_page_headers: bool = False) -> int:
    text = build_plain_text(results, include_page_headers)
    if text and not text.endswith("\n"):
        text += "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return sum(len(r.lines) for r in results.values())


def export_csv(results: Dict[int, PageResult], path: str) -> int:
    n = 0
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["page", "line", "text", "confidence"])
        for res in sorted_results(results):
            for i, ln in enumerate(res.lines, 1):
                w.writerow([res.page + 1, i, ln.text, "%.4f" % ln.score])
                n += 1
    return n
