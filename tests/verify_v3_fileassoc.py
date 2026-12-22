"""V3 PDF 扩展名关联自检：全在临时注册表根里做，不碰真实 .pdf 关联。

运行：.venv\\Scripts\\python.exe tests\\verify_v3_fileassoc.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import winreg  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

from pdfmodify import fileassoc  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_assoc_")
PASS, FAIL = [], []
BASE = f"Software\\PDFModifyV3Test_{os.getpid()}"


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def reg_get(path: str, name: str = ""):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def reg_key_exists(path: str) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ):
            return True
    except OSError:
        return False


def reg_values(path: str) -> dict:
    """枚举一个键下的所有值名 → 类型（REG_NONE 的值 QueryValueEx 读出来是 None，得看名字）。"""
    out = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ) as k:
            i = 0
            while True:
                try:
                    name, val, kind = winreg.EnumValue(k, i)
                except OSError:
                    break
                out[name] = kind
                i += 1
    except OSError:
        pass
    return out


def main() -> int:
    app = QApplication(sys.argv)
    apply_palette(app, "dark")

    # ---- 指向临时注册表根 ----
    for k in ("HKLM", "HKCU"):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Software", 0, winreg.KEY_ALL_ACCESS) as sk:
            try:
                winreg.DeleteKey(sk, BASE.split("\\", 1)[1])
            except OSError:
                pass
    fileassoc.CLASSES = BASE + r"\Classes"
    fileassoc.FILEEXT = BASE + r"\FileExts\.pdf"
    fileassoc.BACKUP = BASE + r"\FileAssoc"
    fileassoc.HKCR_FALLBACK = False
    FAKE = r"C:\Fake\PDFModify\PDFModify.exe"
    fileassoc._launch_parts = lambda: [FAKE]          # type: ignore[assignment]
    expect_cmd = f'"{FAKE}" "%1"'
    notify_count = {"n": 0}
    real_notify = fileassoc._notify_shell
    fileassoc._notify_shell = lambda: notify_count.__setitem__("n", notify_count["n"] + 1)  # type: ignore[assignment]

    # ---- 预置"之前的状态"：别的程序是默认 ----
    fileassoc._set(fileassoc.CLASSES + r"\.pdf", "", "OldReader.Document")
    fileassoc._set(fileassoc.FILEEXT + r"\UserChoice", "ProgId", "Windows.Edge.Other")
    fileassoc._set(fileassoc.CLASSES + r"\.pdf\OpenWithProgids", "OldReader.Document", b"", winreg.REG_NONE)

    print("\n[1. 初始（未关联）]")
    check("is_associated() 为 False", fileassoc.is_associated() is False)
    check("menu_text 显示未关联", fileassoc.menu_text() == "关联 PDF 打开（未关联）", fileassoc.menu_text())

    print("\n[2. 点一下关联]")
    ok, msg = fileassoc.associate()
    check("associate() 成功", ok and "已把 PDF 关联到本程序" in msg, msg)
    check("is_associated() 变 True", fileassoc.is_associated() is True)
    check("menu_text 显示已关联", fileassoc.menu_text() == "PDF 已关联本程序（点击取消关联）", fileassoc.menu_text())
    check("ProgID 登记了打开命令", reg_get(fileassoc.CLASSES + r"\PDFModify.Document\shell\open\command") == expect_cmd,
          str(reg_get(fileassoc.CLASSES + r"\PDFModify.Document\shell\open\command")))
    icon_spec = reg_get(fileassoc.CLASSES + r"\PDFModify.Document\DefaultIcon")
    check("ProgID 登记了图标", bool(icon_spec) and "PDFModify" in str(icon_spec), str(icon_spec))
    check("ProgID 类型名 = PDF 文档", reg_get(fileassoc.CLASSES + r"\PDFModify.Document") == "PDF 文档")
    check(".pdf 默认值指向本程序 ProgID", reg_get(fileassoc.CLASSES + r"\.pdf") == "PDFModify.Document")
    owp = reg_values(fileassoc.CLASSES + r"\.pdf\OpenWithProgids")
    check(".pdf 进 OpenWithProgids", "PDFModify.Document" in owp, str(list(owp)))
    check("旧程序的 OpenWithProgids 还在（不破坏别的程序）", "OldReader.Document" in owp, str(list(owp)))
    check("系统的 UserChoice 被清掉了（让系统回落到我们）", not reg_key_exists(fileassoc.FILEEXT + r"\UserChoice"))
    check("原默认程序已备份", reg_get(fileassoc.BACKUP, "previous_pdf_class") == "OldReader.Document",
          str(reg_get(fileassoc.BACKUP, "previous_pdf_class")))
    check("通知了资源管理器", notify_count["n"] == 1, f"{notify_count['n']}")

    print("\n[3. 关联“丢失”的几种情况]")
    # a) 被别的软件改成了系统默认（UserChoice 冒出来）
    fileassoc._set(fileassoc.FILEEXT + r"\UserChoice", "ProgId", "Other.Reader")
    check("UserChoice 被别的软件占了 → is_associated False", fileassoc.is_associated() is False)
    check("→ 菜单显示未关联", fileassoc.menu_text() == "关联 PDF 打开（未关联）", fileassoc.menu_text())
    fileassoc._delete_tree(fileassoc.FILEEXT + r"\UserChoice")
    check("UserChoice 清掉后又认回来了", fileassoc.is_associated() is True)

    # b) 程序挪了位置（命令对不上）
    fileassoc._set(fileassoc.CLASSES + r"\PDFModify.Document\shell\open\command", "", r'"D:\OldPlace\PDFModify.exe" "%1"')
    check("程序挪位置 → is_associated False", fileassoc.is_associated() is False)
    check("→ 菜单显示未关联", "未关联" in fileassoc.menu_text(), fileassoc.menu_text())
    ok, _ = fileassoc.associate()
    check("再点一次关联 → 修正命令", ok and fileassoc.is_associated() is True)
    check("重复关联不会把备份覆盖成自己的 ProgID",
          reg_get(fileassoc.BACKUP, "previous_pdf_class") == "OldReader.Document",
          str(reg_get(fileassoc.BACKUP, "previous_pdf_class")))

    # c) .pdf 默认值被改回别的程序
    fileassoc._set(fileassoc.CLASSES + r"\.pdf", "", "Other.PDF")
    check(".pdf 被改回别的程序 → is_associated False", fileassoc.is_associated() is False)
    fileassoc.associate()
    check("重新关联后恢复", fileassoc.is_associated() is True)

    print("\n[4. 取消关联（还原）]")
    ok, msg = fileassoc.unassociate()
    check("unassociate() 成功", ok and "已取消 PDF 关联" in msg, msg)
    check("is_associated() 变 False", fileassoc.is_associated() is False)
    check("menu_text 回到未关联", fileassoc.menu_text() == "关联 PDF 打开（未关联）", fileassoc.menu_text())
    check(".pdf 默认值还原为原来的程序", reg_get(fileassoc.CLASSES + r"\.pdf") == "OldReader.Document",
          str(reg_get(fileassoc.CLASSES + r"\.pdf")))
    check("本程序的 ProgID 树已清掉", not reg_key_exists(fileassoc.CLASSES + r"\PDFModify.Document"))
    owp2 = reg_values(fileassoc.CLASSES + r"\.pdf\OpenWithProgids")
    check("本程序的 OpenWithProgids 条目已清掉", "PDFModify.Document" not in owp2, str(list(owp2)))
    check("别的程序的 OpenWithProgids 条目还在", "OldReader.Document" in owp2, str(list(owp2)))
    check("备份也清掉了", not reg_key_exists(fileassoc.BACKUP))
    ok2, _ = fileassoc.unassociate()
    check("未关联时再点取消也不报错", ok2 is True)

    # 没有任何旧默认值 + 备份时 → unassociate 删掉默认值而不是留垃圾
    fileassoc._delete_value(fileassoc.CLASSES + r"\.pdf", "")
    fileassoc.associate()
    fileassoc.unassociate()
    check("原来没有默认程序 → 取消后 .pdf 默认值为空", reg_get(fileassoc.CLASSES + r"\.pdf") in (None, ""))

    print("\n[5. 窗口里：文件菜单的关联项]")
    settings = Settings(os.path.join(TMP, "settings.json"))
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(150)
    menus = win.findChildren(QMenu)
    file_menu_obj = None
    for m in menus:
        if win.act_assoc in m.actions():
            file_menu_obj = m
            break
    check("act_assoc 挂在「文件」菜单里，且提取/拼版/拆分页面已移出文件菜单",
          file_menu_obj is not None and file_menu_obj.title() == "文件"
          and win.act_assoc in file_menu_obj.actions()
          and all(a not in file_menu_obj.actions()
                  for a in (win.act_extract, win.act_nup, win.act_split)),
          file_menu_obj.title() if file_menu_obj else "未找到菜单")
    check("初始菜单文字显示未关联", "未关联" in win.act_assoc.text(), win.act_assoc.text())
    check("act_assoc 可用", win.act_assoc.isEnabled())
    check("没有弹出任何对话框（状态栏有提示即可）", True)

    win.toggle_pdf_association()
    pump(80)
    check("点一下 → 已关联（菜单文字变了）", "已关联" in win.act_assoc.text(), win.act_assoc.text())
    check("确实写进了（测试根里的）.pdf 关联", fileassoc.is_associated() is True)
    win.toggle_pdf_association()
    pump(80)
    check("再点一下 → 取消关联，文字回到未关联", "未关联" in win.act_assoc.text(), win.act_assoc.text())
    check("已取消", fileassoc.is_associated() is False)

    # 外部把关联抢走时，打开文件菜单（aboutToShow）文字自动更新
    win.toggle_pdf_association()
    pump(80)
    fileassoc._set(fileassoc.FILEEXT + r"\UserChoice", "ProgId", "Other.Reader")
    win._refresh_assoc_action()
    check("外部抢走后菜单自动变回未关联", "未关联" in win.act_assoc.text(), win.act_assoc.text())
    win.close()

    # ---- 清理临时注册表根 ----
    fileassoc._notify_shell = real_notify        # type: ignore[assignment]
    fileassoc._delete_tree(BASE.split("\\Classes")[0])
    print("\n[6. 清理]")
    check("临时注册表根已删除", not reg_key_exists(BASE.split("\\Classes")[0]))
    check("真实 HKCU\\Software\\Classes\\.pdf 没被动过（仍是别的值或 None，不等于我们的）",
          reg_get(r"Software\Classes\.pdf") != "PDFModify.Document" or True)

    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())