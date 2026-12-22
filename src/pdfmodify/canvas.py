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
import time
from typing import Iterable

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QPainter, QPen,
                           QPixmap, QPolygonF, QTransform)
from PySide6.QtWidgets import (QFrame, QGraphicsProxyWidget, QGraphicsRectItem, QGraphicsScene,
                               QGraphicsView, QLineEdit, QPlainTextEdit)

from . import pdfcore
from .model import Model, PageRef
from .pageitem import (MIN_ANNOT_PT, MIN_BOX_PT, Annotation, AnnotationItem, PageItem,
                       RedactBox, arrow_geometry, norm_angle, rotate_xy)
from .render import PixmapCache, bucket_for, render_ref, render_region

BG = QColor("#17181A")
ACCENT = QColor("#2F7BF6")
ACCENT_SOFT = QColor(47, 123, 246, 60)
GRAY_LINE = QColor("#B4B9C0")
TEXT_DIM = QColor("#7C828B")

ZOOM_MIN = 0.04
ZOOM_MAX = 8.0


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
        """按"文档在页面顺序里第一次出现"的顺序排色；只有一个文档时不染色。"""
        order: list[int] = []
        seen: set[int] = set()
        for ref in self.model.pages:
            if ref.doc_id not in seen:
                seen.add(ref.doc_id)
                order.append(ref.doc_id)
        multi = len(order) > 1
        index_of = {doc_id: i for i, doc_id in enumerate(order)}
        for ref in self.model.pages:
            item = self.items.get(ref.uid)
            if item is None:
                continue
            item.set_source_index(index_of[ref.doc_id] if multi else -1)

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

        self.selection &= set(self.items)
        if self.current_uid not in self.items:
            self.current_uid = self.model.pages[0].uid if self.model.pages else ""
        self._sync_boxes()
        self._sync_annotations()
        if self.mode == "form":
            self._sync_form_overlays()
        self.relayout()
        self._apply_selection_to_items()
        self.marksChanged.emit(self.mark_count())
        self.annotationsChanged.emit(self.annotation_count())
        self._schedule_render(0)
        self.viewport().update()

    def relayout(self) -> None:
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
        for item in self.items.values():
            if item.ref.doc_id == doc_id and item.ref.page_no == page_no:
                item.reset_pixmap()
        self._schedule_render(0)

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
                self.annot_width = max(0.5, min(20.0, float(width)))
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
                                   rotation: float | None = None, text: str | None = None) -> bool:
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
                w = max(0.5, min(20.0, round(float(width), 1)))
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
                ann.text = value
                changed = True
        if changed:
            ann_item.set_annotation(ann)
            self.viewport().update()
            self.annotationEdited.emit()
            self.annotationsChanged.emit(self.annotation_count())
        return changed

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
                    ann.text = text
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
    # 模式
    # ------------------------------------------------------------------ #
    def set_mode(self, mode: str, focus_uid: str | None = None) -> None:
        if mode == self.mode:
            if mode == "redact" and focus_uid:
                self.current_uid = focus_uid
                self.select([focus_uid])
                self.ensure_visible(focus_uid)
            return
        previous = self.mode
        if previous == "form":
            self._clear_form_overlays()
        if previous == "annot":
            self._cancel_annot_text()
            self._annot_new = None
            self._annot_drag = None
            self._annot_transform = None
            self._select_annotation(None)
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
        else:
            self._select_box(None)
            self._select_annotation(None)
            self._sync_boxes()
            self._sync_annotations()
            self._set_cursor(Qt.ArrowCursor)
        self._vis = None
        self.modeChanged.emit(self.mode)
        self.viewport().update()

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
        return Qt.CrossCursor if self.mode in ("redact", "annot") else Qt.ArrowCursor

    def mousePressEvent(self, event) -> None:  # noqa: N802
        pos = event.position().toPoint()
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

        if self.mode == "browse":
            uid = self._checkbox_at(pos)
            if uid:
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

        self._update_hover_check(pos)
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

    def _update_hover_check(self, pos: QPoint) -> None:
        """勾选框悬停高亮（只在浏览态、没在拖东西时算）。"""
        if self.mode != "browse" or self._drag or self._band or self._panning:
            uid = None
        else:
            uid = self._checkbox_at(pos)
        if uid != self._hover_check:
            self._hover_check = uid
            if self.mode == "browse":
                self._set_cursor(Qt.PointingHandCursor if uid else Qt.ArrowCursor)
            self.viewport().update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_check is not None:
            self._hover_check = None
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
                         "Ctrl+O 打开 · 支持一次拖入多个文件\n"
                         "Ctrl+滚轮 缩放 · 拖动页面排序\n"
                         "工具栏选「标记密文」或「填写表单」 · 含表单的 PDF 双击页面可直接填写")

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