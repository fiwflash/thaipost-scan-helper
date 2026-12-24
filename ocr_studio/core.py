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
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Tuple

import cv2
import numpy as np
import pymupdf
from PIL import Image, ImageFilter, ImageOps

Rect = Tuple[float, float, float, float]   # x0, y0, x1, y1 normalized to 0..1
FULL_RECT: Rect = (0.0, 0.0, 1.0, 1.0)

ENGINE_LABELS = {
    "latin": "อังกฤษ/ตัวเลข (PP-OCRv6 small)",
    "thai": "ไทย + อังกฤษ (PP-OCRv5 Thai)",
}
DPI_CHOICES = (150, 200, 300)
SCALE_CHOICES = ("auto", "1", "2", "3")

# Display-only filters for the result image (helps read faint/noisy scans when
# comparing OCR text with the original; OCR itself still runs on the raw crop).
FILTER_OPTIONS = (
    ("original", "ต้นฉบับ"),
    ("contrast", "เพิ่มคอนทราสต์"),
    ("sharp", "คมชัด"),
    ("gray_contrast", "ขาวดำคมชัด"),
    ("threshold", "ขาว/ดำล้วน"),
    ("invert", "กลับสี"),
)
FILTER_KEYS = tuple(k for k, _ in FILTER_OPTIONS)

# Gemini review settings / constants
# 3.5 Flash-Lite is the current fast/low-cost model for new projects; fall back
# through other fast Flash-Lite models if it is unavailable or out of quota.
GEMINI_DEFAULT_MODEL = "gemini-3.5-flash-lite"
GEMINI_FALLBACK_MODELS = ("gemini-3.1-flash-lite", "gemini-2.5-flash-lite")
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
# Keep each request small enough for per-request input token limits, space
# requests out for per-minute limits, and retry with backoff on 429s.
GEMINI_BATCH_MAX_ITEMS = 80
GEMINI_BATCH_MAX_CHARS = 6000
GEMINI_REQUEST_INTERVAL_SEC = 4.0
GEMINI_RETRY_DELAYS = (10.0, 20.0, 40.0)
TRACKING_PATTERN = re.compile(r"^[A-Z]{2}\d{9}TH$")
S10_WEIGHTS = (8, 6, 4, 2, 3, 5, 9, 7)
REVIEW_STATUS_LABELS = {
    "ok": "✓ ผ่าน",
    "fixed": "✎ แก้แล้ว",
    "suspect": "⚠ น่าสงสัย",
    "discard": "✕ ตัดทิ้ง",
}
DEFAULT_GEMINI_PROMPT = """คุณคือผู้ช่วยตรวจทานเลขพัสดุไปรษณีย์ไทยจากข้อความ OCR
งานของคุณ: ตรวจแต่ละบรรทัด (id = page + line) แล้วคืนค่าข้อความที่สะอาดแล้วและสถานะ

กฎการตรวจ:
1) เลขพัสดุที่ถูกต้องมีรูปแบบ: ตัวอักษรภาษาอังกฤษ 2 ตัว + ตัวเลข 9 หลัก + TH (ตัวพิมพ์ใหญ่) รวม 13 ตัวอักษร เช่น BP128557879TH, AA123456789TH
2) ตัวเลข 9 หลักต้องผ่าน check digit S10:
   - นำตัวเลข 8 หลักแรกคูณกับน้ำหนัก [8, 6, 4, 2, 3, 5, 9, 7] ตามลำดับ แล้วบวกกัน
   - c = 11 - (ผลรวม mod 11); ถ้า c == 10 ให้ c = 0; ถ้า c == 11 ให้ c = 5
   - หลักที่ 9 ต้องเท่ากับ c
3) ตัวอักษรที่ OCR มักอ่านสลับกัน: 0↔O/Q/D, 1↔I/L/|, 2↔Z, 4↔A, 5↔S, 6↔G, 7↔T, 8↔B, 9↔g/q และตัวอักษรอาจขาด/เกิน/สลับที่
4) ถ้าบรรทัดนั้นไม่ใช่เลขพัสดุ (เช่น น้ำหนัก ราคา วันที่ ชื่อ ที่อยู่ ข้อความอื่น) ให้ cleaned_text = "" และ status = "discard"
5) ถ้าเป็นเลขพัสดุที่ถูกต้องอยู่แล้ว ให้ cleaned_text = เลขที่ตัดช่องว่าง/ขีด/อักขระแปลกออก และ status = "ok"
6) ถ้าอ่านเพี้ยนแต่แก้เป็นเลขที่ผ่าน S10 ได้อย่างสมเหตุสมผล ให้ cleaned_text = เลขที่แก้แล้ว และ status = "fixed"
7) ถ้ายังไม่แน่ใจหรือไม่มีเลขที่ผ่าน S10 ให้ cleaned_text = ข้อความที่น่าจะเป็นมากที่สุด, status = "suspect", ใส่ issues อธิบายสั้น ๆ และ candidates เฉพาะเลขที่ผ่าน S10 (ถ้ามี)
8) ห้ามแต่งเลขขึ้นใหม่ที่ไม่ใกล้เคียงกับข้อความ OCR เดิม
9) cleaned_text ต้องมีแค่ตัวอักษร/ตัวเลข (ไม่มีช่องว่างหรือขีด)"""
GEMINI_OUTPUT_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "items": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "page": {"type": "INTEGER"},
                    "line": {"type": "INTEGER"},
                    "cleaned_text": {"type": "STRING"},
                    "status": {"type": "STRING", "enum": ["ok", "fixed", "suspect", "discard"]},
                    "issues": {"type": "STRING"},
                    "candidates": {"type": "ARRAY", "items": {"type": "STRING"}},
                },
                "required": ["page", "line", "cleaned_text", "status", "issues", "candidates"],
            },
        }
    },
    "required": ["items"],
}


