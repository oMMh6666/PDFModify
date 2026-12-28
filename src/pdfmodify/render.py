"""位图缓存 + 分辨率档位。

为什么分档：一次缩放如果按精确像素渲染，每动一点滚轮就要重渲染整屏，
而"把已有位图拉伸一点"几乎无成本（0.02ms）。所以：
- 渲染尺寸只取固定档位（BUCKETS），页面在档位内缩放直接拉伸显示；
- 超出档位时才重渲染可见页；
- 内存按字节数 LRU 淘汰，保护集 = 当前可见页。
"""

from __future__ import annotations

import logging
from collections import OrderedDict

from ._lazy import lazy_module

fitz = lazy_module("fitz")  # V7：延迟导入，启动时不加载 PyMuPDF
from PySide6.QtGui import QImage, QPixmap

from . import pdfcore

_LOG = logging.getLogger(__name__)

# 档位（目标像素宽）。上限 2600：A4 竖版约 2600×3676 RGBA ≈ 38MB，
# 再往上单页内存收益明显下降（屏幕上根本看不出差别）。
BUCKETS: tuple[int, ...] = (96, 144, 208, 296, 416, 590, 830, 1180, 1660, 2340, 2600)

DEFAULT_BUDGET = 420 * 1024 * 1024  # 420 MB


def bucket_for(need_px: float) -> int:
    for bucket in BUCKETS:
        if bucket >= need_px:
            return bucket
    return BUCKETS[-1]


def pixmap_to_qimage(pix: fitz.Pixmap) -> QImage:
    """fitz.Pixmap → QImage（必须 copy，fitz 的缓冲区随后会被释放）。"""
    width, height, stride = pix.width, pix.height, pix.stride
    if pix.n == 1:
        fmt = QImage.Format_Grayscale8
    elif pix.n == 3:
        fmt = QImage.Format_RGB888
    else:  # 4 = RGBA
        fmt = QImage.Format_RGBA8888
    image = QImage(pix.samples, width, height, stride, fmt)
    return image.copy()


class PixmapCache:
    def __init__(self, budget: int = DEFAULT_BUDGET) -> None:
        self.budget = budget
        self._map: "OrderedDict[tuple, QPixmap]" = OrderedDict()
        self._bytes = 0

    # ---- 键 ----
    @staticmethod
    def key(doc_id: int, page_no: int, bucket: int, version: int) -> tuple:
        return (doc_id, page_no, bucket, version)

    # ---- 查询 ----
    def exact(self, doc_id: int, page_no: int, bucket: int, version: int) -> QPixmap | None:
        key = self.key(doc_id, page_no, bucket, version)
        pm = self._map.get(key)
        if pm is not None:
            self._map.move_to_end(key)
        return pm

    def best(self, doc_id: int, page_no: int, need_px: float, version: int) -> QPixmap | None:
        """最合适的一张：优先刚好够用的档位，其次最大的一张（宁大勿空）。"""
        want = bucket_for(need_px)
        for bucket in BUCKETS:
            if bucket >= want:
                pm = self.exact(doc_id, page_no, bucket, version)
                if pm is not None:
                    return pm
        for bucket in reversed(BUCKETS):
            if bucket < want:
                pm = self.exact(doc_id, page_no, bucket, version)
                if pm is not None:
                    return pm
        return None

    def has(self, doc_id: int, page_no: int, bucket: int, version: int) -> bool:
        return self.key(doc_id, page_no, bucket, version) in self._map

    # ---- 写入 ----
    def store(self, doc_id: int, page_no: int, bucket: int, version: int, pm: QPixmap) -> None:
        key = self.key(doc_id, page_no, bucket, version)
        old = self._map.pop(key, None)
        if old is not None:
            self._bytes -= self._size(old)
        self._map[key] = pm
        self._bytes += self._size(pm)

    @staticmethod
    def _size(pm: QPixmap) -> int:
        try:
            return pm.width() * pm.height() * 4
        except Exception:  # noqa: BLE001
            return 1 << 20

    # ---- 淘汰 ----
    def evict(self, protect: set[tuple] | None = None) -> None:
        protect = protect or set()
        if self._bytes <= self.budget:
            # 顺手清掉版本已过期的键（内容变了，旧图再也用不到）
            stale = [k for k in self._map if k not in protect and self._is_stale(k)]
            for key in stale:
                self._bytes -= self._size(self._map.pop(key))
            return
        for key in list(self._map):
            if self._bytes <= self.budget * 0.85:
                break
            if key in protect:
                continue
            self._bytes -= self._size(self._map.pop(key))

    def _is_stale(self, key: tuple) -> bool:
        return False  # 过期键由 drop_page 主动清理，这里不做额外判断

    def drop_page(self, doc_id: int, page_no: int) -> None:
        for key in [k for k in self._map if k[0] == doc_id and k[1] == page_no]:
            self._bytes -= self._size(self._map.pop(key))

    def drop_doc(self, doc_id: int) -> None:
        for key in [k for k in self._map if k[0] == doc_id]:
            self._bytes -= self._size(self._map.pop(key))

    def clear(self) -> None:
        self._map.clear()
        self._bytes = 0

    def stats(self) -> str:
        return f"{len(self._map)} 张 / {self._bytes / 1048576:.0f} MB"


def render_ref(doc: fitz.Document, page_no: int, bucket: int) -> QPixmap | None:
    """同步渲染一页到目标像素宽，返回 QPixmap（失败返回 None）。"""
    try:
        pix = pdfcore.render_page_pixmap(doc, page_no, bucket)
        image = pixmap_to_qimage(pix)
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("渲染失败 doc=%s page=%s: %s", id(doc), page_no, exc)
        return None
    return QPixmap.fromImage(image)


def _as_fitz_rect(rect) -> "fitz.Rect":
    """QRectF / fitz.Rect / 四元组 → fitz.Rect（fitz 不认 QRectF）。"""
    if isinstance(rect, fitz.Rect):
        return fitz.Rect(rect)
    try:
        return fitz.Rect(rect.x(), rect.y(), rect.x() + rect.width(), rect.y() + rect.height())
    except AttributeError:
        return fitz.Rect(rect)


def render_region(doc: fitz.Document, page_no: int, clip_rect,
                  target_width_px: float) -> QPixmap | None:
    """只渲染页面的一块（视觉坐标 pt），返回该块的高清 QPixmap。

    放大到 PDF 位图档位上限之外时用它补细节：内存只占视口那么大，
    但像素密度跟得上屏幕，矢量文字在任意放大倍数下都是实的。
    """
    try:
        pix = pdfcore.render_region_pixmap(doc, page_no, _as_fitz_rect(clip_rect),
                                           target_width_px)
        image = pixmap_to_qimage(pix)
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("局部渲染失败 doc=%s page=%s: %s", id(doc), page_no, exc)
        return None
    return QPixmap.fromImage(image)