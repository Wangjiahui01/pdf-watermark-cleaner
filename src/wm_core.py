"""PDF 水印识别与移除（通用版）。

识别范围：
- 页面内容流与 Form XObject 中的文字水印：浅色、半透明、大字号、倾斜、
  平铺、遮挡正文、水印关键词、水印图层等特征；
- 图片水印：透明/蒙版图片、遮挡正文、旋转变形、平铺、整页唯一覆盖图等；
- 注释水印：FreeText、Stamp、Watermark 以及大面积/半透明的图形注释；
- 可选内容（OCG）水印图层；
- 浅色、半透明或倾斜的复杂矢量路径水印；
- 嵌套在 Form XObject 里的上述对象。

不处理已经栅格化进扫描图像素里的水印：这类水印和正文属于同一张位图，
无法通过删除 PDF 对象无损还原，需要 OCR / 图像修复。

删除方式：按内容流偏移裁剪绘制指令，或删除注释对象；不重绘页面、不栅格化。
"""

from __future__ import annotations

import math
import re
import shutil
from collections import defaultdict
from dataclasses import dataclass, field

import pymupdf


# ---------------------------------------------------------------
# 对外数据结构
# ---------------------------------------------------------------


@dataclass
class Candidate:
    """一处被判定为水印的对象。"""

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
    kind: str = ""
    source_xref: int = 0

    def all_blocks(self) -> list[tuple[int, int]]:
        """该条目涉及的内容流块（含平铺产生的额外块）。

        ``page_number`` 始终是展示用的页码；当内容位于 Form XObject 时，
        这些偏移属于 ``source_xref`` 对应的表单流。
        """
        blocks = [(self.start, self.end)]
        blocks.extend(self.extra_blocks)
        return blocks

    def targets(self) -> list[tuple[int, int, int]]:
        """返回可直接传给 remove_watermarks 的删除目标。

        页码为正数表示页面内容流；页码为负数表示对应 xref 的 Form 流；
        start 为负数表示注释对象，其值为 -annot.xref。
        """
        ref = -self.source_xref if self.source_xref else self.page_number
        return [(ref, s, e) for s, e in self.all_blocks()]


@dataclass
class PageReport:
    page_number: int
    candidates: list[Candidate]
    n_images: int
    n_annots: int
    note: str = ""


# ---------------------------------------------------------------
# 关键词与通用小工具
# ---------------------------------------------------------------

_WM_WORDS = (
    "水印", "样本", "样张", "草稿", "机密", "保密", "秘密", "内部资料",
    "内部使用", "内部文件", "禁止复制", "禁止传播", "禁止转载", "禁止外传",
    "禁止翻印", "复制必究", "仅供", "试用", "演示", "测试版", "未注册",
    "版权", "盗版", "无效", "作废", "示例", "范本", "试读", "预览", "翻印",
    "仅供参考", "watermark", "confidential", "draft", "sample", "specimen",
    "demo", "evaluation", "trial", "unregistered", "preview", "copyright",
    "stamp", "void", "donotcopy", "notforresale", "forreferenceonly",
    "internaluse", "internalonly", "forreview",
)

_LAYER_WORDS = (
    "watermark", "水印", "样本", "样张", "草稿", "机密", "保密",
    "confidential", "draft", "stamp", "印章", "内部资料", "禁止复制",
    "watermarklayer", "水印层",
)

_PUNCT_RE = re.compile(r"[\s\-_·.。:：/\\()（）\[\]【】<>《》\"'“”‘’]+")

_ANNOT_ALWAYS = {"FreeText", "Stamp", "Watermark"}
_ANNOT_SHAPES = {"Square", "Circle", "Polygon", "PolyLine", "Ink"}


def _has_wm_word(text: str, words: tuple[str, ...]) -> bool:
    if not text:
        return False
    norm = _PUNCT_RE.sub("", text).lower()
    return any(word in norm for word in words)


def _is_wm_layer(name: str) -> bool:
    return bool(name) and _has_wm_word(name, _LAYER_WORDS)


def _rgb(color) -> tuple[float, float, float]:
    """把任意颜色元组统一为 0-1 的 RGB。"""
    try:
        vals = [float(v) for v in color]
    except Exception:
        return (0.0, 0.0, 0.0)
    if len(vals) == 1:
        return (vals[0], vals[0], vals[0])
    if len(vals) == 4:
        c, m, y, k = vals
        return ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    if len(vals) >= 3:
        return (vals[0], vals[1], vals[2])
    return (0.0, 0.0, 0.0)


def _clamp_rgb(color) -> tuple[float, float, float]:
    return tuple(max(0.0, min(1.0, float(v))) for v in _rgb(color))


def _hex(color) -> str:
    vals = _clamp_rgb(color)
    return "#%02X%02X%02X" % tuple(round(v * 255) for v in vals)


def _is_light(color, threshold: float) -> bool:
    return min(_rgb(color)) >= threshold


def _angle_norm(angle: float) -> float:
    """把角度规范到 (-180, 180]。"""
    value = (angle + 180.0) % 360.0 - 180.0
    if value == -180.0:
        value = 180.0
    return value


def _tilt(angle: float) -> float:
    """相对最近水平/垂直方向的夹角，0-90。"""
    a = abs(_angle_norm(angle)) % 180.0
    return min(a, 180.0 - a)


def _is_diagonal(angle: float) -> bool:
    return 3.0 <= _tilt(angle) <= 87.0


def _num_list(value) -> list[float]:
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return []
        out.append(float(item))
    return out


def _mat_mul(A, B):
    """列向量约定：先应用 B，再应用 A。"""
    a, b, c, d, e, f = A
    a2, b2, c2, d2, e2, f2 = B
    return (
        a * a2 + c * b2,
        b * a2 + d * b2,
        a * c2 + c * d2,
        b * c2 + d * d2,
        a * e2 + c * f2 + e,
        b * e2 + d * f2 + f,
    )


def _pt(m, x, y):
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def _bbox_of(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _union_bbox(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _bbox_area(box) -> float:
    if not box:
        return 0.0
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _overlap_area(a, b) -> float:
    if not a or not b:
        return 0.0
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, w) * max(0.0, h)


def _text_advance_em(text: str) -> float:
    """按全角/半角估算一行文字的前进宽度（单位 em）。"""
    total = 0.0
    for ch in text:
        total += 1.0 if ord(ch) >= 0x2E80 else 0.56
    return max(0.6, total)


def _decode_pdf_bytes(data: bytes) -> str:
    if not isinstance(data, (bytes, bytearray)):
        return ""
    raw = bytes(data)
    if raw.startswith(b"\xfe\xff"):
        text = raw[2:].decode("utf-16-be", "ignore")
    elif raw.startswith(b"\xff\xfe"):
        text = raw[2:].decode("utf-16-le", "ignore")
    else:
        text = raw.decode("cp1252", "ignore")
    return "".join(ch if ch.isprintable() else " " for ch in text).strip()


def _decode_utf16_hex(hex_text: str) -> str:
    if len(hex_text) % 2:
        hex_text += "0"
    try:
        raw = bytes.fromhex(hex_text)
    except Exception:
        return ""
    if not raw:
        return ""
    if len(raw) % 2 == 0:
        try:
            text = raw.decode("utf-16-be")
        except Exception:
            text = ""
        if text and all(ch.isprintable() or ch == "\x00" for ch in text):
            return text.replace("\x00", "")
    return raw.decode("latin-1", "ignore")


def _parse_tounicode_cmap(data: bytes) -> dict[int, str]:
    """解析字体的 /ToUnicode CMap（bfchar / bfrange）。"""
    text = data.decode("latin-1", "ignore")
    mapping: dict[int, str] = {}
    for block in re.findall(r"beginbfchar(.*?)endbfchar", text, re.S):
        for src, dst in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block):
            try:
                mapping[int(src, 16)] = _decode_utf16_hex(dst)
            except Exception:
                continue
    entry_re = re.compile(
        r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(?:<([0-9A-Fa-f]+)>|\[(.*?)\])",
        re.S,
    )
    for block in re.findall(r"beginbfrange(.*?)endbfrange", text, re.S):
        for m in entry_re.finditer(block):
            try:
                lo, hi = int(m.group(1), 16), int(m.group(2), 16)
            except ValueError:
                continue
            if hi < lo:
                continue
            if m.group(3):
                dst_hex = m.group(3)
                if len(dst_hex) % 2:
                    dst_hex += "0"
                try:
                    base_raw = bytes.fromhex(dst_hex)
                except Exception:
                    continue
                if not base_raw:
                    continue
                width = len(base_raw)
                base_val = int.from_bytes(base_raw, "big")
                for offset in range(min(hi - lo + 1, 65536)):
                    try:
                        val_hex = (base_val + offset).to_bytes(width, "big").hex()
                    except OverflowError:
                        break
                    mapping[lo + offset] = _decode_utf16_hex(val_hex)
            elif m.group(4):
                items = re.findall(r"<([0-9A-Fa-f]+)>", m.group(4))
                for offset, item in enumerate(items):
                    if lo + offset > hi:
                        break
                    mapping[lo + offset] = _decode_utf16_hex(item)
    return mapping


class _FontDecoder:
    """把文字绘制指令里的原始字符串按字体编码还原为 Unicode。"""

    def __init__(
        self,
        kind: str = "generic",
        mapping: dict[int, str] | None = None,
        code_bytes: int = 1,
    ):
        self.kind = kind
        self.mapping = mapping
        self.code_bytes = code_bytes

    def decode(self, raw: bytes) -> str:
        if not raw:
            return ""
        if self.kind == "ucs2":
            if len(raw) % 2:
                raw = raw[:-1]
            text = raw.decode("utf-16-be", "ignore").replace("\x00", "")
            return "".join(ch if ch.isprintable() else " " for ch in text).strip()
        if self.mapping:
            step = max(1, self.code_bytes)
            chars = []
            for i in range(0, len(raw) - step + 1, step):
                code = int.from_bytes(raw[i : i + step], "big") if step > 1 else raw[i]
                piece = self.mapping.get(code)
                if piece:
                    chars.append(piece)
            if chars:
                return "".join(chars).strip()
        return _decode_pdf_bytes(raw)


