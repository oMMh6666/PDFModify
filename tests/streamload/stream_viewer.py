# -*- coding: utf-8 -*-
"""PDFModify 大文件网络盘加载 —— 独立对比测试程序（不改主程序）。

同一份 PDF 可以用两种方式打开，直观比较手感和耗时：
  * 新方式：边读边加载 —— 立即显示界面，后台线程逐页读取尺寸并渲染缩略图，
            读到一页就先显示一页；不读不看的内容，不等待整个文件。
  * 原方式：同步全量 —— 复刻当前主程序：先在 UI 线程把全部页面的尺寸读出来
            （每页一次网络随机小读），全部完成后才显示页面。

用法：
    python stream_viewer.py [PDF路径] [--mode stream|baseline] [--thumb-width 260]
                            [--close-on-done] [--json result.json]

依赖：PySide6、PyMuPDF（与 PDFModify 相同）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import fitz
from PySide6.QtCore import QSize, Qt, QThread, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QMainWindow, QPushButton, QVBoxLayout, QWidget,
)

PLACEHOLDER_COLOR = QColor("#D7DBE0")
PLACEHOLDER_TEXT = QColor("#6B7280")
DEFAULT_PAGE_PT = (595.28, 841.89)  # A4，占位用


def pix_to_qimage(pix: fitz.Pixmap) -> QImage:
    """fitz.Pixmap → QImage（copy，避免 fitz 缓冲区提前释放）。"""
    if pix.n == 1:
        fmt = QImage.Format_Grayscale8
    elif pix.n == 3:
        fmt = QImage.Format_RGB888
    else:
        fmt = QImage.Format_RGBA8888
    img = QImage(pix.samples, pix.width, pix.height, pix.stride, fmt)
    return img.copy()


class StreamWorker(QThread):
    """后台线程：独立持有一个 fitz.Document（PyMuPDF 文档对象不跨线程共享）。"""

    opened = Signal(int, float)          # page_count, open_seconds
    pageSize = Signal(int, float, float)  # index, w_pt, h_pt
    pageThumb = Signal(int, QImage)
    pageFailed = Signal(int, str)
    progress = Signal(int, int)          # done, total
    allDone = Signal(dict)               # timing stats
    failed = Signal(str)

    def __init__(self, path: str, thumb_width: int, parent=None) -> None:
        super().__init__(parent)
        self.path = path
        self.thumb_width = thumb_width
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        t0 = time.perf_counter()
        stats: dict = {"mode": "stream", "path": self.path}
        try:
            doc = fitz.open(self.path, filetype="pdf")
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"无法打开 PDF：{exc}")
            return
        t_open = time.perf_counter() - t0
        n = doc.page_count
        size_mb = os.path.getsize(self.path) / 1048576
        stats.update(size_mb=round(size_mb, 1), pages=n, t_open=round(t_open, 3))
        self.opened.emit(n, t_open)
        first_thumb = None
        first_size = None
        size_done = None
        errors = 0
        try:
            for i in range(n):
                if self._stop:
                    break
                try:
                    page = doc[i]
                    rect = page.rect
                    w, h = float(rect.width), float(rect.height)
                    if first_size is None:
                        first_size = time.perf_counter() - t0
                    self.pageSize.emit(i, w, h)
                    zoom = max(0.01, self.thumb_width / max(1.0, w))
                    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                    img = pix_to_qimage(pix)
                    del pix
                    if first_thumb is None:
                        first_thumb = time.perf_counter() - t0
                    self.pageThumb.emit(i, img)
                except Exception as exc:  # noqa: BLE001
                    errors += 1
                    self.pageFailed.emit(i, str(exc))
                if i % 8 == 0 or i == n - 1:
                    self.progress.emit(i + 1, n)
            size_done = time.perf_counter() - t0
        finally:
            try:
                doc.close()
            except Exception:  # noqa: BLE001
                pass
        stats.update(
            t_first_size=round(first_size, 3) if first_size is not None else None,
            t_first_thumb=round(first_thumb, 3) if first_thumb is not None else None,
            t_all_done=round(size_done, 3) if size_done is not None else None,
            stopped=self._stop,
            errors=errors,
        )
        self.allDone.emit(stats)


class MainWindow(QMainWindow):
    def __init__(self, thumb_width: int = 260) -> None:
        super().__init__()
        self.setWindowTitle("PDFModify 大文件加载 · 对比测试")
        self.resize(1280, 860)
        self.thumb_width = thumb_width
        self.worker: StreamWorker | None = None
        self.current_path = ""
        self._t_click = 0.0
        self._first_painted = False
        self._json_out = ""
        self._close_on_done = False
        self._last_stats: dict = {}

        root = QWidget()
        self.setCentralWidget(root)
        lay = QVBoxLayout(root)
        bar = QHBoxLayout()
        self.btn_open = QPushButton("打开 PDF…")
        self.btn_open.clicked.connect(self._choose_file)
        self.cmb_mode = QComboBox()
        self.cmb_mode.addItem("新方式：边读边加载（后台逐页）", "stream")
        self.cmb_mode.addItem("原方式：同步全量扫描（当前主程序）", "baseline")
        self.btn_reload = QPushButton("重新加载")
        self.btn_reload.clicked.connect(self._reload)
        bar.addWidget(self.btn_open)
        bar.addWidget(self.cmb_mode)
        bar.addWidget(self.btn_reload)
        bar.addStretch(1)
        lay.addLayout(bar)

        self.lbl_status = QLabel("请选择要测试的 PDF 文件")
        self.lbl_status.setWordWrap(True)
        lay.addWidget(self.lbl_status)

        self.list = QListWidget()
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setIconSize(QSize(self.thumb_width, int(self.thumb_width * 1.414)))
        self.list.setGridSize(QSize(self.thumb_width + 34, int(self.thumb_width * 1.414) + 56))
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setMovement(QListWidget.Static)
        self.list.setUniformItemSizes(True)
        self.list.setSpacing(8)
        lay.addWidget(self.list, 1)

        self._placeholder_pm = self._make_placeholder()
        self._placeholder_icon = QIcon(self._placeholder_pm)

    # ------------------------------------------------------------------ #
    def _make_placeholder(self) -> QPixmap:
        pm = QPixmap(self.thumb_width, int(self.thumb_width * 1.414))
        pm.fill(PLACEHOLDER_COLOR)
        p = QPainter(pm)
        p.setPen(PLACEHOLDER_TEXT)
        p.drawText(pm.rect(), Qt.AlignCenter, "加载中…")
        p.end()
        return pm

    def _choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择 PDF 文件", "", "PDF 文件 (*.pdf)")
        if path:
            self.open_pdf(path)

    def _reload(self) -> None:
        if self.current_path:
            self.open_pdf(self.current_path)

    def _stop_worker(self) -> None:
        if self.worker is not None:
            self.worker.stop()
            self.worker.wait(3000)
            self.worker = None

    # ------------------------------------------------------------------ #
    def open_pdf(self, path: str) -> None:
        self._stop_worker()
        self.current_path = path
        self._first_painted = False
        self._t_first_paint = 0.0
        self._t_click = time.perf_counter()
        self.list.clear()
        mode = self.cmb_mode.currentData()
        self.lbl_status.setText(f"正在打开（{os.path.basename(path)}）…")
        QApplication.processEvents()
        if mode == "baseline":
            self._open_baseline(path)
        else:
            self._open_stream(path)

    # ------------------------------------------------------------------ #
    # 原方式：同步全量扫描，复刻当前主程序打开流程
    # ------------------------------------------------------------------ #
    def _open_baseline(self, path: str) -> None:
        t0 = time.perf_counter()
        doc = fitz.open(path, filetype="pdf")
        t_open = time.perf_counter() - t0
        n = doc.page_count
        sizes = []
        for i in range(n):
            r = doc[i].rect
            sizes.append((float(r.width), float(r.height)))
        t_sizes = time.perf_counter() - t0
        # 建立列表（真实主程序此时已卡住）
        self._populate_cards(n, sizes)
        # 渲染当前可见的前几张缩略图（主程序也是同步渲染可见页）
        t_first = None
        for i in range(min(n, 12)):
            try:
                zoom = max(0.01, self.thumb_width / max(1.0, sizes[i][0]))
                pix = doc[i].get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                img = pix_to_qimage(pix)
                del pix
                if t_first is None:
                    t_first = time.perf_counter() - t0
                self._set_thumb(i, img)
            except Exception:  # noqa: BLE001
                pass
        doc.close()
        t_total = time.perf_counter() - t0
        QApplication.processEvents()
        self._first_painted = True
        stats = {
            "mode": "baseline",
            "path": path,
            "size_mb": round(os.path.getsize(path) / 1048576, 1),
            "pages": n,
            "t_open": round(t_open, 3),
            "t_all_sizes": round(t_sizes, 3),
            "t_first_thumb": round(t_first, 3) if t_first is not None else None,
            "t_ui_returns": round(t_total, 3),
        }
        self._last_stats = stats
        self.lbl_status.setText(self._format_stats(stats))
        print("STATS " + json.dumps(stats, ensure_ascii=False), flush=True)
        self._maybe_finish(stats)

    # ------------------------------------------------------------------ #
    # 新方式：边读边加载
    # ------------------------------------------------------------------ #
    def _open_stream(self, path: str) -> None:
        # 打开本身很快（只读文件尾的 xref），占位卡片在 opened 信号里按页数建立
        self.list.clear()
        self.worker = StreamWorker(path, self.thumb_width)
        self.worker.opened.connect(self._on_opened)
        self.worker.pageSize.connect(self._on_page_size)
        self.worker.pageThumb.connect(self._on_page_thumb)
        self.worker.progress.connect(self._on_progress)
        self.worker.allDone.connect(self._on_all_done)
        self.worker.failed.connect(self._on_failed)
        self.worker.start()

    def _on_opened(self, n: int, t_open: float) -> None:
        self._t_open = t_open
        self._n = n
        self._sizes: dict[int, tuple[float, float]] = {}
        self._thumbs = 0
        for i in range(n):
            item = QListWidgetItem(self._placeholder_icon, f"第 {i + 1} 页")
            item.setSizeHint(QSize(self.thumb_width + 34,
                                   int(self.thumb_width * 1.414) + 56))
            self.list.addItem(item)
        self.lbl_status.setText(
            f"已打开（{t_open:.2f}s），共 {n} 页 —— 后台逐页加载中…  首张缩略图等待中")

    def _on_page_size(self, i: int, w: float, h: float) -> None:
        if i < self.list.count():
            item = self.list.item(i)
            item.setText(f"第 {i + 1} 页 · {w:.0f}×{h:.0f}pt")
            item.setToolTip(f"{w:.1f} × {h:.1f} pt")

    def _on_page_thumb(self, i: int, img: QImage) -> None:
        self._set_thumb(i, img)
        self._thumbs += 1
        if not self._first_painted:
            self._first_painted = True
            self._t_first_paint = time.perf_counter() - self._t_click
            self.lbl_status.setText(
                f"首张缩略图已显示：{self._t_first_paint:.2f}s（点击到显示）  "
                f"已渲染 {self._thumbs}/{self._n} 页")

    def _set_thumb(self, i: int, img: QImage) -> None:
        if not (0 <= i < self.list.count()):
            return
        pm = QPixmap.fromImage(img).scaled(
            self.thumb_width, int(self.thumb_width * 1.414),
            Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.list.item(i).setIcon(QIcon(pm))

    def _on_progress(self, done: int, total: int) -> None:
        if self._first_painted:
            self.lbl_status.setText(
                f"边读边加载中… 已渲染 {done}/{total} 页   "
                f"首张显示 {getattr(self, '_t_first_paint', 0):.2f}s")

    def _on_failed(self, msg: str) -> None:
        self.lbl_status.setText(msg)

    def _on_all_done(self, stats: dict) -> None:
        stats["t_first_paint"] = round(getattr(self, "_t_first_paint", 0.0), 3)
        self._last_stats = stats
        self.lbl_status.setText(self._format_stats(stats))
        print("STATS " + json.dumps(stats, ensure_ascii=False), flush=True)
        self._maybe_finish(stats)

    def _populate_cards(self, n: int, sizes: list[tuple[float, float]]) -> None:
        for i in range(n):
            w, h = sizes[i]
            item = QListWidgetItem(self._placeholder_icon, f"第 {i + 1} 页 · {w:.0f}×{h:.0f}pt")
            item.setSizeHint(QSize(self.thumb_width + 34,
                                   int(self.thumb_width * 1.414) + 56))
            self.list.addItem(item)

    @staticmethod
    def _format_stats(stats: dict) -> str:
        if stats.get("mode") == "baseline":
            return (f"[原方式] 打开 {stats['t_open']:.2f}s ｜ 全量取尺寸 {stats['t_all_sizes']:.2f}s ｜ "
                    f"首张渲染 {stats['t_first_thumb']}s ｜ 界面恢复 {stats['t_ui_returns']:.2f}s")
        return (f"[新方式] 打开 {stats['t_open']:.2f}s ｜ 首张显示 {stats['t_first_paint']:.2f}s ｜ "
                f"全部 {stats['pages']} 页完成 {stats['t_all_done']}s ｜ 错误 {stats['errors']}")

    def _maybe_finish(self, stats: dict) -> None:
        if self._json_out:
            try:
                with open(self._json_out, "w", encoding="utf-8") as f:
                    json.dump(stats, f, ensure_ascii=False, indent=2)
            except OSError:
                pass
        if self._close_on_done:
            self._stop_worker()
            QApplication.instance().quit()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._stop_worker()
        super().closeEvent(event)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", nargs="?")
    ap.add_argument("--mode", choices=("stream", "baseline"), default="stream")
    ap.add_argument("--thumb-width", type=int, default=260)
    ap.add_argument("--close-on-done", action="store_true")
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    app = QApplication(sys.argv)
    win = MainWindow(thumb_width=args.thumb_width)
    win._json_out = args.json
    win._close_on_done = args.close_on_done
    win.cmb_mode.setCurrentIndex(0 if args.mode == "stream" else 1)
    win.show()
    if args.pdf:
        from PySide6.QtCore import QTimer
        QTimer.singleShot(50, lambda: win.open_pdf(args.pdf))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
