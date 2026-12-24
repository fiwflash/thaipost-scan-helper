"""Headless tests for the non-GUI core of ThaiPost OCR Studio."""
import os
import sys
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
