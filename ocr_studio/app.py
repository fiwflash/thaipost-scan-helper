"""ThaiPost OCR Studio - crop-first OCR viewer/comparison desktop app.

Run from source:
    python ocr_studio/app.py [some.pdf]

Workflow:
  1) Open a scanned PDF.
  2) Crop tab: drag a rectangle on the page; click "use this crop for all pages"
     to make it the rough template. Per-page overrides can be drawn on any page.
  3) Run OCR on the current page or the whole file.
  4) Results tab: compare each page's cropped original (with detected boxes)
     against the recognized text and confidence list; export TXT/CSV.
"""
from __future__ import annotations

import os
import queue
import sys
import threading
import time
import traceback
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk

from PIL import Image, ImageDraw, ImageFont, ImageTk

# Make "import core" work both from source and from a frozen PyInstaller build.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import core  # noqa: E402


class OCRStudioApp(tk.Tk):
    PREVIEW_DPI = 150
    BG_CANVAS = "#1e293b"
    ACCENT = "#2563eb"

    def __init__(self):
        super().__init__()
        self.title("ThaiPost OCR Studio - เลือกกรอบแล้วอ่านข้อความจาก PDF")
        # Fit to the available screen (works on 1366x768 laptops and larger screens).
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        win_w = min(1320, max(960, sw - 80))
        win_h = min(880, max(620, sh - 140))
        self.geometry("%dx%d+%d+%d" % (win_w, win_h, max(0, (sw - win_w) // 2), max(0, (sh - win_h) // 3)))
        self.minsize(min(980, win_w), min(620, win_h))

        self._setup_fonts()

        # state
        self.pdf_path = None
        self.doc = None
        self.page_count = 0
        self.current_page = 0
        self.plan = core.CropPlan()
        self.results = {}                 # page -> core.PageResult
        self.preview_pil = None           # full-page PIL for crop tab
        self._crop_view = None            # (ox, oy, scale, iw, ih)
        self._crop_pil = None
        self._drag_rect = None
        self._drag_active = False
        self._syncing_list = False
        self._result_crop_pil = None
        self._result_sig = None
        self._result_view = None
        self._result_scale = 1.0
        self._selected_line = None        # 1-based line index selected in results

        # OCR job state
        self.running = False
        self.cancel_event = threading.Event()
        self.queue = None
        self.worker = None
        self.job_pages = []
        self.job_done = 0
        self.job_error = None
        self._busy_widgets = []

        self.LANG_KEYS = ["latin", "thai"]
        self.LANG_LABELS = [core.ENGINE_LABELS[k] for k in self.LANG_KEYS]
        self.DPI_VALUES = [str(d) for d in core.DPI_CHOICES]
        self.SCALE_LABELS = ["อัตโนมัติ", "1x", "2x", "3x"]
        self.SCALE_VALUES = list(core.SCALE_CHOICES)

        self._build_ui()
        self._set_page_controls_enabled(False)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(120, self._open_from_args)

    # ------------------------------------------------------------------ fonts / UI
    def _setup_fonts(self):
        fam = "Segoe UI"
        for name, size, weight in (("TkDefaultFont", 10, "normal"), ("TkTextFont", 10, "normal"),
                                   ("TkMenuFont", 10, "normal"), ("TkHeadingFont", 10, "bold"),
                                   ("TkCaptionFont", 10, "normal")):
            try:
                f = tkfont.nametofont(name)
                f.configure(family=fam, size=size, weight=weight)
            except Exception:
                pass

    def _build_ui(self):
        # ---------------- top toolbar
        top = ttk.Frame(self, padding=(10, 8, 10, 4))
        top.pack(fill="x")
        self.btn_open = ttk.Button(top, text="เปิด PDF...", command=self.open_pdf_dialog)
        self.btn_open.pack(side="left")
        self.file_label = ttk.Label(top, text="ยังไม่ได้เปิดไฟล์", foreground="#475569")
        self.file_label.pack(side="left", padx=(10, 16))

        self.scale_combo = ttk.Combobox(top, values=self.SCALE_LABELS, width=9, state="readonly")
        self.scale_combo.current(0)
        self.scale_combo.pack(side="right")
        ttk.Label(top, text="ขยายภาพ:").pack(side="right", padx=(10, 4))
        self.dpi_combo = ttk.Combobox(top, values=self.DPI_VALUES, width=5, state="readonly")
        self.dpi_combo.set("150")
        self.dpi_combo.pack(side="right")
        ttk.Label(top, text="DPI:").pack(side="right", padx=(10, 4))
        self.lang_combo = ttk.Combobox(top, values=self.LANG_LABELS, width=28, state="readonly")
        self.lang_combo.current(0)
        self.lang_combo.pack(side="right")
        ttk.Label(top, text="OCR:").pack(side="right", padx=(10, 4))
        self._busy_widgets.extend([self.btn_open, self.lang_combo, self.dpi_combo, self.scale_combo])

        # ---------------- main: sidebar + notebook
        main = ttk.Frame(self, padding=(10, 2, 10, 0))
        main.pack(fill="both", expand=True)

        side = ttk.Frame(main, width=168)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        ttk.Label(side, text="หน้า (✓ อ่านแล้ว, * กรอบเอง)").pack(anchor="w", pady=(4, 4))
        lst_frame = ttk.Frame(side)
        lst_frame.pack(fill="both", expand=True)
        self.page_list = tk.Listbox(
            lst_frame, exportselection=False, activestyle="none", font=("Consolas", 11),
            selectbackground=self.ACCENT, selectforeground="white", highlightthickness=0,
            relief="solid", borderwidth=1,
        )
        sb = ttk.Scrollbar(lst_frame, orient="vertical", command=self.page_list.yview)
        self.page_list.configure(yscrollcommand=sb.set)
        self.page_list.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.page_list.bind("<<ListboxSelect>>", self._on_page_list_select)

        self.notebook = ttk.Notebook(main)
        self.notebook.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self.tab_crop = ttk.Frame(self.notebook)
        self.tab_results = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_crop, text="  1) กำหนดกรอบ Crop  ")
        self.notebook.add(self.tab_results, text="  2) ข้อความ & เทียบต้นฉบับ  ")

        self._build_crop_tab()
        self._build_results_tab()

        # ---------------- bottom status bar
        bottom = ttk.Frame(self, padding=(10, 6, 10, 8))
        bottom.pack(fill="x")
        self.status_var = tk.StringVar(value="เปิดไฟล์ PDF เพื่อเริ่มต้น")
        ttk.Label(bottom, textvariable=self.status_var, foreground="#334155").pack(side="left", padx=(0, 10))
        self.progress = ttk.Progressbar(bottom, mode="determinate", length=280)
        self.progress.pack(side="right")

    def _build_crop_tab(self):
        tab = self.tab_crop
        bar = ttk.Frame(tab, padding=(0, 6, 0, 4))
        bar.pack(fill="x")
        self.btn_apply_all = ttk.Button(bar, text="ใช้กรอบนี้กับทุกหน้า (โหมดหยาบ)", command=self.apply_rough_all)
        self.btn_apply_all.pack(side="left")
        self.btn_clear_override = ttk.Button(bar, text="ล้างกรอบเฉพาะหน้านี้", command=self.clear_override)
        self.btn_clear_override.pack(side="left", padx=(6, 0))
        self.btn_clear_all = ttk.Button(bar, text="ล้างกรอบทั้งหมด", command=self.clear_all_plan)
        self.btn_clear_all.pack(side="left", padx=(6, 0))

        self.btn_ocr_page = ttk.Button(bar, text="OCR หน้าเดียว", command=self.ocr_current_page)
        self.btn_ocr_page.pack(side="right")
        self.btn_cancel = tk.Button(
            bar, text="ยกเลิก", command=self.cancel_ocr, state="disabled",
            font=("Segoe UI", 10), relief="flat", padx=10, pady=4,
            bg="#e2e8f0", activebackground="#cbd5e1", cursor="hand2",
        )
        self.btn_cancel.pack(side="right", padx=(0, 6))
        self.btn_ocr_all = tk.Button(
            bar, text="เริ่ม OCR ทุกหน้า", command=self.ocr_all,
            font=("Segoe UI", 10, "bold"), relief="flat", padx=14, pady=5,
            bg=self.ACCENT, fg="white", activebackground="#1d4ed8", activeforeground="white",
            disabledforeground="#e2e8f0", cursor="hand2",
        )
        self.btn_ocr_all.pack(side="right", padx=(0, 6))
        self._busy_widgets.extend([self.btn_apply_all, self.btn_clear_override, self.btn_clear_all,
                                   self.btn_ocr_page, self.btn_ocr_all])

        self.crop_state_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self.crop_state_var, foreground="#0f172a").pack(anchor="w", padx=2, pady=(0, 4))

        self.crop_canvas = tk.Canvas(tab, bg=self.BG_CANVAS, highlightthickness=0, height=500)
        self.crop_canvas.pack(fill="both", expand=True)
        self.crop_canvas.bind("<Configure>", lambda e: self._draw_crop_canvas())
        self.crop_canvas.bind("<ButtonPress-1>", self._on_crop_press)
        self.crop_canvas.bind("<B1-Motion>", self._on_crop_drag)
        self.crop_canvas.bind("<ButtonRelease-1>", self._on_crop_release)

        valf = ttk.Frame(tab, padding=(0, 6, 0, 2))
        valf.pack(fill="x")
        ttk.Label(valf, text="พิกัดกรอบ (%):  X0").pack(side="left")
        self.rect_vars = []
        for i, name in enumerate(("", "Y0", "X1", "Y1")):
            if i > 0:
                ttk.Label(valf, text=name).pack(side="left", padx=(6, 0))
            v = tk.StringVar(value="0.00" if i == 0 else "100.00")
            ent = ttk.Entry(valf, textvariable=v, width=7)
            ent.pack(side="left", padx=(3, 0))
            self.rect_vars.append(v)
        self.btn_apply_numbers = ttk.Button(valf, text="ใช้ค่าตัวเลข", command=self.apply_numeric_rect)
        self.btn_apply_numbers.pack(side="left", padx=(8, 0))
        self._busy_widgets.append(self.btn_apply_numbers)
        ttk.Label(
            valf, foreground="#64748b", wraplength=470, justify="left",
            text="ลากบนภาพเพื่อกำหนด/แก้กรอบของหน้านี้ (บันทึกอัตโนมัติ) · ลากกรอบที่หน้าใดก็ได้แล้วกด 'ใช้กรอบนี้กับทุกหน้า' เพื่อใช้ทุกหน้า",
        ).pack(side="left", padx=(12, 0))

    def _build_results_tab(self):
        tab = self.tab_results
        bar = ttk.Frame(tab, padding=(0, 6, 0, 2))
        bar.pack(fill="x")
        ttk.Button(bar, text="◀ หน้าก่อน", command=lambda: self.go_page(-1)).pack(side="left")
        self.res_page_label = ttk.Label(bar, text="หน้า - / -", width=14, anchor="center")
        self.res_page_label.pack(side="left", padx=4)
        ttk.Button(bar, text="หน้าถัดไป ▶", command=lambda: self.go_page(1)).pack(side="left")

        self.btn_csv = ttk.Button(bar, text="บันทึก .csv", command=self.export_csv)
        self.btn_csv.pack(side="right")
        self.btn_txt = ttk.Button(bar, text="บันทึก .txt", command=self.export_txt)
        self.btn_txt.pack(side="right", padx=(0, 6))
        self.btn_copy = ttk.Button(bar, text="คัดลอกข้อความทั้งหมด", command=self.copy_all_text)
        self.btn_copy.pack(side="right", padx=(0, 6))
        self._busy_widgets.extend([self.btn_csv, self.btn_txt, self.btn_copy])

        self.result_state_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self.result_state_var, foreground="#334155", wraplength=1000).pack(anchor="w", padx=2, pady=(2, 4))

        paned = ttk.PanedWindow(tab, orient="horizontal")
        paned.pack(fill="both", expand=True)

        left = ttk.Frame(paned)
        right = ttk.Frame(paned)
        paned.add(left, weight=3)
        paned.add(right, weight=2)

        self.res_canvas = tk.Canvas(left, bg=self.BG_CANVAS, highlightthickness=0)
        self.res_canvas.pack(fill="both", expand=True)
        self.res_canvas.bind("<Configure>", lambda e: self._draw_result_canvas())
        self.res_canvas.bind("<ButtonPress-1>", self._on_result_canvas_click)

        tree_frame = ttk.Frame(right, padding=(8, 0, 0, 0))
        tree_frame.pack(fill="both", expand=True)
        cols = ("no", "text", "score")
        self.result_tree = ttk.Treeview(tree_frame, columns=cols, show="headings", selectmode="browse")
        self.result_tree.heading("no", text="#")
        self.result_tree.heading("text", text="ข้อความที่อ่านได้")
        self.result_tree.heading("score", text="ความมั่นใจ")
        self.result_tree.column("no", width=42, minwidth=36, anchor="center", stretch=False)
        self.result_tree.column("text", width=360, minwidth=160, anchor="w")
        self.result_tree.column("score", width=82, minwidth=70, anchor="center", stretch=False)
        self.result_tree.tag_configure("low", background="#fef3c7")
        ysb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.result_tree.yview)
        self.result_tree.configure(yscrollcommand=ysb.set)
        self.result_tree.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")
        self.result_tree.bind("<<TreeviewSelect>>", self._on_result_row_select)

    # ------------------------------------------------------------------ open PDF / page helpers
    def _open_from_args(self):
        if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
            self.open_path(sys.argv[1])

    def open_pdf_dialog(self):
        if self.running:
            return
        path = filedialog.askopenfilename(
            parent=self, title="เลือกไฟล์ PDF",
            filetypes=[("PDF", "*.pdf"), ("ทุกไฟล์", "*.*")],
        )
        if path:
            self.open_path(path)

    def open_path(self, path: str):
        if self.running:
            return
        try:
            doc = core.open_pdf(path)
            if doc.page_count <= 0:
                raise RuntimeError("PDF has no pages")
        except Exception as exc:
            messagebox.showerror("เปิดไฟล์ไม่สำเร็จ", "%s\n\n%s" % (path, exc), parent=self)
            return
        if self.doc is not None:
            try:
                self.doc.close()
            except Exception:
                pass
        self.doc = doc
        self.pdf_path = path
        self.page_count = doc.page_count
        self.current_page = 0
        self.plan = core.load_sidecar(path)
        self.results = {}
        self._selected_line = None
        self.preview_pil = None
        self._result_crop_pil = None
        self._result_sig = None
        self._drag_rect = None
        self.file_label.configure(text="%s  (%d หน้า)" % (os.path.basename(path), self.page_count))
        self.title("%s - ThaiPost OCR Studio" % os.path.basename(path))
        self.progress["value"] = 0
        self._set_page_controls_enabled(True)
        self.refresh_page_list()
        overrides = len(self.plan.overrides)
        rough_txt = "มีกรอบหยาบจากไฟล์เดิม" if self.plan.rough is not None else "ยังไม่มีกรอบหยาบ"
        if overrides:
            rough_txt += " และกรอบเฉพาะหน้า %d หน้า" % overrides
        self.status_var.set("เปิดไฟล์แล้ว: %s — %s" % (os.path.basename(path), rough_txt))
        self.show_page(0)
        self.notebook.select(self.tab_crop)

    def _set_page_controls_enabled(self, enabled: bool):
        for w in (self.btn_apply_all, self.btn_clear_override, self.btn_clear_all,
                  self.btn_ocr_page, self.btn_ocr_all, self.btn_apply_numbers):
            try:
                w.configure(state="normal" if enabled else "disabled")
            except Exception:
                pass
        for w in (self.btn_csv, self.btn_txt, self.btn_copy):
            try:
                w.configure(state="normal" if enabled else "disabled")
            except Exception:
                pass

    def refresh_page_list(self):
        self._syncing_list = True
        try:
            self.page_list.delete(0, "end")
            for i in range(self.page_count):
                done = "✓" if i in self.results else " "
                fine = "*" if i in self.plan.overrides else " "
                self.page_list.insert("end", "%3d  %s %s" % (i + 1, done, fine))
            if self.page_count:
                self.page_list.selection_set(self.current_page)
                self.page_list.see(self.current_page)
        finally:
            self._syncing_list = False

    def _on_page_list_select(self, _event=None):
        if self._syncing_list:
            return
        sel = self.page_list.curselection()
        if not sel:
            return
        page = int(sel[0])
        if page != self.current_page:
            self.show_page(page)

    def show_page(self, page: int):
        if self.doc is None:
            return
        page = max(0, min(self.page_count - 1, page))
        self.current_page = page
        self._selected_line = None
        self._drag_rect = None
        self._sync_page_list_selection()
        self._load_preview()
        self._update_crop_controls()
        self._draw_crop_canvas()
        self.refresh_result_view()

    def _sync_page_list_selection(self):
        self._syncing_list = True
        try:
            self.page_list.selection_clear(0, "end")
            if self.page_count:
                self.page_list.selection_set(self.current_page)
                self.page_list.see(self.current_page)
        finally:
            self._syncing_list = False

    def go_page(self, delta: int):
        if self.doc is None:
            return
        self.show_page(self.current_page + delta)

    # ------------------------------------------------------------------ crop tab logic
    def _load_preview(self):
        if self.doc is None:
            self.preview_pil = None
            return
        try:
            self.preview_pil = core.render_page_rgb(self.doc, self.current_page, self.PREVIEW_DPI)
        except Exception as exc:
            self.preview_pil = None
            self.status_var.set("เรนเดอร์หน้าตัวอย่างไม่สำเร็จ: %s" % exc)

    def _update_crop_controls(self):
        if self.doc is None:
            self.crop_state_var.set("")
            return
        src = self.plan.source(self.current_page)
        if src == "override":
            label = "กรอบละเอียดเฉพาะหน้านี้"
        elif src == "rough":
            label = "ใช้กรอบหยาบ (ทุกหน้า)"
        else:
            label = "ยังไม่กำหนดกรอบ (ค่าเริ่มต้น: อ่านทั้งหน้า)"
        rough = "มี" if self.plan.rough is not None else "ไม่มี"
        self.crop_state_var.set(
            "หน้า %d/%d  ·  %s  ·  กรอบหยาบ: %s  ·  กรอบเฉพาะหน้า: %d หน้า"
            % (self.current_page + 1, self.page_count, label, rough, len(self.plan.overrides))
        )
        rect = self.plan.effective(self.current_page)
        for var, val in zip(self.rect_vars, (rect[0] * 100, rect[1] * 100, rect[2] * 100, rect[3] * 100)):
            var.set("%.2f" % val)

    def _draw_crop_canvas(self):
        c = self.crop_canvas
        c.delete("all")
        if self.doc is None or self.preview_pil is None:
            self._crop_view = None
            cw, ch = max(1, c.winfo_width()), max(1, c.winfo_height())
            c.create_text(cw // 2, ch // 2, text="เปิดไฟล์ PDF แล้วลากกรอบบนภาพเพื่อกำหนดพื้นที่ที่ต้องการอ่าน",
                          fill="#94a3b8", font=("Segoe UI", 13))
            return
        cw, ch = c.winfo_width(), c.winfo_height()
        if cw < 20 or ch < 20:
            return
        img = self.preview_pil
        scale = min((cw - 20) / img.width, (ch - 20) / img.height)
        dw, dh = max(1, int(img.width * scale)), max(1, int(img.height * scale))
        ox, oy = (cw - dw) // 2, (ch - dh) // 2
        self._crop_tk = ImageTk.PhotoImage(img.resize((dw, dh), Image.LANCZOS))
        c.create_image(ox, oy, anchor="nw", image=self._crop_tk)
        self._crop_view = (ox, oy, scale, img.width, img.height)

        rect = self._drag_rect if self._drag_active and self._drag_rect is not None else None
        if rect is None and self.plan.source(self.current_page) != "full":
            rect = self.plan.effective(self.current_page)
        if rect is not None:
            x0, y0, x1, y1 = rect
            cx0, cy0 = ox + x0 * dw, oy + y0 * dh
            cx1, cy1 = ox + x1 * dw, oy + y1 * dh
            color = "#facc15" if self._drag_active else "#22c55e"
            c.create_rectangle(cx0, cy0, cx1, cy1, outline=color, width=3)
            for hx, hy in ((cx0, cy0), (cx1, cy0), (cx1, cy1), (cx0, cy1)):
                c.create_rectangle(hx - 4, hy - 4, hx + 4, hy + 4, outline=color, fill=color)

    def _canvas_to_norm(self, x, y):
        if self._crop_view is None:
            return None
        ox, oy, scale, iw, ih = self._crop_view
        nx = (x - ox) / (iw * scale)
        ny = (y - oy) / (ih * scale)
        return (min(1.0, max(0.0, nx)), min(1.0, max(0.0, ny)))

    def _on_crop_press(self, event):
        if self.running or self.doc is None or self._crop_view is None:
            return
        p = self._canvas_to_norm(event.x, event.y)
        if p is None:
            return
        self._drag_active = True
        self._drag_rect = (p[0], p[1], p[0], p[1])
        self._draw_crop_canvas()

    def _on_crop_drag(self, event):
        if not self._drag_active or self._drag_rect is None:
            return
        p = self._canvas_to_norm(event.x, event.y)
        if p is None:
            return
        x0, y0, _, _ = self._drag_rect
        self._drag_rect = (x0, y0, p[0], p[1])
        self._draw_crop_canvas()

    def _on_crop_release(self, event):
        if not self._drag_active or self._drag_rect is None:
            return
        p = self._canvas_to_norm(event.x, event.y)
        if p is not None:
            x0, y0, _, _ = self._drag_rect
            self._drag_rect = (x0, y0, p[0], p[1])
        self._drag_active = False
        rect = core.clamp_rect(self._drag_rect)
        self._drag_rect = None
        if (rect[2] - rect[0]) >= 0.004 and (rect[3] - rect[1]) >= 0.004:
            self.plan.set_override(self.current_page, rect)
            self._invalidate_page(self.current_page)
            self._save_plan()
            self.refresh_page_list()
            self._update_crop_controls()
            self.status_var.set("บันทึกกรอบเฉพาะหน้า %d แล้ว (X %.1f–%.1f%%, Y %.1f–%.1f%%)"
                                % (self.current_page + 1, rect[0] * 100, rect[2] * 100, rect[1] * 100, rect[3] * 100))
        self._draw_crop_canvas()

    def apply_numeric_rect(self):
        if self.running or self.doc is None:
            return
        try:
            vals = [float(v.get().strip().replace(",", ".")) for v in self.rect_vars]
        except Exception:
            messagebox.showwarning("ค่าไม่ถูกต้อง", "กรุณากรอกตัวเลข 0–100 ในช่อง X0, Y0, X1, Y1", parent=self)
            return
        if not all(0.0 <= v <= 100.0 for v in vals):
            messagebox.showwarning("ค่าไม่ถูกต้อง", "ค่าพิกัดต้องอยู่ระหว่าง 0 ถึง 100", parent=self)
            return
        x0, y0, x1, y1 = (v / 100.0 for v in vals)
        if x1 <= x0 or y1 <= y0:
            messagebox.showwarning("ค่าไม่ถูกต้อง", "X1 ต้องมากกว่า X0 และ Y1 ต้องมากกว่า Y0", parent=self)
            return
        rect = core.clamp_rect((x0, y0, x1, y1))
        self.plan.set_override(self.current_page, rect)
        self._invalidate_page(self.current_page)
        self._save_plan()
        self.refresh_page_list()
        self._update_crop_controls()
        self._draw_crop_canvas()
        self.status_var.set("ใช้ค่าตัวเลขเป็นกรอบเฉพาะหน้า %d แล้ว" % (self.current_page + 1))

    def apply_rough_all(self):
        if self.running or self.doc is None:
            return
        if self.plan.source(self.current_page) == "full":
            messagebox.showinfo("ยังไม่มีกรอบ", "ลากกรอบบนภาพก่อน แล้วจึงกดปุ่มนี้เพื่อใช้กรอบกับทุกหน้า", parent=self)
            return
        rect = self.plan.effective(self.current_page)
        n_over = len(self.plan.overrides)
        if n_over > 0:
            ok = messagebox.askyesno(
                "ใช้กรอบนี้กับทุกหน้า?",
                "จะมีผลกับทุกหน้า และลบกรอบละเอียดเฉพาะหน้า %d หน้ารวมทั้งผล OCR เดิมทั้งหมด\nดำเนินการต่อหรือไม่?" % n_over,
                parent=self,
            )
            if not ok:
                return
        self.plan.apply_rough(rect)
        self._invalidate_all_results()
        self._save_plan()
        self.refresh_page_list()
        self._update_crop_controls()
        self._draw_crop_canvas()
        self.status_var.set("ตั้งกรอบหยาบจากหน้า %d ใช้กับทุกหน้าแล้ว (X %.1f–%.1f%%, Y %.1f–%.1f%%)"
                            % (self.current_page + 1, rect[0] * 100, rect[2] * 100, rect[1] * 100, rect[3] * 100))

    def clear_override(self):
        if self.running or self.doc is None:
            return
        if self.plan.clear_override(self.current_page):
            self._invalidate_page(self.current_page)
            self._save_plan()
            self.refresh_page_list()
            self._update_crop_controls()
            self._draw_crop_canvas()
            self.status_var.set("ล้างกรอบเฉพาะหน้า %d แล้ว" % (self.current_page + 1))
        else:
            messagebox.showinfo("ไม่มีกรอบเฉพาะหน้า", "หน้านี้ใช้กรอบหยาบหรือค่าเริ่มต้น (ทั้งหน้า) อยู่แล้ว", parent=self)

    def clear_all_plan(self):
        if self.running or self.doc is None:
            return
        if self.plan.rough is None and not self.plan.overrides:
            return
        ok = messagebox.askyesno("ล้างกรอบทั้งหมด?", "ลบทั้งกรอบหยาบ กรอบเฉพาะหน้า และผล OCR เดิมทั้งหมด", parent=self)
        if not ok:
            return
        self.plan.clear_all()
        self._invalidate_all_results()
        self._save_plan()
        self.refresh_page_list()
        self._update_crop_controls()
        self._draw_crop_canvas()
        self.status_var.set("ล้างกรอบทั้งหมดแล้ว — ค่าเริ่มต้นคืออ่านทั้งหน้า")

    def _save_plan(self):
        if self.pdf_path:
            core.save_sidecar(self.pdf_path, self.plan)

    # ------------------------------------------------------------------ results bookkeeping
    def _invalidate_page(self, page: int):
        if page in self.results:
            del self.results[page]
        if page == self.current_page:
            self.refresh_result_view()

    def _invalidate_all_results(self):
        self.results.clear()
        self._selected_line = None
        self.refresh_result_view()
        self.refresh_page_list()

    # ------------------------------------------------------------------ OCR job
    def _selected_lang(self) -> str:
        idx = self.lang_combo.current()
        return self.LANG_KEYS[idx if 0 <= idx < len(self.LANG_KEYS) else 0]

    def _selected_scale(self) -> str:
        idx = self.scale_combo.current()
        return self.SCALE_VALUES[idx if 0 <= idx < len(self.SCALE_VALUES) else 0]

    def _selected_dpi(self) -> int:
        try:
            return int(self.dpi_combo.get())
        except Exception:
            return 150

    def ocr_current_page(self):
        if self.doc is None:
            messagebox.showinfo("ยังไม่ได้เปิดไฟล์", "กรุณาเปิดไฟล์ PDF ก่อน", parent=self)
            return
        self.start_ocr([self.current_page])

    def ocr_all(self):
        if self.doc is None:
            messagebox.showinfo("ยังไม่ได้เปิดไฟล์", "กรุณาเปิดไฟล์ PDF ก่อน", parent=self)
            return
        self.start_ocr(list(range(self.page_count)))

    def start_ocr(self, pages):
        if self.running or self.doc is None or not pages:
            return
        if self.plan.rough is None and not self.plan.overrides:
            ok = messagebox.askyesno(
                "ยังไม่ได้กำหนดกรอบ",
                "ยังไม่ได้กำหนดกรอบการอ่านเลย ต้องการอ่านเต็มหน้าทุกหน้าหรือไม่?\n(แนะนำ: ยกเลิก แล้วลากกรอบเฉพาะคอลัมน์ที่ต้องการก่อน)",
                parent=self,
            )
            if not ok:
                return
        pages = [p for p in pages if 0 <= p < self.page_count]
        if not pages:
            return
        jobs = [(p, self.plan.effective(p)) for p in pages]
        for p in pages:
            self.results.pop(p, None)
        self._selected_line = None
        self.refresh_page_list()
        self.refresh_result_view()

        lang = self._selected_lang()
        dpi = self._selected_dpi()
        scale = self._selected_scale()
        self.job_pages = list(pages)
        self.job_done = 0
        self.job_error = None
        self.running = True
        self.cancel_event = threading.Event()
        self.queue = q = queue.Queue()
        self.progress.configure(maximum=len(pages), value=0)
        self._set_busy(True)
        self.status_var.set("เตรียมเริ่ม OCR %d หน้า..." % len(pages))

        def worker():
            try:
                core.run_ocr_job(
                    self.pdf_path, jobs, lang=lang, dpi=dpi, scale_mode=scale,
                    on_result=lambda res: q.put(("result", res)),
                    on_progress=lambda done, total, msg: q.put(("progress", done, total, msg)),
                    cancel_event=self.cancel_event,
                )
            except Exception:
                q.put(("error", traceback.format_exc()))
            finally:
                q.put(("done", None))

        self.worker = threading.Thread(target=worker, name="ocr-worker", daemon=True)
        self.worker.start()
        self.after(80, self._poll_queue)

    def _poll_queue(self):
        if self.queue is None:
            return
        finished = False
        while True:
            try:
                msg = self.queue.get_nowait()
            except queue.Empty:
                break
            kind = msg[0]
            if kind == "result":
                res = msg[1]
                self.results[res.page] = res
                self.refresh_page_list()
                if res.page == self.current_page or self.notebook.index("current") == 1:
                    self.refresh_result_view()
            elif kind == "progress":
                _, done, total, text = msg
                self.job_done = done
                self.progress.configure(maximum=max(1, total), value=done)
                self.status_var.set(text)
            elif kind == "error":
                self.job_error = msg[1]
            elif kind == "done":
                finished = True
                break
        if finished:
            self._finish_job()
        else:
            self.after(80, self._poll_queue)

    def _finish_job(self):
        self.running = False
        self._set_busy(False)
        done_pages = [p for p in self.job_pages if p in self.results]
        total = len(self.job_pages)
        if self.job_error:
            self.status_var.set("OCR ผิดพลาด")
            messagebox.showerror("OCR ผิดพลาด", self.job_error[-3000:], parent=self)
            return
        if self.cancel_event.is_set():
            self.status_var.set("ยกเลิกแล้ว — อ่านเสร็จ %d/%d หน้า" % (len(done_pages), total))
            return
        n_lines = sum(len(self.results[p].lines) for p in done_pages)
        self.status_var.set("เสร็จแล้ว: อ่าน %d/%d หน้า, ได้ %d บรรทัด" % (len(done_pages), total, n_lines))
        self.progress.configure(value=total)
        if done_pages:
            target = self.current_page if self.current_page in done_pages else done_pages[0]
            self.notebook.select(self.tab_results)
            self.show_page(target)
            self.refresh_result_view()

    def cancel_ocr(self):
        if self.running:
            self.cancel_event.set()
            self.status_var.set("กำลังยกเลิก... (จะหยุดหลังจบหน้าปัจจุบัน)")
            try:
                self.btn_cancel.configure(state="disabled")
            except Exception:
                pass

    def _set_busy(self, busy: bool):
        for w in self._busy_widgets:
            try:
                if isinstance(w, ttk.Combobox):
                    w.configure(state="disabled" if busy else "readonly")
                else:
                    w.configure(state="disabled" if busy else "normal")
            except Exception:
                pass
        try:
            self.btn_cancel.configure(state="normal" if busy else "disabled")
        except Exception:
            pass

    # ------------------------------------------------------------------ results view
    def refresh_result_view(self):
        if not hasattr(self, "res_canvas"):
            return
        if self.doc is None:
            self.res_page_label.configure(text="หน้า - / -")
            self.result_state_var.set("")
            self._result_crop_pil = None
            self._result_sig = None
            self._clear_tree()
            self._draw_result_canvas()
            return
        page = self.current_page
        self.res_page_label.configure(text="หน้า %d / %d" % (page + 1, self.page_count))
        res = self.results.get(page)
        self._clear_tree()
        self._selected_line = None
        if res is None:
            self._result_crop_pil = None
            self._result_sig = None
            self.result_state_var.set("หน้านี้ยังไม่ได้ OCR — ไปที่แท็บ 'กำหนดกรอบ Crop' กำหนดกรอบ แล้วกด OCR หน้าเดียว หรือเริ่ม OCR ทุกหน้า")
            self._draw_result_canvas()
            return
        lang_label = core.ENGINE_LABELS.get(res.lang, res.lang)
        self.result_state_var.set(
            "%d บรรทัด · %s · DPI %d · ขยาย %gx · %.1f วิ · กรอบ X %.1f–%.1f%%, Y %.1f–%.1f%%"
            % (len(res.lines), lang_label, res.dpi, res.scale, res.elapsed,
               res.rect[0] * 100, res.rect[2] * 100, res.rect[1] * 100, res.rect[3] * 100)
        )
        sig = (page, res.rect, res.dpi, len(res.lines), tuple(l.text for l in res.lines[:2]))
        if self._result_sig != sig:
            try:
                full = core.render_page_rgb(self.doc, page, res.dpi)
                self._result_crop_pil = core.crop_pil(full, res.rect)
            except Exception as exc:
                self._result_crop_pil = None
                self.result_state_var.set("เรนเดอร์ภาพผลลัพธ์ไม่สำเร็จ: %s" % exc)
            self._result_sig = sig
        for i, ln in enumerate(res.lines, 1):
            tags = ("low",) if ln.score < 0.7 else ()
            self.result_tree.insert("", "end", iid=str(i), values=(i, ln.text, "%.2f" % ln.score), tags=tags)
        self._draw_result_canvas()

    def _clear_tree(self):
        try:
            self.result_tree.delete(*self.result_tree.get_children())
        except Exception:
            pass

    def _draw_result_canvas(self):
        c = self.res_canvas
        c.delete("all")
        cw, ch = max(1, c.winfo_width()), max(1, c.winfo_height())
        if self._result_crop_pil is None:
            self._result_view = None
            text = "ผลการอ่านจะแสดงที่นี่หลังจาก OCR เสร็จ\nคลิกข้อความทางขวาเพื่อไฮไลต์ตำแหน่งในภาพต้นฉบับ"
            if self.doc is None:
                text = "เปิดไฟล์ PDF เพื่อเริ่มต้น"
            c.create_text(cw // 2, ch // 2, text=text, fill="#94a3b8", font=("Segoe UI", 12), justify="center")
            return
        if cw < 20 or ch < 20:
            return
        img = self._result_crop_pil
        scale = min((cw - 24) / img.width, (ch - 24) / img.height)
        dw, dh = max(1, int(img.width * scale)), max(1, int(img.height * scale))
        ox, oy = (cw - dw) // 2, (ch - dh) // 2
        self._result_tk = ImageTk.PhotoImage(img.resize((dw, dh), Image.LANCZOS))
        c.create_image(ox, oy, anchor="nw", image=self._result_tk)
        self._result_view = (ox, oy, scale)
        res = self.results.get(self.current_page)
        if res is None:
            return
        for i, ln in enumerate(res.lines, 1):
            x0, y0 = ox + ln.x0 * scale, oy + ln.y0 * scale
            x1, y1 = ox + ln.x1 * scale, oy + ln.y1 * scale
            if i == self._selected_line:
                color, width = "#22c55e", 3
            elif ln.score < 0.7:
                color, width = "#fb923c", 2
            else:
                color, width = "#38bdf8", 2
            c.create_rectangle(x0, y0, x1, y1, outline=color, width=width)
            c.create_text(x0 + 2, y0 - 2, text=str(i), anchor="sw", fill=color, font=("Segoe UI", 8, "bold"))

    def _on_result_row_select(self, _event=None):
        sel = self.result_tree.selection()
        self._selected_line = int(sel[0]) if sel else None
        self._draw_result_canvas()

    def _on_result_canvas_click(self, event):
        if self._result_view is None or self.doc is None:
            return
        res = self.results.get(self.current_page)
        if res is None:
            return
        ox, oy, scale = self._result_view
        x, y = (event.x - ox) / scale, (event.y - oy) / scale
        hit = None
        for i, ln in enumerate(res.lines, 1):
            if ln.x0 - 4 <= x <= ln.x1 + 4 and ln.y0 - 4 <= y <= ln.y1 + 4:
                hit = i
                break
        if hit is None:
            return
        iid = str(hit)
        if self.result_tree.exists(iid):
            self.result_tree.selection_set(iid)
            self.result_tree.focus(iid)
            self.result_tree.see(iid)
            self._selected_line = hit
            self._draw_result_canvas()

    # ------------------------------------------------------------------ export
    def _results_or_warn(self):
        if not self.results:
            messagebox.showinfo("ยังไม่มีผล OCR", "ยังไม่ได้อ่านข้อความจากหน้าใดเลย — ไปที่แท็บกำหนดกรอบแล้วเริ่ม OCR ก่อน", parent=self)
            return False
        missing = [i + 1 for i in range(self.page_count) if i not in self.results]
        if missing and len(self.results) < self.page_count:
            ok = messagebox.askyesno(
                "ยังอ่านไม่ครบทุกหน้า",
                "อ่านแล้ว %d จาก %d หน้า (ยังขาดหน้า %s)\nจะดำเนินการกับเฉพาะหน้าที่อ่านแล้วต่อหรือไม่?"
                % (len(self.results), self.page_count, _short_ranges(missing)),
                parent=self,
            )
            if not ok:
                return False
        return True

    def copy_all_text(self):
        if not self._results_or_warn():
            return
        text = core.build_plain_text(self.results, include_page_headers=False)
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update_idletasks()
        n = sum(len(r.lines) for r in self.results.values())
        self.status_var.set("คัดลอกข้อความทั้งหมดแล้ว (%d บรรทัด, %d หน้า)" % (n, len(self.results)))

    def _default_base(self):
        if self.pdf_path:
            return os.path.splitext(os.path.basename(self.pdf_path))[0] + "_ocr"
        return "ocr_output"

    def export_txt(self):
        if not self._results_or_warn():
            return
        path = filedialog.asksaveasfilename(
            parent=self, title="บันทึกข้อความ OCR เป็น .txt", defaultextension=".txt",
            initialfile=self._default_base() + ".txt",
            filetypes=[("Text file", "*.txt"), ("ทุกไฟล์", "*.*")],
        )
        if not path:
            return
        try:
            n = core.export_txt(self.results, path, include_page_headers=False)
        except Exception as exc:
            messagebox.showerror("บันทึกไม่สำเร็จ", str(exc), parent=self)
            return
        self.status_var.set("บันทึก .txt แล้ว: %s (%d บรรทัด)" % (path, n))
        messagebox.showinfo("บันทึกแล้ว", "บันทึก %d บรรทัดจาก %d หน้า:\n%s" % (n, len(self.results), path), parent=self)

    def export_csv(self):
        if not self._results_or_warn():
            return
        path = filedialog.asksaveasfilename(
            parent=self, title="บันทึกผล OCR เป็น .csv", defaultextension=".csv",
            initialfile=self._default_base() + ".csv",
            filetypes=[("CSV file", "*.csv"), ("ทุกไฟล์", "*.*")],
        )
        if not path:
            return
        try:
            n = core.export_csv(self.results, path)
        except Exception as exc:
            messagebox.showerror("บันทึกไม่สำเร็จ", str(exc), parent=self)
            return
        self.status_var.set("บันทึก .csv แล้ว: %s (%d บรรทัด)" % (path, n))
        messagebox.showinfo("บันทึกแล้ว", "บันทึก %d บรรทัดจาก %d หน้า:\n%s" % (n, len(self.results), path), parent=self)

    # ------------------------------------------------------------------ window close
    def on_close(self):
        if self.running:
            ok = messagebox.askyesno("กำลัง OCR อยู่", "กำลังอ่านข้อความอยู่ ต้องการปิดโปรแกรมทันทีหรือไม่?\n(จะได้ผลเฉพาะหน้าที่อ่านเสร็จแล้ว)", parent=self)
            if not ok:
                return
            self.cancel_event.set()
        if self.pdf_path:
            core.save_sidecar(self.pdf_path, self.plan)
        if self.doc is not None:
            try:
                self.doc.close()
            except Exception:
                pass
        self.destroy()


def _short_ranges(nums):
    """[1,2,3,7,8] -> '1-3, 7-8'"""
    if not nums:
        return ""
    nums = sorted(nums)
    parts = []
    start = prev = nums[0]
    for n in nums[1:]:
        if n == prev + 1:
            prev = n
        else:
            parts.append(str(start) if start == prev else "%d-%d" % (start, prev))
            start = prev = n
    parts.append(str(start) if start == prev else "%d-%d" % (start, prev))
    return ", ".join(parts)


def _self_test(out_path: str) -> int:
    """Diagnostic used to verify a frozen build can load both OCR engines + models."""
    import json
    import traceback

    result = {"ok": False}
    try:
        img = Image.new("RGB", (620, 150), "white")
        dr = ImageDraw.Draw(img)
        font = None
        for name in ("arial.ttf", "segoeui.ttf", "consola.ttf"):
            try:
                font = ImageFont.truetype(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", name), 46)
                break
            except Exception:
                continue
        if font is None:
            raise RuntimeError("No usable Windows font found for self-test")
        dr.text((24, 40), "BP128788308TH", fill="black", font=font)
        engines = {}
        for lang in ("latin", "thai"):
            eng = core.create_engine(lang)
            lines, scale, elapsed = core.ocr_crop(eng, img, "2")
            text = " ".join(l.text for l in lines)
            engines[lang] = {"text": text, "lines": len(lines), "elapsed": round(elapsed, 2), "scale": scale}
        ok = "BP128788308" in engines["latin"]["text"].replace(" ", "")
        result = {"ok": bool(ok), "engines": engines}
    except Exception:
        result = {"ok": False, "error": traceback.format_exc()}
    if out_path:
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=1)
        except Exception:
            pass
    return 0 if result.get("ok") else 1


def main():
    if "--self-test" in sys.argv:
        idx = sys.argv.index("--self-test")
        out = sys.argv[idx + 1] if len(sys.argv) > idx + 1 else ""
        raise SystemExit(_self_test(out))
    app = OCRStudioApp()
    app.mainloop()


if __name__ == "__main__":
    main()
