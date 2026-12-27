"""V6.5 文本选择增强（Alt 框选）自检：

- 有文本可选时按住 Alt 光标仍保持 I 形；Alt + 拖动框选文本
- 框选只选中矩形覆盖到的字符（Word 列选择/纵向部分选择），不再把整个文本块全选
- 可框选多个文本块/竖向列，按页面阅读顺序拼接纯文本，可整体复制（只写 text/plain）
- 普通拖选/双击不受影响；Esc、点击空白、切模式都会清掉框选

运行：.venv\\Scripts\\python.exe tests\\verify_v6_alt_text_selection.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_alttext_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def make_pdf(path: str) -> str:
    doc = fitz.open()
    p = doc.new_page(width=500, height=500)
    p.insert_text((50, 80), "COL1-T1", fontsize=16)
    p.insert_text((50, 160), "COL1-T2", fontsize=16)
    p.insert_text((300, 80), "COL2-T1", fontsize=16)
    p.insert_text((300, 160), "COL2-T2", fontsize=16)
    p.insert_text((200, 450), "FOOTER", fontsize=16)
    doc.save(path)
    doc.close()
    return path


def send_mouse(canvas, kind, pos, mods=Qt.NoModifier,
               button=Qt.LeftButton, buttons=None) -> None:
    if buttons is None:
        buttons = Qt.NoButton if kind == QEvent.MouseButtonRelease else button
    ev = QMouseEvent(kind, QPointF(pos), QPointF(canvas.viewport().mapToGlobal(pos)),
                     button, buttons, mods)
    QApplication.sendEvent(canvas.viewport(), ev)


def main() -> None:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    win = MainWindow(Settings(os.path.join(TMP, "settings.json")))
    win._ask_on_close = False
    win.resize(1200, 900)
    win.show()
    pump(150)
    pdf = make_pdf(os.path.join(TMP, "alt_text.pdf"))
    win.open_files([pdf])
    pump(350)
    try:
        canvas = win.canvas
        ref = win.model.pages[0]
        page = canvas.items[ref.uid]
        canvas.fit_page()
        pump(150)

        def vp(x: float, y: float):
            return canvas.mapFromScene(page.mapToScene(QPointF(x, y)))

        print("\n[1. 按住 Alt 光标保持 I 形]")
        blank = vp(180, 260)
        ev = QMouseEvent(QEvent.MouseMove, QPointF(blank),
                         QPointF(canvas.viewport().mapToGlobal(blank)),
                         Qt.NoButton, Qt.NoButton, Qt.NoModifier)
        QApplication.sendEvent(canvas.viewport(), ev)
        pump(30)
        check("不按 Alt 悬停页面空白处：普通箭头",
              canvas.viewport().cursor().shape() == Qt.ArrowCursor,
              str(canvas.viewport().cursor().shape()))
        ev = QMouseEvent(QEvent.MouseMove, QPointF(blank),
                         QPointF(canvas.viewport().mapToGlobal(blank)),
                         Qt.NoButton, Qt.NoButton, Qt.AltModifier)
        QApplication.sendEvent(canvas.viewport(), ev)
        pump(30)
        check("按住 Alt 悬停有文字的页面空白处：仍是 I 形光标",
              canvas.viewport().cursor().shape() == Qt.IBeamCursor,
              str(canvas.viewport().cursor().shape()))
        text_pt = vp(70, 75)
        ev = QMouseEvent(QEvent.MouseMove, QPointF(text_pt),
                         QPointF(canvas.viewport().mapToGlobal(text_pt)),
                         Qt.NoButton, Qt.NoButton, Qt.AltModifier)
        QApplication.sendEvent(canvas.viewport(), ev)
        pump(30)
        check("按住 Alt 悬停文字上：仍是 I 形光标",
              canvas.viewport().cursor().shape() == Qt.IBeamCursor)

        print("\n[2. Alt 框选竖向一列：只选中框内的左列文字]")
        p1 = vp(35, 50)
        p2 = vp(160, 185)
        send_mouse(canvas, QEvent.MouseButtonPress, p1, Qt.AltModifier)
        send_mouse(canvas, QEvent.MouseMove, p2, Qt.AltModifier, buttons=Qt.LeftButton)
        pump(40)
        marq = canvas._text_marquee
        expected = canvas.mapFromScene(page.mapToScene(QPointF(35, 50)))
        expected2 = canvas.mapFromScene(page.mapToScene(QPointF(160, 185)))
        from PySide6.QtCore import QRect
        check("拖动中显示选择框（随鼠标更新）且光标保持 I 形",
              marq is not None
              and marq["rect"] == QRect(expected, expected2).normalized()
              and canvas.viewport().cursor().shape() == Qt.IBeamCursor,
              str(marq.get("rect") if marq else None))
        send_mouse(canvas, QEvent.MouseButtonRelease, p2, Qt.AltModifier)
        pump(60)
        check("松开后选择框消失", canvas._text_marquee is None)
        objs = canvas._text_objects or {}
        check("竖向框选只选中左列 2 行文字（不含右列/页脚）",
              len(objs) == 1 and bool(objs.get(ref.uid))
              and canvas.selected_text() == "COL1-T1\nCOL1-T2",
              str(objs))
        check("选中内容是左列两行文字（按行换行）",
              canvas.selected_text() == "COL1-T1\nCOL1-T2",
              repr(canvas.selected_text()))

        print("\n[3. 只框到一段文字的一部分：只选中框内字符]")
        layout = canvas._text_layout_for(ref)
        target_line = next(
            line for line in layout.lines
            if "".join(c.ch for c in line.chars).startswith("COL2-T1"))
        part_chars = target_line.chars[2:5]   # 例如 "L2-"
        expected_part = "".join(c.ch for c in part_chars)
        p1 = vp(part_chars[0].rect.left() + 0.5, target_line.rect.top() + 0.5)
        p2 = vp(part_chars[-1].rect.right() - 0.5, target_line.rect.bottom() - 0.5)
        send_mouse(canvas, QEvent.MouseButtonPress, p1, Qt.AltModifier)
        send_mouse(canvas, QEvent.MouseMove, p2, Qt.AltModifier, buttons=Qt.LeftButton)
        send_mouse(canvas, QEvent.MouseButtonRelease, p2, Qt.AltModifier)
        pump(60)
        check("只框到一行文字的一部分 → 只选框内字符（不再整块全选）",
              canvas.selected_text() == expected_part
              and len(canvas.selected_text()) < len("COL2-T1"),
              f"got={canvas.selected_text()!r} expected={expected_part!r}")

        print("\n[4. 横向框选多个对象 + 整体复制纯文本]")
        p1 = vp(20, 48)
        p2 = vp(440, 100)
        send_mouse(canvas, QEvent.MouseButtonPress, p1, Qt.AltModifier)
        send_mouse(canvas, QEvent.MouseMove, p2, Qt.AltModifier, buttons=Qt.LeftButton)
        send_mouse(canvas, QEvent.MouseButtonRelease, p2, Qt.AltModifier)
        pump(60)
        check("跨列框选按页面阅读顺序拼接",
              canvas.selected_text() == "COL1-T1\nCOL2-T1",
              repr(canvas.selected_text()))
        check("框选结果记录了选中的字符范围",
              len(canvas._text_objects or {}) == 1
              and len((canvas._text_objects or {}).get(ref.uid, [])) == 2)
        img = canvas.viewport().grab().toImage()
        check("框选高亮绘制正常", not img.isNull() and img.width() > 0)

        clip = QApplication.clipboard()
        clip.clear()
        check("复制框选文字成功", canvas.copy_selected_text())
        pump(40)
        mime = clip.mimeData()
        formats = list(mime.formats()) if mime is not None else []
        check("剪贴板文本 = 所有框选文字", clip.text() == "COL1-T1\nCOL2-T1",
              repr(clip.text()))
        check("剪贴板只写纯文本（不带格式）",
              formats == ["text/plain"], str(formats))

        print("\n[5. 右键菜单、Esc、空白点击、模式切换清理]")
        cpos = vp(180, 260)
        menu, actions = canvas.build_browse_context_menu(cpos)
        check("框选后右键「复制」「取消选择」可用",
              actions["copy"].isEnabled() and actions["clear"].isEnabled())
        menu.deleteLater()

        win.setFocus()
        canvas.setFocus()
        from PySide6.QtTest import QTest
        QTest.keyClick(canvas, Qt.Key.Key_Escape)
        pump(50)
        check("Esc 清掉框选", not canvas._text_objects and not canvas.selected_text())

        # 重新框选，再用普通点击空白清掉
        p1 = vp(20, 48)
        p2 = vp(440, 100)
        send_mouse(canvas, QEvent.MouseButtonPress, p1, Qt.AltModifier)
        send_mouse(canvas, QEvent.MouseMove, p2, Qt.AltModifier, buttons=Qt.LeftButton)
        send_mouse(canvas, QEvent.MouseButtonRelease, p2, Qt.AltModifier)
        pump(40)
        check("重新框选成功", canvas.selected_text() == "COL1-T1\nCOL2-T1")
        send_mouse(canvas, QEvent.MouseButtonPress, blank)
        send_mouse(canvas, QEvent.MouseButtonRelease, blank, buttons=Qt.NoButton)
        pump(40)
        check("普通点击空白处清掉框选", not canvas._text_objects and not canvas._text_sel)

        # 再框选，切模式清掉
        p1 = vp(20, 48)
        p2 = vp(440, 100)
        send_mouse(canvas, QEvent.MouseButtonPress, p1, Qt.AltModifier)
        send_mouse(canvas, QEvent.MouseMove, p2, Qt.AltModifier, buttons=Qt.LeftButton)
        send_mouse(canvas, QEvent.MouseButtonRelease, p2, Qt.AltModifier)
        pump(40)
        canvas.set_mode("annot")
        pump(80)
        check("切换模式清掉框选", not canvas._text_objects and not canvas.selected_text())
        canvas.set_mode("browse")
        pump(80)

        print("\n[6. 普通拖选不受影响]")
        start = vp(55, 75)
        end = vp(105, 75)
        send_mouse(canvas, QEvent.MouseButtonPress, start)
        send_mouse(canvas, QEvent.MouseMove, end, buttons=Qt.LeftButton)
        send_mouse(canvas, QEvent.MouseButtonRelease, end)
        pump(50)
        check("不按 Alt 拖动仍是连续文字选区（不进入多对象框选）",
              canvas._text_sel is not None and not canvas._text_objects
              and bool(canvas.selected_text()),
              repr(canvas.selected_text()))

        # Alt 小范围拖动但没有框到任何对象 → 清空选区
        canvas._clear_text_selection()
        p1 = vp(180, 250)
        p2 = vp(230, 290)
        send_mouse(canvas, QEvent.MouseButtonPress, p1, Qt.AltModifier)
        send_mouse(canvas, QEvent.MouseMove, p2, Qt.AltModifier, buttons=Qt.LeftButton)
        send_mouse(canvas, QEvent.MouseButtonRelease, p2, Qt.AltModifier)
        pump(40)
        check("Alt 框选空白区域 → 没有选区", not canvas._text_objects
              and not canvas._text_sel and not canvas.selected_text())
    finally:
        win._ask_on_close = False
        win.close()

    print(f"\n===== V6.5 Alt 框选文本自检：{len(PASS)} 项通过，{len(FAIL)} 项失败 =====")
    if FAIL:
        print("失败项：")
        for name in FAIL:
            print("  - " + name)
        sys.exit(1)


if __name__ == "__main__":
    main()