class GeminiError(RuntimeError):
    """User-facing error from the Gemini review integration."""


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
# Document input (PDF or images) / rendering / crops
# ---------------------------------------------------------------------------
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp", ".gif")


class ImageDocument:
    """Read-only multi-page document over an image file (multi-page TIFF/GIF supported).

    dpi is ignored for image files: they already are pixels, so the native
    resolution is used directly (no fake upscaling on open).
    """

    def __init__(self, path: str):
        self.path = path
        with Image.open(path) as im:
            self.page_count = max(1, int(getattr(im, "n_frames", 1) or 1))
            self.width, self.height = im.size
            self.mode = im.mode
            self.format = im.format

    def render_page(self, page_index: int, dpi: int = 200) -> Image.Image:
        idx = max(0, min(self.page_count - 1, int(page_index)))
        with Image.open(self.path) as im:
            if idx:
                try:
                    im.seek(idx)
                except Exception:
                    pass
            im = ImageOps.exif_transpose(im)
            if im.mode == "P":
                im = im.convert("RGBA")
            if im.mode in ("RGBA", "LA"):
                rgba = im.convert("RGBA")
                bg = Image.new("RGB", rgba.size, "white")
                bg.paste(rgba.convert("RGB"), mask=rgba.getchannel("A"))
                return bg
            return im.convert("RGB")

    def close(self) -> None:
        pass


def is_image_path(path: str) -> bool:
    return os.path.splitext(str(path))[1].lower() in IMAGE_EXTENSIONS


def open_pdf(path: str):
    return pymupdf.open(path)


def open_document(path: str):
    """Open a PDF or a supported image file (PNG/JPG/BMP/TIFF/WEBP/GIF)."""
    if is_image_path(path):
        try:
            return ImageDocument(path)
        except Exception as img_exc:
            try:
                return open_pdf(path)
            except Exception:
                raise img_exc
    try:
        return open_pdf(path)
    except Exception as pdf_exc:
        try:
            return ImageDocument(path)
        except Exception:
            raise pdf_exc


def render_page_rgb(doc, page_index: int, dpi: int = 200) -> Image.Image:
    """Render a 0-based page at the given DPI as an RGB PIL image.

    PDF pages are rendered at dpi; ImageDocument pages keep native pixels.
    """
    if isinstance(doc, ImageDocument):
        return doc.render_page(page_index, dpi)
    pix = doc[page_index].get_pixmap(dpi=int(dpi), alpha=False)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
    return Image.fromarray(arr.copy(), "RGB")


def render_page_crop(doc, page_index: int, rect: Rect, dpi: int = 200) -> Image.Image:
    return crop_pil(render_page_rgb(doc, page_index, dpi), rect)


