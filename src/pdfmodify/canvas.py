"""中部页面画布（仿 pdfarranger）：所有页面直接排在一张画布上。

交互：
- Ctrl+滚轮 缩放（以鼠标位置为锚点），普通滚轮滚屏，中键拖动平移
- 点击页面选中；Ctrl 点击加选/减选；Shift 点击范围选择；空白处拖动橡皮筋框选
- 缩放到能同时看到多页时，每页**上方页外**的空白带里出现勾选框（勾选=选中）
- 拖动选中页到别处：页与页之间出现灰色竖线表示落点
- 双击页面 → 进入标密模式（保持当前缩放与滚动位置）
"""

from __future__ import annotations

import time
from typing import Iterable

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QFrame, QGraphicsRectItem, QGraphicsScene, QGraphicsView

from .model import Model, PageRef
from .pageitem import MIN_BOX_PT, PageItem, RedactBox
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
    pageDoubleClicked = Signal(str)
    modeChanged = Signal(str)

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

        self._anchor_uid: str = ""
        self._drag: dict | None = None
        self._band: dict | None = None
        self._redact_new: dict | None = None
        self._redact_drag: dict | None = None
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

        self.selection &= set(self.items)
        if self.current_uid not in self.items:
            self.current_uid = self.model.pages[0].uid if self.model.pages else ""
        self._sync_boxes()
        self.relayout()
        self._apply_selection_to_items()
        self.marksChanged.emit(self.mark_count())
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
        else:
            self._select_box(None)
            self._sync_boxes()
            self._set_cursor(Qt.ArrowCursor)
        self._vis = None
        self.modeChanged.emit(self.mode)
        self.viewport().update()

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

        if self.mode == "browse":
            uid = self._checkbox_at(pos)
            if uid:
                self.toggle_select(uid)
                event.accept()
                return

        item = self.itemAt(pos)
        page = self._page_of(item)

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

        self._update_hover_check(pos)
        super().mouseMoveEvent(event)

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
            self._set_cursor(Qt.CrossCursor if self.mode == "redact" else Qt.ArrowCursor)
        super().leaveEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        # Alt+Tab 切走时可能收不到中键松开，别把"抓住"的手形留在画布上
        if self._panning is not None:
            self._panning = None
            self._set_cursor(Qt.CrossCursor if self.mode == "redact" else Qt.ArrowCursor)
        super().focusOutEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._panning is not None:
            self._panning = None
            self._set_cursor(Qt.CrossCursor if self.mode == "redact" else Qt.ArrowCursor)
            self._hover_check = None       # 重新判定悬停，光标该是手就还是手
            self._update_hover_check(event.position().toPoint())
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
        if event.button() != Qt.LeftButton:
            return
        page = self._page_of(self.itemAt(event.position().toPoint()))
        if page is not None and self.mode == "browse":
            self.current_uid = page.ref.uid
            self.select([page.ref.uid])
            self.pageDoubleClicked.emit(page.ref.uid)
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
        if event.key() == Qt.Key_Escape and self.mode == "redact":
            self.set_mode("browse")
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
            for ref in self.model.pages:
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

        if self._band is not None:
            painter.setPen(QPen(ACCENT, 1.0, Qt.DashLine))
            painter.setBrush(QBrush(ACCENT_SOFT))
            painter.drawRect(self._band["rect"])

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
                         "Ctrl+滚轮 缩放 · 拖动页面排序 · 双击页面标密")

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