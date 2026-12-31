"""中部页面画布（仿 pdfarranger）：所有页面直接排在一张画布上。

交互：
- Ctrl+滚轮 缩放（以鼠标位置为锚点），普通滚轮滚屏，中键拖动平移
- 点击页面选中；Ctrl 点击加选/减选；Shift 点击范围选择；空白处拖动橡皮筋框选
- 缩放到能同时看到多页时，每页**上方页外**的空白带里出现勾选框（勾选=选中），
  勾选框右侧显示该页页码「第 N 页」
- 拖动选中页到别处：页与页之间出现灰色竖线表示落点
- 标密模式只从工具栏按钮 / 编辑菜单（或 Ctrl+B）进入，双击页面不会进入涂黑；
  含可填表单的文档在浏览模式下双击页面可直接进入填写模式（V5）
- 填写表单模式（V5，工具栏 / 编辑菜单 / Ctrl+T）：文本域直接在页面上内联输入，复选框点击勾选
"""

from __future__ import annotations

import math
import os
import time
from typing import Iterable

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QKeySequence, QPainter, QPen,
                           QPixmap, QPolygonF, QTextCursor, QTransform)
from PySide6.QtWidgets import (QApplication, QFrame, QGraphicsProxyWidget, QGraphicsRectItem,
                               QGraphicsScene, QGraphicsView, QLineEdit, QMenu, QPlainTextEdit)

from . import pdfcore
from .settings import ANNOT_WIDTH_MAX, ANNOT_WIDTH_MIN
from .model import Model, PageRef
from .signature import signature_display_name, sort_signature_paths
from .pageitem import (MIN_ANNOT_PT, MIN_BOX_PT, Annotation, AnnotationItem, PageItem,
                       RedactBox, Signature, SignatureItem, arrow_geometry, norm_angle,
                       rotate_xy)
from .render import PixmapCache, bucket_for, render_ref, render_region
from .textlayout import PageTextLayout, build_page_text_layout, empty_layout

BG = QColor("#17181A")
ACCENT = QColor("#2F7BF6")
ACCENT_SOFT = QColor(47, 123, 246, 60)
GRAY_LINE = QColor("#B4B9C0")
TEXT_DIM = QColor("#7C828B")

ZOOM_MIN = 0.04
ZOOM_MAX = 8.0
MIN_CROP_PT = 12.0          # 裁剪框最小尺寸（pt）
CROP_HANDLE_PX = 12.0       # 裁剪手柄命中半径（屏幕像素）


class Canvas(QGraphicsView):
    selectionChanged = Signal()
    zoomChanged = Signal(float)
    marksChanged = Signal(int)
    currentChanged = Signal(object)
    statusMessage = Signal(str)
    filesDropped = Signal(list, int)
    modeChanged = Signal(str)
    formChanged = Signal(int)          # 待应用的填写改动数（V5）
    annotationsChanged = Signal(int)   # 待应用的标注数（V5.2）
    annotationSelected = Signal(object)  # 选中的标注图元（None = 取消选中），V5.3 编辑
    annotationEdited = Signal()          # 选中标注的颜色/粗细/旋转/文字/几何被修改（V5.3）
    signaturesChanged = Signal(int)      # 待应用的签名数量（V6.2）
    signatureCommitted = Signal(int)     # 某个文档已应用签名（doc_id，保存时自动加编辑密码）
    annotRequested = Signal()            # 浏览模式右键菜单第一项「标注」（V8.1.1）
    pageDoubleClicked = Signal(str)    # 浏览模式下双击页面（uid）；含表单的文档由主窗口进入填写模式

    def __init__(self, model: Model, parent=None) -> None:
        super().__init__(parent)
        self.model = model
        self.cache = PixmapCache()
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setFrameShape(QFrame.NoFrame)
        self.setBackgroundBrush(BG)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform
                            | QPainter.TextAntialiasing)
        self.setDragMode(QGraphicsView.NoDrag)
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        self.setResizeAnchor(QGraphicsView.NoAnchor)
        self.setViewportUpdateMode(QGraphicsView.SmartViewportUpdate)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.StrongFocus)

        self.items: dict[str, PageItem] = {}
        self.selection: set[str] = set()
        self.current_uid: str = ""
        self.zoom: float = 1.0
        self.mode: str = "browse"
        self.marks: dict[str, list[QRectF]] = {}
        # 搜索结果高亮：uid -> 显示坐标矩形列表；_search_current = (uid, 该页里第几处)
        self._search_marks: dict[str, list[QRectF]] = {}
        self._search_current: tuple[str, int] | None = None
        # 页面文字层（V6.1）：(doc_id, page_no, version, rotate) -> PageTextLayout
        self._text_layouts: dict[tuple[int, int, int, int], PageTextLayout] = {}
        # 文字选区：{"uid", "anchor", "head", "dragging", "active", "press"}
        self._text_sel: dict | None = None
        # Alt 框选文本：uid -> [(首字符, 末字符), ...]；只选矩形覆盖到的字符（Word 列选择）
        self._text_objects: dict[str, list[tuple[int, int]]] | None = None
        # Alt 框选拖动中的选择框（视口坐标）
        self._text_marquee: dict | None = None
        self._hover_text: bool = False
        # 文本块在位编辑（V8）：{"uid","block","span","editor","original","info","committing"}
        self._text_edit: dict | None = None
        # 裁剪（V6.5）：当前页的保留区域（PageItem 本地显示坐标 pt）
        self.crop_uid: str = ""
        self._crop_rect: QRectF | None = None
        self._crop_drag: dict | None = None
        self.selected_box: RedactBox | None = None
        self.plain_wheel_zoom_enabled: bool = False
        # 填写表单（V5）：进入模式时按页记一份字段快照（原始值），用户的输入/勾选都算
        # "待应用修改"，统一由 form_pending_values() 收集，点"应用填写"才写入 PDF。
        self._form_fields: dict[str, list] = {}                 # uid -> [FormField]
        self._form_proxies: dict[str, dict[int, QGraphicsProxyWidget]] = {}  # uid -> {xref: proxy}
        self._form_widget_index: dict[object, tuple[str, int]] = {}         # QWidget -> (uid, xref)
        self._form_checked: dict[int, bool] = {}                # 复选框 xref -> 当前勾选状态
        self._form_hover_check: int | None = None
        # 自动计算（合计等）：doc_id -> [FormCalcRule]；_form_recalcing 防止回填时递归触发
        self._form_calc_rules: dict[int, list] = {}
        self._form_recalcing: bool = False

        self._anchor_uid: str = ""
        self._drag: dict | None = None
        self._band: dict | None = None
        self._redact_new: dict | None = None
        self._redact_drag: dict | None = None
        # 标注（V5.2）：待应用的标注列表（uid -> [Annotation]），默认红色、矩形、3pt
        self.annotations: dict[str, list[Annotation]] = {}
        self.selected_annotation: AnnotationItem | None = None
        self.annot_shape: str = "rect"
        self.annot_color: str = "#E53935"
        self.annot_width: float = 3.0
        self._annot_new: dict | None = None
        self._annot_drag: dict | None = None
        self._annot_transform: dict | None = None
        self._annot_text: dict | None = None
        # 签名（V6.2 / V6.3）：待应用的 PNG 签名图（uid -> [Signature]），在浏览模式里调整，点应用才写入
        self.signatures: dict[str, list[Signature]] = {}
        self.selected_signature: SignatureItem | None = None
        # 可用签名图列表（V6.3）：signature 目录里的多张 PNG；只有一张时右键「签名」直接置入
        self.signature_paths: list[str] = []
        self.signature_path: str = ""
        self._signature_pixmaps: dict[str, QPixmap] = {}
        self._sig_drag: dict | None = None
        self._sig_transform: dict | None = None
        self._panning: QPoint | None = None
        self._indicator: QGraphicsRectItem | None = None
        self._drop_index = -1
        self._stall = 0
        self._vis: list[str] | None = None
        self._hover_check: str | None = None
        self._light = False

        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(0)
        self._render_timer.timeout.connect(self._render_tick)

        self.model.structureChanged.connect(self.rebuild)
        self.model.contentChanged.connect(self._on_content_changed)
        self.model.contentBatchChanged.connect(self._on_batch_content_changed)
        self.model.pageSizesResolved.connect(self._on_page_sizes_resolved)
        self.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.horizontalScrollBar().valueChanged.connect(self._on_scroll)

    # ------------------------------------------------------------------ #
    # 尺寸/坐标工具
    # ------------------------------------------------------------------ #
    def dpr(self) -> float:
        try:
            return max(1.0, float(self.devicePixelRatioF()))
        except Exception:  # noqa: BLE001
            return 1.0

    def apply_theme(self, theme: str) -> None:
        """画布配色跟着主题走（浅色主题下页面背景要浅，否则很割裂）。"""
        self._light = str(theme).lower() == "light"
        self.setBackgroundBrush(QColor("#E9EBEE") if self._light else BG)
        self.viewport().update()
        for item in self.items.values():
            item.update_backdrop()   # 背面配色按主题亮暗换一档
            item.update()
        if self._indicator is not None:      # 拖放指示线也跟着换色
            self._indicator.setBrush(QBrush(self.indicator_color()))

    def border_color(self) -> QColor:
        return QColor("#C2C7CE") if self._light else QColor("#4A4D52")

    def indicator_color(self) -> QColor:
        """插入位置竖线：深底用白、浅底用深蓝，都是对比最强的那一档。"""
        return QColor("#1F4FA8") if self._light else QColor("#F2F5FA")

    def is_dark(self) -> bool:
        return not self._light

    # ---- 来源配色 ----
    def _sync_source_colors(self) -> None:
        """PDF 文档按首次出现顺序轮换配色；图片页面（V7.7）统一用图片色 + 羽化边。"""
        order: list[int] = []
        seen: set[int] = set()
        kind_of: dict[int, str] = {}
        for ref in self.model.pages:
            if ref.doc_id not in seen:
                seen.add(ref.doc_id)
                order.append(ref.doc_id)
                info = self.model.info_of(ref)
                kind_of[ref.doc_id] = str(getattr(info, "kind", "pdf") or "pdf")
        multi = len(order) > 1
        pdf_order = [doc_id for doc_id in order if kind_of.get(doc_id) != "image"]
        pdf_index = {doc_id: i for i, doc_id in enumerate(pdf_order)}
        for ref in self.model.pages:
            item = self.items.get(ref.uid)
            if item is None:
                continue
            if kind_of.get(ref.doc_id) == "image":
                item.set_source_index(-1, image=True)
            elif multi:
                item.set_source_index(pdf_index.get(ref.doc_id, -1), image=False)
            else:
                item.set_source_index(-1, image=False)

    def placeholder_bg(self) -> QColor:
        return QColor("#D7DBE0") if self._light else QColor("#3A3D42")

    def placeholder_text(self) -> QColor:
        return QColor("#6B7280") if self._light else QColor("#8B8F96")

    def dim_text(self) -> QColor:
        return QColor("#5A6169") if self._light else TEXT_DIM

    def empty_title(self) -> QColor:
        return QColor("#2A2F36") if self._light else QColor("#D5D9DE")

    def render_page(self, doc, page_no: int, bucket: int) -> QPixmap | None:
        return render_ref(doc, page_no, bucket)

    # ------------------------------------------------------------------ #
    # 构建与布局
    # ------------------------------------------------------------------ #
    def rebuild(self) -> None:
        self._cancel_text_edit()
        self._clear_text_selection()
        old = self.items
        self.items = {}
        for ref in self.model.pages:
            item = old.get(ref.uid)
            if item is None:
                item = PageItem(self, ref)
                self._scene.addItem(item)
            else:
                # 撤销/重做会换掉 PageRef 对象：先换引用，再按新角度原地改尺寸
                item.set_ref(ref)
                item.sync_geometry()
            self.items[ref.uid] = item

        for uid, item in old.items():
            if uid not in self.items:
                self._scene.removeItem(item)

        for uid in list(self.marks):
            if uid not in self.items:
                del self.marks[uid]
        for uid in list(self.annotations):
            if uid not in self.items:
                del self.annotations[uid]
        for uid in list(self.signatures):
            if uid not in self.items:
                del self.signatures[uid]
        if self.selected_signature is not None and self.selected_signature.uid not in self.items:
            self.selected_signature = None

        self.selection &= set(self.items)
        if self.current_uid not in self.items:
            self.current_uid = self.model.pages[0].uid if self.model.pages else ""
        # 裁剪状态跟着页面尺寸走：撤销/旋转/重建后重置为整页，别留旧尺寸的框
        if self.mode == "crop":
            if self.crop_uid not in self.items:
                self.crop_uid = self.current_uid
            crop_page = self.items.get(self.crop_uid)
            self._crop_drag = None
            self._crop_rect = (crop_page.page_rect_pt()
                               if crop_page is not None else None)
        else:
            self.crop_uid = ""
            self._crop_rect = None
            self._crop_drag = None
        # 丢掉已关闭/已失效页面的文字层缓存
        live_text_keys = {(r.doc_id, r.page_no, self.model.ref_version(r),
                           int(r.rotate) % 360) for r in self.model.pages}
        if self._text_layouts:
            self._text_layouts = {k: v for k, v in self._text_layouts.items()
                                  if k in live_text_keys}
        self._sync_boxes()
        self._sync_annotations()
        self._sync_signatures()
        if self.mode == "form":
            self._sync_form_overlays()
        self.relayout()
        self._apply_selection_to_items()
        self.marksChanged.emit(self.mark_count())
        self.annotationsChanged.emit(self.annotation_count())
        self.signaturesChanged.emit(self.signature_count())
        self._schedule_render(0)
        self.viewport().update()

    def relayout(self) -> None:
        self._cancel_text_edit()
        pages = self.model.pages
        if not pages:
            self._vis = []
            self.setSceneRect(QRectF(0, 0, max(1, self.viewport().width()),
                                     max(1, self.viewport().height())))
            return

        vw = max(1, self.viewport().width())
        vh = max(1, self.viewport().height())
        zoom = max(self.zoom, 0.001)
        gap = max(12.0, 10.0 / zoom)
        margin = max(18.0, 16.0 / zoom)
        # 多页时每页上方留一条空白带（约 22px），勾选框画在这条带里——
        # 不压在页面上，不会被误认成文档本身的内容。
        gutter = (22.0 / zoom) if len(pages) > 1 else 0.0

        self._sync_source_colors()

        widths = [self.items[r.uid].display_width() for r in pages if r.uid in self.items]
        widest = max(widths) if widths else 100.0
        # 留 16px 余量：正好等于视口宽时 QGraphicsView 会误判需要滚动条，
