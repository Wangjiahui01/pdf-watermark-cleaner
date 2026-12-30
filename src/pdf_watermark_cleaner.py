"""PDF 水印清理工具 —— 界面层。

设计：以「纸」为主体。左侧与中栏是工具，右侧预览是主角。
签名交互是预览区的朱线对比：线左为清理后，线右为原件。
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import threading
import unicodedata
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox

import tkinter as tk

from PIL import Image, ImageTk

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD

    _TK_BASE = TkinterDnD.Tk
    _DND_AVAILABLE = True
except Exception:  # 未安装拖放组件时仍可使用按钮添加文件
    DND_FILES = None
    TkinterDnD = None
    _TK_BASE = tk.Tk
    _DND_AVAILABLE = False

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


def parse_drop_data(data: str) -> list[Path]:
    """解析 tkdnd 的 Tcl 列表数据（支持空格路径、花括号和多个文件）。"""
    text = (data or "").strip()
    if not text:
        return []
    items: list[str] = []
    buf: list[str] = []
    depth = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "{":
            depth += 1
            if depth > 1:
                buf.append(ch)
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth > 0:
                    buf.append(ch)
            else:
                buf.append(ch)
        elif ch.isspace() and depth == 0:
            if buf:
                items.append("".join(buf))
                buf = []
        elif ch == "\\" and depth == 0 and i + 1 < n and text[i + 1] in ' \t{}"\\':
            buf.append(text[i + 1])
            i += 1
        else:
            buf.append(ch)
        i += 1
    if buf:
        items.append("".join(buf))
    return [Path(item) for item in items if item.strip()]


def collect_pdf_paths(paths) -> list[Path]:
    """把拖入的文件/文件夹展开为去重后的 PDF 文件列表。"""
    result: list[Path] = []
    seen: set[str] = set()

    def add(path: Path):
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        key = str(resolved).casefold()
        if key in seen:
            return
        seen.add(key)
        result.append(resolved)

    for raw in paths:
        try:
            path = Path(raw).expanduser()
        except Exception:
            continue
        try:
            if path.is_dir():
                for child in sorted(path.iterdir()):
                    try:
                        if child.is_file() and child.suffix.lower() == ".pdf":
                            add(child)
                    except OSError:
                        continue
            elif path.is_file() and path.suffix.lower() == ".pdf":
                add(path)
        except OSError:
            continue
    return result


def _work_area(root) -> tuple[int, int, int, int]:
    """返回 Windows 桌面可用工作区 (left, top, width, height)，避开任务栏。"""
    try:
        import ctypes

        class _Rect(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        rect = _Rect()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            width = rect.right - rect.left
            height = rect.bottom - rect.top
            if width > 300 and height > 300:
                return rect.left, rect.top, width, height
    except Exception:
        pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def _shorten_name(name: str, limit: int = 42) -> str:
    """按显示宽度截断过长文件名，保留开头、结尾和扩展名。"""
    def width(text: str) -> int:
        return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F", "A") else 1 for ch in text)

    if width(name) <= limit:
        return name
    tail_budget = 14
    head_budget = max(8, limit - tail_budget - 1)
    head = ""
    for ch in name:
        if width(head + ch) > head_budget:
            break
        head += ch
    tail = ""
    for ch in reversed(name):
        if width(ch + tail) > tail_budget:
            break
        tail = ch + tail
    return head + "…" + tail


def _kind_label(cand) -> str:
    kind = getattr(cand, "kind", "") or ""
    if not kind:
        if cand.font == "image":
            kind = "image"
        elif cand.font == "annotation":
            kind = "annotation"
        elif cand.font == "ocg":
            kind = "ocg"
        elif cand.font == "vector":
            kind = "vector"
        else:
            kind = "text"
    return {
        "text": "文字",
        "image": "图片",
        "annotation": "注释",
        "ocg": "图层",
        "vector": "矢量",
    }.get(kind, "水印")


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


class App(_TK_BASE):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        work_x, work_y, work_w, work_h = _work_area(self)
        frame_w, frame_h = 16, 40
        win_w = min(1320, max(940, work_w - frame_w - 24))
        win_h = min(900, max(520, work_h - frame_h - 16))
        pos_x = work_x + max(0, (work_w - win_w - frame_w) // 2)
        pos_y = work_y + max(0, (work_h - win_h - frame_h) // 2)
        self.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.minsize(min(1000, win_w), min(520, win_h))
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
        self.last_dir = ""
        self._drop_ready = False

        self._build_ui()
        self._setup_dnd()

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
            title_row, text="拖入 PDF 自动识别文字、图片、图层与矢量水印，正文和版式留在原处。",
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
        tk.Label(toolwrap, text="拖入 PDF 即可添加", bg=TABLE,
                 fg=VERMILION, font=_f(9)).pack(side="right", padx=(0, 14))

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

        tk.Label(foot, text="保存方式", bg=TABLE, fg=TEXT_MUTED,
                 font=_f(10)).pack(side="left", padx=(0, 8))
        tk.Label(foot, text="清理完成后选择保存地址", bg=TABLE, fg=TEXT,
                 font=_f(10)).pack(side="left", padx=(0, 12))

        self.status_var = tk.StringVar(value="")
        tk.Label(foot, textvariable=self.status_var, bg=TABLE,
                 fg=TEXT_MUTED, font=_f(9)).pack(side="left", padx=(8, 0))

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
        self.queue_inner = inner

        list_wrap = tk.Frame(inner, bg=PAPER)
        list_wrap.pack(fill="both", expand=True, padx=(12, 4), pady=(10, 12))
        self.file_list = tk.Listbox(
            list_wrap, activestyle="none", borderwidth=0, highlightthickness=0,
            font=_f(10), selectbackground=INK_SOFT, selectforeground=TEXT,
            bg=PAPER, fg=TEXT, relief="flat", height=1,
        )
        file_scroll = tk.Scrollbar(
            list_wrap, orient="vertical", command=self.file_list.yview,
            width=10, bd=0, relief="flat", bg=LINE, troughcolor=PAPER,
            activebackground=INK_SOFT, highlightthickness=0,
        )
        self.file_list.configure(yscrollcommand=file_scroll.set)
        self.file_list.pack(side="left", fill="both", expand=True)
        file_scroll.pack(side="right", fill="y")
        self.file_list.bind("<<ListboxSelect>>", self.on_file_select)
        self.file_list.bind("<Button-1>", self._on_file_click, add="+")

        self.queue_hint = tk.Label(
            inner, text="把 PDF 拖到这里\n或点击「添加文件」",
            bg=PAPER, fg=TEXT_MUTED, font=_f(10), justify="center",
        )
        self.queue_hint.place(relx=0.5, rely=0.56, anchor="center")
        self.queue_hint.lift()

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

        list_wrap = tk.Frame(inner, bg=PAPER)
        list_wrap.pack(fill="both", expand=True, padx=(12, 4), pady=(10, 6))
        self.wm_list = tk.Listbox(
            list_wrap, activestyle="none", borderwidth=0, highlightthickness=0,
            font=_f(9), selectbackground=VERMILION_SOFT, selectforeground=TEXT,
            bg=PAPER, fg=TEXT, relief="flat", height=1,
        )
        wm_scroll = tk.Scrollbar(
            list_wrap, orient="vertical", command=self.wm_list.yview,
            width=10, bd=0, relief="flat", bg=LINE, troughcolor=PAPER,
            activebackground=INK_SOFT, highlightthickness=0,
        )
        self.wm_list.configure(yscrollcommand=wm_scroll.set)
        self.wm_list.pack(side="left", fill="both", expand=True)
        wm_scroll.pack(side="right", fill="y")
        self.wm_list.bind("<<ListboxSelect>>", self.on_wm_select)
        self.wm_list.bind("<Button-1>", self._on_wm_click, add="+")

        self.info_label = tk.Label(
            inner, text="添加文件后自动检测每一页", bg=PAPER, fg=TEXT_MUTED,
            font=_f(9), anchor="w", justify="left", wraplength=300,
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
        idx = 0
        for report in self.files[self.active_file]["reports"]:
            for cand in report.candidates:
                current_idx = idx
                idx += 1
                if not self.wm_selection.get((self.active_file, current_idx), True):
                    continue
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
                label = (cand.text or "水印").replace("\n", " ").strip()[:12]
                tx, ty = bx0 + 4, by0 + 4
                pad = 3
                if not hasattr(self, "_mark_font"):
                    self._mark_font = tkfont.Font(family=BODY, size=8)
                text_w = self._mark_font.measure(label) if label else 0
                st.create_rectangle(
                    tx - pad, ty - pad, tx + text_w + pad, ty + 15,
                    fill=PAPER, outline="", tags="mark",
                )
                st.create_text(
                    tx, ty, text=label, anchor="nw",
                    fill=VERMILION, font=self._mark_font, tags="mark",
                )

    def _draw_empty_stage(self, w, h):
        cx, cy = w / 2, h / 2 - 10
        if self._drop_ready:
            title = "把 PDF 拖到这里"
            subtitle = "松开鼠标即可导入，支持多个文件或文件夹"
        else:
            title = "还没有预览"
            subtitle = "添加 PDF 后在这里对比原件与清理结果"
        self.stage.create_text(
            cx, cy - 26, text=title, fill=TEXT, font=_f(14, True, display=True),
        )
        self.stage.create_text(
            cx, cy + 8, text=subtitle, fill=TEXT_MUTED, font=_f(10),
        )
        self.stage.create_text(
            cx, cy + 34, text="清理完成后选择保存地址，原文件不会被改动",
            fill=TEXT_MUTED, font=_f(9),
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
        if self._busy:
            return
        paths = filedialog.askopenfilenames(
            title="选择 PDF 文件（可多选）",
            filetypes=[("PDF 文件", "*.pdf")],
        )
        if paths:
            self._add_paths([Path(p) for p in paths])

    def import_folder(self):
        if self._busy:
            return
        folder = filedialog.askdirectory(title="选择包含 PDF 的文件夹")
        if not folder:
            return
        paths = collect_pdf_paths([Path(folder)])
        if not paths:
            messagebox.showinfo("没有 PDF", "这个文件夹里没有找到 PDF 文件。")
            return
        self._add_paths(paths)

    # ---- 拖放 ----

    def _setup_dnd(self):
        if not _DND_AVAILABLE:
            return
        if not hasattr(self, "drop_target_register"):
            return
        targets = [
            self,
            getattr(self, "file_list", None),
            getattr(self, "wm_list", None),
            getattr(self, "stage", None),
            getattr(self, "stage_wrap", None),
            getattr(self, "queue_inner", None),
        ]
        ok = False
        for widget in targets:
            if widget is None:
                continue
            try:
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<Drop>>", self._on_drop)
                ok = True
            except Exception:
                continue
        self._drop_ready = ok
        self._update_queue_hint()

    def _update_queue_hint(self):
        if not hasattr(self, "queue_hint"):
            return
        if self._drop_ready:
            text = "把 PDF 拖到这里\n或点击「添加文件」"
        else:
            text = "点击「添加文件」\n导入 PDF"
        self.queue_hint.configure(text=text)

    def _on_drop(self, event):
        action = getattr(event, "action", "copy")
        if self._busy:
            self.status_var.set("正在清理，请稍候再拖入 PDF")
            return action
        raw_paths = parse_drop_data(getattr(event, "data", "") or "")
        if not raw_paths:
            try:
                raw_paths = [Path(p) for p in self.tk.splitlist(event.data)]
            except Exception:
                raw_paths = []
        files = collect_pdf_paths(raw_paths)
        if not files:
            messagebox.showinfo("没有 PDF", "拖入的内容里没有找到 PDF 文件。")
            return action
        self.status_var.set(f"已拖入 {len(files)} 个文件，正在检测…")
        self._add_paths(files)
        return action

    def _add_paths(self, paths):
        if self._busy:
            return
        existing = {str(it["path"].resolve()) for it in self.files}
        new = []
        for path in paths:
            try:
                resolved = str(Path(path).resolve())
            except OSError:
                resolved = str(path)
            if resolved in existing:
                continue
            existing.add(resolved)
            new.append(Path(path))
        if not new:
            self.status_var.set("这些文件已经在队列中")
            return
        if not self.last_dir:
            self.last_dir = str(new[0].parent)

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
        pending = sum(1 for it in self.files if it["status"] == "pending")
        if pending:
            self.status_var.set(f"正在检测，剩余 {pending} 个文件…")
        elif total:
            self.status_var.set(f"检测完成，共 {len(self.files)} 个文件、{total} 处候选水印")
        else:
            self.status_var.set(f"检测完成，{len(self.files)} 个文件未识别到可移除的水印")
        self._set_clean_enabled(total > 0)

    def _total_wm(self) -> int:
        return sum(len(r.candidates) for it in self.files for r in it["reports"])

    def _refresh_all(self):
        if hasattr(self, "queue_hint"):
            if self.files:
                self.queue_hint.place_forget()
            else:
                self.queue_hint.place(relx=0.5, rely=0.56, anchor="center")
                self.queue_hint.lift()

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
            display_name = _shorten_name(it["path"].name, 56)
            self.file_list.insert("end", f"{mark}  {display_name}    {tag}")

        # 汇总
        checked = sum(1 for i in range(len(self.files)) if self.selection.get(i, True))
        total = self._total_wm()
        if self.files:
            self.summary_var.set(f"{len(self.files)} 个文件 · 已选 {checked} · {total} 处候选")
        else:
            self.summary_var.set("还没有添加文件")

        # 水印清单
        self._rebuild_wm()
        self._refresh_info()

    def _rebuild_wm(self):
        self.wm_list.delete(0, "end")
        if self.active_file is None:
            return
        idx = 0
        for report in self.files[self.active_file]["reports"]:
            for cand in report.candidates:
                mark = "☑" if self.wm_selection.get((self.active_file, idx), True) else "☐"
                label = (cand.text or "(无文本)").replace("\n", " ").strip()
                if len(label) > 18:
                    label = label[:17] + "…"
                self.wm_list.insert(
                    "end",
                    f"{mark}  第{cand.page_number}页 [{_kind_label(cand)}] {label}",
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
            notes = []
            for report in it["reports"]:
                if report.note and report.note not in notes:
                    notes.append(report.note)
            detail = "；".join(notes[:2])
            if detail:
                text = f"未识别到可清理的水印对象。\n{detail}"
            else:
                text = "未识别到可清理的水印对象。\n若水印已合成进扫描图像素，无法按对象无损移除。"
            self.info_label.configure(
                text=text
            )
            return
        if idx is None:
            pages = len(it["reports"])
            self.info_label.configure(
                text=f"{pages} 页里共 {len(cands)} 处候选，默认全部清理。\n"
                     "可逐项取消；清理完成后选择保存地址。"
            )
            return
        c = cands[idx]
        detail = "、".join(c.reasons) if c.reasons else (
            f"{c.color_hex} · 透明度{c.opacity:.2f} · 字号{c.size:.0f} · 旋转{c.rotation:.0f}°"
        )
        label = (c.text or "(无文本)").replace("\n", " ").strip()
        if len(label) > 24:
            label = label[:23] + "…"
        self.info_label.configure(
            text=f"第{c.page_number}页 · {_kind_label(c)}水印：{label}\n{detail}"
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
            cand_index = 0
            for r in it["reports"]:
                for c in r.candidates:
                    current_index = cand_index
                    cand_index += 1
                    if c.page_number != self.current_page:
                        continue
                    if not self.wm_selection.get((idx, current_index), True):
                        continue
                    targets.extend(c.targets())
            if targets:
                tmp = Path(tempfile.gettempdir()) / f"_wm_clean_preview_{id(self)}.pdf"
                try:
                    wm_core.remove_watermarks(it["path"], tmp, targets)
                    pix_a = wm_core.render_page(tmp, self.current_page, 110)
                    self._after_img = Image.frombytes(
                        "RGB", (pix_a.width, pix_a.height), pix_a.samples
                    )
                finally:
                    try:
                        tmp.unlink(missing_ok=True)
                    except OSError:
                        pass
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
        boxes = []
        cand_index = 0
        for r in it["reports"]:
            for c in r.candidates:
                current_index = cand_index
                cand_index += 1
                if (
                    c.page_number == self.current_page
                    and c.bbox
                    and self.wm_selection.get((self.active_file, current_index), True)
                ):
                    boxes.append(c.bbox)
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
        if self._busy:
            return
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
        if self._busy:
            return
        if not self.files:
            return
        if not messagebox.askyesno("清空", "确定清空文件队列吗？"):
            return
        self.files.clear()
        self.selection.clear()
        self.wm_selection.clear()
        self.active_file = None
        self._before_img = self._after_img = None
        self._refresh_all()
        self._draw_stage()
        self.page_var.set("—")
        self._set_clean_enabled(False)
        self.status_var.set("")

    # ---- 清理 ----

    def clean(self):
        if self._busy or not self._clean_ready:
            return
        jobs = []
        for i, it in enumerate(self.files):
            if not self.selection.get(i, True) or it["status"] == "error":
                continue
            cands = [c for r in it["reports"] for c in r.candidates]
            targets = []
            selected_count = 0
            for j, c in enumerate(cands):
                if not self.wm_selection.get((i, j), True):
                    continue
                cand_targets = c.targets()
                if cand_targets:
                    selected_count += 1
                    targets.extend(cand_targets)
            if targets:
                jobs.append((i, it, targets, selected_count))
        if not jobs:
            messagebox.showinfo("没有可清理的内容", "所选文件里没有勾选任何水印。")
            return

        self._busy = True
        self._set_clean_enabled(False)
        self.status_var.set(f"正在清理 {len(jobs)} 个文件…")
        self.update_idletasks()

        def worker():
            tmpdir = Path(tempfile.mkdtemp(prefix="pdf_wm_clean_"))
            staged = []
            for n, (i, it, targets, selected_count) in enumerate(jobs):
                src = it["path"]
                tmp = tmpdir / f"job_{n}.pdf"
                try:
                    removed, _ = wm_core.remove_watermarks(src, tmp, targets)
                    if removed > 0 and tmp.exists():
                        staged.append(
                            {
                                "index": i,
                                "src": src,
                                "tmp": tmp,
                                "removed": removed,
                                "candidates": selected_count,
                                "error": "",
                            }
                        )
                    else:
                        staged.append(
                            {
                                "index": i,
                                "src": src,
                                "tmp": None,
                                "removed": 0,
                                "candidates": 0,
                                "error": "目标已被跳过，未删除任何内容",
                            }
                        )
                except Exception as exc:
                    staged.append(
                        {
                            "index": i,
                            "src": src,
                            "tmp": None,
                            "removed": 0,
                            "candidates": 0,
                            "error": str(exc),
                        }
                    )
            self.after(0, self._on_staged, staged, tmpdir)

        threading.Thread(target=worker, daemon=True).start()

    def _on_staged(self, staged, tmpdir: Path):
        try:
            ok_jobs = [
                s for s in staged
                if s.get("tmp") is not None and s["removed"] > 0 and Path(s["tmp"]).exists()
            ]
            failed = [s for s in staged if s not in ok_jobs]
            if not ok_jobs:
                detail = "\n".join(
                    f"{s['src'].name}：{s['error'] or '未删除任何内容'}" for s in failed[:8]
                )
                messagebox.showerror(
                    "清理失败", "没有生成可保存的文件。\n\n" + detail, parent=self
                )
                self.status_var.set("清理失败，未写入任何文件")
                return

            saved: list[tuple[dict, Path]] = []
            if len(ok_jobs) == 1:
                job = ok_jobs[0]
                initialdir = self.last_dir or str(job["src"].parent)
                while True:
                    chosen = filedialog.asksaveasfilename(
                        parent=self,
                        title="保存清理后的 PDF",
                        defaultextension=".pdf",
                        filetypes=[("PDF 文件", "*.pdf")],
                        initialdir=initialdir,
                        initialfile=f"{job['src'].stem}_无水印.pdf",
                        confirmoverwrite=True,
                    )
                    if not chosen:
                        self.status_var.set("已取消保存，原文件未改动")
                        return
                    dst = Path(chosen)
                    if dst.suffix.lower() != ".pdf":
                        dst = dst.with_suffix(".pdf")
                    if dst.resolve() == job["src"].resolve():
                        messagebox.showerror(
                            "不能覆盖原文件",
                            "请换一个文件名或文件夹；原 PDF 不会被覆盖。",
                            parent=self,
                        )
                        initialdir = str(dst.parent)
                        continue
                    try:
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(job["tmp"], dst)
                    except Exception as exc:
                        messagebox.showerror(
                            "保存失败", f"无法保存到：\n{dst}\n\n{exc}", parent=self
                        )
                        return
                    saved.append((job, dst))
                    self.last_dir = str(dst.parent)
                    break
            else:
                initialdir = self.last_dir or str(ok_jobs[0]["src"].parent)
                folder = filedialog.askdirectory(
                    parent=self,
                    title=f"选择保存文件夹（{len(ok_jobs)} 个清理后的 PDF）",
                    initialdir=initialdir,
                    mustexist=True,
                )
                if not folder:
                    self.status_var.set("已取消保存，原文件未改动")
                    return
                outdir = Path(folder)
                try:
                    outdir.mkdir(parents=True, exist_ok=True)
                except Exception as exc:
                    messagebox.showerror(
                        "保存失败", f"无法创建文件夹：\n{outdir}\n\n{exc}", parent=self
                    )
                    return
                self.last_dir = str(outdir)
                for job in ok_jobs:
                    dst = outdir / f"{job['src'].stem}_无水印.pdf"
                    n = 2
                    while dst.exists():
                        dst = outdir / f"{job['src'].stem}_无水印_{n}.pdf"
                        n += 1
                    try:
                        shutil.copyfile(job["tmp"], dst)
                    except Exception as exc:
                        failed.append(
                            {
                                "src": job["src"],
                                "error": f"保存失败：{exc}",
                                "tmp": None,
                                "removed": 0,
                                "candidates": 0,
                            }
                        )
                        continue
                    saved.append((job, dst))

            if not saved:
                messagebox.showerror("保存失败", "清理已完成，但所有文件都未能保存。", parent=self)
                self.status_var.set("保存失败，未写入任何文件")
                return

            for job, _dst in saved:
                idx = job["index"]
                if 0 <= idx < len(self.files) and self.files[idx]["path"] == job["src"]:
                    self.files[idx]["status"] = "done"
            self._refresh_all()

            total_cleaned = sum(job.get("candidates", 0) for job, _ in saved)
            if len(saved) == 1:
                where = str(saved[0][1])
                lines = [f"已保存 1 个文件，共清理 {total_cleaned} 处水印。", "", f"保存位置：{where}"]
            else:
                where = str(Path(saved[0][1]).parent)
                lines = [
                    f"已保存 {len(saved)} 个文件，共清理 {total_cleaned} 处水印。",
                    "",
                    f"保存文件夹：{where}",
                ]
            if failed:
                lines += ["", "未保存："] + [
                    f"  {s['src'].name}：{s.get('error') or '未删除任何内容'}"
                    for s in failed[:10]
                ]
            messagebox.showinfo("完成", "\n".join(lines), parent=self)
            self.status_var.set(f"完成：已保存 {len(saved)} 个文件，清理 {total_cleaned} 处水印")
        finally:
            self._busy = False
            self._set_clean_enabled(self._total_wm() > 0)
            shutil.rmtree(tmpdir, ignore_errors=True)


def run_cli(argv: list[str]) -> int:
    """命令行模式：单文件或整个文件夹批量处理。"""
    import argparse

    parser = argparse.ArgumentParser(
        prog="PDF水印清理",
        description="清除 PDF 中的文字、图片、注释、图层、矢量及嵌入对象水印",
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
        cand_count = 0
        for r in reports:
            for c in r.candidates:
                cand_targets = c.targets()
                if cand_targets:
                    cand_count += 1
                    targets.extend(cand_targets)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not targets:
            import shutil

            shutil.copyfile(source, target)
            return True, f"{source.name}: 未检测到水印，已原样复制"
        removed, _ = wm_core.remove_watermarks(source, target, targets)
        if removed <= 0:
            return False, f"{source.name}: {len(reports)}页，未删除任何水印"
        return True, f"{source.name}: {len(reports)}页，清理 {cand_count} 处水印"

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
