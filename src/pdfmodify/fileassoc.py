"""把 .pdf 关联到本程序（仅 Windows；只写当前用户 HKCU，不需要管理员权限）。

做法（都是用户态可写的键）：
  1) 注册自己的 ProgID：HKCU\\Software\\Classes\\PDFModify.Document
       (默认) = "PDF 文档"
       DefaultIcon        = "<exe>",0
       shell\\open\\command = "<exe>" "%1"
  2) HKCU\\Software\\Classes\\.pdf 的默认值指向这个 ProgID，并登记到 OpenWithProgids；
  3) Win10/11 的"默认应用"由 HKCU\\...\\Explorer\\FileExts\\.pdf\\UserChoice 说了算，
     它带微软的哈希，程序改不了、但用户自己能删。所以关联时删掉这个键，让系统回落到我们写的 ProgID；
  4) 调 SHChangeNotify 通知资源管理器刷新图标/关联。

不弹窗、不强制：只有用户点了菜单里「关联 PDF 打开」才会动注册表；
系统默认被别的程序改回去（或程序被挪了位置）时 is_associated() 返回 False，菜单里就显示「未关联」。
"""

from __future__ import annotations

import os
import sys

if sys.platform == "win32":
    import winreg
else:  # pragma: no cover - 本程序只支持 Windows
    winreg = None  # type: ignore[assignment]

PROG_ID = "PDFModify.Document"

# 下面三个路径测试时会被替换成临时路径（避免动真实注册表）
CLASSES = r"Software\Classes"
FILEEXT = r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.pdf"
BACKUP = r"Software\PDFModify\FileAssoc"

# 没有 HKCU 的 .pdf 默认值时是否回头看 HKCR（机器级）。测试里关掉。
HKCR_FALLBACK = True

_DOC_TYPE = "PDF 文档"


# --------------------------------------------------------------------------- #
# 启动命令
# --------------------------------------------------------------------------- #
def _launch_parts() -> list[str]:
    """用本程序打开一个文件时的命令行主体（不含 %1）。"""
    if getattr(sys, "frozen", False):
        return [os.path.abspath(sys.executable)]
    main_py = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py")
    return [sys.executable, main_py]


def _command() -> str:
    return " ".join(f'"{part}"' for part in _launch_parts() + ["%1"])


def _icon_spec() -> str:
    if getattr(sys, "frozen", False):
        return f'"{os.path.abspath(sys.executable)}",0'
    ico = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "assets", "app.ico")
    return f'"{ico}",0'


# --------------------------------------------------------------------------- #
# 注册表小工具
# --------------------------------------------------------------------------- #
def _get(path: str, name: str = ""):
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ) as key:
            value, _kind = winreg.QueryValueEx(key, name)
            return value
    except OSError:
        return None


def _get_hkcr(path: str, name: str = ""):
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, path, 0, winreg.KEY_READ) as key:
            value, _kind = winreg.QueryValueEx(key, name)
            return value
    except OSError:
        return None


def _set(path: str, name: str, value, kind=None) -> None:
    if kind is None:
        kind = winreg.REG_SZ
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, kind, value)


def _delete_value(path: str, name: str = "") -> None:
    if winreg is None:
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, name)
    except OSError:
        pass


def _delete_tree(path: str) -> None:
    """递归删掉一个键（含子键和值）；不存在就 silently 跳过。"""
    if winreg is None:
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_ALL_ACCESS) as key:
            while True:
                try:
                    sub = winreg.EnumKey(key, 0)
                except OSError:
                    break
                _delete_tree(path + "\\" + sub)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
    except OSError:
        pass


def _notify_shell() -> None:
    """告诉资源管理器：文件关联变了，刷新图标和"打开方式"。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)  # SHCNE_ASSOCCHANGED
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------- #
# 对外接口
# --------------------------------------------------------------------------- #
def is_associated() -> bool:
    """系统现在是不是用本程序（这个 exe）打开 .pdf。"""
    if winreg is None:
        return False
    # Win10/11：UserChoice 优先级最高（带哈希，系统只认它）
    user_choice = _get(FILEEXT + r"\UserChoice", "ProgId")
    if user_choice:
        prog = str(user_choice)
    else:
        prog = _get(CLASSES + r"\.pdf", "")
        if not prog and HKCR_FALLBACK:
            prog = _get_hkcr(".pdf", "")
    if str(prog) != PROG_ID:
        return False
    command = _get(CLASSES + "\\" + PROG_ID + r"\shell\open\command", "")
    return str(command) == _command()


def associate() -> tuple[bool, str]:
    """把 .pdf 关联到本程序。成功返回 (True, 说明)。"""
    if winreg is None:
        return False, "仅 Windows 支持关联 PDF"
    try:
        # 备份原来的 .pdf 默认程序（只在第一次、且原来不是我们时记）
        prev = _get(CLASSES + r"\.pdf", "") or ""
        saved = _get(BACKUP, "previous_pdf_class")
        if prev and prev != PROG_ID and saved is None:
            _set(BACKUP, "previous_pdf_class", str(prev))

        # 1) ProgID 本体
        _set(CLASSES + "\\" + PROG_ID, "", _DOC_TYPE)
        _set(CLASSES + "\\" + PROG_ID + r"\DefaultIcon", "", _icon_spec())
        _set(CLASSES + "\\" + PROG_ID + r"\shell\open\command", "", _command())

        # 2) 扩展名 → ProgID
        _set(CLASSES + r"\.pdf", "", PROG_ID)
        _set(CLASSES + r"\.pdf\OpenWithProgids", PROG_ID, b"", winreg.REG_NONE)

        # 3) 删掉系统的 UserChoice（它压过 Classes；系统不认伪造的哈希，但允许删）
        _delete_tree(FILEEXT + r"\UserChoice")
        _notify_shell()
    except OSError as exc:
        return False, f"关联失败：{exc}"
    return True, "已把 PDF 关联到本程序"


def unassociate() -> tuple[bool, str]:
    """取消关联（还原原来记下的 .pdf 默认程序）。"""
    if winreg is None:
        return False, "仅 Windows 支持关联 PDF"
    try:
        if str(_get(FILEEXT + r"\UserChoice", "ProgId") or "") == PROG_ID:
            _delete_tree(FILEEXT + r"\UserChoice")

        if str(_get(CLASSES + r"\.pdf", "") or "") == PROG_ID:
            prev = _get(BACKUP, "previous_pdf_class")
            if prev and str(prev) != PROG_ID:
                _set(CLASSES + r"\.pdf", "", str(prev))
            else:
                _delete_value(CLASSES + r"\.pdf", "")
        _delete_value(CLASSES + r"\.pdf\OpenWithProgids", PROG_ID)
        _delete_tree(CLASSES + "\\" + PROG_ID)
        _delete_tree(BACKUP)
        _notify_shell()
    except OSError as exc:
        return False, f"取消关联失败：{exc}"
    return True, "已取消 PDF 关联"


def menu_text() -> str:
    """文件菜单里的动态文案：关联了就显示已关联，丢了就显示未关联。"""
    if winreg is None:
        return "关联 PDF 打开（仅 Windows 支持）"
    if is_associated():
        return "PDF 已关联本程序（点击取消关联）"
    return "关联 PDF 打开（未关联）"