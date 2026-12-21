"""PDF 水印清理工具 —— 界面层。

设计：以「纸」为主体。左侧与中栏是工具，右侧预览是主角。
签名交互是预览区的朱线对比：线左为清理后，线右为原件。
"""

from __future__ import annotations

import sys
import threading
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox

import tkinter as tk

from PIL import Image, ImageTk

APP_TITLE = "PDF 水印清理"

# ---- 色板：墨蓝 + 纸白 + 朱砂 ----
INK = "#0848AF"          # 主色 墨蓝
INK_DEEP = "#06377F"
INK_SOFT = "#E9F0FB"
PAPER = "#FFFFFF"
TABLE = "#F2F5F9"        # 台面
TEXT = "#1B2430"
TEXT_MUTED = "#6E7A8A"
LINE = "#DDE3EB"
VERMILION = "#B4472E"    # 强调：只标记「将被清理的部分」
VERMILION_SOFT = "#FBEEEB"
VERMILION_RGB = (180, 71, 46)

# ---- 字体 ----
sys.path.insert(0, str(Path(__file__).resolve().parent))
import wm_core

DISPLAY = "宋体"
BODY = "微软雅黑"


def _f(size: int, bold: bool = False, display: bool = False):
    family = DISPLAY if display else BODY
    weight = "bold" if bold else "normal"
    return (family, size, weight)


def rounded_rect(canvas: tk.Canvas, box, radius, fill, outline=None, width=1):
    """在 Canvas 上画圆角矩形（Tk 8.6 无原生圆角）。"""
    x0, y0, x1, y1 = box
    r = min(radius, (x1 - x0) / 2, (y1 - y0) / 2)
    if r <= 0:
        canvas.create_rectangle(box, fill=fill, outline=outline, width=width)
        return
    canvas.create_arc(x0, y0, x0 + 2 * r, y0 + 2 * r, start=90, extent=90,
                      style="pieslice", outline=fill, fill=fill)
    canvas.create_arc(x1 - 2 * r, y0, x1, y0 + 2 * r, start=0, extent=90,
                      style="pieslice", outline=fill, fill=fill)
    canvas.create_arc(x0, y1 - 2 * r, x0 + 2 * r, y1, start=180, extent=90,
                      style="pieslice", outline=fill, fill=fill)
    canvas.create_arc(x1 - 2 * r, y1 - 2 * r, x1, y1, start=270, extent=90,
                      style="pieslice", outline=fill, fill=fill)
    canvas.create_rectangle(x0 + r, y0, x1 - r, y1, fill=fill, outline=fill)
    canvas.create_rectangle(x0, y0 + r, x1, y1 - r, fill=fill, outline=fill)
    if outline and outline != fill:
        pass


