"""PDF 文字水印识别与移除。

适用对象：WPS / Word 导出 PDF 时写进页面内容流的文字水印。这类水印
浅色、半透明、字号大、常带旋转或平铺，因为不是注释对象，阅读器的
"删除水印"功能通常识别不到。

处理方式：解析内容流，按 BT...ET 文本块定位并整块删除。不重绘页面、
不栅格化，正文、字体、图片与页面尺寸保持原样。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf


@dataclass
class Candidate:
    """一处被判定为水印的文本块。"""

    page_number: int
    start: int
    end: int
    text: str
    color_hex: str
    opacity: float
    size: float
    rotation: float
    font: str
    reasons: list[str] = field(default_factory=list)
    bbox: tuple[float, float, float, float] | None = None
    extra_blocks: list[tuple[int, int]] = field(default_factory=list)


    def all_blocks(self) -> list[tuple[int, int]]:
        """该水印条目涉及的全部内容流块（含平铺产生的额外块）。"""
        blocks = [(self.start, self.end)]
        blocks.extend(self.extra_blocks)
        return blocks


@dataclass
class PageReport:
    page_number: int
    candidates: list[Candidate]
    n_images: int
    n_annots: int
    note: str = ""


# ---------------------------------------------------------------
# 内容流解析
# ---------------------------------------------------------------

_STRING_LIT = re.compile(rb"\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>")
_BT_ET = re.compile(rb"(?<![A-Za-z])(BT|ET)(?![A-Za-z])")
_FONT_SELECT = re.compile(rb"/([^\s/<>\[\]()]+)\s+([\d.]+)\s+Tf")
_GS_SELECT = re.compile(rb"/([^\s/<>\[\]()]+)\s+gs")
_TM = re.compile(
    rb"([-+]?[\d.]+)\s+([-+]?[\d.]+)\s+([-+]?[\d.]+)\s+([-+]?[\d.]+)\s+"
    rb"([-+]?[\d.]+)\s+([-+]?[\d.]+)\s+Tm"
)
_FILL_COLOR = re.compile(
    rb"([-+]?[\d.]+)\s+([-+]?[\d.]+)\s+([-+]?[\d.]+)\s+(?:rg|RG)\b"
    rb"|([-+]?[\d.]+)\s+(?:g|G)\b"
    rb"|([-+]?[\d.]+)\s+([-+]?[\d.]+)\s+([-+]?[\d.]+)\s+([-+]?[\d.]+)\s+(?:k|K)\b"
)
_TEXT_SHOW = re.compile(rb"(?<![A-Za-z])(Tj|TJ|'|\x22|Td|TD|Tm|T\*)(?![A-Za-z])")


def _clean(block: bytes) -> bytes:
    """抹掉字符串字面量，避免其中的字符被误判为操作符。"""
    return _STRING_LIT.sub(b" ", block)


def _split_text_blocks(stream: bytes) -> list[tuple[int, int]]:
    """按 BT/ET 切分内容流，返回 (起始, 结束) 半开区间列表。"""
    spans: list[tuple[int, int]] = []
    depth = 0
    start = 0
    for m in _BT_ET.finditer(stream):
        if m.group(1) == b"BT":
            if depth == 0:
                start = m.start()
            depth += 1
        elif depth > 0:
            depth -= 1
            if depth == 0:
                spans.append((start, m.end()))
    if depth > 0:
        spans.append((start, len(stream)))
    return spans


def _last_fill(block: bytes) -> tuple[float, float, float] | None:
    """取块内最后一次填充色设置，统一换算为 0-1 RGB。"""
    color = None
    for m in _FILL_COLOR.finditer(block):
        if m.group(4):
            color = (float(m.group(4)),) * 3
        elif m.group(5):
            c, mg, y, k = (float(m.group(i)) for i in range(5, 9))
            color = ((1 - c) * (1 - k), (1 - mg) * (1 - k), (1 - y) * (1 - k))
        else:
            color = (float(m.group(1)), float(m.group(2)), float(m.group(3)))
    return color


def _hex(color: tuple[float, ...]) -> str:
    vals = list(color[:3]) if len(color) >= 3 else [color[0]] * 3
    vals = [max(0.0, min(1.0, c)) for c in vals]
    return "#%02X%02X%02X" % tuple(round(v * 255) for v in vals)


def _is_light(color: tuple[float, ...], threshold: float) -> bool:
    return min(color[:3]) >= threshold


def _q_balance(block: bytes) -> int:
    body = _clean(block)
    opens = len(re.findall(rb"(?<![A-Za-z])q(?![A-Za-z])", body))
    closes = len(re.findall(rb"(?<![A-Za-z])Q(?![A-Za-z])", body))
    return opens - closes


def _resources_text(page) -> str:
    """取页面 Resources 字典文本，支持从 Parent 继承。"""
    doc = page.parent
    xref = page.xref
    for _ in range(32):
        if not xref:
            break
        kind, val = doc.xref_get_key(xref, "Resources")
        if kind == "xref":
            try:
                return doc.xref_object(int(val.split()[0]))
            except Exception:
                return ""
        if kind == "dict":
            return val
        kind_p, parent = doc.xref_get_key(xref, "Parent")
        if kind_p != "xref":
            break
        xref = int(parent.split()[0])
    return ""


def _alpha_of(doc, gs_name: str, res_text: str) -> float:
    """查 ExtGState 的 /ca。

    支持两种写法：
      /GS1 1 0 R            间接引用
      /fitzca9935 << /ca .35 >>   内联字典（PyMuPDF 等库常用）
    """
    key = "/" + gs_name
    m = re.search(re.escape(key) + r"\s+(\d+)\s+\d+\s+R", res_text)
    if m:
        try:
            obj = doc.xref_object(int(m.group(1)))
        except Exception:
            return 1.0
        m2 = re.search(r"/ca\s+([\d.]+)", obj)
        return float(m2.group(1)) if m2 else 1.0

    # 内联字典
    inline = re.search(re.escape(key) + r"\s*<<(.*?)>>", res_text, re.S)
    if inline:
        m2 = re.search(r"/ca\s+([\d.]+)", inline.group(1))
        return float(m2.group(1)) if m2 else 1.0
    return 1.0


def _trace_index(page) -> dict:
    """按（颜色, 透明度, 字号）索引 texttrace 结果，用于取回文本与外框。"""
    index: dict = {}
    try:
        items = page.get_texttrace()
    except Exception:
        return index
    for item in items:
        key = (
            tuple(round(c, 2) for c in item["color"]),
            round(item["opacity"], 2),
            round(item["size"], 1),
        )
        entry = index.setdefault(key, {"text": "", "bbox": None})
        entry["text"] += "".join(chr(c[0]) for c in item["chars"])
        bb = list(item["bbox"])
        if entry["bbox"] is None:
            entry["bbox"] = bb
        else:
            cur = entry["bbox"]
            entry["bbox"] = [
                min(cur[0], bb[0]),
                min(cur[1], bb[1]),
                max(cur[2], bb[2]),
                max(cur[3], bb[3]),
            ]
    return index


_IMG_BLOCK = re.compile(
    rb"q\s*(?:[^Q]*?)\s*([\d.+-]+)\s+([\d.+-]+)\s+([\d.+-]+)\s+([\d.+-]+)\s+"
    rb"([\d.+-]+)\s+([\d.+-]+)\s+cm\s*/([^\s/<>\[\]()]+)\s+Do\s*Q",
    re.S,
)


def _find_image_blocks(stream: bytes, page_rect: pymupdf.Rect):
    """找出 q...cm /Name Do Q 形式的图片绘制块。

    返回 [(块起始, 块结束, 图片矩形, 页面面积)]。
    """
    out = []
    page_area = page_rect.width * page_rect.height
    for m in _IMG_BLOCK.finditer(stream):
        a, b, c, d, e, f = (float(m.group(i)) for i in range(1, 7))
        x0, y0 = e, f
        x1, y1 = e + a, f + d
        rect = pymupdf.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        out.append((m.start(), m.end(), rect, page_area))
    return out


def _body_font_size(page) -> float:
    sizes = []
    try:
        for block in page.get_text("dict")["blocks"]:
            if block["type"] != 0:
                continue
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    if 4 < span["size"] < 72:
                        sizes.append(span["size"])
    except Exception:
        pass
    return sorted(sizes)[len(sizes) // 2] if sizes else 12.0


def _analyze_page(
    page,
    page_number: int,
    light_threshold: float,
    opacity_threshold: float,
    size_ratio: float,
) -> PageReport:
    n_images = len(page.get_images(full=True))
    n_annots = sum(1 for _ in (page.annots() or []))
    try:
        stream = page.read_contents()
    except Exception as exc:
        return PageReport(page_number, [], n_images, n_annots, "读取内容流失败：" + str(exc))
    if not stream:
        return PageReport(page_number, [], n_images, n_annots, "页面无内容流")

    res_text = _resources_text(page)
    trace = _trace_index(page)
    body_size = _body_font_size(page)

    candidates: list[Candidate] = []
    inherited_color = None
    inherited_alpha = 1.0

    prev_end = 0
    for start, end in _split_text_blocks(stream):
        body = _clean(stream[start:end])
        own_color = _last_fill(body)
        if own_color is not None:
            inherited_color = own_color
        color = own_color or inherited_color

        # gs 可能写在 q 与 BT 之间（块外），所以块内块外都要看
        alpha = inherited_alpha
        lead = _clean(stream[prev_end:start])
        for gs in _GS_SELECT.findall(lead):
            alpha = min(alpha, _alpha_of(page.parent, gs.decode("latin-1"), res_text))
        for gs in _GS_SELECT.findall(body):
            alpha = min(alpha, _alpha_of(page.parent, gs.decode("latin-1"), res_text))
        inherited_alpha = alpha
        prev_end = end

        if not _TEXT_SHOW.search(body) or color is None:
            continue

        font, size = "", 0.0
        for fm in _FONT_SELECT.finditer(body):
            font = fm.group(1).decode("latin-1")
            size = float(fm.group(2))
        tm = _TM.search(body)
        rotation = 0.0
        if tm:
            size *= math.hypot(float(tm.group(1)), float(tm.group(2)))
            rotation = math.degrees(math.atan2(float(tm.group(2)), float(tm.group(1))))

        reasons: list[str] = []
        if _is_light(color, light_threshold):
            reasons.append("浅色" + _hex(color))
        if alpha < opacity_threshold:
            reasons.append("半透明" + format(alpha, ".2f"))
        if size and size >= body_size * size_ratio:
            reasons.append("大字号" + format(size, ".0f"))
        if not reasons:
            continue

        info = trace.get(
            (
                tuple(round(c, 2) for c in color),
                round(alpha, 2),
                round(size, 1),
            )
        )
        text = info["text"] if info else ""
        bbox = tuple(info["bbox"]) if info and info["bbox"] else None

        candidates.append(
            Candidate(
                page_number=page_number,
                start=start,
                end=end,
                text=text,
                color_hex=_hex(color),
                opacity=alpha,
                size=size,
                rotation=round(rotation, 1),
                font=font,
                reasons=reasons,
                bbox=bbox,
            )
        )

    # 平铺水印会在一页里出现多次，合并成一条，避免清单里刷屏。
    # 但保留所有块位置，删除时才能一次清干净。
    if len(candidates) > 1:
        merged: dict[tuple, list[Candidate]] = {}
        for cand in candidates:
            annotation_key = cand.start if cand.font == "annotation" else None
            key = (cand.text, cand.color_hex, round(cand.opacity, 2),
                   round(cand.size, 1), cand.font, annotation_key)
            merged.setdefault(key, []).append(cand)
        if len(merged) < len(candidates):
            flattened: list[Candidate] = []
            for key, group in merged.items():
                if len(group) == 1:
                    flattened.append(group[0])
                else:
                    head = group[0]
                    head.reasons.append("平铺" + str(len(group)) + "处")
                    head.extra_blocks = [(g.start, g.end) for g in group[1:]]
                    flattened.append(head)
            candidates = flattened

    # 图片水印：限于有文字层、唯一图片对象、显示面积为页面4%至75%的情况。
    # PDF 里的图片多数是正文配图，宁可漏判也不能误删正文插图。
    try:
        has_text_layer = bool(page.get_text("text").strip())
        if n_images == 1 and len(candidates) == 0 and has_text_layer:
            blocks_img = _find_image_blocks(stream, page.rect)
            for b_start, b_end, img_rect, page_area in blocks_img:
                cover = (img_rect.width * img_rect.height) / max(1.0, page_area)
                if cover < 0.04 or cover >= 0.75:
                    continue
                candidates.append(
                    Candidate(
                        page_number=page_number,
                        start=b_start,
                        end=b_end,
                        text="(图片水印)",
                        color_hex="#FFFFFF",
                        opacity=1.0,
                        size=0.0,
                        rotation=0.0,
                        font="image",
                        reasons=["整页唯一图片，占版面" + str(round(cover * 100)) + "%"],
                        bbox=(img_rect.x0, img_rect.y0, img_rect.x1, img_rect.y1),
                    )
                )
    except Exception:
        pass

    # 注释型水印（/Annots 里的 FreeText / Stamp 等）
    # 这些不是内容流文字，但阅读器的"删除水印"能识别，本工具一并处理。
    try:
        for annot in page.annots() or []:
            atype = annot.type[1] if annot.type else ""
            if atype not in ("FreeText", "Stamp"):
                continue
            info = annot.info or {}
            text = (info.get("content") or "").strip()
            if not text:
                text = "(注释水印)"
            opacity = float(annot.opacity or 1.0)
            rect = annot.rect
            page_area = max(1.0, page.rect.width * page.rect.height)
            if atype == "FreeText" and opacity >= opacity_threshold:
                if rect.width * rect.height / page_area < 0.04:
                    continue
            candidates.append(
                Candidate(
                    page_number=page_number,
                    start=-annot.xref,
                    end=-1,
                    text=text,
                    color_hex="#FFFFFF",
                    opacity=opacity,
                    size=0.0,
                    rotation=0.0,
                    font="annotation",
                    reasons=["注释对象" + atype],
                    bbox=(rect.x0, rect.y0, rect.x1, rect.y1),
                )
            )
    except Exception:
        pass

    note = ""
    if n_annots:
        note = "含" + str(n_annots) + "个注释对象"
    return PageReport(page_number, candidates, n_images, n_annots, note)


def analyze_document(
    path,
    light_threshold: float = 0.60,
    opacity_threshold: float = 0.85,
    size_ratio: float = 1.6,
) -> list[PageReport]:
    doc = pymupdf.open(path)
    try:
        return [
            _analyze_page(page, i + 1, light_threshold, opacity_threshold, size_ratio)
            for i, page in enumerate(doc)
        ]
    finally:
        doc.close()


# ---------------------------------------------------------------
# 删除
# ---------------------------------------------------------------

def _cut(data: bytes, spans) -> bytes:
    pieces = []
    cursor = 0
    for start, end in sorted(spans):
        if start < cursor:
            continue
        pieces.append(data[cursor:start])
        cursor = end
    pieces.append(data[cursor:])
    return b"".join(pieces)


def remove_watermarks(src, dst, targets):
    """删除指定 (页码, 起始, 结束) 的文本块，返回 (删除数, 说明)。"""
    by_page = {}
    for page_number, start, end in targets:
        by_page.setdefault(page_number, []).append((start, end))

    doc = pymupdf.open(src)
    removed = 0
    notes = []
    try:
        for page_number, spans in by_page.items():
            page = doc[page_number - 1]

            # 先处理注释型水印（start=-1 标记）
            annot_spans = [s for s in spans if s[0] < 0]
            if annot_spans:
                annot_removed = 0
                for annot_span in annot_spans:
                    target_xref = -annot_span[0] if annot_span[0] < -1 else None
                    try:
                        for annot in list(page.annots() or []):
                            atype = annot.type[1] if annot.type else ""
                            if atype not in ("FreeText", "Stamp"):
                                continue
                            if target_xref is not None and annot.xref != target_xref:
                                continue
                            page.delete_annot(annot)
                            removed += 1
                            annot_removed += 1
                            break
                    except Exception as exc:
                        notes.append("第" + str(page_number) + "页：注释删除失败 " + str(exc))
                if annot_removed:
                    notes.append("第" + str(page_number) + "页：删除" + str(annot_removed) + "处注释水印")
                spans = [s for s in spans if s[0] >= 0]
                if not spans:
                    continue

            xrefs = page.get_contents()
            if not xrefs:
                notes.append("第" + str(page_number) + "页：无内容流")
                continue
            data = page.read_contents()
            safe = []
            for start, end in spans:
                block = data[start:end]
                if _q_balance(block) != 0:
                    notes.append(
                        "第" + str(page_number) + "页：一处水印块含未闭合的 q/Q，已跳过以免破坏版面"
                    )
                    continue
                safe.append((start, end))
            if not safe:
                continue
            doc.update_stream(xrefs[0], _cut(data, safe))
            for extra in xrefs[1:]:
                doc.update_stream(extra, b"")
            removed += len(safe)
            notes.append("第" + str(page_number) + "页：删除" + str(len(safe)) + "处水印")

        if removed:
            doc.save(str(dst), garbage=3, deflate=True)
            return removed, notes

        doc.close()
        import shutil

        shutil.copyfile(src, dst)
        notes.append("未删除任何内容，输出为原文件副本")
        return 0, notes
    finally:
        try:
            doc.close()
        except Exception:
            pass


def verify_removal(src, dst, page_number: int = 1, dpi: int = 100) -> dict:
    """渲染前后页面做像素比对，返回变化区域外框。"""
    before = pymupdf.open(src)
    after = pymupdf.open(dst)
    try:
        if page_number > before.page_count or page_number > after.page_count:
            return {"ok": False, "note": "页码超出范围"}
        pix_a = before[page_number - 1].get_pixmap(dpi=dpi)
        pix_b = after[page_number - 1].get_pixmap(dpi=dpi)
        if (pix_a.width, pix_a.height) != (pix_b.width, pix_b.height):
            return {"ok": False, "note": "页面尺寸发生变化"}
        changed = 0
        min_x, min_y = pix_a.width, pix_a.height
        max_x = max_y = 0
        sa, sb = pix_a.samples, pix_b.samples
        n = pix_a.n
        w = pix_a.width
        for y in range(pix_a.height):
            row = y * w * n
            for x in range(w):
                i = row + x * n
                if sa[i : i + n] != sb[i : i + n]:
                    changed += 1
                    if x < min_x:
                        min_x = x
                    if y < min_y:
                        min_y = y
                    if x > max_x:
                        max_x = x
                    if y > max_y:
                        max_y = y
        return {
            "ok": True,
            "changed_pixels": changed,
            "bbox": (min_x, min_y, max_x, max_y) if changed else None,
            "size": (w, pix_a.height),
        }
    finally:
        before.close()
        after.close()


def render_page(path, page_number: int = 1, dpi: int = 110):
    doc = pymupdf.open(path)
    try:
        return doc[page_number - 1].get_pixmap(dpi=dpi)
    finally:
        doc.close()
