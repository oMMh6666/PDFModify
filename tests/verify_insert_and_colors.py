"""新需求专项验证：

A. 撤销/重做已从工具栏移除（菜单和快捷键仍然有效）
B. 把文件拖到已打开的文档中间时，页与页之间显示竖线，松手插在竖线位置
   （首页之前、尾页之后也能定位）
C. 多个文档的页面背面按来源染不同颜色，同一文档同一颜色；只有一个文档时不染色

运行：.venv\\Scripts\\python.exe tests\\verify_insert_and_colors.py
"""

from __future__ import annotations

import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QPoint, QPointF, QUrl
from PySide6.QtGui import QDragLeaveEvent
from PySide6.QtWidgets import QApplication, QToolBar

from pdfmodify.mainwindow import MainWindow
from pdfmodify.settings import Settings
from pdfmodify.theme import apply_palette, doc_color

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
SHOTS = os.path.join(HERE, "shots")
TMP = os.path.join(HERE, "tmp_insert")
os.makedirs(SHOTS, exist_ok=True)
os.makedirs(TMP, exist_ok=True)

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def page_center(canvas, uid: str) -> QPoint:
    return canvas.mapFromScene(canvas.items[uid].sceneBoundingRect()).boundingRect().center()


def gap_pos(canvas, index: int) -> QPoint:
    """第 index 页左侧那条缝在视口里的位置。"""
    gap = max(12.0, 10.0 / canvas.zoom)
    pages = canvas.model.pages
    if index >= len(pages):
        rect = canvas.items[pages[-1].uid].sceneBoundingRect()
        scene = QPointF(rect.right() + gap / 2.0, rect.center().y())
    else:
        rect = canvas.items[pages[index].uid].sceneBoundingRect()
        scene = QPointF(rect.left() - gap / 2.0, rect.center().y())
    return canvas.mapFromScene(scene)


class _FakeMime:
    """只实现画布真正用到的那两个方法（PySide 里没法可靠地手工造 QMimeData 事件）。"""

    def __init__(self, paths: list[str]) -> None:
        self._paths = list(paths)

    def hasUrls(self) -> bool:  # noqa: N802
        return True

    def urls(self):
        return [QUrl.fromLocalFile(p) for p in self._paths]


class _FakeDragEvent:
    def __init__(self, pos: QPoint, paths: list[str]) -> None:
        self._mime = _FakeMime(paths)
        self._pos = QPointF(pos)

    def mimeData(self):  # noqa: N802
        return self._mime

    def position(self):
        return self._pos

    def acceptProposedAction(self) -> None:  # noqa: N802
        pass


def drag_events(canvas, pos: QPoint, paths: list[str]):
    return (_FakeDragEvent(pos, paths), _FakeDragEvent(pos, paths),
            _FakeDragEvent(pos, paths))


