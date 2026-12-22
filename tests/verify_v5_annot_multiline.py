"""V5.5.2 标注文本多行输入自检：

1) 画布内联标注输入框是 QPlainTextEdit（不再是单行 QLineEdit）；
   Enter 插入换行、不提交、不结束编辑；Ctrl+Enter 才确认；Esc 取消；
   输入框高度随行数增长；点页面别处（失焦/点击）也会确认。
2) 双击 / F2 编辑已有文本时同样 Enter 换行、Ctrl+Enter 确认、Esc 取消，
   改的是同一条标注、不新增。
3) 属性编辑条「内容」框支持多行，Enter 换行并实时写入同一条标注，
   不取消选中、不新增标注。
4) 多行文本应用后导出 PDF：各行都写出、行间距正确、原 PDF 文字保留。

运行：.venv\\Scripts\\python.exe tests\\verify_v5_annot_multiline.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QTextCursor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QPlainTextEdit  # noqa: E402

from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "samples", "sample_A.pdf")
TMP = tempfile.mkdtemp(prefix="pdfmodify_v5_annot_multiline_")

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def text_lines(page: fitz.Page) -> list[dict]:
    out = []
    for blk in page.get_text("dict").get("blocks", []):
        if blk.get("type") != 0:
            continue
        for ln in blk.get("lines", []):
            txt = "".join(sp.get("text", "") for sp in ln.get("spans", []))
            bbox = ln.get("bbox", (0, 0, 0, 0))
            out.append({"text": txt, "flat": "".join(txt.split()),
                        "bbox": bbox, "spans": ln.get("spans", [])})
    return out


def ui_tests() -> int:
    print("== 界面：标注文本多行输入 ==")
    app = QApplication.instance() or QApplication(sys.argv)
    cfg = os.path.join(TMP, "settings.json")
    win = MainWindow(Settings(cfg))
    win._ask_on_close = False
    win.resize(1440, 920)
    win.show()
    pump(300)
    win.open_files([SAMPLE])
    pump(600)
    win.act_annot.trigger()
    pump(150)
    c = win.canvas
    uid = c.model.pages[0].uid
    page = c.items[uid]

    def vp(x: float, y: float) -> QPoint:
        return c.mapFromScene(page.mapToScene(float(x), float(y)))

    def text_anns():
        return [a for a in c.annotations.get(uid, []) if a.shape == "text"]

    # ------------------------------------------------------------------ #
    print("\n[1. 画布内联输入：Enter 换行不提交，Ctrl+Enter 确认]")
    win.annot_shape_combo.setCurrentIndex(3)  # 文本
    pump(60)
    QTest.mouseClick(c.viewport(), Qt.LeftButton, Qt.NoModifier, vp(70, 300))
    pump(120)
    editor = c._annot_text["editor"] if c._annot_text else None
    check("点页新建文本 → 弹出多行输入框 QPlainTextEdit（不是单行 QLineEdit）",
          isinstance(editor, QPlainTextEdit), str(type(editor).__name__))
    check("输入框提示写明「Enter 换行 / Ctrl+Enter 确认」",
          editor is not None
          and "Enter 换行" in editor.placeholderText()
          and "Ctrl+Enter 确认" in editor.placeholderText()
          and "Enter 换行" in editor.toolTip() and "Esc 取消" in editor.toolTip(),
          f"placeholder={editor.placeholderText() if editor else None!r}")
    if editor is None:
        win.close()
        return 1
    h1 = editor.height()
    editor.setPlainText("第一行")
    editor.moveCursor(QTextCursor.MoveOperation.End)
    QTest.keyClick(editor, Qt.Key_Return)
    pump(80)
    after_enter = {
        "editing": c._annot_text is not None,
        "text": editor.toPlainText(),
        "lines": editor.document().blockCount(),
        "height": editor.height(),
        "count": len(text_anns()),
    }
    check("输入第一行后按 Enter → 仍在编辑、文本变成两行（未提交、未生成标注）",
          after_enter["editing"] and after_enter["text"] == "第一行\n"
          and after_enter["lines"] == 2 and after_enter["count"] == 0,
          str(after_enter))
    check("Enter 换行后输入框高度随行数自动增高（不再固定单行）",
          after_enter["height"] > h1, f"{h1}px → {after_enter['height']}px")

    editor.insertPlainText("second line")
    QTest.keyClick(editor, Qt.Key_Return)
    editor.insertPlainText("third")
    pump(80)
    h3 = editor.height()
    check("连续 Enter 换行 → 3 行文本、高度继续增加、仍未提交",
          editor.toPlainText() == "第一行\nsecond line\nthird"
          and editor.document().blockCount() == 3
          and h3 > after_enter["height"] and c._annot_text is not None
          and len(text_anns()) == 0,
          f"text={editor.toPlainText()!r} h={h3}")

    QTest.keyClick(editor, Qt.Key_Return, Qt.ControlModifier)
    pump(140)
    anns = text_anns()
    check("按 Ctrl+Enter → 确认提交为一条三行文本标注并自动选中",
          c._annot_text is None and len(anns) == 1
          and anns[0].text == "第一行\nsecond line\nthird"
          and c.selected_annotation is not None
          and c.selected_annotation.annotation() is anns[0]
          and win.annot_edit_bar.isVisible(),
          f"text={anns[0].text if anns else None!r}")
    ann = anns[0]
    fs = ann.text_font_size()
    expect_h = fs * (1.14 + 2 * 1.22)
    check("多行标注 bbox 高度按 3 行口径计算（与画布/导出一致）",
          abs(ann.bbox().height() - expect_h) < 0.2,
          f"bbox_h={ann.bbox().height():.2f} expect={expect_h:.2f}")

    # ------------------------------------------------------------------ #
    print("\n[2. 编辑已有文本：Enter 换行、Esc 取消、点别处确认，始终同一条标注]")
    c.setFocus()
    QTest.keyClick(c, Qt.Key_F2)
    pump(110)
    ed = c._annot_text["editor"] if c._annot_text else None
    check("选中三行文本按 F2 → 预填完整三行原文",
          isinstance(ed, QPlainTextEdit)
          and ed.toPlainText() == "第一行\nsecond line\nthird"
          and c._annot_text.get("existing") is c.selected_annotation,
          f"text={ed.toPlainText() if ed else None!r}")
    if ed is not None:
        ed.moveCursor(QTextCursor.MoveOperation.End)
        QTest.keyClick(ed, Qt.Key_Return)
        ed.insertPlainText("第四行")
        pump(80)
        editing_after_enter = (c._annot_text is not None
                               and ed.toPlainText() == "第一行\nsecond line\nthird\n第四行"
                               and len(text_anns()) == 1)
        QTest.keyClick(ed, Qt.Key_Escape)
        pump(100)
    else:
        editing_after_enter = False
    check("编辑已有文本时 Enter 也是换行（不提前确认），Esc 取消后原文不变、数量仍 1",
          editing_after_enter and c._annot_text is None
          and ann.text == "第一行\nsecond line\nthird" and len(text_anns()) == 1,
          f"text={ann.text!r} count={len(text_anns())}")

    c.setFocus()
    QTest.keyClick(c, Qt.Key_F2)
    pump(100)
    ed = c._annot_text["editor"] if c._annot_text else None
    if ed is not None:
        ed.moveCursor(QTextCursor.MoveOperation.End)
        QTest.keyClick(ed, Qt.Key_Return)
        ed.insertPlainText("第四行")
        pump(60)
        # 点页面另一处空白：失焦/画布点击确认
        QTest.mouseClick(c.viewport(), Qt.LeftButton, Qt.NoModifier, vp(430, 700))
        pump(180)
    check("编辑已有文本按 Enter 加第四行后点击页面别处 → 自动确认，仍是一条标注",
          c._annot_text is None
          and ann.text == "第一行\nsecond line\nthird\n第四行"
          and len(text_anns()) == 1,
          f"text={ann.text!r} count={len(text_anns())}")

    # ------------------------------------------------------------------ #
    print("\n[3. 属性编辑条「内容」框：多行 + Enter 换行实时改字，不取消选中]")
    sel = c.selected_annotation
    if sel is None:
        if page.annotations:
            c._select_annotation(page.annotations[0])
            pump(80)
            sel = c.selected_annotation
    bar_edit = win.annot_text_edit
    check("属性编辑条内容框为多行 QPlainTextEdit，预填当前多行文字",
          isinstance(bar_edit, QPlainTextEdit)
          and bar_edit.toPlainText() == "第一行\nsecond line\nthird\n第四行"
          and "Enter 换行" in bar_edit.placeholderText(),
          f"text={bar_edit.toPlainText()!r}")
    bar_edit.setFocus()
    bar_edit.selectAll()
    QTest.keyClicks(bar_edit, "ML-A")
    pump(80)
    QTest.keyClick(bar_edit, Qt.Key_Return)
    pump(80)
    check("属性条输入 ML-A 后按 Enter → 插入换行、标注内容变「ML-A\\n」，仍选中不新增",
          ann.text == "ML-A\n" and len(text_anns()) == 1
          and c.selected_annotation is not None
          and win.annot_edit_bar.isVisible()
          and win.annot_text_edit is bar_edit,
          f"text={ann.text!r} selected={c.selected_annotation is not None}")
    QTest.keyClicks(bar_edit, "ML-B")
    pump(100)
    check("继续输入 ML-B → 标注内容实时变为两行「ML-A\\nML-B」，不新增标注",
          ann.text == "ML-A\nML-B" and len(text_anns()) == 1
          and c.annotation_count() == 1,
          f"text={ann.text!r} count={c.annotation_count()}")

    # ------------------------------------------------------------------ #
    print("\n[4. 应用多行标注并导出：每行都写出且行距正确，原 PDF 文字保留]")
    orig_doc = c.model.doc_of(c.model.pages[0])
    orig_words = {w[4] for w in orig_doc.load_page(0).get_text("words")}
    win.btn_annot_apply.click()
    pump(900)
    doc = c.model.doc_of(c.model.pages[0])
    pg = doc.load_page(0)
    lines = text_lines(pg)
    a_line = next((ln for ln in lines if ln["flat"] == "ML-A"), None)
    b_line = next((ln for ln in lines if ln["flat"] == "ML-B"), None)
    check("应用后待应用标注清零（多行文本已烧进页面叠加层）",
          c.annotation_count() == 0, f"count={c.annotation_count()}")
    check("导出 PDF 中两行 ML-A / ML-B 都写出为独立两行",
          a_line is not None and b_line is not None,
          f"lines={[ln['flat'] for ln in lines][-8:]}")
    if a_line is not None and b_line is not None:
        dy = b_line["bbox"][1] - a_line["bbox"][1]
        x_diff = abs(b_line["bbox"][0] - a_line["bbox"][0])
        fs = ann.text_font_size()
        check("两行左边对齐，基线行距 ≈ 字号×1.22（与画布逐行口径一致）",
              x_diff <= 1.5 and abs(dy - fs * 1.22) <= 1.5,
              f"xΔ={x_diff:.2f} dy={dy:.2f} expect≈{fs * 1.22:.2f}")
    new_words = {w[4] for w in pg.get_text("words")}
    check("原 PDF 文字保留（未被多行标注覆盖删除）",
          orig_words.issubset(new_words), f"missing={sorted(orig_words - new_words)[:6]}")

    win.close()
    pump(150)
    app.processEvents()
    return 0


def main() -> int:
    ui_tests()
    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：")
        for name in FAIL:
            print("  - " + name)
    print("临时目录：" + TMP)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())