# ---------------------------------------------------------------------------
# Display filters (for easier visual verification; output size/mode is stable)
# ---------------------------------------------------------------------------
def _otsu_threshold(gray: np.ndarray) -> int:
    hist, _ = np.histogram(gray, bins=256, range=(0, 256))
    total = int(gray.size)
    if total == 0:
        return 127
    hist = hist.astype(np.float64)
    sum_all = float(np.dot(np.arange(256), hist))
    weight_bg = 0.0
    sum_bg = 0.0
    best_t = 127
    best_var = -1.0
    for t in range(256):
        weight_bg += hist[t]
        if weight_bg == 0:
            continue
        weight_fg = total - weight_bg
        if weight_fg == 0:
            break
        sum_bg += t * hist[t]
        mean_bg = sum_bg / weight_bg
        mean_fg = (sum_all - sum_bg) / weight_fg
        var = weight_bg * weight_fg * (mean_bg - mean_fg) ** 2
        if var > best_var:
            best_var = var
            best_t = t
    return int(best_t)


def apply_image_filter(img: Image.Image, key: str = "original") -> Image.Image:
    """Return a display copy of img processed with the named filter.

    Always returns an RGB image with the same dimensions so OCR box overlays
    still line up. Unknown keys (and 'original') return the input unchanged.
    """
    if key in (None, "", "original"):
        return img
    rgb = img.convert("RGB")
    if key == "contrast":
        return ImageOps.autocontrast(rgb, cutoff=1)
    if key == "sharp":
        base = ImageOps.autocontrast(rgb, cutoff=1)
        return base.filter(ImageFilter.UnsharpMask(radius=1.2, percent=170, threshold=2))
    gray = ImageOps.grayscale(rgb)
    if key == "gray_contrast":
        g = ImageOps.autocontrast(gray, cutoff=1)
        g = g.filter(ImageFilter.UnsharpMask(radius=1.0, percent=140, threshold=2))
        return g.convert("RGB")
    if key == "threshold":
        g = np.asarray(ImageOps.autocontrast(gray, cutoff=1), dtype=np.uint8)
        t = _otsu_threshold(g)
        out = np.where(g > t, 255, 0).astype(np.uint8)
        return Image.fromarray(out, "L").convert("RGB")
    if key == "invert":
        g = ImageOps.autocontrast(gray, cutoff=1)
        return ImageOps.invert(g).convert("RGB")
    return img


# ---------------------------------------------------------------------------
# Tracking number validation (S10 check digit, same formula as ocr/normalize.py)
# ---------------------------------------------------------------------------
def check_digit(digits8: str) -> int:
    total = sum(int(c) * w for c, w in zip(digits8, S10_WEIGHTS))
    c = 11 - (total % 11)
    if c == 10:
        return 0
    if c == 11:
        return 5
    return c


def normalize_tracking_text(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", str(text or "")).upper()


def validate_tracking(text: str) -> dict:
    """Validate '2 letters + 9 digits + TH' and the S10 check digit of digits 2..10."""
    normalized = normalize_tracking_text(text)
    format_ok = bool(TRACKING_PATTERN.fullmatch(normalized))
    s10_ok = False
    if format_ok:
        digits9 = normalized[2:11]
        s10_ok = check_digit(digits9[:8]) == int(digits9[8])
    return {
        "ok": format_ok and s10_ok,
        "format_ok": format_ok,
        "s10_ok": s10_ok,
        "normalized": normalized,
    }


# ---------------------------------------------------------------------------
# Gemini review: config + prompt/response helpers + applying results
# ---------------------------------------------------------------------------
def config_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "ThaiPostOCRStudio", "config.json")


def default_config() -> dict:
    return {"api_key": "", "model": GEMINI_DEFAULT_MODEL, "prompt": DEFAULT_GEMINI_PROMPT}


def load_config(path: Optional[str] = None) -> dict:
    cfg = default_config()
    p = path or config_path()
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for key in ("api_key", "model", "prompt"):
                if isinstance(data.get(key), str):
                    cfg[key] = data[key]
    except Exception:
        pass
    if not cfg["model"].strip():
        cfg["model"] = GEMINI_DEFAULT_MODEL
    if not cfg["prompt"].strip():
        cfg["prompt"] = DEFAULT_GEMINI_PROMPT
    return cfg