def _build_font_decoder(doc, xref: int) -> _FontDecoder:
    try:
        obj = _parse_pdf_obj(doc.xref_object(xref).encode("latin-1", "replace"))
    except Exception:
        obj = None
    if not isinstance(obj, dict):
        return _FontDecoder()
    subtype = obj.get("Subtype")
    encoding = obj.get("Encoding")
    encoding_name = encoding if isinstance(encoding, str) else ""
    upper_enc = encoding_name.upper()
    is_type0 = subtype == "Type0"
    mapping = None
    code_bytes = 2 if is_type0 else 1
    tu = obj.get("ToUnicode")
    if isinstance(tu, tuple) and len(tu) == 2 and tu[0] == "ref":
        try:
            cmap_data = doc.xref_stream(int(tu[1]))
            if isinstance(cmap_data, str):
                cmap_data = cmap_data.encode("latin-1", "replace")
            if cmap_data:
                mapping = _parse_tounicode_cmap(cmap_data) or None
        except Exception:
            mapping = None
    if is_type0 and ("UCS2" in upper_enc or "UTF16" in upper_enc):
        return _FontDecoder("ucs2")
    if mapping:
        return _FontDecoder("cmap", mapping, code_bytes)
    return _FontDecoder()


def _font_decoder_for(doc, res, font_name: str, cache: dict[int, _FontDecoder]) -> _FontDecoder:
    if not font_name or not isinstance(res, dict):
        return _FontDecoder()
    font_dict = None
    raw = res.get("Font")
    if isinstance(raw, tuple) and len(raw) == 2 and raw[0] == "ref":
        try:
            parsed = _parse_pdf_obj(doc.xref_object(int(raw[1])).encode("latin-1", "replace"))
            if isinstance(parsed, dict):
                font_dict = parsed
        except Exception:
            font_dict = None
    elif isinstance(raw, dict):
        font_dict = raw
    if not isinstance(font_dict, dict):
        return _FontDecoder()
    entry = font_dict.get(font_name)
    if not (isinstance(entry, tuple) and len(entry) == 2 and entry[0] == "ref"):
        return _FontDecoder()
    xref = int(entry[1])
    if xref not in cache:
        cache[xref] = _build_font_decoder(doc, xref)
    return cache[xref]


# ---------------------------------------------------------------
# PDF 词法解析与内容流操作分组
# ---------------------------------------------------------------

_WS = b"\x00\t\n\x0c\r "
_DELIMS = b"()<>[]{}/%"
_NUMBER_RE = re.compile(rb"[+-]?(?:\d+\.\d*|\.\d+|\d+)")
_NAME_RE = re.compile(rb"[^\x00\t\n\x0c\r ()<>\[\]{}/%]+")
_KW_RE = re.compile(rb"[^\x00\t\n\x0c\r ()<>\[\]{}/%]+")


@dataclass
class _Tok:
    kind: str
    value: object
    start: int
    end: int


@dataclass
class _Val:
    value: object
    start: int
    end: int


@dataclass
class _Op:
    name: str
    args: list
    start: int
    end: int


def _decode_name(raw: bytes) -> str:
    out = bytearray()
    i = 0
    while i < len(raw):
        ch = raw[i]
        if ch == 35 and i + 2 < len(raw):
            try:
                out.append(int(raw[i + 1 : i + 3], 16))
                i += 3
                continue
            except ValueError:
                pass
        out.append(ch)
        i += 1
    try:
        return out.decode("utf-8")
    except UnicodeDecodeError:
        return out.decode("latin-1")


def _lex(data: bytes) -> list[_Tok]:
    tokens: list[_Tok] = []
    i = 0
    n = len(data)
    while i < n:
        c = data[i]
        if c in _WS:
            i += 1
            continue
        if c == 37:  # %
            j = data.find(b"\n", i)
            i = n if j < 0 else j + 1
            continue
        if c == 40:  # (
            start = i
            i += 1
            depth = 1
            buf = bytearray()
            while i < n and depth:
                ch = data[i]
                if ch == 92:  # backslash
                    i += 1
                    if i >= n:
                        break
                    esc = data[i]
                    if esc in (110, 114, 116, 98, 102):
                        buf.extend({110: b"\n", 114: b"\r", 116: b"\t", 98: b"\b", 102: b"\f"}[esc])
                        i += 1
                    elif esc in (40, 41, 92):
                        buf.append(esc)
                        i += 1
                    elif 48 <= esc <= 55:
                        j = i
                        val = 0
                        cnt = 0
                        while j < n and cnt < 3 and 48 <= data[j] <= 55:
                            val = val * 8 + (data[j] - 48)
                            j += 1
                            cnt += 1
                        buf.append(val & 255)
                        i = j
                    elif esc == 13:
                        i += 1
                        if i < n and data[i] == 10:
                            i += 1
                    elif esc == 10:
                        i += 1
                    else:
                        buf.append(esc)
                        i += 1
                elif ch == 40:
                    depth += 1
                    buf.append(ch)
                    i += 1
                elif ch == 41:
                    depth -= 1
                    if depth:
                        buf.append(ch)
                    i += 1
                else:
                    buf.append(ch)
                    i += 1
            tokens.append(_Tok("str", bytes(buf), start, i))
            continue
        if c == 60:  # < or <<
            if i + 1 < n and data[i + 1] == 60:
                tokens.append(_Tok("dictstart", "<<", i, i + 2))
                i += 2
                continue
            start = i
            j = data.find(b">", i + 1)
            if j < 0:
                j = n
            digits = re.sub(rb"[^0-9A-Fa-f]", b"", data[i + 1 : j])
            if len(digits) % 2:
                digits += b"0"
            try:
                value = bytes.fromhex(digits.decode("ascii"))
            except Exception:
                value = b""
            tokens.append(_Tok("hex", value, start, min(j + 1, n)))
            i = min(j + 1, n)
            continue
        if c == 62:  # > or >>
            if i + 1 < n and data[i + 1] == 62:
                tokens.append(_Tok("dictend", ">>", i, i + 2))
                i += 2
            else:
                i += 1
            continue
        if c == 91:  # [
            tokens.append(_Tok("[", "[", i, i + 1))
            i += 1
            continue
        if c == 93:  # ]
            tokens.append(_Tok("]", "]", i, i + 1))
            i += 1
            continue
        if c == 47:  # /
            start = i
            i += 1
            m = _NAME_RE.match(data, i)
            if m:
                i = m.end()
            tokens.append(_Tok("name", _decode_name(data[start + 1 : i]), start, i))
            continue
        if c in (123, 125):  # { }
            tokens.append(_Tok("kw", chr(c), i, i + 1))
            i += 1
            continue
        m = _NUMBER_RE.match(data, i)
        if m:
            tokens.append(_Tok("num", float(m.group(0)), i, m.end()))
            i = m.end()
            continue
        m = _KW_RE.match(data, i)
        if m:
            start = i
            word = m.group(0).decode("latin-1")
            i = m.end()
            low = word.lower()
            if low == "true":
                tokens.append(_Tok("kw", True, start, i))
            elif low == "false":
                tokens.append(_Tok("kw", False, start, i))
            elif low == "null":
                tokens.append(_Tok("kw", None, start, i))
            else:
                tokens.append(_Tok("kw", word, start, i))
            if word.upper() == "BI":
                # 跳过内联图片的二进制数据，直到独立成词的 EI
                id_match = re.search(rb"(?<=[\x00\t\n\x0c\r ])ID(?=[\x00\t\n\x0c\r ])", data[i:])
                if id_match:
                    j = i + id_match.end()
                    if j < n and data[j] in _WS:
                        j += 1
                    ei_match = re.search(
                        rb"[\x00\t\n\x0c\r ]EI(?=[\x00\t\n\x0c\r ]|$)", data[j:]
                    )
                    if ei_match:
                        end = j + ei_match.end()
                        tokens[-1] = _Tok("kw", "BI", start, end)
                        i = end
                    else:
                        tokens[-1] = _Tok("kw", "BI", start, n)
                        i = n
            continue
        # 不明字符，跳过以避免死循环
        i += 1
    return tokens


def _parse_value(tokens: list[_Tok], i: int):
    tok = tokens[i]
    if tok.kind == "dictstart":
        result = {}
        i += 1
        while i < len(tokens) and tokens[i].kind != "dictend":
            key = tokens[i]
            if key.kind != "name":
                i += 1
                continue
            if i + 1 >= len(tokens):
                break
            val, i = _parse_value(tokens, i + 1)
            result[key.value] = val
        if i < len(tokens):
            i += 1
        return result, i
    if tok.kind == "[":
        arr = []
        i += 1
        while i < len(tokens) and tokens[i].kind != "]":
            val, i = _parse_value(tokens, i)
            arr.append(val)
        if i < len(tokens):
            i += 1
        return arr, i
    if tok.kind == "num":
        if (
            i + 2 < len(tokens)
            and tokens[i + 1].kind == "num"
            and tokens[i + 2].kind == "kw"
            and tokens[i + 2].value == "R"
        ):
            try:
                if float(tok.value).is_integer() and float(tokens[i + 1].value).is_integer():
                    return ("ref", int(tok.value)), i + 3
            except Exception:
                pass
        return tok.value, i + 1
    return tok.value, i + 1


def _parse_pdf_obj(data: bytes):
    tokens = _lex(data)
    if not tokens:
        return None
    try:
        value, _ = _parse_value(tokens, 0)
        return value
    except Exception:
        return None


def _ops_from_tokens(tokens: list[_Tok]) -> list[_Op]:
    ops: list[_Op] = []
    operands: list[_Val] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.kind in ("[", "dictstart"):
            value, j = _parse_value(tokens, i)
            end = tokens[j - 1].end if j > i else tok.end
            operands.append(_Val(value, tok.start, end))
            i = j
            continue
        if tok.kind == "kw":
            value = tok.value
            if isinstance(value, bool) or value is None:
                operands.append(_Val(value, tok.start, tok.end))
                i += 1
                continue
            start = operands[0].start if operands else tok.start
            ops.append(_Op(value, operands, start, tok.end))
            operands = []
            i += 1
            continue
        operands.append(_Val(tok.value, tok.start, tok.end))
        i += 1
    return ops


def _nums(op: _Op) -> list[float]:
    out = []
    for arg in op.args:
        value = arg.value
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return []
        out.append(float(value))
    return out


def _first_num(args, index: int, default: float = 0.0) -> float:
    if index < len(args):
        value = args[index].value
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return default


# ---------------------------------------------------------------
# 页面 / 表单绘制遍历
# ---------------------------------------------------------------