class Card(tk.Canvas):
    """圆角卡片容器。"""

    def __init__(self, parent, radius=14, fill=PAPER, outline=LINE, **kw):
        super().__init__(parent, highlightthickness=0, bd=0, bg=parent["bg"], **kw)
        self.radius = radius
        self.fill = fill
        self.outline = outline
        self.bind("<Configure>", lambda e: self._redraw())

    def _redraw(self):
        self.delete("bg")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4 or h < 4:
            return
        rounded_rect(self, (1, 1, w - 2, h - 2), self.radius, self.fill,
                     self.outline, 1)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        win_w = min(1320, int(sw * 0.96))
        win_h = min(900, int(sh * 0.95))
        self.geometry(f"{win_w}x{win_h}")
        self.minsize(min(1024, win_w), min(660, win_h))
        self.configure(bg=TABLE)

        self.files: list[dict] = []
        self.active_file: int | None = None
        self.selection: dict[int, bool] = {}
        self.wm_selection: dict[tuple[int, int], bool] = {}
        self.current_page = 1
        self.split_ratio = 0.30      # 朱线位置：左侧为清理后
        self._busy = False
        self._before_img = None      # 原件图像
        self._after_img = None       # 清理后图像
        self._pdf_page_size = (595.0, 842.0)
        self._split_drag = False

        self._build_ui()

    # ================= 界面 =================

    def _build_ui(self):
        self.grid_rowconfigure(0, weight=0)
        self.grid_rowconfigure(1, weight=0)
        self.grid_rowconfigure(2, weight=1)
        self.grid_rowconfigure(3, weight=0)
        self.grid_columnconfigure(0, weight=1)

        # ---- 顶栏 ----
        head = tk.Frame(self, bg=TABLE)
        head.grid(row=0, column=0, sticky="ew", padx=30, pady=(16, 2))

        title_row = tk.Frame(head, bg=TABLE)
        title_row.pack(fill="x")
        tk.Label(title_row, text="水印清理", bg=TABLE, fg=INK,
                 font=_f(24, True, display=True)).pack(side="left")
        tk.Label(title_row, text="PDF", bg=TABLE, fg=VERMILION,
                 font=_f(11, True)).pack(side="left", padx=(10, 0), pady=(12, 0))
        tk.Label(
            title_row, text="把写进页面里的水印揭掉，正文和版式留在原处。",
            bg=TABLE, fg=TEXT_MUTED, font=_f(10),
        ).pack(side="left", padx=(16, 0), pady=(12, 0))

        # ---- 工具条 ----
        toolwrap = tk.Frame(self, bg=TABLE)
        toolwrap.grid(row=1, column=0, sticky="ew", padx=30, pady=(10, 0))

        self._pill_btn(toolwrap, "添加文件", self.add_files, primary=True)
        self._pill_btn(toolwrap, "导入文件夹", self.import_folder)
        self._pill_btn(toolwrap, "移除所选", self.remove_selected)
        self._pill_btn(toolwrap, "清空", self.clear_files)

        self.summary_var = tk.StringVar(value="还没有添加文件")
        tk.Label(toolwrap, textvariable=self.summary_var, bg=TABLE,
                 fg=TEXT_MUTED, font=_f(10)).pack(side="right")

        # ---- 主体：左两栏上下堆叠，右侧预览纵向贯通 ----
        body = tk.Frame(self, bg=TABLE)
        body.grid(row=2, column=0, sticky="nsew", padx=30, pady=(10, 0))
        body.grid_columnconfigure(0, weight=34, minsize=300)
        body.grid_columnconfigure(1, weight=66, minsize=480)
        body.grid_rowconfigure(0, weight=40)
        body.grid_rowconfigure(1, weight=60)

        self._build_queue(body, row=0)
        self._build_wm(body, row=1)
        self._build_stage(body, row=0, rowspan=2)

        # ---- 底栏 ----
        foot = tk.Frame(self, bg=TABLE)
        foot.grid(row=3, column=0, sticky="ew", padx=30, pady=(10, 12))

        self.out_var = tk.StringVar(value="")
        outbox = tk.Frame(foot, bg=TABLE)
        outbox.pack(side="left", fill="x", expand=True)
        tk.Label(outbox, text="保存到", bg=TABLE, fg=TEXT_MUTED,
                 font=_f(10)).pack(side="left", padx=(0, 8))
        self.out_entry = tk.Entry(
            outbox, textvariable=self.out_var, font=_f(10), relief="flat",
            bg=PAPER, fg=TEXT, insertbackground=TEXT,
            highlightthickness=1, highlightbackground=LINE,
            highlightcolor=INK,
        )
        self.out_entry.pack(side="left", fill="x", expand=True, padx=(10, 10), ipady=7)
        self._pill_btn(outbox, "选择", self.choose_outdir, small=True)

        self.status_var = tk.StringVar(value="")
        tk.Label(foot, textvariable=self.status_var, bg=TABLE,
                 fg=TEXT_MUTED, font=_f(9)).pack(side="left", padx=(14, 0))

        self.clean_btn = tk.Label(
            foot, text="开始清理", bg=INK, fg=PAPER, font=_f(12, True),
            padx=30, pady=10, cursor="hand2",
        )
        self.clean_btn.pack(side="right", padx=(18, 0))
        self.clean_btn.bind("<Button-1>", lambda e: self.clean())
        self.clean_btn.bind("<Enter>", lambda e: self._hover_on(self.clean_btn))
        self.clean_btn.bind("<Leave>", lambda e: self._hover_off(self.clean_btn))
        self._set_clean_enabled(False)

    def _pill_btn(self, parent, text, cmd, primary=False, small=False):
        bg = INK if primary else PAPER
        fg = PAPER if primary else INK_DEEP
        pad_x = 16 if small else 18
        pad_y = 6 if small else 7
        btn = tk.Label(
            parent, text=text, bg=bg, fg=fg,
            font=_f(10, True) if primary else _f(10),
            padx=pad_x, pady=pad_y, cursor="hand2",
        )
        btn.pack(side="left" if parent is not self._tool_right else "right",
                 padx=(0, 8))
        btn.bind("<Button-1>", lambda e: cmd())
        return btn

    _tool_right = None

    def _hover_on(self, widget):
        if widget is self.clean_btn:
            widget.configure(bg=INK_DEEP)

    def _hover_off(self, widget):
        if widget is self.clean_btn:
            widget.configure(bg=INK if self._clean_ready else "#A9B6C6")

    _clean_ready = False

    def _set_clean_enabled(self, enabled: bool):
        self._clean_ready = enabled
        self.clean_btn.configure(bg=INK if enabled else "#A9B6C6",
                                 cursor="hand2" if enabled else "arrow")

    # ---- 左栏：文件队列 ----

    def _build_queue(self, parent, row=0):
        col = tk.Frame(parent, bg=TABLE)
        col.grid(row=row, column=0, sticky="nsew", padx=(0, 12), pady=(0, 12))

        bar = tk.Frame(col, bg=TABLE)
        bar.pack(fill="x", pady=(0, 8))
        tk.Label(bar, text="文件", bg=TABLE, fg=TEXT, font=_f(12, True)).pack(side="left")
        tk.Label(bar, text="勾选即处理", bg=TABLE, fg=TEXT_MUTED,
                 font=_f(9)).pack(side="left", padx=(8, 0))

        card = Card(col, radius=14)
        card.pack(fill="both", expand=True)
        inner = tk.Frame(card, bg=PAPER)

        self.file_list = tk.Listbox(
            inner, activestyle="none", borderwidth=0, highlightthickness=0,
            font=_f(10), selectbackground=INK_SOFT, selectforeground=TEXT,
            bg=PAPER, fg=TEXT, relief="flat",
        )
        self.file_list.pack(fill="both", expand=True, padx=(12, 8), pady=(10, 12))
        self.file_list.bind("<<ListboxSelect>>", self.on_file_select)
        self.file_list.bind("<Button-1>", self._on_file_click, add="+")

        self._bind_card(card, inner)

    def _bind_card(self, card, inner):
        win = card.create_window(0, 0, window=inner, anchor="nw")

        def on_conf(_e):
            card.coords(win, 0, 0)
            card.itemconfigure(
                win, width=card.winfo_width(), height=card.winfo_height()
            )
        card.bind("<Configure>", on_conf, add="+")

    # ---- 中栏：水印清单 ----

    def _build_wm(self, parent, row=1):
        col = tk.Frame(parent, bg=TABLE)
        col.grid(row=row, column=0, sticky="nsew", padx=(0, 12))

        bar = tk.Frame(col, bg=TABLE)
        bar.pack(fill="x", pady=(0, 8))
        tk.Label(bar, text="水印", bg=TABLE, fg=TEXT, font=_f(12, True)).pack(side="left")
        tk.Label(bar, textvariable=tk.StringVar(value=""), bg=TABLE).pack(side="left")
        tk.Button(
            bar, text="全不选", command=lambda: self.select_all_wm(False),
            relief="flat", bg=PAPER, fg=INK_DEEP, font=_f(9),
            padx=8, pady=2, cursor="hand2", bd=0, highlightthickness=0,
        ).pack(side="right")
        tk.Button(
            bar, text="全选", command=lambda: self.select_all_wm(True),
            relief="flat", bg=PAPER, fg=INK_DEEP, font=_f(9),
            padx=8, pady=2, cursor="hand2", bd=0, highlightthickness=0,
        ).pack(side="right", padx=(0, 6))

        card = Card(col, radius=14)
        card.pack(fill="both", expand=True)
        inner = tk.Frame(card, bg=PAPER)

        self.wm_list = tk.Listbox(
            inner, activestyle="none", borderwidth=0, highlightthickness=0,
            font=_f(9), selectbackground=VERMILION_SOFT, selectforeground=TEXT,
            bg=PAPER, fg=TEXT, relief="flat",
        )
        self.wm_list.pack(fill="both", expand=True, padx=(12, 8), pady=(10, 6))
        self.wm_list.bind("<<ListboxSelect>>", self.on_wm_select)
        self.wm_list.bind("<Button-1>", self._on_wm_click, add="+")

        self.info_label = tk.Label(
            inner, text="添加文件后自动检测每一页", bg=PAPER, fg=TEXT_MUTED,
            font=_f(9), anchor="w", justify="left",
        )
        self.info_label.pack(fill="x", padx=12, pady=(2, 12))

        self._bind_card(card, inner)

    # ---- 右栏：预览与朱线对比 ----

    def _build_stage(self, parent, row=0, rowspan=1):
        col = tk.Frame(parent, bg=TABLE)
        col.grid(row=row, column=1, sticky="nsew", rowspan=rowspan)

        bar = tk.Frame(col, bg=TABLE)
        bar.pack(fill="x", pady=(0, 8))
        tk.Label(bar, text="预览", bg=TABLE, fg=TEXT, font=_f(12, True)).pack(side="left")
        self.page_var = tk.StringVar(value="—")
        tk.Label(bar, textvariable=self.page_var, bg=TABLE, fg=TEXT_MUTED,
                 font=_f(10)).pack(side="left", padx=(10, 0))

        tk.Button(
            bar, text="下一页", command=lambda: self.turn_page(1), relief="flat",
            bg=PAPER, fg=INK_DEEP, font=_f(9), padx=10, pady=2,
            cursor="hand2", bd=0, highlightthickness=0,
        ).pack(side="right")
        tk.Button(
            bar, text="上一页", command=lambda: self.turn_page(-1), relief="flat",
            bg=PAPER, fg=INK_DEEP, font=_f(9), padx=10, pady=2,
            cursor="hand2", bd=0, highlightthickness=0,
        ).pack(side="right", padx=(0, 6))
        tk.Label(
            bar, text="左侧清理后 · 右侧原件", bg=TABLE, fg=VERMILION, font=_f(9),
        ).pack(side="right", padx=(0, 14))

        self.stage_wrap = tk.Frame(col, bg=PAPER, highlightthickness=1,
                                   highlightbackground=LINE, bd=0)
        self.stage_wrap.pack(fill="both", expand=True)
        pad = tk.Frame(self.stage_wrap, bg=PAPER)
        pad.pack(fill="both", expand=True, padx=10, pady=10)
        self.stage = tk.Canvas(pad, bg=PAPER, highlightthickness=0, bd=0)
        self.stage.pack(fill="both", expand=True)
        self.stage.bind("<Configure>", lambda e: self._draw_stage())
        self.stage.bind("<ButtonPress-1>", self._on_stage_down)
        self.stage.bind("<B1-Motion>", self._on_stage_move)
        self.stage.bind("<ButtonRelease-1>", lambda e: setattr(self, "_split_drag", False))
        self.stage.bind("<MouseWheel>", lambda e: self.turn_page(-1 if e.delta > 0 else 1))

    # ================= 绘制 =================

    def _draw_stage(self):
        st = self.stage
        st.delete("all")
        w, h = st.winfo_width(), st.winfo_height()
        if w < 60 or h < 60:
            return

        if self.active_file is None or self._before_img is None:
            self._draw_empty_stage(w, h)
            return

        img_w, img_h = self._before_img.size
        ratio = min((w - 24) / img_w, (h - 20) / img_h)
        disp_w, disp_h = int(img_w * ratio), int(img_h * ratio)
        ox = (w - disp_w) // 2
        oy = (h - disp_h) // 2

        # 纸张阴影
        st.create_rectangle(ox + 5, oy + 7, ox + disp_w + 5, oy + disp_h + 7,
                            fill="#D7DDE6", outline="", tags="page")
        # 原件（右）与清理后（左）合成
        split_x = int(ox + disp_w * self.split_ratio)
        after = self._after_img.resize((disp_w, disp_h), Image.LANCZOS)
        before = self._before_img.resize((disp_w, disp_h), Image.LANCZOS)

        composed = Image.new("RGB", (disp_w, disp_h))
        composed.paste(before, (0, 0))
        left = after.crop((0, 0, max(1, split_x - ox), disp_h))
        composed.paste(left, (0, 0))
        self._stage_photo = ImageTk.PhotoImage(composed)
        st.create_image(ox, oy, image=self._stage_photo, anchor="nw", tags="page")
        # 纸张边框
        st.create_rectangle(ox, oy, ox + disp_w, oy + disp_h,
                            outline=LINE, width=1, tags="page")

        # 朱线
        st.create_line(split_x, oy, split_x, oy + disp_h,
                       fill=VERMILION, width=3, tags="split")
        # 抓手
        grip_y = oy + disp_h / 2
        st.create_oval(split_x - 13, grip_y - 13, split_x + 13, grip_y + 13,
                       fill=VERMILION, outline=PAPER, width=2, tags="split")
        st.create_line(split_x - 5, grip_y, split_x + 5, grip_y,
                       fill=PAPER, width=2, tags="split")
        st.create_line(split_x - 2, grip_y - 3, split_x - 5, grip_y,
                       fill=PAPER, width=2, tags="split")
        st.create_line(split_x - 2, grip_y + 3, split_x - 5, grip_y,
                       fill=PAPER, width=2, tags="split")
        st.create_line(split_x + 2, grip_y - 3, split_x + 5, grip_y,
                       fill=PAPER, width=2, tags="split")
        st.create_line(split_x + 2, grip_y + 3, split_x + 5, grip_y,
                       fill=PAPER, width=2, tags="split")
        # 提示
        if disp_h > 260:
            st.create_text(
                split_x, oy + disp_h - 14,
                text="拖动对比", fill=VERMILION, font=_f(8), tags="split",
            )
        st.tag_bind("split", "<ButtonPress-1>", self._on_stage_down)
        st.tag_bind("split", "<B1-Motion>", self._on_stage_move)

        # 朱色虚框标出将被清理的水印（画在最上层，不受缩放影响）
        self._canvas_marks(ox, oy, disp_w, disp_h, split_x)

    def _canvas_marks(self, ox, oy, disp_w, disp_h, split_x):
        """在画布上用朱色虚框标出将被清理的水印。"""
        if self.active_file is None or self._before_img is None:
            return
        st = self.stage
        # cand.bbox 是 PDF 点坐标（原点左上），需要按显示尺寸换算
        page_w = self._pdf_page_size[0]
        page_h = self._pdf_page_size[1]
        sx = disp_w / page_w
        sy = disp_h / page_h
        dash, gap = 5, 5
        lw = 1
        for report in self.files[self.active_file]["reports"]:
            for cand in report.candidates:
                if cand.page_number != self.current_page or not cand.bbox:
                    continue
                x0, y0, x1, y1 = cand.bbox
                bx0 = ox + x0 * sx
                by0 = oy + y0 * sy
                bx1 = ox + x1 * sx
                by1 = oy + y1 * sy
                # 只在朱线右侧（原件侧）铺一层很淡的朱色
                mark_x0 = max(bx0, split_x)
                if mark_x0 < bx1 - 2:
                    st.create_rectangle(
                        mark_x0, by0, bx1, by1, fill="#B4472E",
                        outline="", stipple="gray12", tags="mark",
                    )
                # 四边虚线
                x = bx0
                while x < bx1:
                    st.create_line(x, by0, min(x + dash, bx1), by0,
                                   fill=VERMILION, width=lw, tags="mark")
                    st.create_line(x, by1, min(x + dash, bx1), by1,
                                   fill=VERMILION, width=lw, tags="mark")
                    x += dash + gap
                y = by0
                while y < by1:
                    st.create_line(bx0, y, bx0, min(y + dash, by1),
                                   fill=VERMILION, width=lw, tags="mark")
                    st.create_line(bx1, y, bx1, min(y + dash, by1),
                                   fill=VERMILION, width=lw, tags="mark")
                    y += dash + gap
                # 四角实线，加重视觉（长度不超过框边的一半）
                arm = min(11, max(3, int(min(bx1 - bx0, by1 - by0) / 2)))
                lw2 = 2
                for cx, cy, dx, dy in (
                    (bx0, by0, 1, 1), (bx1, by0, -1, 1),
                    (bx0, by1, 1, -1), (bx1, by1, -1, -1),
                ):
                    st.create_line(cx, cy, cx + dx * arm, cy,
                                   fill=VERMILION, width=lw2, tags="mark")
                    st.create_line(cx, cy, cx, cy + dy * arm,
                                   fill=VERMILION, width=lw2, tags="mark")
                # 标签：贴在框内顶部，白底衬托
                label = (cand.text or "水印")[:12]
                tx, ty = bx0 + 4, by0 + 4
                pad = 3
                st.create_rectangle(
                    tx - pad, ty - pad, tx + 8 * len(label) + pad, ty + 13,
                    fill=PAPER, outline="", tags="mark",
                )
                st.create_text(
                    tx, ty, text=label, anchor="nw",
                    fill=VERMILION, font=_f(8), tags="mark",
                )

    def _draw_empty_stage(self, w, h):
        cx, cy = w / 2, h / 2 - 10
        self.stage.create_text(
            cx, cy - 26, text="还没有预览", fill=TEXT_MUTED,
            font=_f(13, True, display=True),
        )
        self.stage.create_text(
            cx, cy + 8, text="添加 PDF 后在这里对比原件与清理结果",
            fill=TEXT_MUTED, font=_f(10),
        )

    def _on_stage_down(self, event):
        if self.active_file is None:
            return
        self._split_drag = True
        self._on_stage_move(event)

    def _on_stage_move(self, event):
        if not self._split_drag:
            return
        w = self.stage.winfo_width()
        if w <= 0:
            return
        self.split_ratio = max(0.05, min(0.95, event.x / w))
        self._draw_stage()

    # ================= 行为 =================

    def add_files(self):
        paths = filedialog.askopenfilenames(
            title="选择 PDF 文件（可多选）",
            filetypes=[("PDF 文件", "*.pdf")],
        )
        if paths:
            self._add_paths([Path(p) for p in paths])

    def import_folder(self):
        folder = filedialog.askdirectory(title="选择包含 PDF 的文件夹")
        if not folder:
            return
        paths = sorted(Path(folder).glob("*.pdf"))
        if not paths:
            messagebox.showinfo("没有 PDF", "这个文件夹里没有找到 PDF 文件。")
            return
        self._add_paths(paths)

    def _add_paths(self, paths):
        existing = {str(it["path"].resolve()) for it in self.files}
        new = [p for p in paths if str(p.resolve()) not in existing]
        if not new:
            return
        if not self.out_var.get().strip():
            self.out_var.set(str(new[0].parent / "无水印"))

        entries = []
        for path in new:
            entry = {"path": path, "reports": [], "status": "pending", "error": ""}
            self.files.append(entry)
            entries.append(entry)

        self._refresh_all()
        self.status_var.set(f"正在检测 {len(new)} 个文件…")
        self.update_idletasks()

        def worker():
            for entry in entries:
                try:
                    entry["reports"] = wm_core.analyze_document(entry["path"])
                    entry["status"] = "ready"
                except Exception as exc:
                    entry["status"] = "error"
                    entry["error"] = str(exc)
            self.after(0, self._on_scan_done)

        threading.Thread(target=worker, daemon=True).start()

    def _on_scan_done(self):
        if self.active_file is None and self.files:
            self.active_file = 0
        self._refresh_all()
        if self.active_file is not None:
            self._load_preview(self.active_file)
        total = self._total_wm()
        self.status_var.set(f"检测完成，共 {len(self.files)} 个文件、{total} 处水印")
        self._set_clean_enabled(total > 0)

    def _total_wm(self) -> int:
        return sum(len(r.candidates) for it in self.files for r in it["reports"])

    def _refresh_all(self):
        # 文件队列
        self.file_list.delete(0, "end")
        for i, it in enumerate(self.files):
            mark = "☑" if self.selection.get(i, True) else "☐"
            pages = len(it["reports"])
            wm = sum(len(r.candidates) for r in it["reports"])
            if it["status"] == "error":
                tag = "读取失败"
            elif it["status"] == "done":
                tag = "已处理"
            elif pages:
                tag = f"{pages}页 · {wm}处"
            else:
                tag = "检测中"
            self.file_list.insert("end", f"{mark}  {it['path'].name}    {tag}")

        # 汇总
        checked = sum(1 for i in range(len(self.files)) if self.selection.get(i, True))
        total = self._total_wm()
        if self.files:
            self.summary_var.set(f"{len(self.files)} 个文件 · 已选 {checked} · {total} 处水印")
        else:
            self.summary_var.set("还没有添加文件")

        # 水印清单
        self._rebuild_wm()

    def _rebuild_wm(self):
        self.wm_list.delete(0, "end")
        if self.active_file is None:
            return
        idx = 0
        for report in self.files[self.active_file]["reports"]:
            for cand in report.candidates:
                mark = "☑" if self.wm_selection.get((self.active_file, idx), True) else "☐"
                self.wm_list.insert(
                    "end",
                    f"{mark}  第{cand.page_number}页   {cand.text or '(无文本)'}",
                )
                idx += 1

    def _refresh_info(self, idx: int | None = None):
        if self.active_file is None:
            self.info_label.configure(text="添加文件后自动检测每一页")
            return
        it = self.files[self.active_file]
        if it["status"] == "error":
            self.info_label.configure(text=f"读取失败：{it['error']}")
            return
        cands = [c for r in it["reports"] for c in r.candidates]
        if not cands:
            self.info_label.configure(
                text="没有识别到文字水印。若水印是图片或扫描件，本工具不适用。"
            )
            return
        if idx is None:
            pages = len(it["reports"])
            self.info_label.configure(
                text=f"{pages} 页里共 {len(cands)} 处，默认全部清理。"
            )
            return
        c = cands[idx]
        c = cands[idx]
        if c.font == "image":
            self.info_label.configure(
                text=f"第{c.page_number}页 · 图片水印 · " + "、".join(c.reasons)
            )
        elif c.font == "annotation":
            self.info_label.configure(
                text=f"第{c.page_number}页 · 注释水印 · " + "、".join(c.reasons)
            )
        else:
            self.info_label.configure(
                text=f"第{c.page_number}页 · {c.color_hex} · 透明度{c.opacity:.2f} · "
                     f"字号{c.size:.0f} · 旋转{c.rotation:.0f}°"
            )

    def _load_preview(self, idx: int):
        it = self.files[idx]
        if not it["reports"]:
            self._before_img = None
            self._after_img = None
            self._draw_stage()
            return
        try:
            from PIL import Image

            import pymupdf

            with pymupdf.open(it["path"]) as _doc:
                page_rect = _doc[self.current_page - 1].rect
            self._pdf_page_size = (page_rect.width, page_rect.height)

            pix_b = wm_core.render_page(it["path"], self.current_page, 110)
            self._before_img = Image.frombytes(
                "RGB", (pix_b.width, pix_b.height), pix_b.samples
            )
            targets = []
            for r in it["reports"]:
                for c in r.candidates:
                    if c.page_number != self.current_page:
                        continue
                    targets.extend(
                        (c.page_number, s, e) for s, e in c.all_blocks()
                    )
            if targets:
                import tempfile

                tmp = Path(tempfile.gettempdir()) / "_wm_clean_preview.pdf"
                wm_core.remove_watermarks(it["path"], tmp, targets)
                pix_a = wm_core.render_page(tmp, self.current_page, 110)
                self._after_img = Image.frombytes(
                    "RGB", (pix_a.width, pix_a.height), pix_a.samples
                )
            else:
                self._after_img = self._before_img.copy()
        except Exception:
            self._before_img = None
            self._after_img = None
        self.page_var.set(f"第 {self.current_page} / {len(it['reports'])} 页")
        self._auto_split()
        self._draw_stage()

    def _auto_split(self):
        """把朱线放到当前页水印最密集的位置，让对比一眼可见。"""
        if self.active_file is None:
            return
        it = self.files[self.active_file]
        boxes = [
            c.bbox for r in it["reports"] for c in r.candidates
            if c.page_number == self.current_page and c.bbox
        ]
        if not boxes or self._before_img is None:
            return
        centers = [(b[0] + b[2]) / 2 for b in boxes]
        center = sorted(centers)[len(centers) // 2]
        page_w = self._pdf_page_size[0] if self._pdf_page_size else 1.0
        ratio = center / max(1.0, page_w)
        self.split_ratio = max(0.12, min(0.88, ratio))

    # ---- 事件 ----

    def _on_file_click(self, event):
        idx = self.file_list.nearest(event.y)
        if idx < 0:
            return
        if event.x < 30:
            self.selection[idx] = not self.selection.get(idx, True)
            self._refresh_all()
            return
        self.file_list.selection_clear(0, "end")
        self.file_list.selection_set(idx)
        self.file_list.event_generate("<<ListboxSelect>>")

    def on_file_select(self, _e=None):
        sel = self.file_list.curselection()
        if not sel:
            return
        self.active_file = int(sel[0])
        self.current_page = 1
        self._rebuild_wm()
        self._refresh_info()
        self._load_preview(self.active_file)

    def _on_wm_click(self, event):
        if self.active_file is None:
            return
        idx = self.wm_list.nearest(event.y)
        if idx < 0:
            return
        if event.x < 30:
            self.wm_selection[(self.active_file, idx)] = not self.wm_selection.get(
                (self.active_file, idx), True
            )
            self._rebuild_wm()
            self._load_preview(self.active_file)
            return
        self.wm_list.selection_clear(0, "end")
        self.wm_list.selection_set(idx)
        self.wm_list.event_generate("<<ListboxSelect>>")

    def on_wm_select(self, _e=None):
        sel = self.wm_list.curselection()
        if not sel or self.active_file is None:
            return
        idx = int(sel[0])
        cands = [c for r in self.files[self.active_file]["reports"] for c in r.candidates]
        if idx < len(cands):
            self.current_page = cands[idx].page_number
            self._refresh_info(idx)
            self._load_preview(self.active_file)

    def select_all_wm(self, value: bool):
        if self.active_file is None:
            return
        cands = [c for r in self.files[self.active_file]["reports"] for c in r.candidates]
        for i in range(len(cands)):
            self.wm_selection[(self.active_file, i)] = value
        self._rebuild_wm()
        self._load_preview(self.active_file)

    def turn_page(self, delta: int):
        if self.active_file is None:
            return
        pages = len(self.files[self.active_file]["reports"])
        if not pages:
            return
        self.current_page = min(max(1, self.current_page + delta), pages)
        self._load_preview(self.active_file)

    def remove_selected(self):
        sel = list(self.file_list.curselection())
        if not sel:
            messagebox.showinfo("未选择", "请先在队列中选中要移除的文件。")
            return
        for idx in reversed(sel):
            self.files.pop(idx)
        self.selection.clear()
        self.wm_selection.clear()
        self.active_file = 0 if self.files else None
        self._refresh_all()
        self._load_preview(self.active_file) if self.active_file is not None else None
        self._set_clean_enabled(self._total_wm() > 0)

    def clear_files(self):
        if not self.files:
            return
        if not messagebox.askyesno("清空", "确定清空文件队列吗？"):
            return
        self.files.clear()
        self.selection.clear()
        self.wm_selection.clear()
        self.active_file = None
        self.out_var.set("")
        self._before_img = self._after_img = None
        self._refresh_all()
        self._draw_stage()
        self.page_var.set("—")
        self._set_clean_enabled(False)
        self.status_var.set("")

    def choose_outdir(self):
        folder = filedialog.askdirectory(title="选择保存目录")
        if folder:
            self.out_var.set(folder)

    # ---- 清理 ----

    def clean(self):
        if self._busy or not self._clean_ready:
            return
        outdir = self.out_var.get().strip()
        if not outdir:
            messagebox.showinfo("先选保存位置", "请指定清理后文件的保存目录。")
            return
        jobs = []
        for i, it in enumerate(self.files):
            if not self.selection.get(i, True) or it["status"] == "error":
                continue
            cands = [c for r in it["reports"] for c in r.candidates]
            targets = []
            for j, c in enumerate(cands):
                if not self.wm_selection.get((i, j), True):
                    continue
                targets.extend(
                    (c.page_number, s, e) for s, e in c.all_blocks()
                )
            if targets:
                jobs.append((i, it, targets))
        if not jobs:
            messagebox.showinfo("没有可清理的内容", "所选文件里没有勾选任何水印。")
            return

        self._busy = True
        self._set_clean_enabled(False)
        self.status_var.set(f"正在清理 {len(jobs)} 个文件…")
        self.update_idletasks()

        def worker():
            results = []
            for i, it, targets in jobs:
                src = it["path"]
                dst = Path(outdir) / f"{src.stem}_无水印.pdf"
                n = 1
                while dst.exists() and n < 1000:
                    dst = Path(outdir) / f"{src.stem}_无水印_{n}.pdf"
                    n += 1
                try:
                    Path(outdir).mkdir(parents=True, exist_ok=True)
                    removed, _ = wm_core.remove_watermarks(src, dst, targets)
                    results.append((src.name, removed, ""))
                except Exception as exc:
                    results.append((src.name, 0, str(exc)))
            self.after(0, self._on_done, results, outdir)

        threading.Thread(target=worker, daemon=True).start()

    def _on_done(self, results, outdir):
        self._busy = False
        ok = sum(1 for _, r, _ in results if r > 0)
        removed = sum(r for _, r, _ in results)
        failed = [(n, e) for n, r, e in results if r == 0]
        for i, it in enumerate(self.files):
            for name, r, _ in results:
                if r > 0 and it["path"].name == name:
                    it["status"] = "done"
        self._refresh_all()
        self._set_clean_enabled(self._total_wm() > 0)

        lines = [f"清理了 {ok} 个文件，共 {removed} 处水印。", "", f"保存在：{outdir}"]
        if failed:
            lines += ["", "未处理："] + [f"  {n}：{e}" for n, e in failed[:10]]
        messagebox.showinfo("完成", "\n".join(lines))
        self.status_var.set(f"完成：{ok} 个文件，{removed} 处水印")


def run_cli(argv: list[str]) -> int:
    """命令行模式：单文件或整个文件夹批量处理。"""
    import argparse

    parser = argparse.ArgumentParser(
        prog="PDF水印清理", description="清除 PDF 内容流中的文字水印"
    )
    parser.add_argument("--cli", action="store_true")
    parser.add_argument("input", nargs="?")
    parser.add_argument("-o", "--output")
    parser.add_argument("--report")
    args = parser.parse_args(argv)

    if not args.input or not args.output:
        return 2

    src, dst = Path(args.input), Path(args.output)
    lines: list[str] = []

    def handle_one(source: Path, target: Path):
        reports = wm_core.analyze_document(source)
        targets = []
        for r in reports:
            for c in r.candidates:
                targets.extend(
                    (c.page_number, s, e) for s, e in c.all_blocks()
                )
        target.parent.mkdir(parents=True, exist_ok=True)
        if not targets:
            import shutil

            shutil.copyfile(source, target)
            return True, f"{source.name}: 未检测到水印，已原样复制"
        removed, _ = wm_core.remove_watermarks(source, target, targets)
        return removed > 0, f"{source.name}: {len(reports)}页，清理 {removed} 处"

    final_ok = True
    try:
        if src.is_dir():
            files = sorted(src.glob("*.pdf"))
            dst.mkdir(parents=True, exist_ok=True)
            ok = 0
            for f in files:
                try:
                    success, msg = handle_one(f, dst / f"{f.stem}_无水印.pdf")
                    lines.append(("完成 " if success else "跳过 ") + msg)
                    ok += int(success)
                except Exception as exc:
                    lines.append(f"失败 {f.name}: {exc}")
            lines += ["", f"共 {len(files)} 个文件，成功 {ok} 个", f"输出目录：{dst}"]
            final_ok = ok > 0 or not files
        else:
            success, msg = handle_one(src, dst)
            lines.append(("完成 " if success else "跳过 ") + msg)
            final_ok = success
    except Exception as exc:
        lines.append("处理失败：" + str(exc))
        final_ok = False

    text = "\n".join(lines)
    if args.report:
        Path(args.report).write_text(text, encoding="utf-8")
    else:
        try:
            sys.stdout.write(text + "\n")
        except Exception:
            pass
    return 0 if final_ok else 1


def main():
    argv = sys.argv[1:]
    if "--cli" in argv:
        sys.exit(run_cli(argv))
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
