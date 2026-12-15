"""界面自检（离屏渲染 + 截图）：缩放、勾选、拖放落点、标密框、拼版/保存对话框。

运行：.venv\\Scripts\\python.exe tests\\selftest_ui.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

import fitz

from pdfmodify import pdfcore
from pdfmodify.dialogs import NupDialog, SaveDialog
from pdfmodify.mainwindow import MainWindow
from pdfmodify.settings import Settings
from pdfmodify.templates import load_templates
from pdfmodify.theme import apply_palette

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
SHOTS = os.path.join(HERE, "shots")
TMP = tempfile.mkdtemp(prefix="pdfmodify_ui_")

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 60) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def shot(widget, name: str) -> None:
    os.makedirs(SHOTS, exist_ok=True)
    widget.grab().save(os.path.join(SHOTS, name))
    print(f"    截图 -> {name}")


def mouse(view, kind: str, pos: QPoint, button=Qt.LeftButton,
          buttons=Qt.LeftButton, mods=Qt.NoModifier) -> None:
    types = {"press": QEvent.MouseButtonPress, "move": QEvent.MouseMove,
             "release": QEvent.MouseButtonRelease}
    event = QMouseEvent(types[kind], QPointF(pos), QPointF(view.viewport().mapToGlobal(pos)),
                        button, buttons, mods)
    if kind == "press":
        view.mousePressEvent(event)
    elif kind == "move":
        view.mouseMoveEvent(event)
    else:
        view.mouseReleaseEvent(event)


def checkbox_center(canvas, uid: str) -> QPoint:
    rect = canvas.mapFromScene(canvas.items[uid].sceneBoundingRect()).boundingRect()
    return canvas._checkbox_rect_for(rect).center()


def page_center(canvas, uid: str) -> QPoint:
    r = canvas.mapFromScene(canvas.items[uid].sceneBoundingRect()).boundingRect()
    return r.center()


def gap_view_pos(canvas, index: int) -> QPoint:
    """第 index 页左侧的落点（view 坐标）。"""
    gap = max(12.0, 10.0 / canvas.zoom)
    pages = canvas.model.pages
    if index >= len(pages):
        r = canvas.items[pages[-1].uid].sceneBoundingRect()
        scene = QPointF(r.right() + gap / 2.0, r.center().y())
    else:
        r = canvas.items[pages[index].uid].sceneBoundingRect()
        scene = QPointF(r.left() - gap / 2.0, r.center().y())
    return canvas.mapFromScene(scene)


def main() -> None:
    app = QApplication(sys.argv)
    settings = Settings(os.path.join(TMP, "settings.json"))
    apply_palette(app, "dark")

    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(200)

    print("\n[导入]")
    files = [os.path.join(SAMPLES, n) for n in ("sample_A.pdf", "sample_B.pdf",
                                                "sample_C_scan.pdf")]
    t0 = time.perf_counter()
    win.open_files(files, -1)
    pump(300)
    elapsed = time.perf_counter() - t0
    check("导入 3 个文件共 8 页", len(win.model.pages) == 8, str(len(win.model.pages)))
    check("导入耗时 < 3s", elapsed < 3.0, f"{elapsed:.2f}s")
    check("首屏自动适合整页", 0.3 < win.canvas.zoom < 1.6, f"zoom={win.canvas.zoom:.2f}")
    check("导入后默认选中第 1 页", len(win.canvas.selection) == 1)
    shot(win, "01_initial_single_page.png")

    print("\n[缩小到多页 + 勾选框]")
    win.canvas.set_zoom(0.32)
    pump(250)
    check("缩小后每屏多于一页", win.canvas.visible_count() > 1,
          f"visible={win.canvas.visible_count()}")
    check("勾选框可见", win.canvas._show_checkboxes())
    first, second = win.model.pages[0], win.model.pages[1]
    check("勾选框命中测试有效",
          win.canvas._checkbox_at(checkbox_center(win.canvas, first.uid)) == first.uid)

    print("\n[勾选]")
    win.canvas.clear_selection()
    pump(30)
    mouse(win.canvas, "press", checkbox_center(win.canvas, first.uid))
    pump(40)
    check("点第 1 页勾选框 → 选中", win.canvas.selection == {first.uid},
          str(len(win.canvas.selection)))
    mouse(win.canvas, "press", checkbox_center(win.canvas, first.uid))
    pump(40)
    check("再点一次 → 取消", not win.canvas.selection)
    mouse(win.canvas, "press", checkbox_center(win.canvas, first.uid))
    mouse(win.canvas, "press", checkbox_center(win.canvas, second.uid), mods=Qt.ControlModifier)
    pump(40)
    check("Ctrl 点第 2 页 → 加选到 2 页", len(win.canvas.selection) == 2,
          str(len(win.canvas.selection)))
    shot(win, "02_multipage_checkboxes.png")

    print("\n[拖放排序 + 灰色竖线]")
    drop_index = 4
    target = gap_view_pos(win.canvas, drop_index)
    press = page_center(win.canvas, first.uid)
    mouse(win.canvas, "press", press)
    mouse(win.canvas, "move", press + QPoint(20, 6))
    mouse(win.canvas, "move", target)
    pump(50)
    check("拖动时出现落点竖线", win.canvas._indicator is not None)
    calc = win.canvas.drop_index_at(win.canvas.mapToScene(target))
    check("落点索引计算正确", calc == drop_index, f"{calc} vs {drop_index}")
    if win.canvas._indicator is not None:
        r = win.canvas._indicator.rect()
        gap_scene = win.canvas.mapToScene(target).x()
        check("竖线位置在页间间隙", abs(r.center().x() - gap_scene) < 6,
              f"{r.center().x():.1f} vs {gap_scene:.1f}")
    shot(win, "03_drag_indicator.png")

    mouse(win.canvas, "release", target)
    pump(150)
    check("释放后竖线消失", win.canvas._indicator is None)
    order = [p.uid for p in win.model.pages]
    check("两页一起移动到目标位置",
          order[2] == first.uid and order[3] == second.uid,
          f"index of first={order.index(first.uid)}, second={order.index(second.uid)}")
    shot(win, "04_after_drop.png")
    win.act_undo.trigger()
    pump(150)
    check("撤销后回到原顺序", [p.uid for p in win.model.pages][0] == first.uid)

    print("\n[旋转]")
    win.canvas.select([win.model.pages[0].uid])
    before = win.model.display_size(win.model.pages[0])
    win.act_rot_right.trigger()
    pump(150)
    after = win.model.display_size(win.model.pages[0])
    check("右转 90 后显示尺寸交换",
          abs(after[0] - before[1]) < 0.5 and abs(after[1] - before[0]) < 0.5,
          f"{before} -> {after}")
    item = win.canvas.items[win.model.pages[0].uid]
    check("图元尺寸同步更新", abs(item.display_width() - after[0]) < 0.5)
    check("旋转后图元仍抓着最新引用", item.ref is win.model.pages[0])
    check("旋转后这一页仍有位图（不会闪成空页）", item._pm is not None)
    shot(win, "05_rotated.png")
    win.act_rot_left.trigger()
    pump(100)
    check("左转还原", win.model.pages[0].rotate == 0)

    print("\n[重新渲染 F5]")
    item = win.canvas.items[win.model.pages[0].uid]
    win.canvas.cache.drop_page(item.ref.doc_id, item.ref.page_no)
    item.reset_pixmap()
    check("清掉位图后是空的", item._pm is None)
    win.act_refresh.trigger()
    pump(400)
    check("F5 之后位图回来了", item._pm is not None and item.pm_error() == "",
          f"pm={'有' if item._pm else '无'} err={item.pm_error()}")

    print("\n[标密模式]")
    page_ref = win.model.pages[0]
    win.canvas.select([page_ref.uid])
    # 先把视野摆好（模拟用户已经放大到要看的位置），再看进入标密会不会跳
    win.canvas.set_zoom(0.9)
    win.canvas.center_on_ref(page_ref.uid)
    pump(150)
    zoom_before = win.canvas.zoom
    win._set_redact_mode(True)
    pump(250)
    item = win.canvas.items[page_ref.uid]
    # 进入标密不再强行缩放到整页：保持当前缩放和滚动位置
    check("进入标密保持当前缩放", abs(win.canvas.zoom - zoom_before) < 1e-6,
          f"zoom={win.canvas.zoom:.3f} before={zoom_before:.3f}")
    check("标密条已显示", win.redact_bar.isVisible())
    check("工具栏标密按钮为按下态", win.act_redact.isChecked())

    item_rect = win.canvas.mapFromScene(item.sceneBoundingRect()).boundingRect()
    p1 = QPoint(int(item_rect.left() + item_rect.width() * 0.12),
                int(item_rect.top() + item_rect.height() * 0.13))
    p2 = QPoint(int(item_rect.left() + item_rect.width() * 0.62),
                int(item_rect.top() + item_rect.height() * 0.19))
    mouse(win.canvas, "press", p1)
    mouse(win.canvas, "move", QPoint((p1.x() + p2.x()) // 2, (p1.y() + p2.y()) // 2))
    mouse(win.canvas, "move", p2)
    mouse(win.canvas, "release", p2)
    pump(120)
    check("框选后计数为 1", win.canvas.mark_count() == 1, str(win.canvas.mark_count()))
    check("标密条标签更新", "1" in win.mark_label.text(), win.mark_label.text())
    shot(win, "06_redact_box.png")

    p3 = QPoint(int(item_rect.left() + item_rect.width() * 0.15),
                int(item_rect.top() + item_rect.height() * 0.30))
    p4 = QPoint(int(item_rect.left() + item_rect.width() * 0.55),
                int(item_rect.top() + item_rect.height() * 0.36))
    mouse(win.canvas, "press", p3)
    mouse(win.canvas, "move", p4)
    mouse(win.canvas, "release", p4)
    pump(80)
    check("两次框选计数为 2", win.canvas.mark_count() == 2, str(win.canvas.mark_count()))

    box_item = win.canvas.selected_box
    check("新框处于选中态（可拖边角）", box_item is not None)
    if box_item is not None:
        r0 = box_item.rect_pt()
        center_view = win.canvas.mapFromScene(box_item.mapToScene(r0.center()))
        mouse(win.canvas, "press", center_view)
        mouse(win.canvas, "move", center_view + QPoint(0, 18))
        mouse(win.canvas, "release", center_view + QPoint(0, 18))
        pump(60)
        r1 = box_item.rect_pt()
        check("框可以拖动位置", r1.top() > r0.top() + 5, f"{r0.top():.1f} -> {r1.top():.1f}")

        br = win.canvas.mapFromScene(box_item.mapToScene(r1.bottomRight()))
        mouse(win.canvas, "press", br)
        mouse(win.canvas, "move", br + QPoint(-40, 25))
        mouse(win.canvas, "release", br + QPoint(-40, 25))
        pump(60)
        r2 = box_item.rect_pt()
        check("拖右下角可缩放", r2.width() < r1.width() - 5 and r2.height() > r1.height() + 5,
              f"{r1.width():.0f}x{r1.height():.0f} -> {r2.width():.0f}x{r2.height():.0f}")
        shot(win, "07_redact_two_boxes.png")

        win.canvas.delete_selected_box()
        pump(60)
        check("Del 删除选中框后剩 1 个", win.canvas.mark_count() == 1,
              str(win.canvas.mark_count()))

    print("\n[应用涂黑]")
    doc = win.model.doc_of(page_ref)
    check("应用前能搜到 MARKER-A-001", bool(doc[page_ref.page_no].search_for("MARKER-A-001")))
    win._apply_marks()
    pump(250)
    doc = win.model.doc_of(page_ref)
    after_hits = doc[page_ref.page_no].search_for("MARKER-A-001")
    check("应用后搜不到（真删除）", not after_hits, str(after_hits))
    check("标密计数归零", win.canvas.mark_count() == 0)
    check("状态栏有结果提示", "涂黑" in win.lbl_hint.text(), win.lbl_hint.text()[:40])
    shot(win, "08_after_apply.png")

    print("\n[撤销涂黑]")
    win.act_undo.trigger()
    pump(300)
    doc = win.model.doc_of(page_ref)
    check("撤销后内容回来", bool(doc[page_ref.page_no].search_for("MARKER-A-001")))
    check("撤销后页数不变", len(win.model.pages) == 8, str(len(win.model.pages)))

    print("\n[Esc 退出标密]")
    win.canvas.keyPressEvent(type("E", (), {"key": lambda self: Qt.Key_Escape,
                                            "accept": lambda self: None,
                                            "ignore": lambda self: None})())
    pump(150)
    check("Esc 回到浏览模式", win.canvas.mode == "browse")
    check("Esc 后标密条隐藏", not win.redact_bar.isVisible())
    check("Esc 后按钮弹起", not win.act_redact.isChecked())
    shot(win, "09_back_to_browse.png")

    print("\n[对话框截图]")
    win.canvas.set_zoom(0.5)
    pump(100)
    dlg = SaveDialog(os.path.join(TMP, "out.pdf"), len(win.model.pages), win)
    dlg.show()
    pump(200)
    shot(dlg, "10_save_dialog.png")
    dlg.close()

    nup = NupDialog(load_templates(), 3, len(win.model.pages), win)
    nup.show()
    pump(200)
    shot(nup, "11_nup_dialog.png")
    nup.close()

    print("\n[拼版替换到画布]")
    uid_before = win.model.pages[0].uid
    win.canvas.select([r.uid for r in win.model.pages[:4]])
    items = win.model.export_items(win.canvas.selected_refs())
    tpl = next(t for t in load_templates() if t.id == "invoice_2x2")
    sheet_doc, sheets = pdfcore.build_nup_document(tpl, items)
    refs = win.model.add_generated_document(sheet_doc, "拼版")
    with win.model.edit("拼版"):
        win.model.replace_refs([r.uid for r in win.canvas.selected_refs()], refs)
    win.canvas.clear_selection()
    win.canvas.select([refs[0].uid])
    pump(250)
    check("4 页拼成 1 张", sheets == 1, str(sheets))
    check("总页数变成 5", len(win.model.pages) == 5, str(len(win.model.pages)))
    check("第 1 页换成拼版页", win.model.pages[0].uid != uid_before)
    win.canvas.fit_height()
    pump(250)
    shot(win, "12_nup_on_canvas.png")

    print("\n[放大后的局部高清层]")
    win.canvas.selection = {win.model.pages[0].uid}
    win.canvas.set_zoom(6.0)
    pump(250)
    first_uid = win.model.pages[0].uid
    first = win.canvas.items[first_uid]
    check("放大 6 倍时整页位图已不够密",
          first._pm is not None and first._pm.width() < first.display_width() * 6.0,
          f"base {first._pm.width() if first._pm else 0}px")
    pump(900)
    check("高清块已生成", first.detail_rect() is not None,
          f"{first.detail_rect().width():.0f}×{first.detail_rect().height():.0f}pt"
          if first.detail_rect() else "无")
    check("高清块密度跟上缩放", first.detail_ppp() >= 6.0 * 0.95, f"{first.detail_ppp():.2f} px/pt")
    win.canvas.set_zoom(0.4)
    pump(500)
    check("缩小后高清块被释放（不白占内存）", first.detail_rect() is None)

    print("\n[保存加密]")
    out = os.path.join(TMP, "final.pdf")
    opts = pdfcore.SaveOptions(user_pw="open123", owner_pw="edit123", forbid_modify=True)
    written, problems = pdfcore.export_pages(win.model.export_items(), out, opts)
    check("导出 5 页无问题", written == 5 and not problems, f"{written} {problems}")
    enc = fitz.open(out)
    check("导出文件需要打开密钥", bool(enc.needs_pass))
    check("打开密钥可用", enc.authenticate("open123") == 2, str(enc.authenticate("open123")))
    enc.close()

    print("\n[性能：200 页]")
    win.model.close_all()
    win.model.docs.clear()
    big = os.path.join(TMP, "big.pdf")
    src = fitz.open()
    for i in range(200):
        page = src.new_page(width=595, height=842)
        page.insert_text((60, 100), f"Page {i + 1}", fontsize=24)
        page.insert_text((60, 140), "quick brown fox " * 6, fontsize=11)
    src.save(big)
    src.close()
    win.canvas.cache.clear()
    t0 = time.perf_counter()
    win.open_files([big], -1)
    pump(60)
    t_open = time.perf_counter() - t0
    check("200 页导入 < 2.5s", t_open < 2.5, f"{t_open:.2f}s")

    t0 = time.perf_counter()
    win.canvas.set_zoom(0.12)
    pump(40)
    t_zoom = time.perf_counter() - t0
    check("缩放到全览 < 0.6s", t_zoom < 0.6, f"{t_zoom:.2f}s")
    pump(400)
    shot(win, "13_200pages_overview.png")
    print("    缓存：", win.canvas.cache.stats())

    t0 = time.perf_counter()
    for _ in range(20):
        win.canvas.verticalScrollBar().setValue(
            win.canvas.verticalScrollBar().value() + 60)
        QApplication.processEvents()
    t_scroll = (time.perf_counter() - t0) / 20 * 1000
    check("滚动 20 次平均 < 80ms/次", t_scroll < 80, f"{t_scroll:.1f}ms")

    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项；临时目录：{TMP}")
    if FAIL:
        for name in FAIL:
            print("  失败：", name)
    win.close()
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
