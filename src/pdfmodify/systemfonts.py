"""本机字体解析（Windows）：把字体族名 + 粗体/斜体解析到具体字体文件与字形样式。

界面层用 QFontComboBox / QFontDatabase 列出本机字体；导出 PDF 时需要真实字体文件，
这里扫描系统字体目录（fontTools 只读 name 表，惰性加载、进程内缓存）建立映射。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class ResolvedFont:
    path: str
    index: int = 0                 # TTC/OTC 内的 face 序号
    synthetic_bold: bool = False   # 该字体没有粗体字形，导出时需要描边加粗
    synthetic_italic: bool = False # 该字体没有斜体字形，导出时需要倾斜变换


@dataclass(frozen=True)
class _Face:
    path: str
    index: int
    subfamily: str
    bold: bool
    italic: bool


_INDEX: dict[str, list[_Face]] | None = None
_DISPLAY: dict[str, str] = {}
_RESOLVE_CACHE: dict[tuple[str, bool, bool], ResolvedFont | None] = {}
_CMAP_CACHE: dict[tuple[str, int], frozenset[int] | None] = {}


def fonts_dir() -> str:
    windir = os.environ.get("WINDIR") or os.environ.get("SystemRoot") or r"C:\Windows"
    return os.path.join(windir, "Fonts")


def _face_info(font) -> tuple[set[str], str, str, str]:
    families: set[str] = set()
    subfamilies: list[str] = []
    preferred = ""
    preferred_family = ""
    try:
        name = font["name"]
    except Exception:  # noqa: BLE001
        return families, preferred_family, "Regular", ""
    for rec in getattr(name, "names", []):
        try:
            nid = int(rec.nameID)
            if nid not in (1, 2, 16, 17):
                continue
            text = str(rec.toUnicode(errors="replace")).strip()
        except Exception:  # noqa: BLE001
            continue
        if not text:
            continue
        if nid in (1, 16):
            families.add(text)
            if not preferred_family and int(getattr(rec, "platformID", 0)) == 3 \
                    and int(getattr(rec, "langID", 0)) == 0x409:
                preferred_family = text
        elif nid in (2, 17):
            subfamilies.append(text)
            if not preferred and int(getattr(rec, "platformID", 0)) == 3 \
                    and int(getattr(rec, "langID", 0)) == 0x409:
                preferred = text
            elif not preferred and int(getattr(rec, "platformID", 0)) == 1 \
                    and int(getattr(rec, "langID", 0)) == 0:
                preferred = text
    if not preferred:
        preferred = subfamilies[0] if subfamilies else "Regular"
    return families, preferred_family, preferred, " ".join(subfamilies)


def _build_index() -> dict[str, list[_Face]]:
    global _INDEX
    if _INDEX is not None:
        return _INDEX
    index: dict[str, list[_Face]] = {}
    folder = fonts_dir()
    try:
        entries = os.listdir(folder)
    except OSError:
        _INDEX = index
        return index
    try:
        from fontTools.ttLib import TTCollection, TTFont
    except Exception:  # noqa: BLE001
        _INDEX = index
        return index

    # fontTools 对个别字体名表的小瑕疵会打 error/warning，别污染控制台
    import logging
    ft_log = logging.getLogger("fontTools")
    old_level = ft_log.level
    ft_log.setLevel(logging.CRITICAL)
    try:
        for fname in entries:
            ext = os.path.splitext(fname)[1].lower()
            if ext not in (".ttf", ".ttc", ".otf", ".otc"):
                continue
            path = os.path.join(folder, fname)
            if not os.path.isfile(path):
                continue
            fonts = []
            try:
                if ext in (".ttc", ".otc"):
                    coll = TTCollection(path, lazy=True)
                    fonts = list(coll.fonts)
                else:
                    fonts = [TTFont(path, lazy=True, fontNumber=0)]
            except Exception:  # noqa: BLE001
                continue
            for idx, font in enumerate(fonts):
                try:
                    fams, pref_family, sub, all_subs = _face_info(font)
                except Exception:  # noqa: BLE001
                    fams, pref_family, sub, all_subs = set(), "", "Regular", ""
                if not fams:
                    try:
                        font.close()
                    except Exception:  # noqa: BLE001
                        pass
                    continue
                low = all_subs.casefold()
                bold = any(k in low for k in ("bold", "black", "heavy", "semibold", "demi"))
                italic = ("italic" in low) or ("oblique" in low)
                face = _Face(path, idx, sub, bold, italic)
                for fam in fams:
                    key = fam.strip().casefold()
                    if not key:
                        continue
                    if key not in _DISPLAY:
                        _DISPLAY[key] = pref_family or fam
                    lst = index.setdefault(key, [])
                    if face not in lst:
                        lst.append(face)
                try:
                    font.close()
                except Exception:  # noqa: BLE001
                    pass
    finally:
        ft_log.setLevel(old_level)
    _INDEX = index
    return index


def available_families() -> list[str]:
    """本机已安装字体族名列表（按常见英文名去重后排序；不依赖 Qt 字体数据库）。"""
    index = _build_index()
    names: set[str] = set()
    for key in index:
        display = _DISPLAY.get(key) or key
        if display:
            names.add(display)
    return sorted(names, key=lambda s: (s.casefold(), s))


def resolve_font(family: str, bold: bool = False, italic: bool = False) -> ResolvedFont | None:
    """按字体族名与粗/斜体选出最接近的本机字体文件；找不到返回 None。"""
    name = str(family or "").strip()
    if not name:
        return None
    key = (name.casefold(), bool(bold), bool(italic))
    if key in _RESOLVE_CACHE:
        return _RESOLVE_CACHE[key]
    index = _build_index()
    fam_key = name.casefold()
    faces = index.get(fam_key)
    if not faces:
        compact = fam_key.replace(" ", "")
        for k, lst in index.items():
            if k.replace(" ", "") == compact:
                faces = lst
                break
    if not faces:
        _RESOLVE_CACHE[key] = None
        return None

    want_b, want_i = bool(bold), bool(italic)

    def score(face: _Face) -> tuple[int, int, int, int]:
        mismatch = abs(int(face.bold) - int(want_b)) + abs(int(face.italic) - int(want_i))
        extra = int(face.bold and not want_b) + int(face.italic and not want_i)
        sub = face.subfamily.casefold()
        # 同为粗体时优先真正的 Bold/SemiBold，不要拿 Arial Black 之类冒充粗体
        style_penalty = 0
        if want_b and face.bold:
            if ("bold" not in sub and "demi" not in sub and "semibold" not in sub) \
                    or any(t in sub for t in ("black", "heavy", "ultra")):
                style_penalty += 2
        if want_i and face.italic and not any(t in sub for t in ("italic", "oblique")):
            style_penalty += 1
        regular_pref = 0 if any(t in sub for t in ("regular", "normal", "book")) else 1
        return (mismatch, style_penalty, extra, regular_pref)

    best = min(faces, key=score)
    resolved = ResolvedFont(
        path=best.path,
        index=int(best.index),
        synthetic_bold=bool(want_b and not best.bold),
        synthetic_italic=bool(want_i and not best.italic),
    )
    _RESOLVE_CACHE[key] = resolved
    return resolved


def glyph_set(path: str, index: int = 0) -> frozenset[int] | None:
    """字体文件的 Unicode 码点集合（缓存）；读取失败返回 None。"""
    key = (str(path), int(index))
    if key in _CMAP_CACHE:
        return _CMAP_CACHE[key]
    result: frozenset[int] | None = None
    try:
        from fontTools.ttLib import TTFont
        tt = TTFont(str(path), fontNumber=int(index), lazy=True)
        try:
            cmap = tt.getBestCmap() or {}
            result = frozenset(int(u) for u in cmap.keys())
        finally:
            try:
                tt.close()
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        result = None
    _CMAP_CACHE[key] = result
    return result


def clear_cache() -> None:
    """测试或字体安装变化后清空进程内缓存。"""
    global _INDEX
    _INDEX = None
    _DISPLAY.clear()
    _RESOLVE_CACHE.clear()
    _CMAP_CACHE.clear()