@dataclass
class _Trace:
    text: str
    bbox: tuple
    size: float
    color: tuple
    opacity: float
    dir: tuple
    layer: str
    used: bool = False
    angle: float = 0.0
    norm: str = ""
    has_word: bool = False


@dataclass
class _TextItem:
    page_number: int
    start: int
    end: int
    source_xref: int
    text: str
    bbox: tuple | None
    size: float
    color: tuple
    opacity: float
    rotation: float
    font: str
    ocgs: tuple = ()
    tiling: bool = False
    reasons: list = field(default_factory=list)
    trace_entries: list = field(default_factory=list)
    order: int = 0


@dataclass
class _ImageItem:
    page_number: int
    start: int
    end: int
    source_xref: int
    xref: int
    bbox: tuple
    alpha: float
    blend: str
    smask: bool
    image_mask: bool
    ocgs: tuple
    order: int
    cover: float = 0.0
    rotation: float = 0.0
    skew: bool = False
    tiling: bool = False
    reasons: list = field(default_factory=list)
    trace_entries: list = field(default_factory=list)


@dataclass
class _OcgItem:
    page_number: int
    start: int
    end: int
    source_xref: int
    name: str
    xref: int
    order: int
    ocgs: tuple


@dataclass
class _VectorItem:
    page_number: int
    start: int
    end: int
    source_xref: int
    bbox: tuple
    color: tuple
    opacity: float
    rotation: float
    all_light: bool
    any_transparent: bool
    all_diagonal: bool
    ocgs: tuple
    order: int


def _state_copy(state: dict) -> dict:
    return dict(state)


