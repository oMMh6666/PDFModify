"""V2 交互细调自检：关闭文档、打开=替换、勾选框在页外、标密保持视图。

运行：.venv\\Scripts\\python.exe tests\\verify_v2_ux.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import mainwindow as mw  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
TMP = tempfile.mkdtemp(prefix="pdfmodify_ux_")

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 80) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


class _FakeDialog:
    """替换 QFileDialog，直接返回预设文件名。"""

    files: list[str] = []

    @staticmethod
    def getOpenFileNames(parent, title, start, filt):  # noqa: N802
        return list(_FakeDialog.files), ""


def main() -> int:
    app = QApplication(sys.argv)
    settings = Settings(os.path.join(TMP, "settings.json"))
    apply_palette(app, "dark")
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(200)

    print("\n[1. 菜单打开 = 替换当前文档]")
    a = os.path.join(SAMPLES, "sample_A.pdf")
    b = os.path.join(SAMPLES, "sample_B.pdf")
    win.open_files([a, b], -1)
    pump(200)
    first_docs = len(win.model.docs)
    first_pages = len(win.model.pages)
    check("先拖入两个文件（多文档）", first_docs == 2 and first_pages > 1,
          f"docs={first_docs} pages={first_pages}")

    mw.QFileDialog = _FakeDialog
    _FakeDialog.files = [b]
    win.choose_files()
    pump(250)
    check("菜单打开后只剩新文档", len(win.model.docs) == 1, f"docs={len(win.model.docs)}")
    check("页数等于新文档页数（旧页被替换掉）",
          len(win.model.pages) < first_pages, f"pages={len(win.model.pages)}")
    # 撤销栈里不能再残留旧文档的页（否则撤销会把已关闭文档的页拽回来）
    stale = 0
    for entry in win.model._undo:
        if entry[0] == "pages":
            stale += sum(1 for ref in entry[1] if ref[0] not in win.model.docs)
    check("撤销栈里没有旧文档的页", stale == 0, f"残留 {stale} 条")
    check("替换后不算未保存改动", not win.is_dirty())

    print("\n[2. 拖入仍然追加]")
    win.open_files([a], -1)
    pump(200)
    check("拖入后变成 2 个文档", len(win.model.docs) == 2, f"docs={len(win.model.docs)}")

    print("\n[3. 关闭当前文档]")
    ok = win.close_document(ask=False)
    pump(150)
    check("关闭返回成功", ok)
    check("页面清空", not win.model.pages, f"{len(win.model.pages)}")
    check("画布上不留图元", not win.canvas.items)
    check("文档登记清空", not win.model.docs)
    check("撤销/重做已禁用", not win.model.can_undo() and not win.model.can_redo())
    check("关闭按钮随之禁用", not win.act_close_doc.isEnabled())
    check("状态栏回到未打开", "未打开" in win.lbl_stats.text(), win.lbl_stats.text())

    print("\n[4. 勾选框在页面外]")
    win.open_files([os.path.join(SAMPLES, n) for n in
                    ("sample_A.pdf", "sample_B.pdf", "sample_C_scan.pdf")], -1)
    pump(200)
    win.canvas.set_zoom(0.32)
    win.canvas.verticalScrollBar().setValue(0)
    pump(250)
    check("多页时勾选框可见", win.canvas._show_checkboxes())
    outside_ok, count = True, 0
    for uid, item in win.canvas.items.items():
        r = win.canvas.mapFromScene(item.sceneBoundingRect()).boundingRect()
        box = win.canvas._checkbox_rect_for(r)
        count += 1
        if box.intersects(r):
            outside_ok = False
            print(f"      越界：{uid} box={box} page={r}")
    check("勾选框完全落在页面矩形之外", outside_ok and count > 0, f"检查 {count} 页")
    first = win.model.pages[0]
    r0 = win.canvas.mapFromScene(win.canvas.items[first.uid].sceneBoundingRect()).boundingRect()
    box0 = win.canvas._checkbox_rect_for(r0)
    check("第一行勾选框没被视口顶边裁掉", box0.top() >= 0, f"top={box0.top()}")
    check("勾选框命中测试仍有效",
          win.canvas._checkbox_at(box0.center()) == first.uid)

    # 放大到一屏只装下一页时，勾选框以前会整批消失（判据错用了"屏幕可见页数"）
    for zoom in (1.19, 1.5, 2.0):
        win.canvas.set_zoom(zoom)
        win.canvas.horizontalScrollBar().setValue(0)
        win.canvas.verticalScrollBar().setValue(0)
        pump(250)
        check(f"缩放 {int(zoom * 100)}% 时勾选框仍在",
              win.canvas._show_checkboxes(), f"可见页数={win.canvas.visible_count()}")
        r_now = win.canvas.mapFromScene(
            win.canvas.items[first.uid].sceneBoundingRect()).boundingRect()
        b_now = win.canvas._checkbox_rect_for(r_now)
        check(f"缩放 {int(zoom * 100)}% 时首页勾选框没被裁",
              b_now.top() >= 0 and win.canvas.viewport().rect().contains(b_now),
              f"top={b_now.top()} box={b_now}")

    print("\n[5. 标记密文保持当前视图]")
    win.canvas.set_zoom(0.85)
    win.canvas.center_on_ref(first.uid)
    pump(150)
    zoom0 = win.canvas.zoom
    v0 = win.canvas.verticalScrollBar().value()
    win._set_redact_mode(True)
    pump(200)
    check("缩放没变", abs(win.canvas.zoom - zoom0) < 1e-6,
          f"{win.canvas.zoom:.3f} vs {zoom0:.3f}")
    check("滚动位置基本没变（最多对齐偏差 ≤ 4px）",
          abs(win.canvas.verticalScrollBar().value() - v0) <= 4,
          f"{win.canvas.verticalScrollBar().value()} vs {v0}")
    check("标密条已出现", win.redact_bar.isVisible())
    win._set_redact_mode(False)
    pump(100)

    win.close()
    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())