def save_config(cfg: dict, path: Optional[str] = None) -> bool:
    p = path or config_path()
    data = default_config()
    data["api_key"] = str(cfg.get("api_key", "")).strip()
    data["model"] = str(cfg.get("model", "")).strip() or GEMINI_DEFAULT_MODEL
    data["prompt"] = str(cfg.get("prompt", "")).strip() or DEFAULT_GEMINI_PROMPT
    try:
        folder = os.path.dirname(p)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        return True
    except Exception:
        return False


def build_gemini_request_prompt(rules_prompt: str, items: List[Tuple[int, int, str]]) -> str:
    """items: list of (page_number_1based, line_number_1based, ocr_text)."""
    rules = (rules_prompt or "").strip() or DEFAULT_GEMINI_PROMPT
    data = json.dumps(
        [{"page": int(p), "line": int(l), "text": str(t)} for p, l, t in items],
        ensure_ascii=False, indent=1,
    )
    return (
        rules
        + "\n\nข้อความ OCR ที่ต้องตรวจ (page = เลขหน้า, line = เลขบรรทัดในผล OCR):\n"
        + data
        + "\n\nตอบกลับเป็น JSON object รูปแบบนี้เท่านั้น (ห้ามมีข้อความอื่นนอก JSON):\n"
        + '{"items":[{"page":1,"line":2,"cleaned_text":"...","status":"ok|fixed|suspect|discard",'
        + '"issues":"...","candidates":["..."]}]}\n'
        + "ต้องมี item ครบทุก (page, line) ที่ให้มา และห้ามเปลี่ยนค่า page/line"
    )


def _gemini_extract_text(data: dict) -> str:
    candidates = data.get("candidates") or []
    if not candidates:
        feedback = data.get("promptFeedback") or {}
        reason = feedback.get("blockReason") or ""
        raise GeminiError("Gemini ไม่ได้ตอบกลับ" + (": %s" % reason if reason else ""))
    content = (candidates[0] or {}).get("content") or {}
    parts = content.get("parts") or []
    text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
    if not text:
        finish = (candidates[0] or {}).get("finishReason") or ""
        raise GeminiError("Gemini ตอบกลับว่าง" + (": %s" % finish if finish else ""))
    return text


def _gemini_post(api_key: str, model: str, payload: dict, timeout: float = 90.0) -> dict:
    key = (api_key or "").strip()
    model = (model or GEMINI_DEFAULT_MODEL).strip()
    if model.startswith("models/"):
        model = model[len("models/"):]
    if not key:
        raise GeminiError("ยังไม่ได้ตั้งค่า API Key ของ Gemini")
    if not model:
        raise GeminiError("ยังไม่ได้ระบุชื่อโมเดล Gemini")
    url = "%s/%s:generateContent" % (GEMINI_API_BASE, urllib.parse.quote(model, safe="-._"))
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json",
        "x-goog-api-key": key,
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            err_json = json.loads(exc.read().decode("utf-8", errors="replace"))
            detail = str((err_json.get("error") or {}).get("message") or "").strip()
        except Exception:
            detail = ""
        if not detail:
            detail = exc.reason if isinstance(exc.reason, str) else str(exc.reason)
        msg = "Gemini API ผิดพลาด (HTTP %s)" % exc.code
        if detail:
            msg += ": " + detail
        if exc.code in (401, 403) or "api key" in detail.lower() or "api_key" in detail.lower():
            msg += " — ตรวจสอบ API Key ในหน้าตั้งค่า Gemini"
        raise GeminiError(msg) from None
    except urllib.error.URLError as exc:
        raise GeminiError("เชื่อมต่อ Gemini ไม่ได้: %s" % exc.reason) from None
    except TimeoutError:
        raise GeminiError("เชื่อมต่อ Gemini หมดเวลา (timeout)") from None
    try:
        return json.loads(raw)
    except Exception:
        raise GeminiError("Gemini ส่งข้อมูลกลับมาในรูปแบบไม่ถูกต้อง") from None