class _Walker:
    def __init__(self, doc, page, page_number: int, ocg_names: dict):
        self.doc = doc
        self.page = page
        self.page_number = page_number
        self.ocg_names = ocg_names or {}
        self.trans = tuple(page.transformation_matrix)
        self.page_w = float(page.rect.width)
        self.page_h = float(page.rect.height)
        self.page_area = max(1.0, self.page_w * self.page_h)
        self.texts: list[_TextItem] = []
        self.images: list[_ImageItem] = []
        self.ocgs: list[_OcgItem] = []
        self.vectors: list[_VectorItem] = []
        self._xobj_cache: dict[int, dict] = {}
        self._walked_patterns: set[int] = set()
        self._font_decoders: dict[int, _FontDecoder] = {}
        self.order = 0
        self.light_threshold = 0.60
        self.opacity_threshold = 0.85
        self._page_res = None

    # ---- 资源与对象 ----

    def _load_obj(self, xref: int):
        try:
            text = self.doc.xref_object(xref)
        except Exception:
            return None
        if not text:
            return None
        try:
            return _parse_pdf_obj(text.encode("latin-1", "replace"))
        except Exception:
            return None

    def _resolve(self, value):
        if isinstance(value, tuple) and len(value) == 2 and value[0] == "ref":
            return self._load_obj(value[1])
        return value

    def _page_resources(self) -> dict:
        if self._page_res is not None:
            return self._page_res
        xref = self.page.xref
        for _ in range(32):
            if not xref:
                break
            try:
                kind, val = self.doc.xref_get_key(xref, "Resources")
            except Exception:
                break
            if kind == "xref":
                try:
                    obj = self._load_obj(int(str(val).split()[0]))
                except Exception:
                    obj = None
                if isinstance(obj, dict):
                    self._page_res = obj
                    return obj
                break
            if kind == "dict":
                obj = _parse_pdf_obj(str(val).encode("latin-1", "replace"))
                if isinstance(obj, dict):
                    self._page_res = obj
                    return obj
                break
            try:
                pk, parent = self.doc.xref_get_key(xref, "Parent")
            except Exception:
                break
            if pk != "xref":
                break
            try:
                xref = int(str(parent).split()[0])
            except Exception:
                break
        self._page_res = {}
        return {}

    def _res_dict(self, res, category: str) -> dict:
        if not isinstance(res, dict):
            return {}
        value = self._resolve(res.get(category))
        return value if isinstance(value, dict) else {}

    def _xobj_info(self, xref: int) -> dict:
        if xref in self._xobj_cache:
            return self._xobj_cache[xref]
        obj = self._load_obj(xref)
        if not isinstance(obj, dict):
            obj = {}
        info = {
            "xref": xref,
            "subtype": obj.get("Subtype") if isinstance(obj.get("Subtype"), str) else "",
            "dict": obj,
            "smask": False,
            "image_mask": False,
            "matrix": (1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
            "resources": None,
            "oc": "",
        }
        subtype = info["subtype"]
        if subtype == "Image":
            smask = obj.get("SMask")
            info["smask"] = smask is not None and smask != "None"
            info["image_mask"] = bool(obj.get("ImageMask"))
        elif subtype == "Form":
            matrix = _num_list(obj.get("Matrix"))
            if len(matrix) == 6:
                info["matrix"] = tuple(matrix)
            res = obj.get("Resources")
            if res is not None:
                info["resources"] = self._resolve(res)
            info["oc"] = self._oc_name_from_val(obj.get("OC"))
        self._xobj_cache[xref] = info
        return info

    def _ocg_name_from_obj(self, xref: int) -> str:
        obj = self._load_obj(xref)
        if not isinstance(obj, dict):
            return ""
        name = obj.get("Name")
        if isinstance(name, (bytes, bytearray)):
            return _decode_pdf_bytes(bytes(name))
        if isinstance(name, str):
            return name
        return ""

    def _oc_name_from_val(self, value) -> str:
        if isinstance(value, tuple) and len(value) == 2 and value[0] == "ref":
            xref = value[1]
            return self.ocg_names.get(xref) or self._ocg_name_from_obj(xref)
        if isinstance(value, dict):
            ocgs = value.get("OCGs")
            if isinstance(ocgs, list) and ocgs:
                first = ocgs[0]
                if isinstance(first, tuple) and first[0] == "ref":
                    return self.ocg_names.get(first[1]) or self._ocg_name_from_obj(first[1])
            elif isinstance(ocgs, tuple) and ocgs and ocgs[0] == "ref":
                return self.ocg_names.get(ocgs[1]) or self._ocg_name_from_obj(ocgs[1])
            name = value.get("Name")
            if isinstance(name, (bytes, bytearray)):
                return _decode_pdf_bytes(bytes(name))
            if isinstance(name, str):
                return name
        return ""

    def _ocxref_from_val(self, value) -> int:
        if isinstance(value, tuple) and len(value) == 2 and value[0] == "ref":
            return int(value[1])
        if isinstance(value, dict):
            ocgs = value.get("OCGs")
            if isinstance(ocgs, list) and ocgs:
                first = ocgs[0]
                if isinstance(first, tuple) and first[0] == "ref":
                    return int(first[1])
            elif isinstance(ocgs, tuple) and ocgs and ocgs[0] == "ref":
                return int(ocgs[1])
            if isinstance(value.get("OC"), tuple):
                return self._ocxref_from_val(value.get("OC"))
        return 0

    def _gs_state(self, res, name: str) -> dict | None:
        gs_dict = self._res_dict(res, "ExtGState")
        value = self._resolve(gs_dict.get(name))
        if not isinstance(value, dict):
            return None

        def as_float(key, default=1.0):
            item = value.get(key)
            if isinstance(item, (int, float)) and not isinstance(item, bool):
                return float(item)
            return default

        blend = value.get("BM")
        if isinstance(blend, list) and blend:
            blend = blend[0]
        if not isinstance(blend, str):
            blend = "Normal"
        smask = value.get("SMask")
        has_smask = smask is not None and smask != "None"
        return {
            "ca": as_float("ca", 1.0),
            "CA": as_float("CA", 1.0),
            "blend": blend,
            "softmask": has_smask,
        }

    # ---- 遍历 ----

    def walk(self):
        try:
            data = self.page.read_contents()
        except Exception:
            return
        if not data:
            return
        state = {
            "ctm": (1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
            "fill": (0.0, 0.0, 0.0),
            "stroke": (0.0, 0.0, 0.0),
            "ca": 1.0,
            "CA": 1.0,
            "blend": "Normal",
            "softmask": False,
            "fill_pattern": "",
            "stroke_pattern": "",
            "fill_cs": "",
            "stroke_cs": "",
            "font": "",
            "font_size": 0.0,
            "render": 0,
            "rise": 0.0,
            "char_space": 0.0,
            "word_space": 0.0,
            "hscale": 1.0,
            "leading": 0.0,
        }
        self._walk_stream(data, self._page_resources(), state, 0, (), [], False)

    def _walk_stream(
        self,
        data: bytes,
        res: dict,
        state: dict,
        source_xref: int,
        form_stack: tuple,
        active_ocgs: list,
        in_pattern: bool = False,
    ):
        ops = _ops_from_tokens(_lex(data))
        if not ops:
            return

        root_ctx = {
            "id": 0,
            "parent": None,
            "start": 0,
            "end": len(data),
            "paints": [],
            "has_other": False,
            "children": [],
        }
        ctx_stack = [root_ctx]
        ctx_next_id = 1
        gstack = []
        mc_stack = []
        active = list(active_ocgs)

        path_pts: list[tuple[float, float]] = []
        path_segs = 0
        path_curves = 0
        path_subpaths = 0

        in_text = False
        bt_start = 0
        text_shows: list[dict] = []
        tm = tlm = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

        def page_point(x, y, ctm):
            px, py = _pt(ctm, x, y)
            return _pt(self.trans, px, py)

        def mark_other():
            ctx_stack[-1]["has_other"] = True

        def reset_path():
            nonlocal path_pts, path_segs, path_curves, path_subpaths
            path_pts = []
            path_segs = 0
            path_curves = 0
            path_subpaths = 0

        def show_payload(value) -> bytes:
            if isinstance(value, (bytes, bytearray)):
                return bytes(value)
            if isinstance(value, list):
                return b"".join(
                    bytes(el) for el in value if isinstance(el, (bytes, bytearray))
                )
            return b""

        def record_show(value):
            if not in_text:
                return
            text_shows.append(
                {
                    "bytes": show_payload(value),
                    "tm": tm,
                    "ctm": state["ctm"],
                    "font": state["font"],
                    "font_size": float(state["font_size"]),
                    "hscale": float(state["hscale"]) or 1.0,
                    "rise": float(state["rise"]),
                    "render": int(state["render"]),
                    "ca": state["ca"],
                    "CA": state["CA"],
                    "fill": state["fill"],
                    "stroke": state["stroke"],
                }
            )

        for op in ops:
            name = op.name
            args = op.args

            # ---------- 图形状态 ----------
            if name == "q":
                gstack.append((state, ctx_stack[-1]))
                state = _state_copy(state)
                parent = ctx_stack[-1]
                child = {
                    "id": ctx_next_id,
                    "parent": parent,
                    "start": op.start,
                    "end": None,
                    "paints": [],
                    "has_other": False,
                    "children": [],
                }
                ctx_next_id += 1
                parent["children"].append(child)
                ctx_stack.append(child)
                continue
            if name == "Q":
                if gstack:
                    state, _parent_ctx = gstack.pop()
                    cur = ctx_stack.pop()
                    cur["end"] = op.end
                continue
            if name == "cm":
                nums = _nums(op)
                if len(nums) == 6:
                    state["ctm"] = _mat_mul(state["ctm"], tuple(nums))
                continue
            if name in ("rg", "RG", "g", "G", "k", "K"):
                nums = _nums(op)
                if name == "g" and len(nums) >= 1:
                    color = (nums[0], nums[0], nums[0])
                elif name == "G" and len(nums) >= 1:
                    color = (nums[0], nums[0], nums[0])
                elif name in ("rg", "RG") and len(nums) >= 3:
                    color = (nums[0], nums[1], nums[2])
                elif name in ("k", "K") and len(nums) >= 4:
                    c, m, y, k = nums[:4]
                    color = ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
                else:
                    color = None
                if color is not None:
                    state["fill" if name in ("rg", "g", "k") else "stroke"] = _clamp_rgb(color)
                if name in ("rg", "g", "k"):
                    state["fill_pattern"] = ""
                else:
                    state["stroke_pattern"] = ""
                continue
            if name in ("cs", "CS") and args and isinstance(args[0].value, str):
                if name == "cs":
                    state["fill_cs"] = args[0].value
                    state["fill_pattern"] = ""
                else:
                    state["stroke_cs"] = args[0].value
                    state["stroke_pattern"] = ""
                continue
            if name in ("sc", "scn", "SC", "SCN"):
                nums = _nums(op)
                pattern_name = args[0].value if args and isinstance(args[0].value, str) else ""
                is_fill = name in ("sc", "scn")
                if pattern_name and name in ("scn", "SCN"):
                    state["fill_pattern" if is_fill else "stroke_pattern"] = pattern_name
                else:
                    state["fill_pattern" if is_fill else "stroke_pattern"] = ""
                if not pattern_name and len(nums) in (1, 3, 4):
                    color = _clamp_rgb(tuple(nums))
                    state["fill" if name in ("sc", "scn") else "stroke"] = color
                continue
            if name == "gs" and args and isinstance(args[0].value, str):
                gs = self._gs_state(res, args[0].value)
                if gs:
                    state["ca"] = gs["ca"]
                    state["CA"] = gs["CA"]
                    state["blend"] = gs["blend"]
                    state["softmask"] = gs["softmask"]
                continue

            # ---------- 标记内容 / OCG ----------
            if name in ("BMC", "BDC"):
                ocg_name = ""
                ocg_xref = 0
                if name == "BDC":
                    tag = args[0].value if len(args) >= 1 and isinstance(args[0].value, str) else ""
                    prop = args[1].value if len(args) >= 2 else None
                    if tag == "OC":
                        if isinstance(prop, str):
                            props = self._res_dict(res, "Properties")
                            pval = props.get(prop)
                            if isinstance(pval, tuple) and pval and pval[0] == "ref":
                                ocg_xref = int(pval[1])
                                ocg_name = self.ocg_names.get(ocg_xref) or self._ocg_name_from_obj(ocg_xref)
                            else:
                                ocg_xref = self._ocxref_from_val(pval)
                                ocg_name = self._oc_name_from_val(pval)
                        else:
                            ocg_xref = self._ocxref_from_val(prop)
                            ocg_name = self._oc_name_from_val(prop)
                mc_stack.append(
                    {
                        "ocg_name": ocg_name,
                        "ocg_xref": ocg_xref,
                        "start": op.start,
                        "is_wm": _is_wm_layer(ocg_name),
                    }
                )
                if ocg_name:
                    active.append(ocg_name)
                continue
            if name == "EMC":
                if mc_stack:
                    entry = mc_stack.pop()
                    if entry["ocg_name"]:
                        for pos in range(len(active) - 1, -1, -1):
                            if active[pos] == entry["ocg_name"]:
                                active.pop(pos)
                                break
                    if entry["is_wm"]:
                        self.ocgs.append(
                            _OcgItem(
                                page_number=self.page_number,
                                start=entry["start"],
                                end=op.end,
                                source_xref=source_xref,
                                name=entry["ocg_name"],
                                xref=entry["ocg_xref"],
                                order=self.order,
                                ocgs=tuple(active),
                            )
                        )
                        self.order += 1
                continue

            # ---------- 文本 ----------
            if name == "BT":
                in_text = True
                bt_start = op.start
                text_shows = []
                tm = tlm = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
                continue
            if name == "ET":
                if in_text and text_shows:
                    visible = [
                        s
                        for s in text_shows
                        if s["font_size"] > 0 and s["render"] not in (3, 7) and s["bytes"]
                    ]
                    if visible:
                        primary = max(visible, key=lambda s: len(s["bytes"]))
                        render = int(primary["render"])
                        size = float(primary["font_size"])
                        hscale = float(primary["hscale"]) or 1.0
                        ts = (size * hscale, 0.0, 0.0, size, 0.0, float(primary["rise"]))
                        trm = _mat_mul(primary["ctm"], _mat_mul(primary["tm"], ts))
                        rot = math.degrees(math.atan2(trm[1], trm[0]))
                        eff_size = math.hypot(trm[2], trm[3]) or size
                        fill_part = render in (0, 2, 4, 6)
                        stroke_part = render in (1, 2, 5, 6)
                        if fill_part and stroke_part:
                            color = primary["fill"]
                            alpha = min(primary["ca"], primary["CA"])
                        elif fill_part:
                            color = primary["fill"]
                            alpha = primary["ca"]
                        else:
                            color = primary["stroke"]
                            alpha = primary["CA"]
                        pieces = []
                        box = None
                        for show in visible:
                            raw_show = show["bytes"]
                            decoder = _font_decoder_for(
                                self.doc, res, show["font"], self._font_decoders
                            )
                            piece = decoder.decode(raw_show)
                            pieces.append(piece)
                            s_size = float(show["font_size"])
                            s_hscale = float(show["hscale"]) or 1.0
                            s_ts = (
                                s_size * s_hscale,
                                0.0,
                                0.0,
                                s_size,
                                0.0,
                                float(show["rise"]),
                            )
                            s_trm = _mat_mul(show["ctm"], _mat_mul(show["tm"], s_ts))
                            if piece:
                                adv = max(1.0, _text_advance_em(piece) * s_hscale)
                            else:
                                units = (
                                    len(raw_show) // 2
                                    if len(raw_show) >= 2 and len(raw_show) % 2 == 0
                                    else len(raw_show)
                                )
                                adv = max(1.0, units * 0.55 * s_hscale)
                            corners = [
                                page_point(0.0, -0.22, s_trm),
                                page_point(adv, -0.22, s_trm),
                                page_point(adv, 0.92, s_trm),
                                page_point(0.0, 0.92, s_trm),
                            ]
                            box = _union_bbox(box, _bbox_of(corners))
                        if box is not None:
                            decoded = "".join(pieces).strip()
                            self.texts.append(
                                _TextItem(
                                    page_number=self.page_number,
                                    start=bt_start,
                                    end=op.end,
                                    source_xref=source_xref,
                                    text=decoded,
                                    bbox=box,
                                    size=eff_size,
                                    color=_clamp_rgb(color),
                                    opacity=max(0.0, min(1.0, alpha)),
                                    rotation=round(_angle_norm(rot), 1),
                                    font=str(primary["font"]),
                                    ocgs=tuple(active),
                                    tiling=in_pattern,
                                    order=self.order,
                                )
                            )
                            self.order += 1
                            mark_other()
                in_text = False
                text_shows = []
                continue
            if name == "Tf":
                if len(args) >= 2:
                    if isinstance(args[0].value, str):
                        state["font"] = args[0].value
                    state["font_size"] = _first_num(args, 1, state["font_size"])
                continue
            if name == "Tr":
                state["render"] = int(_first_num(args, 0, 0))
                continue
            if name == "Ts":
                state["rise"] = _first_num(args, 0, 0)
                continue
            if name == "Tc":
                state["char_space"] = _first_num(args, 0, 0)
                continue
            if name == "Tw":
                state["word_space"] = _first_num(args, 0, 0)
                continue
            if name == "Tz":
                state["hscale"] = _first_num(args, 0, 100) / 100.0
                continue
            if name == "TL":
                state["leading"] = _first_num(args, 0, 0)
                continue
            if name == "Tm" and len(args) >= 6:
                nums = _nums(op)
                if len(nums) == 6:
                    tm = tlm = tuple(nums)
                continue
            if name in ("Td", "TD") and len(args) >= 2:
                tx = _first_num(args, 0, 0)
                ty = _first_num(args, 1, 0)
                if name == "TD":
                    state["leading"] = -ty
                tlm = _mat_mul((1.0, 0.0, 0.0, 1.0, tx, ty), tlm)
                tm = tlm
                continue
            if name == "T*":
                tlm = _mat_mul((1.0, 0.0, 0.0, 1.0, 0.0, -float(state["leading"])), tlm)
                tm = tlm
                continue
            if name in ("Tj", "'", '"'):
                if name in ("'", '"'):
                    if not in_text:
                        continue
                    if name == '"' and len(args) >= 3:
                        state["word_space"] = _first_num(args, 0, state["word_space"])
                        state["char_space"] = _first_num(args, 1, state["char_space"])
                    tlm = _mat_mul((1.0, 0.0, 0.0, 1.0, 0.0, -float(state["leading"])), tlm)
                    tm = tlm
                    record_show(args[-1].value if args else b"")
                else:
                    record_show(args[0].value if args else b"")
                continue
            if name == "TJ":
                if args:
                    record_show(args[-1].value)
                continue

            # ---------- 路径 ----------
            if name == "m" and len(args) >= 2:
                x, y = _first_num(args, 0), _first_num(args, 1)
                path_pts.append(page_point(x, y, state["ctm"]))
                path_segs += 1
                path_subpaths += 1
                continue
            if name == "l" and len(args) >= 2:
                x, y = _first_num(args, 0), _first_num(args, 1)
                path_pts.append(page_point(x, y, state["ctm"]))
                path_segs += 1
                continue
            if name in ("c", "v", "y"):
                nums = _nums(op)
                if name == "c" and len(nums) >= 6:
                    for k in range(0, 6, 2):
                        path_pts.append(page_point(nums[k], nums[k + 1], state["ctm"]))
                elif len(nums) >= 4:
                    for k in range(0, 4, 2):
                        path_pts.append(page_point(nums[k], nums[k + 1], state["ctm"]))
                path_segs += 1
                path_curves += 1
                continue
            if name == "re" and len(args) >= 4:
                x, y = _first_num(args, 0), _first_num(args, 1)
                w, h = _first_num(args, 2), _first_num(args, 3)
                for px, py in ((x, y), (x + w, y), (x + w, y + h), (x, y + h)):
                    path_pts.append(page_point(px, py, state["ctm"]))
                path_segs += 4
                path_subpaths += 1
                continue
            if name == "h":
                continue
            if name in ("S", "s", "f", "F", "f*", "B", "B*", "b", "b*", "n"):
                if name == "n":
                    reset_path()
                    continue
                if path_pts and ctx_stack[-1]["id"] != 0:
                    fill_part = name in ("f", "F", "f*", "B", "B*", "b", "b*")
                    stroke_part = name in ("S", "s", "B", "B*", "b", "b*")
                    fill_pattern = state["fill_pattern"] if fill_part else ""
                    stroke_pattern = state["stroke_pattern"] if stroke_part else ""
                    if fill_pattern:
                        self._walk_pattern(fill_pattern, res, state, form_stack, active, in_pattern)
                    if stroke_pattern and stroke_pattern != fill_pattern:
                        self._walk_pattern(stroke_pattern, res, state, form_stack, active, in_pattern)
                    fill_low = _is_light(state["fill"], self.light_threshold) or state["ca"] < self.opacity_threshold or state["blend"] != "Normal" or state["softmask"]
                    stroke_low = _is_light(state["stroke"], self.light_threshold) or state["CA"] < self.opacity_threshold or state["blend"] != "Normal" or state["softmask"]
                    if fill_pattern:
                        fill_low = False
                    if stroke_pattern:
                        stroke_low = False
                    if fill_part and stroke_part:
                        low = fill_low and stroke_low
                        alpha = min(state["ca"], state["CA"])
                        color = state["fill"]
                    elif fill_part:
                        low = fill_low
                        alpha = state["ca"]
                        color = state["fill"]
                    else:
                        low = stroke_low
                        alpha = state["CA"]
                        color = state["stroke"]
                    ctm = state["ctm"]
                    ctx_stack[-1]["paints"].append(
                        {
                            "bbox": _bbox_of(path_pts),
                            "low": bool(low),
                            "alpha": float(alpha),
                            "color": tuple(_clamp_rgb(color)),
                            "angle": math.degrees(math.atan2(ctm[1], ctm[0])),
                            "segs": path_segs,
                            "curves": path_curves,
                            "subpaths": path_subpaths,
                        }
                    )
                reset_path()
                continue

            # ---------- XObject ----------
            if name == "Do" and args and isinstance(args[0].value, str):
                if not isinstance(res, dict):
                    continue
                xobjs = self._res_dict(res, "XObject")
                entry = xobjs.get(args[0].value)
                if not (isinstance(entry, tuple) and len(entry) == 2 and entry[0] == "ref"):
                    continue
                xref = int(entry[1])
                info = self._xobj_info(xref)
                subtype = info["subtype"]
                ctm = state["ctm"]
                span_start = args[0].start
                span_end = op.end
                if subtype == "Image":
                    corners = [
                        page_point(0.0, 0.0, ctm),
                        page_point(1.0, 0.0, ctm),
                        page_point(1.0, 1.0, ctm),
                        page_point(0.0, 1.0, ctm),
                    ]
                    box = _bbox_of(corners)
                    a, b, c, d, _, _ = ctm
                    l1 = math.hypot(a, b)
                    l2 = math.hypot(c, d)
                    rot_angle = 0.0
                    skew = False
                    if l1 > 1e-9 and l2 > 1e-9:
                        rot_angle = math.degrees(math.atan2(b, a))
                        skew = abs(a * c + b * d) / (l1 * l2) > 0.06
                    ocgs = tuple(active)
                    img_oc = info.get("oc") or ""
                    if img_oc and img_oc not in ocgs:
                        ocgs = ocgs + (img_oc,)
                    self.images.append(
                        _ImageItem(
                            page_number=self.page_number,
                            start=span_start,
                            end=span_end,
                            source_xref=source_xref,
                            xref=xref,
                            bbox=box,
                            alpha=max(0.0, min(1.0, float(state["ca"]))),
                            blend=str(state["blend"]),
                            smask=bool(info["smask"]),
                            image_mask=bool(info["image_mask"]),
                            ocgs=ocgs,
                            order=self.order,
                            cover=_bbox_area(box) / self.page_area,
                            rotation=round(_angle_norm(rot_angle), 1),
                            skew=skew,
                            tiling=in_pattern,
                        )
                    )
                    self.order += 1
                    mark_other()
                    continue
                if subtype == "Form":
                    if len(form_stack) >= 8 or xref in form_stack:
                        continue
                    form_stream = None
                    try:
                        form_stream = self.doc.xref_stream(xref)
                    except Exception:
                        form_stream = None
                    if not form_stream:
                        continue
                    if isinstance(form_stream, str):
                        form_stream = form_stream.encode("latin-1", "replace")
                    form_res = info.get("resources")
                    if not isinstance(form_res, dict):
                        form_res = res
                    form_state = _state_copy(state)
                    form_state["ctm"] = _mat_mul(ctm, info["matrix"])
                    child_ocgs = list(active)
                    if info.get("oc") and info["oc"] not in child_ocgs:
                        child_ocgs.append(info["oc"])
                    self._walk_stream(
                        form_stream,
                        form_res,
                        form_state,
                        xref,
                        form_stack + (xref,),
                        child_ocgs,
                        in_pattern,
                    )
                    mark_other()
                    continue
                continue
            if name == "BI":
                mark_other()
                continue

        # ---- 未闭合 q 的上下文标记结束位置 ----
        for ctx in ctx_stack:
            if ctx["end"] is None:
                ctx["end"] = len(data)

        # ---- 为当前流的 q/Q 块生成矢量候选 ----
        def aggregate(ctx):
            paints = list(ctx["paints"])
            other = bool(ctx["has_other"])
            for child in ctx["children"]:
                child_paints, child_other = aggregate(child)
                paints.extend(child_paints)
                other = other or child_other
            ctx["agg_paints"] = paints
            ctx["agg_other"] = other
            return paints, other

        all_ctx = []

        def collect(ctx):
            all_ctx.append(ctx)
            for child in ctx["children"]:
                collect(child)

        collect(root_ctx)
        aggregate(root_ctx)

        raw_vectors = []
        for ctx in all_ctx:
            if ctx["id"] == 0 or ctx["end"] is None:
                continue
            if ctx["agg_other"] or not ctx["agg_paints"]:
                continue
            paints = ctx["agg_paints"]
            box = None
            for paint in paints:
                box = _union_bbox(box, paint["bbox"])
            if not box:
                continue
            w = box[2] - box[0]
            h = box[3] - box[1]
            cover = _bbox_area(box) / self.page_area
            segs = sum(p["segs"] for p in paints)
            curves = sum(p["curves"] for p in paints)
            subpaths = sum(p["subpaths"] for p in paints)
            if w < 24 or h < 24:
                continue
            complex_ok = curves >= 3 or (subpaths >= 4 and segs >= 12)
            if not complex_ok:
                continue
            all_light = all(p["low"] for p in paints)
            all_diagonal = all(_is_diagonal(p["angle"]) for p in paints)
            if not (all_light or all_diagonal):
                continue
            if cover < 0.015 or cover > 0.98:
                continue
            if cover > 0.94 and not all_diagonal:
                continue
            raw_vectors.append(
                (
                    ctx["start"],
                    ctx["end"],
                    box,
                    paints[0]["color"],
                    min(p["alpha"] for p in paints),
                    paints[0]["angle"],
                    all_light,
                    any(p["alpha"] < self.opacity_threshold for p in paints),
                    all_diagonal,
                )
            )

        # 保留最外层 q 块，去掉被包含的嵌套候选
        raw_vectors.sort(key=lambda rv: rv[1] - rv[0], reverse=True)
        kept: list[tuple[int, int]] = []
        for start, end, box, color, alpha, angle, all_light, transparent, all_diag in raw_vectors:
            if any(ks <= start and end <= ke for ks, ke in kept):
                continue
            kept.append((start, end))
            self.vectors.append(
                _VectorItem(
                    page_number=self.page_number,
                    start=start,
                    end=end,
                    source_xref=source_xref,
                    bbox=box,
                    color=color,
                    opacity=alpha,
                    rotation=round(_angle_norm(angle), 1),
                    all_light=all_light,
                    any_transparent=transparent,
                    all_diagonal=all_diag,
                    ocgs=tuple(active),
                    order=self.order,
                )
            )
            self.order += 1

    def _walk_pattern(self, name: str, res, state: dict, form_stack: tuple, active, in_pattern: bool):
        patterns = self._res_dict(res, "Pattern")
        entry = patterns.get(name)
        if isinstance(entry, tuple) and len(entry) == 2 and entry[0] == "ref":
            xref = int(entry[1])
        else:
            return
        if xref in self._walked_patterns or xref in form_stack:
            return
        obj = self._load_obj(xref)
        if not isinstance(obj, dict) or obj.get("PatternType") != 1:
            return
        try:
            stream = self.doc.xref_stream(xref)
        except Exception:
            return
        if not stream:
            return
        if isinstance(stream, str):
            stream = stream.encode("latin-1", "replace")
        self._walked_patterns.add(xref)
        pat_res = self._resolve(obj.get("Resources"))
        if not isinstance(pat_res, dict):
            pat_res = res
        matrix = _num_list(obj.get("Matrix"))
        if len(matrix) != 6:
            matrix = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
        pat_state = _state_copy(state)
        pat_state["ctm"] = _mat_mul(state["ctm"], tuple(matrix))
        pat_state["fill_pattern"] = ""
        pat_state["stroke_pattern"] = ""
        self._walk_stream(
            stream,
            pat_res,
            pat_state,
            xref,
            form_stack + (xref,),
            list(active),
            True,
        )


# ---------------------------------------------------------------
# 页面分析
# ---------------------------------------------------------------


def _collect_traces(page) -> list[_Trace]:
    traces: list[_Trace] = []
    try:
        items = page.get_texttrace()
    except Exception:
        return traces
    for item in items:
        try:
            text = "".join(chr(c[0]) for c in item.get("chars", []))
        except Exception:
            continue
        if not text.strip():
            continue
        color = _clamp_rgb(item.get("color") or (0.0, 0.0, 0.0))
        direction = item.get("dir") or (1.0, 0.0)
        raw_opacity = item.get("opacity")
        opacity = 1.0 if raw_opacity is None else float(raw_opacity)
        try:
            bbox = tuple(float(v) for v in item["bbox"])
        except Exception:
            continue
        if len(bbox) != 4:
            continue
        direction = (float(direction[0]), float(direction[1]))
        traces.append(
            _Trace(
                text=text,
                bbox=bbox,
                size=float(item.get("size", 0.0) or 0.0),
                color=color,
                opacity=max(0.0, min(1.0, opacity)),
                dir=direction,
                layer=str(item.get("layer") or ""),
                angle=_angle_norm(math.degrees(math.atan2(-direction[1], direction[0]))),
                norm=_PUNCT_RE.sub("", text).casefold(),
                has_word=any(ch.isalnum() for ch in text),
            )
        )
    return traces


def _weighted_median(pairs: list[tuple[float, float]]) -> float:
    if not pairs:
        return 12.0
    pairs = sorted(pairs)
    total = sum(weight for _, weight in pairs)
    acc = 0.0
    for value, weight in pairs:
        acc += weight
        if acc >= total / 2.0:
            return value
    return pairs[-1][0]


def _body_font_size(traces: list[_Trace]) -> float:
    strong = []
    any_size = []
    for entry in traces:
        if not (4.0 < entry.size < 75.0):
            continue
        weight = max(1, len(entry.text.strip()))
        any_size.append((entry.size, weight))
        if (
            entry.opacity >= 0.85
            and min(entry.color) < 0.55
            and abs(entry.dir[0]) > 0.95
            and abs(entry.dir[1]) < 0.12
        ):
            strong.append((entry.size, weight))
    return _weighted_median(strong or any_size or [])


def _pair_text_traces(texts: list[_TextItem], traces: list[_Trace]):
    """按真实文字内容把内容流文本块与 MuPDF 文字追踪配对。

    MuPDF 可能把一个 BT...ET 块拆成多个追踪条目，也可能把相邻块合并；
    因此优先按归一化文字精确匹配或连续拼接匹配，并校验字号/角度/颜色/透明度，
    不再按“同字号同颜色顺序”硬配，避免把 A 的追踪框和文字配到 B 的绘制块上。
    """
    if not traces:
        return
    by_norm: dict[str, list[int]] = defaultdict(list)
    for idx, entry in enumerate(traces):
        if entry.norm:
            by_norm[entry.norm].append(idx)
    cursor = 0

    def style_ok(entry: _Trace, item: _TextItem) -> bool:
        if abs(entry.size - item.size) > max(0.6, item.size * 0.08):
            return False
        if abs(entry.opacity - item.opacity) > 0.15:
            return False
        if max(abs(entry.color[i] - item.color[i]) for i in range(3)) > 0.18:
            return False
        diff = abs(((entry.angle - item.rotation + 180.0) % 360.0) - 180.0)
        return not (diff > 8.0 and abs(diff - 180.0) > 8.0)

    def loose_style_ok(entry: _Trace, item: _TextItem) -> bool:
        if abs(entry.size - item.size) > max(1.2, item.size * 0.15):
            return False
        diff = abs(((entry.angle - item.rotation + 180.0) % 360.0) - 180.0)
        return not (diff > 10.0 and abs(diff - 180.0) > 10.0)

    def apply(item: _TextItem, entries: list[_Trace]):
        for entry in entries:
            entry.used = True
        item.trace_entries = list(entries)
        joined = "".join(entry.text for entry in entries)
        if joined.strip():
            item.text = joined
        box = None
        for entry in entries:
            box = _union_bbox(box, entry.bbox)
        item.bbox = box
        first = entries[0]
        item.size = first.size
        item.color = first.color
        item.opacity = min(entry.opacity for entry in entries)
        item.rotation = round(first.angle, 1)
        layers = [entry.layer for entry in entries if entry.layer]
        if layers:
            item.ocgs = tuple(dict.fromkeys(list(item.ocgs) + layers))

    for item in texts:
        if item.size <= 0:
            continue
        dec = _PUNCT_RE.sub("", item.text).casefold()
        matched: list[_Trace] | None = None
        matched_start = -1

        if dec:
            # 1) 单个追踪条目与文本块完全一致
            for idx in by_norm.get(dec, []):
                entry = traces[idx]
                if entry.used:
                    continue
                if style_ok(entry, item) or loose_style_ok(entry, item):
                    matched = [entry]
                    matched_start = idx
                    break
            # 2) 一个文本块被拆成多个连续追踪条目，拼接后完全一致
            if matched is None:
                for start in range(cursor, len(traces)):
                    entry = traces[start]
                    if entry.used or not entry.norm or not dec.startswith(entry.norm):
                        continue
                    if not (style_ok(entry, item) or loose_style_ok(entry, item)):
                        continue
                    acc = entry.norm
                    group = [entry]
                    j = start + 1
                    while j < len(traces) and len(acc) < len(dec):
                        nxt = traces[j]
                        if nxt.used:
                            j += 1
                            continue
                        if not nxt.norm or not dec.startswith(acc + nxt.norm):
                            break
                        if not (style_ok(nxt, item) or loose_style_ok(nxt, item)):
                            break
                        group.append(nxt)
                        acc += nxt.norm
                        j += 1
                    if acc == dec:
                        matched = group
                        matched_start = start
                        break

        # 3) 字体确实无法解码（dec 为空）时，才退回到按顺序的样式匹配
        if matched is None and not dec:
            for idx in range(cursor, len(traces)):
                entry = traces[idx]
                if entry.used:
                    continue
                if style_ok(entry, item):
                    matched = [entry]
                    matched_start = idx
                    break

        if matched is not None:
            apply(item, matched)
            cursor = max(cursor, matched_start + len(matched))


def _dedupe_by_span(items: list, merge_fn):
    out = []
    seen: dict[tuple[int, int, int], object] = {}
    for item in items:
        key = (item.source_xref, item.start, item.end) if item.source_xref else None
        if key is not None and key in seen:
            merge_fn(seen[key], item)
            continue
        if key is not None:
            seen[key] = item
        out.append(item)
    return out


def _merge_image_into(prev: _ImageItem, other: _ImageItem):
    prev.bbox = _union_bbox(prev.bbox, other.bbox) or prev.bbox
    prev.alpha = min(prev.alpha, other.alpha)
    if other.ocgs:
        prev.ocgs = tuple(dict.fromkeys(list(prev.ocgs) + list(other.ocgs)))


def _merge_text_into(prev: _TextItem, other: _TextItem):
    prev.bbox = _union_bbox(prev.bbox, other.bbox)
    prev.opacity = min(prev.opacity, other.opacity)
    if other.ocgs:
        prev.ocgs = tuple(dict.fromkeys(list(prev.ocgs) + list(other.ocgs)))
    prev.trace_entries.extend(other.trace_entries)


def _merge_vector_into(prev: _VectorItem, other: _VectorItem):
    prev.bbox = _union_bbox(prev.bbox, other.bbox) or prev.bbox
    prev.opacity = min(prev.opacity, other.opacity)
    if other.ocgs:
        prev.ocgs = tuple(dict.fromkeys(list(prev.ocgs) + list(other.ocgs)))


class _TraceIndex:
    """按空间网格索引文本跨度，避免逐条两两比较。"""

    def __init__(self, traces: list[_Trace], cell: float = 64.0):
        self.traces = traces
        self.cell = cell
        self.grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        self.huge: list[int] = []
        for idx, entry in enumerate(traces):
            if not entry.has_word:
                continue
            x0, y0, x1, y1 = entry.bbox
            cx0 = int(math.floor(x0 / cell))
            cx1 = int(math.floor(x1 / cell))
            cy0 = int(math.floor(y0 / cell))
            cy1 = int(math.floor(y1 / cell))
            if (cx1 - cx0 + 1) * (cy1 - cy0 + 1) > 400:
                self.huge.append(idx)
                continue
            for cx in range(cx0, cx1 + 1):
                for cy in range(cy0, cy1 + 1):
                    self.grid[(cx, cy)].append(idx)

    def query(self, box) -> list[_Trace]:
        x0, y0, x1, y1 = box
        cell = self.cell
        cx0 = int(math.floor(x0 / cell))
        cx1 = int(math.floor(x1 / cell))
        cy0 = int(math.floor(y0 / cell))
        cy1 = int(math.floor(y1 / cell))
        seen: set[int] = set()
        out: list[_Trace] = []
        for cx in range(cx0, cx1 + 1):
            for cy in range(cy0, cy1 + 1):
                for idx in self.grid.get((cx, cy), ()):
                    if idx not in seen:
                        seen.add(idx)
                        out.append(self.traces[idx])
        for idx in self.huge:
            if idx not in seen:
                seen.add(idx)
                out.append(self.traces[idx])
        return out


def _image_overlaps_text(box, trace_index: _TraceIndex) -> bool:
    area = _bbox_area(box)
    if area <= 0:
        return False
    for entry in trace_index.query(box):
        inter = _overlap_area(box, entry.bbox)
        if inter >= max(8.0, 0.10 * area):
            return True
    return False


def _text_overlaps_smaller(item: _TextItem, trace_index: _TraceIndex) -> bool:
    box = item.bbox
    if not box:
        return False
    area = _bbox_area(box)
    if area <= 0:
        return False
    own = {id(e) for e in item.trace_entries}
    norm = _PUNCT_RE.sub("", item.text).casefold()
    for entry in trace_index.query(box):
        if id(entry) in own:
            continue
        if entry.norm == norm and item.text.strip():
            continue
        inter = _overlap_area(box, entry.bbox)
        if inter <= 0:
            continue
        e_area = _bbox_area(entry.bbox)
        smaller = entry.size < item.size * 0.85 or e_area < area * 0.5
        if smaller and inter >= max(12.0, 0.12 * area):
            return True
    return False


def _is_wm_keyword(text: str) -> bool:
    return _has_wm_word(text, _WM_WORDS)


def _analyze_page(
    doc,
    page,
    page_number: int,
    ocg_names: dict,
    light_threshold: float,
    opacity_threshold: float,
    size_ratio: float,
) -> PageReport:
    n_images = len(page.get_images(full=True))
    try:
        n_annots = sum(1 for _ in (page.annots() or []))
    except Exception:
        n_annots = 0

    traces = _collect_traces(page)
    body_size = _body_font_size(traces)
    walker = _Walker(doc, page, page_number, ocg_names)
    walker.light_threshold = light_threshold
    walker.opacity_threshold = opacity_threshold
    walker.walk()

    _pair_text_traces(walker.texts, traces)
    trace_index = _TraceIndex(traces)
    texts = _dedupe_by_span(walker.texts, _merge_text_into)
    images = _dedupe_by_span(walker.images, _merge_image_into)
    vectors = _dedupe_by_span(walker.vectors, _merge_vector_into)

    # 重新计算共享 Form 合并后的覆盖率
    for img in images:
        img.cover = _bbox_area(img.bbox) / walker.page_area

    candidates: list[Candidate] = []

    # ---------- OCG 图层候选（优先，覆盖范围内对象不再重复展示） ----------
    ocg_items = walker.ocgs
    ocg_spans = [(it.source_xref, it.start, it.end) for it in ocg_items]
    span_bbox: dict[tuple[int, int, int], tuple] = {}
    for item in list(texts) + list(images) + list(vectors):
        for span in ocg_spans:
            if span[0] == item.source_xref and span[1] <= item.start and item.end <= span[2]:
                if getattr(item, "bbox", None):
                    span_bbox[span] = _union_bbox(span_bbox.get(span), item.bbox)

    if ocg_items:
        grouped: dict[tuple[str, int, int], list[_OcgItem]] = defaultdict(list)
        for item in ocg_items:
            grouped[(item.name, item.xref, item.source_xref)].append(item)
        for (name, xref, source_xref), group in grouped.items():
            blocks = []
            seen_blocks = set()
            box = None
            for item in group:
                key = (item.start, item.end)
                if key not in seen_blocks:
                    seen_blocks.add(key)
                    blocks.append(key)
                box = _union_bbox(box, span_bbox.get((item.source_xref, item.start, item.end)))
            if not blocks:
                continue
            head = group[0]
            reasons = [f"可选内容图层“{name}”"]
            if source_xref:
                reasons.append("嵌入对象")
            candidates.append(
                Candidate(
                    page_number=page_number,
                    start=blocks[0][0],
                    end=blocks[0][1],
                    text=f"水印图层：{name}",
                    color_hex="#FFFFFF",
                    opacity=1.0,
                    size=0.0,
                    rotation=0.0,
                    font="ocg",
                    reasons=reasons,
                    bbox=box,
                    extra_blocks=blocks[1:],
                    kind="ocg",
                    source_xref=source_xref,
                )
            )

    def inside_ocg(item) -> bool:
        for s_xref, s_start, s_end in ocg_spans:
            if s_xref == item.source_xref and s_start <= item.start and item.end <= s_end:
                return True
        return False

    texts = [it for it in texts if not inside_ocg(it)]
    images = [it for it in images if not inside_ocg(it)]
    vectors = [it for it in vectors if not inside_ocg(it)]

    # ---------- 文字水印 ----------
    page_w, page_h = walker.page_w, walker.page_h

    # 平铺：同页重复出现的相同文字，跨较大版面范围
    groups: dict[tuple, list[_TextItem]] = defaultdict(list)
    for item in texts:
        norm = _PUNCT_RE.sub("", item.text).casefold()
        if len(norm) >= 2:
            groups[
                (
                    norm,
                    int(round(item.size * 2)),
                    _hex(item.color),
                    int(round(item.opacity * 20)),
                    item.font,
                )
            ].append(item)
    tiled_reason: dict[int, str] = {}
    for key, members in groups.items():
        if len(members) < 3:
            continue
        box = None
        for member in members:
            box = _union_bbox(box, member.bbox)
        if not box:
            continue
        cover = _bbox_area(box) / walker.page_area
        uw = box[2] - box[0]
        uh = box[3] - box[1]
        spread_ok = cover >= 0.06 or (uw >= 0.45 * page_w and uh >= 0.25 * page_h)
        if not spread_ok:
            continue
        style_cue = any(
            _is_light(m.color, light_threshold)
            or m.opacity < opacity_threshold
            or _is_diagonal(m.rotation)
            or _is_wm_keyword(m.text)
            for m in members
        )
        size_cue = any(m.size > 0 and m.size >= body_size * 1.15 for m in members)
        if not (style_cue or size_cue):
            continue
        if not style_cue:
            # 深色不透明、仅凭字号偏大的重复文字：必须是真正的多行多列铺开，
            # 避免把正文里反复出现的标题短语、栏目名当成平铺水印。
            if len(members) < 4:
                continue
            if not (uw >= 0.30 * page_w and uh >= 0.30 * page_h):
                continue
        label = f"平铺{len(members)}处"
        for member in members:
            tiled_reason[id(member)] = label

    text_candidates: list[Candidate] = []
    for item in texts:
        norm = _PUNCT_RE.sub("", item.text).casefold()
        if not norm:
            continue
        reasons: list[str] = []
        tilt = _tilt(item.rotation)
        diag = _is_diagonal(item.rotation)
        light = _is_light(item.color, light_threshold)
        alpha_low = item.opacity < opacity_threshold
        big = item.size > 0 and item.size >= body_size * size_ratio
        tiled = tiled_reason.get(id(item), "")
        overlap = _text_overlaps_smaller(item, trace_index)
        keyword = _is_wm_keyword(item.text)
        wm_layer = next((name for name in item.ocgs if _is_wm_layer(name)), "")
        tiling_cue = item.tiling and (
            keyword or len(norm) >= 4 or item.size >= body_size * 1.05 or light or alpha_low or diag
        )

        if light:
            reasons.append("浅色" + _hex(item.color))
        if alpha_low:
            reasons.append(f"半透明{item.opacity:.2f}")
        if big:
            reasons.append(f"大字号{item.size:.0f}")
        if diag:
            reasons.append(f"倾斜{tilt:.0f}°")
        if tiled:
            reasons.append(tiled)
        if overlap:
            reasons.append("遮挡正文")
        if wm_layer:
            reasons.append("水印图层" + wm_layer)
        if tiling_cue:
            reasons.append("平铺图案")
        if keyword and (
            big or diag or tiled or overlap or light or alpha_low or item.tiling
            or item.size >= body_size * 1.15 or abs(_angle_norm(item.rotation)) > 3
        ):
            reasons.append("水印关键词")
        if not reasons:
            continue
        only_low_contrast = all(
            reason.startswith("浅色") or reason.startswith("半透明") for reason in reasons
        )
        if only_low_contrast:
            if item.size > 0 and item.size < max(9.0, body_size * 0.7):
                continue
            if item.bbox and (
                item.bbox[3] <= page_h * 0.06 or item.bbox[1] >= page_h * 0.94
            ) and not diag:
                continue
        if len(norm) < 2 and not (big or diag or tiled or overlap or keyword):
            continue
        if item.source_xref:
            reasons.append("嵌入对象")
        text_candidates.append(
            Candidate(
                page_number=page_number,
                start=item.start,
                end=item.end,
                text=item.text or "(文字水印)",
                color_hex=_hex(item.color),
                opacity=item.opacity,
                size=item.size,
                rotation=item.rotation,
                font=item.font,
                reasons=reasons,
                bbox=item.bbox,
                kind="text",
                source_xref=item.source_xref,
            )
        )

    # 合并同页平铺的同款文字
    merged_text: dict[tuple, list[Candidate]] = {}
    for cand in text_candidates:
        key = (
            cand.text,
            cand.color_hex,
            round(cand.opacity, 2),
            round(cand.size, 1),
            cand.font,
            cand.source_xref,
        )
        merged_text.setdefault(key, []).append(cand)
    for group in merged_text.values():
        head = group[0]
        if len(group) > 1:
            blocks = []
            seen = set()
            box = None
            for member in group:
                for block in member.all_blocks():
                    if block not in seen:
                        seen.add(block)
                        blocks.append(block)
                box = _union_bbox(box, member.bbox)
            head.start, head.end = blocks[0]
            head.extra_blocks = blocks[1:]
            head.bbox = box
            for member in group[1:]:
                for reason in member.reasons:
                    if reason not in head.reasons:
                        head.reasons.append(reason)
            label = f"平铺{len(blocks)}处"
            if not any(reason.startswith("平铺") for reason in head.reasons):
                head.reasons.append(label)
        candidates.append(head)

    # ---------- 图片水印 ----------
    all_xrefs = {img.xref for img in images}
    page_has_text = bool(texts)
    unique_images = len(all_xrefs) == 1
    groups_img: dict[tuple[int, int], list[_ImageItem]] = defaultdict(list)
    for img in images:
        groups_img[(img.source_xref, img.xref)].append(img)

    for (source_xref, xref), group in groups_img.items():
        union_box = None
        for img in group:
            union_box = _union_bbox(union_box, img.bbox)
        union_cover = _bbox_area(union_box) / walker.page_area if union_box else 0.0
        any_alpha = any(
            img.smask or img.image_mask or img.alpha < opacity_threshold or img.blend != "Normal"
            for img in group
        )
        group_reason = ""
        if len(group) >= 2 and union_cover >= 0.03:
            uw = union_box[2] - union_box[0]
            uh = union_box[3] - union_box[1]
            if (
                any_alpha
                and (union_cover >= 0.03 or uw >= 0.3 * page_w or uh >= 0.3 * page_h)
            ) or union_cover >= 0.06 or len(group) >= 4:
                group_reason = f"平铺{len(group)}处"
        cands_for_group: list[Candidate] = []
        for img in group:
            has_alpha = img.smask or img.image_mask or img.alpha < opacity_threshold or img.blend != "Normal"
            if img.cover >= 0.90 and not has_alpha:
                continue
            reasons = []
            if has_alpha and 0.02 <= img.cover <= 0.97:
                if img.smask or img.image_mask:
                    reasons.append("蒙版图片")
                if img.alpha < opacity_threshold:
                    reasons.append(f"半透明图片{img.alpha:.2f}")
                if img.blend != "Normal":
                    reasons.append("混合模式" + img.blend)
            if _image_overlaps_text(img.bbox, trace_index):
                reasons.append("遮挡正文")
            if _is_diagonal(img.rotation) or img.skew:
                reasons.append("旋转/变形")
            wm_layer = next((name for name in img.ocgs if _is_wm_layer(name)), "")
            if wm_layer:
                reasons.append("水印图层" + wm_layer)
            if img.tiling:
                reasons.append("平铺图案")
            if unique_images and page_has_text and 0.04 <= img.cover < 0.75:
                reasons.append(f"整页唯一图片，占版面{img.cover * 100:.0f}%")
            if group_reason:
                reasons.append(group_reason)
            if img.cover < 0.015 and not group_reason and not img.tiling:
                reasons = []
            if not reasons:
                continue
            if source_xref:
                reasons.append("嵌入对象")
            cands_for_group.append(
                Candidate(
                    page_number=page_number,
                    start=img.start,
                    end=img.end,
                    text="(图片水印)",
                    color_hex="#FFFFFF",
                    opacity=img.alpha,
                    size=0.0,
                    rotation=img.rotation,
                    font="image",
                    reasons=reasons,
                    bbox=img.bbox,
                    kind="image",
                    source_xref=source_xref,
                )
            )
        if group_reason and cands_for_group:
            head = cands_for_group[0]
            for member in cands_for_group[1:]:
                head.extra_blocks.append((member.start, member.end))
                head.bbox = _union_bbox(head.bbox, member.bbox)
                for reason in member.reasons:
                    if reason not in head.reasons:
                        head.reasons.append(reason)
            if not any(reason.startswith("平铺") for reason in head.reasons):
                head.reasons.append(group_reason)
            candidates.append(head)
        else:
            candidates.extend(cands_for_group)

    # ---------- 矢量路径水印 ----------
    for vec in vectors:
        reasons = []
        if vec.all_light:
            reasons.append("浅色矢量路径")
        if vec.any_transparent:
            reasons.append("半透明矢量路径")
        if vec.all_diagonal:
            reasons.append("倾斜矢量路径")
        if not reasons:
            continue
        if vec.source_xref:
            reasons.append("嵌入对象")
        candidates.append(
            Candidate(
                page_number=page_number,
                start=vec.start,
                end=vec.end,
                text="(矢量水印)",
                color_hex=_hex(vec.color),
                opacity=vec.opacity,
                size=0.0,
                rotation=vec.rotation,
                font="vector",
                reasons=reasons,
                bbox=vec.bbox,
                kind="vector",
                source_xref=vec.source_xref,
            )
        )

    # ---------- 注释水印 ----------
    try:
        for annot in page.annots() or []:
            atype = annot.type[1] if annot.type else ""
            try:
                raw_opacity = annot.opacity
            except Exception:
                raw_opacity = None
            opacity = float(raw_opacity) if raw_opacity is not None else 1.0
            if opacity < 0:
                opacity = 1.0
            rect = annot.rect
            cover = (rect.width * rect.height) / walker.page_area
            include = False
            if atype in _ANNOT_ALWAYS:
                include = True
                if atype == "FreeText" and opacity >= opacity_threshold and cover < 0.04:
                    include = False
            elif atype in _ANNOT_SHAPES:
                include = opacity < opacity_threshold or cover >= 0.15
            if not include:
                continue
            info = annot.info or {}
            text = (info.get("content") or "").strip()
            if not text:
                text = f"(注释水印·{atype})"
            reasons = [f"注释对象{atype}"]
            if opacity < opacity_threshold:
                reasons.append(f"半透明{opacity:.2f}")
            if cover >= 0.15:
                reasons.append(f"占版面{cover * 100:.0f}%")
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
                    reasons=reasons,
                    bbox=(rect.x0, rect.y0, rect.x1, rect.y1),
                    kind="annotation",
                )
            )
    except Exception:
        pass

    # ---------- 页面说明 ----------
    notes = []
    has_scan = (
        not texts
        and any(
            img.cover >= 0.90
            and not (img.smask or img.image_mask or img.alpha < opacity_threshold)
            for img in walker.images
        )
    )
    if has_scan:
        notes.append("检测到整页扫描图：像素内水印无法按对象无损移除")
    if n_annots:
        notes.append(f"含{n_annots}个注释对象")

    return PageReport(page_number, candidates, n_images, n_annots, "；".join(notes))


