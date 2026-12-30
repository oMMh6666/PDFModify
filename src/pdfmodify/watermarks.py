"""文字水印（V7.3/V7.4/V7.5）：设置对话框 + 实时预览 + 配置读写 + 后台逐页处理。

启动时不导入本模块（mainwindow 通过 _LAZY_ATTRS 懒加载 WatermarkDialog / WatermarkWorker），
用户不点工具栏「水印」就不会加载水印参数、预览控件、校验逻辑与后台线程。
V7.5：页面 MediaBox/CropBox 不规范（尤其空白页）导致无法展开 CropBox 时，改为按当前
可见页直接叠加水印，不改页面框，保证整批处理不中断。

水印默认值与常用范围都放在这里：
- 文字默认「内部资料」，支持多行（每行叠成一块水印）
- 颜色默认灰色 #808080（RGB 128,128,128，CSS gray / 水印最常用的中灰；
  Word 的 CONFIDENTIAL 等文字水印也用 #808080，再靠透明度压淡）
- 透明度默认 25%（在 #808080 上约等于白底浅灰 #DFDFDF，不压正文）
- 倾斜角度默认 -45°（左下→右上，最常见的斜向平铺水印）
- 密度默认 50%（10 稀疏 ~ 100 密集）
- 字号默认 36 pt，默认粗体
- 应用范围默认：有选中页时「仅选中页」，未选页/全选时「全部页面」；选择结果写回 watermark_scope。
以上参数（含范围）用户改过后写回 config/settings.json（watermark_* 键），下次打开自动恢复。
V7.4：点「应用水印」后对话框不关闭，后台线程对快照副本逐页处理，显示「已处理 / 总页数」进度
并可取消；主线程不碰正在处理的 PDF，也不渲染页面，完成后再一次性接管新文档并记一步撤销。
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal, QThread
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QIcon, QPainter, QPen, QPixmap)
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QSlider, QSpinBox, QVBoxLayout, QWidget)

from . import pdfcore
from .dialogs import FitDialog

# --------------------------------------------------------------------------- #
# 默认参数（常规水印数值）
# --------------------------------------------------------------------------- #
WATERMARK_DEFAULT_TEXT = "内部资料"
WATERMARK_DEFAULT_COLOR = "#808080"     # 中灰：RGB(128,128,128)，水印最常用的灰
WATERMARK_DEFAULT_OPACITY = 25          # %
WATERMARK_DEFAULT_ANGLE = -45.0         # 度，顺时针为正；-45 = 左下往右上斜
WATERMARK_DEFAULT_DENSITY = 50          # %，越大越密
WATERMARK_DEFAULT_SIZE = 36             # pt
WATERMARK_DEFAULT_BOLD = True

WATERMARK_OPACITY_MIN, WATERMARK_OPACITY_MAX = 5, 100
WATERMARK_ANGLE_MIN, WATERMARK_ANGLE_MAX = -90.0, 90.0
WATERMARK_DENSITY_MIN, WATERMARK_DENSITY_MAX = 10, 100
WATERMARK_SIZE_MIN, WATERMARK_SIZE_MAX = 8, 200

# 常用水印颜色（灰阶 + 常用提示色）
WATERMARK_COLOR_PRESETS: tuple[tuple[str, str], ...] = (
    ("中灰", "#808080"), ("浅灰", "#C0C0C0"), ("深灰", "#595959"),
    ("红", "#C0392B"), ("蓝", "#2F6FD6"), ("黑", "#222222"),
)

_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_COLOR_NAMES = {value.upper(): label for label, value in WATERMARK_COLOR_PRESETS}
_COLOR_NAMES.setdefault("#808080", "灰色")

WATERMARK_SETTING_KEYS = (
    "watermark_text", "watermark_color", "watermark_opacity", "watermark_angle",
    "watermark_density", "watermark_size", "watermark_bold",
)
WATERMARK_SCOPE_KEY = "watermark_scope"
WATERMARK_SCOPE_VALUES = ("all", "selected")


def _norm_text(value: object) -> str:
    text = str(value if value is not None else "")
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    return text if text.strip() else WATERMARK_DEFAULT_TEXT


def _norm_color(value: object) -> str:
    text = str(value or "").strip().upper()
    if _HEX_RE.match(text):
        return text
    return WATERMARK_DEFAULT_COLOR


def _clamp_int(value: object, lo: int, hi: int, fallback: int) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        number = fallback
    return max(lo, min(hi, number))


def _clamp_float(value: object, lo: float, hi: float, fallback: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = fallback
    return max(lo, min(hi, number))


@dataclass
class WatermarkConfig:
    text: str = WATERMARK_DEFAULT_TEXT
    color: str = WATERMARK_DEFAULT_COLOR
    opacity: int = WATERMARK_DEFAULT_OPACITY
    angle: float = WATERMARK_DEFAULT_ANGLE
    density: int = WATERMARK_DEFAULT_DENSITY
    size: int = WATERMARK_DEFAULT_SIZE
    bold: bool = WATERMARK_DEFAULT_BOLD

    def normalized(self) -> "WatermarkConfig":
        return WatermarkConfig(
            text=_norm_text(self.text),
            color=_norm_color(self.color),
            opacity=_clamp_int(self.opacity, WATERMARK_OPACITY_MIN, WATERMARK_OPACITY_MAX,
                               WATERMARK_DEFAULT_OPACITY),
            angle=round(_clamp_float(self.angle, WATERMARK_ANGLE_MIN, WATERMARK_ANGLE_MAX,
                                     WATERMARK_DEFAULT_ANGLE), 1),
            density=_clamp_int(self.density, WATERMARK_DENSITY_MIN, WATERMARK_DENSITY_MAX,
                               WATERMARK_DEFAULT_DENSITY),
            size=_clamp_int(self.size, WATERMARK_SIZE_MIN, WATERMARK_SIZE_MAX,
                            WATERMARK_DEFAULT_SIZE),
            bold=bool(self.bold),
        )

    def lines(self) -> list[str]:
        return [line.strip() for line in _norm_text(self.text).split("\n") if line.strip()]

    def to_spec(self) -> dict:
        cfg = self.normalized()
        return {
            "text": "\n".join(cfg.lines()),
            "color": cfg.color,
            "opacity": cfg.opacity / 100.0,
            "angle": float(cfg.angle),
            "density": int(cfg.density),
            "size": int(cfg.size),
            "bold": bool(cfg.bold),
        }

    @classmethod
    def from_settings(cls, settings) -> "WatermarkConfig":
        cfg = cls(
            text=settings.get("watermark_text", WATERMARK_DEFAULT_TEXT),
            color=settings.get("watermark_color", WATERMARK_DEFAULT_COLOR),
            opacity=settings.get("watermark_opacity", WATERMARK_DEFAULT_OPACITY),
            angle=settings.get("watermark_angle", WATERMARK_DEFAULT_ANGLE),
            density=settings.get("watermark_density", WATERMARK_DEFAULT_DENSITY),
            size=settings.get("watermark_size", WATERMARK_DEFAULT_SIZE),
            bold=settings.get("watermark_bold", WATERMARK_DEFAULT_BOLD),
        )
        # 旧配置写坏/缺失时逐项回退默认
        if not isinstance(cfg.text, str):
            cfg.text = WATERMARK_DEFAULT_TEXT
        if not isinstance(cfg.bold, bool):
            raw_bool = str(cfg.bold).strip().lower()
            if raw_bool in ("true", "1", "yes", "on"):
                cfg.bold = True
            elif raw_bool in ("false", "0", "no", "off"):
                cfg.bold = False
            else:
                cfg.bold = WATERMARK_DEFAULT_BOLD
        return cfg.normalized()


def save_watermark_config(settings, cfg: WatermarkConfig, scope: str | None = None) -> None:
    cfg = cfg.normalized()
    settings.set("watermark_text", cfg.text)
    settings.set("watermark_color", cfg.color)
    settings.set("watermark_opacity", int(cfg.opacity))
    settings.set("watermark_angle", float(cfg.angle))
    settings.set("watermark_density", int(cfg.density))
    settings.set("watermark_size", int(cfg.size))
    settings.set("watermark_bold", bool(cfg.bold))
    if scope in WATERMARK_SCOPE_VALUES:
        settings.set(WATERMARK_SCOPE_KEY, scope)
    settings.save()


# --------------------------------------------------------------------------- #
# 实时预览（与写入 PDF 用同一套铺满排版）
# --------------------------------------------------------------------------- #
class WatermarkPreview(QWidget):
    def __init__(self, page_size: tuple[float, float], parent=None) -> None:
        super().__init__(parent)
        self._page_w = max(1.0, float(page_size[0]))
        self._page_h = max(1.0, float(page_size[1]))
        self._cfg = WatermarkConfig().normalized()
        self.setMinimumSize(240, 300)

    def sizeHint(self) -> QSize:  # noqa: N802
        aspect = self._page_h / self._page_w if self._page_w else 1.414
        width = 260
        height = int(round(width * max(0.55, min(1.7, aspect)))) + 24
        return QSize(width, max(280, min(420, height)))

    def set_config(self, cfg: WatermarkConfig) -> None:
        self._cfg = cfg
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 0))
        margin = 12.0
        avail_w = max(10.0, self.width() - 2 * margin)
        avail_h = max(10.0, self.height() - 2 * margin)
        scale = min(avail_w / self._page_w, avail_h / self._page_h)
        pw, ph = self._page_w * scale, self._page_h * scale
        paper = QRectF((self.width() - pw) / 2.0, (self.height() - ph) / 2.0, pw, ph)

        # 纸张与边框
        painter.setPen(QPen(QColor("#C9CED6"), 1.0))
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRect(paper)

        painter.save()
        painter.setClipRect(paper)
        painter.translate(paper.topLeft())
        painter.scale(scale, scale)
        # 示意正文：浅灰横线，方便看清水印压在原内容上的观感
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#E3E7EC"))
        mx = self._page_w * 0.12
        line_w = self._page_w * 0.76
        line_h = max(3.0, self._page_h * 0.012)
        y = self._page_h * 0.10
        gap = self._page_h * 0.034
        head_w = line_w * 0.55
        painter.drawRoundedRect(QRectF(mx, y, head_w, line_h * 1.8), line_h, line_h)
        y += gap * 1.7
        row = 0
        while y < self._page_h * 0.90:
            w = line_w * (0.70 if row % 5 == 4 else 1.0)
            painter.drawRoundedRect(QRectF(mx, y, w, line_h), line_h, line_h)
            y += gap
            row += 1

        # 水印本体（编辑框清空时只显示空白示意页，不强行用水印覆盖）
        cfg = self._cfg
        raw_text = str(cfg.text or "").replace("\r\n", "\n").replace("\r", "\n")
        lines = [line.strip() for line in raw_text.split("\n") if line.strip()]
        if not lines:
            painter.restore()
            painter.end()
            return
        font = QFont("Microsoft YaHei UI")
        font.setBold(bool(cfg.bold))
        font.setPixelSize(max(4, int(round(float(cfg.size)))))
        fm = QFontMetricsF(font)
        line_h_pt = float(cfg.size) * 1.25
        widths = [max(fm.horizontalAdvance(line), 1.0) for line in lines]
        block_w = max(widths)
        block_h = line_h_pt * len(lines)
        centers = pdfcore.watermark_tile_centers(
            self._page_w, self._page_h, block_w, block_h,
            float(cfg.size), float(cfg.density), float(cfg.angle))
        color = QColor(cfg.color)
        color.setAlpha(max(1, min(255, int(round(cfg.opacity * 255.0 / 100.0)))))
        painter.setPen(QPen(color))
        painter.setFont(font)
        for cx, cy in centers:
            painter.save()
            painter.translate(cx, cy)
            painter.rotate(cfg.angle)
            for index, line in enumerate(lines):
                line_top = -block_h / 2.0 + index * line_h_pt
                baseline = line_top + line_h_pt / 2.0 + (fm.ascent() - fm.descent()) / 2.0
                painter.drawText(QPointF(-widths[index] / 2.0, baseline), line)
            painter.restore()
        painter.restore()
        painter.end()


def _color_icon(hex_color: str) -> QIcon:
    pm = QPixmap(18, 18)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setBrush(QColor(hex_color))
    p.setPen(QPen(QColor("#9AA0A8"), 1.0))
    p.drawRoundedRect(QRectF(1.5, 1.5, 15, 15), 3, 3)
    p.end()
    return QIcon(pm)


# --------------------------------------------------------------------------- #
# 后台水印任务（V7.4）：逐页处理 + 进度 + 可取消
# --------------------------------------------------------------------------- #
class WatermarkWorker(QThread):
    """在后台线程里对快照副本逐页加水印，绝不碰界面正在显示的 PDF 文档。

    jobs: [{"doc_id": int, "page_nos": (int, ...), "snapshot_path": str}, ...]
    - 每处理完一页发一次 progress(done, total)；
    - 全部完成发 succeeded([{"doc_id", "pages": (已应用页号...), "doc": fitz.Document, "tiles": int}, ...])；
    - 出错发 failed(错误信息)；用户取消发 cancelled()。
    - 取消/失败时关闭所有工作副本，原文档完全不动。
    """
    progress = Signal(int, int)
    succeeded = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, jobs, spec: dict, parent=None) -> None:
        super().__init__(parent)
        self._jobs = [
            (int(job["doc_id"]),
             tuple(int(p) for p in job.get("page_nos", ())),
             str(job["snapshot_path"]))
            for job in jobs
        ]
        self._spec = dict(spec)
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def _close_results(self, results: list) -> None:
        for item in results:
            try:
                pdfcore.close_quietly(item.get("doc"))
            except Exception:  # noqa: BLE001
                pass
        results.clear()

    def run(self) -> None:  # noqa: D401
        plan = None
        results: list[dict] = []
        total = sum(len(page_nos) for _doc_id, page_nos, _snap in self._jobs)
        done = 0
        try:
            plan = pdfcore.prepare_watermark(self._spec)
            if not plan.lines:
                self.failed.emit("水印文字为空，无法添加水印")
                return
            for doc_id, page_nos, snap_path in self._jobs:
                if self._cancel.is_set():
                    self._close_results(results)
                    self.cancelled.emit()
                    return
                doc = None
                try:
                    doc = pdfcore.open_document(snap_path)
                    applied: list[int] = []
                    tiles_total = 0
                    for pno in page_nos:
                        if self._cancel.is_set():
                            pdfcore.close_quietly(doc)
                            doc = None
                            self._close_results(results)
                            self.cancelled.emit()
                            return
                        tiles = pdfcore.apply_watermark_page(doc, pno, plan)
                        done += 1
                        self.progress.emit(done, total)
                        if tiles > 0:
                            applied.append(pno)
                            tiles_total += tiles
                    if applied:
                        results.append({"doc_id": doc_id, "pages": tuple(applied),
                                        "doc": doc, "tiles": tiles_total})
                        doc = None
                    else:
                        pdfcore.close_quietly(doc)
                        doc = None
                except Exception:
                    if doc is not None:
                        pdfcore.close_quietly(doc)
                    raise
            if self._cancel.is_set():
                self._close_results(results)
                self.cancelled.emit()
                return
            # 所有权交给主线程：先清空本地列表，finally 不能关掉已完成的新文档
            completed = results
            results = []
            self.succeeded.emit(completed)
        except Exception as exc:  # noqa: BLE001
            self._close_results(results)
            self.failed.emit(str(exc))
        finally:
            if plan is not None:
                plan.close()


# --------------------------------------------------------------------------- #
# 水印设置对话框
# --------------------------------------------------------------------------- #
class WatermarkDialog(FitDialog):
    """水印设置：多行文本 / 颜色 / 透明度 / 倾斜角度 / 密度 / 字号 / 粗体 / 范围 + 实时预览。"""
    applyRequested = Signal()
    cancelRequested = Signal()

    def __init__(self, parent, settings, page_size: tuple[float, float],
                 selected_count: int = 0, total_pages: int = 0) -> None:
        super().__init__(parent)
        self.settings = settings
        self._page_size = (max(1.0, float(page_size[0])), max(1.0, float(page_size[1])))
        self._selected_count = max(0, int(selected_count))
        self._total_pages = max(0, int(total_pages))
        self._cfg = WatermarkConfig.from_settings(settings)
        self._initial_cfg = WatermarkConfig(**self._cfg.__dict__)
        self._syncing = False
        # 后台任务状态（V7.4）
        self._busy = False
        self._cancelling = False
        self._apply_started = False
        self._close_after_cancel = False
        self._progress_total = 0
        self.applied_pages = 0
        self.applied_in_dialog = False

        self.setWindowTitle("水印设置")
        self.setMinimumWidth(760)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 16)
        outer.setSpacing(12)

        title = QLabel("添加文字水印")
        title.setObjectName("title")
        outer.addWidget(title)
        subtitle = QLabel("水印会以矢量文字叠加到页面最上方，不删改原 PDF 内容；应用后可用 Ctrl+Z 撤销。")
        subtitle.setObjectName("hint")
        subtitle.setWordWrap(True)
        outer.addWidget(subtitle)

        body = QHBoxLayout()
        body.setSpacing(14)

        group = QGroupBox("水印设置")
        self._settings_group = group
        form = QFormLayout(group)
        form.setLabelAlignment(Qt.AlignLeft)
        form.setSpacing(9)

        # 文本（多行 MEMO）
        self.text_edit = QPlainTextEdit()
        self.text_edit.setPlaceholderText("输入水印文字（支持多行，每行叠成一块水印）")
        self.text_edit.setFixedHeight(78)
        self.text_edit.setTabChangesFocus(True)
        self.text_edit.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.text_edit.setPlainText(self._cfg.text)
        self.text_edit.textChanged.connect(self._on_edited)
        form.addRow("水印文本", self.text_edit)

        # 颜色
        color_row = QHBoxLayout()
        color_row.setSpacing(8)
        self.btn_color = QPushButton()
        self.btn_color.setToolTip("点击选择水印颜色（默认 #808080 中灰，是水印最常用的灰色）")
        self.btn_color.clicked.connect(self._choose_color)
        color_row.addWidget(self.btn_color)
        self.lbl_color_hint = QLabel("默认灰 #808080（水印常用中灰）")
        self.lbl_color_hint.setObjectName("hint")
        color_row.addWidget(self.lbl_color_hint, 1)
        form.addRow("颜色", color_row)

        # 透明度
        opacity_row = QHBoxLayout()
        opacity_row.setSpacing(8)
        self.opacity_slider = QSlider(Qt.Horizontal)
        self.opacity_slider.setRange(WATERMARK_OPACITY_MIN, WATERMARK_OPACITY_MAX)
        self.opacity_slider.setValue(int(self._cfg.opacity))
        self.opacity_slider.setMinimumWidth(130)
        self.opacity_slider.setToolTip("水印透明度 5%–100%（默认 25%，越低越淡）")
        opacity_row.addWidget(self.opacity_slider, 1)
        self.opacity_spin = QSpinBox()
        self.opacity_spin.setRange(WATERMARK_OPACITY_MIN, WATERMARK_OPACITY_MAX)
        self.opacity_spin.setSuffix("%")
        self.opacity_spin.setValue(int(self._cfg.opacity))
        self.opacity_spin.setFixedWidth(76)
        opacity_row.addWidget(self.opacity_spin)
        form.addRow("透明度", opacity_row)

        # 倾斜角度
        angle_row = QHBoxLayout()
        angle_row.setSpacing(8)
        self.angle_slider = QSlider(Qt.Horizontal)
        self.angle_slider.setRange(int(WATERMARK_ANGLE_MIN), int(WATERMARK_ANGLE_MAX))
        self.angle_slider.setSingleStep(5)
        self.angle_slider.setPageStep(15)
        self.angle_slider.setValue(int(round(self._cfg.angle)))
        self.angle_slider.setMinimumWidth(130)
        self.angle_slider.setToolTip("负值向左下→右上倾斜（常用 -45°），0 为水平")
        angle_row.addWidget(self.angle_slider, 1)
        self.angle_spin = QDoubleSpinBox()
        self.angle_spin.setRange(WATERMARK_ANGLE_MIN, WATERMARK_ANGLE_MAX)
        self.angle_spin.setDecimals(1)
        self.angle_spin.setSingleStep(5.0)
        self.angle_spin.setSuffix("°")
        self.angle_spin.setValue(float(self._cfg.angle))
        self.angle_spin.setFixedWidth(76)
        angle_row.addWidget(self.angle_spin)
        form.addRow("倾斜角度", angle_row)

        # 密度
        density_row = QHBoxLayout()
        density_row.setSpacing(8)
        self.density_slider = QSlider(Qt.Horizontal)
        self.density_slider.setRange(WATERMARK_DENSITY_MIN, WATERMARK_DENSITY_MAX)
        self.density_slider.setSingleStep(5)
        self.density_slider.setValue(int(self._cfg.density))
        self.density_slider.setMinimumWidth(130)
        self.density_slider.setToolTip("水印平铺密度 10%–100%（默认 50%，越大越密）")
        density_row.addWidget(self.density_slider, 1)
        self.density_spin = QSpinBox()
        self.density_spin.setRange(WATERMARK_DENSITY_MIN, WATERMARK_DENSITY_MAX)
        self.density_spin.setSuffix("%")
        self.density_spin.setValue(int(self._cfg.density))
        self.density_spin.setFixedWidth(76)
        density_row.addWidget(self.density_spin)
        form.addRow("密度", density_row)

        # 字号
        size_row = QHBoxLayout()
        size_row.setSpacing(8)
        self.size_spin = QSpinBox()
        self.size_spin.setRange(WATERMARK_SIZE_MIN, WATERMARK_SIZE_MAX)
        self.size_spin.setSingleStep(2)
        self.size_spin.setSuffix(" pt")
        self.size_spin.setValue(int(self._cfg.size))
        self.size_spin.setFixedWidth(90)
        self.size_spin.setToolTip("水印文字大小（8–200 pt，默认 36）")
        size_row.addWidget(self.size_spin)
        self.chk_bold = QCheckBox("粗体")
        self.chk_bold.setChecked(bool(self._cfg.bold))
        self.chk_bold.setToolTip("水印文字是否加粗（默认开）")
        size_row.addWidget(self.chk_bold)
        size_row.addStretch(1)
        form.addRow("字号", size_row)

        # 应用范围
        self.scope_combo = QComboBox()
        total_label = f"全部页面（{self._total_pages or 0} 页）" if self._total_pages else "全部页面"
        self.scope_combo.addItem(total_label, "all")
        has_selected = 0 < self._selected_count < self._total_pages
        if has_selected:
            self.scope_combo.addItem(f"仅选中页（{self._selected_count} 页）", "selected")
        # 记住上一次选择的范围；没有历史记录时，有选中页就默认「仅选中页」，否则全部页面
        saved_scope = str(settings.get(WATERMARK_SCOPE_KEY, "") or "").strip().lower()
        if saved_scope == "selected" and has_selected:
            scope_index = 1
        elif saved_scope == "all":
            scope_index = 0
        else:
            scope_index = 1 if has_selected else 0
        self._default_scope_index = 1 if has_selected else 0
        self.scope_combo.setCurrentIndex(scope_index)
        self._initial_scope = self.scope()
        self.scope_combo.setToolTip(
            "水印要加到哪些页面：会记住上一次选择；没有记录时有选中页默认仅选中页，未选页时全部页面")
        form.addRow("应用范围", self.scope_combo)

        body.addWidget(group, 1)

        preview_group = QGroupBox("预览")
        self._preview_group = preview_group
        preview_lay = QVBoxLayout(preview_group)
        preview_lay.setContentsMargins(10, 12, 10, 8)
        preview_lay.setSpacing(6)
        self.preview = WatermarkPreview(self._page_size, preview_group)
        preview_lay.addWidget(self.preview, 1)
        preview_hint = QLabel("预览为当前页比例示意，实际按每页尺寸铺满")
        preview_hint.setObjectName("hint")
        preview_hint.setWordWrap(True)
        preview_lay.addWidget(preview_hint)
        body.addWidget(preview_group, 0)

        outer.addLayout(body)

        # 后台处理进度（V7.4）：点「应用水印」后对话框不关闭，显示 已处理 / 总页数 + 取消
        self.progress_panel = QWidget()
        progress_lay = QVBoxLayout(self.progress_panel)
        progress_lay.setContentsMargins(0, 0, 0, 0)
        progress_lay.setSpacing(6)
        progress_row = QHBoxLayout()
        progress_row.setSpacing(8)
        self.progress_label = QLabel("")
        self.progress_label.setObjectName("hint")
        self.progress_label.setWordWrap(True)
        progress_row.addWidget(self.progress_label, 1)
        self.btn_cancel_job = QPushButton("取消")
        self.btn_cancel_job.setToolTip("取消本次水印处理，原文档保持不变")
        self.btn_cancel_job.clicked.connect(self._request_cancel)
        progress_row.addWidget(self.btn_cancel_job)
        progress_lay.addLayout(progress_row)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(10)
        progress_lay.addWidget(self.progress_bar)
        self.progress_panel.setVisible(False)
        outer.addWidget(self.progress_panel)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.btn_reset = QPushButton("恢复默认")
        self.btn_reset.setToolTip("把水印参数恢复为常用默认值（内部资料 / 灰 #808080 / 25% / -45° / 密度 50）")
        self.btn_reset.clicked.connect(self.reset_defaults)
        footer.addWidget(self.btn_reset)
        footer.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self._buttons = buttons
        self.btn_apply = buttons.button(QDialogButtonBox.Ok)
        self.btn_apply.setText("应用水印")
        self.btn_apply.setObjectName("primary")
        self.btn_dialog_cancel = buttons.button(QDialogButtonBox.Cancel)
        self.btn_dialog_cancel.setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        footer.addWidget(buttons)
        outer.addLayout(footer)

        # 控件联动
        self.opacity_slider.valueChanged.connect(self._on_opacity_slider)
        self.opacity_spin.valueChanged.connect(self._on_opacity_spin)
        self.angle_slider.valueChanged.connect(self._on_angle_slider)
        self.angle_spin.valueChanged.connect(self._on_angle_spin)
        self.density_slider.valueChanged.connect(self._on_density_slider)
        self.density_spin.valueChanged.connect(self._on_density_spin)
        self.size_spin.valueChanged.connect(self._on_edited)
        self.chk_bold.toggled.connect(self._on_edited)

        self._refresh_color_button()
        self._refresh_preview()

    # ------------------------------------------------------------------ #
    def _refresh_color_button(self) -> None:
        color = _norm_color(self._cfg.color)
        name = _COLOR_NAMES.get(color, "自定义")
        self.btn_color.setIcon(_color_icon(color))
        self.btn_color.setText(f"{name}  {color}")

    def _refresh_preview(self) -> None:
        cfg = self.config()
        # 预览按编辑框里的原始文字显示：清空时展示空白页，不把默认文字硬塞回来
        cfg.text = self.text_edit.toPlainText()
        self.preview.set_config(cfg)

    def _on_edited(self, *_args) -> None:
        self._refresh_preview()

    def _on_opacity_slider(self, value: int) -> None:
        if self.opacity_spin.value() != value:
            self.opacity_spin.blockSignals(True)
            self.opacity_spin.setValue(value)
            self.opacity_spin.blockSignals(False)
        self._refresh_preview()

    def _on_opacity_spin(self, value: int) -> None:
        if self.opacity_slider.value() != value:
            self.opacity_slider.blockSignals(True)
            self.opacity_slider.setValue(value)
            self.opacity_slider.blockSignals(False)
        self._refresh_preview()

    def _on_angle_slider(self, value: int) -> None:
        if abs(self.angle_spin.value() - value) > 0.001:
            self.angle_spin.blockSignals(True)
            self.angle_spin.setValue(float(value))
            self.angle_spin.blockSignals(False)
        self._refresh_preview()

    def _on_angle_spin(self, value: float) -> None:
        deg = int(round(value))
        if self.angle_slider.value() != deg:
            self.angle_slider.blockSignals(True)
            self.angle_slider.setValue(deg)
            self.angle_slider.blockSignals(False)
        self._refresh_preview()

    def _on_density_slider(self, value: int) -> None:
        if self.density_spin.value() != value:
            self.density_spin.blockSignals(True)
            self.density_spin.setValue(value)
            self.density_spin.blockSignals(False)
        self._refresh_preview()

    def _on_density_spin(self, value: int) -> None:
        if self.density_slider.value() != value:
            self.density_slider.blockSignals(True)
            self.density_slider.setValue(value)
            self.density_slider.blockSignals(False)
        self._refresh_preview()

    def _choose_color(self) -> None:
        color = QColorDialog.getColor(QColor(self._cfg.color), self, "选择水印颜色")
        if color.isValid():
            self.set_color(color.name())

    def set_color(self, value: str) -> None:
        self._cfg.color = _norm_color(value)
        self._refresh_color_button()
        self._refresh_preview()

    def config(self) -> WatermarkConfig:
        return WatermarkConfig(
            text=self.text_edit.toPlainText(),
            color=self._cfg.color,
            opacity=int(self.opacity_spin.value()),
            angle=float(self.angle_spin.value()),
            density=int(self.density_spin.value()),
            size=int(self.size_spin.value()),
            bold=bool(self.chk_bold.isChecked()),
        ).normalized()

    def scope(self) -> str:
        data = self.scope_combo.currentData()
        return str(data or "all")

    def reset_defaults(self) -> None:
        """恢复常用默认值（不立刻落盘，关闭对话框时与初始值不同才写配置）。"""
        default = WatermarkConfig()
        self._syncing = True
        try:
            self.text_edit.setPlainText(default.text)
            self._cfg.color = default.color
            self.opacity_slider.setValue(default.opacity)
            self.opacity_spin.setValue(default.opacity)
            self.angle_slider.setValue(int(default.angle))
            self.angle_spin.setValue(default.angle)
            self.density_slider.setValue(default.density)
            self.density_spin.setValue(default.density)
            self.size_spin.setValue(default.size)
            self.chk_bold.setChecked(default.bold)
        finally:
            self._syncing = False
        if self.scope_combo.count() > 0:
            self.scope_combo.setCurrentIndex(self._default_scope_index)
        self._refresh_color_button()
        self._refresh_preview()

    # ------------------------------------------------------------------ #
    # 配置写回：用户改过才写（含应用范围），取消也保留最后改到的值
    # ------------------------------------------------------------------ #
    def _persist_if_changed(self) -> None:
        cfg = self.config()
        scope = self.scope()
        scope_to_save = scope
        # 当前没有部分选中时下拉里只有「全部页面」：不要因此冲掉上次记住的「仅选中页」
        if (self.scope_combo.count() == 1 and self.scope_combo.itemData(0) == "all"
                and str(self.settings.get(WATERMARK_SCOPE_KEY, "") or "").strip().lower() == "selected"):
            scope_to_save = "selected"
        if cfg != self._initial_cfg or scope != self._initial_scope:
            try:
                save_watermark_config(self.settings, cfg, scope_to_save)
            except Exception:  # noqa: BLE001
                pass
            self._initial_cfg = WatermarkConfig(**cfg.__dict__)
            self._initial_scope = scope

    # ------------------------------------------------------------------ #
    # 后台处理状态（V7.4）：确认后对话框不关闭，显示进度并允许取消
    # ------------------------------------------------------------------ #
    def _set_busy_controls(self, busy: bool) -> None:
        self._settings_group.setEnabled(not busy)
        self._preview_group.setEnabled(not busy)
        self.btn_reset.setEnabled(not busy)
        self.btn_apply.setEnabled(not busy)
        self.btn_apply.setText("正在处理…" if busy else "应用水印")
        self.btn_dialog_cancel.setEnabled(not busy)
        self.progress_panel.setVisible(True)

    def begin_preparing(self, total_pages: int) -> None:
        """点确认后由主窗口同步调用：进入忙碌状态（正在准备快照/工作副本）。"""
        self._apply_started = True
        self._busy = True
        self._cancelling = False
        self._close_after_cancel = False
        self.applied_pages = 0
        self.applied_in_dialog = False
        self._progress_total = max(0, int(total_pages))
        self._set_busy_controls(True)
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setValue(0)
        self.progress_label.setText(f"正在准备水印（共 {self._progress_total} 页）…")
        self.btn_cancel_job.setVisible(True)
        self.btn_cancel_job.setEnabled(False)
        self.btn_cancel_job.setText("取消")

    def begin_progress(self, total_pages: int) -> None:
        """后台线程真正开始逐页处理：启用取消按钮并显示 已处理 / 总页数。"""
        self._busy = True
        self._cancelling = False
        self._progress_total = max(1, int(total_pages))
        self._set_busy_controls(True)
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, self._progress_total)
        self.progress_bar.setValue(0)
        self.progress_label.setText(f"正在添加水印：0 / {self._progress_total} 页")
        self.btn_cancel_job.setVisible(True)
        self.btn_cancel_job.setEnabled(True)
        self.btn_cancel_job.setText("取消")

    def set_progress(self, done: int, total: int) -> None:
        total = max(1, int(total))
        done = max(0, min(int(done), total))
        self._progress_total = total
        self.progress_bar.setRange(0, total)
        self.progress_bar.setValue(done)
        if self._cancelling:
            self.progress_label.setText(f"正在取消…（已处理 {done} / {total} 页）")
        else:
            self.progress_label.setText(f"正在添加水印：{done} / {total} 页")

    def set_cancelling(self) -> None:
        if not self._busy:
            return
        self._cancelling = True
        self.btn_cancel_job.setEnabled(False)
        self.btn_cancel_job.setText("正在取消…")
        done = self.progress_bar.value()
        total = max(1, self._progress_total)
        self.progress_label.setText(f"正在取消…（已处理 {done} / {total} 页）")

    def _request_cancel(self) -> None:
        if not self._busy or self._cancelling:
            return
        self._close_after_cancel = False
        self.set_cancelling()
        self.cancelRequested.emit()

    def finish_success(self) -> None:
        """后台水印完成且主线程已接管新文档：关闭对话框（exec 返回 Accepted）。"""
        self._busy = False
        self._cancelling = False
        self._close_after_cancel = False
        self.applied_in_dialog = True
        self._set_busy_controls(False)
        self.progress_panel.setVisible(False)
        super().accept()

    def finish_cancel(self, message: str = "已取消，文档未修改") -> None:
        """取消完成：原文档不变；点窗口关闭触发取消时关闭对话框，否则回到设置状态可重试。"""
        self._busy = False
        self._cancelling = False
        close_after = self._close_after_cancel
        self._close_after_cancel = False
        self._set_busy_controls(False)
        if close_after:
            QDialog.reject(self)
            return
        self.progress_panel.setVisible(True)
        self.progress_bar.setVisible(False)
        self.btn_cancel_job.setVisible(False)
        self.progress_label.setText(message or "已取消，文档未修改")

    def finish_error(self, message: str) -> None:
        """处理失败：原文档不变；回到设置状态并显示失败原因，可调整后重试。"""
        self._busy = False
        self._cancelling = False
        close_after = self._close_after_cancel
        self._close_after_cancel = False
        self._set_busy_controls(False)
        if close_after:
            QDialog.reject(self)
            return
        self.progress_panel.setVisible(True)
        self.progress_bar.setVisible(False)
        self.btn_cancel_job.setVisible(False)
        self.progress_label.setText(f"添加水印失败：{message}")

    # ------------------------------------------------------------------ #
    # 确定 / 取消 / 关闭
    # ------------------------------------------------------------------ #
    def accept(self) -> None:  # noqa: D102
        if self._busy:
            return
        raw = self.text_edit.toPlainText().replace("\r\n", "\n").replace("\r", "\n")
        if not any(line.strip() for line in raw.split("\n")):
            QMessageBox.warning(self, "缺少水印文字", "请先输入至少一行水印文字，再应用水印。")
            self.text_edit.setFocus()
            return
        self._persist_if_changed()
        self._apply_started = False
        self.applied_pages = 0
        self.applied_in_dialog = False
        self.applyRequested.emit()
        # 没有主窗口异步处理器（如单元测试直接调 accept）时退回普通关闭
        if not self._apply_started and not self.applied_in_dialog:
            super().accept()

    def reject(self) -> None:  # noqa: D102
        if self._busy:
            # 处理中按 Esc / 点窗口关闭：先请求取消，等后台线程安全停下再关闭
            if not self._cancelling:
                self._close_after_cancel = True
                self.set_cancelling()
                self.cancelRequested.emit()
            return
        self._persist_if_changed()
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._busy:
            event.ignore()
            self.reject()
            return
        super().closeEvent(event)

    def done(self, result: int) -> None:  # noqa: D102
        # 点窗口右上角关闭也走这里：先记住用户改过的参数（处理中不允许直接关闭）
        if self._busy:
            if result != QDialog.Accepted:
                self.reject()
            return
        self._persist_if_changed()
        super().done(result)