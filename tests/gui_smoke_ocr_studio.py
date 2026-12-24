"""GUI smoke test for ThaiPost OCR Studio.

Drives the real Tk app: opens a temporary copy of the sample PDF, draws a rough
crop on page 1 with mouse events, applies it to all pages, draws a fine override
on page 2, runs OCR on pages 1-2 (real RapidOCR), checks results + sidecar +
export, and saves screenshots for visual inspection.

Usage: python tests/gui_smoke_ocr_studio.py [sample.pdf]
"""
import os
import shutil
import sys
import tempfile
import time

from PIL import ImageGrab

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "ocr_studio"))
import app as appmod  # noqa: E402
import core  # noqa: E402

SAMPLE = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("OCR_STUDIO_SAMPLE_PDF", "")
SHOT_DIR = os.environ.get("OCR_STUDIO_SHOT_DIR") or tempfile.mkdtemp(prefix="ocrstudio_shots_")
os.makedirs(SHOT_DIR, exist_ok=True)


def pump(app, seconds=0.3):
    end = time.time() + seconds
    while time.time() < end:
        app.update()
        time.sleep(0.02)


def drag_rect(app, rect):
    """Draw a crop rectangle (normalized) on the crop canvas using mouse events."""
    app.update()
    ox, oy, scale, iw, ih = app._crop_view
    def pt(x, y):
        return int(round(ox + x * iw * scale)), int(round(oy + y * ih * scale))
    x0, y0 = pt(rect[0], rect[1])
    x1, y1 = pt(rect[2], rect[3])
    cv = app.crop_canvas
    cv.event_generate("<ButtonPress-1>", x=x0, y=y0)
    app.update()
    cv.event_generate("<B1-Motion>", x=(x0 + x1) // 2, y=(y0 + y1) // 2)
    app.update()
    cv.event_generate("<B1-Motion>", x=x1, y=y1)
    app.update()
    cv.event_generate("<ButtonRelease-1>", x=x1, y=y1)
    app.update()


def screenshot(app, name):
    # Bring window to front, then grab the whole screen region occupied by it.
    app.lift()
    app.focus_force()
    pump(app, 0.35)
    path = os.path.join(SHOT_DIR, name)
    x, y = app.winfo_rootx(), app.winfo_rooty()
    w, h = app.winfo_width(), app.winfo_height()
    try:
        im = ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True)
    except Exception:
        im = ImageGrab.grab(all_screens=True)
    im.save(path)
    print("screenshot:", path, im.size)


def main():
    if not SAMPLE or not os.path.exists(SAMPLE):
        print("sample PDF not found. Usage: python tests/gui_smoke_ocr_studio.py <sample.pdf>")
        print("(or set OCR_STUDIO_SAMPLE_PDF)")
        sys.exit(2)
    td = tempfile.mkdtemp(prefix="ocrstudio_smoke_")
    pdf = os.path.join(td, "sample.pdf")
    shutil.copy2(SAMPLE, pdf)

    # Never block the automated run on dialogs.
    appmod.messagebox.askyesno = lambda *a, **k: True
    appmod.messagebox.showinfo = lambda *a, **k: "ok"
    appmod.messagebox.showwarning = lambda *a, **k: "ok"
    appmod.messagebox.showerror = lambda *a, **k: print("ERROR DIALOG:", a[:2])

    app = appmod.OCRStudioApp()
    pump(app, 0.4)
    app.open_path(pdf)
    pump(app, 0.5)
    assert app.page_count == 52, app.page_count

    # --- Rough crop on page 1 (barcode column) and apply to all pages
    rough = (0.49, 0.10, 0.64, 0.96)
    drag_rect(app, rough)
    assert app.current_page == 0
    assert 0 in app.plan.overrides, app.plan.to_dict()
    got = app.plan.overrides[0]
    print("page1 override after drag:", tuple(round(v, 3) for v in got))
    assert abs(got[0] - rough[0]) < 0.01 and abs(got[2] - rough[2]) < 0.01
    screenshot(app, "ocrstudio_crop_rough.png")

    app.apply_rough_all()
    pump(app, 0.3)
    assert app.plan.rough is not None and not app.plan.overrides
    assert app.plan.source(1) == "rough"
    print("rough template:", tuple(round(v, 3) for v in app.plan.rough))

    # --- Fine override on page 2 (slightly different barcode column position)
    app.show_page(1)
    pump(app, 0.4)
    fine = (0.50, 0.11, 0.655, 0.95)
    drag_rect(app, fine)
    assert app.plan.source(1) == "override" and app.plan.source(0) == "rough"
    print("page2 fine override:", tuple(round(v, 3) for v in app.plan.overrides[1]))
    screenshot(app, "ocrstudio_crop_fine.png")

    # --- OCR pages 1-2 (0-based 0 and 1), real RapidOCR
    app.start_ocr([0, 1])
    t0 = time.time()
    while app.running and time.time() - t0 < 120:
        app.update()
        time.sleep(0.03)
    pump(app, 0.5)
    assert not app.running, "OCR did not finish"
    assert 0 in app.results and 1 in app.results, app.results.keys()
    for p in (0, 1):
        res = app.results[p]
        texts = [ln.text for ln in res.lines]
        print("page", p + 1, "lines:", len(res.lines), "elapsed %.1fs" % res.elapsed, "scale", res.scale)
        print("  sample:", texts[:4])
        assert any("BP12855" in t.replace(" ", "") or "BP128789" in t.replace(" ", "") for t in texts), texts[:8]
    print("results tab active:", app.notebook.index("current") == 1, "current page:", app.current_page + 1)
    assert app.notebook.index("current") == 1
    screenshot(app, "ocrstudio_results.png")

    # Select the first recognized row -> highlight box; check tree row count
    rows = app.result_tree.get_children()
    print("result tree rows:", len(rows))
    assert len(rows) == len(app.results[app.current_page].lines)
    app.result_tree.selection_set(rows[0])
    app.result_tree.focus(rows[0])
    app.result_tree.event_generate("<<TreeviewSelect>>")
    pump(app, 0.3)
    assert app._selected_line == 1
    screenshot(app, "ocrstudio_results_selected.png")

    # --- Export txt/csv from the GUI's collected results
    txt = os.path.join(td, "out.txt")
    csvp = os.path.join(td, "out.csv")
    n_txt = core.export_txt(app.results, txt)
    n_csv = core.export_csv(app.results, csvp)
    print("exported txt lines:", n_txt, "csv rows:", n_csv)
    assert n_txt == n_csv == sum(len(r.lines) for r in app.results.values())
    assert os.path.exists(pdf + ".ocrstudio.json"), "sidecar not saved"
    # Sidecar must store the rough template + page-2 override
    plan2 = core.load_sidecar(pdf)
    assert plan2.rough is not None and 1 in plan2.overrides and 0 not in plan2.overrides
    print("sidecar OK:", plan2.to_dict()["rough"], list(plan2.overrides))

    # --- Clearing page-2 fine override invalidates its OCR result and falls back to rough
    app.notebook.select(app.tab_crop)
    app.show_page(1)
    pump(app, 0.2)
    app.clear_override()
    pump(app, 0.2)
    assert app.plan.source(1) == "rough"
    assert 1 not in app.results and 0 in app.results
    print("clear override invalidation OK")

    app.on_close()
    shutil.rmtree(td, ignore_errors=True)
    print("GUI SMOKE TEST PASSED")


if __name__ == "__main__":
    main()