def analyze_document(
    path,
    light_threshold: float = 0.60,
    opacity_threshold: float = 0.85,
    size_ratio: float = 1.6,
) -> list[PageReport]:
    doc = pymupdf.open(path)
    try:
        ocg_names: dict[int, str] = {}
        try:
            for xref, info in (doc.get_ocgs() or {}).items():
                ocg_names[int(xref)] = str(info.get("name") or "")
        except Exception:
            ocg_names = {}
        return [
            _analyze_page(
                doc,
                page,
                i + 1,
                ocg_names,
                light_threshold,
                opacity_threshold,
                size_ratio,
            )
            for i, page in enumerate(doc)
        ]
    finally:
        doc.close()


# ---------------------------------------------------------------
# 删除
# ---------------------------------------------------------------


def _effective_spans(spans) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    last_end = -1
    for start, end in sorted(set((int(s), int(e)) for s, e in spans), key=lambda se: (se[0], -se[1])):
        if start < 0 or end <= start:
            continue
        if start < last_end:
            continue
        result.append((start, end))
        last_end = end
    return result


def _cut(data: bytes, spans) -> bytes:
    pieces = []
    cursor = 0
    for start, end in _effective_spans(spans):
        if start > len(data):
            continue
        end = min(end, len(data))
        if start < cursor:
            continue
        pieces.append(data[cursor:start])
        cursor = end
    pieces.append(data[cursor:])
    return b"".join(pieces)