def parse_gemini_items(text: str) -> List[dict]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[A-Za-z]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    data = None
    try:
        data = json.loads(raw)
    except Exception:
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end > start:
            try:
                data = json.loads(raw[start:end + 1])
            except Exception:
                data = None
        if data is None:
            start, end = raw.find("["), raw.rfind("]")
            if start != -1 and end > start:
                try:
                    data = json.loads(raw[start:end + 1])
                except Exception:
                    data = None
    if data is None:
        raise GeminiError("อ่าน JSON จากคำตอบ Gemini ไม่ได้")
    if isinstance(data, dict):
        items = data.get("items")
        if items is None and ("cleaned_text" in data or "status" in data):
            items = [data]
    elif isinstance(data, list):
        items = data
    else:
        items = None
    if not isinstance(items, list):
        raise GeminiError("คำตอบ Gemini ไม่มีรายการ items")
    return [it for it in items if isinstance(it, dict)]


def _gemini_model_chain(primary: str) -> List[str]:
    chain: List[str] = []
    for name in (primary, GEMINI_DEFAULT_MODEL, *GEMINI_FALLBACK_MODELS):
        m = (name or "").strip()
        if m.startswith("models/"):
            m = m[len("models/"):]
        if m and m not in chain:
            chain.append(m)
    return chain or [GEMINI_DEFAULT_MODEL]


def _gemini_error_should_fallback(message: str) -> bool:
    low = (message or "").lower()
    keys = (
        "http 404", "http 429", "http 500", "http 503", "http 504",
        "not found", "quota", "rate limit", "resource_exhausted",
        "overloaded", "unavailable", "exceeded",
    )
    return any(k in low for k in keys)


def _request_gemini_one_model(api_key: str, model: str, prompt: str,
                              timeout: float) -> List[dict]:
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
            "responseSchema": GEMINI_OUTPUT_SCHEMA,
        },
    }
    try:
        data = _gemini_post(api_key, model, payload, timeout)
    except GeminiError as exc:
        # Some models reject the legacy responseSchema fields; retry once relying
        # on the explicit JSON instructions in the prompt.
        msg = str(exc).lower()
        if "http 400" in msg and ("schema" in msg or "mime" in msg or "unknown name" in msg):
            payload["generationConfig"] = {"temperature": 0.1}
            data = _gemini_post(api_key, model, payload, timeout)
        else:
            raise
    return parse_gemini_items(_gemini_extract_text(data))


def request_gemini_review(api_key: str, model: str, rules_prompt: str,
                          items: List[Tuple[int, int, str]], timeout: float = 90.0,
                          on_model_used: Optional[Callable[[str], None]] = None) -> List[dict]:
    """Send OCR text lines (no images) + rules to Gemini and return the item list.

    Tries the configured model first, then falls back to other fast Flash-Lite
    models when the model is unavailable/over quota (HTTP 404/429/5xx etc.).
    """
    prompt = build_gemini_request_prompt(rules_prompt, items)
    models = _gemini_model_chain(model)
    failures: List[Tuple[str, str]] = []
    for i, name in enumerate(models):
        try:
            result = _request_gemini_one_model(api_key, name, prompt, timeout)
        except GeminiError as exc:
            failures.append((name, str(exc)))
            if i == len(models) - 1 or not _gemini_error_should_fallback(str(exc)):
                break
            continue
        if on_model_used is not None:
            try:
                on_model_used(name)
            except Exception:
                pass
        return result
    if len(failures) == 1:
        raise GeminiError(failures[0][1])
    raise GeminiError(
        "ลองโมเดลทั้งหมดแล้วไม่สำเร็จ:\n"
        + "\n".join("%s: %s" % (name, err) for name, err in failures)
    )


def test_gemini_connection(api_key: str, model: str, timeout: float = 20.0) -> str:
    payload = {
        "contents": [{"parts": [{"text": "ตอบกลับแค่คำว่า OK"}]}],
        "generationConfig": {"maxOutputTokens": 16},
    }
    data = _gemini_post(api_key, model, payload, timeout)
    return _gemini_extract_text(data)


def _as_int(value) -> Optional[int]:
    try:
        return int(str(value).strip())
    except Exception:
        return None


