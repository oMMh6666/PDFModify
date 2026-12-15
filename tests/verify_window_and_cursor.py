"""自检：中键拖动的手形光标 + 窗口位置记忆。

运行：.venv\\Scripts\\python.exe tests\\verify_window_and_cursor.py
"""

from __future__ import annotations

import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from pdfmodify.mainwindow import MainWindow
from pdfmodify.settings import Settings

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
TMP = os.path.join(HERE, "tmp_winstate")
os.makedirs(TMP, exist_ok=True)

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"  [{'OK' if ok else 'FAIL'}]   {name}" + (f"  {detail}" if detail else ""))


def pump(ms: int = 60) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def settings_at(name: str, data: dict | None = None) -> Settings:
    path = os.path.join(TMP, name)
    if os.path.exists(path):
        os.remove(path)
    s = Settings(path)
    for k, v in (data or {}).items():
        s.set(k, v)
    s.save()
    return Settings(path)          # 重新读，模拟"程序再次启动"


def mouse(kind, pos: QPoint, button=Qt.MiddleButton, buttons=None) -> QMouseEvent:
    btns = buttons if buttons is not None else button
    return QMouseEvent(kind, QPointF(pos), QPointF(pos), button, btns, Qt.NoModifier)


def main() -> int:
    app = QApplication(sys.argv)
    sample = os.path.join(SAMPLES, "sample_A.pdf")
    screen = app.primaryScreen().availableGeometry()
    print(f"屏幕可用区域 {screen.width()}x{screen.height()} @({screen.x()},{screen.y()})")

    # ---------------- 1. 中键拖动 = 手形 ----------------
    print("\n[A. 中键拖动光标]")
    s = settings_at("s1.json", {"window": [700, 520]})
    win = MainWindow(s)
    win._ask_on_close = False
    win.resize(700, 520)
    win.show()
    pump(200)
    win.open_files([sample], -1)
    pump(400)
    canvas = win.canvas
    mid = QPoint(canvas.viewport().width() // 2, canvas.viewport().height() // 2)

    canvas.mousePressEvent(mouse(QEvent.MouseButtonPress, mid))
    pump(30)
    check("中键按下变手形", canvas.viewport().cursor().shape() == Qt.ClosedHandCursor,
          str(canvas.viewport().cursor().shape()))

    before = canvas.verticalScrollBar().value()
    canvas.mouseMoveEvent(mouse(QEvent.MouseMove, mid + QPoint(0, -40), Qt.NoButton, Qt.MiddleButton))
    pump(30)
    after = canvas.verticalScrollBar().value()
    check("中键拖动仍在平移", after != before, f"{before} -> {after}")
    check("拖动过程中手势不变", canvas.viewport().cursor().shape() == Qt.ClosedHandCursor)

    canvas.mouseReleaseEvent(mouse(QEvent.MouseButtonRelease, mid + QPoint(0, -40), Qt.MiddleButton, Qt.NoButton))
    pump(30)
    check("松开中键恢复箭头", canvas.viewport().cursor().shape() == Qt.ArrowCursor,
          str(canvas.viewport().cursor().shape()))
    check("松开后不再平移", canvas._panning is None)

    canvas.set_mode("redact")
    pump(100)
    canvas.mousePressEvent(mouse(QEvent.MouseButtonPress, mid))
    canvas.mouseReleaseEvent(mouse(QEvent.MouseButtonRelease, mid, Qt.MiddleButton, Qt.NoButton))
    pump(30)
    check("标密模式下松开中键恢复十字", canvas.viewport().cursor().shape() == Qt.CrossCursor,
          str(canvas.viewport().cursor().shape()))
    canvas.set_mode("browse")
    pump(30)

    # ---------------- 2. 窗口位置记忆 ----------------
    print("\n[B. 窗口位置记忆]")
    win.close()
    pump(100)

    # 记住的位置要写进配置
    saved = Settings(os.path.join(TMP, "s1.json"))
    rect = saved.get("window_rect")
    ok_rect = isinstance(rect, (list, tuple)) and len(rect) == 4 and rect[2] >= 560 and rect[3] >= 400
    check("关闭时把位置写进配置", ok_rect, str(rect))
    check("同时保留宽高（老键）", list(saved.get("window"))[:2] == [rect[2], rect[3]], str(saved.get("window")))
    check("没最大化时不写最大化标记", saved.get("window_maximized") is False)

    # 有记录 → 原样恢复
    want = [screen.x() + 60, screen.y() + 40, 700, 520]
    s2 = settings_at("s2.json", {"window_rect": want, "window": [700, 520]})
    win2 = MainWindow(s2)
    win2._ask_on_close = False
    win2.show()
    pump(150)
    geo = win2.geometry()
    check("恢复上次的位置", (geo.x(), geo.y()) == (want[0], want[1]),
          f"{geo.x()},{geo.y()} vs {want[0]},{want[1]}")
    check("恢复上次的大小", (geo.width(), geo.height()) == (want[2], want[3]),
          f"{geo.width()}x{geo.height()}")
    win2.close()
    pump(80)

    # 没有记录 → 居中
    s3 = settings_at("s3.json", {"window": [600, 500]})
    win3 = MainWindow(s3)
    win3._ask_on_close = False
    win3.show()
    pump(150)
    g3 = win3.geometry()
    f3 = win3.frameGeometry()
    exp_x = screen.x() + max(0, (screen.width() - f3.width()) // 2)
    exp_y = screen.y() + max(0, (screen.height() - f3.height()) // 2)
    check("没有位置记录时居中", abs(f3.x() - exp_x) <= 3 and abs(f3.y() - exp_y) <= 3,
          f"框 {f3.x()},{f3.y()} 期望 {exp_x},{exp_y}")
    check("没有位置记录时仍用记住的大小", (g3.width(), g3.height()) == (600, 500),
          f"{g3.width()}x{g3.height()}")
    win3.close()
    pump(80)

    # 记录跑到屏幕外（拔了副屏）→ 不能把窗口扔到看不见的地方
    far = [screen.x() + screen.width() + 5000, screen.y() + 4000, 700, 520]
    s4 = settings_at("s4.json", {"window_rect": far, "window": [700, 520]})
    win4 = MainWindow(s4)
    win4._ask_on_close = False
    win4.show()
    pump(150)
    g4 = win4.geometry()
    f4 = win4.frameGeometry()
    on_screen = screen.contains(f4.center()) or screen.intersects(f4)
    check("屏幕外的位置不照搬，改回可见区域", f4.x() < 3000 and on_screen, f"{f4.x()},{f4.y()}")
    check("屏幕外时大小仍然记住", (g4.width(), g4.height()) == (700, 520), f"{g4.width()}x{g4.height()}")
    win4.close()
    pump(80)

    # 只有老配置（宽高）也要能用
    s5 = settings_at("s5.json", {"window": [640, 480]})
    win5 = MainWindow(s5)
    win5._ask_on_close = False
    win5.show()
    pump(150)
    g5 = win5.geometry()
    check("老配置（只有宽高）照常工作", (g5.width(), g5.height()) == (640, 480),
          f"{g5.width()}x{g5.height()}")
    win5.close()
    pump(80)

    # 最大化时：记的是还原后的框，别把全屏尺寸记成默认
    s6 = settings_at("s6.json", {"window_rect": [screen.x() + 50, screen.y() + 40, 720, 540],
                                 "window": [720, 540]})
    win6 = MainWindow(s6)
    win6._ask_on_close = False
    win6.show()
    pump(120)
    win6.setWindowState(win6.windowState() | Qt.WindowMaximized)
    pump(200)
    maximized_now = win6.isMaximized()
    win6.close()
    pump(150)
    s6b = Settings(os.path.join(TMP, "s6.json"))
    r6 = s6b.get("window_rect")
    check("最大化状态被记住", s6b.get("window_maximized") is maximized_now,
          f"maximized={maximized_now}, saved={s6b.get('window_maximized')}")
    if maximized_now:
        check("最大化时记的是还原尺寸，不是全屏",
              r6[2] <= screen.width() and r6[3] <= screen.height(), str(r6))

    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    if FAIL:
        print("失败项：" + "、".join(FAIL))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