def _q_balance(block: bytes) -> int:
    body = re.sub(rb"\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>", b" ", block)
    opens = len(re.findall(rb"(?<![A-Za-z])q(?![A-Za-z])", body))
    closes = len(re.findall(rb"(?<![A-Za-z])Q(?![A-Za-z])", body))
    return opens - closes


def remove_watermarks(src, dst, targets):
    """删除指定目标，返回 (删除数, 说明)。

    目标格式为 ``(page_number, start, end)``：
    - ``page_number > 0`` 且 ``start >= 0``：页面内容流块；
    - ``page_number > 0`` 且 ``start < 0``：注释对象，start 为 -annot.xref；
    - ``page_number < 0``：Form XObject 流（xref = -page_number）。
    """
    page_targets: dict[int, list[tuple[int, int]]] = defaultdict(list)
    form_targets: dict[int, list[tuple[int, int]]] = defaultdict(list)
    annot_targets: dict[int, list[tuple[int, int]]] = defaultdict(list)

    for page_number, start, end in targets:
        page_number, start, end = int(page_number), int(start), int(end)
        if page_number < 0:
            form_targets[-page_number].append((start, end))
        elif start < 0:
            annot_targets[page_number].append((start, end))
        else:
            page_targets[page_number].append((start, end))

    doc = pymupdf.open(src)
    removed = 0
    notes: list[str] = []
    try:
        # 1) 注释
        for page_number, spans in annot_targets.items():
            if not (1 <= page_number <= doc.page_count):
                continue
            page = doc[page_number - 1]
            annot_removed = 0
            for start, _end in spans:
                target_xref = -start if start < -1 else None
                try:
                    for annot in list(page.annots() or []):
                        if target_xref is not None and annot.xref != target_xref:
                            continue
                        if target_xref is None:
                            atype = annot.type[1] if annot.type else ""
                            if atype not in (_ANNOT_ALWAYS | _ANNOT_SHAPES):
                                continue
                        page.delete_annot(annot)
                        removed += 1
                        annot_removed += 1
                        break
                except Exception as exc:
                    notes.append(f"第{page_number}页：注释删除失败 {exc}")
            if annot_removed:
                notes.append(f"第{page_number}页：删除{annot_removed}处注释水印")

        # 2) 页面内容流
        for page_number, spans in page_targets.items():
            if not (1 <= page_number <= doc.page_count):
                continue
            page = doc[page_number - 1]
            xrefs = page.get_contents()
            if not xrefs:
                notes.append(f"第{page_number}页：无内容流")
                continue
            data = page.read_contents()
            safe = []
            for start, end in _effective_spans(spans):
                if start >= len(data) or end > len(data):
                    notes.append(f"第{page_number}页：一处目标超出内容流范围，已跳过")
                    continue
                if _q_balance(data[start:end]) != 0:
                    notes.append(f"第{page_number}页：一处水印块含未闭合的 q/Q，已跳过以免破坏版面")
                    continue
                safe.append((start, end))
            if not safe:
                continue
            doc.update_stream(xrefs[0], _cut(data, safe))
            for extra in xrefs[1:]:
                doc.update_stream(extra, b"")
            removed += len(safe)
            notes.append(f"第{page_number}页：删除{len(safe)}处水印")

        # 3) Form XObject 流
        for xref, spans in form_targets.items():
            try:
                data = doc.xref_stream(xref)
            except Exception as exc:
                notes.append(f"嵌入对象{xref}：读取失败 {exc}")
                continue
            if not data:
                notes.append(f"嵌入对象{xref}：无内容流")
                continue
            if isinstance(data, str):
                data = data.encode("latin-1", "replace")
            safe = []
            for start, end in _effective_spans(spans):
                if start >= len(data) or end > len(data):
                    notes.append(f"嵌入对象{xref}：一处目标超出流范围，已跳过")
                    continue
                if _q_balance(data[start:end]) != 0:
                    notes.append(f"嵌入对象{xref}：一处水印块含未闭合的 q/Q，已跳过")
                    continue
                safe.append((start, end))
            if not safe:
                continue
            doc.update_stream(xref, _cut(data, safe))
            removed += len(safe)
            notes.append(f"嵌入对象{xref}：删除{len(safe)}处水印")

        if removed:
            doc.save(str(dst), garbage=3, deflate=True)
            return removed, notes

        doc.close()
        shutil.copyfile(src, dst)
        notes.append("未删除任何内容，输出为原文件副本")
        return 0, notes
    finally:
        try:
            doc.close()
        except Exception:
            pass


# ---------------------------------------------------------------
# 预览辅助
# ---------------------------------------------------------------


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