def collect_gemini_items(results: Dict[int, "PageResult"], pages: Iterable[int]
                         ) -> List[Tuple[int, int, str]]:
    """Collect (page1, line1, text) only for rows not reviewed by Gemini yet.

    Any row with a non-empty status (ok/fixed/suspect/discard) is considered
    already cleaned and is skipped so pressing review again is cheap.
    """
    items: List[Tuple[int, int, str]] = []
    for p in pages:
        res = results.get(p)
        if res is None:
            continue
        for i, ln in enumerate(res.lines, 1):
            if getattr(ln, "status", ""):
                continue
            items.append((p + 1, i, ln.text))
    return items


def plan_gemini_batches(items: List[Tuple[int, int, str]],
                        max_items: int = GEMINI_BATCH_MAX_ITEMS,
                        max_chars: int = GEMINI_BATCH_MAX_CHARS
                        ) -> List[List[Tuple[int, int, str]]]:
    """Split review items into batches limited by row count and total text chars."""
    batches: List[List[Tuple[int, int, str]]] = []
    current: List[Tuple[int, int, str]] = []
    chars = 0
    for it in items:
        text_len = len(str(it[2]))
        if current and (len(current) >= max_items or chars + text_len > max_chars):
            batches.append(current)
            current = []
            chars = 0
        current.append(it)
        chars += text_len
    if current:
        batches.append(current)
    return batches


def is_gemini_rate_limit_error(message: str) -> bool:
    low = (message or "").lower()
    if is_gemini_batch_too_large_error(low):
        return False
    keys = ("http 429", "too many requests", "resource_exhausted", "rate limit",
            "quota", "exceeded your current quota")
    return any(k in low for k in keys)


def is_gemini_batch_too_large_error(message: str) -> bool:
    low = (message or "").lower()
    keys = ("http 413", "too large", "payload size", "request size",
            "too many tokens", "token count", "exceeds the maximum",
            "input token", "maximum number of tokens")
    return any(k in low for k in keys)


def apply_gemini_items(results: Dict[int, "PageResult"],
                       expected_items: List[Tuple[int, int, str]],
                       raw_items: List[dict]) -> Dict[str, int]:
    """Apply Gemini's per-line verdicts to the matching PageResult lines in place.

    The program re-validates every cleaned text with its own S10 check digit, so a
    Gemini answer can be downgraded to 'suspect' but never trusted blindly.
    expected_items: list of (page_number_1based, line_number_1based, ocr_text_snapshot).
    Returns counts per final status.
    """
    stats = {"ok": 0, "fixed": 0, "suspect": 0, "discard": 0, "missing": 0}
    by_key: Dict[Tuple[int, int], dict] = {}
    for it in raw_items or []:
        p = _as_int(it.get("page"))
        l = _as_int(it.get("line"))
        if p is not None and l is not None:
            by_key[(p, l)] = it
    for pos, (page_no, line_no, _snapshot) in enumerate(expected_items):
        res = results.get(int(page_no) - 1)
        idx = int(line_no) - 1
        if res is None or not (0 <= idx < len(res.lines)):
            stats["missing"] += 1
            continue
        ln = res.lines[idx]
        raw = by_key.get((int(page_no), int(line_no)))
        if raw is None and pos < len(raw_items or []):
            cand = raw_items[pos]
            cand_free = _as_int(cand.get("page")) is None or _as_int(cand.get("line")) is None
            if cand_free or (int(page_no), int(line_no)) not in by_key:
                raw = cand
        if raw is None:
            ln.status = "suspect"
            ln.issues = "Gemini ไม่ได้ตอบกลับรายการนี้"
            stats["suspect"] += 1
            continue

        base_text = ln.original_text if ln.original_text is not None else ln.text
        if ln.original_text is None:
            ln.original_text = ln.text
        ai_status = str(raw.get("status") or "").strip().lower()
        ai_issues = str(raw.get("issues") or "").strip()
        cleaned = normalize_tracking_text(str(raw.get("cleaned_text") or ""))
        raw_cands = raw.get("candidates") or []
        if not isinstance(raw_cands, list):
            raw_cands = []
        candidates: List[str] = []
        for c in raw_cands:
            nc = normalize_tracking_text(c)
            if (nc and nc not in candidates and nc != cleaned
                    and validate_tracking(nc)["ok"]):
                candidates.append(nc)
        candidates = candidates[:5]

        if ai_status == "discard" or not cleaned:
            ln.status = "discard"
            ln.text = base_text
            ln.issues = ai_issues or "ไม่ใช่เลขพัสดุ"
            ln.candidates = []
            stats["discard"] += 1
            continue

        verdict = validate_tracking(cleaned)
        if verdict["ok"]:
            ln.text = verdict["normalized"]
            if ln.text != base_text:
                ln.status = "fixed"
                ln.issues = ai_issues or "แก้ไขจากข้อความ OCR เดิม"
            else:
                ln.status = "ok"
                ln.issues = ""
            ln.candidates = []
            stats[ln.status] += 1
            continue

        # Not valid according to our own format/check digit -> always flag as suspect.
        ln.text = cleaned if ai_status != "discard" else base_text
        ln.status = "suspect"
        reasons = []
        if not verdict["format_ok"]:
            reasons.append("รูปแบบไม่ใช่ 2 ตัวอักษร + 9 หลัก + TH")
        elif not verdict["s10_ok"]:
            reasons.append("check digit S10 ไม่ผ่าน")
        if ai_issues:
            reasons.append(ai_issues)
        ln.issues = " · ".join(reasons)
        ln.candidates = candidates
        stats["suspect"] += 1
    return stats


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
    edited: bool = False              # True once the user corrected the text in the GUI
    original_text: Optional[str] = None   # OCR text before the Gemini review changed it
    status: str = ""                  # "" (not reviewed) or ok / fixed / suspect / discard
    issues: str = ""                  # review notes shown in the detail panel
    candidates: List[str] = field(default_factory=list)  # S10-valid alternatives suggested by Gemini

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


