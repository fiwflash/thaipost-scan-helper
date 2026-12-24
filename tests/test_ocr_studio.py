"""Headless tests for the non-GUI core of ThaiPost OCR Studio."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "ocr_studio"))

import core  # noqa: E402


class CropPlanTests(unittest.TestCase):
    def test_rough_and_fine_overrides(self):
        plan = core.CropPlan()
        self.assertEqual(plan.effective(0), core.FULL_RECT)
        self.assertEqual(plan.source(0), "full")

        plan.set_override(0, (0.1, 0.2, 0.3, 0.8))
        self.assertEqual(plan.source(0), "override")
        self.assertEqual(plan.effective(0), (0.1, 0.2, 0.3, 0.8))
        self.assertEqual(plan.source(1), "full")

        plan.apply_rough((0.5, 0.1, 0.7, 0.9))
        self.assertEqual(plan.source(0), "rough")
        self.assertEqual(plan.overrides, {})
        self.assertEqual(plan.effective(3), (0.5, 0.1, 0.7, 0.9))

        plan.set_override(3, (0.55, 0.15, 0.65, 0.85))
        self.assertEqual(plan.effective(3), (0.55, 0.15, 0.65, 0.85))
        self.assertEqual(plan.effective(2), (0.5, 0.1, 0.7, 0.9))
        self.assertTrue(plan.clear_override(3))
        self.assertEqual(plan.effective(3), (0.5, 0.1, 0.7, 0.9))
        self.assertFalse(plan.clear_override(3))

    def test_clamp_and_reversed_coords(self):
        self.assertEqual(core.clamp_rect((0.8, 0.9, 0.2, 0.1)), (0.2, 0.1, 0.8, 0.9))
        self.assertEqual(core.clamp_rect((-1, 2, 3, -2)), (0.0, 0.0, 1.0, 1.0))

    def test_sidecar_round_trip_and_helpers(self):
        plan = core.CropPlan(rough=(0.1, 0.2, 0.4, 0.6), overrides={2: (0.2, 0.25, 0.35, 0.55)})
        with tempfile.TemporaryDirectory() as td:
            pdf = os.path.join(td, "fake.pdf")
            core.save_sidecar(pdf, plan)
            self.assertTrue(os.path.exists(core.sidecar_path(pdf)))
            loaded = core.load_sidecar(pdf)
            self.assertEqual(loaded.to_dict(), plan.to_dict())
            # missing sidecar -> empty plan
            self.assertEqual(core.load_sidecar(os.path.join(td, "none.pdf")).to_dict(), core.CropPlan().to_dict())

    def test_crop_pixels_and_pil(self):
        box = core.crop_pixel_box((0.1, 0.2, 0.9, 0.8), 1000, 500)
        self.assertEqual(box, (100, 100, 900, 400))
        img = Image.new("RGB", (1000, 500), "white")
        crop = core.crop_pil(img, (0.1, 0.2, 0.9, 0.8))
        self.assertEqual(crop.size, (800, 300))
        # tiny rects still produce a usable crop
        self.assertEqual(len(core.crop_pixel_box((0.5, 0.5, 0.5, 0.5), 100, 100)), 4)

    def test_choose_scale(self):
        self.assertEqual(core.choose_scale(80, 800, "auto"), 2.0)
        self.assertEqual(core.choose_scale(100, 300, "auto"), 3.0)
        self.assertEqual(core.choose_scale(689, 1000, "auto"), 1.0)
        self.assertEqual(core.choose_scale(10, 10, "3"), 3.0)
        self.assertEqual(core.choose_scale(10, 10, "1"), 1.0)


class ImageFilterTests(unittest.TestCase):
    def test_filters_keep_size_and_clarify(self):
        img = Image.new("RGB", (160, 60), "white")
        draw = ImageDraw.Draw(img)
        draw.rectangle((20, 15, 140, 45), fill=(90, 90, 90))
        draw.rectangle((30, 22, 130, 38), fill=(20, 20, 20))
        for key in core.FILTER_KEYS:
            out = core.apply_image_filter(img, key)
            self.assertEqual(out.size, img.size, key)
            self.assertEqual(out.mode, "RGB", key)
        # Threshold produces pure black/white pixels
        bin_img = core.apply_image_filter(img, "threshold").convert("L")
        hist = bin_img.histogram()
        used = {i for i, c in enumerate(hist) if c}
        self.assertEqual(used, {0, 255})
        # Invert turns dark text on a light background into light text on dark
        inv = core.apply_image_filter(img, "invert").convert("L")
        self.assertLess(inv.getpixel((5, 5)), inv.getpixel((80, 30)))
        # Sharpening/contrast change pixel values
        self.assertNotEqual(core.apply_image_filter(img, "sharp").tobytes(), img.tobytes())
        self.assertNotEqual(core.apply_image_filter(img, "contrast").tobytes(), img.tobytes())
        # Original and unknown keys return the input unchanged
        self.assertIs(core.apply_image_filter(img, "original"), img)
        self.assertIs(core.apply_image_filter(img, "unknown"), img)


class DocumentInputTests(unittest.TestCase):
    def test_image_formats_multipage_and_transparency(self):
        from PIL import features
        with tempfile.TemporaryDirectory() as td:
            # RGBA PNG -> transparent pixels flattened onto white
            rgba = Image.new("RGBA", (120, 80), (0, 0, 0, 0))
            draw = ImageDraw.Draw(rgba)
            draw.rectangle((10, 10, 50, 30), fill=(0, 0, 0, 255))
            png = os.path.join(td, "a.png")
            rgba.save(png)
            doc = core.open_document(png)
            self.assertIsInstance(doc, core.ImageDocument)
            self.assertEqual(doc.page_count, 1)
            img = core.render_page_rgb(doc, 0, 72)   # dpi ignored for images
            self.assertEqual((img.size, img.mode), ((120, 80), "RGB"))
            self.assertEqual(img.getpixel((0, 0)), (255, 255, 255))
            self.assertEqual(img.getpixel((20, 20)), (0, 0, 0))
            doc.close()

            rgb = Image.new("RGB", (64, 48), (10, 20, 30))
            formats = [("jpg", "JPEG"), ("bmp", "BMP")]
            if features.check("webp"):
                formats.append(("webp", "WEBP"))
            for ext, _fmt in formats:
                p = os.path.join(td, "a." + ext)
                rgb.save(p)
                d = core.open_document(p)
                self.assertEqual(d.page_count, 1)
                out = core.render_page_rgb(d, 0, 300)
                self.assertEqual(out.size, rgb.size)
                d.close()

            # Multi-page TIFF -> one page per frame
            p1 = Image.new("RGB", (40, 30), "red")
            p2 = Image.new("RGB", (50, 35), "blue")
            tif = os.path.join(td, "multi.tiff")
            p1.save(tif, save_all=True, append_images=[p2])
            d = core.open_document(tif)
            self.assertEqual(d.page_count, 2)
            self.assertEqual(core.render_page_rgb(d, 0).size, (40, 30))
            page2 = core.render_page_rgb(d, 1)
            self.assertEqual(page2.size, (50, 35))
            self.assertEqual(page2.getpixel((5, 5)), (0, 0, 255))
            d.close()

    def test_jpeg_exif_orientation_is_applied(self):
        with tempfile.TemporaryDirectory() as td:
            img = Image.new("RGB", (120, 80), "white")
            # Fill right half black so rotation direction is visible
            ImageDraw.Draw(img).rectangle((60, 0, 119, 79), fill="black")
            exif = Image.Exif()
            exif[274] = 6   # rotate 90 CW on display
            p = os.path.join(td, "rot.jpg")
            img.save(p, exif=exif)
            d = core.open_document(p)
            out = core.render_page_rgb(d, 0)
            self.assertEqual(out.size, (80, 120))
            d.close()


class TrackingAndGeminiTests(unittest.TestCase):
    def _line(self, text, score=0.9):
        return core.TextLine(text=text, score=score,
                             box=[[0, 0], [100, 0], [100, 20], [0, 20]],
                             x0=0, y0=0, x1=100, y1=20, cx=50, cy=10)

    def _results(self, lines):
        return {0: core.PageResult(page=0, rect=(0, 0, 1, 1), dpi=150, scale=1.0, lang="latin",
                                   crop_size=(100, 100), lines=lines)}

    def test_check_digit_and_tracking_validation(self):
        self.assertEqual(core.check_digit("12855141"), 7)
        self.assertTrue(core.validate_tracking("BP128551417TH")["ok"])
        v = core.validate_tracking("bp 1285-51417 th")
        self.assertTrue(v["ok"] and v["normalized"] == "BP128551417TH")
        bad = core.validate_tracking("BP128551418TH")
        self.assertFalse(bad["ok"])
        self.assertTrue(bad["format_ok"] and not bad["s10_ok"])
        wrong_fmt = core.validate_tracking("BP12855141TH")
        self.assertFalse(wrong_fmt["format_ok"])
        # Generic 2-letter + 9-digit + TH format (not only BP)
        digits8 = "12345678"
        generic = "AA" + digits8 + str(core.check_digit(digits8)) + "TH"
        self.assertTrue(core.validate_tracking(generic)["ok"])

    def test_config_roundtrip_and_defaults(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "sub", "config.json")
            cfg = core.load_config(path)
            self.assertEqual(cfg["model"], core.GEMINI_DEFAULT_MODEL)
            self.assertEqual(core.GEMINI_DEFAULT_MODEL, "gemini-3.5-flash-lite")
            self.assertIn("gemini-3.1-flash-lite", core.GEMINI_FALLBACK_MODELS)
            self.assertIn("S10", cfg["prompt"])
            self.assertIn("AA123456789TH", cfg["prompt"])
            saved = core.save_config({"api_key": "k123", "model": "my-model", "prompt": "MY RULES"}, path)
            self.assertTrue(saved)
            loaded = core.load_config(path)
            self.assertEqual(loaded, {"api_key": "k123", "model": "my-model", "prompt": "MY RULES"})
            # Empty model/prompt fall back to defaults on save
            core.save_config({"api_key": "k", "model": "  ", "prompt": ""}, path)
            loaded = core.load_config(path)
            self.assertEqual(loaded["model"], core.GEMINI_DEFAULT_MODEL)
            self.assertEqual(loaded["prompt"], core.DEFAULT_GEMINI_PROMPT)

    def test_prompt_and_parse_helpers(self):
        prompt = core.build_gemini_request_prompt("MY RULES", [(1, 2, "8P128551417T")])
        self.assertIn("MY RULES", prompt)
        self.assertIn('"page": 1', prompt)
        self.assertIn('"line": 2', prompt)
        self.assertIn("8P128551417T", prompt)
        self.assertIn("candidates", prompt)
        # Fenced / embedded JSON parsing
        payload = {"items": [{"page": 1, "line": 1, "cleaned_text": "X", "status": "ok",
                              "issues": "", "candidates": []}]}
        self.assertEqual(len(core.parse_gemini_items("```json\n%s\n```" % json.dumps(payload))), 1)
        self.assertEqual(core.parse_gemini_items("Here: %s done" % json.dumps(payload))[0]["cleaned_text"], "X")
        self.assertEqual(len(core.parse_gemini_items(json.dumps(payload["items"]))), 1)
        with self.assertRaises(core.GeminiError):
            core.parse_gemini_items("not json at all")

    def test_request_uses_text_only_and_retries_schema_error(self):
        ok_body = {"candidates": [{"content": {"parts": [{"text": json.dumps({"items": [
            {"page": 1, "line": 1, "cleaned_text": "BP128551417TH", "status": "fixed",
             "issues": "", "candidates": []}]})}]}}]}
        calls = []

        def fake_post(api_key, model, payload, timeout=90.0):
            calls.append({"api_key": api_key, "model": model,
                          "payload": json.loads(json.dumps(payload)), "timeout": timeout})
            if len(calls) == 1:
                raise core.GeminiError('Gemini API ผิดพลาด (HTTP 400): Unknown name "responseSchema"')
            return ok_body

        with mock.patch.object(core, "_gemini_post", side_effect=fake_post):
            items = core.request_gemini_review("key", "gemini-test", "RULES", [(1, 1, "8P...T")])
        self.assertEqual(items[0]["cleaned_text"], "BP128551417TH")
        self.assertEqual(len(calls), 2)
        first_payload = calls[0]["payload"]
        self.assertEqual(first_payload["generationConfig"]["responseMimeType"], "application/json")
        self.assertIn("responseSchema", first_payload["generationConfig"])
        # No image data is sent, only text
        self.assertNotIn("inline_data", json.dumps(first_payload))
        self.assertNotIn("inlineData", json.dumps(first_payload))
        self.assertEqual(calls[1]["payload"]["generationConfig"], {"temperature": 0.1})
        self.assertEqual(calls[0]["api_key"], "key")

        # Non-retryable errors (bad API key) are raised without trying fallback models
        calls.clear()

        def fail_post(api_key, model, payload, timeout=90.0):
            calls.append((model, payload))
            raise core.GeminiError("Gemini API ผิดพลาด (HTTP 401): API key not valid")

        with mock.patch.object(core, "_gemini_post", side_effect=fail_post):
            with self.assertRaises(core.GeminiError) as ctx:
                core.request_gemini_review("key", "gemini-test", "RULES", [(1, 1, "x")])
        self.assertEqual(len(calls), 1)
        self.assertIn("HTTP 401", str(ctx.exception))

    def test_request_falls_back_to_fast_model_on_quota_or_unavailable(self):
        ok_body = {"candidates": [{"content": {"parts": [{"text": json.dumps({"items": [
            {"page": 1, "line": 1, "cleaned_text": "BP128551417TH", "status": "fixed",
             "issues": "", "candidates": []}]})}]}}]}
        calls = []
        used = []

        def fake_post(api_key, model, payload, timeout=90.0):
            calls.append(model)
            if model == "my-primary":
                raise core.GeminiError("Gemini API ผิดพลาด (HTTP 429): quota exceeded")
            if model == core.GEMINI_DEFAULT_MODEL:
                raise core.GeminiError("Gemini API ผิดพลาด (HTTP 404): model not found")
            return ok_body

        with mock.patch.object(core, "_gemini_post", side_effect=fake_post):
            items = core.request_gemini_review(
                "key", "my-primary", "RULES", [(1, 1, "8P...T")], on_model_used=used.append)
        self.assertEqual(items[0]["cleaned_text"], "BP128551417TH")
        self.assertEqual(calls, ["my-primary", core.GEMINI_DEFAULT_MODEL, "gemini-3.1-flash-lite"])
        self.assertEqual(used, ["gemini-3.1-flash-lite"])

        # All models exhausted -> combined error message lists the attempts
        calls.clear()

        def always_quota(api_key, model, payload, timeout=90.0):
            calls.append(model)
            raise core.GeminiError("Gemini API ผิดพลาด (HTTP 429): quota exceeded")

        with mock.patch.object(core, "_gemini_post", side_effect=always_quota):
            with self.assertRaises(core.GeminiError) as ctx:
                core.request_gemini_review("key", "my-primary", "RULES", [(1, 1, "x")])
        self.assertEqual(calls, ["my-primary", core.GEMINI_DEFAULT_MODEL,
                                 "gemini-3.1-flash-lite", "gemini-2.5-flash-lite"])
        self.assertIn("ลองโมเดลทั้งหมดแล้วไม่สำเร็จ", str(ctx.exception))

    def test_batch_planning_and_skip_reviewed(self):
        items = [(1, i, "BP1285514%02dTH" % i) for i in range(1, 6)]
        batches = core.plan_gemini_batches(items, max_items=2, max_chars=1000)
        self.assertEqual([len(b) for b in batches], [2, 2, 1])
        self.assertEqual([it for b in batches for it in b], items)
        # Character budget splits even when the row count is small
        long_items = [(1, 1, "a" * 50), (1, 2, "b" * 50), (1, 3, "c" * 10)]
        batches = core.plan_gemini_batches(long_items, max_items=10, max_chars=80)
        self.assertEqual([len(b) for b in batches], [1, 2])
        self.assertEqual(core.plan_gemini_batches([]), [])
        # A single very long row still yields one batch (never dropped)
        self.assertEqual(len(core.plan_gemini_batches([(1, 1, "x" * 9999)])), 1)

        lines = [self._line("new"), self._line("done-ok"), self._line("done-fixed"),
                 self._line("done-discard"), self._line("done-suspect"), self._line("new2")]
        lines[1].status = "ok"
        lines[2].status = "fixed"
        lines[3].status = "discard"
        lines[4].status = "suspect"
        results = self._results(lines)
        collected = core.collect_gemini_items(results, [0])
        self.assertEqual(collected, [(1, 1, "new"), (1, 6, "new2")])
        self.assertEqual(core.collect_gemini_items(results, [99]), [])

        self.assertTrue(core.is_gemini_rate_limit_error("Gemini API ผิดพลาด (HTTP 429): quota exceeded"))
        self.assertTrue(core.is_gemini_rate_limit_error("RESOURCE_EXHAUSTED: rate limit"))
        self.assertTrue(core.is_gemini_batch_too_large_error(
            "Gemini API ผิดพลาด (HTTP 400): The input token count exceeds the maximum number of tokens allowed"))
        self.assertFalse(core.is_gemini_rate_limit_error(
            "The input token count exceeds the maximum number of tokens allowed"))
        self.assertFalse(core.is_gemini_rate_limit_error("Gemini API ผิดพลาด (HTTP 401): API key not valid"))
        self.assertFalse(core.is_gemini_batch_too_large_error("Gemini API ผิดพลาด (HTTP 429): quota"))

    def test_apply_gemini_items_revalidates_and_marks(self):
        digits8 = "12345678"
        valid_generic = "AA" + digits8 + str(core.check_digit(digits8)) + "TH"
        lines = [
            self._line("8P128551417T"),
            self._line("BP128551418TH"),
            self._line("BP128551417TH"),
            self._line(valid_generic),
            self._line("20.00"),
            self._line("MISSING"),
        ]
        results = self._results(lines)
        expected = [(1, i, ln.text) for i, ln in enumerate(lines, 1)]
        raw = [
            {"page": 1, "line": 1, "cleaned_text": "BP 1285-51417 TH", "status": "fixed",
             "issues": "B/8", "candidates": []},
            {"page": 1, "line": 2, "cleaned_text": "BP128551418TH", "status": "ok",
             "issues": "", "candidates": ["BP128551417TH", "bad"]},
            {"page": 1, "line": 3, "cleaned_text": "BP128551417TH", "status": "ok",
             "issues": "", "candidates": []},
            {"page": 1, "line": 4, "cleaned_text": valid_generic, "status": "ok",
             "issues": "", "candidates": []},
            {"page": 1, "line": 5, "cleaned_text": "", "status": "discard",
             "issues": "น้ำหนัก", "candidates": []},
        ]
        stats = core.apply_gemini_items(results, expected, raw)
        self.assertEqual(stats["fixed"], 1)
        self.assertEqual(stats["suspect"], 2)   # bad S10 + missing reply
        self.assertEqual(stats["ok"], 2)
        self.assertEqual(stats["discard"], 1)
        l1, l2, l3, l4, l5, l6 = lines
        self.assertEqual(l1.text, "BP128551417TH")
        self.assertEqual(l1.status, "fixed")
        self.assertEqual(l1.original_text, "8P128551417T")
        self.assertEqual(l1.issues, "B/8")
        # Gemini said ok, but our S10 check rejects -> suspect
        self.assertEqual(l2.status, "suspect")
        self.assertIn("S10", l2.issues)
        self.assertEqual(l2.candidates, ["BP128551417TH"])
        self.assertEqual(l3.status, "ok")
        self.assertEqual(l4.status, "ok")
        self.assertEqual(l5.status, "discard")
        self.assertEqual(l5.text, "20.00")
        self.assertEqual(l5.issues, "น้ำหนัก")
        self.assertEqual(l6.status, "suspect")
        self.assertIn("ไม่ได้ตอบกลับ", l6.issues)

    def test_exports_skip_discarded_and_keep_line_numbers(self):
        lines = [self._line("BP128551417TH"), self._line("20.00"), self._line("BP128551418TH")]
        lines[0].status = "fixed"
        lines[1].status = "discard"
        lines[1].issues = "น้ำหนัก"
        lines[2].status = "suspect"
        lines[2].issues = "check digit S10 ไม่ผ่าน"
        results = self._results(lines)
        self.assertEqual(core.build_plain_text(results), "BP128551417TH\nBP128551418TH")
        self.assertIn("20.00", core.build_plain_text(results, include_discarded=True))
        with tempfile.TemporaryDirectory() as td:
            txt = os.path.join(td, "out.txt")
            csvp = os.path.join(td, "out.csv")
            self.assertEqual(core.export_txt(results, txt), 2)
            with open(txt, encoding="utf-8") as f:
                self.assertEqual(f.read(), "BP128551417TH\nBP128551418TH\n")
            self.assertEqual(core.export_csv(results, csvp), 2)
            with open(csvp, encoding="utf-8-sig") as f:
                text = f.read()
            self.assertIn("page,line,text,confidence,status,issue", text)
            self.assertIn("1,1,BP128551417TH,0.9000,fixed,", text)
            self.assertIn("1,3,BP128551418TH,0.9000,suspect,check digit S10 ไม่ผ่าน", text)
            self.assertNotIn("20.00", text)
            # include_discarded restores non-barcode rows
            self.assertEqual(core.export_csv(results, csvp, include_discarded=True), 3)
            with open(csvp, encoding="utf-8-sig") as f:
                self.assertIn("1,2,20.00,0.9000,discard,น้ำหนัก", f.read())


class ReadingOrderAndExportTests(unittest.TestCase):
    def _line(self, text, x0, y0, x1, y1, score=0.9):
        return core.TextLine(text=text, score=score,
                             box=[[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
                             x0=x0, y0=y0, x1=x1, y1=y1, cx=(x0 + x1) / 2, cy=(y0 + y1) / 2)

    def test_reading_order_groups_rows(self):
        # Second-column text on the same visual row is slightly shifted vertically.
        lines = [
            self._line("B", 200, 103, 280, 123),
            self._line("A", 10, 100, 90, 120),
            self._line("D", 10, 150, 90, 170),
            self._line("C", 200, 98, 280, 118),
        ]
        ordered = [l.text for l in core.sort_reading_order(lines)]
        self.assertEqual(ordered, ["A", "C", "B", "D"])

    def test_export_txt_csv(self):
        lines = [self._line("BP128551417TH", 0, 0, 150, 20, 0.98),
                 self._line("BP128551448TH", 0, 30, 150, 50, 0.62)]
        results = {0: core.PageResult(page=0, rect=(0, 0, 1, 1), dpi=150, scale=2.0, lang="latin",
                                      crop_size=(100, 60), lines=lines),
                   1: core.PageResult(page=1, rect=(0, 0, 1, 1), dpi=150, scale=1.0, lang="latin",
                                      crop_size=(100, 60), lines=[self._line("HELLO", 0, 0, 80, 20)])}
        self.assertEqual(core.build_plain_text(results), "BP128551417TH\nBP128551448TH\nHELLO")
        self.assertIn("=== หน้า 2 ===", core.build_plain_text(results, True))
        with tempfile.TemporaryDirectory() as td:
            txt = os.path.join(td, "out.txt")
            csvp = os.path.join(td, "out.csv")
            self.assertEqual(core.export_txt(results, txt), 3)
            with open(txt, encoding="utf-8") as f:
                self.assertEqual(f.read(), "BP128551417TH\nBP128551448TH\nHELLO\n")
            self.assertEqual(core.export_csv(results, csvp), 3)
            with open(csvp, encoding="utf-8-sig") as f:
                text = f.read()
            self.assertIn("page,line,text,confidence", text)
            self.assertIn("1,1,BP128551417TH,0.9800", text)
            self.assertIn("2,1,HELLO,0.9000", text)

    def test_edited_text_is_used_by_exports(self):
        line = self._line("WR0NG", 0, 0, 80, 20, 0.9)
        self.assertFalse(line.edited)
        line.text = "RIGHT"
        line.edited = True
        results = {0: core.PageResult(page=0, rect=(0, 0, 1, 1), dpi=150, scale=1.0, lang="latin",
                                      crop_size=(100, 60), lines=[line])}
        self.assertEqual(core.build_plain_text(results), "RIGHT")
        with tempfile.TemporaryDirectory() as td:
            txt = os.path.join(td, "edited.txt")
            csvp = os.path.join(td, "edited.csv")
            core.export_txt(results, txt)
            core.export_csv(results, csvp)
            with open(txt, encoding="utf-8") as f:
                self.assertEqual(f.read(), "RIGHT\n")
            with open(csvp, encoding="utf-8-sig") as f:
                self.assertIn("1,1,RIGHT,0.9000", f.read())


class OcrEngineTests(unittest.TestCase):
    def test_latin_ocr_on_synthetic_crop(self):
        # Build a clean RGB image and run the same OCR path the GUI uses.
        img = Image.new("RGB", (760, 150), "white")
        draw = ImageDraw.Draw(img)
        font = None
        for name in ("arial.ttf", "segoeui.ttf", "consola.ttf"):
            try:
                font = ImageFont.truetype(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", name), 44)
                break
            except Exception:
                continue
        if font is None:
            self.skipTest("no usable Windows font found")
        draw.text((30, 40), "BP128788308TH", fill="black", font=font)
        engine = core.create_engine("latin")
        lines, scale, elapsed = core.ocr_crop(engine, img, "auto")
        joined = "".join("".join(l.text.split()) for l in lines).upper()
        self.assertIn("BP128788308TH", joined)
        self.assertGreater(scale, 1.0)
        self.assertGreater(elapsed, 0.0)

    def test_pdf_run_job_with_rect(self):
        import pymupdf
        img = Image.new("RGB", (800, 220), "white")
        draw = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "arial.ttf"), 52)
        except Exception:
            self.skipTest("arial.ttf not found")
        draw.text((30, 60), "BP128788311TH", fill="black", font=font)
        with tempfile.TemporaryDirectory() as td:
            png = os.path.join(td, "p.png")
            img.save(png)
            pdfp = os.path.join(td, "t.pdf")
            doc = pymupdf.open()
            page = doc.new_page(width=800, height=220)
            page.insert_image(pymupdf.Rect(0, 0, 800, 220), filename=png)
            doc.save(pdfp)
            doc.close()
            got = []
            results = core.run_ocr_job(pdfp, [(0, (0.0, 0.0, 1.0, 1.0))], lang="latin", dpi=72,
                                       scale_mode="1", on_result=lambda r: got.append(r))
            self.assertEqual(len(results), 1)
            self.assertIs(got[0], results[0])
            joined = "".join("".join(l.text.split()) for l in results[0].lines).upper()
            self.assertIn("BP128788311TH", joined)

    def test_image_file_run_job(self):
        img = Image.new("RGB", (800, 220), "white")
        draw = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "arial.ttf"), 52)
        except Exception:
            self.skipTest("arial.ttf not found")
        draw.text((30, 60), "BP128788311TH", fill="black", font=font)
        with tempfile.TemporaryDirectory() as td:
            png = os.path.join(td, "scan.png")
            img.save(png)
            results = core.run_ocr_job(png, [(0, (0.0, 0.0, 1.0, 1.0))], lang="latin", dpi=150,
                                       scale_mode="1")
            self.assertEqual(len(results), 1)
            joined = "".join("".join(l.text.split()) for l in results[0].lines).upper()
            self.assertIn("BP128788311TH", joined)


if __name__ == "__main__":
    unittest.main(verbosity=2)
