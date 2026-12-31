"""标注文本的逐字符样式工具（纯 Python，不依赖 Qt / fitz）。

Annotation.char_styles 与 text 等长，每一项是：
    {"font": "字体族名或空串（空串 = 默认微软雅黑）", "bold": bool, "italic": bool}
老的标注对象没有 char_styles（空列表）时，整段按默认样式处理。
"""

from __future__ import annotations

DEFAULT_ANNOT_FONT = "Microsoft YaHei"


def normalize_style(raw) -> dict:
    """把 dict / 元组 / None 统一成标准样式字典。"""
    if isinstance(raw, dict):
        font = raw.get("font", raw.get("family", ""))
        bold = raw.get("bold", False)
        italic = raw.get("italic", False)
    elif isinstance(raw, (tuple, list)) and len(raw) >= 3:
        font, bold, italic = raw[0], raw[1], raw[2]
    else:
        font, bold, italic = "", False, False
    return {
        "font": str(font or "").strip(),
        "bold": bool(bold),
        "italic": bool(italic),
    }


def default_style() -> dict:
    return {"font": "", "bold": False, "italic": False}


def is_default_style(style) -> bool:
    s = normalize_style(style)
    return not s["font"] and not s["bold"] and not s["italic"]


def normalize_char_styles(text: str, styles) -> list[dict]:
    """生成长度恰好等于 len(text) 的逐字符样式列表。"""
    n = len(text)
    if n <= 0:
        return []
    arr = list(styles) if isinstance(styles, (list, tuple)) else []
    if len(arr) == n and all(isinstance(x, dict) for x in arr):
        return [normalize_style(x) for x in arr]
    default = default_style()
    out: list[dict] = []
    for i in range(n):
        if i < len(arr) and arr[i] is not None:
            out.append(normalize_style(arr[i]))
        else:
            out.append(dict(default))
    return out


def runs_to_char_styles(text: str, runs) -> list[dict]:
    """把 [{"text","font","bold","italic"}, ...] 展开成逐字符样式（长度对齐 text）。"""
    n = len(text)
    if n <= 0:
        return []
    out = [default_style() for _ in range(n)]
    if not isinstance(runs, (list, tuple)):
        return out
    pos = 0
    for item in runs:
        if not isinstance(item, dict):
            continue
        seg = str(item.get("text") or "")
        if not seg:
            continue
        style = normalize_style({
            "font": item.get("font", item.get("family", "")),
            "bold": item.get("bold", False),
            "italic": item.get("italic", False),
        })
        for ch in seg:
            if pos >= n:
                return out
            out[pos] = dict(style)
            pos += 1
    return out


def line_spans(text: str) -> list[tuple[int, int, str]]:
    """按行切分并给出每行在原字符串里的 (start, end, line_text)。

    与 str.splitlines() 一样不在末尾多产生空行；但保留字符下标，便于对应 char_styles。
    """
    lines: list[tuple[int, int, str]] = []
    if not text:
        return [(0, 0, "")]
    start = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\n" or ch == "\r":
            lines.append((start, i, text[start:i]))
            if ch == "\r" and i + 1 < n and text[i + 1] == "\n":
                i += 1
            i += 1
            start = i
        else:
            i += 1
    if start < n or not lines:
        lines.append((start, n, text[start:n]))
    return lines


def line_runs(text: str, styles) -> list[list[tuple[str, dict]]]:
    """把整段文字切成行，每行切成连续同样式片段 [(segment, style), ...]。"""
    norm = normalize_char_styles(text, styles)
    out: list[list[tuple[str, dict]]] = []
    for start, end, line in line_spans(text):
        runs: list[tuple[str, dict]] = []
        if line:
            seg_start = start
            cur = norm[start] if start < len(norm) else default_style()
            for i in range(start + 1, end):
                st = norm[i] if i < len(norm) else default_style()
                if (st["font"], st["bold"], st["italic"]) != (cur["font"], cur["bold"], cur["italic"]):
                    runs.append((text[seg_start:i], cur))
                    seg_start = i
                    cur = st
            runs.append((text[seg_start:end], cur))
        out.append(runs)
    return out


def reconcile_styles(old_text: str, old_styles, new_text: str) -> list[dict]:
    """文本被外部编辑后，按公共前后缀对齐旧逐字符样式（新插入字符继承紧邻样式）。"""
    old_norm = normalize_char_styles(old_text, old_styles)
    if new_text == old_text:
        return old_norm
    if not new_text:
        return []
    if not old_text:
        return normalize_char_styles(new_text, [])

    old_len, new_len = len(old_text), len(new_text)
    max_pref = min(old_len, new_len)
    prefix = 0
    while prefix < max_pref and old_text[prefix] == new_text[prefix]:
        prefix += 1
    max_suf = min(old_len, new_len) - prefix
    suffix = 0
    while (suffix < max_suf
           and old_text[old_len - 1 - suffix] == new_text[new_len - 1 - suffix]):
        suffix += 1

    inserted = new_len - prefix - suffix
    middle: list[dict] = []
    if inserted > 0:
        removed_middle = old_len - prefix - suffix
        if removed_middle <= 0 and prefix > 0:
            base = old_norm[prefix - 1]
        elif prefix < old_len:
            base = old_norm[prefix]
        elif old_norm:
            base = old_norm[-1]
        else:
            base = default_style()
        middle = [dict(base) for _ in range(inserted)]

    tail = old_norm[old_len - suffix:] if suffix > 0 else []
    out = old_norm[:prefix] + middle + tail
    if len(out) < new_len:
        base = out[-1] if out else default_style()
        out.extend(dict(base) for _ in range(new_len - len(out)))
    return out[:new_len]


def styles_key(style) -> tuple[str, bool, bool]:
    s = normalize_style(style)
    return (s["font"], s["bold"], s["italic"])
