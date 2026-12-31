# -*- coding: utf-8 -*-
"""V8.0 文本块在位编辑自检：选中文字 → 右键「编辑」→ 在原文本块上直接改字/删字/加字。

运行：.venv\\Scripts\\python.exe tests\\verify_v8_text_edit.py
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
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import __version__, pdfcore  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
TMP = tempfile.mkdtemp(prefix="pdfmodify_text_edit_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def find_block(doc, page_no: int, needle: str) -> int:
    """按文字内容找 rawdict 文本块下标（与 textlayout 的 block 编号一致）。"""
    raw = doc[page_no].get_text("rawdict")
    for i, b in enumerate(raw.get("blocks", [])):
        if b.get("type", 0) != 0:
            continue
        txt = "".join(c["c"] for l in b.get("lines", []) for s in l.get("spans", [])
                      for c in s.get("chars", []))
        if txt == needle:
            return i
    raise AssertionError(f"找不到文本块: {needle!r}")


def block_texts(doc, page_no: int = 0) -> list[str]:
    raw = doc[page_no].get_text("rawdict")
    out = []
    for b in raw.get("blocks", []):
        if b.get("type", 0) != 0:
            continue
        out.append("\n".join("".join(c["c"] for s in l.get("spans", []) for c in s.get("chars", []))
                             for l in b.get("lines", [])))
    return out


def say_doc(doc) -> str:
    return doc[0].get_text().replace("\n", " | ")


def raw_block_style(doc, page_no: int, needle: str) -> dict:
    raw = doc[page_no].get_text("rawdict")
    for b in raw.get("blocks", []):
        if b.get("type", 0) != 0:
            continue
        txt = "".join(c["c"] for l in b["lines"] for s in l["spans"] for c in s["chars"])
        if txt == needle:
            sp = b["lines"][0]["spans"][0]
            return {"origin": tuple(sp["origin"]), "size": float(sp["size"]),
                    "color": int(sp["color"]), "font": sp["font"],
                    "bbox": tuple(b["bbox"])}
    raise AssertionError(f"找不到文本块: {needle!r}")


def raw_lines(doc, page_no: int, needle: str) -> list[tuple[float, float]]:
    raw = doc[page_no].get_text("rawdict")
    for b in raw.get("blocks", []):
        if b.get("type", 0) != 0:
            continue
        txt = "".join(c["c"] for l in b["lines"] for s in l["spans"] for c in s["chars"])
        if txt.replace("\n", "").replace(" ", "") == needle.replace("\n", "").replace(" ", ""):
            return [(float(l["spans"][0]["origin"][0]), float(l["spans"][0]["origin"][1]))
                    for l in b["lines"] if l.get("spans")]
    return []


def all_origins(doc, page_no: int) -> list[tuple[float, float, str]]:
    out = []
    raw = doc[page_no].get_text("rawdict")
    for b in raw.get("blocks", []):
        if b.get("type", 0) != 0:
            continue
        for l in b.get("lines", []):
            if not l.get("spans"):
                continue
            sp = l["spans"][0]
            txt = "".join(c["c"] for s in l["spans"] for c in s["chars"])
            out.append((float(sp["origin"][0]), float(sp["origin"][1]), txt))
    return out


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


def drag_text(canvas, page, layout, start_idx: int, end_idx: int) -> None:
    p0 = canvas.mapFromScene(page.mapToScene(layout.chars[start_idx].rect.center()))
    p1 = canvas.mapFromScene(page.mapToScene(layout.chars[end_idx].rect.center()))
    mouse(canvas, "press", p0)
    mouse(canvas, "move", p0 + QPoint(6, 0))
    mouse(canvas, "move", p1)
    mouse(canvas, "release", p1)


def char_index(layout, sub: str, occurrence: int = 0) -> int:
    """在当前文字层里按行内文字找子串首字符的全局序号。"""
    seen = 0
    for line in layout.lines:
        txt = "".join(c.ch for c in line.chars)
        pos = txt.find(sub)
        while pos >= 0:
            if seen == occurrence:
                return line.chars[pos].index
            seen += 1
            pos = txt.find(sub, pos + 1)
    raise AssertionError(f"文字层里找不到: {sub!r}")


def send_key(widget, code, mods=Qt.NoModifier) -> None:
    QApplication.sendEvent(widget, QKeyEvent(QEvent.KeyPress, code, mods))


def make_demo_pdf(path: str) -> None:
    doc = fitz.open()
    p = doc.new_page(width=400, height=320)
    p.insert_text((50, 80), "Hello World", fontsize=14, color=(0.8, 0.1, 0.1))
    p.insert_text((50, 120), "Second line here", fontsize=14)
    p.insert_text((50, 160), "Third line unchanged", fontsize=14)
    p.insert_text((50, 200), "中文测试 原文第一行", fontname="china-s", fontsize=16)
    p.insert_text((50, 240), "第二行 汉字", fontname="china-s", fontsize=16)
    doc.save(path)
    doc.close()


def main() -> None:
    app = QApplication(sys.argv)

    # ================================================================== #
    print("[1. 核心层：原位替换 / 不改样式 / 范围校验]")
    # ================================================================== #
    core_path = os.path.join(TMP, "core.pdf")
    doc = fitz.open()
    p = doc.new_page(width=400, height=300)
    p.insert_text((50, 80), "Hello World", fontsize=14, color=(0.8, 0.1, 0.1))
    p.insert_text((50, 120), "Second line here", fontsize=14)
    p.insert_text((50, 160), "Third line unchanged", fontsize=14)
    p.draw_rect(fitz.Rect(20, 200, 120, 260), color=(0, 0, 1), fill=(0.9, 0.9, 1))
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 12, 12))
    pix.clear_with(180)
    p.insert_image(fitz.Rect(200, 200, 244, 244), pixmap=pix)
    doc.save(core_path)
    doc.close()

    doc = fitz.open(core_path)
    bi = find_block(doc, 0, "Hello World")
    info = pdfcore.text_block_info(doc, 0, bi)
    check("读取文本块原样信息：文字 / 字号 / 颜色 / 横排",
          info.text == "Hello World" and abs(info.font_size - 14.0) < 0.01
          and info.horizontal and info.color[0] > 0.7 and info.color[1] < 0.2
          and abs(info.lines[0]["origin"][0] - 50.0) < 0.05
          and abs(info.lines[0]["origin"][1] - 80.0) < 0.05,
          f"{info.text!r} size={info.font_size} color={info.color} origin={info.lines[0]['origin']}")
    old_style = raw_block_style(doc, 0, "Hello World")
    drawings_before = len(doc[0].get_drawings())
    images_before = len(doc[0].get_images(full=True))

    changed, msg = pdfcore.replace_text_block(doc, 0, bi, "Hello Edited World", expected_text="Hello World")
    check("替换文本块成功", changed and "已更新" in msg)
    texts = block_texts(doc, 0)
    check("新文字出现在 PDF 文字层、旧文字消失",
          any("Hello Edited World" in t for t in texts)
          and not any("Hello World" in t for t in texts), str(texts))
    check("其它文本块原样保留", "Second line here" in texts and "Third line unchanged" in texts, str(texts))
    new_style = raw_block_style(doc, 0, "Hello Edited World")
    check("新文字保持原位置（同起点、同基线）",
          abs(new_style["origin"][0] - old_style["origin"][0]) < 0.1
          and abs(new_style["origin"][1] - old_style["origin"][1]) < 0.1,
          f"{old_style['origin']} -> {new_style['origin']}")
    check("新文字保持原字号与原颜色",
          abs(new_style["size"] - old_style["size"]) < 0.05
          and new_style["color"] == old_style["color"],
          f"size {old_style['size']}->{new_style['size']} color {hex(old_style['color'])}->{hex(new_style['color'])}")
    check("页面图形与图片原样保留",
          len(doc[0].get_drawings()) == drawings_before
          and len(doc[0].get_images(full=True)) == images_before,
          f"drawings {len(doc[0].get_drawings())}, images {len(doc[0].get_images(full=True))}")

    bi2 = find_block(doc, 0, "Hello Edited World")
    changed_same, msg_same = pdfcore.replace_text_block(doc, 0, bi2, "Hello Edited World")
    check("文字没改 → 不产生改动", (not changed_same) and "没有变化" in msg_same, msg_same)
    before_bad = doc[0].get_text()
    try:
        pdfcore.replace_text_block(doc, 0, bi2, "Wrong Block", expected_text="Not The Same")
        bad_ok = False
    except pdfcore.PdfError as exc:
        bad_ok = "已经发生变化" in str(exc)
    check("原块文字对不上 → 拒绝改错块且文档不变",
          bad_ok and doc[0].get_text() == before_bad)

    bi_second = find_block(doc, 0, "Second line here")
    changed_del, msg_del = pdfcore.replace_text_block(doc, 0, bi_second, "")
    texts = block_texts(doc, 0)
    check("清空整块文字 = 删除该块内容、其它块不动",
          changed_del and "已删除" in msg_del
          and not any("Second line" in t for t in texts)
          and any("Hello Edited World" in t for t in texts)
          and any("Third line unchanged" in t for t in texts), str(texts))

    bi_third = find_block(doc, 0, "Third line unchanged")
    changed_add, _ = pdfcore.replace_text_block(doc, 0, bi_third,
                                                "Third line changed\nAdded second line\nAdded third line")
    origins = [(x, y) for x, y, t in all_origins(doc, 0) if t.strip()]
    new_lines = raw_lines(doc, 0, "Third line changedAdded second lineAdded third line")
    check("增加内容支持多行（换行后逐行写出）",
          changed_add and any("Added second line" in t for t in block_texts(doc, 0))
          and any("Added third line" in t for t in block_texts(doc, 0)),
          str(block_texts(doc, 0)))
    check("多行沿用原行距向下排（基线等差）",
          len(new_lines) == 3
          and abs((new_lines[1][1] - new_lines[0][1]) - (new_lines[2][1] - new_lines[1][1])) < 0.2
          and new_lines[1][1] > new_lines[0][1] > 0,
          str(new_lines))

    # ================================================================== #
    print("\n[2. 中文文字块：子集字体回写、保存后仍可提取]")
    # ================================================================== #
    cjk_path = os.path.join(TMP, "cjk.pdf")
    d = fitz.open()
    pg = d.new_page(width=420, height=220)
    pg.insert_text((50, 80), "中文测试 原文第一行", fontname="china-s", fontsize=16)
    pg.insert_text((50, 120), "第二行 汉字", fontname="china-s", fontsize=16)
    d.save(cjk_path)
    d.close()
    d = fitz.open(cjk_path)
    bi = find_block(d, 0, "中文测试 原文第一行")
    c1, m1 = pdfcore.replace_text_block(d, 0, bi, "中文测试 修改后第一行 新增ABC",
                                        expected_text="中文测试 原文第一行")
    bi_line2 = find_block(d, 0, "第二行 汉字")
    c2, m2 = pdfcore.replace_text_block(d, 0, bi_line2, "第二行 汉字 纯中文新增")
    txts = block_texts(d, 0)
    check("中文文本块可删除/增加文字",
          c1 and c2 and any("修改后第一行" in t and "新增ABC" in t for t in txts)
          and any("纯中文新增" in t for t in txts)
          and not any("原文第一行" in t for t in txts), str(txts))
    fonts = d[0].get_fonts(full=True)
    embedded = [f for f in fonts if f[4] and str(f[4]).startswith("PMFTE")]
    check("中文新文字嵌入子集字体（字体资源名 PMFTE*）", len(embedded) >= 1,
          str([(f[3], f[4]) for f in fonts]))
    cjk_out = os.path.join(TMP, "cjk_edited.pdf")
    d.save(cjk_out, garbage=3, deflate=True)
    d.close()
    d2 = fitz.open(cjk_out)
    reopened = "".join(block_texts(d2, 0))
    check("保存重开后中文新文字仍在、旧文字仍不在",
          "修改后第一行" in reopened and "纯中文新增" in reopened and "原文第一行" not in reopened,
          repr(reopened))
    check("嵌入子集字体体积克制（< 200KB）", os.path.getsize(cjk_out) < 200 * 1024,
          f"{os.path.getsize(cjk_out)} bytes")
    # 渲染墨迹：新中文区域确实画出了字（不是空白/豆腐块）
    pix2 = d2[0].get_pixmap(clip=fitz.Rect(50, 60, 380, 90), dpi=120)
    samples = pix2.samples
    dark = sum(1 for i in range(0, len(samples), pix2.n) if samples[i] < 128)
    check("新中文在页面上真实渲染出墨迹", dark > 30, f"dark={dark}")
    d2.close()

    # ================================================================== #
    print("\n[3. 旋转页 + 裁剪页：坐标对位、页面属性不变]")
    # ================================================================== #
    rc_path = os.path.join(TMP, "rot_crop.pdf")
    d = fitz.open()
    pg = d.new_page(width=400, height=300)
    pg.insert_text((50, 80), "Rot Crop Block", fontsize=14)
    pg.insert_text((50, 120), "Second", fontsize=14)
    pg.set_rotation(90)
    pg.set_cropbox(fitz.Rect(30, 40, 350, 260))
    d.save(rc_path)
    d.close()
    d = fitz.open(rc_path)
    bi = find_block(d, 0, "Rot Crop Block")
    info = pdfcore.text_block_info(d, 0, bi)
    old_origin = info.lines[0]["origin"]
    check("旋转+裁剪页：raw 坐标相对 CropBox 左上角",
          abs(old_origin[0] - 20.0) < 0.05 and abs(old_origin[1] - 40.0) < 0.05,
          str(old_origin))
    cok, cmsg = pdfcore.replace_text_block(d, 0, bi, "Rot NEW", expected_text="Rot Crop Block")
    new_origin = raw_block_style(d, 0, "Rot NEW")["origin"]
    check("旋转+裁剪页：替换成功且落回原位置",
          cok and abs(new_origin[0] - old_origin[0]) < 0.1
          and abs(new_origin[1] - old_origin[1]) < 0.1,
          f"{old_origin} -> {new_origin}")
    check("旋转+裁剪页：/Rotate 与 CropBox 原样恢复",
          int(d[0].rotation) == 90
          and abs(d[0].cropbox.x0 - 30) < 0.05 and abs(d[0].cropbox.y0 - 40) < 0.05
          and abs(d[0].cropbox.x1 - 350) < 0.05 and abs(d[0].cropbox.y1 - 260) < 0.05,
          f"rotation={d[0].rotation} cropbox={d[0].cropbox}")
    txts = block_texts(d, 0)
    check("旋转+裁剪页：旧文字消失、其它文字与第二行保留",
          "Rot NEW" in txts and "Rot Crop Block" not in txts and "Second" in txts, str(txts))
    d.close()

    # ================================================================== #
    print("\n[4. 竖排/旋转文字块：明确拒绝，不改动原页]")
    # ================================================================== #
    vdoc = fitz.open()
    vp = vdoc.new_page(width=300, height=300)
    vp.insert_text((80, 60), "Vertical Text", fontsize=12, rotate=90)
    vp.insert_text((40, 220), "Normal Text", fontsize=12)
    raw_v = vp.get_text("rawdict")
    vblock = None
    for i, b in enumerate(raw_v["blocks"]):
        if b.get("type", 0) == 0:
            txt = "".join(c["c"] for l in b["lines"] for s in l["spans"] for c in s["chars"])
            if "Vertical" in txt:
                vblock = i
                break
    try:
        vinfo = pdfcore.text_block_info(vdoc, 0, vblock)
        v_ok = False
    except pdfcore.PdfError as exc:
        v_ok = "横排" in str(exc)
    check("旋转文字块被识别为非横排并拒绝编辑", v_ok)
    before_v = vdoc[0].get_text()
    try:
        pdfcore.replace_text_block(vdoc, 0, vblock, "Changed")
        v_edit_ok = False
    except pdfcore.PdfError:
        v_edit_ok = True
    check("拒绝编辑时文档保持原样", v_edit_ok and vdoc[0].get_text() == before_v)
    vdoc.close()

    # ================================================================== #
    print("\n[5. 界面：右键菜单「编辑」与在位编辑框]")
    # ================================================================== #
    ui_pdf = os.path.join(TMP, "ui_demo.pdf")
    make_demo_pdf(ui_pdf)
    settings = Settings(os.path.join(TMP, "settings.json"))
    apply_palette(app, "dark")
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(200)
    win.open_files([ui_pdf], -1)
    pump(350)
    canvas = win.canvas
    messages: list[str] = []
    canvas.statusMessage.connect(messages.append)
    ref = win.model.pages[0]
    page = canvas.items[ref.uid]
    canvas.ensure_visible(ref.uid)
    pump(120)
    layout = canvas._text_layout_for(ref)
    full_text = "\n".join("".join(c.ch for c in ln.chars) for ln in layout.lines)
    check("测试文档文字层正确",
          full_text == "Hello World\nSecond line here\nThird line unchanged\n中文测试 原文第一行\n第二行 汉字",
          repr(full_text))

    # 空白处右键（没有选区）：菜单有「编辑」但置灰
    blank = canvas.mapFromScene(page.mapToScene(QPointF(360, 300)))
    menu0, actions0 = canvas.build_browse_context_menu(blank)
    labels0 = [a.text() for a in menu0.actions()]
    check("右键菜单新增「编辑」项，位于「复制」之后",
          "编辑" in labels0 and labels0.index("编辑") == labels0.index("复制") + 1, str(labels0))
    check("没有选区时「编辑」置灰并说明原因",
          not actions0["edit"].isEnabled() and "选中" in actions0["edit"].toolTip(),
          actions0["edit"].toolTip())
    check("没有选区时 begin_text_edit 返回 False",
          (not canvas.begin_text_edit()) and not canvas.text_edit_active())

    # 拖选部分文字 "World"（同一文本块的一部分）
    w_idx = char_index(layout, "World")
    drag_text(canvas, page, layout, w_idx, w_idx + 4)
    check("拖选部分文字得到选区 'World'", canvas.selected_text() == "World",
          repr(canvas.selected_text()))
    pos_w = canvas.mapFromScene(page.mapToScene(layout.chars[w_idx + 1].rect.center()))
    menu1, actions1 = canvas.build_browse_context_menu(pos_w)
    check("选中文本块的一部分后右键「编辑」可用", actions1["edit"].isEnabled(),
          actions1["edit"].toolTip())

    canvas._context_choice(actions1["edit"], actions1, pos_w)
    pump(80)
    st = canvas._text_edit
    check("点「编辑」进入在位编辑状态", st is not None and canvas.text_edit_active())
    editor = st["editor"] if st else None
    check("编辑框预填的是整个文本块（不是仅选中部分）",
          editor is not None and editor.toPlainText() == "Hello World",
          repr(editor.toPlainText()) if editor is not None else "no editor")
    check("打开编辑框时自动选中刚才选中的那部分文字",
          editor is not None and editor.textCursor().selectedText() == "World",
          repr(editor.textCursor().selectedText()) if editor is not None else "")
    check("编辑框浮在页面视口上、位置贴着原文本块",
          editor is not None and editor.parent() is canvas.viewport() and editor.isVisible()
          and abs(editor.x() - canvas.mapFromScene(page.mapToScene(layout.chars[0].rect.topLeft())).x()) < 90
          and abs(editor.y() - canvas.mapFromScene(page.mapToScene(layout.chars[0].rect.topLeft())).y()) < 90
          and editor.width() >= 160 and editor.height() >= 24,
          f"geom={editor.geometry().getRect() if editor is not None else None}")

    # 修改内容 → Ctrl+Enter 应用
    editor.setPlainText("Hello Brave New World")
    send_key(editor, Qt.Key_Return, Qt.ControlModifier)
    pump(200)
    doc = win.model.docs[ref.doc_id].doc
    after = doc[ref.page_no].get_text()
    check("Ctrl+Enter 应用：PDF 文字已替换、旧文字消失",
          "Hello Brave New World" in after and "Hello World" not in after, say_doc(doc))
    check("应用后其它文本块保持原样",
          "Second line here" in after and "Third line unchanged" in after
          and "中文测试 原文第一行" in after, say_doc(doc))
    check("应用后编辑框关闭、选区清空",
          not canvas.text_edit_active() and canvas.text_selection_range() is None)
    check("应用后状态栏给出反馈", any("已更新文本块" in m for m in messages), str(messages[-3:]))
    check("记入一步撤销（标签「编辑文字」）",
          len(win.model._undo) >= 1 and win.model._undo[-1][4] == "编辑文字",
          str(win.model._undo[-1][:5]) if win.model._undo else "empty")

    # 撤销 / 重做
    win.undo()
    pump(200)
    ref = win.model.pages[0]
    doc = win.model.docs[ref.doc_id].doc
    undo_text = doc[ref.page_no].get_text()
    check("Ctrl+Z 整步撤销回编辑前文字",
          "Hello World" in undo_text and "Brave New World" not in undo_text, say_doc(doc))
    win.redo()
    pump(200)
    ref = win.model.pages[0]
    doc = win.model.docs[ref.doc_id].doc
    redo_text = doc[ref.page_no].get_text()
    check("重做又回到编辑后的文字",
          "Hello Brave New World" in redo_text and "Hello World" not in redo_text, say_doc(doc))

    # 重新获取页面布局
    page = canvas.items[ref.uid]
    layout = canvas._text_layout_for(ref)
    n_undo_before = len(win.model._undo)

    # Esc 取消
    w_idx = char_index(layout, "World")
    canvas._clear_text_selection()
    canvas._text_sel = {"uid": ref.uid, "anchor": w_idx, "head": w_idx + 4,
                        "dragging": False, "active": True, "press": QPoint()}
    check("设置选区后 begin_text_edit 打开编辑框", canvas.begin_text_edit())
    ed = canvas._text_edit["editor"]
    ed.setPlainText("SHOULD NOT APPLY")
    send_key(ed, Qt.Key_Escape)
    pump(80)
    doc = win.model.docs[ref.doc_id].doc
    check("Esc 取消：编辑框关闭、PDF 文字不变",
          not canvas.text_edit_active() and "Hello Brave New World" in doc[ref.page_no].get_text()
          and "SHOULD NOT APPLY" not in doc[ref.page_no].get_text())
    check("Esc 取消不产生撤销项", len(win.model._undo) == n_undo_before)

    # 失焦时内容被清成空白 → 视为取消（不误删整块）
    canvas.begin_text_edit()
    ed = canvas._text_edit["editor"]
    ed.setPlainText("   ")
    canvas._commit_text_edit(ed, cancel_if_empty=True)
    pump(80)
    doc = win.model.docs[ref.doc_id].doc
    check("失焦时空白内容按取消处理（不误删整块文字）",
          not canvas.text_edit_active()
          and "Hello Brave New World" in doc[ref.page_no].get_text()
          and any("文本为空" in m for m in messages[-3:]), str(messages[-2:]))

    # 失焦/点击别处时有改动 → 应用
    if not canvas.has_text_selection():
        canvas._text_sel = {"uid": ref.uid, "anchor": w_idx, "head": w_idx + 4,
                            "dragging": False, "active": True, "press": QPoint()}
    canvas.begin_text_edit()
    ed = canvas._text_edit["editor"]
    ed.setPlainText("Click Away Applied")
    blank_view = canvas.mapFromScene(page.mapToScene(QPointF(380, 310)))
    press_ev = QMouseEvent(QEvent.MouseButtonPress, QPointF(blank_view),
                           QPointF(canvas.viewport().mapToGlobal(blank_view)),
                           Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    canvas.mousePressEvent(press_ev)
    pump(150)
    doc = win.model.docs[ref.doc_id].doc
    check("点击编辑框以外的地方：先应用本次编辑，不再误选/拖动",
          not canvas.text_edit_active()
          and "Click Away Applied" in doc[ref.page_no].get_text()
          and "Hello Brave New World" not in doc[ref.page_no].get_text(), say_doc(doc))
    win.undo()
    pump(200)
    ref = win.model.pages[0]
    page = canvas.items[ref.uid]
    layout = canvas._text_layout_for(ref)

    # 清空全部文字 → Ctrl+Enter：删除整块
    n_undo_before = len(win.model._undo)
    w_idx = char_index(layout, "World")
    canvas._clear_text_selection()
    canvas._text_sel = {"uid": ref.uid, "anchor": w_idx, "head": w_idx + 4,
                        "dragging": False, "active": True, "press": QPoint()}
    canvas.begin_text_edit()
    ed = canvas._text_edit["editor"]
    ed.setPlainText("")
    send_key(ed, Qt.Key_Return, Qt.ControlModifier)
    pump(200)
    doc = win.model.docs[ref.doc_id].doc
    after_del = doc[ref.page_no].get_text()
    check("清空内容后 Ctrl+Enter：整块文字被删除、其它块保留",
          "Hello Brave New World" not in after_del and "Second line here" in after_del
          and "Third line unchanged" in after_del,
          say_doc(doc))
    check("删除整块后有提示「已删除该文本块」",
          any("已删除该文本块" in m for m in messages[-3:]), str(messages[-2:]))
    check("删除整块记入一步撤销", len(win.model._undo) == n_undo_before + 1)
    win.undo()
    pump(200)
    ref = win.model.pages[0]
    page = canvas.items[ref.uid]
    layout = canvas._text_layout_for(ref)

    # ================================================================== #
    print("\n[6. 跨块选区 / 未应用标注 / 未应用签名 / Alt 框选 的边界]")
    # ================================================================== #
    # 跨两个文本块的拖选：不可编辑
    i0 = char_index(layout, "Hello")
    i1 = char_index(layout, "Second")
    canvas._clear_text_selection()
    canvas._text_sel = {"uid": ref.uid, "anchor": i0, "head": i1,
                        "dragging": False, "active": True, "press": QPoint()}
    pos_mid = canvas.mapFromScene(page.mapToScene(layout.chars[i0].rect.center()))
    menux, actionsx = canvas.build_browse_context_menu(pos_mid)
    check("跨文本块的选区：「编辑」置灰并提示须在同一文本块内",
          not actionsx["edit"].isEnabled() and "同一个文本块" in actionsx["edit"].toolTip(),
          actionsx["edit"].toolTip())
    messages.clear()
    check("跨文本块 begin_text_edit 被拒绝并提示",
          (not canvas.begin_text_edit()) and not canvas.text_edit_active()
          and any("同一个文本块" in m for m in messages), str(messages))

    # 未应用标注 / 签名时置灰（工具不穿插）
    canvas._text_sel = {"uid": ref.uid, "anchor": w_idx, "head": w_idx + 4,
                        "dragging": False, "active": True, "press": QPoint()}
    canvas.annotations[ref.uid] = ["dummy"]
    menus, actions_s = canvas.build_browse_context_menu(pos_mid)
    check("有未应用标注时「编辑」置灰并提示",
          not actions_s["edit"].isEnabled() and "标注" in actions_s["edit"].toolTip(),
          actions_s["edit"].toolTip())
    messages.clear()
    check("有未应用标注时 begin_text_edit 被拒绝",
          (not canvas.begin_text_edit()) and any("标注" in m for m in messages))
    canvas.annotations.pop(ref.uid, None)
    canvas.signatures[ref.uid] = ["dummy"]
    menusg, actions_g = canvas.build_browse_context_menu(pos_mid)
    check("有未应用签名时「编辑」置灰并提示",
          not actions_g["edit"].isEnabled() and "签名" in actions_g["edit"].toolTip(),
          actions_g["edit"].toolTip())
    canvas.signatures.pop(ref.uid, None)

    # Alt 框选：只框选同一个文本块内一部分 → 可编辑；框到多个块 → 不可编辑
    canvas._clear_text_selection()
    canvas._text_objects = {ref.uid: [(w_idx, w_idx + 4)]}
    check("Alt 框选落在单个文本块内：允许编辑",
          canvas._text_edit_block_selection() is not None
          and canvas.begin_text_edit() and canvas.text_edit_active())
    if canvas.text_edit_active():
        canvas._cancel_text_edit()
    canvas._clear_text_selection()
    canvas._text_objects = {ref.uid: [(i0, i0 + 4), (i1, i1 + 5)]}
    menua, actions_a = canvas.build_browse_context_menu(pos_mid)
    check("Alt 框选跨多个文本块：不可编辑",
          not actions_a["edit"].isEnabled() and "同一个文本块" in actions_a["edit"].toolTip(),
          actions_a["edit"].toolTip())
    canvas._clear_text_selection()

    # ================================================================== #
    print("\n[7. 中文文本块界面编辑 + 导出保存]")
    # ================================================================== #
    cjk_idx = char_index(layout, "原文第一行")
    canvas._text_sel = {"uid": ref.uid, "anchor": cjk_idx, "head": cjk_idx + 4,
                        "dragging": False, "active": True, "press": QPoint()}
    pos_c = canvas.mapFromScene(page.mapToScene(layout.chars[cjk_idx].rect.center()))
    menuc, actions_c = canvas.build_browse_context_menu(pos_c)
    check("中文文本块选中部分文字后「编辑」可用", actions_c["edit"].isEnabled())
    canvas._context_choice(actions_c["edit"], actions_c, pos_c)
    stc = canvas._text_edit
    check("中文文本块编辑框预填整块中文",
          stc is not None and stc["editor"].toPlainText() == "中文测试 原文第一行",
          repr(stc["editor"].toPlainText()) if stc else "")
    edc = stc["editor"]
    check("中文选区在编辑框里被预选中",
          edc.textCursor().selectedText() == "原文第一行",
          repr(edc.textCursor().selectedText()))
    edc.setPlainText("中文测试 界面改后的新内容 ABC")
    send_key(edc, Qt.Key_Return, Qt.ControlModifier)
    pump(250)
    doc = win.model.docs[ref.doc_id].doc
    after_cjk = doc[ref.page_no].get_text()
    check("界面修改中文文本块成功",
          "界面改后的新内容" in after_cjk and "原文第一行" not in after_cjk
          and "第二行 汉字" in after_cjk, say_doc(doc))
    out_pdf = os.path.join(TMP, "ui_export.pdf")
    written, problems = pdfcore.export_pages(win.model.export_items(), out_pdf, pdfcore.SaveOptions())
    check("修改后导出 PDF 成功", written == 1 and not problems, f"written={written} problems={problems}")
    if os.path.isfile(out_pdf):
        red = fitz.open(out_pdf)
        rt = red[0].get_text()
        check("导出的 PDF 里仍是修改后的中文文字、旧文字已不存在",
              "界面改后的新内容" in rt and "原文第一行" not in rt and "第二行 汉字" in rt,
              repr(rt))
        red.close()

    # 保存入口会先提交正在编辑的文本块
    if not canvas.has_text_selection():
        layout = canvas._text_layout_for(win.model.pages[0])
    ref = win.model.pages[0]
    page = canvas.items[ref.uid]
    layout = canvas._text_layout_for(ref)
    hello_idx = char_index(layout, "Brave")
    canvas._clear_text_selection()
    canvas._text_sel = {"uid": ref.uid, "anchor": hello_idx, "head": hello_idx + 4,
                        "dragging": False, "active": True, "press": QPoint()}
    canvas.begin_text_edit()
    e2 = canvas._text_edit["editor"]
    e2.setPlainText("Hello Saved Before Export")
    canvas.commit_text_edit_if_any()
    pump(150)
    doc = win.model.docs[ref.doc_id].doc
    check("commit_text_edit_if_any（保存前入口）会先应用编辑",
          not canvas.text_edit_active()
          and "Hello Saved Before Export" in doc[ref.page_no].get_text()
          and "Brave New World" not in doc[ref.page_no].get_text(), say_doc(doc))

    # ================================================================== #
    print("\n[8. 版本号与程序描述同步]")
    # ================================================================== #
    check("版本号升至 8.0.0", __version__ == "8.0.0", __version__)
    readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
    build_src = open(os.path.join(ROOT, "build.py"), encoding="utf-8").read()
    mw_src = open(os.path.join(ROOT, "src", "pdfmodify", "mainwindow.py"), encoding="utf-8").read()
    check("README 删除「不编辑页面里已有的正文文字」旧描述",
          "不编辑页面里已有的正文文字" not in readme)
    check("README 写明 V8 文本块在位编辑（标题 / 功能 / 更新 / 右键编辑 / 快捷键）",
          "文本块在位编辑" in readme and "## V8 更新" in readme
          and "右键" in readme and "Ctrl+Enter" in readme
          and "PDFModify-8.0.0-win64.zip" in readme and "PDFModify_V8.0.0" in readme)
    check("build.py 使用说明同步写加入文本块在位编辑",
          "文本块在位编辑" in build_src and "V8" in build_src and "右键" in build_src)
    check("关于对话框简介写加入文本块在位编辑",
          "文本块在位编辑" in mw_src)

    win.close()
    print("\n" + "=" * 60)
    print(f"V8.0 文本块在位编辑自检：{len(PASS)} 项通过，{len(FAIL)} 项失败")
    if FAIL:
        for name in FAIL:
            print("  失败：", name)
    print("临时目录：", TMP)
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
