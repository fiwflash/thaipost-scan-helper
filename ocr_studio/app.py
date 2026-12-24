"""ThaiPost OCR Studio - crop-first OCR viewer/comparison desktop app.

Run from source:
    python ocr_studio/app.py [some.pdf]

Workflow:
  1) Open a scanned PDF or an image file (PNG/JPG/BMP/TIFF/WEBP/GIF).
  2) Crop tab: drag a rectangle on the page; click "use this crop for all pages"
     to make it the rough template. Per-page overrides can be drawn on any page.
  3) Run OCR on the current page or the whole file.
  4) Results tab: compare each page's cropped original (with detected boxes)
     against the recognized text and confidence list; export TXT/CSV.
"""
from __future__ import annotations

import math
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
    RESULT_MAX_ZOOM = 12.0
    RESULT_ZOOM_STEP = 1.15
    AUTO_ZOOM_MAX_SCALE = 3.0        # cap auto-zoom at 300% of source pixels to avoid blur

    def __init__(self):
        super().__init__()
        self.title("ThaiPost OCR Studio - เลือกกรอบแล้วอ่านข้อความจาก PDF/รูปภาพ")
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
        # Results original-image zoom/pan (zoom 1.0 = fit to canvas, center = image point at canvas center)
        self._result_zoom = 1.0
        self._result_center = None
        self._result_drag = None          # (x0, y0, view, moved) while dragging on the result canvas
        self._result_filter_key = "original"
        self._result_display_pil = None   # raw crop after applying the selected display filter
        self._result_filter_cache = {}    # filter key -> processed PIL for the current crop
        # Inline cell editor for the recognized-text column
        self._edit_entry = None
        self._edit_var = None
        self._edit_iid = None
        self._edit_index = None

        # OCR job state
        self.running = False
        self.cancel_event = threading.Event()
        self.queue = None
        self.worker = None
        self.job_pages = []
        self.job_done = 0
        self.job_error = None
        self._busy_widgets = []

        # Gemini review job state / settings
        self.config = core.load_config()
        self.ai_running = False
        self.ai_cancel_event = threading.Event()
        self.ai_queue = None
        self.ai_worker = None
        self.ai_total_batches = 0
        self.ai_done_batches = 0
        self.ai_error = None
        self.ai_stats = {"ok": 0, "fixed": 0, "suspect": 0, "discard": 0, "missing": 0}
        self.ai_model_used = None
        self._gemini_win = None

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
        self.btn_open = ttk.Button(top, text="เปิดไฟล์...", command=self.open_pdf_dialog)
        self.btn_open.pack(side="left")
        self.file_label = ttk.Label(top, text="ยังไม่ได้เปิดไฟล์", foreground="#475569")
        self.file_label.pack(side="left", padx=(10, 16))

        self.scale_combo = ttk.Combobox(top, values=self.SCALE_LABELS, width=9, state="readonly")
        self.scale_combo.current(0)
        self.scale_combo.pack(side="right")
        ttk.Label(top, text="ขยายภาพ:").pack(side="right", padx=(10, 4))
        self.dpi_combo = ttk.Combobox(top, values=self.DPI_VALUES, width=5, state="readonly")
        self.dpi_combo.set("200")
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
        self.status_var = tk.StringVar(value="เปิดไฟล์ PDF หรือรูปภาพเพื่อเริ่มต้น")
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
        self.btn_suspect_prev = ttk.Button(bar, text="⚠ ก่อนหน้า", command=lambda: self.jump_suspect(-1))
        self.btn_suspect_prev.pack(side="left", padx=(12, 0))
        self.btn_suspect_next = ttk.Button(bar, text="⚠ ถัดไป (F8)", command=lambda: self.jump_suspect(1))
        self.btn_suspect_next.pack(side="left", padx=(4, 0))

        self.btn_csv = ttk.Button(bar, text="บันทึก .csv", command=self.export_csv)
        self.btn_csv.pack(side="right")
        self.btn_txt = ttk.Button(bar, text="บันทึก .txt", command=self.export_txt)
        self.btn_txt.pack(side="right", padx=(0, 6))
        self.btn_copy = ttk.Button(bar, text="คัดลอกข้อความทั้งหมด", command=self.copy_all_text)
        self.btn_copy.pack(side="right", padx=(0, 6))
        self._busy_widgets.extend([self.btn_csv, self.btn_txt, self.btn_copy,
                                   self.btn_suspect_prev, self.btn_suspect_next])

        ai_bar = ttk.Frame(tab, padding=(0, 2, 0, 2))
        ai_bar.pack(fill="x")
        self.btn_gemini_page = ttk.Button(ai_bar, text="ตรวจ/ล้างด้วย Gemini (หน้านี้)", command=self.gemini_current_page)
        self.btn_gemini_page.pack(side="left")
        self.btn_gemini_all = ttk.Button(ai_bar, text="ทุกหน้า", command=self.gemini_all)
        self.btn_gemini_all.pack(side="left", padx=(6, 0))
        self.btn_gemini_settings = ttk.Button(ai_bar, text="ตั้งค่า Gemini / Prompt...", command=self.open_gemini_settings)
        self.btn_gemini_settings.pack(side="left", padx=(6, 0))
        self.btn_gemini_cancel = ttk.Button(ai_bar, text="ยกเลิก", command=self.cancel_gemini, state="disabled")
        self.btn_gemini_cancel.pack(side="left", padx=(6, 0))
        self.hide_non_barcode_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(ai_bar, text="ซ่อนแถวที่ไม่ใช่บาร์โค้ด", variable=self.hide_non_barcode_var,
                        command=self._on_hide_non_barcode_toggle).pack(side="left", padx=(12, 0))
        self.gemini_state_var = tk.StringVar(value="")
        ttk.Label(ai_bar, textvariable=self.gemini_state_var, foreground="#475569").pack(side="left", padx=(10, 0))
        self._busy_widgets.extend([self.btn_gemini_page, self.btn_gemini_all, self.btn_gemini_settings])

        self.result_state_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self.result_state_var, foreground="#334155",
                  wraplength=1000, justify="left").pack(anchor="w", padx=2, pady=(2, 4))

        paned = ttk.PanedWindow(tab, orient="horizontal")
        paned.pack(fill="both", expand=True)

        left = ttk.Frame(paned)
        right = ttk.Frame(paned)
        paned.add(left, weight=3)
        paned.add(right, weight=2)

        ltool = ttk.Frame(left)
        ltool.pack(fill="x", pady=(0, 4))
        ttk.Label(ltool, text="ตัวกรอง:").pack(side="left")
        self.FILTER_LABELS = [label for _key, label in core.FILTER_OPTIONS]
        self.filter_combo = ttk.Combobox(ltool, values=self.FILTER_LABELS, width=16, state="readonly")
        self.filter_combo.current(0)
        self.filter_combo.pack(side="left", padx=(4, 10))
        self.filter_combo.bind("<<ComboboxSelected>>", self._on_result_filter_change)
        self.auto_zoom_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(ltool, text="ซูมตามบรรทัด", variable=self.auto_zoom_var).pack(side="left")
        self.btn_zoom_reset = ttk.Button(ltool, text="รีเซ็ตซูม", command=self.reset_result_zoom)
        self.btn_zoom_reset.pack(side="right")
        self.zoom_label = ttk.Label(ltool, text="ซูม 100%", width=10, anchor="e")
        self.zoom_label.pack(side="right", padx=(8, 4))

        self.res_canvas = tk.Canvas(left, bg=self.BG_CANVAS, highlightthickness=0)
        self.res_canvas.pack(fill="both", expand=True)
        self.res_canvas.bind("<Configure>", lambda e: self._draw_result_canvas())
        self.res_canvas.bind("<ButtonPress-1>", self._on_result_press)
        self.res_canvas.bind("<B1-Motion>", self._on_result_drag)
        self.res_canvas.bind("<ButtonRelease-1>", self._on_result_release)
        # Wheel events go to the focused widget on Windows, so listen globally and
        # zoom only when the pointer is actually over the result image.
        self.bind_all("<MouseWheel>", self._on_result_mousewheel)
        self.bind_all("<Button-4>", self._on_result_mousewheel)
        self.bind_all("<Button-5>", self._on_result_mousewheel)

        tree_frame = ttk.Frame(right, padding=(8, 0, 0, 0))
        tree_frame.pack(fill="both", expand=True)
        tree_box = ttk.Frame(tree_frame)
        tree_box.pack(fill="both", expand=True)
        cols = ("no", "text", "status", "score")
        self.result_tree = ttk.Treeview(tree_box, columns=cols, show="headings", selectmode="browse")
        self.result_tree.heading("no", text="#")
        self.result_tree.heading("text", text="ข้อความที่อ่านได้")
        self.result_tree.heading("status", text="ตรวจสอบ")
        self.result_tree.heading("score", text="ความมั่นใจ")
        self.result_tree.column("no", width=42, minwidth=36, anchor="center", stretch=False)
        self.result_tree.column("text", width=300, minwidth=150, anchor="w")
        self.result_tree.column("status", width=102, minwidth=90, anchor="center", stretch=False)
        self.result_tree.column("score", width=72, minwidth=60, anchor="center", stretch=False)
        self.result_tree.tag_configure("low", background="#fef3c7")
        self.result_tree.tag_configure("edited", background="#dcfce7")
        self.result_tree.tag_configure("suspect", background="#fee2e2")
        self.result_tree.tag_configure("discard", background="#e2e8f0", foreground="#64748b")
        ysb = ttk.Scrollbar(tree_box, orient="vertical", command=self.result_tree.yview)
        self.result_tree.configure(yscrollcommand=ysb.set)
        self.result_tree.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")
        self.result_tree.bind("<<TreeviewSelect>>", self._on_result_row_select)
        self.result_tree.bind("<Double-1>", self._on_result_tree_double_click)
        self.result_tree.bind("<Return>", self._on_result_tree_edit_key)
        self.result_tree.bind("<F2>", self._on_result_tree_edit_key)
        self.bind("<F8>", self._on_result_f8_next)
        self.bind("<Shift-F8>", self._on_result_f8_prev)
        self.result_detail_var = tk.StringVar(value="")
        ttk.Label(tree_frame, textvariable=self.result_detail_var, foreground="#334155",
                  wraplength=430, justify="left").pack(anchor="w", pady=(6, 0))

    # ------------------------------------------------------------------ open PDF / page helpers
    def _busy(self) -> bool:
        return bool(self.running or self.ai_running)

    def _open_from_args(self):
        if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
            self.open_path(sys.argv[1])

    def open_pdf_dialog(self):
        if self._busy():
            return
        image_patterns = " ".join("*" + ext for ext in core.IMAGE_EXTENSIONS)
        path = filedialog.askopenfilename(
            parent=self, title="เลือกไฟล์ PDF หรือรูปภาพ",
            filetypes=[
                ("PDF หรือรูปภาพ", "*.pdf " + image_patterns),
                ("PDF", "*.pdf"),
                ("รูปภาพ", image_patterns),
                ("ทุกไฟล์", "*.*"),
            ],
        )
        if path:
            self.open_path(path)

    def open_path(self, path: str):
        if self._busy():
            return
        try:
            doc = core.open_document(path)
            if doc.page_count <= 0:
                raise RuntimeError("File has no pages")
        except Exception as exc:
            messagebox.showerror("เปิดไฟล์ไม่สำเร็จ", "%s\n\n%s" % (path, exc), parent=self)
            return
        self._commit_result_edit()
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
        self._reset_result_zoom()
        self.preview_pil = None
        self._result_crop_pil = None
        self._result_display_pil = None
        self._result_filter_cache = {}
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
                  self.btn_ocr_page, self.btn_ocr_all, self.btn_apply_numbers,
                  self.btn_gemini_page, self.btn_gemini_all,
                  self.btn_suspect_prev, self.btn_suspect_next):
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
        self._commit_result_edit()
        self.current_page = page
        self._selected_line = None
        self._drag_rect = None
        self._reset_result_zoom()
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
            c.create_text(cw // 2, ch // 2, text="เปิดไฟล์ PDF หรือรูปภาพ แล้วลากกรอบบนภาพเพื่อกำหนดพื้นที่ที่ต้องการอ่าน",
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
        if self._busy() or self.doc is None or self._crop_view is None:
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
        if self._busy() or self.doc is None:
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
        if self._busy() or self.doc is None:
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
        if self._busy() or self.doc is None:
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
        if self._busy() or self.doc is None:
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
            return 200

    def ocr_current_page(self):
        if self.doc is None:
            messagebox.showinfo("ยังไม่ได้เปิดไฟล์", "กรุณาเปิดไฟล์ PDF หรือรูปภาพก่อน", parent=self)
            return
        self.start_ocr([self.current_page])

    def ocr_all(self):
        if self.doc is None:
            messagebox.showinfo("ยังไม่ได้เปิดไฟล์", "กรุณาเปิดไฟล์ PDF หรือรูปภาพก่อน", parent=self)
            return
        self.start_ocr(list(range(self.page_count)))

    def start_ocr(self, pages):
        if self._busy() or self.doc is None or not pages:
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

    def _set_busy(self, busy: bool, ai: bool = False):
        for w in self._busy_widgets:
            try:
                if isinstance(w, ttk.Combobox):
                    w.configure(state="disabled" if busy else "readonly")
                else:
                    w.configure(state="disabled" if busy else "normal")
            except Exception:
                pass
        try:
            if ai:
                self.btn_gemini_cancel.configure(state="normal" if busy else "disabled")
            else:
                self.btn_cancel.configure(state="normal" if busy else "disabled")
        except Exception:
            pass

    # ------------------------------------------------------------------ Gemini review
    def _gemini_api_key(self) -> str:
        return (self.config.get("api_key") or os.environ.get("GEMINI_API_KEY") or "").strip()

    def gemini_current_page(self):
        if self._busy():
            return
        if self.doc is None:
            messagebox.showinfo("ยังไม่ได้เปิดไฟล์", "กรุณาเปิดไฟล์ PDF หรือรูปภาพ และ OCR ก่อน", parent=self)
            return
        if self.current_page not in self.results:
            messagebox.showinfo("ยังไม่มีผล OCR", "หน้านี้ยังไม่ได้ OCR — กด OCR หน้านี้หรือทุกหน้าก่อน แล้วจึงให้ Gemini ตรวจ", parent=self)
            return
        self.start_gemini_review([self.current_page])

    def gemini_all(self):
        if self._busy() or self.doc is None:
            return
        if not self._results_or_warn():
            return
        self.start_gemini_review(sorted(self.results.keys()))

    def start_gemini_review(self, pages):
        if self._busy() or self.doc is None or not pages:
            return
        if not self._gemini_api_key():
            messagebox.showinfo(
                "ยังไม่ได้ตั้งค่า Gemini",
                "กรุณาใส่ API Key ของ Gemini ในหน้าตั้งค่าก่อน\n(ปุ่ม 'ตั้งค่า Gemini / Prompt...')",
                parent=self,
            )
            self.open_gemini_settings()
            return
        pages = [p for p in pages if p in self.results]
        if not pages:
            return
        total_lines = sum(len(self.results[p].lines) for p in pages)
        items = core.collect_gemini_items(self.results, pages)
        skipped = total_lines - len(items)
        if not items:
            messagebox.showinfo(
                "ตรวจครบแล้ว",
                "ทุกรายการในหน้าที่เลือกถูกตรวจ/คลีนด้วย Gemini แล้ว (%d รายการ)\nไม่มีอะไรต้องส่งซ้ำให้เปลืองโควตา" % total_lines,
                parent=self,
            )
            self.status_var.set("ไม่มีรายการใหม่ให้ Gemini ตรวจ (ข้ามรายการที่ตรวจแล้ว %d รายการ)" % skipped)
            return
        batches = core.plan_gemini_batches(items)
        key = self._gemini_api_key()
        model = (self.config.get("model") or core.GEMINI_DEFAULT_MODEL).strip()
        prompt = self.config.get("prompt") or core.DEFAULT_GEMINI_PROMPT

        self.ai_running = True
        self.ai_cancel_event = threading.Event()
        self.ai_queue = q = queue.Queue()
        self.ai_total_batches = len(batches)
        self.ai_done_batches = 0
        self.ai_error = None
        self.ai_stats = {"ok": 0, "fixed": 0, "suspect": 0, "discard": 0, "missing": 0}
        self.ai_model_used = None
        self.progress.configure(maximum=max(1, len(batches)), value=0)
        self._set_busy(True, ai=True)
        self.gemini_state_var.set("กำลังเตรียมตรวจด้วย Gemini...")
        start_msg = "กำลังส่งข้อความ OCR %d รายการ (%d ชุด) ให้ Gemini..." % (len(items), len(batches))
        if skipped:
            start_msg += " ข้ามรายการที่ตรวจแล้ว %d รายการ" % skipped
        self.status_var.set(start_msg)
        cancel_event = self.ai_cancel_event
        interval = float(core.GEMINI_REQUEST_INTERVAL_SEC)
        retry_delays = tuple(core.GEMINI_RETRY_DELAYS)
        max_retries = len(retry_delays)

        def sleep_interruptible(seconds):
            end = time.monotonic() + max(0.0, seconds)
            while time.monotonic() < end:
                if cancel_event.is_set():
                    return False
                time.sleep(min(0.2, max(0.0, end - time.monotonic())))
            return not cancel_event.is_set()

        def worker():
            try:
                pending = [(list(b), 0) for b in batches]
                done_count = 0
                last_request = None
                while pending:
                    if cancel_event.is_set():
                        break
                    batch, attempt = pending[0]
                    total_now = done_count + len(pending)
                    # Space requests out so "all pages" does not burst through per-minute limits.
                    if last_request is not None and interval > 0:
                        wait = interval - (time.monotonic() - last_request)
                        if wait > 0:
                            q.put(("progress", done_count, total_now,
                                   "เว้นจังหวะก่อนส่งชุดถัดไป %.1f วิ (กันเกิน rate limit)..." % wait))
                            if not sleep_interruptible(wait):
                                break
                    q.put(("progress", done_count, total_now,
                           "กำลังตรวจด้วย Gemini ชุดที่ %d/%d (%d บรรทัด)..."
                           % (done_count + 1, total_now, len(batch))))
                    try:
                        last_request = time.monotonic()
                        raw_items = core.request_gemini_review(
                            key, model, prompt, batch, timeout=90.0,
                            on_model_used=lambda used: q.put(("model", used)),
                        )
                    except Exception as exc:
                        err_text = str(exc)
                        if core.is_gemini_batch_too_large_error(err_text) and len(batch) > 1:
                            pending.pop(0)
                            mid = len(batch) // 2
                            pending.insert(0, (batch[mid:], 0))
                            pending.insert(0, (batch[:mid], 0))
                            q.put(("progress", done_count, done_count + len(pending),
                                   "ข้อความยาวเกินขีดจำกัด — แบ่งชุดเล็กลงเป็น %d + %d บรรทัด แล้วลองใหม่..."
                                   % (mid, len(batch) - mid)))
                            continue
                        if core.is_gemini_rate_limit_error(err_text) and attempt < max_retries:
                            delay = retry_delays[min(attempt, len(retry_delays) - 1)]
                            pending[0] = (batch, attempt + 1)
                            q.put(("progress", done_count, total_now,
                                   "โดนจำกัดอัตรา/โควตา — รอ %.0f วิ แล้วลองใหม่ (ครั้งที่ %d/%d)..."
                                   % (delay, attempt + 1, max_retries)))
                            if not sleep_interruptible(delay):
                                break
                            continue
                        raise
                    pending.pop(0)
                    done_count += 1
                    q.put(("review", batch, raw_items, done_count, done_count + len(pending)))
            except Exception as exc:
                q.put(("error", str(exc)))
            finally:
                q.put(("done", None))

        self.ai_worker = threading.Thread(target=worker, name="gemini-worker", daemon=True)
        self.ai_worker.start()
        self.after(80, self._poll_ai_queue)

    def _poll_ai_queue(self):
        if self.ai_queue is None:
            return
        finished = False
        while True:
            try:
                msg = self.ai_queue.get_nowait()
            except queue.Empty:
                break
            kind = msg[0]
            if kind == "review":
                _, batch, raw_items, done, total = msg
                stats = core.apply_gemini_items(self.results, batch, raw_items)
                for k in self.ai_stats:
                    self.ai_stats[k] += int(stats.get(k, 0))
                touched = {p - 1 for p, _l, _t in batch}
                self.ai_done_batches = done
                self.ai_total_batches = total
                self.progress.configure(maximum=max(1, total), value=done)
                if self.current_page in touched:
                    self.refresh_result_view()
            elif kind == "progress":
                _, done, total, text = msg
                self.progress.configure(maximum=max(1, total), value=done)
                self.status_var.set(text)
                self.gemini_state_var.set(text)
            elif kind == "model":
                self.ai_model_used = msg[1]
                self.gemini_state_var.set("ใช้โมเดล: %s" % msg[1])
            elif kind == "error":
                self.ai_error = msg[1]
            elif kind == "done":
                finished = True
                break
        if finished:
            self._finish_ai_job()
        else:
            self.after(80, self._poll_ai_queue)

    def _finish_ai_job(self):
        self.ai_running = False
        self.ai_queue = None
        self._set_busy(False, ai=True)
        if self.doc is not None:
            self.refresh_result_view()
        if self.ai_error:
            self.status_var.set("ตรวจด้วย Gemini ผิดพลาด")
            self.gemini_state_var.set("ผิดพลาด")
            messagebox.showerror("Gemini ผิดพลาด", self.ai_error[-3000:], parent=self)
            return
        if self.ai_cancel_event.is_set():
            self.status_var.set("ยกเลิกการตรวจด้วย Gemini แล้ว (ใช้ผลที่ตรวจเสร็จบางส่วน)")
            self.gemini_state_var.set("ยกเลิกแล้ว")
            return
        s = self.ai_stats
        summary = ("Gemini เสร็จ: ผ่าน %d · แก้แล้ว %d · น่าสงสัย %d · ตัดทิ้ง %d"
                   % (s["ok"], s["fixed"], s["suspect"], s["discard"]))
        if s.get("missing"):
            summary += " · ไม่ได้ตอบกลับ %d" % s["missing"]
        if self.ai_model_used:
            summary += " · โมเดล: %s" % self.ai_model_used
        self.status_var.set(summary)
        self.gemini_state_var.set(summary)

    def cancel_gemini(self):
        if self.ai_running:
            self.ai_cancel_event.set()
            self.status_var.set("กำลังยกเลิกการตรวจด้วย Gemini... (จะหยุดหลังจบชุดปัจจุบัน)")
            try:
                self.btn_gemini_cancel.configure(state="disabled")
            except Exception:
                pass

    def open_gemini_settings(self):
        try:
            if self._gemini_win is not None and self._gemini_win.winfo_exists():
                self._gemini_win.lift()
                self._gemini_win.focus_set()
                return
        except Exception:
            pass
        win = tk.Toplevel(self)
        win.title("ตั้งค่า Gemini / Prompt")
        win.transient(self)
        win.geometry("780x600")
        self._gemini_win = win
        frm = ttk.Frame(win, padding=12)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(1, weight=1)

        ttk.Label(frm, text="API Key:").grid(row=0, column=0, sticky="w", pady=(0, 4))
        key_var = tk.StringVar(value=self.config.get("api_key", "") or os.environ.get("GEMINI_API_KEY", ""))
        key_entry = ttk.Entry(frm, textvariable=key_var, show="•")
        key_entry.grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=(0, 4))
        show_var = tk.BooleanVar(value=False)

        def toggle_key():
            key_entry.configure(show="" if show_var.get() else "•")

        ttk.Checkbutton(frm, text="แสดงคีย์", variable=show_var, command=toggle_key).grid(
            row=0, column=2, sticky="w", padx=(8, 0), pady=(0, 4))

        ttk.Label(frm, text="โมเดล:").grid(row=1, column=0, sticky="w", pady=4)
        model_var = tk.StringVar(value=self.config.get("model") or core.GEMINI_DEFAULT_MODEL)
        ttk.Entry(frm, textvariable=model_var).grid(row=1, column=1, columnspan=2, sticky="ew", padx=(8, 0), pady=4)

        ttk.Label(frm, text="Prompt / กฎที่ส่งให้ Gemini (แก้ไขได้):").grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(8, 2))
        text_frame = ttk.Frame(frm)
        text_frame.grid(row=3, column=0, columnspan=3, sticky="nsew")
        frm.rowconfigure(3, weight=1)
        prompt_text = tk.Text(text_frame, height=14, wrap="word", font=("Segoe UI", 10), undo=True)
        psb = ttk.Scrollbar(text_frame, orient="vertical", command=prompt_text.yview)
        prompt_text.configure(yscrollcommand=psb.set)
        prompt_text.pack(side="left", fill="both", expand=True)
        psb.pack(side="right", fill="y")
        prompt_text.insert("1.0", self.config.get("prompt") or core.DEFAULT_GEMINI_PROMPT)

        note = ("คีย์ถูกเก็บในเครื่องที่ %s (ไม่ฝังใน exe) · ข้อความ OCR จะถูกส่งไปยัง Google Gemini "
                "พร้อม Prompt ด้านบน (ไม่ส่งรูปภาพ) · รูปแบบ JSON ถูกกำหนดต่อท้ายอัตโนมัติ · "
                "ถ้าโมเดลหลักใช้ไม่ได้หรือโควต้าหมด จะลองโมเดลสำรองที่เน้นความเร็วอัตโนมัติ: %s"
                % (core.config_path(), ", ".join(core.GEMINI_FALLBACK_MODELS)))
        ttk.Label(frm, text=note, foreground="#64748b", wraplength=720, justify="left").grid(
            row=4, column=0, columnspan=3, sticky="w", pady=(8, 4))
        status_var = tk.StringVar(value="")
        ttk.Label(frm, textvariable=status_var, foreground="#334155", wraplength=720, justify="left").grid(
            row=5, column=0, columnspan=3, sticky="w", pady=(0, 6))
        btns = ttk.Frame(frm)
        btns.grid(row=6, column=0, columnspan=3, sticky="ew")

        def get_prompt():
            return prompt_text.get("1.0", "end-1c").strip()

        def do_save():
            cfg = core.load_config()
            cfg["api_key"] = key_var.get().strip()
            cfg["model"] = model_var.get().strip() or core.GEMINI_DEFAULT_MODEL
            cfg["prompt"] = get_prompt() or core.DEFAULT_GEMINI_PROMPT
            if not core.save_config(cfg):
                status_var.set("บันทึกไฟล์ตั้งค่าไม่สำเร็จ: %s" % core.config_path())
                return
            self.config = cfg
            self.status_var.set("บันทึกการตั้งค่า Gemini แล้ว")
            win.destroy()

        def do_reset():
            prompt_text.delete("1.0", "end")
            prompt_text.insert("1.0", core.DEFAULT_GEMINI_PROMPT)
            status_var.set("คืนค่า Prompt เริ่มต้นแล้ว (กด 'บันทึก' เพื่อใช้งาน)")

        def do_test():
            key = key_var.get().strip()
            model = model_var.get().strip() or core.GEMINI_DEFAULT_MODEL
            if not key:
                status_var.set("กรุณากรอก API Key ก่อนทดสอบ")
                return
            test_btn.configure(state="disabled")
            status_var.set("กำลังทดสอบเชื่อมต่อ Gemini...")
            res_q = queue.Queue()

            def test_worker():
                try:
                    reply = core.test_gemini_connection(key, model, timeout=20.0)
                    res_q.put(("ok", reply))
                except Exception as exc:
                    res_q.put(("err", str(exc)))

            threading.Thread(target=test_worker, daemon=True).start()

            def poll_test():
                try:
                    if not win.winfo_exists():
                        return
                except Exception:
                    return
                try:
                    kind, payload = res_q.get_nowait()
                except queue.Empty:
                    win.after(100, poll_test)
                    return
                test_btn.configure(state="normal")
                if kind == "ok":
                    status_var.set("เชื่อมต่อสำเร็จ: %s" % ((payload or "OK")[:60]))
                else:
                    status_var.set("เชื่อมต่อไม่สำเร็จ: %s" % payload)

            win.after(100, poll_test)

        test_btn = ttk.Button(btns, text="ทดสอบเชื่อมต่อ", command=do_test)
        test_btn.pack(side="left")
        ttk.Button(btns, text="รีเซ็ต Prompt", command=do_reset).pack(side="left", padx=(6, 0))
        ttk.Button(btns, text="ปิด", command=win.destroy).pack(side="right")
        ttk.Button(btns, text="บันทึก", command=do_save).pack(side="right", padx=(0, 6))

    # ------------------------------------------------------------------ results view
    def refresh_result_view(self):
        if not hasattr(self, "res_canvas"):
            return
        self._commit_result_edit()
        if self.doc is None:
            self.res_page_label.configure(text="หน้า - / -")
            self.result_state_var.set("")
            self._result_crop_pil = None
            self._result_display_pil = None
            self._result_filter_cache = {}
            self._result_sig = None
            self._reset_result_zoom()
            self._clear_tree()
            self._draw_result_canvas()
            return
        page = self.current_page
        self.res_page_label.configure(text="หน้า %d / %d" % (page + 1, self.page_count))
        res = self.results.get(page)
        self._clear_tree()
        self._selected_line = None
        self.result_detail_var.set("")
        if res is None:
            self._result_crop_pil = None
            self._result_display_pil = None
            self._result_filter_cache = {}
            self._result_sig = None
            self._reset_result_zoom()
            self.result_state_var.set("หน้านี้ยังไม่ได้ OCR — ไปที่แท็บ 'กำหนดกรอบ Crop' กำหนดกรอบ แล้วกด OCR หน้าเดียว หรือเริ่ม OCR ทุกหน้า")
            self._draw_result_canvas()
            return
        lang_label = core.ENGINE_LABELS.get(res.lang, res.lang)
        self.result_state_var.set(
            "%d บรรทัด · %s · DPI %d · ขยาย %gx · %.1f วิ · กรอบ X %.1f–%.1f%%, Y %.1f–%.1f%%\n"
            "แก้ไข: ดับเบิลคลิก หรือ F2/Enter · F8 = จุดที่น่าสงสัยถัดไป (Shift+F8 = ก่อนหน้า) · "
            "ในช่องแก้ไข: Enter = บันทึก+ไปต่อ, Shift+Enter = บันทึก+ย้อนกลับ, Esc = ยกเลิก\n"
            "ล้อเมาส์บนภาพเพื่อซูม · ลากบนภาพเพื่อเลื่อนตอนซูม · เลือกตัวกรองภาพเพื่อให้ตัวอักษรชัดขึ้น · คลิกบรรทัดเพื่อซูมตามบรรทัด"
            % (len(res.lines), lang_label, res.dpi, res.scale, res.elapsed,
               res.rect[0] * 100, res.rect[2] * 100, res.rect[1] * 100, res.rect[3] * 100)
        )
        sig = (page, res.rect, res.dpi, res.crop_size)
        if self._result_sig != sig:
            try:
                full = core.render_page_rgb(self.doc, page, res.dpi)
                self._result_crop_pil = core.crop_pil(full, res.rect)
            except Exception as exc:
                self._result_crop_pil = None
                self.result_state_var.set("เรนเดอร์ภาพผลลัพธ์ไม่สำเร็จ: %s" % exc)
            self._result_filter_cache = {}
            self._result_sig = sig
        self._apply_result_filter()
        self._populate_result_tree(res)
        self._draw_result_canvas()

    def _clear_tree(self):
        self._cancel_result_edit()
        try:
            self.result_tree.delete(*self.result_tree.get_children())
        except Exception:
            pass

    @staticmethod
    def _line_status_label(ln) -> str:
        return core.REVIEW_STATUS_LABELS.get(getattr(ln, "status", ""), "")

    @staticmethod
    def _line_tags(ln):
        status = getattr(ln, "status", "")
        if status == "discard":
            return ("discard",)
        if status == "suspect":
            return ("suspect",)
        if ln.edited or status == "fixed":
            return ("edited",)
        if ln.score < 0.7:
            return ("low",)
        return ()

    def _line_hidden(self, ln) -> bool:
        if not getattr(self, "hide_non_barcode_var", None):
            return False
        return bool(self.hide_non_barcode_var.get() and getattr(ln, "status", "") == "discard")

    def _populate_result_tree(self, res):
        self._clear_tree()
        for i, ln in enumerate(res.lines, 1):
            if self._line_hidden(ln):
                continue
            self.result_tree.insert(
                "", "end", iid=str(i),
                values=(i, ln.text, self._line_status_label(ln), "%.2f" % ln.score),
                tags=self._line_tags(ln),
            )

    def _on_hide_non_barcode_toggle(self):
        self._commit_result_edit()
        self._selected_line = None
        self.result_detail_var.set("")
        res = self.results.get(self.current_page) if self.doc is not None else None
        if res is not None:
            self._populate_result_tree(res)
        self._draw_result_canvas()

    def _update_result_detail(self):
        if not hasattr(self, "result_detail_var"):
            return
        res = self.results.get(self.current_page) if self.doc is not None else None
        if res is None or not self._selected_line or not (1 <= self._selected_line <= len(res.lines)):
            self.result_detail_var.set("")
            return
        ln = res.lines[self._selected_line - 1]
        parts = ["#%d" % self._selected_line]
        if ln.status:
            parts.append(core.REVIEW_STATUS_LABELS.get(ln.status, ln.status))
        if ln.original_text is not None and ln.original_text != ln.text:
            parts.append("OCR เดิม: %s" % ln.original_text)
        if ln.issues:
            parts.append("หมายเหตุ: %s" % ln.issues)
        cands = [c for c in ln.candidates if c != ln.text]
        if cands:
            parts.append("ตัวเลือก: " + ", ".join(cands[:4]))
        self.result_detail_var.set(" · ".join(parts))

    def _draw_result_canvas(self):
        c = self.res_canvas
        c.delete("all")
        cw, ch = max(1, c.winfo_width()), max(1, c.winfo_height())
        self._update_zoom_label()
        if self._result_crop_pil is None:
            self._result_view = None
            text = "ผลการอ่านจะแสดงที่นี่หลังจาก OCR เสร็จ\nคลิกข้อความทางขวาเพื่อไฮไลต์ตำแหน่งในภาพต้นฉบับ"
            if self.doc is None:
                text = "เปิดไฟล์ PDF หรือรูปภาพเพื่อเริ่มต้น"
            c.create_text(cw // 2, ch // 2, text=text, fill="#94a3b8", font=("Segoe UI", 12), justify="center")
            return
        if cw < 20 or ch < 20:
            self._result_view = None
            return
        img = self._result_display_pil if self._result_display_pil is not None else self._result_crop_pil
        iw, ih = img.size
        _fit, scale, ox, oy = self._result_geometry(cw, ch, iw, ih)
        # Render only the visible part of the image so high zoom levels stay fast
        # and do not allocate a huge PhotoImage.
        vx0, vy0 = max(0.0, ox), max(0.0, oy)
        vx1, vy1 = min(float(cw), ox + iw * scale), min(float(ch), oy + ih * scale)
        if vx1 > vx0 and vy1 > vy0:
            sx0 = max(0, int(math.floor((vx0 - ox) / scale)))
            sy0 = max(0, int(math.floor((vy0 - oy) / scale)))
            sx1 = min(iw, int(math.ceil((vx1 - ox) / scale)))
            sy1 = min(ih, int(math.ceil((vy1 - oy) / scale)))
            if sx1 > sx0 and sy1 > sy0:
                dx = int(round(ox + sx0 * scale))
                dy = int(round(oy + sy0 * scale))
                dest_w = max(1, int(round(ox + sx1 * scale)) - dx)
                dest_h = max(1, int(round(oy + sy1 * scale)) - dy)
                piece = img.crop((sx0, sy0, sx1, sy1)).resize((dest_w, dest_h), Image.LANCZOS)
                self._result_tk = ImageTk.PhotoImage(piece)
                c.create_image(dx, dy, anchor="nw", image=self._result_tk)
        self._result_view = (ox, oy, scale)
        res = self.results.get(self.current_page)
        if res is None:
            return
        for i, ln in enumerate(res.lines, 1):
            if self._line_hidden(ln):
                continue
            x0, y0 = ox + ln.x0 * scale, oy + ln.y0 * scale
            x1, y1 = ox + ln.x1 * scale, oy + ln.y1 * scale
            if x1 < 0 or y1 < 0 or x0 > cw or y0 > ch:
                continue
            if i == self._selected_line:
                color, width = "#22c55e", 3
            elif getattr(ln, "status", "") == "suspect":
                color, width = "#ef4444", 2
            elif getattr(ln, "status", "") == "discard":
                color, width = "#94a3b8", 1
            elif ln.score < 0.7:
                color, width = "#fb923c", 2
            else:
                color, width = "#38bdf8", 2
            c.create_rectangle(x0, y0, x1, y1, outline=color, width=width)
            c.create_text(x0 + 2, y0 - 2, text=str(i), anchor="sw", fill=color, font=("Segoe UI", 8, "bold"))

    def _on_result_row_select(self, _event=None):
        sel = self.result_tree.selection()
        self._selected_line = int(sel[0]) if sel else None
        self._update_result_detail()
        self._draw_result_canvas()
        self._auto_zoom_to_selected()

    def _auto_zoom_to_selected(self):
        if not getattr(self, "auto_zoom_var", None) or not self.auto_zoom_var.get():
            return
        if self._selected_line:
            self._zoom_to_line(self._selected_line)

    def _on_result_press(self, event):
        self._commit_result_edit()
        self._result_drag = (event.x, event.y, self._result_view, False)

    def _on_result_drag(self, event):
        drag = self._result_drag
        if drag is None or self._result_crop_pil is None or self._result_zoom <= 1.0001:
            return
        x0, y0, view, moved = drag
        if view is None:
            return
        dx, dy = event.x - x0, event.y - y0
        if not moved and abs(dx) < 4 and abs(dy) < 4:
            return
        self._result_drag = (x0, y0, view, True)
        old_ox, old_oy, old_scale = view
        iw, ih = self._result_crop_pil.size
        cw, ch = max(1, self.res_canvas.winfo_width()), max(1, self.res_canvas.winfo_height())
        dw, dh = iw * old_scale, ih * old_scale
        new_ox, new_oy = old_ox + dx, old_oy + dy
        if dw >= cw:
            new_ox = min(0.0, max(cw - dw, new_ox))
        else:
            new_ox = (cw - dw) / 2.0
        if dh >= ch:
            new_oy = min(0.0, max(ch - dh, new_oy))
        else:
            new_oy = (ch - dh) / 2.0
        self._result_center = ((cw / 2.0 - new_ox) / dw, (ch / 2.0 - new_oy) / dh)
        self._draw_result_canvas()

    def _on_result_release(self, event):
        drag = self._result_drag
        self._result_drag = None
        if drag is None or drag[3]:
            return
        self._select_result_at(event.x, event.y)

    def _select_result_at(self, x: int, y: int):
        if self._result_view is None or self.doc is None:
            return
        res = self.results.get(self.current_page)
        if res is None:
            return
        ox, oy, scale = self._result_view
        ix, iy = (x - ox) / scale, (y - oy) / scale
        hit = None
        for i, ln in enumerate(res.lines, 1):
            if self._line_hidden(ln):
                continue
            if ln.x0 - 4 <= ix <= ln.x1 + 4 and ln.y0 - 4 <= iy <= ln.y1 + 4:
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
            self._update_result_detail()
            self._draw_result_canvas()
            self._auto_zoom_to_selected()

    # ------------------------------------------------------------------ result image filter
    def _apply_result_filter(self):
        img = self._result_crop_pil
        if img is None:
            self._result_display_pil = None
            return
        key = self._result_filter_key
        if key in ("", None, "original"):
            self._result_display_pil = img
            return
        out = self._result_filter_cache.get(key)
        if out is None:
            try:
                out = core.apply_image_filter(img, key)
            except Exception as exc:
                out = img
                self.status_var.set("ใช้ตัวกรองภาพไม่สำเร็จ: %s" % exc)
            self._result_filter_cache[key] = out
        self._result_display_pil = out

    def _on_result_filter_change(self, _event=None):
        idx = self.filter_combo.current()
        keys = core.FILTER_KEYS
        key = keys[idx] if 0 <= idx < len(keys) else "original"
        if key == self._result_filter_key:
            return
        self._result_filter_key = key
        self._apply_result_filter()
        self._draw_result_canvas()
        if self._result_crop_pil is not None:
            self.status_var.set("เปลี่ยนตัวกรองภาพเป็น: %s" % self.filter_combo.get())

    # ------------------------------------------------------------------ result zoom
    def _reset_result_zoom(self):
        self._result_zoom = 1.0
        self._result_center = None
        self._result_drag = None
        self._update_zoom_label()

    def reset_result_zoom(self):
        self._reset_result_zoom()
        self._draw_result_canvas()

    def _zoom_to_line(self, lineno: int):
        """Zoom/center the original image on one recognized line (1-based)."""
        res = self.results.get(self.current_page)
        img = self._result_display_pil if self._result_display_pil is not None else self._result_crop_pil
        if res is None or img is None or not (1 <= lineno <= len(res.lines)):
            return
        ln = res.lines[lineno - 1]
        iw, ih = img.size
        if iw <= 0 or ih <= 0:
            return
        cw, ch = max(1, self.res_canvas.winfo_width()), max(1, self.res_canvas.winfo_height())
        if cw < 20 or ch < 20:
            return
        fit = max(0.01, min((cw - 24) / iw, (ch - 24) / ih))
        pad_x = max(12.0, ln.height * 0.6)
        pad_y = max(8.0, ln.height * 0.6)
        line_w = max(1.0, (ln.x1 - ln.x0) + 2.0 * pad_x)
        line_h = max(1.0, (ln.y1 - ln.y0) + 2.0 * pad_y)
        target_scale = min((cw * 0.90) / line_w, (ch * 0.60) / line_h, self.AUTO_ZOOM_MAX_SCALE)
        new_zoom = max(1.0, min(self.RESULT_MAX_ZOOM, target_scale / fit))
        self._result_zoom = new_zoom
        if new_zoom <= 1.0001:
            self._result_center = None
        else:
            cx = ((ln.x0 + ln.x1) / 2.0) / iw
            cy = ((ln.y0 + ln.y1) / 2.0) / ih
            self._result_center = (min(1.0, max(0.0, cx)), min(1.0, max(0.0, cy)))
        self._draw_result_canvas()

    def _update_zoom_label(self):
        if hasattr(self, "zoom_label"):
            self.zoom_label.configure(text="ซูม %d%%" % int(round(self._result_zoom * 100)))

    def _result_geometry(self, cw: int, ch: int, iw: int, ih: int):
        """Return (fit_scale, scale, ox, oy); zoom 1.0 centers the image with a small margin."""
        fit = max(0.01, min((cw - 24) / iw, (ch - 24) / ih))
        zoom = max(1.0, self._result_zoom)
        scale = fit * zoom
        dw, dh = iw * scale, ih * scale
        if zoom <= 1.0001:
            ox, oy = (cw - dw) / 2.0, (ch - dh) / 2.0
            self._result_center = None
        else:
            cx, cy = self._result_center or (0.5, 0.5)
            ox = cw / 2.0 - cx * dw
            oy = ch / 2.0 - cy * dh
            if dw >= cw:
                ox = min(0.0, max(cw - dw, ox))
            else:
                ox = (cw - dw) / 2.0
            if dh >= ch:
                oy = min(0.0, max(ch - dh, oy))
            else:
                oy = (ch - dh) / 2.0
            self._result_center = ((cw / 2.0 - ox) / dw, (ch / 2.0 - oy) / dh)
        return fit, scale, ox, oy

    def _on_result_mousewheel(self, event):
        # Only zoom when the results tab is visible and the pointer is over the image.
        try:
            if self.notebook.index("current") != 1:
                return None
            if self._result_crop_pil is None:
                return "break"
            under = self.winfo_containing(event.x_root, event.y_root)
        except Exception:
            under = None
        if under is not None and under is not self.res_canvas:
            return None
        num = getattr(event, "num", None)
        if num == 4:
            steps = 1.0
        elif num == 5:
            steps = -1.0
        else:
            delta = getattr(event, "delta", 0)
            if not delta:
                return "break"
            steps = delta / 120.0
        steps = max(-5.0, min(5.0, steps))
        self._zoom_result_at(event.x, event.y, self.RESULT_ZOOM_STEP ** steps)
        return "break"

    def _zoom_result_at(self, x: float, y: float, factor: float):
        img = self._result_crop_pil
        if img is None:
            return
        iw, ih = img.size
        cw, ch = max(1, self.res_canvas.winfo_width()), max(1, self.res_canvas.winfo_height())
        if cw < 20 or ch < 20:
            return
        fit, scale, ox, oy = self._result_geometry(cw, ch, iw, ih)
        new_zoom = max(1.0, min(self.RESULT_MAX_ZOOM, self._result_zoom * factor))
        if abs(new_zoom - self._result_zoom) < 1e-4:
            return
        # Keep the image point under the cursor fixed while zooming.
        u = min(1.0, max(0.0, (x - ox) / (iw * scale)))
        v = min(1.0, max(0.0, (y - oy) / (ih * scale)))
        self._result_zoom = new_zoom
        if new_zoom <= 1.0:
            self._result_center = None
        else:
            new_scale = fit * new_zoom
            self._result_center = (
                (cw / 2.0 - (x - u * iw * new_scale)) / (iw * new_scale),
                (ch / 2.0 - (y - v * ih * new_scale)) / (ih * new_scale),
            )
        self._draw_result_canvas()

    # ------------------------------------------------------------------ suspect navigation / quick edit
    @staticmethod
    def _is_suspect_line(ln) -> bool:
        status = getattr(ln, "status", "")
        if status == "suspect":
            return True
        return (not status) and ln.score < 0.7

    def _suspect_positions(self):
        """Return sorted [(page0, line1), ...] for suspect / unreviewed low-confidence rows."""
        positions = []
        for p in sorted(self.results.keys()):
            res = self.results[p]
            for i, ln in enumerate(res.lines, 1):
                if self._is_suspect_line(ln):
                    positions.append((p, i))
        return positions

    def _select_result_line(self, line_no: int):
        self._selected_line = line_no
        iid = str(line_no)
        if self.result_tree.exists(iid):
            self.result_tree.selection_set(iid)
            self.result_tree.focus(iid)
            self.result_tree.see(iid)
        self._update_result_detail()
        self._draw_result_canvas()
        self._auto_zoom_to_selected()

    def jump_suspect(self, step: int = 1):
        """Jump to next/previous suspect row (wraps around, across pages)."""
        if self.doc is None:
            return
        if self._edit_entry is not None:
            self._commit_result_edit()
        positions = self._suspect_positions()
        if not positions:
            self.status_var.set("ไม่พบจุดที่น่าสงสัย (แถวสีแดง หรือแถวที่ยังไม่ตรวจและความมั่นใจ < 0.7)")
            try:
                self.bell()
            except Exception:
                pass
            return
        cur = (self.current_page, self._selected_line or 0)
        if step >= 0:
            candidates = [pos for pos in positions if pos > cur]
            target = candidates[0] if candidates else positions[0]
        else:
            candidates = [pos for pos in positions if pos < cur]
            target = candidates[-1] if candidates else positions[-1]
        page, line_no = target
        if self.notebook.index("current") != 1:
            self.notebook.select(self.tab_results)
        if page != self.current_page:
            self.show_page(page)
        self._select_result_line(line_no)
        idx = positions.index(target) + 1
        self.status_var.set(
            "จุดที่น่าสงสัย #%d หน้า %d (%d/%d) · F8 ถัดไป · Shift+F8 ก่อนหน้า · F2/Enter แก้ไข"
            % (line_no, page + 1, idx, len(positions))
        )

    def _on_result_f8_next(self, _event=None):
        self.jump_suspect(1)
        return "break"

    def _on_result_f8_prev(self, _event=None):
        self.jump_suspect(-1)
        return "break"

    def _on_result_tree_edit_key(self, _event=None):
        if self._busy():
            return "break"
        sel = self.result_tree.selection()
        iid = sel[0] if sel else None
        if iid:
            self._start_result_edit(iid)
        return "break"

    # ------------------------------------------------------------------ inline edit
    def _on_result_tree_double_click(self, event):
        if self._busy():
            return
        if self.result_tree.identify_region(event.x, event.y) != "cell":
            return
        iid = self.result_tree.identify_row(event.y)
        col = self.result_tree.identify_column(event.x)
        if iid and col == "#2":
            self._start_result_edit(iid)

    def _start_result_edit(self, iid: str):
        if self._busy():
            return
        self._commit_result_edit()
        res = self.results.get(self.current_page)
        if res is None:
            return
        try:
            idx = int(iid) - 1
        except ValueError:
            return
        if not (0 <= idx < len(res.lines)):
            return
        bbox = self.result_tree.bbox(iid, "#2")
        if not bbox:
            return
        x, y, w, h = bbox
        self._edit_iid = iid
        self._edit_index = idx
        self._edit_var = tk.StringVar(value=res.lines[idx].text)
        entry = ttk.Entry(self.result_tree, textvariable=self._edit_var, font=("Segoe UI", 10))
        entry.place(x=x, y=y, width=max(w, 80), height=max(h, 22))
        entry.selection_range(0, "end")
        entry.icursor("end")
        entry.focus_set()
        entry.bind("<Return>", self._on_edit_commit_next_event)
        entry.bind("<KP_Enter>", self._on_edit_commit_next_event)
        entry.bind("<Shift-Return>", self._on_edit_commit_prev_event)
        entry.bind("<Shift-KP_Enter>", self._on_edit_commit_prev_event)
        entry.bind("<Escape>", self._on_edit_cancel_event)
        entry.bind("<FocusOut>", self._on_edit_focus_out)
        self._edit_entry = entry

    def _on_edit_commit_event(self, _event=None):
        self._commit_result_edit()
        return "break"

    def _on_edit_commit_next_event(self, _event=None):
        self._commit_result_edit(advance=1)
        return "break"

    def _on_edit_commit_prev_event(self, _event=None):
        self._commit_result_edit(advance=-1)
        return "break"

    def _on_edit_cancel_event(self, _event=None):
        self._cancel_result_edit()
        return "break"

    def _on_edit_focus_out(self, _event=None):
        self._commit_result_edit()

    def _commit_result_edit(self, advance: int = 0):
        entry, var, iid, idx = self._edit_entry, self._edit_var, self._edit_iid, self._edit_index
        if entry is None:
            return
        text = var.get().replace("\r", " ").replace("\n", " ").strip() if var is not None else ""
        self._edit_entry = None
        self._edit_var = None
        self._edit_iid = None
        self._edit_index = None
        try:
            entry.destroy()
        except Exception:
            pass
        res = self.results.get(self.current_page)
        if res is not None and idx is not None and 0 <= idx < len(res.lines):
            ln = res.lines[idx]
            if text and text != ln.text:
                ln.text = text
                ln.edited = True
                changed = True
                # Re-validate manually edited text if this row was already reviewed.
                if ln.status:
                    verdict = core.validate_tracking(text)
                    base = ln.original_text if ln.original_text is not None else ""
                    if verdict["ok"]:
                        ln.text = verdict["normalized"]
                        ln.status = "ok" if ln.text == base else "fixed"
                        ln.issues = ""
                        ln.candidates = []
                    elif ln.status == "discard":
                        ln.issues = ln.issues or "ไม่ใช่เลขพัสดุ"
                    else:
                        ln.status = "suspect"
                        ln.issues = ("check digit S10 ไม่ผ่าน" if verdict["format_ok"]
                                     else "รูปแบบไม่ใช่ 2 ตัวอักษร + 9 หลัก + TH")
                        ln.candidates = []
            else:
                changed = False
            if self.result_tree.exists(iid):
                self.result_tree.item(
                    iid,
                    values=(idx + 1, ln.text, self._line_status_label(ln), "%.2f" % ln.score),
                    tags=self._line_tags(ln),
                )
                self.result_tree.selection_set(iid)
                self.result_tree.focus(iid)
                self._selected_line = idx + 1
            if changed:
                self.status_var.set("แก้ไขบรรทัด %d แล้ว (หน้า %d)" % (idx + 1, self.current_page + 1))
                self._update_result_detail()
        try:
            self.result_tree.focus_set()
        except Exception:
            pass
        if advance:
            self.jump_suspect(advance)

    def _cancel_result_edit(self):
        entry = self._edit_entry
        self._edit_entry = None
        self._edit_var = None
        self._edit_iid = None
        self._edit_index = None
        if entry is not None:
            try:
                entry.destroy()
            except Exception:
                pass
            try:
                self.result_tree.focus_set()
            except Exception:
                pass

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
        n = sum(1 for r in self.results.values() for ln in r.lines
                if getattr(ln, "status", "") != "discard")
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
        if self.ai_running:
            ok = messagebox.askyesno("กำลังตรวจด้วย Gemini อยู่", "กำลังตรวจข้อความด้วย Gemini อยู่ ต้องการปิดโปรแกรมทันทีหรือไม่?\n(ผลที่ตรวจเสร็จแล้วบางส่วนจะหายไป)", parent=self)
            if not ok:
                return
            self.ai_cancel_event.set()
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
