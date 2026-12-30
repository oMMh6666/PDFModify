"""网络盘大 PDF 的后台页面信息加载线程（V7.8）。

为什么需要它：
    主程序打开 PDF 后，原来在 UI 线程里对每一页调用 `doc[i].rect` 取页面尺寸。
    本地文件这步只要十几毫秒，但网络共享盘上每页都是一次小随机读，几百页的
    扫描版电子书会卡住界面 2~4 秒（实测 385MB/396 页冷缓存 3.25 秒）。
    这个线程用**自己的** fitz.Document（PyMuPDF 文档对象不能跨线程共享）
    在后台逐页取尺寸：读到一批就通过信号交给主线程更新版面，读到一页显示一页；
    同时顺手检查文档是否含可填写的表单控件，避免 UI 线程为判断表单再扫一遍。

注意：
    - 只做读取，不改文档；遇到加密文档用打开时已验证过的密码认证。
    - stop() 后线程在读完当前这一页时退出，并关闭自己持有的文档句柄。
"""
from __future__ import annotations

import logging
import time

from PySide6.QtCore import QThread, Signal

from ._lazy import lazy_module

fitz = lazy_module("fitz")  # 与 pdfcore 一致：延迟导入
from . import pdfcore

_LOG = logging.getLogger(__name__)

BATCH_PAGES = 16   # 攒够多少页发一次信号（减少主线程重排次数）
BATCH_MS = 80.0    # 或者距离上次发送超过这么多毫秒也发（保证首批页面尽快显示）
# 关键：PyMuPDF 的底层调用在阻塞读网络盘时占着 GIL，后台线程若一页接一页狂读，
# UI 线程会抢不到 GIL、连首屏都画不出来（实测冷缓存时被拖到 4 秒）。
# 因此工作超过 YIELD_EVERY_MS 就主动 sleep 一小下让出 GIL，保证界面先画出来。
YIELD_EVERY_MS = 8.0
YIELD_SLEEP_S = 0.002


class PageInfoLoader(QThread):
    """后台逐页读取页面尺寸，并探测文档是否含可填写表单控件。"""

    batchReady = Signal(int, object)    # doc_id, [(page_no, w_pt, h_pt), ...]
    formScanDone = Signal(int, bool)    # doc_id, 是否有可填写控件
    formsChecked = Signal(int, bool)    # doc_id, 是否存在任何表单控件（含不可填写的）
    scanFinished = Signal(int)          # doc_id（正常读完或被 stop 都会发）

    def __init__(self, doc_id: int, path: str, password: str | None = None,
                 start_page: int = 1, parent=None) -> None:
        super().__init__(parent)
        self.doc_id = int(doc_id)
        self.path = path
        self.password = password
        self.start_page = max(0, int(start_page))
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:  # noqa: D401
        doc = None
        fillable = False
        has_any_form = False
        try:
            doc = pdfcore.open_document(self.path, self.password)
            n = doc.page_count
            batch: list[tuple[int, float, float]] = []
            last_emit = time.perf_counter()
            last_yield = last_emit
            # 从第 0 页开始过一遍：第 0 页尺寸主线程已经同步取过，但表单控件
            # 必须从第 0 页一起检查（表单很可能就在第一页）。
            for pno in range(n):
                if self._stop:
                    break
                if pno >= self.start_page:
                    try:
                        rect = doc.load_page(pno).rect
                        batch.append((pno, float(rect.width), float(rect.height)))
                    except Exception as exc:  # noqa: BLE001
                        _LOG.warning("后台读取页面尺寸失败 page=%s: %s", pno, exc)
                if not fillable or not has_any_form:
                    try:
                        fields = pdfcore.page_form_fields(doc, pno)
                        if fields:
                            has_any_form = True
                            if any(f.editable for f in fields):
                                fillable = True
                    except Exception:  # noqa: BLE001
                        pass
                now = time.perf_counter()
                if len(batch) >= BATCH_PAGES or (now - last_emit) * 1000.0 >= BATCH_MS:
                    if batch and not self._stop:
                        self.batchReady.emit(self.doc_id, batch)
                    batch = []
                    last_emit = now
                if (now - last_yield) * 1000.0 >= YIELD_EVERY_MS:
                    time.sleep(YIELD_SLEEP_S)   # 让出 GIL 给 UI 线程
                    last_yield = time.perf_counter()
            if batch and not self._stop:
                self.batchReady.emit(self.doc_id, batch)
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("后台页面信息加载中断 doc=%s: %s", self.doc_id, exc)
        finally:
            if doc is not None:
                pdfcore.close_quietly(doc)
            if not self._stop:
                self.formScanDone.emit(self.doc_id, bool(fillable))
                self.formsChecked.emit(self.doc_id, bool(has_any_form))
            self.scanFinished.emit(self.doc_id)
