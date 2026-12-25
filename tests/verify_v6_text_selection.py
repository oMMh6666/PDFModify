"""V6.1 页面文字交互自检：悬停 I 形光标、拖选文字、纯文本复制。

运行：.venv\\Scripts\\python.exe tests\\verify_v6_text_selection.py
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
from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import (QImage, QKeyEvent, QMouseEvent, QPainter)  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import pdfcore  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.search import visual_rect_to_display  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.textlayout import (PageTextLayout, build_page_text_layout,  # noqa: E402
                                 empty_layout)
from pdfmodify.theme import apply_palette  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
TMP = tempfile.mkdtemp(prefix="pdfmodify_text_sel_")

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def mouse(canvas, kind: str, pos: QPoint, *, mods=Qt.NoModifier,
          button=Qt.LeftButton) -> None:
    types = {"press": QEvent.MouseButtonPress, "move": QEvent.MouseMove,
             "release": QEvent.MouseButtonRelease}
    buttons = Qt.NoButton if kind == "release" else button
    event = QMouseEvent(types[kind], QPointF(pos),
                        QPointF(canvas.viewport().mapToGlobal(pos)),
                        button, buttons, mods)
    if kind == "press":
        canvas.mousePressEvent(event)
    elif kind == "move":
        canvas.mouseMoveEvent(event)
    else:
        canvas.mouseReleaseEvent(event)


def double_click(canvas, pos: QPoint, *, mods=Qt.NoModifier) -> None:
    event = QMouseEvent(QEvent.MouseButtonDblClick, QPointF(pos),
                        QPointF(canvas.viewport().mapToGlobal(pos)),
                        Qt.LeftButton, Qt.LeftButton, mods)
    canvas.mouseDoubleClickEvent(event)


def annotate_double_click_text(canvas, page, layout, idx: int) -> None:
    """模拟系统双击序列：按下 → 松开 → 双击 → 松开。"""
    pos = canvas.mapFromScene(page.mapToScene(layout.chars[idx].rect.center()))
    mouse(canvas, "press", pos)
    mouse(canvas, "release", pos)
    double_click(canvas, pos)
    mouse(canvas, "release", pos)


def key(canvas, code, mods=Qt.NoModifier) -> None:
    canvas.keyPressEvent(QKeyEvent(QEvent.KeyPress, code, mods))


def drag_text(canvas, page, layout, start_idx: int, end_idx: int, *, mods=Qt.NoModifier):
    p0 = canvas.mapFromScene(page.mapToScene(layout.chars[start_idx].rect.center()))
    p1 = canvas.mapFromScene(page.mapToScene(layout.chars[end_idx].rect.center()))
    mouse(canvas, "press", p0, mods=mods)
    middle = p0 + QPoint(8, 0)
    if middle == p0:
        middle = p0 + QPoint(0, 8)
    mouse(canvas, "move", middle)
    mouse(canvas, "move", p1)
    mouse(canvas, "release", p1)


def line_text(layout: PageTextLayout, line_no: int) -> str:
    return "".join(c.ch for c in layout.lines[line_no].chars)


def char_index(layout: PageTextLayout, line_no: int, sub: str) -> int:
    chars = layout.lines[line_no].chars
    off = line_text(layout, line_no).index(sub)
    return chars[off].index


def find_page(win: MainWindow, name: str, page_no: int = 0):
    for ref in win.model.pages:
        info = win.model.docs.get(ref.doc_id)
        if info is not None and info.name == name and ref.page_no == page_no:
            return ref
    return None


def main() -> None:
    app = QApplication(sys.argv)
    settings = Settings(os.path.join(TMP, "settings.json"))
    apply_palette(app, "dark")
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(200)
    win.open_files([os.path.join(SAMPLES, "sample_A.pdf"),
                    os.path.join(SAMPLES, "sample_B.pdf"),
                    os.path.join(SAMPLES, "sample_C_scan.pdf")], -1)
    pump(300)
    canvas = win.canvas
    messages: list[str] = []
    canvas.statusMessage.connect(messages.append)

    ref_a = find_page(win, "sample_A.pdf", 0)
    ref_b = find_page(win, "sample_B.pdf", 1)
    ref_scan = find_page(win, "sample_C_scan.pdf", 0)
    check("样张页面已载入", all(r is not None for r in (ref_a, ref_b, ref_scan)))
    page_a = canvas.items[ref_a.uid]
    page_b = canvas.items[ref_b.uid]
    page_scan = canvas.items[ref_scan.uid]
    layout_a = canvas._text_layout_for(ref_a)
    layout_b = canvas._text_layout_for(ref_b)
    layout_scan = canvas._text_layout_for(ref_scan)

    # ------------------------------------------------------------------ #
    print("\n[1. 文字提取与纯逻辑]")
    # ------------------------------------------------------------------ #
    check("文字层提取出 6 行", len(layout_a.lines) == 6, str(len(layout_a.lines)))
    check("第 0 行文字正确", line_text(layout_a, 0) == "Document A - Page 1",
          repr(line_text(layout_a, 0)))
    check("第 2 行文字正确",
          line_text(layout_a, 2) == "MARKER-A-001 appears here and must be removable.",
          repr(line_text(layout_a, 2)))
    check("扫描页无文字层", layout_scan.is_empty(), f"chars={len(layout_scan)}")
    check("空布局 hit/nearest 安全返回 None",
          layout_scan.hit_char(QPointF(10, 10)) is None
          and layout_scan.nearest_char(QPointF(10, 10)) is None)
    check("空布局选区文字为空", layout_scan.selected_text(0, 5) == "")
    check("空布局选区矩形为空", layout_scan.selection_rects(0, 5) == [])
    check("空布局工厂返回空布局", empty_layout().is_empty())

    marker_idx = char_index(layout_a, 2, "MARKER-A-001")
    marker_char = layout_a.chars[marker_idx]
    check("命中字符中心返回正确字符", marker_idx == marker_char.index
          and marker_char.ch == "M", marker_char.ch)
    hit = layout_a.hit_char(marker_char.rect.center())
    check("hit_char 在字中心命中", hit is not None
          and layout_a.chars[hit].ch == "M", str(hit))
    blank_point = QPointF(marker_char.rect.center().x(), 400.0)
    check("hit_char 在空白处不命中", layout_a.hit_char(blank_point) is None)

    line1 = layout_a.lines[1]
    left_point = QPointF(line1.rect.left() - 80.0, line1.rect.center().y())
    right_point = QPointF(line1.rect.right() + 80.0, line1.rect.center().y())
    check("nearest_char 在行左侧取行首",
          layout_a.nearest_char(left_point) == line1.chars[0].index)
    check("nearest_char 在行右侧取行尾",
          layout_a.nearest_char(right_point) == line1.chars[-1].index)
    below = QPointF(line1.rect.center().x(), line1.rect.bottom() + 1.0)
    nearest_below = layout_a.nearest_char(below)
    check("nearest_char 行间取较近行（紧贴下一行上方）", nearest_below is not None
          and line1.chars[0].index <= nearest_below <= line1.chars[-1].index,
          str(nearest_below))

    # 行内选区
    p_idx = char_index(layout_a, 1, "paragraph")
    q_idx = char_index(layout_a, 1, "for") + 2   # 含 'r'，选到 "paragraph for"
    text_inline = layout_a.selected_text(p_idx, q_idx)
    check("行内选区文字原样保留空格", text_inline == "paragraph for",
          repr(text_inline))
    check("反选（start > end）结果一致",
          layout_a.selected_text(q_idx, p_idx) == text_inline)
    check("行内选区高亮只有 1 条矩形",
          len(layout_a.selection_rects(p_idx, q_idx)) == 1,
          str(len(layout_a.selection_rects(p_idx, q_idx))))

    # 跨行选区
    end_idx = char_index(layout_a, 2, "MARKER")
    multi = layout_a.selected_text(p_idx, end_idx)
    expected = "paragraph for page 1.\nM"
    check("跨行选区补换行符", multi == expected, repr(multi))
    check("跨行选区高亮拆成 2 条矩形",
          len(layout_a.selection_rects(p_idx, end_idx)) == 2)
    check("跨行选区文字不含 HTML", "<" not in multi and ">" not in multi)

    # 旋转页（文档 /Rotate=90）
    check("文档 /Rotate=90 页文字提取正确",
          line_text(layout_b, 0) == "Document B - Portrait",
          repr(line_text(layout_b, 0)))
    first_b = layout_b.lines[0].chars[0].rect
    last_b = layout_b.lines[0].chars[-1].rect
    check("旋转页首行在视觉上竖排（x 接近、y 递增）",
          abs(first_b.center().x() - last_b.center().x()) < 2.0
          and last_b.center().y() > first_b.center().y() + 60.0,
          f"{first_b.center()} -> {last_b.center()}")

    # 用户追加旋转：显示坐标应和 visual_rect_to_display 完全一致
    visual_page = fitz.open(os.path.join(SAMPLES, "sample_B.pdf"))[1]
    pw, ph = float(visual_page.rect.width), float(visual_page.rect.height)
    doc_b = fitz.open(os.path.join(SAMPLES, "sample_B.pdf"))
    rot_ok = True
    detail_rot = ""
    for rot in (90, 180, 270):
        laid = build_page_text_layout(doc_b, 1, rot, pw, ph)
        base = build_page_text_layout(doc_b, 1, 0, pw, ph)
        if len(laid.chars) != len(base.chars):
            rot_ok = False
            detail_rot = f"rot={rot}: chars differ"
            break
        # 取两个字符的视觉矩形反查（与 layout 同源内容坐标，检查的是叠加用户旋转的映射）
        for idx in (0, len(base.chars) // 2, len(base.chars) - 1):
            r0 = base.chars[idx].rect  # 用户旋转 0 时即视觉坐标
            expected_rect = visual_rect_to_display(r0.left(), r0.top(), r0.right(),
                                                   r0.bottom(), pw, ph, rot)
            got = laid.chars[idx].rect
            if (abs(got.left() - expected_rect.left()) > 0.05
                    or abs(got.top() - expected_rect.top()) > 0.05
                    or abs(got.width() - expected_rect.width()) > 0.05
                    or abs(got.height() - expected_rect.height()) > 0.05):
                rot_ok = False
                detail_rot = f"rot={rot} idx={idx} got={got} exp={expected_rect}"
                break
        if not rot_ok:
            break
    check("用户旋转 90/180/270 的文字坐标映射一致", rot_ok, detail_rot)

    # ------------------------------------------------------------------ #
    print("\n[2. 悬停光标]")
    # ------------------------------------------------------------------ #
    canvas.ensure_visible(ref_a.uid)
    pump(80)
    char_a = layout_a.chars[char_index(layout_a, 2, "appears")]
    char_pos = canvas.mapFromScene(page_a.mapToScene(char_a.rect.center()))
    mouse(canvas, "move", char_pos)
    check("悬停在文字上 → I 形光标", canvas.viewport().cursor().shape() == Qt.IBeamCursor,
          str(canvas.viewport().cursor().shape()))

    blank_pos = canvas.mapFromScene(page_a.mapToScene(QPointF(60.0, 400.0)))
    mouse(canvas, "move", blank_pos)
    check("悬停在页面空白 → 标准箭头",
          canvas.viewport().cursor().shape() == Qt.ArrowCursor,
          str(canvas.viewport().cursor().shape()))

    # 勾选框优先于文字（勾选框在页外空白带，本就不压在页面上）
    cb = canvas._checkbox_rect_for(
        canvas.mapFromScene(page_a.sceneBoundingRect()).boundingRect()).center()
    mouse(canvas, "move", cb)
    check("悬停在勾选框 → 手形光标",
          canvas.viewport().cursor().shape() == Qt.PointingHandCursor,
          str(canvas.viewport().cursor().shape()))

    scan_pos = canvas.mapFromScene(page_scan.mapToScene(
        QPointF(page_scan.display_width() / 2.0, page_scan.display_height() / 2.0)))
    mouse(canvas, "move", scan_pos)
    check("悬停在扫描页（无文字）→ 标准箭头",
          canvas.viewport().cursor().shape() == Qt.ArrowCursor,
          str(canvas.viewport().cursor().shape()))

    # 文档 /Rotate=90 页悬停
    canvas.ensure_visible(ref_b.uid)
    pump(80)
    char_b = layout_b.chars[char_index(layout_b, 1, "Portrait")]
    pos_b = canvas.mapFromScene(page_b.mapToScene(char_b.rect.center()))
    mouse(canvas, "move", pos_b)
    check("文档旋转页悬停文字 → I 形光标",
          canvas.viewport().cursor().shape() == Qt.IBeamCursor,
          str(canvas.viewport().cursor().shape()))

    # ------------------------------------------------------------------ #
    print("\n[3. 拖选文字]")
    # ------------------------------------------------------------------ #
    canvas.ensure_visible(ref_a.uid)
    pump(80)
    p_idx = char_index(layout_a, 1, "paragraph")
    q_idx = char_index(layout_a, 1, "for") + 2   # 含 'r'，选到 "paragraph for"
    drag_text(canvas, page_a, layout_a, p_idx, q_idx)
    pump(40)
    rng = canvas.text_selection_range()
    check("拖选后选区范围正确", rng is not None and rng[0] == ref_a.uid
          and rng[1] == p_idx and rng[2] == q_idx, str(rng))
    check("拖选文字内容正确", canvas.selected_text() == "paragraph for",
          repr(canvas.selected_text()))
    check("拖选后状态栏提示字符数",
          any("已选中 13 个字符" in m for m in messages), str(messages[-1:]))

    # 反向拖选
    drag_text(canvas, page_a, layout_a, q_idx, p_idx)
    check("反向拖选同样选中相同文字", canvas.selected_text() == "paragraph for",
          repr(canvas.selected_text()))
    rng = canvas.text_selection_range()
    check("反向拖选范围归一化", rng is not None and rng[1] == p_idx and rng[2] == q_idx)

    # 跨行拖选
    drag_text(canvas, page_a, layout_a, p_idx, end_idx)
    multi_text = canvas.selected_text()
    check("跨行拖选得到带换行的纯文本", multi_text == expected, repr(multi_text))
    check("跨行拖选范围覆盖两行",
          canvas.text_selection_range() == (ref_a.uid, p_idx, end_idx),
          str(canvas.text_selection_range()))

    # 选区高亮绘制（画到透明图上有不透明像素）
    img = QImage(int(page_a.display_width()) + 8, int(page_a.display_height()) + 8,
                 QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    painter = QPainter(img)
    canvas.paint_text_selection(painter, ref_a.uid)
    painter.end()
    painted = sum(1 for y in range(0, img.height(), 4) for x in range(0, img.width(), 4)
                  if img.pixelColor(x, y).alpha() > 20)
    check("选区高亮绘制出可见像素", painted > 20, str(painted))
    # 其他页不会画出选区
    img2 = QImage(300, 300, QImage.Format_ARGB32_Premultiplied)
    img2.fill(Qt.transparent)
    painter2 = QPainter(img2)
    canvas.paint_text_selection(painter2, ref_b.uid)
    painter2.end()
    other = sum(1 for y in range(0, 300, 4) for x in range(0, 300, 4)
                if img2.pixelColor(x, y).alpha() > 20)
    check("选区高亮只画在选中的那一页", other == 0, str(other))

    # Shift+点击延长选区
    start_idx = char_index(layout_a, 1, "Plain")
    drag_text(canvas, page_a, layout_a, start_idx, p_idx)
    shift_pos = canvas.mapFromScene(page_a.mapToScene(layout_a.chars[q_idx].rect.center()))
    mouse(canvas, "press", shift_pos, mods=Qt.ShiftModifier)
    mouse(canvas, "release", shift_pos, mods=Qt.ShiftModifier)
    rng = canvas.text_selection_range()
    check("Shift+点击延长选区",
          rng == (ref_a.uid, start_idx, q_idx) and canvas.selected_text() == "Plain paragraph for",
          f"{rng} {canvas.selected_text()!r}")

    # 单击文字（不拖）也保留该字符选区
    click_pos = canvas.mapFromScene(page_a.mapToScene(layout_a.chars[p_idx].rect.center()))
    mouse(canvas, "press", click_pos)
    mouse(canvas, "release", click_pos)
    rng = canvas.text_selection_range()
    check("单击文字不拖 → 选中该字符且保持选中",
          rng == (ref_a.uid, p_idx, p_idx)
          and canvas.selected_text() == layout_a.chars[p_idx].ch,
          f"{rng} {canvas.selected_text()!r}")
    check("单击单个字符高亮 1 条矩形",
          len(layout_a.selection_rects(p_idx, p_idx)) == 1)
    check("单击单字符状态栏提示 1 个字符",
          any("已选中 1 个字符" in m for m in messages), str(messages[-1:]))

    # 再点另一个字符 → 选区切换到新字符
    other_pos = canvas.mapFromScene(page_a.mapToScene(layout_a.chars[q_idx].rect.center()))
    mouse(canvas, "press", other_pos)
    mouse(canvas, "release", other_pos)
    rng = canvas.text_selection_range()
    check("单击另一个字符 → 选区切换为新的单字符",
          rng == (ref_a.uid, q_idx, q_idx)
          and canvas.selected_text() == layout_a.chars[q_idx].ch,
          f"{rng} {canvas.selected_text()!r}")

    # 单字符选区可以直接 Ctrl+C 复制
    app.clipboard().clear()
    canvas.copy_selected_text()
    check("单击选中的单字符可直接复制",
          app.clipboard().text() == layout_a.chars[q_idx].ch
          and list(app.clipboard().mimeData().formats()) == ["text/plain"])

    # 双击文字 → 选中所在文本对象（MuPDF 文本块）的全部文字
    marker_any = char_index(layout_a, 2, "appears") + 2
    annotate_double_click_text(canvas, page_a, layout_a, marker_any)
    expected_block = line_text(layout_a, 2)
    rng = canvas.text_selection_range()
    span = layout_a.block_range(marker_any)
    check("双击文字选中整个文本对象",
          rng is not None and rng[0] == ref_a.uid and span is not None
          and rng[1] == span[0] and rng[2] == span[1],
          str(rng))
    check("双击选中的文字等于该文本对象全部文字",
          canvas.selected_text() == expected_block,
          repr(canvas.selected_text()))
    check("双击后状态栏提示全部字符数",
          any(f"已选中 {len(expected_block)} 个字符" in m for m in messages),
          str(messages[-1:]))
    app.clipboard().clear()
    canvas.copy_selected_text()
    check("双击整块选中后复制为纯文本",
          app.clipboard().text() == expected_block
          and list(app.clipboard().mimeData().formats()) == ["text/plain"])

    # 双击页面空白仍走原来的双击页面信号（不产生文字选区）
    dbl_signals: list[str] = []
    canvas.pageDoubleClicked.connect(dbl_signals.append)
    mouse(canvas, "press", blank_pos)
    mouse(canvas, "release", blank_pos)
    double_click(canvas, blank_pos)
    mouse(canvas, "release", blank_pos)
    check("双击页面空白仍发出 pageDoubleClicked 且无文字选区",
          dbl_signals and dbl_signals[-1] == ref_a.uid
          and canvas.text_selection_range() is None,
          f"{dbl_signals} {canvas.text_selection_range()}")

    # 点页面空白处清掉已有选区，同时仍正常选中页面
    drag_text(canvas, page_a, layout_a, p_idx, q_idx)
    check("拖动前已有文字选区", canvas.has_text_selection())
    mouse(canvas, "press", blank_pos)
    mouse(canvas, "release", blank_pos)
    check("点页面空白清除文字选区", canvas.text_selection_range() is None)
    check("点页面空白仍选中该页", ref_a.uid in canvas.selection)

    # 从页面空白处按下仍走原来的页面拖动逻辑
    mouse(canvas, "press", blank_pos)
    mouse(canvas, "move", blank_pos + QPoint(2, 0))
    check("页面空白拖动仍进入页面拖拽（不产生文字选区）",
          canvas._drag is not None and canvas._text_sel is None)
    mouse(canvas, "release", blank_pos + QPoint(2, 0))
    canvas._drag = None
    canvas._clear_indicator()
    canvas.viewport().update()
    pump(30)

    # 放大后坐标映射仍正确
    canvas.set_zoom(2.0)
    canvas.ensure_visible(ref_a.uid)
    pump(120)
    p2 = canvas.mapFromScene(page_a.mapToScene(layout_a.chars[p_idx].rect.center()))
    mouse(canvas, "move", p2)
    check("放大 2x 悬停文字仍为 I 形光标",
          canvas.viewport().cursor().shape() == Qt.IBeamCursor,
          str(canvas.viewport().cursor().shape()))
    drag_text(canvas, page_a, layout_a, p_idx, q_idx)
    check("放大 2x 拖选文字仍正确", canvas.selected_text() == "paragraph for",
          repr(canvas.selected_text()))
    canvas.set_zoom(1.0)
    canvas.ensure_visible(ref_a.uid)
    pump(80)

    # 文档旋转页拖选
    canvas.ensure_visible(ref_b.uid)
    pump(80)
    b_start = char_index(layout_b, 1, "Portrait")
    b_end = char_index(layout_b, 1, "with") + 3   # 含 'h'，选到 "with"
    drag_text(canvas, page_b, layout_b, b_start, b_end)
    check("文档旋转页拖选文字正确", canvas.selected_text() == "Portrait page with",
          repr(canvas.selected_text()))
    canvas._clear_text_selection()

    # 扫描页按下拖动不产生文字选区
    canvas.ensure_visible(ref_scan.uid)
    pump(80)
    mouse(canvas, "press", scan_pos)
    mouse(canvas, "move", scan_pos + QPoint(10, 0))
    check("扫描页拖动不产生文字选区", canvas._text_sel is None)
    mouse(canvas, "release", scan_pos + QPoint(10, 0))

    # ------------------------------------------------------------------ #
    print("\n[4. 复制（仅纯文本）]")
    # ------------------------------------------------------------------ #
    canvas.ensure_visible(ref_a.uid)
    pump(80)
    drag_text(canvas, page_a, layout_a, p_idx, end_idx)
    expected_text = canvas.selected_text()
    check("复制前选区非空", bool(expected_text), repr(expected_text))

    # 预先塞入带 HTML/图片的剪贴板，确认复制后被纯文本完全覆盖
    old_mime = QMimeData()
    old_mime.setText("旧文本")
    old_mime.setHtml("<b>旧富文本</b>")
    app.clipboard().setMimeData(old_mime)
    key(canvas, Qt.Key_C, Qt.ControlModifier)
    pump(30)
    mime = app.clipboard().mimeData()
    check("Ctrl+C 后剪贴板文字等于选区纯文本",
          app.clipboard().text() == expected_text,
          f"{app.clipboard().text()!r} vs {expected_text!r}")
    check("剪贴板只包含 text/plain 格式",
          list(mime.formats()) == ["text/plain"], str(mime.formats()))
    check("剪贴板不带 HTML", not mime.hasHtml() and not mime.hasFormat("text/html"))
    check("剪贴板不带图片/URL", not mime.hasImage() and not mime.hasUrls())
    check("复制后状态栏提示字符数",
          any(f"已复制 {len(expected_text)} 个字符" in m for m in messages),
          str(messages[-1:]))

    # Ctrl+Insert 同样复制；右键复制走同一个方法
    app.clipboard().clear()
    key(canvas, Qt.Key_Insert, Qt.ControlModifier)
    check("Ctrl+Insert 同样复制纯文本",
          app.clipboard().text() == expected_text
          and list(app.clipboard().mimeData().formats()) == ["text/plain"])
    app.clipboard().clear()
    copied = canvas.copy_selected_text()
    check("copy_selected_text 返回复制内容", copied == expected_text
          and app.clipboard().text() == expected_text)

    # 全选本页文字
    ok_all = canvas.select_all_text_on_page(ref_a.uid)
    full_text = canvas.selected_text()
    check("全选本页文字可用", ok_all and full_text == layout_a.selected_text(
        0, len(layout_a.chars) - 1), f"{len(full_text)} chars")
    check("全选文字包含多行与空格",
          "Document A - Page 1\nPlain paragraph for page 1." in full_text)
    app.clipboard().clear()
    canvas.copy_selected_text()
    check("全选复制为多行纯文本",
          app.clipboard().text() == full_text
          and list(app.clipboard().mimeData().formats()) == ["text/plain"])
    check("扫描页全选返回 False", not canvas.select_all_text_on_page(ref_scan.uid))

    # Esc 清除选区
    key(canvas, Qt.Key_Escape)
    check("Esc 清除文字选区", canvas.text_selection_range() is None)

    # 没有选区时 Ctrl+C 不动剪贴板
    app.clipboard().clear()
    sentinel = QMimeData()
    sentinel.setText("keep")
    app.clipboard().setMimeData(sentinel)
    key(canvas, Qt.Key_C, Qt.ControlModifier)
    check("无选区时 Ctrl+C 不改剪贴板", app.clipboard().text() == "keep")

    # 多行文本块：双击任意一行都选中整个段落（单个文本对象）的全部文字
    para_path = os.path.join(TMP, "paragraph_block.pdf")
    doc = fitz.open()
    page = doc.new_page(width=420, height=300)
    page.insert_textbox(
        fitz.Rect(40, 40, 380, 220),
        "This is a long paragraph used to test double click select all of a single "
        "text object. It should wrap across several lines and stay one block.",
        fontsize=12)
    doc.save(para_path)
    doc.close()
    win.open_files([para_path], -1)
    pump(250)
    ref_para = find_page(win, "paragraph_block.pdf", 0)
    check("多行段落样张载入", ref_para is not None)
    if ref_para is not None:
        page_para = canvas.items[ref_para.uid]
        layout_para = canvas._text_layout_for(ref_para)
        check("多行段落仍有 3 行且同属 1 个文本对象",
              len(layout_para.lines) == 3 and len(layout_para.blocks) == 1,
              f"lines={len(layout_para.lines)} blocks={len(layout_para.blocks)}")
        block_span = layout_para.block_range(0)
        block_expected = layout_para.block_text(0)
        check("文本对象范围覆盖全部 3 行",
              block_span == (0, len(layout_para.chars) - 1)
              and block_expected.count("\n") == 2,
              f"{block_span} newlines={block_expected.count(chr(10))}")
        check("block_range 越界安全返回 None",
              layout_para.block_range(-1) is None
              and layout_para.block_range(len(layout_para.chars)) is None)
        canvas.ensure_visible(ref_para.uid)
        pump(80)
        # 双击第三行的任意字符，也应选中整个多行文本对象
        third_start = layout_para.lines[2].chars[0].index
        annotate_double_click_text(canvas, page_para, layout_para, third_start)
        check("双击多行段落末行选中整个文本对象",
              canvas.selected_text() == block_expected,
              repr(canvas.selected_text()))
        check("双击多行段落选区覆盖首行到末行",
              canvas.text_selection_range() == (
                  ref_para.uid, block_span[0], block_span[1]))
        app.clipboard().clear()
        canvas.copy_selected_text()
        check("双击多行段落复制为带换行的纯文本",
              app.clipboard().text() == block_expected
              and list(app.clipboard().mimeData().formats()) == ["text/plain"]
              and "\n" in app.clipboard().text())
        canvas._clear_text_selection()

    # 中文编码/纯文本编码（纯中文 + 数字分开，避免 MuPDF 对 CJK 字体里夹排西文自动插空格）
    cjk_path = os.path.join(TMP, "cjk_text.pdf")
    doc = fitz.open()
    page = doc.new_page(width=420, height=220)
    page.insert_text((50, 80), "中文测试 纯文本", fontname="china-s", fontsize=16)
    page.insert_text((50, 120), "第二行 汉字", fontname="china-s", fontsize=16)
    doc.save(cjk_path)
    doc.close()
    win.open_files([cjk_path], -1)
    pump(250)
    ref_cjk = find_page(win, "cjk_text.pdf", 0)
    check("中文样张载入", ref_cjk is not None)
    cjk_expected = "中文测试 纯文本\n第二行 汉字"
    if ref_cjk is not None:
        layout_cjk = canvas._text_layout_for(ref_cjk)
        full_cjk = layout_cjk.selected_text(0, len(layout_cjk.chars) - 1)
        check("中文文字层提取正确", full_cjk == cjk_expected,
              repr(full_cjk))
        page_cjk = canvas.items[ref_cjk.uid]
        canvas.ensure_visible(ref_cjk.uid)
        pump(80)
        c0 = layout_cjk.chars[0]
        pos0 = canvas.mapFromScene(page_cjk.mapToScene(c0.rect.center()))
        mouse(canvas, "move", pos0)
        check("中文字符悬停 → I 形光标",
              canvas.viewport().cursor().shape() == Qt.IBeamCursor)
        drag_text(canvas, page_cjk, layout_cjk, 0, len(layout_cjk.chars) - 1)
        check("中文拖选文字正确", canvas.selected_text() == cjk_expected,
              repr(canvas.selected_text()))
        app.clipboard().clear()
        canvas.copy_selected_text()
        mime_cjk = app.clipboard().mimeData()
        check("中文复制到剪贴板内容正确（Unicode 编码）",
              app.clipboard().text() == cjk_expected
              and app.clipboard().text().encode("utf-8").decode("utf-8")
              == cjk_expected)
        check("中文复制同样只有 text/plain",
              list(mime_cjk.formats()) == ["text/plain"]
              and not mime_cjk.hasHtml())

    # ------------------------------------------------------------------ #
    print("\n[5. 模式切换与页面旋转]")
    # ------------------------------------------------------------------ #
    canvas.ensure_visible(ref_a.uid)
    pump(80)
    drag_text(canvas, page_a, layout_a, p_idx, q_idx)
    check("切换模式前有选区", canvas.has_text_selection())
    canvas.set_mode("annot")
    check("进入标注模式清掉文字选区", canvas.text_selection_range() is None)
    mpos = canvas.mapFromScene(page_a.mapToScene(layout_a.chars[p_idx].rect.center()))
    mouse(canvas, "move", mpos)
    check("标注模式悬停文字仍为十字光标",
          canvas.viewport().cursor().shape() == Qt.CrossCursor,
          str(canvas.viewport().cursor().shape()))
    canvas.set_mode("browse")
    mouse(canvas, "move", mpos)
    check("回到浏览模式悬停文字恢复 I 形光标",
          canvas.viewport().cursor().shape() == Qt.IBeamCursor)
    canvas.set_mode("redact")
    check("进入涂黑模式清掉文字选区且为十字光标",
          canvas.text_selection_range() is None
          and canvas.viewport().cursor().shape() == Qt.CrossCursor)
    canvas.set_mode("form")
    canvas.set_mode("browse")
    pump(120)

    # 旋转页面后选区清除、文字层按新角度重建且仍可悬停/拖选
    canvas.ensure_visible(ref_a.uid)
    pump(50)
    drag_text(canvas, page_a, layout_a, p_idx, q_idx)
    check("旋转前已有文字选区", canvas.has_text_selection())
    w_before, h_before = page_a.display_width(), page_a.display_height()
    with win.model.edit("旋转页面"):
        win.model.rotate_refs([ref_a.uid], 90)
    pump(160)
    ref_a_rot = win.model.find(ref_a.uid)
    check("旋转后文字选区被清除", canvas.text_selection_range() is None)
    check("旋转后页面显示宽高交换",
          abs(page_a.display_width() - h_before) < 0.05
          and abs(page_a.display_height() - w_before) < 0.05,
          f"{page_a.display_width():.1f}x{page_a.display_height():.1f}")
    layout_a_rot = canvas._text_layout_for(ref_a_rot)
    check("旋转后文字层重新构建且文字完整",
          layout_a_rot.chars[0].ch == "D"
          and layout_a_rot.selected_text(0, len(layout_a_rot.chars) - 1)
          == layout_a.selected_text(0, len(layout_a.chars) - 1))
    r0 = layout_a.chars[0].rect
    got0 = layout_a_rot.chars[0].rect
    pw_a, ph_a = win.model.page_size(ref_a_rot)
    # ref.rotate=90：显示坐标 = (ph - y, x)
    exp_left = ph_a - r0.bottom()
    exp_top = r0.left()
    check("旋转后文字层坐标按 90° 映射",
          abs(got0.left() - exp_left) < 0.05 and abs(got0.top() - exp_top) < 0.05,
          f"{got0} vs ({exp_left:.2f},{exp_top:.2f})")
    canvas.ensure_visible(ref_a.uid)
    pump(100)
    rot_start = char_index(layout_a_rot, 1, "Plain")
    rot_end = char_index(layout_a_rot, 1, "paragraph") + len("paragraph") - 1
    pos_rot = canvas.mapFromScene(
        page_a.mapToScene(layout_a_rot.chars[rot_start].rect.center()))
    mouse(canvas, "move", pos_rot)
    check("页面旋转后悬停文字仍为 I 形光标",
          canvas.viewport().cursor().shape() == Qt.IBeamCursor,
          str(canvas.viewport().cursor().shape()))
    drag_text(canvas, page_a, layout_a_rot, rot_start, rot_end)
    check("页面旋转后拖选文字正确", canvas.selected_text() == "Plain paragraph",
          repr(canvas.selected_text()))
    app.clipboard().clear()
    canvas.copy_selected_text()
    check("页面旋转后复制仍只写纯文本",
          app.clipboard().text() == "Plain paragraph"
          and list(app.clipboard().mimeData().formats()) == ["text/plain"])

    # 撤销旋转后旧缓存不串位
    with win.model.edit("撤销旋转"):
        win.model.rotate_refs([ref_a.uid], 270)
    pump(160)
    ref_a_back = win.model.find(ref_a.uid)
    layout_a_back = canvas._text_layout_for(ref_a_back)
    check("转回 0° 后文字层恢复原坐标",
          abs(layout_a_back.chars[0].rect.left() - r0.left()) < 0.05
          and abs(layout_a_back.chars[0].rect.top() - r0.top()) < 0.05)

    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项；临时目录：{TMP}")
    if FAIL:
        for name in FAIL:
            print("  FAILED:", name)
    sys.exit(0 if not FAIL else 1)


if __name__ == "__main__":
    main()