def main() -> int:
    app = QApplication(sys.argv)
    settings = Settings(os.path.join(TMP, "settings.json"))
    apply_palette(app, "dark")
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(200)

    print("\n[A. 工具栏不再放撤销/重做]")
    toolbar = win.findChild(QToolBar)
    check("撤销不在工具栏", toolbar.widgetForAction(win.act_undo) is None)
    check("重做不在工具栏", toolbar.widgetForAction(win.act_redo) is None)
    check("撤销动作仍在（菜单/快捷键可用）", win.act_undo.shortcut().toString() == "Ctrl+Z",
          win.act_undo.shortcut().toString())

    print("\n[B. 拖文件到已有文档中间]")
    sample_a = os.path.join(SAMPLES, "sample_A.pdf")
    sample_b = os.path.join(SAMPLES, "sample_B.pdf")
    sample_c = os.path.join(SAMPLES, "sample_C_scan.pdf")
    win.open_files([sample_a], -1)
    pump(400)
    total_a = len(win.model.pages)
    check("先打开 1 个文档", total_a > 2, f"{total_a} 页")

    canvas = win.canvas
    canvas.set_zoom(0.35)          # 缩到能看见多页
    pump(300)

    # 悬停在第 2 页之前的缝上
    pos = gap_pos(canvas, 1)
    enter, move, _drop = drag_events(canvas, pos, [sample_b])
    canvas.dragEnterEvent(enter)
    canvas.dragMoveEvent(move)
    pump(60)
    check("拖动文件时出现竖线", canvas._indicator is not None and canvas._indicator.isVisible())
    check("竖线落在第 2 页之前", canvas._drop_index == 1, str(canvas._drop_index))
    if canvas._indicator is not None:
        line_x = canvas._indicator.rect().center().x()
        gap = max(12.0, 10.0 / canvas.zoom)
        page2_left = canvas.items[win.model.pages[1].uid].sceneBoundingRect().left()
        check("竖线位置就在两页之间", abs(line_x - (page2_left - gap / 2.0)) < 2.0,
              f"线 {line_x:.1f} vs 缝 {page2_left - gap / 2.0:.1f}")
    win.grab().save(os.path.join(SHOTS, "insert_hover_indicator.png"))

    # 真的 drop 到这里
    before_uids = [r.uid for r in win.model.pages]
    enter2, _m2, drop = drag_events(canvas, pos, [sample_b])
    canvas.dragEnterEvent(enter2)
    canvas.dropEvent(drop)
    pump(500)
    after_uids = [r.uid for r in win.model.pages]
    inserted = [u for u in after_uids if u not in set(before_uids)]
    check("拖入的页插到了第 2 位", len(inserted) == 2 and after_uids.index(inserted[0]) == 1,
          f"插入 {len(inserted)} 页，起始位置 {after_uids.index(inserted[0]) if inserted else -1}")
    check("插入后竖线已清除", canvas._indicator is None)
    check("插入后新页被选中", set(inserted).issubset(canvas.selection), str(len(canvas.selection)))

    print("\n[B2. 首页之前 / 尾页之后]")
    canvas.fit_page()
    pump(200)
    pos_front = gap_pos(canvas, 0)
    enter3, _m3, _d3 = drag_events(canvas, pos_front, [sample_c])
    canvas.dragEnterEvent(enter3)
    pump(60)
    check("首页之前也能定位", canvas._drop_index == 0, str(canvas._drop_index))
    win.grab().save(os.path.join(SHOTS, "insert_before_first.png"))

    pos_end = gap_pos(canvas, len(win.model.pages))
    enter4, _m4, _d4 = drag_events(canvas, pos_end, [sample_c])
    canvas.dragEnterEvent(enter4)
    pump(60)
    check("尾页之后也能定位", canvas._drop_index == len(win.model.pages), str(canvas._drop_index))

    canvas.dragLeaveEvent(QDragLeaveEvent())
    pump(30)
    check("拖走（离开画布）竖线消失", canvas._indicator is None)

    print("\n[C. 多文档来源配色]")
    pump(200)
    doc_ids = []
    for ref in win.model.pages:
        if ref.doc_id not in doc_ids:
            doc_ids.append(ref.doc_id)
    check("现在有 2 个来源文档", len(doc_ids) == 2, str(len(doc_ids)))
    idx_by_doc = {}
    ok_consistent = True
    ok_visible = True
    for ref in win.model.pages:
        item = canvas.items[ref.uid]
        idx = item.source_index()
        if idx < 0:
            ok_visible = False
        if ref.doc_id in idx_by_doc and idx_by_doc[ref.doc_id] != idx:
            ok_consistent = False
        idx_by_doc[ref.doc_id] = idx
    check("每个来源都有颜色", ok_visible)
    check("同一文档的页颜色一致", ok_consistent)
    check("两个文档颜色不同", len(set(idx_by_doc.values())) == 2, str(idx_by_doc))
    check("背板图元已显示", all(canvas.items[r.uid]._back.isVisible() for r in win.model.pages))
    c1 = doc_color(0, True)
    c2 = doc_color(1, True)
    delta = (abs(c1.hue() - c2.hue()) if c1.hue() >= 0 and c2.hue() >= 0 else 0)
    check("两色色相差足够大", min(delta, 360 - delta) >= 30, f"{c1.name()} vs {c2.name()}")

    canvas.set_zoom(0.25)
    pump(400)
    win.grab().save(os.path.join(SHOTS, "source_colors_multi.png"))

    print("\n[C2. 单文档不染色]")
    win.model.close_all()
    win.model.docs.clear()
    win.canvas.cache.clear()
    win.canvas.rebuild()          # close_all 之后页面已经清空
    win.open_files([sample_a], -1)
    pump(400)
    check("只剩一个文档时全部不染色",
          all(win.canvas.items[r.uid].source_index() == -1 for r in win.model.pages))
    check("背板已隐藏",
          all(not win.canvas.items[r.uid]._back.isVisible() for r in win.model.pages))
    win.canvas.set_zoom(0.3)
    pump(300)
    win.grab().save(os.path.join(SHOTS, "source_colors_single.png"))

    win.close()
    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    for name in FAIL:
        print("  FAILED:", name)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())