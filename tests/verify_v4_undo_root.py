"""V4 撤销根自检：Ctrl+Z 最多撤到「刚打开文档时」的状态，不能撤回到空白/刚启动软件的状态。

运行：.venv\\Scripts\\python.exe tests\\verify_v4_undo_root.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import pdfcore, theme  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.model import Model  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
TMP = tempfile.mkdtemp(prefix="pdfmodify_undo_root_")

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def sample(name: str) -> str:
    return os.path.join(SAMPLES, name)


def test_model() -> None:
    print("\n[1. 模型层：首次导入 record=False 成为撤销根]")
    m = Model()
    _info, refs = m.open_document(sample("sample_A.pdf"))
    with m.edit("首次打开", record=False):
        m.insert_refs(refs)
    check("首次导入（record=False）后 5 页", len(m.pages) == 5)
    check("首次导入后 can_undo / can_redo 均为 False", not m.can_undo() and not m.can_redo())
    check("栈里没有条目（不会回到空白）", m._undo == [] and m._redo == [])
    check("undo() 返回空、页面不变", m.undo() == "" and len(m.pages) == 5)

    uid0 = m.pages[0].uid
    with m.edit("旋转"):
        m.rotate_refs([uid0], 90)
    check("之后正常编辑可撤销", m.can_undo() and m.pages[0].rotate == 90)
    m.undo()
    check("撤销一步回到打开时的样子（rotate=0、5 页）",
          m.pages[0].rotate == 0 and len(m.pages) == 5)
    check("已在根上：不能再撤销", not m.can_undo())
    check("再 undo 也不会把文档撤没", m.undo() == "" and len(m.pages) == 5)
    m.redo()
    check("重做仍可用（回到 rotate=90）", m.can_redo() is False and m.pages[0].rotate == 90)
    m.undo()

    # record=False 即使之前有历史，也会把历史清掉、以当前为根
    with m.edit("删一页"):
        m.remove_refs([m.pages[0].uid])
    check("删一页后 4 页、可撤销", len(m.pages) == 4 and m.can_undo())
    _info2, refs2 = m.open_document(sample("sample_C_scan.pdf"))
    with m.edit("首次打开", record=False):
        m._pages.clear()
        m.insert_refs(refs2)
    check("record=False 清空旧历史并以新状态为根",
          len(m.pages) == 1 and not m.can_undo() and not m.can_redo() and m.undo() == "")
    check("仍是 1 页（不会撤回到上一个文档）", len(m.pages) == 1)
    m.close_all()
    m.deleteLater()


def test_ui() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    settings = Settings(os.path.join(TMP, "settings.json"))
    theme.apply_palette(app, "dark")
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    win.activateWindow()
    pump(220)

    print("\n[2. 首次打开：撤销栈为空，Undo 不可用]")
    win.open_files([sample("sample_A.pdf")], -1)
    pump(260)
    check("打开 sample_A 5 页", len(win.model.pages) == 5)
    check("撤销/重做栈为空", not win.model.can_undo() and not win.model.can_redo())
    check("撤销/重做动作禁用", not win.act_undo.isEnabled() and not win.act_redo.isEnabled())
    check("导入层数：原文件 + 初始打开共 0 步可撤销（_undo 为空）", win.model._undo == [])
    uids_root = [p.uid for p in win.model.pages]
    # 直接调 undo / 快捷键 Ctrl+Z 都不能回到空白
    win.undo()
    pump(100)
    check("在根上调用 undo()：仍是 5 页、UID 不变、状态提示无操作",
          [p.uid for p in win.model.pages] == uids_root
          and "没有可撤销的操作" in win.lbl_hint.text(),
          win.lbl_hint.text())
    QTest.keyClick(win.canvas, Qt.Key_Z, Qt.ControlModifier)
    pump(120)
    check("在根上按 Ctrl+Z：仍 5 页、画布图元仍在",
          len(win.model.pages) == 5 and len(win.canvas.items) == 5)
    win.redo()
    pump(60)
    check("在根上 redo 也无操作", "没有可重做" in win.lbl_hint.text(), win.lbl_hint.text())

    print("\n[3. 正常编辑 → 撤销回根 → 再按撤销仍停在根]")
    win.canvas.select([win.model.pages[0].uid])
    win.rotate(90)
    pump(160)
    check("旋转 1 页后可撤销", win.model.can_undo() and win.act_undo.isEnabled()
          and win.model.pages[0].rotate == 90)
    win.undo()
    pump(180)
    check("撤销旋转：回到刚打开时的样子",
          len(win.model.pages) == 5 and win.model.pages[0].rotate == 0
          and [p.uid for p in win.model.pages] == uids_root)
    check("回根后撤销/重做状态：undo 禁用、redo 可用",
          not win.model.can_undo() and win.model.can_redo()
          and not win.act_undo.isEnabled() and win.act_redo.isEnabled())
    # 这时再多次按撤销（按钮已禁用，直接调方法模拟乱按）不能把文档撤没
    for _ in range(3):
        win.undo()
        pump(40)
    check("回根后连按撤销：页面始终是 5 页，不会变空/回启动状态",
          len(win.model.pages) == 5 and [p.uid for p in win.model.pages] == uids_root
          and len(win.canvas.items) == 5 and win.canvas.current_uid is not None)
    check("状态栏仍是已打开文档", "5 页" in win.lbl_stats.text(), win.lbl_stats.text())
    win.redo()
    pump(160)
    check("重做旋转 → rotate=90、redo 回到禁用",
          win.model.pages[0].rotate == 90 and not win.act_redo.isEnabled())
    QTest.keyClick(win.canvas, Qt.Key_Z, Qt.ControlModifier)   # 真实 Ctrl+Z 快捷键
    pump(180)
    check("Ctrl+Z 撤销旋转 → rotate=0、5 页、撤销回到禁用",
          win.model.pages[0].rotate == 0 and len(win.model.pages) == 5
          and not win.act_undo.isEnabled(), f"rotate={win.model.pages[0].rotate}")

    print("\n[4. 删除页面 → 撤销回根]")
    first_uid = win.model.pages[0].uid
    win.canvas.select([first_uid])
    win.delete_pages()
    pump(160)
    check("删 1 页 → 4 页、可撤销", len(win.model.pages) == 4 and win.model.can_undo())
    win.undo()
    pump(180)
    check("撤销删除 → 5 页、原顺序恢复、undo 回到禁用",
          len(win.model.pages) == 5 and [p.uid for p in win.model.pages] == uids_root
          and win.model.pages[0].uid == first_uid and not win.model.can_undo())
    win.undo()
    pump(80)
    check("再撤销无效：仍 5 页", len(win.model.pages) == 5)

    print("\n[5. 之后拖入追加的文件仍可撤销（撤到刚打开的文件，不能更早）]")
    win.open_files([sample("sample_C_scan.pdf")], -1)
    pump(260)
    check("追加扫描件 → 6 页 / 2 个文档", len(win.model.pages) == 6 and len(win.model.docs) == 2)
    check("追加的导入是一步可撤销操作", win.model.can_undo() and win.act_undo.isEnabled())
    win.undo()
    pump(200)
    check("撤销追加 → 回到 5 页（刚打开的那份）",
          len(win.model.pages) == 5 and [p.uid for p in win.model.pages] == uids_root)
    check("撤销追加后已在根：不能再撤销", not win.model.can_undo())
    win.undo()
    pump(80)
    check("再撤销：仍 5 页、不会变空", len(win.model.pages) == 5)
    win.redo()
    pump(200)
    check("重做追加 → 6 页", len(win.model.pages) == 6)
    win.undo()
    pump(200)
    check("再撤回 5 页", len(win.model.pages) == 5 and not win.model.can_undo())

    print("\n[6. 涂黑 → 撤销回根（原文回来），再撤销不会撤没文档]")
    ref0 = win.model.pages[0]
    visual = pdfcore.search_page(win.model.doc_of(ref0), ref0.page_no, "MARKER-A-001")
    win.model.apply_redactions(ref0, visual)
    pump(160)
    check("涂黑后原文搜不到、可撤销",
          not pdfcore.search_page(win.model.doc_of(ref0), ref0.page_no, "MARKER-A-001")
          and win.model.can_undo())
    win.undo()
    pump(200)
    check("撤销涂黑：原文回来、5 页、已回根",
          len(pdfcore.search_page(win.model.doc_of(win.model.pages[0]), 0, "MARKER-A-001")) == 1
          and len(win.model.pages) == 5 and not win.model.can_undo())
    win.undo()
    pump(80)
    check("再撤销：文档仍在（5 页且能搜到原文）",
          len(win.model.pages) == 5
          and len(pdfcore.search_page(win.model.doc_of(win.model.pages[0]), 0, "MARKER-A-001")) == 1)

    print("\n[7. 关闭文档 / 重新打开：新文档就是新的根]")
    check("关闭当前文档", win.close_document(ask=False) is True)
    pump(160)
    check("关闭后空白、撤销栈清空", not win.model.pages and not win.model.can_undo())
    win.open_files([sample("sample_B.pdf")], -1)
    pump(260)
    check("打开 sample_B → 2 页，undo 禁用（不能撤回到空白）",
          len(win.model.pages) == 2 and not win.model.can_undo() and not win.act_undo.isEnabled())
    b_uids = [p.uid for p in win.model.pages]
    win.undo()
    pump(80)
    check("在根上撤销：仍 2 页", [p.uid for p in win.model.pages] == b_uids)
    win.canvas.select(b_uids)
    win.rotate(90)
    pump(160)
    win.undo()
    pump(180)
    check("编辑后撤销回到 sample_B 刚打开时（rotate=0）",
          [p.uid for p in win.model.pages] == b_uids
          and all(p.rotate == 0 for p in win.model.pages) and not win.model.can_undo())

    print("\n[8. 删光所有页（有旧历史）后再打开新文件：旧历史清空，新文档为根]")
    win.canvas.select(b_uids)
    win.delete_pages()
    pump(160)
    check("删光 → 0 页但此时还能撤销（删页是用户操作）",
          len(win.model.pages) == 0 and win.model.can_undo())
    win.open_files([sample("sample_C_scan.pdf")], -1)
    pump(260)
    check("空窗口打开新文件 → 1 页且历史被清空（不能撤回到删光/空白/旧文档）",
          len(win.model.pages) == 1 and not win.model.can_undo() and not win.model.can_redo()
          and win.model._undo == [])
    scan_uid = win.model.pages[0].uid
    win.undo()
    pump(100)
    check("新根上撤销：仍是这份 1 页扫描件", len(win.model.pages) == 1
          and win.model.pages[0].uid == scan_uid)

    win.close()
    pump(80)
    win.deleteLater()


def main() -> int:
    test_model()
    test_ui()
    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    if FAIL:
        print("失败项：" + "、".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())