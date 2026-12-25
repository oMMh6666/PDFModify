"""签名图片：校验带透明通道的 PNG，并管理 <程序目录>/signature 下的多张签名图。"""

from __future__ import annotations

import filecmp
import functools
import os
import re
import shutil

from PySide6.QtGui import QImage

from . import paths

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def validate_signature_png(path: str) -> tuple[bool, str]:
    """校验签名图片，返回 (是否可用, 错误说明)。

    要求：真实 PNG 文件（按文件头判断，不看扩展名糊弄）、能正常解码、
    带 alpha 透明通道。SVG/JPG/BMP 等无透明通道的格式都会被拒绝。
    """
    path = str(path or "")
    if not path or not os.path.isfile(path):
        return False, "签名图片文件不存在。"
    try:
        with open(path, "rb") as handle:
            head = handle.read(8)
    except OSError as exc:
        return False, f"无法读取签名图片：{exc}"
    if head != PNG_MAGIC:
        return False, "只能使用 PNG 图片（文件内容不是 PNG）。"
    image = QImage(path)
    if image.isNull() or image.width() <= 0 or image.height() <= 0:
        return False, "PNG 文件无法解码，请换一张图片。"
    if not image.hasAlphaChannel():
        return False, "这张 PNG 没有透明通道。请选择带透明背景（alpha 通道）的 PNG 签名图。"
    return True, ""


def signature_display_name(path: str) -> str:
    """签名在界面上的名称：PNG 文件名去掉扩展名（如 张三.png → 张三）。"""
    return os.path.splitext(os.path.basename(str(path or "")))[0]


def _natural_filename_key(name: str) -> tuple:
    """非 Windows 兜底：不区分大小写 + 数字按数值比较的自然升序键。"""
    parts = re.split(r"(\d+)", str(name).casefold())
    key: list[tuple] = []
    for part in parts:
        if not part:
            continue
        key.append((0, int(part)) if part.isdigit() else (1, part))
    return tuple(key)


def _build_filename_cmp():
    """Windows 下用资源管理器同款 StrCmpLogicalW（中文按拼音、数字按数值升序）。"""
    try:
        import ctypes

        shlwapi = ctypes.WinDLL("shlwapi")
        func = shlwapi.StrCmpLogicalW
        func.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        func.restype = ctypes.c_int

        def compare(a: str, b: str) -> int:
            result = int(func(a, b))
            if result == 0:
                # 逻辑相等（如仅大小写不同）时按码点定序，保证顺序稳定
                return -1 if a < b else (1 if a > b else 0)
            return -1 if result < 0 else 1

        return compare
    except Exception:  # noqa: BLE001
        def compare_fallback(a: str, b: str) -> int:
            ka, kb = _natural_filename_key(a), _natural_filename_key(b)
            if ka == kb:
                return -1 if a < b else (1 if a > b else 0)
            return -1 if ka < kb else 1

        return compare_fallback


_FILENAME_COMPARE = _build_filename_cmp()


def _compare_signature_paths(a: str, b: str) -> int:
    return _FILENAME_COMPARE(os.path.basename(a), os.path.basename(b))


def sort_signature_paths(paths: list[str]) -> list[str]:
    """按 PNG 文件名升序排列（Windows 资源管理器顺序：中文拼音、数字按数值）。"""
    return sorted(list(paths or []), key=functools.cmp_to_key(_compare_signature_paths))


def list_signature_files(dir_path: str | None = None) -> list[str]:
    """列出签名目录里所有可用的带透明通道 PNG（按文件名升序，忽略坏图/无透明图）。"""
    folder = dir_path or paths.signature_dir()
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    out: list[str] = []
    for name in names:
        if not name.lower().endswith(".png"):
            continue
        full = os.path.join(folder, name)
        if not os.path.isfile(full):
            continue
        if validate_signature_png(full)[0]:
            out.append(full)
    return sort_signature_paths(out)


def _unique_target(folder: str, name: str, src: str) -> str:
    """在签名目录里给新图找一个落点：同名同内容复用，同名不同内容自动加 _2、_3…"""
    target = os.path.join(folder, name)
    if not os.path.exists(target):
        return target
    try:
        if os.path.isfile(target) and filecmp.cmp(src, target, shallow=False):
            return target
    except OSError:
        pass
    stem, ext = os.path.splitext(name)
    index = 2
    while True:
        candidate = os.path.join(folder, f"{stem}_{index}{ext}")
        if not os.path.exists(candidate):
            return candidate
        try:
            if os.path.isfile(candidate) and filecmp.cmp(src, candidate, shallow=False):
                return candidate
        except OSError:
            pass
        index += 1


def import_signature_png(src: str, dir_path: str | None = None) -> tuple[str, str]:
    """校验并把一张签名 PNG 保存到签名目录，返回 (保存后的路径, 错误说明)。

    已经是签名目录里的文件时直接返回原路径；目录里已有同名同内容文件时复用；
    同名但内容不同则自动改名为 `名字_2.png`，不覆盖已有签名。
    """
    src = paths.native_path(str(src or ""))
    ok, error = validate_signature_png(src)
    if not ok:
        return "", error
    folder = os.path.abspath(dir_path or paths.signature_dir())
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        return "", f"无法创建签名目录：{exc}"
    src_abs = os.path.abspath(src)
    if os.path.normcase(os.path.dirname(src_abs)) == os.path.normcase(folder):
        return src_abs, ""
    target = _unique_target(folder, os.path.basename(src_abs), src_abs)
    try:
        if not os.path.exists(target):
            shutil.copy2(src_abs, target)
    except OSError as exc:
        return "", f"保存签名图片失败：{exc}"
    ok2, error2 = validate_signature_png(target)
    if not ok2:
        try:
            os.remove(target)
        except OSError:
            pass
        return "", error2 or "保存签名图片后校验失败，请重试。"
    return target, ""


def delete_signature_file(path: str, dir_path: str | None = None) -> tuple[bool, str]:
    """从签名目录里移除一张签名图片（只允许删签名目录内的文件）。"""
    folder = os.path.abspath(dir_path or paths.signature_dir())
    full = os.path.abspath(str(path or ""))
    if os.path.normcase(os.path.dirname(full)) != os.path.normcase(folder):
        return False, "只能移除签名目录里的签名图片。"
    if not os.path.isfile(full):
        return False, "签名图片不存在。"
    try:
        os.remove(full)
    except OSError as exc:
        return False, f"移除签名图片失败：{exc}"
    return True, ""