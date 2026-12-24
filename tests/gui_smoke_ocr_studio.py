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

from PIL import Image, ImageDraw, ImageFont, ImageGrab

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
    assert app.dpi_combo.get() == "200", app.dpi_combo.get()
    assert app._selected_dpi() == 200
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
    # Auto-zoom: selecting a line zooms the original image to that line
    assert app._result_zoom > 1.0, app._result_zoom
    print("auto-zoom on line 1:", round(app._result_zoom, 3))
    screenshot(app, "ocrstudio_results_selected.png")
    # Turning auto-zoom off keeps fit zoom when selecting rows
    app.auto_zoom_var.set(False)
    app.reset_result_zoom()
    app.result_tree.selection_set(rows[1])
    app.result_tree.focus(rows[1])
    app.result_tree.event_generate("<<TreeviewSelect>>")
    pump(app, 0.2)
    assert app._selected_line == 2 and app._result_zoom == 1.0, (app._selected_line, app._result_zoom)
    app.result_tree.selection_set(rows[0])
    app.result_tree.focus(rows[0])
    app.result_tree.event_generate("<<TreeviewSelect>>")
    pump(app, 0.2)
    assert app._selected_line == 1 and app._result_zoom == 1.0

    # --- Inline editing of recognized text (double-click text cell -> Entry -> Return)
    assert app.result_tree.bind("<Double-1>"), "double-click binding missing"

    def double_click_text_cell(iid):
        bb = app.result_tree.bbox(iid, "#2")
        assert bb, "row text cell not visible: %s" % iid
        # Invoke the bound handler directly; synthetic <Double-1> is rejected by
        # Tk's event_generate and depends on real click timing.
        ev = type("Ev", (), {"x": bb[0] + 20, "y": bb[1] + bb[3] // 2})()
        app._on_result_tree_double_click(ev)

    bbox = app.result_tree.bbox(rows[0], "#2")
    assert bbox, "first row text cell not visible"
    double_click_text_cell(rows[0])
    pump(app, 0.2)
    assert app._edit_entry is not None, "inline editor did not open"
    assert app._edit_entry.bind("<Return>") and app._edit_entry.bind("<Escape>")
    assert app._edit_entry.bind("<FocusOut>")
    app._edit_var.set("EDITED-BP-TEST-001")
    # Call the bound handlers directly (synthetic key events depend on OS focus).
    app._on_edit_commit_event()
    pump(app, 0.2)
    assert app._edit_entry is None, "inline editor did not close after commit"
    ln0 = app.results[app.current_page].lines[0]
    assert ln0.text == "EDITED-BP-TEST-001" and ln0.edited is True, (ln0.text, ln0.edited)
    vals = app.result_tree.item(rows[0], "values")
    assert vals[1] == "EDITED-BP-TEST-001", vals
    assert "edited" in app.result_tree.item(rows[0], "tags")
    # Empty input keeps the previous text
    double_click_text_cell(rows[0])
    pump(app, 0.2)
    assert app._edit_entry is not None
    app._edit_var.set("   ")
    app._on_edit_commit_event()
    pump(app, 0.2)
    assert app._edit_entry is None
    assert app.results[app.current_page].lines[0].text == "EDITED-BP-TEST-001"
    # Escape cancels without saving
    old1 = app.results[app.current_page].lines[1].text
    double_click_text_cell(rows[1])
    pump(app, 0.2)
    assert app._edit_entry is not None
    app._edit_var.set("SHOULD-NOT-SAVE")
    app._on_edit_cancel_event()
    pump(app, 0.2)
    assert app._edit_entry is None
    assert app.results[app.current_page].lines[1].text == old1
    print("inline edit OK:", ln0.text)

    # --- Mouse-wheel zoom on the original image (and drag-pan while zoomed)
    app.notebook.select(app.tab_results)
    app.reset_result_zoom()
    pump(app, 0.3)
    view_before = app._result_view
    cw, ch = app.res_canvas.winfo_width(), app.res_canvas.winfo_height()
    px, py = cw // 2, ch // 2
    rx, ry = app.res_canvas.winfo_rootx() + px, app.res_canvas.winfo_rooty() + py
    app.res_canvas.event_generate("<MouseWheel>", delta=120, x=px, y=py, rootx=rx, rooty=ry)
    pump(app, 0.3)
    print("zoom after wheel:", round(app._result_zoom, 3),
          "scale", round(view_before[2], 4), "->", round(app._result_view[2], 4))
    assert app._result_zoom > 1.0, app._result_zoom
    assert app._result_view[2] > view_before[2] * 1.05
    for _ in range(3):
        app.res_canvas.event_generate("<MouseWheel>", delta=120, x=px, y=py, rootx=rx, rooty=ry)
        pump(app, 0.1)
    assert app._result_zoom > 1.5, app._result_zoom
    screenshot(app, "ocrstudio_results_zoomed.png")
    # Dragging on the zoomed image pans it and must not re-select via click
    center_before = app._result_center
    app.res_canvas.event_generate("<ButtonPress-1>", x=px, y=py)
    app.res_canvas.event_generate("<B1-Motion>", x=px + 30, y=py + 30)
    app.res_canvas.event_generate("<ButtonRelease-1>", x=px + 30, y=py + 30)
    pump(app, 0.2)
    assert app._result_center != center_before, (center_before, app._result_center)
    app.reset_result_zoom()
    pump(app, 0.1)
    assert app._result_zoom == 1.0 and app._result_center is None
    # Zooming out below fit is not allowed, and wheel over the text tree does not zoom
    app.res_canvas.event_generate("<MouseWheel>", delta=-120, x=px, y=py, rootx=rx, rooty=ry)
    pump(app, 0.1)
    assert app._result_zoom == 1.0
    app.res_canvas.event_generate("<MouseWheel>", delta=120, x=px, y=py, rootx=rx, rooty=ry)
    pump(app, 0.1)
    zoomed = app._result_zoom
    tx = app.result_tree.winfo_rootx() + 40
    ty = app.result_tree.winfo_rooty() + 40
    # Only meaningful when the test window is not covered by another window.
    if app.winfo_containing(tx, ty) is app.result_tree:
        app.result_tree.event_generate("<MouseWheel>", delta=120, x=40, y=40, rootx=tx, rooty=ty)
        pump(app, 0.1)
        assert app._result_zoom == zoomed, (zoomed, app._result_zoom)
    app.reset_result_zoom()
    pump(app, 0.1)
    print("zoom/pan OK")

    # --- Display filters (size/box alignment preserved, switchable back)
    orig_bytes = app._result_crop_pil.tobytes()
    labels = list(app.filter_combo.cget("values"))
    th_idx = labels.index("ขาว/ดำล้วน")
    app.filter_combo.current(th_idx)
    app.filter_combo.event_generate("<<ComboboxSelected>>")
    pump(app, 0.2)
    assert app._result_filter_key == "threshold"
    disp = app._result_display_pil
    assert disp is not None and disp.size == app._result_crop_pil.size and disp.mode == "RGB"
    hist = disp.convert("L").histogram()
    used = {i for i, c in enumerate(hist) if c}
    assert used <= {0, 255} and used, used
    assert disp.tobytes() != orig_bytes
    app.reset_result_zoom()
    pump(app, 0.1)
    assert app._result_display_pil is disp, "filter should stay after zoom redraw"
    app.filter_combo.current(0)
    app.filter_combo.event_generate("<<ComboboxSelected>>")
    pump(app, 0.2)
    assert app._result_filter_key == "original"
    assert app._result_display_pil is app._result_crop_pil
    print("filter OK")

    # --- Auto-zoom can be re-enabled and zooms to the newly selected row
    app.auto_zoom_var.set(True)
    app.reset_result_zoom()
    pump(app, 0.1)
    app.result_tree.selection_set(rows[2])
    app.result_tree.focus(rows[2])
    app.result_tree.event_generate("<<TreeviewSelect>>")
    pump(app, 0.2)
    assert app._selected_line == 3
    assert app._result_zoom > 1.0, app._result_zoom
    print("auto-zoom OK:", round(app._result_zoom, 3))

    # --- Export txt/csv from the GUI's collected results
    txt = os.path.join(td, "out.txt")
    csvp = os.path.join(td, "out.csv")
    n_txt = core.export_txt(app.results, txt)
    n_csv = core.export_csv(app.results, csvp)
    print("exported txt lines:", n_txt, "csv rows:", n_csv)
    assert n_txt == n_csv == sum(len(r.lines) for r in app.results.values())
    with open(txt, encoding="utf-8") as f:
        txt_lines = f.read().splitlines()
    # The edit was made on page 2, so page 1 lines come first in the export.
    page1_count = len(app.results[0].lines)
    assert txt_lines[page1_count] == "EDITED-BP-TEST-001", txt_lines[page1_count]
    with open(csvp, encoding="utf-8-sig") as f:
        csv_text = f.read()
    assert "EDITED-BP-TEST-001" in csv_text
    assert os.path.exists(pdf + ".ocrstudio.json"), "sidecar not saved"
    # Sidecar must store the rough template + page-2 override
    plan2 = core.load_sidecar(pdf)
    assert plan2.rough is not None and 1 in plan2.overrides and 0 not in plan2.overrides
    print("sidecar OK:", plan2.to_dict()["rough"], list(plan2.overrides))

    # --- Gemini review (mocked API): clean text in place, re-check S10, flag suspects, hide discards
    gemini_calls = []
    valid_ok = "BP128551417TH"
    bad_s10 = "BP128551418TH"

    def fake_gemini(api_key, model, rules_prompt, items, timeout=90.0, on_model_used=None):
        gemini_calls.append({"api_key": api_key, "model": model, "prompt": rules_prompt,
                             "items": list(items), "timeout": timeout})
        if on_model_used is not None:
            on_model_used(model)
        out = []
        for p, l, t in items:
            if p == app.current_page + 1 and l == 1:
                out.append({"page": p, "line": l, "cleaned_text": valid_ok, "status": "fixed",
                            "issues": "B/8", "candidates": []})
            elif p == app.current_page + 1 and l == 2:
                out.append({"page": p, "line": l, "cleaned_text": bad_s10, "status": "fixed",
                            "issues": "", "candidates": [valid_ok]})
            elif p == app.current_page + 1 and l == 3:
                out.append({"page": p, "line": l, "cleaned_text": "", "status": "discard",
                            "issues": "น้ำหนัก", "candidates": []})
            else:
                out.append({"page": p, "line": l, "cleaned_text": "", "status": "discard",
                            "issues": "ไม่ใช่เลขพัสดุ", "candidates": []})
        return out

    orig_req = core.request_gemini_review
    core.request_gemini_review = fake_gemini
    try:
        cur_page = app.current_page
        res_page = app.results[cur_page]
        orig2 = res_page.lines[1].text
        orig3 = res_page.lines[2].text
        app.config["api_key"] = "test-key"
        app.config["model"] = "gemini-test"
        app.config["prompt"] = "TEST RULES"
        app.gemini_current_page()
        t0 = time.time()
        while app.ai_running and time.time() - t0 < 20:
            app.update()
            time.sleep(0.02)
        pump(app, 0.3)
        assert not app.ai_running, "Gemini job did not finish"
        assert gemini_calls and gemini_calls[0]["api_key"] == "test-key"
        assert gemini_calls[0]["model"] == "gemini-test"
        assert gemini_calls[0]["prompt"] == "TEST RULES"
        # Only text lines are sent (page, line, text) - no images
        assert all(len(it) == 3 and isinstance(it[2], str) for it in gemini_calls[0]["items"])
        assert all(p == cur_page + 1 for p, _l, _t in gemini_calls[0]["items"])
        ln1, ln2, ln3 = res_page.lines[0], res_page.lines[1], res_page.lines[2]
        assert ln1.text == valid_ok and ln1.status == "fixed", (ln1.text, ln1.status)
        assert ln1.original_text == "EDITED-BP-TEST-001", ln1.original_text
        # Gemini said the S10-bad value was fine, but local validation downgrades it to suspect
        assert ln2.status == "suspect" and "S10" in ln2.issues, (ln2.status, ln2.issues)
        assert ln2.text == bad_s10 and ln2.original_text == orig2
        assert valid_ok in ln2.candidates
        assert ln3.status == "discard" and ln3.text == orig3 and ln3.issues == "น้ำหนัก"
        # Default "hide non-barcode rows" leaves only the two barcode-like rows (original line ids preserved)
        visible = app.result_tree.get_children()
        print("visible rows after Gemini:", visible)
        assert visible == ("1", "2"), visible
        vals1 = app.result_tree.item("1", "values")
        assert vals1[1] == valid_ok and vals1[2] == core.REVIEW_STATUS_LABELS["fixed"], vals1
        assert "edited" in app.result_tree.item("1", "tags")
        assert "suspect" in app.result_tree.item("2", "tags")
        assert "Gemini เสร็จ" in app.gemini_state_var.get(), app.gemini_state_var.get()
        assert app.ai_model_used == "gemini-test", app.ai_model_used
        assert "gemini-test" in app.gemini_state_var.get(), app.gemini_state_var.get()
        # Selecting the suspect row shows the S10 issue + suggested candidate in the detail panel
        app.result_tree.selection_set("2")
        app.result_tree.focus("2")
        app.result_tree.event_generate("<<TreeviewSelect>>")
        pump(app, 0.2)
        detail = app.result_detail_var.get()
        print("detail:", detail)
        assert "S10" in detail and valid_ok in detail, detail
        # Unchecking hide shows all rows again, still mapped to original line numbers
        app.hide_non_barcode_var.set(False)
        app._on_hide_non_barcode_toggle()
        pump(app, 0.2)
        assert len(app.result_tree.get_children()) == len(res_page.lines)
        assert app.result_tree.item("3", "values")[2] == core.REVIEW_STATUS_LABELS["discard"]
        # Exports skip discarded rows and use the cleaned/fixed text
        txt2 = os.path.join(td, "cleaned.txt")
        csv2 = os.path.join(td, "cleaned.csv")
        n2_txt = core.export_txt(app.results, txt2)
        n2_csv = core.export_csv(app.results, csv2)
        page1_n = len(app.results[0].lines)
        assert n2_txt == n2_csv == page1_n + 2, (n2_txt, n2_csv, page1_n)
        with open(txt2, encoding="utf-8") as f:
            txt2_lines = f.read().splitlines()
        assert txt2_lines[page1_n] == valid_ok and txt2_lines[page1_n + 1] == bad_s10
        with open(csv2, encoding="utf-8-sig") as f:
            csv2_text = f.read()
        assert "page,line,text,confidence,status,issue" in csv2_text
        assert "น้ำหนัก" not in csv2_text
        assert ",fixed," in csv2_text and ",suspect," in csv2_text

        # Pressing review again skips all already-reviewed rows (no API call)
        calls_before = len(gemini_calls)
        app.gemini_current_page()
        pump(app, 0.2)
        assert not app.ai_running
        assert len(gemini_calls) == calls_before, "already-reviewed rows must not be resent"
        assert "ไม่มีรายการใหม่" in app.status_var.get(), app.status_var.get()
        # "All pages" sends only unreviewed rows (page 1), not the cleaned page 2
        app.gemini_all()
        t0 = time.time()
        while app.ai_running and time.time() - t0 < 20:
            app.update()
            time.sleep(0.02)
        pump(app, 0.2)
        assert not app.ai_running
        assert len(gemini_calls) == calls_before + 1, len(gemini_calls)
        sent_items = gemini_calls[-1]["items"]
        assert sent_items and all(p == 1 for p, _l, _t in sent_items), {p for p, _l, _t in sent_items}
        assert len(sent_items) == len(app.results[0].lines)
        print("skip reviewed OK")

        # --- Quick suspect navigation + keyboard edit flow
        assert app.result_tree.bind("<Return>") and app.result_tree.bind("<F2>")
        assert app.bind("<F8>") and app.bind("<Shift-F8>")
        p1 = app.results[0]
        p1.lines[0].status = "suspect"
        p1.lines[0].issues = "test suspect"
        positions = app._suspect_positions()
        assert positions == [(0, 1), (1, 2)], positions
        app.show_page(1)
        pump(app, 0.2)
        app.jump_suspect(1)
        pump(app, 0.2)
        assert (app.current_page, app._selected_line) == (1, 2), (app.current_page, app._selected_line)
        app.jump_suspect(1)
        pump(app, 0.2)
        assert (app.current_page, app._selected_line) == (0, 1), (app.current_page, app._selected_line)
        app.jump_suspect(1)
        pump(app, 0.2)
        assert (app.current_page, app._selected_line) == (1, 2), (app.current_page, app._selected_line)
        app.jump_suspect(-1)
        pump(app, 0.2)
        assert (app.current_page, app._selected_line) == (0, 1), (app.current_page, app._selected_line)
        app.jump_suspect(1)
        pump(app, 0.2)
        assert (app.current_page, app._selected_line) == (1, 2), (app.current_page, app._selected_line)
        assert "จุดที่น่าสงสัย" in app.status_var.get(), app.status_var.get()
        # F2/Enter starts editing the selected row; Enter saves and jumps to the next suspect
        app._on_result_tree_edit_key()
        pump(app, 0.2)
        assert app._edit_entry is not None, "F2/Enter edit did not open"
        assert app._edit_entry.bind("<Shift-Return>")
        app._edit_var.set(valid_ok)
        app._on_edit_commit_next_event()
        pump(app, 0.2)
        assert app._edit_entry is None
        assert ln2.status == "fixed" and ln2.text == valid_ok, (ln2.status, ln2.text)
        assert (app.current_page, app._selected_line) == (0, 1), (app.current_page, app._selected_line)
        print("suspect navigation/edit shortcuts OK")
        print("gemini review OK")
    finally:
        core.request_gemini_review = orig_req

    # --- Clearing page-2 fine override invalidates its OCR result and falls back to rough
    app.notebook.select(app.tab_crop)
    app.show_page(1)
    pump(app, 0.2)
    app.clear_override()
    pump(app, 0.2)
    assert app.plan.source(1) == "rough"
    assert 1 not in app.results and 0 in app.results
    print("clear override invalidation OK")

    # --- Open a plain image file (PNG) through the GUI and OCR it
    img_path = os.path.join(td, "scan.png")
    im = Image.new("RGB", (760, 180), "white")
    dr = ImageDraw.Draw(im)
    font = ImageFont.truetype(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "arial.ttf"), 46)
    dr.text((30, 50), "BP128788308TH", fill="black", font=font)
    im.save(img_path)
    app.open_path(img_path)
    pump(app, 0.4)
    assert app.page_count == 1, app.page_count
    app.plan.apply_rough((0.0, 0.0, 1.0, 1.0))
    app.start_ocr([0])
    t0 = time.time()
    while app.running and time.time() - t0 < 60:
        app.update()
        time.sleep(0.02)
    pump(app, 0.3)
    assert not app.running and 0 in app.results
    img_joined = "".join("".join(ln.text.split()) for ln in app.results[0].lines).upper()
    assert "BP128788308" in img_joined, img_joined
    print("image file open + OCR OK")

    app.on_close()
    shutil.rmtree(td, ignore_errors=True)
    print("GUI SMOKE TEST PASSED")


if __name__ == "__main__":
    main()