# 滚动条一出现视口变窄又需要滚动条 → 抖成"总是有滚动条"。
        avail = max(vw / zoom - 2 * margin - 16.0 / zoom, widest)

        rows: list[list[tuple[str, float, float]]] = []
        row: list[tuple[str, float, float]] = []
        row_w = 0.0
        for ref in pages:
            item = self.items.get(ref.uid)
            if item is None:
                continue
            w, h = item.display_width(), item.display_height()
            extra = gap if row else 0.0
            if row and row_w + extra + w > avail + 0.5:
                rows.append(row)
                row, row_w = [], 0.0
                extra = 0.0
            row.append((ref.uid, w, h))
            row_w += extra + w
        if row:
            rows.append(row)

        y = margin + gutter
        z = 0
        for row in rows:
            row_h = max(h for _u, _w, h in row)
            total_w = sum(w for _u, w, _h in row) + gap * (len(row) - 1)
            x = margin + max(0.0, (avail - total_w) / 2.0)
            for uid, w, h in row:
                item = self.items.get(uid)
                if item is not None:
                    item.setPos(x, y)
                    item.setZValue(z)
                    item.update_backdrop()   # 缩放变了，背面那圈宽度要跟着调
                z += 1
                x += w + gap
            y += row_h + gap + gutter

        content_w = avail + 2 * margin
        content_h = max(y - gap - gutter + margin, vh / zoom - 16.0 / zoom)
        self.setSceneRect(QRectF(0, 0, content_w, content_h))
        self._vis = None
        self._place_indicator()

    # ------------------------------------------------------------------ #
    # 可见性缓存
    # ------------------------------------------------------------------ #
    def _visible(self) -> list[str]:
        if self._vis is None:
            vrect = self.viewport().rect().adjusted(-150, -150, 150, 150)
            uids = []
            for ref in self.model.pages:
                item = self.items.get(ref.uid)
                if item is None:
                    continue
                r = self.mapFromScene(item.sceneBoundingRect()).boundingRect()
                if vrect.intersects(r):
                    uids.append(ref.uid)
            self._vis = uids
        return self._vis

    def visible_count(self) -> int:
        vp = self.viewport().rect()
        count = 0
        for uid in self._visible():
            item = self.items.get(uid)
            if item is None:
                continue
            if vp.intersects(self.mapFromScene(item.sceneBoundingRect()).boundingRect()):
                count += 1
        return count

    # ------------------------------------------------------------------ #
    # 选中
    # ------------------------------------------------------------------ #
    def selected_refs(self) -> list[PageRef]:
        return [r for r in self.model.pages if r.uid in self.selection]

    def current_ref(self) -> PageRef | None:
        ref = self.model.find(self.current_uid) if self.current_uid else None
        if ref is not None:
            return ref
        sel = self.selected_refs()
        if sel:
            return sel[0]
        return self.model.pages[0] if self.model.pages else None

    def page_for_view_center(self) -> PageItem | None:
        """当前页面：当前页完整可见时优先当前页；否则取视图中心所在的页，页缝处取最近的一页。"""
        if not self.items:
            return None
        vp_scene = self.mapToScene(self.viewport().rect()).boundingRect()
        current = self.current_ref()
        cur_item = self.items.get(current.uid) if current is not None else None
        if cur_item is not None:
            cur_rect = cur_item.mapRectToScene(cur_item.page_rect_pt())
            # 多页并排/整页适配时，用户当前选中的页往往完整可见：此时以当前页为准
            if vp_scene.contains(cur_rect):
                return cur_item
        center = self.mapToScene(self.viewport().rect().center())
        best: PageItem | None = None
        best_dist: float | None = None
        for item in self.items.values():
            rect = item.mapRectToScene(item.page_rect_pt())
            if rect.contains(center):
                return item
            dx = max(rect.left() - center.x(), 0.0, center.x() - rect.right())
            dy = max(rect.top() - center.y(), 0.0, center.y() - rect.bottom())
            dist = dx * dx + dy * dy
            if best_dist is None or dist < best_dist:
                best, best_dist = item, dist
        return best

    def place_signature_centered(self, image_path: str | None = None,
                                 page: PageItem | None = None) -> bool:
        """把签名置入“当前页面”（视图中央所在页）的正中央。"""
        target = page if page is not None else self.page_for_view_center()
        if target is None:
            self.statusMessage.emit("请先打开 PDF 再置入签名")
            return False
        return self.place_signature_at(target, target.page_rect_pt().center(), image_path)

    def visible_ref(self) -> PageRef | None:
        """与 page_for_view_center 对应的 PageRef（无页面返回 None）。"""
        item = self.page_for_view_center()
        return item.ref if item is not None else None

    def select(self, uids: Iterable[str], notify: bool = True) -> None:
        new = {u for u in uids if u in self.items}
        if new == self.selection:
            return
        self.selection = new
        self._apply_selection_to_items()
        if notify:
            self.selectionChanged.emit()
        self.viewport().update()

    def toggle_select(self, uid: str) -> None:
        if uid in self.selection:
            self.selection.discard(uid)
        else:
            self.selection.add(uid)
            self.current_uid = uid
            self._anchor_uid = uid
        self._apply_selection_to_items()
        self.selectionChanged.emit()
        self.currentChanged.emit(self.current_ref())
        self.viewport().update()

    def select_range(self, uid: str) -> None:
        order = [r.uid for r in self.model.pages]
        if uid not in order:
            return
        anchor = self._anchor_uid if self._anchor_uid in order else uid
        i, j = order.index(anchor), order.index(uid)
        lo, hi = min(i, j), max(i, j)
        self.selection |= set(order[lo:hi + 1])
        self.current_uid = uid
        self._apply_selection_to_items()
        self.selectionChanged.emit()
        self.currentChanged.emit(self.current_ref())
        self.viewport().update()

    def select_all(self) -> None:
        self.select([r.uid for r in self.model.pages])

    def clear_selection(self) -> None:
        self.select([])

    def _apply_selection_to_items(self) -> None:
        for uid, item in self.items.items():
            item.set_selected(uid in self.selection)

    # ------------------------------------------------------------------ #
    # 缩放
    # ------------------------------------------------------------------ #
    def set_zoom(self, zoom: float, anchor_view: QPoint | None = None) -> None:
        zoom = max(ZOOM_MIN, min(ZOOM_MAX, float(zoom)))
        if abs(zoom - self.zoom) < 1e-6:
            return
        # 选中的标注 / 签名在 boundingRect 里含 30/zoom 的手柄边距，zoom 一变包围盒
        # 就跟着变；先按旧缩放通知场景索引把图元移出去，避免 BSP 旧叶子残留指针。
        for sel_item in (self.selected_annotation, self.selected_signature):
            if sel_item is not None:
                sel_item.prepareGeometryChange()
        anchor = anchor_view or QPoint(self.viewport().width() // 2,
                                       self.viewport().height() // 2)
        target_scene = self.mapToScene(anchor)
        self.zoom = zoom
        self.relayout()
        self.setTransform(QTransform().scale(zoom, zoom))
        point = self.mapFromScene(target_scene)
        self.horizontalScrollBar().setValue(
            self.horizontalScrollBar().value() + (point.x() - anchor.x()))
        self.verticalScrollBar().setValue(
            self.verticalScrollBar().value() + (point.y() - anchor.y()))
        self._vis = None
        self.zoomChanged.emit(self.zoom)
        self._schedule_render(0)
        self.viewport().update()

    def zoom_in(self) -> None:
        self.set_zoom(self.zoom * 1.25)

    def zoom_out(self) -> None:
        self.set_zoom(self.zoom / 1.25)

    def fit_width(self) -> None:
        ref = self.current_ref()
        item = self.items.get(ref.uid) if ref else None
        if item is None:
            return
        self.set_zoom((self.viewport().width() - 40) / max(1.0, item.display_width()))
        self.center_on_ref(ref.uid)

    def fit_height(self) -> None:
        ref = self.current_ref()
        item = self.items.get(ref.uid) if ref else None
        if item is None:
            return
        self.set_zoom((self.viewport().height() - 40) / max(1.0, item.display_height()))
        self.center_on_ref(ref.uid)

    def fit_page(self) -> None:
        ref = self.current_ref()
        item = self.items.get(ref.uid) if ref else None
        if item is None:
            return
        zx = (self.viewport().width() - 40) / max(1.0, item.display_width())
        zy = (self.viewport().height() - 40) / max(1.0, item.display_height())
        self.set_zoom(min(zx, zy))
        self.center_on_ref(ref.uid)

    def zoom_to_fit_height_of(self, uid: str) -> None:
        item = self.items.get(uid)
        if item is None:
            return
        zoom = (self.viewport().height() - 24) / max(1.0, item.display_height())
        self.set_zoom(zoom)
        self.center_on_ref(uid)

    def center_on_ref(self, uid: str) -> None:
        item = self.items.get(uid)
        if item is None:
            return
        self.centerOn(item.sceneBoundingRect().center())

    def zoom_percent(self) -> int:
        return int(round(self.zoom * 100))

    # ------------------------------------------------------------------ #
    # 渲染调度
    # ------------------------------------------------------------------ #
    def _on_scroll(self, _value: int) -> None:
        self._vis = None
        self._schedule_render(30)
        self._reposition_text_edit()
        self.viewport().update()

    def _schedule_render(self, delay: int = 0) -> None:
        if delay == 0 or not self._render_timer.isActive():
            self._render_timer.start(max(0, delay))

    def _missing_count(self) -> int:
        missing = 0
        for uid in self._visible():
            item = self.items.get(uid)
            if item is None:
                continue
            need = max(32.0, item.display_width() * self.zoom * self.dpr())
            bucket = bucket_for(need)
            if (item.pm_bucket() != bucket
                    or item.pm_version() != self.model.ref_version(item.ref)):
                missing += 1
        return missing

    def _render_tick(self) -> None:
        if not self.items:
            return
        deadline = time.perf_counter() + 0.012
        before = self._missing_count()
        for uid in self._visible():
            if time.perf_counter() > deadline:
                break
            item = self.items.get(uid)
            if item is None:
                continue
            item.ensure_pixmap()
        after = self._missing_count()
        if after == 0 and self._detail_tick():
            # 整页位图都齐了，还有高清块要补：下一轮继续
            self._stall = 0
            self._render_timer.start(8)
            self._evict()
            return
        if after and after < before:
            self._stall = 0
            self._render_timer.start(8)
        elif after:
            # 一直缺就慢慢重试（250ms），绝不放弃：
            # 早先"重试 6 次就停"会让某页永远停在占位块上，看着像页面丢了。
            self._stall += 1
            self._render_timer.start(min(250, 45 + self._stall * 15))
        else:
            self._stall = 0
        self._evict()

    # ------------------------------------------------------------------ #
    # 局部高清层（放大时矢量文字/线条不糊）
    # ------------------------------------------------------------------ #
    DETAIL_PAD_PT = 32.0     # 高清块比视口外扩多少 pt（让接缝落在视口外）
    DETAIL_MAX_PX = 5120     # 单块像素宽上限（保护内存）

    def _detail_area(self, item: PageItem) -> QRectF | None:
        """当前视口 ∩ 这一页 → 页面视觉坐标（page.rect 空间）矩形。"""
        scene_rect = self.mapToScene(self.viewport().rect()).boundingRect()
        box = QRectF(item.pos().x(), item.pos().y(),
                     item.display_width(), item.display_height())
        inter = scene_rect.intersected(box)          # 显示 pt（含用户旋转）
        if inter.width() < 4.0 or inter.height() < 4.0:
            return None
        local = inter.translated(-box.left(), -box.top())
        x, y, w, h = self._display_to_visual(item.ref, local)
        pw, ph = self.model.page_size(item.ref)
        pad = self.DETAIL_PAD_PT
        area = QRectF(x - pad, y - pad, w + 2 * pad, h + 2 * pad)
        area = area.intersected(QRectF(0.0, 0.0, pw, ph))
        if area.width() < 4.0 or area.height() < 4.0:
            return None
        return area

    def _detail_tick(self) -> bool:
        """给可见页补局部高清位图，一次 tick 最多渲一页。返回是否还有活。"""
        ppp = self.zoom * self.dpr()
        worked = False
        pending = False
        for uid in self._visible():
            item = self.items.get(uid)
            if item is None or item.pm_bucket() == 0:
                continue
            if not item.needs_detail(self.zoom, self.dpr()):
                item.drop_detail()
                continue
            area = self._detail_area(item)
            if area is None:
                continue
            version = self.model.ref_version(item.ref)
            if item.detail_covers(area, ppp, version):
                continue
            if worked:
                pending = True
                continue
            doc = self.model.doc_of(item.ref)
            if doc is None:
                continue
            target_px = min(float(self.DETAIL_MAX_PX), max(160.0, area.width() * ppp))
            pm = render_region(doc, item.ref.page_no, area, target_px)
            worked = True
            if pm is None:
                continue
            item.set_detail(pm, area, pm.width() / max(1e-6, area.width()), version)
        return pending

    def refresh_all(self) -> None:
        """丢掉所有位图重新渲染（F5）。页面显示异常时的兜底手段。"""
        self.cache.clear()
        for item in self.items.values():
            item.reset_pixmap()
        self._vis = None
        self._stall = 0
        self.relayout()
        self._schedule_render(0)
        self.viewport().update()

    def ensure_visible(self, uid: str) -> None:
        """这一页如果被挤出视口，就滚回来（只在完全看不见时动，避免无谓跳动）。"""
        item = self.items.get(uid)
        if item is None:
            return
        view_rect = self.mapFromScene(item.sceneBoundingRect()).boundingRect()
        if self.viewport().rect().intersects(view_rect):
            return
        self.centerOn(item)

    def _evict(self) -> None:
        protect = set()
        vis = set(self._visible())
        for uid in vis:
            item = self.items.get(uid)
            if item is None:
                continue
            need = max(32.0, item.display_width() * self.zoom * self.dpr())
            bucket = bucket_for(need)
            protect.add(PixmapCache.key(item.ref.doc_id, item.ref.page_no, bucket,
                                       self.model.ref_version(item.ref)))
        self.cache.evict(protect)
        # 不可见页的高清块留着白占内存（每块可达十几 MB），直接放掉
        for uid, item in self.items.items():
            if uid not in vis and item.detail_rect() is not None:
                item.drop_detail()

    def _on_content_changed(self, doc_id: int, page_no: int) -> None:
        self.cache.drop_page(doc_id, page_no)
        if self._text_edit is not None:
            edit_ref = self.model.find(self._text_edit.get("uid", ""))
            if edit_ref is not None and (edit_ref.doc_id, edit_ref.page_no) == (doc_id, page_no):
                self._cancel_text_edit()
        sel = self._text_sel
        if sel is not None:
            ref = self.model.find(sel.get("uid", ""))
            if ref is not None and ref.doc_id == doc_id and ref.page_no == page_no:
                self._clear_text_selection()
        if self._text_objects:
            stale = False
            for uid in self._text_objects:
                ref = self.model.find(uid)
                if ref is not None and ref.doc_id == doc_id and ref.page_no == page_no:
                    stale = True
                    break
            if stale:
                self._clear_text_selection()
        for item in self.items.values():
            if item.ref.doc_id == doc_id and item.ref.page_no == page_no:
                item.reset_pixmap()
        self._schedule_render(0)
        # 页面尺寸可能变化（裁剪/撤销裁剪）：重建几何与布局
        if any(p.doc_id == doc_id and p.page_no == page_no for p in self.model.pages):
            refs = [p for p in self.model.pages
                    if p.doc_id == doc_id and p.page_no == page_no]
            changed = False
            for ref in refs:
                item = self.items.get(ref.uid)
                if item is not None and item.sync_geometry():
                    changed = True
            if changed:
                self.relayout()
                self.viewport().update()

    def _on_batch_content_changed(self, changes) -> None:
        """一批页面内容同时变化：一次遍历清缓存/失效位图，大量页面时避免逐页 O(N²) 刷新。"""
        changed = {(int(doc_id), int(page_no)) for doc_id, page_no in (changes or ())}
        if not changed:
            return
        for doc_id, page_no in changed:
            self.cache.drop_page(doc_id, page_no)
        if self._text_edit is not None:
            edit_ref = self.model.find(self._text_edit.get("uid", ""))
            if edit_ref is not None and (edit_ref.doc_id, edit_ref.page_no) in changed:
                self._cancel_text_edit()
        sel = self._text_sel
        if sel is not None:
            ref = self.model.find(sel.get("uid", ""))
            if ref is not None and (ref.doc_id, ref.page_no) in changed:
                self._clear_text_selection()
        if self._text_objects:
            stale = False
            for uid in self._text_objects:
                ref = self.model.find(uid)
                if ref is not None and (ref.doc_id, ref.page_no) in changed:
                    stale = True
                    break
            if stale:
                self._clear_text_selection()
        for item in self.items.values():
            if (item.ref.doc_id, item.ref.page_no) in changed:
                item.reset_pixmap()
        geometry_changed = False
        for ref in self.model.pages:
            if (ref.doc_id, ref.page_no) in changed:
                item = self.items.get(ref.uid)
                if item is not None and item.sync_geometry():
                    geometry_changed = True
        if geometry_changed:
            self.relayout()
            self.viewport().update()
        self._schedule_render(0)

    # ------------------------------------------------------------------ #
    # V7.8：后台页面尺寸到达后的增量重排
    # ------------------------------------------------------------------ #
    def _relayout_keep_anchor(self) -> None:
        """重新排版但保持当前阅读位置：以“视口中心相对当前页的偏移”为锚点。"""
        ref = self.current_ref()
        item = self.items.get(ref.uid) if ref else None
        if item is None:
            self.relayout()
            return
        old_pos = item.pos()
        center_scene = self.mapToScene(self.viewport().rect().center())
        offset = QPointF(center_scene.x() - old_pos.x(), center_scene.y() - old_pos.y())
        self.relayout()
        new_pos = item.pos()
        self.centerOn(QPointF(new_pos.x() + offset.x(), new_pos.y() + offset.y()))

    def _on_page_sizes_resolved(self, changes) -> None:
        """后台取回的页面尺寸和占位尺寸不同：更新图元几何，按锚点重排并补渲染。"""
        keys = {(int(doc_id), int(page_no)) for doc_id, page_no in (changes or ())}
        if not keys:
            return
        touched = False
        for ref in self.model.pages:
            if (ref.doc_id, ref.page_no) not in keys:
                continue
            item = self.items.get(ref.uid)
            if item is not None and item.sync_geometry():
                touched = True
        if not touched:
            return
        self._relayout_keep_anchor()
        self._vis = None
        self._schedule_render(0)
        self.viewport().update()

    # ------------------------------------------------------------------ #
    # 搜索高亮（Ctrl+F）
    # ------------------------------------------------------------------ #
    def set_search_marks(self, hits, current_index: int = -1) -> None:
        """设置要高亮的所有命中。hits 需带 .uid / .rect（页面显示坐标 pt）。

        current_index 指向 current 那一处（-1 = 无当前项），当前项用橙色+描边，
        其余用半透明黄色。
        """
        old = set(self._search_marks)
        marks: dict[str, list[QRectF]] = {}
        current: tuple[str, int] | None = None
        for i, hit in enumerate(hits):
            bucket = marks.setdefault(hit.uid, [])
            if i == current_index:
                current = (hit.uid, len(bucket))
            bucket.append(QRectF(hit.rect))
        self._search_marks = marks
        self._search_current = current
        self._refresh_search_items(old | set(marks))

    def clear_search_marks(self) -> None:
        if not self._search_marks and self._search_current is None:
            return
        old = set(self._search_marks)
        self._search_marks = {}
        self._search_current = None
        self._refresh_search_items(old)

    def _refresh_search_items(self, uids: Iterable[str]) -> None:
        for uid in uids:
            item = self.items.get(uid)
            if item is not None:
                item.update()

    def search_marks_for(self, uid: str) -> list[QRectF]:
        return list(self._search_marks.get(uid, []))

    def current_search_mark(self) -> tuple[str, int] | None:
        return self._search_current

    def paint_search_marks(self, painter: QPainter, uid: str) -> None:
        """PageItem.paint 在画完页面内容之后调用：把命中矩形叠在页面上。"""
        rects = self._search_marks.get(uid)
        if not rects:
            return
        cur_uid, cur_local = self._search_current if self._search_current else ("", -1)
        painter.save()
        for i, rect in enumerate(rects):
            if uid == cur_uid and i == cur_local:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QBrush(QColor(255, 138, 0, 135)))
                painter.drawRect(rect)
                pen = QPen(QColor("#FF6A00"), 2.0)
                pen.setCosmetic(True)        # 描边粗细按屏幕像素，缩放后始终 2px
                pen.setJoinStyle(Qt.MiterJoin)
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(rect)
            else:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QBrush(QColor(255, 214, 10, 110)))
                painter.drawRect(rect)
        painter.restore()

    def reveal_search_hit(self, hit, *, margin: int = 36) -> None:
        """把某处命中滚进视口：已经在内圈（留了边距）就不动，否则居中到它。"""
        item = self.items.get(hit.uid)
        if item is None:
            return
        scene_rect = item.mapRectToScene(QRectF(hit.rect))
        view_rect = self.mapFromScene(scene_rect).boundingRect()
        inner = self.viewport().rect().adjusted(margin, margin, -margin, -margin)
        if inner.contains(view_rect):
            return
        self.centerOn(scene_rect.center())

    # ------------------------------------------------------------------ #
    # 页面文字选择与复制（V6.1）
    # ------------------------------------------------------------------ #
    def _text_layout_for(self, ref: PageRef) -> PageTextLayout:
        """取一页的文字层（带缓存；版本号/旋转角变化自动失效）。"""
        key = (ref.doc_id, ref.page_no, self.model.ref_version(ref), int(ref.rotate) % 360)
        layout = self._text_layouts.get(key)
        if layout is None:
            doc = self.model.doc_of(ref)
            if doc is None:
                layout = empty_layout()
            else:
                pw, ph = self.model.page_size(ref)
                layout = build_page_text_layout(doc, ref.page_no, ref.rotate, pw, ph)
            if len(self._text_layouts) > 400:
                self._text_layouts.clear()
            self._text_layouts[key] = layout
        return layout

    def text_layout_for_uid(self, uid: str) -> PageTextLayout | None:
        ref = self.model.find(uid)
        if ref is None:
            return None
        return self._text_layout_for(ref)

    def _text_hit_at(self, pos: QPoint) -> tuple[PageItem, int] | None:
        """视口坐标 pos 下压着的字符：返回 (页面图元, 字符全局序号)；没有返回 None。"""
        page = self._page_of(self.itemAt(pos))
        if page is None:
            return None
        layout = self._text_layout_for(page.ref)
        if layout.is_empty():
            return None
        local = page.mapFromScene(self.mapToScene(pos))
        index = layout.hit_char(local)
        if index is None:
            return None
        return page, index

    def text_selection_range(self) -> tuple[str, int, int] | None:
        """当前单段文字选区 → (uid, 起点, 终点)（含两端）；没有或框选多个对象返回 None。"""
        if self._text_objects:
            if len(self._text_objects) == 1:
                uid, ranges = next(iter(self._text_objects.items()))
                if len(ranges) == 1 and uid in self.items:
                    return uid, int(ranges[0][0]), int(ranges[0][1])
            return None
        sel = self._text_sel
        if not sel or sel.get("uid") not in self.items:
            return None
        a, b = (sel.get("anchor", 0), sel.get("head", 0))
        if a > b:
            a, b = b, a
        if a < 0:
            return None
        return str(sel["uid"]), int(a), int(b)

    def has_text_selection(self) -> bool:
        return bool(self.selected_text())

    def selected_text(self) -> str:
        """当前文字选区的纯文字内容（行内原样、跨行换行；框选按页面顺序拼接各对象）。"""
        if self._text_objects:
            parts: list[str] = []
            for ref in self.model.pages:
                ranges = self._text_objects.get(ref.uid)
                if not ranges:
                    continue
                page = self.items.get(ref.uid)
                if page is None:
                    continue
                layout = self._text_layout_for(page.ref)
                if layout.is_empty():
                    continue
                for a, b in sorted(ranges):
                    lo, hi = layout.clamp_range(a, b)
                    text = layout.selected_text(lo, hi)
                    if text:
                        parts.append(text)
            return "\n".join(parts)
        sel = self._text_sel
        if not sel:
            return ""
        uid = sel.get("uid")
        page = self.items.get(uid or "")
        if page is None:
            return ""
        layout = self._text_layout_for(page.ref)
        if layout.is_empty():
            return ""
        a, b = sorted((int(sel.get("anchor", 0)), int(sel.get("head", 0))))
        return layout.selected_text(a, b)

    def copy_selected_text(self) -> str:
        """把当前文字选区以**纯文本**写入剪贴板（仅 text/plain，不带 HTML/RTF 等格式）。

        返回复制到的文字；没有选区返回空字符串。
        """
        text = self.selected_text()
        if not text:
            return ""
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            # setText 只设置 text/plain（Windows 上是 Unicode 文本），不附加 HTML/富文本格式
            clipboard.setText(text)
        self.statusMessage.emit(f"已复制 {len(text)} 个字符")
        return text

    def select_all_text_on_page(self, uid: str) -> bool:
        """全选某一页的文字。返回是否选中了内容。"""
        page = self.items.get(uid)
        if page is None:
            return False
        layout = self._text_layout_for(page.ref)
        if layout.is_empty():
            return False
        self._clear_text_selection()
        self._text_sel = {"uid": uid, "anchor": 0, "head": len(layout.chars) - 1,
                          "dragging": False, "active": True, "press": QPoint()}
        page.update()
        self.statusMessage.emit(f"已选中 {len(layout.chars)} 个字符（Ctrl+C 或右键复制）")
        return True

    def _clear_text_selection(self, update: bool = True) -> None:
        sel = self._text_sel
        objects = self._text_objects
        marquee = self._text_marquee
        self._text_sel = None
        self._text_objects = None
        self._text_marquee = None
        if not update:
            return
        uids: set[str] = set()
        if sel is not None:
            uids.add(str(sel.get("uid", "")))
        if objects:
            uids.update(objects.keys())
        for uid in uids:
            page = self.items.get(uid)
            if page is not None:
                page.update()
        if marquee is not None:
            self.viewport().update()

    # ------------------------------------------------------------------ #
    # 文本块在位编辑（V8）：右键选中文字 →「编辑」→ 在原文本块上直接改字
    # ------------------------------------------------------------------ #
    def text_edit_blocked_reason(self) -> str:
        """当前是否被未应用的标注/签名挡住（工具不穿插）。空串表示不挡。"""
        if self.annotation_count() > 0:
            return "还有未应用的标注：请先点「应用标注」或「清除标注」，再编辑文字"
        if self.signature_count() > 0:
            return "还有未应用的签名：请先点「应用签名」或「清除签名」，再编辑文字"
        return ""

    def _text_edit_block_selection(self) -> tuple[str, int, tuple[int, int],
                                                list[tuple[int, int]]] | None:
        """当前文字选区（全部或部分）是否落在同一个文本块内；是则返回
        (uid, block, 块内字符范围, 选中的若干字符范围)。"""
        if self.mode != "browse":
            return None
        if self._text_objects:
            if len(self._text_objects) != 1:
                return None
            uid, ranges = next(iter(self._text_objects.items()))
            if not ranges or uid not in self.items:
                return None
            ranges = [(int(a), int(b)) for a, b in ranges if int(b) >= int(a)]
            if not ranges:
                return None
        else:
            sel = self._text_sel
            if not sel or sel.get("uid") not in self.items:
                return None
            uid = str(sel.get("uid", ""))
            a, b = int(sel.get("anchor", 0)), int(sel.get("head", 0))
            if a > b:
                a, b = b, a
            if a < 0 or b < 0:
                return None
            ranges = [(a, b)]
        page = self.items[uid]
        layout = self._text_layout_for(page.ref)
        if layout.is_empty():
            return None
        blocks: set[int] = set()
        for a, b in ranges:
            lo, hi = layout.clamp_range(a, b)
            for idx in range(lo, hi + 1):
                blocks.add(int(layout.chars[idx].block))
        if len(blocks) != 1:
            return None
        block = next(iter(blocks))
        span = layout.blocks.get(block)
        if span is None:
            return None
        return uid, int(block), (int(span[0]), int(span[1])), ranges

    def _block_selection_offsets(self, layout: PageTextLayout, span: tuple[int, int],
                                 ranges: list[tuple[int, int]], block_text: str) -> tuple[int, int]:
        """把选中的字符范围换算成编辑框文本（UTF-16 偏移）里的区间，用于打开时先选中。"""
        s0, s1 = span
        start_off: int | None = None
        end_off: int | None = None
        off = 0
        prev_line: int | None = None
        for idx in range(max(0, s0), min(len(layout.chars) - 1, s1) + 1):
            char = layout.chars[idx]
            if prev_line is not None and char.line != prev_line:
                off += 1  # selected_text 跨行插入的 \n
            prev_line = char.line
            units = len(char.ch.encode("utf-16-le")) // 2 if char.ch else 0
            c_start, c_end = off, off + units
            for a, b in ranges:
                if a <= idx <= b:
                    if start_off is None or c_start < start_off:
                        start_off = c_start
                    if end_off is None or c_end > end_off:
                        end_off = c_end
            off = c_end
        total = len(block_text.encode("utf-16-le")) // 2
        if start_off is None or end_off is None or end_off <= start_off:
            return 0, 0
        return max(0, min(start_off, total)), max(0, min(end_off, total))

    def text_edit_active(self) -> bool:
        return self._text_edit is not None

    def begin_text_edit(self) -> bool:
        """在当前文字选区所在的文本块上打开原位编辑框（右键菜单「编辑」的落点）。"""
        if self.mode != "browse":
            return False
        if self._text_edit is not None:
            self._commit_text_edit()
        target = self._text_edit_block_selection()
        if target is None:
            self.statusMessage.emit("请先在同一个文本块内选中文字（全部或部分），再右键选择「编辑」")
            return False
        blocked = self.text_edit_blocked_reason()
        if blocked:
            self.statusMessage.emit(blocked)
            return False
        uid, block, span, ranges = target
        page = self.items.get(uid)
        ref = self.model.find(uid)
        doc = self.model.doc_of(ref) if ref is not None else None
        if page is None or ref is None or doc is None:
            self.statusMessage.emit("文档已关闭")
            return False
        layout = self._text_layout_for(ref)
        if layout.is_empty():
            return False
        try:
            info = pdfcore.text_block_info(doc, ref.page_no, block)
        except pdfcore.PdfError as exc:
            self.statusMessage.emit(str(exc))
            return False
        text0 = layout.block_text(span[0])
        if not text0:
            self.statusMessage.emit("这个文本块没有可编辑的文字")
            return False

        # 文本块在页面上的显示外接框（页面本地显示坐标 pt）→ 视口坐标
        rect: QRectF | None = None
        for idx in range(max(0, span[0]), min(len(layout.chars) - 1, span[1]) + 1):
            r = QRectF(layout.chars[idx].rect)
            rect = r if rect is None else rect.united(r)
        if rect is None:
            return False
        p_tl = self.mapFromScene(page.mapToScene(rect.topLeft()))
        p_br = self.mapFromScene(page.mapToScene(rect.bottomRight()))
        view_rect = QRectF(QPointF(p_tl), QPointF(p_br)).normalized()
        zoom = max(0.05, float(self.zoom))
        pixel_size = int(round(float(info.font_size) * zoom))
        pixel_size = max(11, min(48, pixel_size))

        editor = QPlainTextEdit(self.viewport())
        font = QFont("Microsoft YaHei")
        font.setPixelSize(pixel_size)
        editor.setFont(font)
        color_int = int(info.color_int)
        color_name = "#{:02X}{:02X}{:02X}".format(
            (color_int >> 16) & 255, (color_int >> 8) & 255, color_int & 255)
        editor.setStyleSheet(
            "QPlainTextEdit { background-color: #FFFFFF; border: 1.5px solid #2F7BF6;"
            f" border-radius: 3px; padding: 2px 4px; color: {color_name};"
            f" font-size: {pixel_size}px; selection-background-color: #9CC3FF;"
            " selection-color: #111111; }"
        )
        editor.setLineWrapMode(QPlainTextEdit.NoWrap)
        editor.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        editor.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        editor.setPlainText(text0)
        sel_a, sel_b = self._block_selection_offsets(layout, span, ranges, text0)
        if sel_b > sel_a:
            cursor = editor.textCursor()
            cursor.setPosition(sel_a)
            cursor.setPosition(sel_b, QTextCursor.KeepAnchor)
            editor.setTextCursor(cursor)
        editor.setToolTip(
            "直接修改这个文本块：Ctrl+Enter 应用，Esc 取消；点击别处也会应用。\n"
            "清空全部文字后按 Ctrl+Enter 可删除整块文字；编辑后整块按原字号/颜色/字体风格重新排版。")

        vw = max(120, self.viewport().width())
        vh = max(80, self.viewport().height())
        width = int(round(max(view_rect.width(), 240.0)))
        width = max(160, min(width, vw - 8))
        line_count = max(1, editor.document().blockCount())
        line_spacing = QFontMetricsF(font).lineSpacing()
        height = int(round(line_count * line_spacing + 18))
        height = max(32, min(height, vh - 8))
        editor.setFixedSize(width, height)
        vx = int(round(view_rect.left())) - 3
        vy = int(round(view_rect.top())) - 3
        vx = max(4, min(vx, max(4, vw - width - 4)))
        vy = max(4, min(vy, max(4, vh - height - 4)))
        editor.move(vx, vy)
        editor.installEventFilter(self)
        editor.show()
        editor.raise_()
        editor.setFocus(Qt.OtherFocusReason)
        self._text_edit = {
            "uid": uid, "block": block, "span": span, "editor": editor,
            "original": text0, "info": info, "committing": False,
            "local_rect": QRectF(rect),
        }
        self.statusMessage.emit(
            "正在编辑文本块：直接改字，Ctrl+Enter 应用，Esc 取消（清空全部文字后 Ctrl+Enter 删除整块）")
        return True

    def _reposition_text_edit(self) -> None:
        """滚动页面后把编辑框跟着原文本块移动（不改变编辑框尺寸）。"""
        state = self._text_edit
        if state is None or state.get("committing"):
            return
        editor = state.get("editor")
        page = self.items.get(str(state.get("uid", "")))
        local_rect = state.get("local_rect")
        if editor is None:
            return
        if page is None or local_rect is None:
            self._cancel_text_edit()
            return
        p_tl = self.mapFromScene(page.mapToScene(local_rect.topLeft()))
        p_br = self.mapFromScene(page.mapToScene(local_rect.bottomRight()))
        view_rect = QRectF(QPointF(p_tl), QPointF(p_br)).normalized()
        vw = max(120, self.viewport().width())
        vh = max(80, self.viewport().height())
        w, h = editor.width(), editor.height()
        vx = int(round(view_rect.left())) - 3
        vy = int(round(view_rect.top())) - 3
        vx = max(4, min(vx, max(4, vw - w - 4)))
        vy = max(4, min(vy, max(4, vh - h - 4)))
        editor.move(vx, vy)

    def _commit_text_edit(self, editor_only=None, *, cancel_if_empty: bool = False) -> None:
        """应用文本块编辑并关闭编辑框。cancel_if_empty：点别处失焦时若清空成空白则视为取消。"""
        state = self._text_edit
        if state is None:
            return
        if editor_only is not None and editor_only is not state.get("editor"):
            return
        if state.get("committing"):
            return
        editor = state.get("editor")
        text = editor.toPlainText() if editor is not None else ""
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        original = str(state.get("original", ""))
        changed = text != original
        if cancel_if_empty and changed and not text.strip():
            self._cancel_text_edit()
            self.statusMessage.emit("文本为空，已取消本次编辑（要删除整块文字请按 Ctrl+Enter 应用）")
            return
        state["committing"] = True
        self._text_edit = None
        if editor is not None:
            try:
                editor.removeEventFilter(self)
            except Exception:  # noqa: BLE001
                pass
            editor.hide()
            editor.deleteLater()
        uid = str(state.get("uid", ""))
        block = int(state.get("block", -1))
        self.setFocus(Qt.MouseFocusReason)
        self.viewport().update()
        if not changed:
            return
        ref = self.model.find(uid)
        if ref is None:
            self.statusMessage.emit("页面已关闭，本次编辑未应用")
            return
        ok, message = self.model.edit_text_block(ref, block, text, original)
        if message:
            self.statusMessage.emit(message)
        if ok:
            self._clear_text_selection()

    def _cancel_text_edit(self) -> None:
        """放弃当前文本块编辑（不改 PDF），移除编辑框。"""
        state = self._text_edit
        if state is None:
            return
        self._text_edit = None
        editor = state.get("editor")
        if editor is not None:
            try:
                editor.removeEventFilter(self)
            except Exception:  # noqa: BLE001
                pass
            editor.hide()
            editor.deleteLater()
        self.viewport().update()

    def commit_text_edit_if_any(self) -> None:
        """如果文本块编辑框正开着，先应用再继续（保存等主流程入口调用）。"""
        if self._text_edit is not None:
            self._commit_text_edit()

    def _begin_text_selection(self, page: PageItem, index: int, pos: QPoint,
                              extend: bool = False) -> None:
        """在字符 index 上按下左键：开始新的文字选区（Shift 可延长原有选区）。"""
        if self._text_objects:
            self._clear_text_selection()
        uid = page.ref.uid
        previous = self._text_sel
        anchor = index
        if extend and previous and previous.get("uid") == uid:
            anchor = int(previous.get("anchor", index))
        elif previous and previous.get("uid") != uid:
            self._clear_text_selection()
        self._text_sel = {
            "uid": uid, "anchor": anchor, "head": index,
            "dragging": True, "active": bool(extend and anchor != index),
            "press": QPoint(pos),
        }
        page.update()
        self._set_cursor(Qt.IBeamCursor)
        # 让画布拿到键盘焦点，选完直接按 Ctrl+C 就能复制
        self.setFocus(Qt.MouseFocusReason)

    def _select_text_block_at(self, pos: QPoint) -> bool:
        """双击文字：选中它所在文本对象（MuPDF 文本块）的全部文字。"""
        hit = self._text_hit_at(pos)
        if hit is None:
            return False
        page, index = hit
        layout = self._text_layout_for(page.ref)
        span = layout.block_range(index)
        if span is None:
            return False
        self._clear_text_selection()
        self._text_sel = {
            "uid": page.ref.uid, "anchor": span[0], "head": span[1],
            "dragging": False, "active": True, "press": QPoint(pos),
        }
        page.update()
        self.setFocus(Qt.MouseFocusReason)
        count = span[1] - span[0] + 1
        if count > 0:
            self.statusMessage.emit(f"已选中 {count} 个字符（Ctrl+C 或右键复制）")
        return True

    def paint_text_selection(self, painter: QPainter, uid: str) -> None:
        """PageItem.paint 在画完页面内容之后调用：把文字选区叠在页面上。"""
        page = self.items.get(uid)
        if page is None:
            return
        ranges: list[tuple[int, int]] = []
        sel = self._text_sel
        if sel and sel.get("uid") == uid:
            a, b = sorted((int(sel.get("anchor", 0)), int(sel.get("head", 0))))
            ranges.append((a, b))
        if self._text_objects and self._text_objects.get(uid):
            ranges.extend((int(a), int(b)) for a, b in self._text_objects[uid])
        if not ranges:
            return
        layout = self._text_layout_for(page.ref)
        if layout.is_empty():
            return
        painter.save()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(QColor(47, 123, 246, 95)))
        for a, b in ranges:
            for rect in layout.selection_rects(a, b):
                painter.drawRect(rect)
        painter.restore()

    def _text_chars_in_view_rect(self, view_rect: QRect) -> dict[str, list[tuple[int, int]]]:
        """与视口矩形相交的所有字符（只选框内字符）→ 每段连续字符的首末序号范围。"""
        chosen: dict[str, list[tuple[int, int]]] = {}
        marquee_f = QRectF(view_rect)
        for ref in self.model.pages:
            page = self.items.get(ref.uid)
            if page is None:
                continue
            page_view = self.mapFromScene(page.sceneBoundingRect()).boundingRect()
            if not QRectF(page_view).intersects(marquee_f):
                continue
            layout = self._text_layout_for(page.ref)
            if layout.is_empty():
                continue
            selected: list[int] = []
            for char in layout.chars:
                # 字符矩形和选择框都在视口坐标里比较（已包含页面 /Rotate 与用户旋转）。
                p0 = self.mapFromScene(page.mapToScene(char.rect.topLeft()))
                p1 = self.mapFromScene(page.mapToScene(char.rect.bottomRight()))
                char_view = QRectF(QPointF(p0), QPointF(p1)).normalized()
                if marquee_f.intersects(char_view):
                    selected.append(int(char.index))
            if not selected:
                continue
            # 同一行被框到的字符通常连续；按连续 index 合并成范围，复制按阅读顺序拼接。
            ranges: list[tuple[int, int]] = []
            start = prev = selected[0]
            for index in selected[1:]:
                if index == prev + 1:
                    prev = index
                    continue
                ranges.append((start, prev))
                start = prev = index
            ranges.append((start, prev))
            chosen[ref.uid] = ranges
        return chosen

    def _finish_text_marquee(self, view_rect: QRect) -> None:
        """Alt 框选结束：只选中框选矩形覆盖到的字符（只选框内部分，不整块扩选）。"""
        chosen = self._text_chars_in_view_rect(view_rect)
        self._clear_text_selection(update=False)
        if not chosen:
            self.viewport().update()
            return
        self._text_objects = chosen
        for ref in self.model.pages:
            ranges = chosen.get(ref.uid)
            if not ranges:
                continue
            page = self.items.get(ref.uid)
            if page is not None:
                page.update()
        count_ranges = sum(len(v) for v in chosen.values())
        chars = len(self.selected_text())
        if chars:
            self.statusMessage.emit(
                f"已框选 {count_ranges} 段文本，共 {chars} 个字符（Ctrl+C 或右键复制）")
        self.viewport().update()

    def _alt_text_page(self, pos: QPoint) -> PageItem | None:
        """Alt 框选：鼠标下的页面有可提取文字（可选项）时返回该页。"""
        page = self._page_of(self.itemAt(pos))
        if page is None:
            return None
        layout = self._text_layout_for(page.ref)
        return None if layout.is_empty() else page

    def build_browse_context_menu(self, pos: QPoint) -> tuple[QMenu, dict]:
        """浏览模式右键菜单（拆出来便于自检菜单项可用状态）。"""
        hit = self._text_hit_at(pos) if (self._text_sel is None and not self._text_objects) else None
        has_sel = bool(self.selected_text())
        uid = ""
        if hit is not None:
            uid = hit[0].ref.uid
        elif self._text_objects:
            page = self._page_of(self.itemAt(pos))
            uid = (page.ref.uid if page is not None
                   else next(iter(self._text_objects.keys()), ""))
        elif self._text_sel is not None:
            uid = str(self._text_sel.get("uid", ""))
        else:
            page = self._page_of(self.itemAt(pos))
            if page is not None:
                uid = page.ref.uid
        layout = None
        if uid and uid in self.items:
            layout = self._text_layout_for(self.items[uid].ref)
        menu = QMenu(self)
        # V8.1.1：页面右键菜单第一项「标注」（单独一栏，下面分隔线与文字/签名操作分开）
        act_annot = menu.addAction("标注")
        if self.signature_count() > 0:
            # 工具不穿插：还有未应用的签名时不许进入标注
            act_annot.setEnabled(False)
            act_annot.setToolTip("还有未应用的签名：请先点签名条上的「应用签名」或「清除签名」，再进入标注")
        else:
            act_annot.setToolTip("进入标注：矩形 / 椭圆 / 箭头 / 文本浮在页面之上，不改原 PDF 内容")
        menu.addSeparator()
        act_copy = menu.addAction("复制")
        act_copy.setShortcut(QKeySequence.Copy)
        act_copy.setEnabled(has_sel)
        # V8：选中文本块内全部或部分文字后，右键「编辑」→ 原位编辑整个文本块
        act_edit = menu.addAction("编辑")
        edit_target = self._text_edit_block_selection()
        edit_blocked = self.text_edit_blocked_reason()
        if edit_target is None:
            act_edit.setEnabled(False)
            act_edit.setToolTip("先在同一个文本块内选中文字（全部或部分），再右键点「编辑」")
        elif edit_blocked:
            act_edit.setEnabled(False)
            act_edit.setToolTip(edit_blocked)
        else:
            act_edit.setEnabled(True)
            act_edit.setToolTip("在位编辑选中文字所在的文本块：可删改或增加文字，Ctrl+Enter 应用，Esc 取消")
        act_all = menu.addAction("全选本页文字")
        act_all.setEnabled(bool(layout is not None and not layout.is_empty()))
        act_clear = menu.addAction("取消选择")
        act_clear.setEnabled(self._text_sel is not None or bool(self._text_objects))
        menu.addSeparator()
        sig_paths = self._available_signature_paths()
        act_sig = menu.addAction("签名")
        sig_menu: QMenu | None = None
        sig_items: list[tuple[object, str]] = []
        if not sig_paths:
            act_sig.setEnabled(False)
            act_sig.setToolTip("尚未设置签名：请先在「编辑 → 设置签名...」里添加带透明通道的 PNG")
        elif self.annotation_count() > 0:
            # 工具不穿插：还有未应用的标注时不许置入签名
            act_sig.setEnabled(False)
            act_sig.setToolTip("还有未应用的标注：请先点「应用标注」或「清除标注」，再置入签名")
        elif len(sig_paths) == 1:
            act_sig.setToolTip("把签名 PNG 放到鼠标位置")
        else:
            # 多张签名：右键「签名」出下级菜单，按 PNG 文件名（去掉 .png）列出
            sig_menu = QMenu("签名", menu)
            for path in sig_paths:
                sub = sig_menu.addAction(signature_display_name(path))
                sub.setToolTip(path)
                sig_items.append((sub, path))
            act_sig.setMenu(sig_menu)
            act_sig.setToolTip(f"选择要置入的签名（共 {len(sig_paths)} 张）")
        actions = {"annot": act_annot,
                   "copy": act_copy, "edit": act_edit, "all": act_all, "clear": act_clear,
                   "signature": act_sig, "signature_menu": sig_menu,
                   "signature_items": sig_items, "uid": uid}
        return menu, actions

    def _context_choice(self, chosen, actions: dict, pos: QPoint) -> None:
        """执行浏览模式右键菜单的选择（拆出来便于自检子菜单动作）。"""
        if chosen is None:
            return
        if chosen is actions.get("annot"):
            self.annotRequested.emit()
        elif chosen is actions.get("copy"):
            self.copy_selected_text()
        elif chosen is actions.get("edit"):
            self.begin_text_edit()
        elif chosen is actions.get("all") and actions.get("uid"):
            self.select_all_text_on_page(actions["uid"])
        elif chosen is actions.get("clear"):
            self._clear_text_selection()
        else:
            chosen_path = ""
            if chosen is actions.get("signature"):
                paths = self._available_signature_paths()
                if len(paths) == 1:
                    chosen_path = paths[0]
            else:
                for act, path in actions.get("signature_items", []):
                    if chosen is act:
                        chosen_path = path
                        break
            if chosen_path:
                page = self._page_of(self.itemAt(pos))
                if page is None:
                    self.statusMessage.emit("请在 PDF 页面内右键使用「签名」")
                else:
                    local = page.mapFromScene(self.mapToScene(pos))
                    self.place_signature_at(page, local, chosen_path)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        if self.mode != "browse":
            super().contextMenuEvent(event)
            return
        if self._text_edit is not None:
            # 编辑框打开时右键：先按失焦规则结束这次编辑，不弹新菜单
            self._commit_text_edit(cancel_if_empty=True)
            event.accept()
            return
        pos = event.pos()
        menu, actions = self.build_browse_context_menu(pos)
        chosen = menu.exec(event.globalPos())
        self._context_choice(chosen, actions, pos)
        event.accept()

    # ------------------------------------------------------------------ #
    # 标密框
    # ------------------------------------------------------------------ #
    def mark_count(self) -> int:
        return sum(len(v) for v in self.marks.values())

    def _sync_boxes(self) -> None:
        for uid, item in self.items.items():
            wanted = self.marks.get(uid, []) if self.mode == "redact" else []
            boxes = item.boxes
            while len(boxes) > len(wanted):
                box = boxes.pop()
                if box is self.selected_box:
                    self.selected_box = None
                self._scene.removeItem(box)
            for index, rect in enumerate(wanted):
                if index < len(boxes):
                    boxes[index].set_rect(QRectF(rect), notify=False)
                else:
                    box = RedactBox(self, uid, QRectF(rect), item)
                    box.setParentItem(item)
                    box.setZValue(50)
                    boxes.append(box)

    def rotate_marks(self, uids: Iterable[str], delta: int) -> None:
        """页面要转 delta 度时，先把没应用的标密框一起转过去（坐标跟着页面走）。"""
        delta %= 360
        if delta not in (90, 180, 270):
            return
        for uid in list(uids):
            rects = self.marks.get(uid)
            ref = self.model.find(uid)
            if not rects or ref is None:
                continue
            w0, h0 = self.model.display_size(ref)

            def map_point(x: float, y: float) -> tuple[float, float]:
                if delta == 90:
                    return h0 - y, x
                if delta == 180:
                    return w0 - x, h0 - y
                return y, w0 - x

            moved = []
            for rect in rects:
                x0, y0, x1, y1 = rect.x(), rect.y(), rect.right(), rect.bottom()
                ax, ay = map_point(x0, y0)
                bx, by = map_point(x1, y1)
                moved.append(QRectF(ax, ay, bx - ax, by - ay).normalized())
            self.marks[uid] = moved

    def mark_changed(self, box: RedactBox) -> None:
        item = self.items.get(box.uid)
        if item is None:
            return
        try:
            index = item.boxes.index(box)
        except ValueError:
            return
        lst = self.marks.setdefault(box.uid, [])
        if index < len(lst):
            lst[index] = box.rect_pt()
        self.marksChanged.emit(self.mark_count())

    def _select_box(self, box: RedactBox | None) -> None:
        if self.selected_box is not None and self.selected_box is not box:
            self.selected_box.set_selected(False)
        self.selected_box = box
        if box is not None:
            box.set_selected(True)
        self.viewport().update()

    def delete_selected_box(self) -> bool:
        box = self.selected_box
        if box is None:
            return False
        item = self.items.get(box.uid)
        if item is None:
            return False
        try:
            index = item.boxes.index(box)
        except ValueError:
            return False
        lst = self.marks.get(box.uid, [])
        if 0 <= index < len(lst):
            lst.pop(index)
        self._select_box(None)
        self._sync_boxes()
        self.marksChanged.emit(self.mark_count())
        self.viewport().update()
        return True

    def clear_marks(self) -> None:
        self.marks.clear()
        self._select_box(None)
        self._sync_boxes()
        self.marksChanged.emit(0)
        self.viewport().update()

    def apply_marks(self) -> str:
        """把待应用的标密框真正抹除。返回给用户看的结果说明。"""
        pending = [r for r in self.model.pages if self.marks.get(r.uid)]
        if not pending:
            return "没有待应用的标密框"
        applied = 0
        raster = 0
        residual = 0
        problems: list[str] = []
        for ref in pending:
            rects = list(self.marks.get(ref.uid, []))
            if not rects:
                continue
            visual = [self._display_to_visual(ref, r) for r in rects]
            outcomes = self.model.apply_redactions(ref, visual)
            for outcome in outcomes:
                if outcome.ok:
                    applied += 1
                    raster += 1 if outcome.rasterized else 0
                    residual += 1 if outcome.residual else 0
                elif not outcome.too_small:
                    problems.append(outcome.reason)
            self.marks[ref.uid] = []
        self._select_box(None)
        self._sync_boxes()
        self.marksChanged.emit(0)
        self._schedule_render(0)
        self.viewport().update()

        text = f"已涂黑 {applied} 处（{len(pending)} 页）"
        if raster:
            text += f"，其中 {raster} 处整页栅格化"
        if residual:
            text += f"，{residual} 处含不可删除图案已黑块覆盖"
        if problems:
            text += "；问题：" + "、".join(problems[:3])
        return text

    def _display_to_visual(self, ref: PageRef,
                           rect: QRectF) -> tuple[float, float, float, float]:
        """显示坐标（含用户旋转）→ 页面视觉坐标（MuPDF page.rect 空间）。"""
        pw, ph = self.model.page_size(ref)
        rot = ref.rotate % 360

        def inv(u: float, v: float) -> tuple[float, float]:
            if rot == 90:
                return v, ph - u
            if rot == 180:
                return pw - u, ph - v
            if rot == 270:
                return pw - v, u
            return u, v

        x0, y0 = inv(rect.left(), rect.top())
        x1, y1 = inv(rect.right(), rect.bottom())
        return min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0)

    def _display_to_visual_point(self, ref: PageRef, x: float, y: float) -> tuple[float, float]:
        """显示坐标点（含用户旋转）→ 页面视觉坐标（page.rect 空间）。"""
        pw, ph = self.model.page_size(ref)
        rot = ref.rotate % 360
        if rot == 90:
            return y, ph - x
        if rot == 180:
            return pw - x, ph - y
        if rot == 270:
            return pw - y, x
        return x, y

    # ------------------------------------------------------------------ #
    # 标注（V5.2）：浮在页面上的矩形 / 椭圆 / 箭头 / 文本，不改原内容
    # ------------------------------------------------------------------ #
    def annotation_count(self) -> int:
        return sum(len(v) for uid, v in self.annotations.items() if uid in self.items)

    def set_annotation_style(self, shape: str | None = None, color: str | None = None,
                             width: float | None = None) -> None:
        if shape in ("rect", "ellipse", "arrow", "text"):
            self.annot_shape = shape
        if color:
            q = QColor(str(color))
            if q.isValid():
                self.annot_color = q.name()
        if width is not None:
            try:
                self.annot_width = max(ANNOT_WIDTH_MIN, min(ANNOT_WIDTH_MAX, float(width)))
            except (TypeError, ValueError):
                pass

    def _sync_annotations(self) -> None:
        removed_selected = False
        for uid, item in self.items.items():
            wanted = self.annotations.get(uid, []) if uid in self.items else []
            items = item.annotations
            while len(items) > len(wanted):
                ann_item = items.pop()
                if ann_item is self.selected_annotation:
                    self.selected_annotation = None
                    removed_selected = True
                # 先脱离父页面再移出场景，最后 deleteLater：避免 Python 包装对象与父项
                # 同时持有所有权导致撤销/删除时的二次释放崩溃
                ann_item.setParentItem(None)
                if ann_item.scene() is not None:
                    ann_item.scene().removeItem(ann_item)
                ann_item.deleteLater()
            for index, ann in enumerate(wanted):
                if index < len(items):
                    items[index].set_annotation(ann)
                else:
                    ann_item = AnnotationItem(self, uid, ann, item)
                    ann_item.setParentItem(item)
                    ann_item.setZValue(60)
                    items.append(ann_item)
        if removed_selected:
            self.annotationSelected.emit(None)

    def _select_annotation(self, ann_item: AnnotationItem | None) -> None:
        previous = self.selected_annotation
        if previous is not None and previous is not ann_item:
            previous.set_selected(False)
        self.selected_annotation = ann_item
        if ann_item is not None:
            ann_item.set_selected(True)
        self.viewport().update()
        if previous is not ann_item:
            self.annotationSelected.emit(ann_item)

    def clear_annotation_selection(self) -> None:
        """取消当前选中的标注（属性编辑条随之收起），仍在标注模式里。"""
        self._commit_annot_text()
        self._select_annotation(None)

    def update_selected_annotation(self, color: str | None = None, width: float | None = None,
                                   rotation: float | None = None, text: str | None = None,
                                   char_styles: list | None = None) -> bool:
        """原地修改当前选中的标注（颜色 / 粗细 / 旋转角 / 文本内容），用于选中后的属性编辑。"""
        ann_item = self.selected_annotation
        if ann_item is None:
            return False
        ann = ann_item.annotation()
        changed = False
        if color:
            q = QColor(str(color))
            if q.isValid() and q.name().upper() != ann.color.upper():
                ann.color = q.name().upper()
                changed = True
        if width is not None:
            try:
                w = max(ANNOT_WIDTH_MIN, min(ANNOT_WIDTH_MAX, round(float(width), 1)))
            except (TypeError, ValueError):
                w = None
            if w is not None and abs(w - float(ann.width)) > 0.001:
                ann.width = w
                changed = True
        if rotation is not None:
            try:
                r = norm_angle(float(rotation))
            except (TypeError, ValueError):
                r = None
            if r is not None and abs(r - norm_angle(ann.rotation)) > 0.01:
                ann.rotation = r
                changed = True
        if text is not None and ann.shape == "text":
            value = str(text)
            if value.strip() and value != ann.text:
                if char_styles is not None and len(char_styles) == len(value):
                    ann.char_styles = [dict(s) if isinstance(s, dict) else s for s in char_styles]
                    ann.text = value
                else:
                    ann.set_text(value)
                changed = True
        elif char_styles is not None and ann.shape == "text" and ann.text:
            if len(char_styles) == len(ann.text):
                ann.char_styles = [dict(s) if isinstance(s, dict) else s for s in char_styles]
                changed = True
        if changed:
            ann_item.set_annotation(ann)
            self.viewport().update()
            self.annotationEdited.emit()
            self.annotationsChanged.emit(self.annotation_count())
        return changed

    def format_selected_annotation_text(self, start: int | None = None, end: int | None = None,
                                        font: str | None = None, bold: bool | None = None,
                                        italic: bool | None = None) -> bool:
        """给选中文本标注的指定字符范围设置字体 / 粗体 / 斜体；范围为空表示整条。"""
        ann_item = self.selected_annotation
        if ann_item is None or ann_item.annotation().shape != "text":
            return False
        ann = ann_item.annotation()
        n = len(ann.text)
        if start is None or end is None:
            a, b = 0, n
        else:
            a, b = max(0, min(n, int(start))), max(0, min(n, int(end)))
            if a > b:
                a, b = b, a
        if not ann.apply_char_style(a, b, font=font, bold=bold, italic=italic):
            return False
        ann_item.set_annotation(ann)
        self.viewport().update()
        self.annotationEdited.emit()
        self.annotationsChanged.emit(self.annotation_count())
        return True

    def start_text_edit_for_selected(self) -> bool:
        """打开选中文本标注的内嵌编辑框（预填原内容，修改的是同一条标注）。"""
        ann_item = self.selected_annotation
        if ann_item is None or ann_item.annotation().shape != "text":
            return False
        self._begin_annot_text(ann_item.page, QPointF(0.0, 0.0), existing=ann_item)
        return True

    def delete_selected_annotation(self) -> bool:
        self._annot_transform = None
        ann_item = self.selected_annotation
        if ann_item is None:
            return False
        item = self.items.get(ann_item.uid)
        if item is None:
            return False
        try:
            index = item.annotations.index(ann_item)
        except ValueError:
            return False
        lst = self.annotations.get(ann_item.uid, [])
        if 0 <= index < len(lst):
            lst.pop(index)
        self._select_annotation(None)
        self._sync_annotations()
        self.annotationsChanged.emit(self.annotation_count())
        self.viewport().update()
        return True

    def clear_annotations(self) -> None:
        self._cancel_annot_text()
        self._annot_new = None
        self._annot_drag = None
        self._annot_transform = None
        self.annotations.clear()
        self._select_annotation(None)
        self._sync_annotations()
        self.annotationsChanged.emit(0)
        self.annotationEdited.emit()
        self.viewport().update()

    def undo_last_annotation(self) -> bool:
        """撤销最后一条还没应用的标注（Ctrl+Z 在标注模式下的第一优先）。"""
        self._annot_transform = None
        for ref in reversed(self.model.pages):
            lst = self.annotations.get(ref.uid)
            if lst:
                lst.pop()
                self._select_annotation(None)
                self._sync_annotations()
                self.annotationsChanged.emit(self.annotation_count())
                self.viewport().update()
                return True
        return False

    def drop_annotations(self, uids: Iterable[str]) -> None:
        removed = False
        for uid in list(uids):
            if self.annotations.pop(uid, None) is not None:
                removed = True
        if removed:
            self._select_annotation(None)
            self._sync_annotations()
            self.annotationsChanged.emit(self.annotation_count())
            self.viewport().update()

    def rotate_annotations(self, uids: Iterable[str], delta: int) -> None:
        """旋转页面时让还没应用的标注一起转过去（和标密框一致）。"""
        delta %= 360
        if delta not in (90, 180, 270):
            return
        changed = False
        for uid in list(uids):
            anns = self.annotations.get(uid)
            ref = self.model.find(uid)
            if not anns or ref is None:
                continue
            w0, h0 = self.model.display_size(ref)

            def map_point(x: float, y: float) -> tuple[float, float]:
                if delta == 90:
                    return h0 - y, x
                if delta == 180:
                    return w0 - x, h0 - y
                return y, w0 - x

            for ann in anns:
                old_rot = float(getattr(ann, "rotation", 0.0))
                if ann.shape == "text":
                    # 文本局部框保持水平，页面转了 delta 后：中心映射到新位置、
                    # 盒子自身只改朝向（+delta），局部框尺寸不变。
                    box = ann.bbox()
                    ncx, ncy = map_point(box.center().x(), box.center().y())
                    ann.x1 = ncx - box.width() / 2.0
                    ann.y1 = ncy - box.height() / 2.0
                    ann.rotation = norm_angle(old_rot + delta)
                    changed = True
                    continue
                if ann.shape in ("rect", "ellipse"):
                    ax, ay = map_point(ann.x1, ann.y1)
                    bx, by = map_point(ann.x2, ann.y2)
                    ann.x1, ann.y1 = min(ax, bx), min(ay, by)
                    ann.x2, ann.y2 = max(ax, bx), max(ay, by)
                else:
                    ann.x1, ann.y1 = map_point(ann.x1, ann.y1)
                    ann.x2, ann.y2 = map_point(ann.x2, ann.y2)
                # 矩形/椭圆/箭头坐标已按页面旋转映射，不能再叠角度
                ann.rotation = norm_angle(old_rot)
                changed = True
        if changed:
            self._sync_annotations()
            self.viewport().update()

    def _fit_annot_text_editor(self, editor: QPlainTextEdit) -> None:
        """内联标注输入框按实际行数自动增减高度，最多 200px（超出后内部滚动）。"""
        lines = max(1, editor.document().blockCount())
        line_h = QFontMetricsF(editor.font()).lineSpacing()
        height = int(round(lines * line_h + 14))
        editor.setFixedHeight(max(32, min(200, height)))

    def _begin_annot_text(self, page: PageItem, local: QPointF,
                          existing: AnnotationItem | None = None) -> None:
        """文本标注：在点击处弹出内嵌多行输入框，Enter 换行，Ctrl+Enter 确认，Esc 取消。

        点击别处（失焦）也会确认。existing 不为空时编辑这条已有文本（预填原内容、
        保留颜色/粗细/旋转），而不是新建。
        """
        self._commit_annot_text()
        if existing is not None:
            ann = existing.annotation()
            anchor = existing.map_local_to_page(existing.content_rect().topLeft())
            vp = self.mapFromScene(page.mapToScene(anchor))
            color = QColor(ann.color).name()
            text0 = ann.text
            uid = existing.uid
        else:
            vp = self.mapFromScene(page.mapToScene(local))
            color = QColor(self.annot_color).name()
            text0 = ""
            uid = page.ref.uid
        editor = QPlainTextEdit(self.viewport())
        font = QFont(editor.font())
        font.setPixelSize(14)
        editor.setFont(font)
        editor.setStyleSheet(
            f"QPlainTextEdit {{ background-color: #FFFFFF; border: 1.5px solid {color};"
            f" border-radius: 3px; padding: 2px 4px; color: #111111; font-size: 14px; }}")
        editor.setPlaceholderText("输入标注文字，Enter 换行，Ctrl+Enter 确认")
        editor.setToolTip("输入标注文字：Enter 换行，Ctrl+Enter 确认，Esc 取消；点击别处也会确认")
        editor.setLineWrapMode(QPlainTextEdit.NoWrap)
        editor.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        editor.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        editor.setFixedWidth(280)
        editor.setPlainText(text0)
        self._fit_annot_text_editor(editor)
        x = min(max(2, int(vp.x())), max(2, self.viewport().width() - 284))
        editor.move(x, max(2, int(vp.y()) - 6))
        editor.show()
        editor.setFocus(Qt.OtherFocusReason)
        if existing is not None:
            editor.selectAll()
        editor.textChanged.connect(lambda e=editor: self._fit_annot_text_editor(e))
        editor.installEventFilter(self)
        self._annot_text = {"uid": uid, "anchor": QPointF(local), "editor": editor,
                            "existing": existing}

    def _commit_annot_text(self, editor_only=None) -> None:
        state = self._annot_text
        if state is None:
            return
        if editor_only is not None and state["editor"] is not editor_only:
            return
        self._annot_text = None
        editor: QPlainTextEdit = state["editor"]
        text = editor.toPlainText().strip()
        try:
            editor.removeEventFilter(self)
        except Exception:  # noqa: BLE001
            pass
        editor.hide()
        editor.deleteLater()
        existing: AnnotationItem | None = state.get("existing")
        if existing is not None:
            # 编辑已有文本：非空才替换内容；清空等同取消，不删标注
            item = self.items.get(existing.uid)
            if text and item is not None and existing in item.annotations:
                ann = existing.annotation()
                if text != ann.text:
                    ann.set_text(text)
                    existing.set_annotation(ann)
                    self.viewport().update()
                    self.annotationEdited.emit()
                    self.annotationsChanged.emit(self.annotation_count())
        elif text:
            ann = Annotation("text", self.annot_color, self.annot_width,
                             state["anchor"].x(), state["anchor"].y(), text=text)
            self.annotations.setdefault(state["uid"], []).append(ann)
            self._sync_annotations()
            page_item = self.items.get(state["uid"])
            if page_item is not None and page_item.annotations:
                self._select_annotation(page_item.annotations[-1])
            self.annotationsChanged.emit(self.annotation_count())
        self.viewport().update()
        self.setFocus()

    def _cancel_annot_text(self) -> None:
        state = self._annot_text
        if state is None:
            return
        self._annot_text = None
        editor: QPlainTextEdit = state["editor"]
        try:
            editor.removeEventFilter(self)
        except Exception:  # noqa: BLE001
            pass
        editor.hide()
        editor.deleteLater()
        self.setFocus()

    def apply_annotations(self) -> str:
        """把待应用的标注叠加到 PDF 页面上方（原内容不动），之后可 Ctrl+Z 撤销。"""
        self._commit_annot_text()
        pending = [r for r in self.model.pages if self.annotations.get(r.uid)]
        if not pending:
            return "没有待应用的标注"
        total = 0
        pages = 0
        for ref in pending:
            specs: list[dict] = []
            for ann in list(self.annotations.get(ref.uid, [])):
                rotation = float(ann.rotation)
                if ann.shape == "text":
                    # 画布显示坐标含用户旋转（ref.rotate），PDF 页面视觉坐标不含；
                    # 文本是有向的，旋转角必须减去用户旋转角，导出的朝向和位置才对得上；
                    # 矩形/椭圆/箭头按对称性/端点映射已自动一致，不能再减。
                    rotation = norm_angle(rotation - float(ref.rotate % 360))
                spec: dict = {"shape": ann.shape, "color": ann.color, "width": ann.width,
                              "rotation": rotation}
                piv = ann.pivot()
                piv_v = self._display_to_visual_point(ref, piv.x(), piv.y())
                spec["pivot"] = piv_v
                if ann.shape in ("rect", "ellipse"):
                    x, y, w, h = self._display_to_visual(ref, ann.bbox())
                    spec["rect"] = (x, y, x + w, y + h)
                elif ann.shape == "arrow":
                    spec["p1"] = self._display_to_visual_point(ref, ann.x1, ann.y1)
                    spec["p2"] = self._display_to_visual_point(ref, ann.x2, ann.y2)
                elif ann.shape == "text":
                    # 文本在视觉坐标里的未旋转左上角锚点 = 视觉中心 - 半个文本盒
                    # （不能直接映射显示坐标的 x1,y1：那个点还差一个自身旋转 θ 的偏移）
                    spec["pos"] = (piv_v[0] + (ann.x1 - piv.x()),
                                   piv_v[1] + (ann.y1 - piv.y()))
                    spec["text"] = ann.text
                    spec["char_styles"] = ann.normalized_char_styles()
                specs.append(spec)
            applied = self.model.apply_annotations(ref, specs)
            if applied:
                total += applied
                pages += 1
                self.annotations[ref.uid] = []
        self._select_annotation(None)
        self._sync_annotations()
        self.annotationsChanged.emit(self.annotation_count())
        self._schedule_render(0)
        self.viewport().update()
        if total == 0:
            return "标注没有应用成功"
        return f"已应用标注 {total} 处（{pages} 页，叠加在原内容上方）"

    # ------------------------------------------------------------------ #
    # 签名（V6.2）：浏览模式右键置入带透明通道的 PNG，拖动/缩放/旋转，点应用才写入
    # ------------------------------------------------------------------ #
    SIG_MIN_PT = 8.0

    def set_signature_paths(self, paths: Iterable[str]) -> None:
        """设置可用签名图列表（signature 目录里的 PNG）；空/文件不存在的忽略。

        V7.1：这里只记录路径，不再把每张 PNG 全量解码成 QPixmap 预加载
        （之前启动时 35 张签名要解码 ~220ms 且常驻内存）；真正要显示时由
        _signature_pixmap_for 按需解码并缓存，坏图在置入时会提示“无法读取”。
        可用性由后台线程的 list_signature_files（校验 PNG 签名头/解码/透明通道）保证。
        """
        cleaned: list[str] = []
        for item in paths or []:
            value = str(item or "")
            if not value or not os.path.isfile(value) or value in cleaned:
                continue
            cleaned.append(value)
        self.signature_paths = sort_signature_paths(cleaned)
        self.signature_path = self.signature_paths[0] if self.signature_paths else ""
        # 已解码过的缓存保留，只丢掉已经不在列表里的
        self._signature_pixmaps = {path: self._signature_pixmaps[path]
                                   for path in self.signature_paths
                                   if path in self._signature_pixmaps}
        self.viewport().update()

    def set_signature_path(self, path: str) -> None:
        """兼容旧入口：设置单张签名 PNG；传空字符串清空可用签名列表。"""
        self.set_signature_paths([path] if path else [])

    def _available_signature_paths(self) -> list[str]:
        out: list[str] = []
        for path in list(self.signature_paths) or ([self.signature_path] if self.signature_path else []):
            if path and os.path.isfile(path) and path not in out:
                out.append(path)
        return sort_signature_paths(out)

    def _signature_pixmap_for(self, path: str) -> QPixmap:
        pixmap = self._signature_pixmaps.get(path)
        if pixmap is None or pixmap.isNull():
            pixmap = QPixmap(path)
            self._signature_pixmaps[path] = pixmap
        return pixmap

    def signature_available(self) -> bool:
        return bool(self._available_signature_paths())

    def signature_count(self) -> int:
        return sum(len(v) for uid, v in self.signatures.items() if uid in self.items)

    def _sync_signatures(self) -> None:
        removed_selected = False
        for uid, item in self.items.items():
            wanted = self.signatures.get(uid, []) if uid in self.items else []
            items = item.signatures
            while len(items) > len(wanted):
                sig_item = items.pop()
                if sig_item is self.selected_signature:
                    self.selected_signature = None
                    removed_selected = True
                sig_item.setParentItem(None)
                if sig_item.scene() is not None:
                    sig_item.scene().removeItem(sig_item)
                sig_item.deleteLater()
            for index, sig in enumerate(wanted):
                if index < len(items):
                    items[index].set_signature(sig)
                else:
                    sig_item = SignatureItem(self, uid, sig, item,
                                             self._signature_pixmap_for(sig.image_path))
                    sig_item.setParentItem(item)
                    sig_item.setZValue(70)
                    items.append(sig_item)
                items[index].setVisible(self.mode == "browse")
        if self.selected_signature is not None and self.selected_signature.uid not in self.items:
            self.selected_signature = None
            removed_selected = True
        if removed_selected:
            self.viewport().update()

    def _select_signature(self, sig_item: SignatureItem | None) -> None:
        previous = self.selected_signature
        if previous is not None and previous is not sig_item:
            previous.set_selected(False)
        self.selected_signature = sig_item
        if sig_item is not None:
            sig_item.set_selected(True)
        self.viewport().update()

    def clear_signature_selection(self) -> None:
        self._sig_drag = None
        self._sig_transform = None
        self._select_signature(None)
        self.viewport().update()

    def _signature_at_scene(self, scene_pos: QPointF) -> SignatureItem | None:
        for candidate in self.scene().items(scene_pos):
            if isinstance(candidate, SignatureItem) and candidate.isVisible():
                return candidate
        return None

    def place_signature_at(self, page: PageItem, local: QPointF,
                           image_path: str | None = None) -> bool:
        """把指定签名 PNG 放到页面本地坐标 local 附近（居中，自动限制在页面内）。"""
        if self.mode == "crop":
            self.statusMessage.emit("裁剪还没完成：请先点「应用裁剪」或退出裁剪，再置入签名")
            return False
        if self.annotation_count() > 0:
            self.statusMessage.emit("还有未应用的标注：请先点「应用标注」或「清除标注」，再置入签名")
            return False
        available = self._available_signature_paths()
        if image_path is None:
            if not available:
                self.statusMessage.emit("尚未设置签名：请在「编辑 → 设置签名...」里添加带透明通道的 PNG")
                return False
            image_path = self.signature_path if self.signature_path in available else available[0]
        image_path = str(image_path or "")
        if not image_path or not os.path.isfile(image_path):
            self.statusMessage.emit("签名图片不存在或已被移除，请重新设置签名")
            return False
        pixmap = self._signature_pixmap_for(image_path)
        if pixmap.isNull():
            self.statusMessage.emit("签名图片无法读取，请重新设置签名")
            return False
        bounds = page.page_rect_pt()
        pw, ph = pixmap.width(), pixmap.height()
        if pw <= 0 or ph <= 0:
            return False
        # 默认宽度占页面宽度约 28%，限制最大宽度/高度，保持原图比例
        width = min(bounds.width() * 0.28, 260.0)
        height = width * ph / pw
        max_h = bounds.height() * 0.25
        if height > max_h:
            height = max_h
            width = height * pw / ph
        width = max(16.0, min(width, bounds.width()))
        height = max(16.0, min(height, bounds.height()))
        cx, cy = local.x(), local.y()
        x1 = max(bounds.left(), min(cx - width / 2.0, bounds.right() - width))
        y1 = max(bounds.top(), min(cy - height / 2.0, bounds.bottom() - height))
        sig = Signature(image_path, x1, y1, x1 + width, y1 + height, 0.0)
        self._clear_text_selection()
        self.signatures.setdefault(page.ref.uid, []).append(sig)
        self._sync_signatures()
        if page.signatures:
            self._select_signature(page.signatures[-1])
        self.signaturesChanged.emit(self.signature_count())
        self.statusMessage.emit(
            "已放置签名：拖动移动 · 拖四角/边等比例缩放（按住 Shift 自由缩放）· 拖圆形手柄旋转 · Del 删除 · 点「应用签名」写入")
        self.viewport().update()
        return True

    def delete_selected_signature(self) -> bool:
        self._sig_transform = None
        self._sig_drag = None
        sig_item = self.selected_signature
        if sig_item is None:
            return False
        item = self.items.get(sig_item.uid)
        if item is None:
            return False
        try:
            index = item.signatures.index(sig_item)
        except ValueError:
            return False
        lst = self.signatures.get(sig_item.uid, [])
        if 0 <= index < len(lst):
            lst.pop(index)
        self._select_signature(None)
        self._sync_signatures()
        self.signaturesChanged.emit(self.signature_count())
        self.viewport().update()
        return True

    def clear_signatures(self) -> None:
        self._sig_drag = None
        self._sig_transform = None
        self.signatures.clear()
        self._select_signature(None)
        self._sync_signatures()
        self.signaturesChanged.emit(0)
        self.viewport().update()

    def rotate_signatures(self, uids: Iterable[str], delta: int) -> None:
        """旋转页面时让还没应用的签名一起转过去（中心跟随、朝向 += delta）。"""
        delta %= 360
        if delta not in (90, 180, 270):
            return
        changed = False
        for uid in list(uids):
            sigs = self.signatures.get(uid)
            ref = self.model.find(uid)
            if not sigs or ref is None:
                continue
            w0, h0 = self.model.display_size(ref)

            def map_point(x: float, y: float) -> tuple[float, float]:
                if delta == 90:
                    return h0 - y, x
                if delta == 180:
                    return w0 - x, h0 - y
                return y, w0 - x

            new_sigs: list[Signature] = []
            for sig in sigs:
                box = sig.bbox()
                ncx, ncy = map_point(box.center().x(), box.center().y())
                ns = sig.clone()
                ns.x1 = ncx - box.width() / 2.0
                ns.y1 = ncy - box.height() / 2.0
                ns.x2 = ncx + box.width() / 2.0
                ns.y2 = ncy + box.height() / 2.0
                ns.rotation = norm_angle(float(ns.rotation) + delta)
                new_sigs.append(ns)
                changed = True
            self.signatures[uid] = new_sigs
        if changed:
            self._sync_signatures()
            self.viewport().update()

    def apply_signatures(self) -> str:
        """把待应用的签名图片写入页面（叠加在内容上方，保留透明），可撤销。"""
        self._sig_drag = None
        self._sig_transform = None
        pending = [r for r in self.model.pages if self.signatures.get(r.uid)]
        if not pending:
            return "没有待应用的签名"
        total = 0
        pages = 0
        for ref in pending:
            specs: list[dict] = []
            for sig in list(self.signatures.get(ref.uid, [])):
                x, y, w, h = self._display_to_visual(ref, sig.bbox())
                piv = sig.pivot()
                piv_v = self._display_to_visual_point(ref, piv.x(), piv.y())
                rotation = norm_angle(float(sig.rotation) - float(ref.rotate % 360))
                specs.append({
                    "shape": "image",
                    "image_path": sig.image_path,
                    "rect": (x, y, x + w, y + h),
                    "pivot": piv_v,
                    "rotation": rotation,
                })
            applied = self.model.apply_signatures(ref, specs)
            if applied:
                total += applied
                pages += 1
                self.signatures[ref.uid] = []
                self.signatureCommitted.emit(int(ref.doc_id))
        self._select_signature(None)
        self._sync_signatures()
        self.signaturesChanged.emit(self.signature_count())
        self._schedule_render(0)
        self.viewport().update()
        if total == 0:
            return "签名没有应用成功"
        return f"已应用签名 {total} 处（{pages} 页，叠加在原内容上方）"

    def _commit_signature(self, page: PageItem, item: SignatureItem,
                          new_sig: Signature) -> None:
        """把新的签名几何同时写回待应用列表和图元（总是用新对象，避免原地改几何）。"""
        lst = self.signatures.get(item.uid)
        if lst is not None:
            try:
                index = page.signatures.index(item)
            except ValueError:
                index = -1
            if 0 <= index < len(lst):
                lst[index] = new_sig
        item.set_signature(new_sig)
        self.viewport().update()

    def _drag_signature_move(self, pos: QPoint) -> None:
        state = self._sig_drag
        if not state:
            return
        page: PageItem = state["page"]
        local = page.mapFromScene(self.mapToScene(pos))
        press: QPointF = state["press"]
        origin: Signature = state["origin"]
        dx, dy = local.x() - press.x(), local.y() - press.y()
        bounds = page.page_rect_pt()
        bbox = origin.visual_bbox()
        if bbox.width() <= bounds.width():
            dx = max(bounds.left() - bbox.left(), min(dx, bounds.right() - bbox.right()))
        else:
            dx = bounds.center().x() - bbox.center().x()
        if bbox.height() <= bounds.height():
            dy = max(bounds.top() - bbox.top(), min(dy, bounds.bottom() - bbox.bottom()))
        else:
            dy = bounds.center().y() - bbox.center().y()
        moved = origin.clone()
        moved.translate(dx, dy)
        self._commit_signature(page, state["item"], moved)

    def _aspect_locked_signature_box(self, qx: float, qy: float, handle: str,
                                     left: float, top: float, right: float, bottom: float,
                                     rotation: float, page: PageItem) -> tuple[float, float, float, float]:
        """默认的等比例缩放：四角手柄锚定对角、边手柄锚定对边中点，横纵严格保持原图比例。"""
        w0 = max(self.SIG_MIN_PT, right - left)
        h0 = max(self.SIG_MIN_PT, bottom - top)
        min_scale = max(self.SIG_MIN_PT / w0, self.SIG_MIN_PT / h0)
        horiz = "e" if "e" in handle else ("w" if "w" in handle else "")
        vert = "s" if "s" in handle else ("n" if "n" in handle else "")
        unrotated = abs(norm_angle(rotation)) < 0.01
        max_scale: float | None = None
        bounds = page.page_rect_pt() if unrotated else None

        if horiz and vert:
            # 角手柄：锚定对角；以相对变化更大的轴为准，保证拖任意方向都跟手、不卡死
            anchor_x = left if horiz == "e" else right
            anchor_y = top if vert == "s" else bottom
            want_w = (qx - anchor_x) if horiz == "e" else (anchor_x - qx)
            want_h = (qy - anchor_y) if vert == "s" else (anchor_y - qy)
            sx = want_w / w0
            sy = want_h / h0
            scale = sx if abs(sx - 1.0) >= abs(sy - 1.0) else sy
            if bounds is not None:
                max_w = (bounds.right() - anchor_x) if horiz == "e" else (anchor_x - bounds.left())
                max_h = (bounds.bottom() - anchor_y) if vert == "s" else (anchor_y - bounds.top())
                if max_w > 0 and max_h > 0:
                    max_scale = min(max_w / w0, max_h / h0)
            scale = max(min_scale, scale)
            if max_scale is not None:
                scale = min(scale, max(min_scale, max_scale))
            nw, nh = w0 * scale, h0 * scale
            nl = anchor_x if horiz == "e" else anchor_x - nw
            nt = anchor_y if vert == "s" else anchor_y - nh
            return nl, nt, nl + nw, nt + nh
        if horiz:
            # 左右边手柄：对边固定，竖直方向围绕中心线等比例长高/变矮
            anchor_x = left if horiz == "e" else right
            cy = (top + bottom) / 2.0
            want_w = (qx - anchor_x) if horiz == "e" else (anchor_x - qx)
            scale = want_w / w0
            if bounds is not None:
                max_w = (bounds.right() - anchor_x) if horiz == "e" else (anchor_x - bounds.left())
                max_h = 2.0 * min(cy - bounds.top(), bounds.bottom() - cy)
                if max_w > 0 and max_h > 0:
                    max_scale = min(max_w / w0, max_h / h0)
            scale = max(min_scale, scale)
            if max_scale is not None:
                scale = min(scale, max(min_scale, max_scale))
            nw, nh = w0 * scale, h0 * scale
            nl = anchor_x if horiz == "e" else anchor_x - nw
            nt = cy - nh / 2.0
            return nl, nt, nl + nw, nt + nh
        # 上下边手柄：对边固定，水平方向围绕中心线等比例变宽/变窄
        anchor_y = top if vert == "s" else bottom
        cx = (left + right) / 2.0
        want_h = (qy - anchor_y) if vert == "s" else (anchor_y - qy)
        scale = want_h / h0
        if bounds is not None:
            max_h = (bounds.bottom() - anchor_y) if vert == "s" else (anchor_y - bounds.top())
            max_w = 2.0 * min(cx - bounds.left(), bounds.right() - cx)
            if max_w > 0 and max_h > 0:
                max_scale = min(max_w / w0, max_h / h0)
        scale = max(min_scale, scale)
        if max_scale is not None:
            scale = min(scale, max(min_scale, max_scale))
        nw, nh = w0 * scale, h0 * scale
        nt = anchor_y if vert == "s" else anchor_y - nh
        nl = cx - nw / 2.0
        return nl, nt, nl + nw, nt + nh

    def _drag_signature_transform(self, pos: QPoint, free: bool = False) -> None:
        state = self._sig_transform
        if not state:
            return
        page: PageItem = state["page"]
        local = page.mapFromScene(self.mapToScene(pos))
        kind = state["kind"]
        item: SignatureItem = state["item"]
        origin: Signature = state["origin"]
        new_sig = origin.clone()
        if kind == "rotate":
            piv: QPointF = state["pivot"]
            angle = math.degrees(math.atan2(local.y() - piv.y(), local.x() - piv.x()))
            new_sig.rotation = norm_angle(origin.rotation + angle - state["start_angle"])
        else:
            c = origin.pivot()
            th = origin.rotation
            qx, qy = rotate_xy(local.x(), local.y(), c.x(), c.y(), -th)
            b = origin.bbox()
            left, top, right, bottom = b.left(), b.top(), b.right(), b.bottom()
            unrotated = abs(norm_angle(th)) < 0.01
            if unrotated:
                bounds = page.page_rect_pt()
                qx = max(bounds.left(), min(qx, bounds.right()))
                qy = max(bounds.top(), min(qy, bounds.bottom()))
            handle = state["handle"]
            if not free:
                # 默认锁横纵比例；按住 Shift 时才走下面的自由缩放分支
                left, top, right, bottom = self._aspect_locked_signature_box(
                    qx, qy, handle, left, top, right, bottom, th, page)
            else:
                if "w" in handle:
                    left = min(qx, right - self.SIG_MIN_PT)
                if "e" in handle:
                    right = max(qx, left + self.SIG_MIN_PT)
                if "n" in handle:
                    top = min(qy, bottom - self.SIG_MIN_PT)
                if "s" in handle:
                    bottom = max(qy, top + self.SIG_MIN_PT)
                if unrotated:
                    bounds = page.page_rect_pt()
                    if left < bounds.left():
                        left = bounds.left()
                    if right > bounds.right():
                        right = bounds.right()
                    if top < bounds.top():
                        top = bounds.top()
                    if bottom > bounds.bottom():
                        bottom = bounds.bottom()
            w = max(self.SIG_MIN_PT, right - left)
            h = max(self.SIG_MIN_PT, bottom - top)
            ncx, ncy = rotate_xy((left + right) / 2.0, (top + bottom) / 2.0,
                                 c.x(), c.y(), th)
            new_sig.x1, new_sig.y1 = ncx - w / 2.0, ncy - h / 2.0
            new_sig.x2, new_sig.y2 = ncx + w / 2.0, ncy + h / 2.0
        self._commit_signature(page, item, new_sig)

    # ------------------------------------------------------------------ #
    # 模式
    # ------------------------------------------------------------------ #
    def set_mode(self, mode: str, focus_uid: str | None = None) -> None:
        if mode != self.mode:
            self._cancel_text_edit()
        if mode == self.mode:
            if mode == "redact" and focus_uid:
                self.current_uid = focus_uid
                self.select([focus_uid])
                self.ensure_visible(focus_uid)
            return
        previous = self.mode
        if mode != "browse":
            # 文字选区只在浏览模式有效；进入涂黑/标注/填写/裁剪前清掉
            self._clear_text_selection()
            self._hover_text = False
        if previous == "crop" or mode != "crop":
            self._crop_drag = None
            self._crop_rect = None
            self.crop_uid = ""
        if previous == "form":
            self._clear_form_overlays()
        if previous == "annot":
            self._cancel_annot_text()
            self._annot_new = None
            self._annot_drag = None
            self._annot_transform = None
            self._select_annotation(None)
        if mode != "browse":
            self._sig_drag = None
            self._sig_transform = None
            self._select_signature(None)
        self.mode = mode
        if mode == "redact":
            uid = focus_uid or self.current_uid
            if not uid or uid not in self.items:
                uid = self.model.pages[0].uid if self.model.pages else ""
            if uid:
                self.current_uid = uid
                self.select([uid])
                self._sync_boxes()
                # 保持当前缩放和滚动位置：不强行缩放到整页，避免视野跳走。
                # 只在那一页完全离开视口时才滚过去。
                self.ensure_visible(uid)
            self._set_cursor(Qt.CrossCursor)
        elif mode == "form":
            uid = focus_uid or self.current_uid
            if not uid or uid not in self.items:
                uid = self.model.pages[0].uid if self.model.pages else ""
            if uid:
                self.current_uid = uid
                self.select([uid])
                self.ensure_visible(uid)
            self._sync_boxes()
            self._build_form_overlays()
            self._set_cursor(Qt.ArrowCursor)
            self._focus_first_form_field(uid)
        elif mode == "annot":
            uid = focus_uid or self.current_uid
            if not uid or uid not in self.items:
                uid = self.model.pages[0].uid if self.model.pages else ""
            if uid:
                self.current_uid = uid
                self.select([uid])
                self.ensure_visible(uid)
            self._sync_boxes()
            self._sync_annotations()
            self._set_cursor(Qt.CrossCursor)
        elif mode == "crop":
            uid = focus_uid or self.current_uid
            if not uid or uid not in self.items:
                uid = self.model.pages[0].uid if self.model.pages else ""
            if uid:
                self.current_uid = uid
                self.crop_uid = uid
                self.select([uid])
                self.ensure_visible(uid)
                page = self.items.get(uid)
                self._crop_rect = page.page_rect_pt() if page is not None else None
            self._sync_boxes()
            self._set_cursor(Qt.CrossCursor)
        else:
            self._select_box(None)
            self._select_annotation(None)
            self._sync_boxes()
            self._sync_annotations()
            self._set_cursor(Qt.ArrowCursor)
        self._sync_signatures()
        self._vis = None
        self.modeChanged.emit(self.mode)
        self.viewport().update()

    # ------------------------------------------------------------------ #
    # 裁剪（V6.5）：Word 式裁剪框——四角 + 四边手柄，应用后收窄当前页 CropBox
    # ------------------------------------------------------------------ #
    def _crop_page(self) -> PageItem | None:
        if not self.crop_uid:
            return None
        return self.items.get(self.crop_uid)

    def reset_crop_rect(self) -> None:
        page = self._crop_page()
        if page is None:
            self._crop_rect = None
            return
        self._crop_rect = page.page_rect_pt()
        self._crop_drag = None
        self.viewport().update()

    def set_crop_rect(self, rect: QRectF) -> None:
        """设置当前页裁剪框（页面本地显示坐标 pt），夹在页面范围内。"""
        page = self._crop_page()
        if page is None:
            return
        bounds = page.page_rect_pt()
        r = QRectF(rect).normalized().intersected(bounds)
        if r.width() < MIN_CROP_PT:
            r.setWidth(min(MIN_CROP_PT, bounds.width()))
        if r.height() < MIN_CROP_PT:
            r.setHeight(min(MIN_CROP_PT, bounds.height()))
        self._crop_rect = r
        self.viewport().update()

    def _crop_view_rect(self) -> QRectF | None:
        page = self._crop_page()
        if page is None or self._crop_rect is None:
            return None
        p0 = self.mapFromScene(page.mapToScene(self._crop_rect.topLeft()))
        p1 = self.mapFromScene(page.mapToScene(self._crop_rect.bottomRight()))
        return QRectF(QPointF(p0), QPointF(p1)).normalized()

    def _crop_handle_positions(self) -> dict[str, QPointF]:
        r = self._crop_view_rect()
        if r is None:
            return {}
        cx, cy = r.center().x(), r.center().y()
        return {
            "tl": r.topLeft(), "t": QPointF(cx, r.top()), "tr": r.topRight(),
            "r": QPointF(r.right(), cy), "br": r.bottomRight(),
            "b": QPointF(cx, r.bottom()), "bl": r.bottomLeft(),
            "l": QPointF(r.left(), cy),
            "move": QPointF(cx, cy),
        }

    def crop_hit_handle(self, view_pos: QPoint) -> str | None:
        """视口坐标落在哪个裁剪手柄/框内：四角/四边优先，其次框内移动。"""
        if self.mode != "crop":
            return None
        positions = self._crop_handle_positions()
        if not positions:
            return None
        p = QPointF(view_pos)
        r = CROP_HANDLE_PX
        for name in ("tl", "tr", "br", "bl"):
            h = positions[name]
            if abs(p.x() - h.x()) <= r and abs(p.y() - h.y()) <= r:
                return name
        for name in ("t", "r", "b", "l"):
            h = positions[name]
            if abs(p.x() - h.x()) <= r and abs(p.y() - h.y()) <= r:
                return name
        rect = self._crop_view_rect()
        if rect is not None and rect.contains(p):
            return "move"
        return None

    def _update_crop_hover(self, pos: QPoint) -> None:
        if self.mode != "crop":
            return
        handle = self.crop_hit_handle(pos)
        if handle == "tl" or handle == "br":
            cursor = Qt.SizeFDiagCursor
        elif handle == "tr" or handle == "bl":
            cursor = Qt.SizeBDiagCursor
        elif handle == "l" or handle == "r":
            cursor = Qt.SizeHorCursor
        elif handle == "t" or handle == "b":
            cursor = Qt.SizeVerCursor
        elif handle == "move":
            cursor = Qt.SizeAllCursor
        else:
            cursor = Qt.CrossCursor
        self._set_cursor(cursor)

    def _drag_crop(self, pos: QPoint) -> None:
        state = self._crop_drag
        if not state:
            return
        page: PageItem = state.get("page") or self._crop_page()
        if page is None:
            return
        local = page.mapFromScene(self.mapToScene(pos))
        origin: QRectF = state["origin"]
        handle = str(state.get("handle") or "")
        bounds = page.page_rect_pt()
        if handle == "move":
            press = state["press"]
            dx = local.x() - press.x()
            dy = local.y() - press.y()
            rect = QRectF(origin).translated(dx, dy)
            if rect.left() < bounds.left():
                rect.moveLeft(bounds.left())
            if rect.top() < bounds.top():
                rect.moveTop(bounds.top())
            if rect.right() > bounds.right():
                rect.moveRight(bounds.right())
            if rect.bottom() > bounds.bottom():
                rect.moveBottom(bounds.bottom())
            self._crop_rect = rect
            self.viewport().update()
            return
        x0, y0 = origin.left(), origin.top()
        x1, y1 = origin.right(), origin.bottom()
        if handle in ("tl", "l", "bl"):
            x0 = min(local.x(), x1 - MIN_CROP_PT)
        if handle in ("tr", "r", "br"):
            x1 = max(local.x(), x0 + MIN_CROP_PT)
        if handle in ("tl", "t", "tr"):
            y0 = min(local.y(), y1 - MIN_CROP_PT)
        if handle in ("bl", "b", "br"):
            y1 = max(local.y(), y0 + MIN_CROP_PT)
        x0 = max(bounds.left(), min(x0, bounds.right() - MIN_CROP_PT))
        y0 = max(bounds.top(), min(y0, bounds.bottom() - MIN_CROP_PT))
        x1 = max(x0 + MIN_CROP_PT, min(x1, bounds.right()))
        y1 = max(y0 + MIN_CROP_PT, min(y1, bounds.bottom()))
        self._crop_rect = QRectF(x0, y0, x1 - x0, y1 - y0)
        self.viewport().update()

    def _crop_pending_overlays(self, uid: str, new_w: float, new_h: float) -> None:
        """裁剪后待应用的涂黑框/标注/签名保持原位不动，超出新页面范围的部分直接裁掉。

        裁剪前已放置的组件按页面显示坐标固定下来：不跟随裁剪平移，坐标也不改；
        裁剪只决定新页面的可见范围（0..new_w, 0..new_h）：
        - 涂黑框与页面取交集（落在页面外的部分被裁掉）；
        - 标注/签名不改变几何，只保留还有部分落在新页面内的（绘制时按页面范围裁剪，
          应用时叠加页本身也只覆盖当前可见页，超出部分自然不可见）。
        """
        bounds = QRectF(0.0, 0.0, float(new_w), float(new_h))

        def has_overlap(rect: QRectF) -> bool:
            inter = QRectF(rect).normalized().intersected(bounds)
            return inter.width() > 0.5 and inter.height() > 0.5

        marks = self.marks.get(uid)
        if marks:
            kept_marks: list[QRectF] = []
            for m in marks:
                r = QRectF(m).normalized().intersected(bounds)
                if r.width() >= 2.0 and r.height() >= 2.0:
                    kept_marks.append(r)
            self.marks[uid] = kept_marks

        anns = self.annotations.get(uid)
        if anns:
            kept_anns = [ann for ann in anns if has_overlap(ann.visual_bbox())]
            if len(kept_anns) != len(anns) and self.selected_annotation is not None:
                if self.selected_annotation.uid == uid:
                    self._select_annotation(None)
            self.annotations[uid] = kept_anns

        sigs = self.signatures.get(uid)
        if sigs:
            kept_sigs = [sig for sig in sigs if has_overlap(sig.visual_bbox())]
            if len(kept_sigs) != len(sigs) and self.selected_signature is not None:
                if self.selected_signature.uid == uid:
                    self._select_signature(None)
            self.signatures[uid] = kept_sigs

    def apply_crop(self) -> tuple[bool, str]:
        """把当前页裁剪框应用到 PDF（只改当前页 CropBox），成功后退出裁剪模式。"""
        page = self._crop_page()
        if page is None or self._crop_rect is None:
            return False, "没有可裁剪的页面"
        bounds = page.page_rect_pt()
        rect = QRectF(self._crop_rect).normalized().intersected(bounds)
        if rect.width() < MIN_CROP_PT or rect.height() < MIN_CROP_PT:
            return False, "裁剪范围太小，请拖动手柄调整后再应用"
        if (abs(rect.left() - bounds.left()) < 0.5 and abs(rect.top() - bounds.top()) < 0.5
                and abs(rect.right() - bounds.right()) < 0.5
                and abs(rect.bottom() - bounds.bottom()) < 0.5):
            return False, "裁剪范围与当前页面相同，请拖动手柄调整后再应用"
        x, y, w, h = self._display_to_visual(page.ref, rect)
        ok = self.model.crop_page(page.ref, (x, y, x + w, y + h))
        if not ok:
            return False, "裁剪没有生效（范围相同或过小）"
        uid = page.ref.uid
        self._crop_pending_overlays(uid, rect.width(), rect.height())
        self.rebuild()
        self.set_mode("browse")
        self.ensure_visible(uid)
        return True, "已裁剪当前页面（Ctrl+Z 可撤销）"

    # ------------------------------------------------------------------ #
    # 填写表单（V5）
    # ------------------------------------------------------------------ #
    def _visual_to_display_rect(self, ref: PageRef,
                                rect: tuple[float, float, float, float]) -> QRectF:
        """表单字段的视觉坐标（page.rect 空间）→ 页面条目的显示坐标（叠加用户旋转）。"""
        pw, ph = self.model.page_size(ref)
        rot = ref.rotate % 360
        u0, v0, u1, v1 = rect

        def mp(u: float, v: float) -> tuple[float, float]:
            if rot == 90:
                return ph - v, u
            if rot == 180:
                return pw - u, ph - v
            if rot == 270:
                return v, pw - u
            return u, v

        ax, ay = mp(u0, v0)
        bx, by = mp(u1, v1)
        return QRectF(min(ax, bx), min(ay, by), abs(bx - ax), abs(by - ay))

    def _form_widget_style(self, pixel: float, multiline: bool) -> str:
        """填写模式的内嵌输入框样式。

        背景必须是不透明纯色：画布底图里带着原 PDF 的表单默认外观（如合计栏的
        “¥ 0.00”），半透明输入框会把它透出来和用户输入的数字叠在一起（V5.0.2）。
        """
        cls = "QPlainTextEdit" if multiline else "QLineEdit"
        return (
            f"{cls} {{ background-color: #FFFFFF; border: 1.5px solid #2F7BF6;"
            f" border-radius: 3px; padding: 0px 3px; margin: 0px; color: #111111;"
            f" font-size: {pixel:.1f}px; selection-background-color: #2F7BF6;"
            f" selection-color: #FFFFFF; }}"
            f"{cls}:hover {{ background-color: #F3F8FF; }}"
            f"{cls}:focus {{ background-color: #FFFFFF; border: 2px solid #1F5FD0;"
            f" color: #000000; }}"
        )

    def _build_form_overlays(self) -> None:
        """进入填写模式时（重新）搭建所有页的内嵌输入框与复选框状态。"""
        self._form_fields = {}
        self._form_proxies = {}
        self._form_widget_index = {}
        self._form_checked = {}
        self._form_hover_check = None
        for ref in self.model.pages:
            item = self.items.get(ref.uid)
            if item is None:
                continue
            try:
                fields = list(self.model.form_fields(ref))
            except Exception:  # noqa: BLE001
                fields = []
            self._form_fields[ref.uid] = fields
            # 读一次该文档的自动计算规则（合计等字段的 /AA /C JS 脚本）
            if ref.doc_id not in self._form_calc_rules:
                self._form_calc_rules[ref.doc_id] = []
                try:
                    doc = self.model.doc_of(ref)
                    if doc is not None:
                        self._form_calc_rules[ref.doc_id] = pdfcore.form_calculations(doc)
                except Exception:  # noqa: BLE001
                    self._form_calc_rules[ref.doc_id] = []
            proxies: dict[int, QGraphicsProxyWidget] = {}
            for field in fields:
                if not field.editable:
                    continue
                if field.kind == "checkbox":
                    self._form_checked[int(field.xref)] = bool(field.value)
                elif field.kind == "text":
                    rect = self._visual_to_display_rect(ref, field.rect)
                    widget = QLineEdit()
                    height = max(1.0, rect.height())
                    if field.multiline:
                        pixel = max(7.0, min(10.5, height * 0.14))
                        widget.deleteLater()
                        widget = QPlainTextEdit()
                        widget.setPlainText(str(field.value or ""))
                        widget.setTabChangesFocus(True)
                        widget.setLineWrapMode(QPlainTextEdit.WidgetWidth)
                        widget.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                        widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                        widget.document().setDocumentMargin(1.0)
                        hint = "Ctrl+Enter 跳到下一项"
                    else:
                        pixel = max(6.5, min(11.5, height * 0.48))
                        widget.setText(str(field.value or ""))
                        if field.maxlen and field.maxlen > 0:
                            widget.setMaxLength(int(field.maxlen))
                        hint = "Enter 跳到下一项"
                    widget.setStyleSheet(self._form_widget_style(pixel, field.multiline))
                    widget.setToolTip(f"{field.label}（{hint}，Esc 退出填写）")
                    widget.setProperty("pmFieldXref", int(field.xref))
                    widget.installEventFilter(self)
                    widget.textChanged.connect(lambda *_: self._on_form_text_edited())
                    if not field.multiline:
                        widget.returnPressed.connect(
                            lambda u=ref.uid, x=int(field.xref): self._focus_form_relative(u, x, 1))
                    proxy = QGraphicsProxyWidget(item)
                    proxy.setWidget(widget)
                    proxy.setPos(rect.topLeft())
                    proxy.resize(rect.size())
                    proxy.setZValue(60)
                    proxies[int(field.xref)] = proxy
                    self._form_widget_index[widget] = (ref.uid, int(field.xref))
            self._form_proxies[ref.uid] = proxies
        self._emit_form_changed()

    def _sync_form_overlays(self) -> None:
        """页面结构变了（撤销/删除等）后先丢掉失效页的输入框；有需要就整体重建。"""
        if self.mode != "form":
            return
        valid = set(self.items)
        if set(self._form_fields) != valid or any(uid not in self._form_fields for uid in valid):
            self._clear_form_overlays()
            self._build_form_overlays()

    def _clear_form_overlays(self) -> None:
        for proxies in self._form_proxies.values():
            for proxy in proxies.values():
                try:
                    proxy.setParentItem(None)
                    scene = proxy.scene()
                    if scene is not None:
                        scene.removeItem(proxy)
                    proxy.deleteLater()
                except Exception:  # noqa: BLE001
                    pass
        self._form_proxies = {}
        self._form_fields = {}
        self._form_widget_index = {}
        self._form_checked = {}
        self._form_hover_check = None
        self._form_calc_rules = {}
        self._form_recalcing = False
        self.formChanged.emit(0)

    def _form_editor_text(self, uid: str, xref: int) -> str | None:
        proxies = self._form_proxies.get(uid, {})
        proxy = proxies.get(int(xref))
        if proxy is None:
            return None
        widget = proxy.widget()
        if widget is None:
            return None
        if isinstance(widget, QPlainTextEdit):
            return widget.toPlainText()
        if isinstance(widget, QLineEdit):
            return widget.text()
        return None

    def _form_field_value(self, uid: str, field):
        if field.kind == "checkbox":
            return bool(self._form_checked.get(int(field.xref), bool(field.value)))
        if field.kind == "text":
            text = self._form_editor_text(uid, int(field.xref))
            return str(field.value or "") if text is None else text
        return field.value

    def form_pending_values(self) -> list[tuple[PageRef, dict[int, object]]]:
        """收集界面上相对 PDF 原值改动过的字段：[(页引用, {xref: 新值})]。"""
        result: list[tuple[PageRef, dict[int, object]]] = []
        if self.mode != "form":
            return result
        for ref in self.model.pages:
            fields = self._form_fields.get(ref.uid)
            if not fields:
                continue
            changes: dict[int, object] = {}
            for field in fields:
                if not field.editable:
                    continue
                new = self._form_field_value(ref.uid, field)
                if field.kind == "checkbox":
                    if bool(new) != bool(field.value):
                        changes[int(field.xref)] = bool(new)
                elif field.kind == "text":
                    if str(new).replace("\r\n", "\n") != str(field.value or "").replace("\r\n", "\n"):
                        changes[int(field.xref)] = str(new).replace("\r\n", "\n")
            if changes:
                result.append((ref, changes))
        return result

    def form_pending_count(self) -> int:
        return sum(len(changes) for _ref, changes in self.form_pending_values())

    def form_field_counts(self) -> tuple[int, int]:
        """(可填文本域数, 可勾选复选框数) —— 按进入模式时的快照统计。"""
        texts = checks = 0
        for fields in self._form_fields.values():
            for field in fields:
                if not field.editable:
                    continue
                if field.kind == "text":
                    texts += 1
                elif field.kind == "checkbox":
                    checks += 1
        return texts, checks

    def _on_form_text_edited(self) -> None:
        """某个内嵌输入框内容变化：先按规则回填合计等结果字段，再通知主窗更新状态。"""
        if not self._form_recalcing:
            self._recalc_form_fields()
        self._emit_form_changed()

    def _recalc_form_fields(self) -> None:
        """按 PDF 自带的 /AA /C JS 规则（AFSimple_Calculate）即时重算合计等本页/本文档字段。"""
        if self.mode != "form" or not self._form_calc_rules:
            return
        # doc_id -> {字段名: QWidget}
        widgets_by_doc: dict[int, dict[str, object]] = {}
        for ref in self.model.pages:
            refs_proxies = self._form_proxies.get(ref.uid, {})
            for field in self._form_fields.get(ref.uid, []):
                if field.kind != "text":
                    continue
                proxy = refs_proxies.get(int(field.xref))
                widget = proxy.widget() if proxy is not None else None
                if widget is None:
                    continue
                widgets_by_doc.setdefault(ref.doc_id, {})[str(field.name or "")] = widget
        if not widgets_by_doc:
            return
        self._form_recalcing = True
        try:
            for doc_id, rules in self._form_calc_rules.items():
                if not rules:
                    continue
                name_widget = widgets_by_doc.get(doc_id)
                if not name_widget:
                    continue
                values: dict[str, str] = {}
                for name, widget in name_widget.items():
                    values[name] = (widget.toPlainText() if isinstance(widget, QPlainTextEdit)
                                    else widget.text() if isinstance(widget, QLineEdit) else "")
                for rule in rules:
                    target = name_widget.get(rule.target)
                    if target is None:
                        continue
                    new_val = pdfcore.eval_form_calculation(rule, values)
                    old_val = (target.toPlainText() if isinstance(target, QPlainTextEdit)
                               else target.text() if isinstance(target, QLineEdit) else "")
                    if new_val != old_val:
                        if isinstance(target, QPlainTextEdit):
                            target.setPlainText(new_val)
                        elif isinstance(target, QLineEdit):
                            target.setText(new_val)
                    values[rule.target] = new_val
        finally:
            self._form_recalcing = False

    def _emit_form_changed(self) -> None:
        self.formChanged.emit(self.form_pending_count())

    def reset_form_edits(self) -> None:
        """放弃界面上还没应用的输入，恢复成 PDF 里的原值。"""
        if self.mode != "form":
            return
        self._form_recalcing = True
        try:
            for uid, fields in self._form_fields.items():
                item = self.items.get(uid)
                for field in fields:
                    if not field.editable:
                        continue
                    if field.kind == "checkbox":
                        self._form_checked[int(field.xref)] = bool(field.value)
                    elif field.kind == "text":
                        proxy = self._form_proxies.get(uid, {}).get(int(field.xref))
                        widget = proxy.widget() if proxy is not None else None
                        if isinstance(widget, QPlainTextEdit):
                            widget.setPlainText(str(field.value or ""))
                        elif isinstance(widget, QLineEdit):
                            widget.setText(str(field.value or ""))
                if item is not None:
                    item.update()
        finally:
            self._form_recalcing = False
        self._emit_form_changed()

    def _form_focus_order(self) -> list[tuple[str, int]]:
        order: list[tuple[str, int]] = []
        for ref in self.model.pages:
            for field in self._form_fields.get(ref.uid, []):
                if field.editable and field.kind == "text" and int(field.xref) in self._form_proxies.get(ref.uid, {}):
                    order.append((ref.uid, int(field.xref)))
        return order

    def _focus_form_relative(self, uid: str, xref: int, step: int) -> None:
        order = self._form_focus_order()
        if not order:
            return
        try:
            index = order.index((uid, int(xref)))
        except ValueError:
            return
        next_uid, next_xref = order[(index + step) % len(order)]
        proxy = self._form_proxies.get(next_uid, {}).get(next_xref)
        if proxy is None:
            return
        self.ensure_visible(next_uid)
        proxy.setFocus(Qt.TabFocusReason)
        widget = proxy.widget()
        if widget is not None:
            widget.setFocus(Qt.TabFocusReason)
            if isinstance(widget, QLineEdit):
                widget.selectAll()

    def _focus_first_form_field(self, uid: str) -> None:
        if not uid:
            return
        for field in self._form_fields.get(uid, []):
            if field.editable and field.kind == "text" and int(field.xref) in self._form_proxies.get(uid, {}):
                proxy = self._form_proxies[uid][int(field.xref)]
                proxy.setFocus(Qt.OtherFocusReason)
                widget = proxy.widget()
                if widget is not None:
                    widget.setFocus(Qt.OtherFocusReason)
                return

    def _handle_form_widget_key(self, obj, event) -> bool:
        """内嵌输入框里的按键：Esc 退出填写；Tab/Enter 在字段间跳转。"""
        key = event.key()
        if key == Qt.Key_Escape:
            self.set_mode("browse")
            self.statusMessage.emit("已退出填写（未应用的修改已丢弃）")
            return True
        info = self._form_widget_index.get(obj)
        if info is None:
            return False
        uid, xref = info
        if key == Qt.Key_Tab:
            self._focus_form_relative(uid, xref, 1)
            return True
        if key == Qt.Key_Backtab:
            self._focus_form_relative(uid, xref, -1)
            return True
        if key in (Qt.Key_Return, Qt.Key_Enter):
            multiline = isinstance(obj, QPlainTextEdit)
            if (not multiline) or bool(event.modifiers() & Qt.ControlModifier):
                self._focus_form_relative(uid, xref, 1)
                return True
        return False

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if self._text_edit is not None and obj is self._text_edit.get("editor"):
            if event.type() == QEvent.KeyPress:
                if event.key() == Qt.Key_Escape:
                    self._cancel_text_edit()
                    self.setFocus(Qt.OtherFocusReason)
                    return True
                if (event.key() in (Qt.Key_Return, Qt.Key_Enter)
                        and bool(event.modifiers() & Qt.ControlModifier)):
                    self._commit_text_edit(obj)
                    return True
            if event.type() == QEvent.FocusOut:
                QTimer.singleShot(0, lambda e=obj: self._commit_text_edit(e, cancel_if_empty=True))
        if self._annot_text is not None and obj is self._annot_text.get("editor"):
            if event.type() == QEvent.KeyPress:
                if event.key() == Qt.Key_Escape:
                    self._cancel_annot_text()
                    return True
                if (event.key() in (Qt.Key_Return, Qt.Key_Enter)
                        and bool(event.modifiers() & Qt.ControlModifier)):
                    self._commit_annot_text(obj)
                    return True
            if event.type() == QEvent.FocusOut:
                QTimer.singleShot(0, lambda e=obj: self._commit_annot_text(e))
        if obj in self._form_widget_index and event.type() == QEvent.KeyPress:
            if self._handle_form_widget_key(obj, event):
                return True
        if obj in self._form_widget_index and event.type() == QEvent.FocusIn:
            self._emit_form_changed()
        return super().eventFilter(obj, event)

    def _form_checkbox_at(self, pos: QPoint) -> tuple[str, int] | None:
        """视口坐标下命中的复选框 -> (uid, xref)。"""
        if self.mode != "form":
            return None
        for uid in self._visible():
            item = self.items.get(uid)
            if item is None:
                continue
            local = item.mapFromScene(self.mapToScene(pos))
            if not item.page_rect_pt().contains(local):
                continue
            ref = item.ref
            for field in self._form_fields.get(uid, []):
                if not field.editable or field.kind != "checkbox":
                    continue
                disp = self._visual_to_display_rect(ref, field.rect).adjusted(-1.5, -1.5, 1.5, 1.5)
                if disp.contains(local):
                    return uid, int(field.xref)
        return None

    def _toggle_form_checkbox_at(self, pos: QPoint) -> bool:
        hit = self._form_checkbox_at(pos)
        if hit is None:
            return False
        uid, xref = hit
        self._form_checked[xref] = not bool(self._form_checked.get(xref, False))
        item = self.items.get(uid)
        if item is not None:
            item.update()
        self._emit_form_changed()
        return True

    def _update_form_hover(self, pos: QPoint) -> None:
        hit = self._form_checkbox_at(pos)
        xref = hit[1] if hit else None
        if xref != self._form_hover_check:
            old = self._form_hover_check
            self._form_hover_check = xref
            self._set_cursor(Qt.PointingHandCursor if xref is not None else Qt.ArrowCursor)
            for uid, item in self.items.items():
                fields = self._form_fields.get(uid, [])
                if any(int(f.xref) in (old, xref) for f in fields):
                    item.update()

    def paint_form_overlay(self, painter: QPainter, uid: str) -> None:
        """PageItem.paint 在页面内容之上调用：填写模式下把复选框画成可点击的方框（V5）。"""
        if self.mode != "form":
            return
        fields = self._form_fields.get(uid)
        item = self.items.get(uid)
        if not fields or item is None:
            return
        for field in fields:
            if field.kind != "checkbox" or not field.editable:
                continue
            rect = self._visual_to_display_rect(item.ref, field.rect)
            xref = int(field.xref)
            checked = bool(self._form_checked.get(xref, bool(field.value)))
            hovered = self._form_hover_check == xref
            radius = min(3.0, rect.height() * 0.22)
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing, True)
            pen = QPen(QColor("#1F5FD0" if hovered else "#2F7BF6"), 1.4)
            pen.setCosmetic(True)
            if checked:
                painter.setPen(pen)
                painter.setBrush(QBrush(QColor("#2F7BF6")))
            else:
                painter.setPen(pen)
                painter.setBrush(QBrush(QColor(255, 255, 255, 240 if not hovered else 255)))
            painter.drawRoundedRect(rect.adjusted(0.4, 0.4, -0.4, -0.4), radius, radius)
            if checked:
                cx, cy, w, h = rect.x(), rect.y(), rect.width(), rect.height()
                check_pen = QPen(QColor("#FFFFFF"), 2.2)
                check_pen.setCapStyle(Qt.RoundCap)
                check_pen.setJoinStyle(Qt.RoundJoin)
                check_pen.setCosmetic(True)
                painter.setPen(check_pen)
                painter.drawPolyline([
                    QPointF(cx + w * 0.24, cy + h * 0.52),
                    QPointF(cx + w * 0.44, cy + h * 0.72),
                    QPointF(cx + w * 0.78, cy + h * 0.30),
                ])
            painter.restore()

    def apply_form(self) -> tuple[bool, str]:
        """把填写模式下改过的字段写进 PDF（一步撤销）。返回 (是否写入, 给用户看的说明)。"""
        edits = self.form_pending_values()
        if not edits:
            return False, "没有需要应用的填写内容"
        result = self.model.apply_form(edits)
        if result.changed <= 0:
            text = "填写没有写入"
            if result.errors:
                text += "：" + "、".join(result.errors[:3])
            return False, text
        # 写入成功后退出填写模式，页面按新外观重新渲染
        self.set_mode("browse")
        text = f"已填写 {result.changed} 项并写入 PDF（Ctrl+Z 可撤销）"
        if result.errors:
            text += "；部分问题：" + "、".join(result.errors[:3])
        return True, text

    # ------------------------------------------------------------------ #
    # 鼠标
    # ------------------------------------------------------------------ #
    def _page_of(self, item) -> PageItem | None:
        while item is not None and not isinstance(item, PageItem):
            item = item.parentItem()
        return item

    def _checkbox_rect_for(self, page_view_rect: QRect) -> QRect:
        """勾选框：页面左上角**外面**那条空白带里（不压在页面内容上）。

        relayout 给多页时的每页上方留了约 22px 的 gutter，勾选框 18px 正好落在里面；
        这样看起来像画布的控件，不会被当成 PDF 里原有的方块。
        """
        size = 18
        return QRect(page_view_rect.left() + 2, page_view_rect.top() - size - 3, size, size)

    def page_label(self, index: int) -> str:
        """页面顶部勾选框右侧显示的页码文案（按当前页面顺序 0 起）。"""
        return f"第 {index + 1} 页"

    def _page_label_font(self) -> QFont:
        font = QFont()
        font.setPointSizeF(9.5)
        font.setWeight(QFont.DemiBold)
        return font

    def _page_label_rect_for(self, page_view_rect: QRect, index: int) -> QRectF:
        """页码文字矩形：紧挨在勾选框右侧，垂直与勾选框居中对齐（视口像素坐标）。"""
        box = self._checkbox_rect_for(page_view_rect)
        metrics = QFontMetricsF(self._page_label_font())
        text = self.page_label(index)
        width = metrics.horizontalAdvance(text) + 1.0
        height = metrics.height()
        return QRectF(box.right() + 8.0, box.center().y() - height / 2.0, width, height)

    def _checkbox_at(self, view_pos: QPoint) -> str | None:
        if not self._show_checkboxes():
            return None
        for uid in self._visible():
            item = self.items.get(uid)
            if item is None:
                continue
            rect = self.mapFromScene(item.sceneBoundingRect()).boundingRect()
            box = self._checkbox_rect_for(rect).adjusted(-3, -3, 3, 3)
            if box.contains(view_pos):
                return uid
        return None

    def _show_checkboxes(self) -> bool:
        # 判据是"文档里有多于一页"，不是"屏幕上一眼能看到两页"：
        # 放大到 119% 以上时一屏只装得下一页，用可见页数会把勾选框整批藏掉。
        return self.mode == "browse" and len(self.model.pages) > 1

    def _check_border(self) -> str:
        return "#4A5058" if not self._light else "#6B7280"

    def _set_cursor(self, shape) -> None:
        """光标一律设在 viewport 上。

        viewport 一旦被显式 setCursor 过（勾选框悬停用过），就不再继承 view 的
        光标，所以中键拖动时设到 self 上是看不见的——必须设 viewport。
        """
        self.viewport().setCursor(shape)

    def _mode_cursor(self):
        return Qt.CrossCursor if self.mode in ("redact", "annot", "crop") else Qt.ArrowCursor

    def mousePressEvent(self, event) -> None:  # noqa: N802
        pos = event.position().toPoint()
        if self._text_edit is not None:
            # 点击编辑框以外的地方：按失焦规则应用本次文本编辑（空白则取消），这一次点击不再选字/拖页
            self._commit_text_edit(cancel_if_empty=True)
            event.accept()
            return
        if event.button() == Qt.MiddleButton:
            self._panning = pos
            self._hover_check = None
            self._set_cursor(Qt.ClosedHandCursor)   # 按住中键 = 抓住画布
            event.accept()
            return
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return

        if self.mode == "form":
            # 复选框自己处理；其余点击交给叠在页面上的内嵌输入框（QLineEdit 等代理）
            if self._toggle_form_checkbox_at(pos):
                event.accept()
                return
            super().mousePressEvent(event)
            if not any(w.hasFocus() for w in self._form_widget_index):
                self.setFocus()
            event.accept()
            return

        if self.mode == "crop":
            if self._crop_rect is None:
                self._crop_page() and self.reset_crop_rect()
            handle = self.crop_hit_handle(pos)
            page = self._crop_page()
            if handle and page is not None and self._crop_rect is not None:
                self._crop_drag = {
                    "handle": handle,
                    "origin": QRectF(self._crop_rect),
                    "press": page.mapFromScene(self.mapToScene(pos)),
                    "page": page,
                }
                if handle == "move":
                    self._set_cursor(Qt.SizeAllCursor)
            event.accept()
            return

        if self.mode == "browse":
            uid = self._checkbox_at(pos)
            if uid:
                self._clear_text_selection()
                self.toggle_select(uid)
                event.accept()
                return

        item = self.itemAt(pos)
        page = self._page_of(item)

        if self.mode == "annot":
            if self._annot_text is not None:
                self._commit_annot_text()
                event.accept()
                return
            scene_pos = self.mapToScene(pos)
            # 先判当前选中标注的编辑手柄（旋转 / 缩放 / 箭头端点），再判整条标注
            selected = self.selected_annotation
            if selected is not None and selected.uid in self.items:
                sel_page = self.items[selected.uid]
                sel_local = sel_page.mapFromScene(scene_pos)
                handle = selected.hit_handle(sel_local, self.zoom)
                if handle:
                    ann = selected.annotation()
                    page = sel_page
                    if handle == "rotate":
                        origin = ann.clone()
                        piv = origin.pivot()
                        start = math.degrees(math.atan2(sel_local.y() - piv.y(),
                                                       sel_local.x() - piv.x()))
                        self._annot_transform = {
                            "kind": "rotate", "item": selected, "ann": ann,
                            "origin": origin, "pivot": QPointF(piv), "start_angle": start,
                            "page": sel_page,
                        }
                    elif handle in ("p1", "p2"):
                        origin = ann.clone()
                        piv = origin.pivot()
                        x1, y1 = rotate_xy(origin.x1, origin.y1, piv.x(), piv.y(),
                                           origin.rotation)
                        x2, y2 = rotate_xy(origin.x2, origin.y2, piv.x(), piv.y(),
                                           origin.rotation)
                        # 拖箭头端点时把当前旋转角烘焙进两端点（视觉不变），之后按端点坐标直接编辑
                        ann.rotation = 0.0
                        ann.x1, ann.y1, ann.x2, ann.y2 = x1, y1, x2, y2
                        selected.set_annotation(ann)
                        self._annot_transform = {
                            "kind": "resize_arrow", "item": selected, "ann": ann,
                            "origin": ann.clone(), "handle": handle, "page": sel_page,
                        }
                        self.annotationEdited.emit()
                        self.annotationsChanged.emit(self.annotation_count())
                    else:
                        origin = ann.clone()
                        self._annot_transform = {
                            "kind": "resize_rect", "item": selected, "ann": ann,
                            "origin": origin, "handle": handle, "page": sel_page,
                        }
                    self.viewport().update()
                    event.accept()
                    return
            hit_ann = item if isinstance(item, AnnotationItem) else None
            if hit_ann is None:
                for candidate in self.scene().items(scene_pos):
                    if isinstance(candidate, AnnotationItem):
                        hit_ann = candidate
                        page = self._page_of(candidate)
                        break
            if hit_ann is not None and page is not None:
                item = hit_ann
                self._select_annotation(item)
                self._annot_drag = {
                    "item": item,
                    "ann": item.annotation(),
                    "origin": item.annotation().clone(),
                    "press": page.mapFromScene(scene_pos),
                    "page": page,
                }
                event.accept()
                return
            if page is not None:
                self._select_annotation(None)
                local = page.mapFromScene(scene_pos)
                if self.annot_shape == "text":
                    self._begin_annot_text(page, local)
                else:
                    self._annot_new = {"page": page, "shape": self.annot_shape,
                                       "start": QPointF(local), "current": QPointF(local),
                                       "color": self.annot_color, "width": self.annot_width}
                    self.viewport().update()
                event.accept()
                return
            self._select_annotation(None)
            event.accept()
            return

        if self.mode == "redact":
            if isinstance(item, RedactBox):
                self._select_box(item)
                local = item.mapFromScene(self.mapToScene(pos))
                self._redact_drag = {
                    "box": item,
                    "handle": item.hit_handle(local),
                    "origin": item.rect_pt(),
                    "press": self.mapToScene(pos),
                }
                event.accept()
                return
            if page is not None:
                self._select_box(None)
                start = page.mapFromScene(self.mapToScene(pos))
                self._redact_new = {"page": page, "start": start,
                                    "rect": QRectF(start, start)}
                event.accept()
                return
            self._select_box(None)
            event.accept()
            return

        # 浏览模式
        if page is not None:
            uid = page.ref.uid
            modifiers = event.modifiers()
            scene_pos = self.mapToScene(pos)
            # 签名优先：先判选中签名的手柄（旋转/缩放），再判签名整体拖动，
            # 最后才轮到下方文字的 I 形光标拖选。
            selected_sig = self.selected_signature
            if selected_sig is not None and selected_sig.uid in self.items:
                sel_page = self.items[selected_sig.uid]
                sel_local = sel_page.mapFromScene(scene_pos)
                handle = selected_sig.hit_handle(sel_local, self.zoom)
                if handle:
                    sig = selected_sig.signature()
                    origin = sig.clone()
                    if handle == "rotate":
                        piv = origin.pivot()
                        start = math.degrees(math.atan2(sel_local.y() - piv.y(),
                                                       sel_local.x() - piv.x()))
                        self._sig_transform = {
                            "kind": "rotate", "item": selected_sig, "sig": sig,
                            "origin": origin, "pivot": QPointF(piv),
                            "start_angle": start, "page": sel_page,
                        }
                    else:
                        self._sig_transform = {
                            "kind": "resize", "item": selected_sig, "sig": sig,
                            "origin": origin, "handle": handle, "page": sel_page,
                        }
                    self.viewport().update()
                    event.accept()
                    return
            sig_hit = self._signature_at_scene(scene_pos)
            if sig_hit is not None:
                self._clear_text_selection()
                self._select_signature(sig_hit)
                sig_page = self._page_of(sig_hit)
                if sig_page is not None:
                    self._sig_drag = {
                        "item": sig_hit, "sig": sig_hit.signature(),
                        "origin": sig_hit.signature().clone(),
                        "press": sig_page.mapFromScene(scene_pos), "page": sig_page,
                    }
                    self._set_cursor(Qt.SizeAllCursor)
                event.accept()
                return
            if self.selected_signature is not None:
                self._select_signature(None)
            # V6.5：按住 Alt 在可提取文字的页面上拖动 = 框选文字（只选框内字符，可跨页/跨列）
            if modifiers & Qt.AltModifier:
                alt_page = self._alt_text_page(pos)
                if alt_page is not None:
                    self._clear_text_selection()
                    self._text_marquee = {"press": pos, "rect": QRect(pos, pos),
                                          "dragging": True}
                    self._set_cursor(Qt.IBeamCursor)
                    self.setFocus(Qt.MouseFocusReason)
                    event.accept()
                    return
            # V6.1：按在文字上 → 开始拖选文字（Ctrl 按下时仍保留"加选页面"的老含义）
            if not (modifiers & Qt.ControlModifier):
                local = page.mapFromScene(scene_pos)
                layout = self._text_layout_for(page.ref)
                hit_index = layout.hit_char(local) if not layout.is_empty() else None
                if hit_index is not None:
                    self._begin_text_selection(page, hit_index, pos,
                                               extend=bool(modifiers & Qt.ShiftModifier))
                    event.accept()
                    return
            # 按在页面非文字区域：清掉旧文字选区，页面选择/拖动逻辑照旧
            self._clear_text_selection()
            if modifiers & Qt.ControlModifier:
                self.toggle_select(uid)
            elif modifiers & Qt.ShiftModifier:
                self.select_range(uid)
            else:
                if uid not in self.selection:
                    self.select([uid])
                self._anchor_uid = uid
                self.current_uid = uid
                self.currentChanged.emit(self.current_ref())
            self._drag = {"press": pos, "active": False, "uid": uid}
            self._set_cursor(Qt.ClosedHandCursor)
            event.accept()
            return

        self._clear_text_selection()
        if not (event.modifiers() & Qt.ControlModifier):
            self.select([])
        self._band = {"press": pos, "rect": QRect(pos, pos), "base": set(self.selection)}
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.position().toPoint()

        if self._panning is not None:
            delta = pos - self._panning
            self._panning = pos
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            event.accept()
            return

        if self._crop_drag is not None:
            self._drag_crop(pos)
            event.accept()
            return
        if self.mode == "crop":
            self._update_crop_hover(pos)
            event.accept()
            return

        if self._text_marquee is not None and self._text_marquee.get("dragging"):
            state = self._text_marquee
            state["rect"] = QRect(state["press"], pos).normalized()
            self._set_cursor(Qt.IBeamCursor)
            self.viewport().update()
            event.accept()
            return

        if self._sig_transform is not None:
            self._drag_signature_transform(
                pos, free=bool(event.modifiers() & Qt.ShiftModifier))
            event.accept()
            return
        if self._sig_drag is not None:
            self._drag_signature_move(pos)
            event.accept()
            return

        if self._text_sel is not None and self._text_sel.get("dragging"):
            state = self._text_sel
            page = self.items.get(state.get("uid", ""))
            if page is None:
                self._text_sel = None
                event.accept()
                return
            if not state.get("active"):
                if (pos - state["press"]).manhattanLength() < 3:
                    event.accept()
                    return
                state["active"] = True
            local = page.mapFromScene(self.mapToScene(pos))
            layout = self._text_layout_for(page.ref)
            head = layout.nearest_char(local)
            if head is not None and head != state.get("head"):
                state["head"] = head
                page.update()
            self._set_cursor(Qt.IBeamCursor)
            event.accept()
            return

        if self._annot_new is not None:
            state = self._annot_new
            page: PageItem = state["page"]
            current = page.mapFromScene(self.mapToScene(pos))
            state["current"] = QPointF(current)
            self.viewport().update()
            event.accept()
            return

        if self._annot_transform is not None:
            state = self._annot_transform
            page: PageItem = state["page"]
            local = page.mapFromScene(self.mapToScene(pos))
            kind = state["kind"]
            ann: Annotation = state["ann"]
            item: AnnotationItem = state["item"]
            if kind == "rotate":
                piv: QPointF = state["pivot"]
                angle = math.degrees(math.atan2(local.y() - piv.y(), local.x() - piv.x()))
                origin: Annotation = state["origin"]
                ann.rotation = norm_angle(origin.rotation + angle - state["start_angle"])
            elif kind == "resize_rect":
                origin = state["origin"]
                c = origin.pivot()
                th = origin.rotation
                qx, qy = rotate_xy(local.x(), local.y(), c.x(), c.y(), -th)
                b = origin.bbox()
                left, top, right, bottom = b.left(), b.top(), b.right(), b.bottom()
                if abs(norm_angle(th)) < 0.01:
                    bounds = page.page_rect_pt()
                    qx = max(bounds.left(), min(qx, bounds.right()))
                    qy = max(bounds.top(), min(qy, bounds.bottom()))
                handle = state["handle"]
                if "w" in handle:
                    left = min(qx, right - MIN_ANNOT_PT)
                if "e" in handle:
                    right = max(qx, left + MIN_ANNOT_PT)
                if "n" in handle:
                    top = min(qy, bottom - MIN_ANNOT_PT)
                if "s" in handle:
                    bottom = max(qy, top + MIN_ANNOT_PT)
                if abs(norm_angle(th)) < 0.01:
                    bounds = page.page_rect_pt()
                    if left < bounds.left():
                        left = bounds.left()
                    if right > bounds.right():
                        right = bounds.right()
                    if top < bounds.top():
                        top = bounds.top()
                    if bottom > bounds.bottom():
                        bottom = bounds.bottom()
                w = max(MIN_ANNOT_PT, right - left)
                h = max(MIN_ANNOT_PT, bottom - top)
                ncx, ncy = rotate_xy((left + right) / 2.0, (top + bottom) / 2.0,
                                     c.x(), c.y(), th)
                ann.x1, ann.y1 = ncx - w / 2.0, ncy - h / 2.0
                ann.x2, ann.y2 = ncx + w / 2.0, ncy + h / 2.0
            elif kind == "resize_arrow":
                bounds = page.page_rect_pt()
                x = max(bounds.left(), min(local.x(), bounds.right()))
                y = max(bounds.top(), min(local.y(), bounds.bottom()))
                if state["handle"] == "p1":
                    ann.x1, ann.y1 = x, y
                else:
                    ann.x2, ann.y2 = x, y
            item.set_annotation(ann)
            self.annotationEdited.emit()
            self.viewport().update()
            event.accept()
            return

        if self._annot_drag is not None:
            state = self._annot_drag
            page: PageItem = state["page"]
            local = page.mapFromScene(self.mapToScene(pos))
            press = state["press"]
            origin: Annotation = state["origin"]
            dx, dy = local.x() - press.x(), local.y() - press.y()
            bounds = page.page_rect_pt()
            bbox = origin.visual_bbox()
            if bbox.width() <= bounds.width():
                dx = max(bounds.left() - bbox.left(),
                         min(dx, bounds.right() - bbox.right()))
            else:
                dx = bounds.center().x() - bbox.center().x()
            if bbox.height() <= bounds.height():
                dy = max(bounds.top() - bbox.top(),
                         min(dy, bounds.bottom() - bbox.bottom()))
            else:
                dy = bounds.center().y() - bbox.center().y()
            moved = origin.clone()
            moved.translate(dx, dy)
            ann: Annotation = state["ann"]
            ann.x1, ann.y1 = moved.x1, moved.y1
            ann.x2, ann.y2 = moved.x2, moved.y2
            state["item"].set_annotation(ann)
            event.accept()
            return

        if self._redact_new is not None:
            page: PageItem = self._redact_new["page"]
            current = page.mapFromScene(self.mapToScene(pos))
            self._redact_new["rect"] = QRectF(self._redact_new["start"], current).normalized()
            self.viewport().update()
            event.accept()
            return

        if self._redact_drag is not None:
            self._drag_box(pos)
            event.accept()
            return

        if self._drag is not None:
            if not self._drag["active"]:
                if (pos - self._drag["press"]).manhattanLength() < 5:
                    event.accept()
                    return
                self._drag["active"] = True
                self._set_cursor(Qt.ArrowCursor)
            self._update_drop_indicator(pos)
            event.accept()
            return

        if self._band is not None:
            self._band["rect"] = QRect(self._band["press"], pos).normalized()
            self._update_band_selection()
            self.viewport().update()
            event.accept()
            return

        if self.mode == "form":
            self._update_form_hover(pos)
            super().mouseMoveEvent(event)
            return

        if self.mode == "annot":
            self._update_annot_hover(pos)

        self._update_hover_check(pos, alt=bool(event.modifiers() & Qt.AltModifier))
        super().mouseMoveEvent(event)

    def _update_annot_hover(self, pos: QPoint) -> None:
        """标注模式：悬停在编辑手柄 / 标注上时切换光标。"""
        if self._annot_new or self._annot_drag or self._annot_transform:
            return
        scene_pos = self.mapToScene(pos)
        sel = self.selected_annotation
        if sel is not None and sel.uid in self.items:
            page = self.items[sel.uid]
            handle = sel.hit_handle(page.mapFromScene(scene_pos), self.zoom)
            if handle:
                if handle == "rotate":
                    cur = Qt.PointingHandCursor
                elif handle in ("n", "s"):
                    cur = Qt.SizeVerCursor
                elif handle in ("e", "w"):
                    cur = Qt.SizeHorCursor
                elif handle in ("nw", "se"):
                    cur = Qt.SizeFDiagCursor
                elif handle in ("ne", "sw"):
                    cur = Qt.SizeBDiagCursor
                else:
                    cur = Qt.CrossCursor
                self._set_cursor(cur)
                return
        for candidate in self.scene().items(scene_pos):
            if isinstance(candidate, AnnotationItem):
                self._set_cursor(Qt.SizeAllCursor)
                return
        self._set_cursor(Qt.CrossCursor)

    def _update_hover_check(self, pos: QPoint, alt: bool = False) -> None:
        """浏览态悬停：签名手柄/签名 > 勾选框手形 > 文字 I 形光标 > 标准箭头。

        按住 Alt 且鼠标下的页面有可提取文字时，光标仍保持 I 形（便于直接按下框选文本）。
        """
        dragging_text = bool(self._text_sel and self._text_sel.get("dragging"))
        busy = bool(self._drag or self._band or self._panning or dragging_text
                    or self._sig_drag or self._sig_transform or self._text_marquee)
        sig_cursor = None
        if self.mode == "browse" and not busy:
            scene_pos = self.mapToScene(pos)
            sel = self.selected_signature
            if sel is not None and sel.uid in self.items:
                page = self.items[sel.uid]
                handle = sel.hit_handle(page.mapFromScene(scene_pos), self.zoom)
                if handle:
                    if handle == "rotate":
                        sig_cursor = Qt.PointingHandCursor
                    elif handle in ("n", "s"):
                        sig_cursor = Qt.SizeVerCursor
                    elif handle in ("e", "w"):
                        sig_cursor = Qt.SizeHorCursor
                    elif handle in ("nw", "se"):
                        sig_cursor = Qt.SizeFDiagCursor
                    else:
                        sig_cursor = Qt.SizeBDiagCursor
            if sig_cursor is None and self._signature_at_scene(scene_pos) is not None:
                sig_cursor = Qt.SizeAllCursor
        if self.mode != "browse" or busy or sig_cursor is not None:
            uid = None
            over_text = False
        else:
            uid = self._checkbox_at(pos)
            over_text = False if uid else (self._text_hit_at(pos) is not None)
            if not over_text and not uid and alt:
                over_text = self._alt_text_page(pos) is not None
        changed = (uid != self._hover_check) or (over_text != self._hover_text)
        self._hover_check = uid
        self._hover_text = over_text
        if self.mode == "browse":
            if sig_cursor is not None:
                shape = sig_cursor
            elif uid:
                shape = Qt.PointingHandCursor
            elif over_text:
                shape = Qt.IBeamCursor
            else:
                shape = Qt.ArrowCursor
            self._set_cursor(shape)
        if changed:
            self.viewport().update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_check is not None or self._hover_text:
            self._hover_check = None
            self._hover_text = False
            self.viewport().update()
        if self._panning is None and self._drag is None:
            self._set_cursor(self._mode_cursor())
        super().leaveEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        # Alt+Tab 切走时可能收不到中键松开，别把"抓住"的手形留在画布上
        if self._panning is not None:
            self._panning = None
            self._set_cursor(self._mode_cursor())
        super().focusOutEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._panning is not None:
            self._panning = None
            self._set_cursor(self._mode_cursor())
            self._hover_check = None       # 重新判定悬停，光标该是手就还是手
            self._update_hover_check(event.position().toPoint())
            event.accept()
            return

        if self._crop_drag is not None:
            self._crop_drag = None
            self._update_crop_hover(event.position().toPoint())
            event.accept()
            return

        if self._text_marquee is not None:
            state = self._text_marquee
            self._text_marquee = None
            rect: QRect = state.get("rect") or QRect(state["press"], state["press"])
            if rect.width() >= 2 and rect.height() >= 2:
                self._finish_text_marquee(rect)
            else:
                self._clear_text_selection()
            self._update_hover_check(event.position().toPoint(),
                                     alt=bool(event.modifiers() & Qt.AltModifier))
            event.accept()
            return

        if self._sig_transform is not None:
            self._sig_transform = None
            self.signaturesChanged.emit(self.signature_count())
            self.viewport().update()
            event.accept()
            return

        if self._sig_drag is not None:
            self._sig_drag = None
            self._set_cursor(Qt.ArrowCursor)
            self.viewport().update()
            event.accept()
            return

        if self._text_sel is not None and self._text_sel.get("dragging"):
            state = self._text_sel
            state["dragging"] = False
            page = self.items.get(state.get("uid", ""))
            # 点一下文字（没拖动）也保留这一个字符的选区；拖动则保留拖出的范围
            count = len(self.selected_text())
            if not count:
                self._clear_text_selection()
            elif page is not None:
                self.statusMessage.emit(f"已选中 {count} 个字符（Ctrl+C 或右键复制）")
                page.update()
            self._update_hover_check(event.position().toPoint())
            event.accept()
            return

        if self._annot_new is not None:
            state = self._annot_new
            self._annot_new = None
            page: PageItem = state["page"]
            start: QPointF = state["start"]
            current: QPointF = state["current"]
            bounds = page.page_rect_pt()
            shape = state["shape"]
            created: Annotation | None = None
            if shape == "arrow":
                if math.hypot(current.x() - start.x(), current.y() - start.y()) >= MIN_ANNOT_PT:
                    x1 = max(bounds.left(), min(start.x(), bounds.right()))
                    y1 = max(bounds.top(), min(start.y(), bounds.bottom()))
                    x2 = max(bounds.left(), min(current.x(), bounds.right()))
                    y2 = max(bounds.top(), min(current.y(), bounds.bottom()))
                    if math.hypot(x2 - x1, y2 - y1) >= MIN_ANNOT_PT:
                        created = Annotation("arrow", state["color"], state["width"], x1, y1, x2, y2)
            else:
                rect = QRectF(start, current).normalized().intersected(bounds)
                if rect.width() >= MIN_ANNOT_PT and rect.height() >= MIN_ANNOT_PT:
                    created = Annotation(shape, state["color"], state["width"],
                                         rect.left(), rect.top(), rect.right(), rect.bottom())
            if created is not None:
                self.annotations.setdefault(page.ref.uid, []).append(created)
                self._sync_annotations()
                self._select_annotation(page.annotations[-1] if page.annotations else None)
                self.annotationsChanged.emit(self.annotation_count())
            self.viewport().update()
            event.accept()
            return

        if self._annot_transform is not None:
            self._annot_transform = None
            self.annotationEdited.emit()
            self.viewport().update()
            event.accept()
            return

        if self._annot_drag is not None:
            self._annot_drag = None
            self.viewport().update()
            event.accept()
            return

        if self._redact_new is not None:
            rect: QRectF = self._redact_new["rect"]
            page: PageItem = self._redact_new["page"]
            self._redact_new = None
            if rect.width() >= MIN_BOX_PT and rect.height() >= MIN_BOX_PT:
                rect = rect.intersected(page.page_rect_pt())
                if rect.width() >= MIN_BOX_PT and rect.height() >= MIN_BOX_PT:
                    self.marks.setdefault(page.ref.uid, []).append(rect)
                    self._sync_boxes()
                    self.marksChanged.emit(self.mark_count())
                    if page.boxes:
                        self._select_box(page.boxes[-1])
            self.viewport().update()
            event.accept()
            return

        if self._redact_drag is not None:
            self._redact_drag = None
            self.marksChanged.emit(self.mark_count())
            event.accept()
            return

        if self._drag is not None:
            was_active = self._drag["active"]
            self._drag = None
            self._set_cursor(Qt.ArrowCursor)
            if was_active:
                self._commit_drop()
            self._clear_indicator()
            self.viewport().update()
            event.accept()
            return

        if self._band is not None:
            self._band = None
            self.selectionChanged.emit()
            self.viewport().update()
            event.accept()
            return

        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        # V5：双击页面不会进入标密（涂黑只从工具栏 / 编辑菜单 / Ctrl+B 进入）。
        # 浏览模式下双击页面会发出 pageDoubleClicked：当前文档有可填表单时，主窗口据此进入
        # 填写模式（没有表单的文档双击无动作）；填写/标密模式下的双击照常交给场景，
        # 输入框里双击仍然可以选词。
        if event.button() == Qt.LeftButton and self.mode == "annot":
            # 标注模式双击文本标注 → 打开编辑框修改原文字（不是新建）
            if self._annot_text is not None:
                self._commit_annot_text()
            scene_pos = self.mapToScene(event.position().toPoint())
            for hit in self.scene().items(scene_pos):
                if isinstance(hit, AnnotationItem):
                    self._select_annotation(hit)
                    if hit.annotation().shape == "text":
                        self._begin_annot_text(hit.page, QPointF(0.0, 0.0), existing=hit)
                    event.accept()
                    return
        if event.button() == Qt.LeftButton and self.mode == "browse":
            # 双击签名只选中它，不要把下层文字选出来
            sig_hit = self._signature_at_scene(self.mapToScene(event.position().toPoint()))
            if sig_hit is not None:
                self._clear_text_selection()
                self._select_signature(sig_hit)
                event.accept()
                return
            # V6.1：双击文字 → 选中它所在文本对象（整段/整块）的全部文字，
            # 交给画布处理，不再触发「双击进入填写表单」。
            if self._select_text_block_at(event.position().toPoint()):
                event.accept()
                return
            # 注意 self.items 是画布的 uid→PageItem 字典，不能调 QGraphicsView.items()
            scene_pos = self.mapToScene(event.position().toPoint())
            for hit in self.scene().items(scene_pos):
                page_item = self._page_of(hit)
                if page_item is not None:
                    self.pageDoubleClicked.emit(page_item.ref.uid)
                    event.accept()
                    return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event) -> None:  # noqa: N802
        if self._text_edit is not None:
            # 滚轮要滚动/缩放页面了：先把当前文本编辑按失焦规则结束，避免编辑框停在旧位置
            self._commit_text_edit(cancel_if_empty=True)
        ctrl = bool(event.modifiers() & Qt.ControlModifier)
        if ctrl or self.plain_wheel_zoom_enabled:
            delta = event.angleDelta().y() or event.angleDelta().x()
            if delta:
                self.set_zoom(self.zoom * (1.2 ** (delta / 120.0)),
                              anchor_view=event.position().toPoint())
            event.accept()
            return
        if event.modifiers() & Qt.ShiftModifier:
            self.horizontalScrollBar().setValue(
                self.horizontalScrollBar().value() - event.angleDelta().y())
            event.accept()
            return
        super().wheelEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.relayout()
        self._schedule_render(60)
        self.viewport().update()

    # ---- 拖框移动/缩放 ----
    def _drag_box(self, pos: QPoint) -> None:
        state = self._redact_drag
        if not state:
            return
        box: RedactBox = state["box"]
        page = self.items.get(box.uid)
        if page is None:
            return
        local = page.mapFromScene(self.mapToScene(pos))
        origin: QRectF = state["origin"]
        handle = state["handle"]
        bounds = page.page_rect_pt()

        if handle is None:
            press = page.mapFromScene(state["press"])
            dx = local.x() - press.x()
            dy = local.y() - press.y()
            rect = QRectF(origin).translated(dx, dy)
            if rect.left() < bounds.left():
                rect.moveLeft(bounds.left())
            if rect.top() < bounds.top():
                rect.moveTop(bounds.top())
            if rect.right() > bounds.right():
                rect.moveRight(bounds.right())
            if rect.bottom() > bounds.bottom():
                rect.moveBottom(bounds.bottom())
            box.set_rect(rect)
            return

        x0, y0 = origin.left(), origin.top()
        x1, y1 = origin.right(), origin.bottom()
        if handle in ("tl", "l", "bl"):
            x0 = min(local.x(), x1 - MIN_BOX_PT)
        if handle in ("tr", "r", "br"):
            x1 = max(local.x(), x0 + MIN_BOX_PT)
        if handle in ("tl", "t", "tr"):
            y0 = min(local.y(), y1 - MIN_BOX_PT)
        if handle in ("bl", "b", "br"):
            y1 = max(local.y(), y0 + MIN_BOX_PT)
        x0 = max(bounds.left(), x0)
        y0 = max(bounds.top(), y0)
        x1 = min(bounds.right(), x1)
        y1 = min(bounds.bottom(), y1)
        box.set_rect(QRectF(x0, y0, x1 - x0, y1 - y0))

    # ---- 橡皮筋 ----
    def _update_band_selection(self) -> None:
        if self._band is None:
            return
        rect = self._band["rect"]
        chosen = set(self._band["base"])
        for ref in self.model.pages:
            item = self.items.get(ref.uid)
            if item is None:
                continue
            view_rect = self.mapFromScene(item.sceneBoundingRect()).boundingRect()
            if rect.intersects(view_rect):
                chosen.add(ref.uid)
        if chosen != self.selection:
            self.selection = chosen
            self._apply_selection_to_items()
            self.selectionChanged.emit()
            self.viewport().update()

    # ---- 拖放排序 / 拖文件插入 ----
    def _ensure_indicator(self) -> QGraphicsRectItem:
        if self._indicator is None:
            item = QGraphicsRectItem()
            # 页间距只有十来像素，灰线在彩色背板之间看不出来；
            # 直接上对比最强的一档（深底白、浅底深蓝）。
            item.setBrush(QBrush(self.indicator_color()))
            edge = QPen(QColor(0, 0, 0, 120) if not self._light else QColor(255, 255, 255, 140))
            edge.setCosmetic(True)
            edge.setWidth(1)
            item.setPen(edge)
            item.setZValue(1000)
            self._scene.addItem(item)
            self._indicator = item
        return self._indicator

    def _clear_indicator(self) -> None:
        if self._indicator is not None:
            self._scene.removeItem(self._indicator)
            self._indicator = None
        self._drop_index = -1

    def _indicator_rect(self, index: int) -> QRectF | None:
        """插到第 index 位时，那条竖线该画在哪（场景坐标）。"""
        pages = self.model.pages
        if not pages:
            return None
        width = max(4.0, 7.0 / self.zoom)
        gap = max(12.0, 10.0 / self.zoom)
        if index >= len(pages):
            item = self.items.get(pages[-1].uid)
            if item is None:
                return None
            rect = item.sceneBoundingRect()
            x = rect.right() + gap / 2.0 - width / 2.0
        else:
            item = self.items.get(pages[index].uid)
            if item is None:
                return None
            rect = item.sceneBoundingRect()
            x = rect.left() - gap / 2.0 - width / 2.0
        # 上下各伸出去一点，像"分隔条"而不是页面里的一条线
        ext = max(6.0, 10.0 / self.zoom)
        return QRectF(x, rect.top() - ext, width, rect.height() + 2 * ext)

    def _update_drop_indicator(self, view_pos: QPoint) -> None:
        index = self.drop_index_at(self.mapToScene(view_pos))
        self._drop_index = index
        rect = self._indicator_rect(index)
        if rect is None:
            self._clear_indicator()
            self._drop_index = index
            return
        self._ensure_indicator().setRect(rect)

    def _place_indicator(self) -> None:
        if self._indicator is not None and self._drop_index >= 0:
            rect = self._indicator_rect(self._drop_index)
            if rect is not None:
                self._indicator.setRect(rect)

    def drop_index_at(self, scene_pos: QPointF) -> int:
        pages = self.model.pages
        if not pages:
            return 0
        gap = max(12.0, 10.0 / self.zoom)
        best_index, best_score = len(pages), None
        for i, ref in enumerate(pages):
            item = self.items.get(ref.uid)
            if item is None:
                continue
            rect = item.sceneBoundingRect()
            dx = (rect.left() - gap / 2.0) - scene_pos.x()
            dy = rect.center().y() - scene_pos.y()
            score = dx * dx + (0.75 * dy) ** 2
            if best_score is None or score < best_score:
                best_score, best_index = score, i
        last = self.items.get(pages[-1].uid)
        if last is not None:
            rect = last.sceneBoundingRect()
            dx = (rect.right() + gap / 2.0) - scene_pos.x()
            dy = rect.center().y() - scene_pos.y()
            score = dx * dx + (0.75 * dy) ** 2
            if best_score is None or score < best_score:
                best_index = len(pages)
        return best_index

    def _commit_drop(self) -> None:
        index = self._drop_index
        self._drop_index = -1
        if index < 0 or not self.selection:
            return
        order = self.model.pages
        target = index - sum(1 for i, ref in enumerate(order)
                             if i < index and ref.uid in self.selection)
        with self.model.edit("移动页面"):
            self.model.move_refs(self.selection, target)
        self.current_uid = self.current_uid
        self._ensure_visible(self.current_uid)

    def _ensure_visible(self, uid: str) -> None:
        item = self.items.get(uid)
        if item is None:
            return
        if self._visible() and uid in self._visible():
            return
        self.centerOn(item.sceneBoundingRect().center())

    # ------------------------------------------------------------------ #
    # 键盘
    # ------------------------------------------------------------------ #
    def keyPressEvent(self, event) -> None:  # noqa: N802
        if self._text_edit is not None:
            # 编辑框正常拿焦点，这里只兜底编辑框失焦时的按键
            if event.key() == Qt.Key_Escape:
                self._cancel_text_edit()
                event.accept()
                return
            if (event.key() in (Qt.Key_Return, Qt.Key_Enter)
                    and bool(event.modifiers() & Qt.ControlModifier)):
                self._commit_text_edit()
                event.accept()
                return
        # V6.1：浏览模式下 Ctrl+C / Ctrl+Insert 复制选中的页面文字（仅纯文本）
        if (self.mode == "browse" and event.key() in (Qt.Key_C, Qt.Key_Insert)
                and (event.modifiers() & Qt.ControlModifier)):
            if self.copy_selected_text():
                event.accept()
                return
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.mode == "browse":
            if self.delete_selected_signature():
                event.accept()
                return
        if event.key() == Qt.Key_Escape and self.mode == "crop":
            self.set_mode("browse")
            event.accept()
            return
        if event.key() == Qt.Key_Escape and self.mode == "browse":
            if self.selected_signature is not None:
                self.clear_signature_selection()
                event.accept()
                return
            if self._text_sel is not None or self._text_objects:
                self._clear_text_selection()
                event.accept()
                return
        if self.mode == "redact" and event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            if self.delete_selected_box():
                event.accept()
                return
        if self.mode == "annot" and event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            if self.delete_selected_annotation():
                event.accept()
                return
        if self.mode == "annot" and event.key() == Qt.Key_F2:
            if self.start_text_edit_for_selected():
                event.accept()
                return
        if event.key() == Qt.Key_Escape and self.mode == "annot":
            if self._annot_text is not None:
                self._cancel_annot_text()
            else:
                self.set_mode("browse")
            event.accept()
            return
        if event.key() == Qt.Key_Escape and self.mode == "redact":
            self.set_mode("browse")
            event.accept()
            return
        if event.key() == Qt.Key_Escape and self.mode == "form":
            self.set_mode("browse")
            self.statusMessage.emit("已退出填写（未应用的修改已丢弃）")
            event.accept()
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------ #
    # 前景绘制
    # ------------------------------------------------------------------ #
    def _paint_crop_overlay(self, painter: QPainter) -> None:
        """裁剪框：框外压暗；四角 L 形粗线 + 四边中点短粗条，中间留出间隙（Word 风格）。"""
        page = self._crop_page()
        crop_view = self._crop_view_rect()
        if self.mode != "crop" or page is None or crop_view is None:
            return
        page_view = QRectF(self.mapFromScene(page.sceneBoundingRect()).boundingRect())
        r = crop_view.intersected(page_view)
        if r.width() <= 1.0 or r.height() <= 1.0:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        # 框外压暗（页面内、裁剪框外）
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(QColor(0, 0, 0, 110)))
        if r.top() > page_view.top():
            painter.drawRect(QRectF(page_view.left(), page_view.top(),
                                    page_view.width(), r.top() - page_view.top()))
        if r.bottom() < page_view.bottom():
            painter.drawRect(QRectF(page_view.left(), r.bottom(),
                                    page_view.width(), page_view.bottom() - r.bottom()))
        if r.left() > page_view.left():
            painter.drawRect(QRectF(page_view.left(), r.top(),
                                    r.left() - page_view.left(), r.height()))
        if r.right() < page_view.right():
            painter.drawRect(QRectF(r.right(), r.top(),
                                    page_view.right() - r.right(), r.height()))

        # 颜色随深浅模式切换：浅色模式深墨线，深色模式亮线；各带一层反色描边保证任何页面上都清楚
        if self._light:
            main, halo = QColor("#111827"), QColor(255, 255, 255, 210)
        else:
            main, halo = QColor("#F8FAFC"), QColor(12, 18, 28, 220)
        left, top, right, bottom = r.left(), r.top(), r.right(), r.bottom()
        cx, cy = r.center().x(), r.center().y()
        arm = max(14.0, min(30.0, min(r.width(), r.height()) * 0.22))
        bar = max(9.0, min(18.0, min(r.width(), r.height()) * 0.12))
        corner_lines = (
            ((left, top + arm), (left, top), (left + arm, top)),
            ((right - arm, top), (right, top), (right, top + arm)),
            ((right, bottom - arm), (right, bottom), (right - arm, bottom)),
            ((left + arm, bottom), (left, bottom), (left, bottom - arm)),
        )
        edge_lines = (
            ((cx - bar, top), (cx + bar, top)),
            ((cx - bar, bottom), (cx + bar, bottom)),
            ((left, cy - bar), (left, cy + bar)),
            ((right, cy - bar), (right, cy + bar)),
        )
        for color, width in ((halo, 7.0), (main, 4.0)):
            pen = QPen(color, width)
            pen.setCapStyle(Qt.SquareCap)
            pen.setJoinStyle(Qt.MiterJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            for pts in corner_lines:
                painter.drawPolyline([QPointF(x, y) for x, y in pts])
            for p0, p1 in edge_lines:
                painter.drawLine(QPointF(*p0), QPointF(*p1))
        painter.restore()

    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:  # noqa: N802
        painter.save()
        painter.setWorldMatrixEnabled(False)
        painter.setRenderHint(QPainter.Antialiasing, True)

        if self._show_checkboxes():
            vp = self.viewport().rect()
            page_label_font = self._page_label_font()
            for index, ref in enumerate(self.model.pages):
                item = self.items.get(ref.uid)
                if item is None:
                    continue
                view_rect = self.mapFromScene(item.sceneBoundingRect()).boundingRect()
                if not vp.intersects(view_rect):
                    continue
                box = self._checkbox_rect_for(view_rect)
                selected = ref.uid in self.selection
                hovered = (not selected) and ref.uid == self._hover_check
                if selected:
                    border, fill, width = QColor("#FFFFFF"), QColor(ACCENT), 1.2
                elif hovered:
                    border, fill, width = QColor(ACCENT), QColor(255, 255, 255, 245), 1.8
                else:
                    # 未勾选：白底 + 灰边，白页上不糊成一块，深色扫描件上也看得见
                    border, fill, width = QColor(self._check_border()), QColor(255, 255, 255, 235), 1.2
                painter.setPen(QPen(border, width))
                painter.setBrush(QBrush(fill))
                painter.drawRoundedRect(QRectF(box), 4, 4)
                if selected:
                    pen = QPen(QColor("#FFFFFF"), 2.0)
                    pen.setCapStyle(Qt.RoundCap)
                    pen.setJoinStyle(Qt.RoundJoin)
                    painter.setPen(pen)
                    x, y, w, h = box.x(), box.y(), box.width(), box.height()
                    painter.drawPolyline([
                        QPointF(x + w * 0.24, y + h * 0.52),
                        QPointF(x + w * 0.44, y + h * 0.72),
                        QPointF(x + w * 0.78, y + h * 0.30),
                    ])
                # 勾选框右侧的页码：选中/悬停时用强调色，其余用正文色；固定屏幕像素大小，不随缩放变形
                label_rect = self._page_label_rect_for(view_rect, index)
                painter.save()
                painter.setFont(page_label_font)
                painter.setPen(QPen(self.indicator_color() if (selected or hovered)
                                    else self.empty_title()))
                painter.drawText(label_rect, Qt.AlignLeft | Qt.AlignVCenter,
                                 self.page_label(index))
                painter.restore()

        if self._band is not None:
            painter.setPen(QPen(ACCENT, 1.0, Qt.DashLine))
            painter.setBrush(QBrush(ACCENT_SOFT))
            painter.drawRect(self._band["rect"])

        if self._text_marquee is not None:
            painter.setPen(QPen(ACCENT, 1.2, Qt.DashLine))
            painter.setBrush(QBrush(QColor(47, 123, 246, 45)))
            painter.drawRect(self._text_marquee["rect"])

        if self.mode == "crop":
            self._paint_crop_overlay(painter)

        if self._annot_new is not None:
            state = self._annot_new
            page: PageItem = state["page"]
            start: QPointF = state["start"]
            current: QPointF = state["current"]
            color = QColor(state["color"])
            width_px = max(1.0, float(state["width"]) * max(0.2, self.zoom))

            def to_view(point: QPointF) -> QPointF:
                return QPointF(self.mapFromScene(page.mapToScene(point)))

            pen = QPen(color, width_px, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            shape = state["shape"]
            if shape == "arrow":
                geom = arrow_geometry(start.x(), start.y(), current.x(), current.y(),
                                      float(state["width"]))
                if geom is not None:
                    (bx, by), head = geom
                    painter.drawLine(to_view(start), to_view(QPointF(bx, by)))
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QBrush(color))
                    painter.drawPolygon(QPolygonF([to_view(QPointF(x, y)) for x, y in head]))
            else:
                rvp = QRectF(to_view(start), to_view(current)).normalized()
                if shape == "ellipse":
                    painter.drawEllipse(rvp)
                else:
                    painter.drawRect(rvp)

        if self._redact_new is not None:
            page: PageItem = self._redact_new["page"]
            local: QRectF = self._redact_new["rect"]
            tl = self.mapFromScene(page.mapToScene(local.topLeft()))
            br = self.mapFromScene(page.mapToScene(local.bottomRight()))
            r = QRectF(QPointF(tl), QPointF(br)).normalized()
            painter.setBrush(QBrush(QColor(0, 0, 0, 120)))
            painter.setPen(QPen(QColor("#FF5A5A"), 1.0, Qt.DashLine))
            painter.drawRect(r)

        if not self.items:
            self._draw_empty_state(painter)

        painter.restore()

    def _draw_empty_state(self, painter: QPainter) -> None:
        vp = self.viewport().rect()
        center = vp.center()
        painter.setPen(QPen(QColor("#B9BEC6") if self._light else QColor("#3A3D42"),
                            1.2, Qt.DashLine))
        painter.setBrush(Qt.NoBrush)
        box = QRectF(center.x() - 270, center.y() - 115, 540, 230)
        painter.drawRoundedRect(box, 12, 12)

        painter.setPen(self.empty_title())
        font = QFont()
        font.setPointSizeF(15)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(QRectF(box.left(), box.top() + 52, box.width(), 40),
                         Qt.AlignCenter, "把 PDF 拖到这里")

        painter.setPen(self.dim_text())
        font.setPointSizeF(10)
        font.setBold(False)
        painter.setFont(font)
        painter.drawText(QRectF(box.left() + 20, box.top() + 100, box.width() - 40, 100),
                         Qt.AlignHCenter | Qt.TextWordWrap,
                         "Ctrl+O 打开 PDF · 支持拖入 PDF 以及 JPG / PNG / BMP / TIFF 图片\n"
                         "Ctrl+滚轮 缩放 · 拖动页面排序\n"
                         "含表单的 PDF 双击页面可直接填写")

    # ------------------------------------------------------------------ #
    # 拖放文件（画布上）
    # ------------------------------------------------------------------ #
    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            # 拖文件进来也要先看到"会插在哪"——和拖动页面排序用同一条竖线
            self._update_drop_indicator(event.position().toPoint())
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._update_drop_indicator(event.position().toPoint())
        else:
            super().dragMoveEvent(event)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        # 离开画布就把竖线收掉。QDragLeaveEvent 没有 mimeData()，分不出是谁拖的；
        # 页面拖动排序走鼠标事件、不会进到这里，所以无条件清是安全的。
        self._clear_indicator()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            index = self.drop_index_at(self.mapToScene(event.position().toPoint()))
            self._clear_indicator()
            self.filesDropped.emit(paths, index)
            event.acceptProposedAction()
            return
        super().dropEvent(event)