def run_ocr_page(doc, page_index: int, rect: Rect, engine, lang: str, dpi: int = 200,
                 scale_mode: str = "auto") -> PageResult:
    full = render_page_rgb(doc, page_index, dpi)
    crop = crop_pil(full, rect)
    lines, scale, elapsed = ocr_crop(engine, crop, scale_mode)
    return PageResult(page=page_index, rect=clamp_rect(rect), dpi=int(dpi), scale=scale,
                      lang=lang, crop_size=(crop.width, crop.height), lines=lines, elapsed=elapsed)


def run_ocr_job(pdf_path: str, jobs: List[Tuple[int, Rect]], lang: str = "latin", dpi: int = 200,
                scale_mode: str = "auto",
                on_result: Optional[Callable[[PageResult], None]] = None,
                on_progress: Optional[Callable[[int, int, str], None]] = None,
                cancel_event=None) -> List[PageResult]:
    """OCR a list of (0-based page, normalized rect). Creates its own document handle + engine."""
    results: List[PageResult] = []
    doc = open_document(pdf_path)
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


def _is_discarded(ln: TextLine) -> bool:
    return getattr(ln, "status", "") == "discard"


def _export_lines(res: PageResult, include_discarded: bool):
    """Yield (1-based original line index, TextLine) for export."""
    for i, ln in enumerate(res.lines, 1):
        if not include_discarded and _is_discarded(ln):
            continue
        yield i, ln


def build_plain_text(results: Dict[int, PageResult], include_page_headers: bool = False,
                     include_discarded: bool = False) -> str:
    chunks: List[str] = []
    for res in sorted_results(results):
        if include_page_headers:
            chunks.append("=== หน้า %d ===" % (res.page + 1))
        for _i, ln in _export_lines(res, include_discarded):
            chunks.append(ln.text)
    return "\n".join(chunks)


def export_txt(results: Dict[int, PageResult], path: str, include_page_headers: bool = False,
               include_discarded: bool = False) -> int:
    text = build_plain_text(results, include_page_headers, include_discarded)
    if text and not text.endswith("\n"):
        text += "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return sum(1 for res in results.values() for _ in _export_lines(res, include_discarded))


def export_csv(results: Dict[int, PageResult], path: str,
               include_discarded: bool = False) -> int:
    n = 0
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["page", "line", "text", "confidence", "status", "issue"])
        for res in sorted_results(results):
            for i, ln in _export_lines(res, include_discarded):
                w.writerow([res.page + 1, i, ln.text, "%.4f" % ln.score,
                            getattr(ln, "status", ""), getattr(ln, "issues", "")])
                n += 1
    return n
