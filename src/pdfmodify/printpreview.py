"""打印预览与打印输出（V6）。

Ctrl+P 打开「打印预览」：左边按纸张真实比例画出当前这一张纸（纸面、页边距虚线、
页面内容的位置和大小），右边选打印机、页码范围、纸张、方向、页边距、缩放、份数。
预览与打印共用同一套排版计算（fit_rect），点「打印」时把同样的内容按打印机分辨率输出。

坐标约定：
- 排版统一用 pt（1/72 英寸）；
- 预览里纸张坐标原点在纸张左上角，页面内容画在「纸边距」之内；
- 打印时 QPrinter 的可打印区（pageRect，已扣掉设置的页边距和打印机硬件边距）
  就是 QPainter 的坐标区域：原点在可打印区左上角，按 dpi/72 缩放后就是 pt 坐标，
  所以打印直接把页面内容排进可打印区，超出部分由 clip 裁掉（与预览一致）。
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from dataclasses import dataclass

from PySide6.QtCore import QMarginsF, QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QPageLayout, QPageSize, QPainter, QPen, QPixmap,
                           QTransform)
from PySide6.QtPrintSupport import QPrinter, QPrinterInfo
from PySide6.QtWidgets import (QApplication, QComboBox, QDoubleSpinBox, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QRadioButton, QSpinBox, QVBoxLayout, QWidget)

from . import pdfcore, templates
from .dialogs import FitDialog
from .render import pixmap_to_qimage
from .theme import colors, system_theme

_LOG = logging.getLogger(__name__)

MM_TO_PT = 72.0 / 25.4

# 打印位图用 300 dpi（A4 约 2480px 宽），再高对打印质量几乎没区别，只会更慢更占内存
PRINT_DPI = 300.0
PRINT_MAX_PX = 4200
# 屏幕预览用 200 dpi，足够清晰也不卡
PREVIEW_DPI = 200.0
PREVIEW_MAX_PX = 2200
PREVIEW_CACHE_PAGES = 8
PREVIEW_MARGIN_PX = 26.0

PAPER_CHOICES: tuple[str, ...] = ("A4", "A3", "A5", "B5", "Letter")
PAPER_LABELS: dict[str, str] = {
    "A4": "A4（210 × 297 mm）",
    "A3": "A3（297 × 420 mm）",
    "A5": "A5（148 × 210 mm）",
    "B5": "B5（176 × 250 mm）",
    "Letter": "Letter（8.5 × 11 in）",
}
PAPER_SHORT: dict[str, str] = {key: key for key in PAPER_CHOICES}

ORIENTATIONS: tuple[tuple[str, str], ...] = (("portrait", "纵向"), ("landscape", "横向"))
SCALE_MODES: tuple[tuple[str, str], ...] = (("fit", "适合纸张"), ("actual", "实际大小 100%"))

DEFAULT_PAPER = "A4"
DEFAULT_ORIENTATION = "portrait"
DEFAULT_MARGIN_MM = 10.0
DEFAULT_SCALE = "fit"
DEFAULT_COPIES = 1
MARGIN_MIN_MM = 0.0
MARGIN_MAX_MM = 50.0


class PrintError(Exception):
    """打印启动失败（无法创建 QPainter 等）。"""


@dataclass
class PrintSetup:
    """一次打印的纸张与排版设置。"""

    paper: str = DEFAULT_PAPER
    orientation: str = DEFAULT_ORIENTATION
    margin_mm: float = DEFAULT_MARGIN_MM
    scale_mode: str = DEFAULT_SCALE
    copies: int = DEFAULT_COPIES


# --------------------------------------------------------------------------- #
# 纸张 / 页码范围 / 排版（纯函数，预览与打印共用）
# --------------------------------------------------------------------------- #
def paper_size_pt(paper: str, orientation: str) -> tuple[float, float]:
    """纸张尺寸（pt）。横向时把宽高对调。"""
    width, height = templates.PAPER_SIZES.get(str(paper), templates.PAPER_SIZES["A4"])
    if orientation == "landscape":
        width, height = height, width
    return float(width), float(height)


def parse_page_range(text: str, total: int) -> list[int]:
    """把 "1-3,5" 解析成 0 起始的页索引（按输入顺序、去重）。

    1 起始、两端都包含；中英文逗号 / 顿号 / 分号 / 空格都能当分隔符，
    连字符支持 "-" / "－" / "—" / "–"。非法输入抛 ValueError（中文提示直接上界面）。
    """
    raw = str(text or "")
    for dash in ("－", "—", "–", "~", "～"):
        raw = raw.replace(dash, "-")
    for sep in ("，", "、", "；", ";", "\t", "\n", " "):
        raw = raw.replace(sep, ",")
    tokens = [tok.strip() for tok in raw.split(",") if tok.strip()]
    if not tokens:
        raise ValueError("请输入页码范围，例如 1-3,5")
    if total <= 0:
        raise ValueError("当前没有可打印的页面")
    result: list[int] = []
    seen: set[int] = set()
    for tok in tokens:
        if tok.count("-") > 1:
            raise ValueError(f"“{tok}” 不是有效的页码范围")
        if "-" in tok:
            left, right = (part.strip() for part in tok.split("-", 1))
            if not left.isdigit() or not right.isdigit():
                raise ValueError(f"“{tok}” 不是有效的页码范围")
            start, end = int(left), int(right)
            if start < 1 or end < 1 or start > total or end > total:
                raise ValueError(f"“{tok}” 超出页码范围（1~{total}）")
            if start > end:
                raise ValueError(f"“{tok}” 起始页大于结束页")
            numbers = range(start, end + 1)
        else:
            if not tok.isdigit():
                raise ValueError(f"“{tok}” 不是有效的页码")
            number = int(tok)
            if number < 1 or number > total:
                raise ValueError(f"页码 {number} 超出范围（1~{total}）")
            numbers = (number,)
        for number in numbers:
            index = number - 1
            if index not in seen:
                seen.add(index)
                result.append(index)
    return result


def fit_rect(page_w: float, page_h: float, area_w: float, area_h: float,
             scale_mode: str = "fit") -> tuple[float, float, float, float]:
    """页面在可打印区里的位置和大小 (x, y, w, h)，单位 pt，相对可打印区左上角。

    - fit：等比缩放到刚好放进可打印区（小页会放大）；
    - actual：1:1（1 pt 纸面 = 1 pt 页面），居中；比可打印区大时由调用方裁掉超出部分。
    """
    if page_w <= 0 or page_h <= 0 or area_w <= 0 or area_h <= 0:
        return 0.0, 0.0, max(0.0, page_w), max(0.0, page_h)
    if scale_mode == "actual":
        factor = 1.0
    else:
        factor = min(area_w / page_w, area_h / page_h)
    width = page_w * factor
    height = page_h * factor
    return (area_w - width) / 2.0, (area_h - height) / 2.0, width, height


def render_ref_pixmap(model, ref, target_width_px: float, max_width_px: int) -> QPixmap:
    """把一页渲染成 QPixmap（含用户旋转，width 指旋转前页面渲染的像素宽）。

    旋转 90°/270° 时渲染后再转位图，与画布、导出 PDF 的朝向一致。
    """
    doc = model.doc_of(ref)
    if doc is None:
        raise RuntimeError("文档已关闭")
    pw, ph = model.page_size(ref)
    if pw <= 0 or ph <= 0:
        raise RuntimeError("页面尺寸非法")
    width_px = max(64.0, min(float(max_width_px), float(target_width_px)))
    pix = pdfcore.render_page_pixmap(doc, ref.page_no, width_px)
    pm = QPixmap.fromImage(pixmap_to_qimage(pix))
    rot = int(ref.rotate or 0) % 360
    if rot:
        pm = pm.transformed(QTransform().rotate(rot), Qt.SmoothTransformation)
    return pm


# --------------------------------------------------------------------------- #
# 打印机配置与输出
# --------------------------------------------------------------------------- #
def configure_printer(printer: QPrinter, setup: PrintSetup) -> None:
    """按 setup 设置打印机的纸张、方向、页边距、份数。"""
    paper = setup.paper if setup.paper in PAPER_CHOICES else DEFAULT_PAPER
    page_id = getattr(QPageSize.PageSizeId, paper, QPageSize.PageSizeId.A4)
    printer.setPageSize(QPageSize(page_id))
    orientation = (QPageLayout.Landscape if setup.orientation == "landscape"
                   else QPageLayout.Portrait)
    printer.setPageOrientation(orientation)
    margin = max(MARGIN_MIN_MM, min(MARGIN_MAX_MM, float(setup.margin_mm)))
    printer.setPageMargins(QMarginsF(margin, margin, margin, margin),
                           QPageLayout.Millimeter)
    printer.setCopyCount(max(1, min(99, int(setup.copies))))


def print_refs(printer: QPrinter, model, refs, setup: PrintSetup | None = None) -> tuple[int, int]:
    """把 refs 画到 printer 上，返回 (成功输出页数, 渲染失败页数)。

    setup 不为 None 时先按它配置打印机（纸张 / 方向 / 页边距 / 份数）；
    为 None 时沿用 printer 当前设置，按可打印区等比适配（兼容直接传 QPrinter 的自检）。
    每一页都按可打印区重新居中适配，页与页之间只对成功绘制的页 newPage，
    不会因为某页渲染失败多出空白页。
    """
    if setup is not None:
        configure_printer(printer, setup)
    painter = QPainter()
    if not painter.begin(printer):
        raise PrintError("无法启动打印机")
    drawn = 0
    failures = 0
    try:
        dpi = float(printer.resolution()) or 72.0
        page_rect = printer.pageRect(QPrinter.DevicePixel)
        area_w = page_rect.width() * 72.0 / dpi
        area_h = page_rect.height() * 72.0 / dpi
        if area_w <= 0 or area_h <= 0:
            area_w, area_h = 595.28, 841.89
        scale_mode = setup.scale_mode if setup is not None else "fit"
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.scale(dpi / 72.0, dpi / 72.0)
        for ref in refs:
            try:
                disp_w, disp_h = model.display_size(ref)
                x, y, w, h = fit_rect(disp_w, disp_h, area_w, area_h, scale_mode)
                pw, _ph = model.page_size(ref)
                pm = render_ref_pixmap(model, ref, pw / 72.0 * PRINT_DPI, PRINT_MAX_PX)
            except Exception as exc:  # noqa: BLE001
                _LOG.warning("打印渲染失败 page=%s: %s", getattr(ref, "page_no", "?"), exc)
                failures += 1
                continue
            if drawn > 0:
                printer.newPage()
            painter.save()
            painter.setClipRect(QRectF(0.0, 0.0, area_w, area_h))
            painter.drawPixmap(QRectF(x, y, w, h), pm, QRectF(pm.rect()))
            painter.restore()
            drawn += 1
        return drawn, failures
    finally:
        painter.end()


# --------------------------------------------------------------------------- #
# 预览画布
# --------------------------------------------------------------------------- #
class PreviewCanvas(QWidget):
    """深色底上按比例画一张白纸 + 页面内容；滚轮 / 方向键翻页。"""

    navigate = Signal(int)   # -1 上一张 / +1 下一张

    def __init__(self, theme: str = "dark", parent=None) -> None:
        super().__init__(parent)
        self.theme = theme
        self.setMinimumSize(420, 460)
        self.setFocusPolicy(Qt.StrongFocus)
        self._pm: QPixmap | None = None
        self._paper: tuple[float, float] = paper_size_pt(DEFAULT_PAPER, DEFAULT_ORIENTATION)
        self._margin_mm = DEFAULT_MARGIN_MM
        self._page_rect: tuple[float, float, float, float] | None = None
        self._message = ""

    def set_content(self, pm: QPixmap | None, paper: tuple[float, float], margin_mm: float,
                    page_rect: tuple[float, float, float, float] | None,
                    message: str = "") -> None:
        self._pm = pm
        self._paper = (float(paper[0]), float(paper[1]))
        self._margin_mm = float(margin_mm)
        self._page_rect = page_rect
        self._message = message
        self.update()

    # ---- 翻页 ----
    def wheelEvent(self, event) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta:
            self.navigate.emit(-1 if delta > 0 else 1)
            event.accept()
        else:
            super().wheelEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        if key in (Qt.Key_Left, Qt.Key_Up, Qt.Key_PageUp):
            self.navigate.emit(-1)
            return
        if key in (Qt.Key_Right, Qt.Key_Down, Qt.Key_PageDown, Qt.Key_Space):
            self.navigate.emit(1)
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        try:
            self._paint(painter)
        finally:
            painter.end()

    def _paint(self, painter: QPainter) -> None:
        c = colors(self.theme)
        w, h = float(self.width()), float(self.height())
        painter.fillRect(self.rect(), QColor(c["bg"]))

        paper_w, paper_h = self._paper
        if paper_w <= 0 or paper_h <= 0 or w <= 0 or h <= 0:
            return
        scale = min((w - 2 * PREVIEW_MARGIN_PX) / paper_w,
                    (h - 2 * PREVIEW_MARGIN_PX) / paper_h)
        if scale <= 0:
            return
        pw_px, ph_px = paper_w * scale, paper_h * scale
        ox = (w - pw_px) / 2.0
        oy = (h - ph_px) / 2.0
        paper_rect = QRectF(ox, oy, pw_px, ph_px)

        # 纸张投影 + 纸面
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 48))
        painter.drawRoundedRect(paper_rect.translated(0.0, 4.0), 3.0, 3.0)
        border = QColor(0, 0, 0, 96) if self.theme != "light" else QColor(0, 0, 0, 46)
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRect(paper_rect)

        margin_px = self._margin_mm * MM_TO_PT * scale
        area = paper_rect.adjusted(margin_px, margin_px, -margin_px, -margin_px)

        if area.width() > 1.0 and area.height() > 1.0:
            painter.save()
            painter.setClipRect(area)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            if self._pm is not None and self._page_rect is not None:
                px, py, pw_pt, ph_pt = self._page_rect
                target = QRectF(ox + px * scale, oy + py * scale,
                                pw_pt * scale, ph_pt * scale)
                painter.drawPixmap(target, self._pm, QRectF(self._pm.rect()))
            painter.restore()
            # 可打印区虚线框（页边距）
            painter.setPen(QPen(QColor(120, 130, 142, 130), 1.0, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(area)

        if self._message:
            painter.setPen(QColor("#7A828C"))
            font = painter.font()
            font.setPointSizeF(10.5)
            painter.setFont(font)
            painter.drawText(paper_rect.adjusted(24.0, 24.0, -24.0, -24.0),
                             Qt.AlignCenter | Qt.TextWordWrap, self._message)


# --------------------------------------------------------------------------- #
# 打印预览对话框
# --------------------------------------------------------------------------- #
class PrintPreviewDialog(FitDialog):
    """打印预览 + 打印设置。exec() 返回 Accepted 表示已发送打印，页数见 total_printed。"""

    def __init__(self, model, all_refs, selected_refs, settings=None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("打印预览")
        self.setMinimumSize(880, 600)
        self.resize(1140, 770)
        self.model = model
        self.all_refs = list(all_refs)
        self.selected_refs = list(selected_refs)
        self.settings = settings
        self.theme_name = getattr(parent, "theme_name", None) or system_theme()
        self._cache: "OrderedDict[tuple, QPixmap]" = OrderedDict()
        self._print_refs: list = []
        self._preview_index = 0
        self._range_error = ""
        self._loading = True
        self.total_printed = 0
        # 测试可替换成返回 QPrinter.PdfFormat 的工厂，把「打印」输出成 PDF 核对
        self._printer_factory = None
        self._printers = [info.printerName() for info in QPrinterInfo.availablePrinters()]

        self._build_ui()
        self._load_saved()
        self._loading = False
        self._refresh_refs(reset_index=True)

    # ------------------------------------------------------------------ #
    # 界面
    # ------------------------------------------------------------------ #
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        body = QHBoxLayout()
        body.setSpacing(14)

        # 左：预览 + 翻页
        left = QVBoxLayout()
        left.setSpacing(8)
        self.preview = PreviewCanvas(self.theme_name, self)
        self.preview.navigate.connect(self._step_preview)
        left.addWidget(self.preview, 1)

        nav = QHBoxLayout()
        nav.setSpacing(8)
        self.btn_prev = QPushButton("上一张")
        self.btn_prev.setToolTip("查看上一张（预览区滚轮向上 / ← / PgUp）")
        self.btn_prev.clicked.connect(lambda: self._step_preview(-1))
        nav.addWidget(self.btn_prev)
        self.lbl_nav = QLabel("第 0 / 0 张")
        self.lbl_nav.setAlignment(Qt.AlignCenter)
        nav.addWidget(self.lbl_nav, 1)
        self.btn_next = QPushButton("下一张")
        self.btn_next.setToolTip("查看下一张（预览区滚轮向下 / → / PgDn）")
        self.btn_next.clicked.connect(lambda: self._step_preview(1))
        nav.addWidget(self.btn_next)
        left.addLayout(nav)
        body.addLayout(left, 1)

        # 右：设置
        right_wrap = QWidget(self)
        right_wrap.setFixedWidth(328)
        right = QVBoxLayout(right_wrap)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(10)

        # 打印机
        printer_box = QGroupBox("打印机")
        pl = QVBoxLayout(printer_box)
        pl.setSpacing(6)
        self.cmb_printer = QComboBox()
        if self._printers:
            self.cmb_printer.addItems(self._printers)
            default_name = QPrinterInfo.defaultPrinterName()
            if default_name in self._printers:
                self.cmb_printer.setCurrentText(default_name)
        else:
            self.cmb_printer.addItem("未检测到打印机")
            self.cmb_printer.setEnabled(False)
        pl.addWidget(self.cmb_printer)
        if not self._printers:
            hint = QLabel("系统里没有可用打印机：可以先看预览，无法打印")
            hint.setObjectName("hint")
            hint.setWordWrap(True)
            pl.addWidget(hint)
        right.addWidget(printer_box)

        # 打印范围
        range_box = QGroupBox("打印范围")
        rl = QVBoxLayout(range_box)
        rl.setSpacing(6)
        self.radio_all = QRadioButton(f"全部页（{len(self.all_refs)} 页）")
        self.radio_all.setChecked(True)
        rl.addWidget(self.radio_all)
        self.radio_selected = QRadioButton(f"选中的页（{len(self.selected_refs)} 页）")
        self.radio_selected.setEnabled(bool(self.selected_refs))
        if not self.selected_refs:
            self.radio_selected.setToolTip("当前没有选中页面；在主页面上按住 Ctrl 点页面可多选")
        rl.addWidget(self.radio_selected)
        self.radio_range = QRadioButton("自定义页码范围")
        rl.addWidget(self.radio_range)
        self.edit_range = QLineEdit()
        self.edit_range.setPlaceholderText("如 1-3,5（按当前页序，从 1 开始）")
        self.edit_range.setToolTip("支持 1-3,5 的写法；逗号、空格、顿号都可以分隔；按回车定位到第一页")
        self.edit_range.setEnabled(False)
        rl.addWidget(self.edit_range)
        self.lbl_range_error = QLabel("")
        self.lbl_range_error.setStyleSheet("color:#E5484D;")
        self.lbl_range_error.setWordWrap(True)
        self.lbl_range_error.hide()
        rl.addWidget(self.lbl_range_error)
        right.addWidget(range_box)

        # 纸张与排版
        paper_box = QGroupBox("纸张与排版")
        form = QFormLayout(paper_box)
        form.setSpacing(7)
        self.cmb_paper = QComboBox()
        for name in PAPER_CHOICES:
            self.cmb_paper.addItem(PAPER_LABELS[name], name)
        form.addRow("纸张", self.cmb_paper)
        self.cmb_orientation = QComboBox()
        for key, label in ORIENTATIONS:
            self.cmb_orientation.addItem(label, key)
        form.addRow("方向", self.cmb_orientation)
        self.spin_margin = QDoubleSpinBox()
        self.spin_margin.setRange(MARGIN_MIN_MM, MARGIN_MAX_MM)
        self.spin_margin.setSingleStep(1.0)
        self.spin_margin.setDecimals(1)
        self.spin_margin.setSuffix(" mm")
        self.spin_margin.setToolTip("纸张四边留白；页面按可打印区居中适配")
        form.addRow("页边距", self.spin_margin)
        self.cmb_scale = QComboBox()
        for key, label in SCALE_MODES:
            self.cmb_scale.addItem(label, key)
        self.cmb_scale.setToolTip("适合纸张：等比缩放居中，完整显示整页；实际大小：1:1 输出，超出纸张的部分会被裁掉")
        form.addRow("缩放", self.cmb_scale)
        self.spin_copies = QSpinBox()
        self.spin_copies.setRange(1, 99)
        self.spin_copies.setSuffix(" 份")
        form.addRow("份数", self.spin_copies)
        right.addWidget(paper_box)
        right.addStretch(1)
        body.addWidget(right_wrap, 0)
        root.addLayout(body, 1)

        # 底部：摘要 + 按钮
        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.lbl_summary = QLabel("")
        self.lbl_summary.setObjectName("hint")
        footer.addWidget(self.lbl_summary, 1)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setAutoDefault(False)
        self.btn_cancel.clicked.connect(self.reject)
        footer.addWidget(self.btn_cancel)
        self.btn_print = QPushButton("打印")
        self.btn_print.setObjectName("primary")
        self.btn_print.setAutoDefault(False)
        self.btn_print.setDefault(False)
        self.btn_print.clicked.connect(self.start_print)
        footer.addWidget(self.btn_print)
        root.addLayout(footer)

        # 信号：选项一变立刻刷新预览（初始化期间 _loading 挡掉）
        self.radio_all.toggled.connect(self._on_scope_changed)
        self.radio_selected.toggled.connect(self._on_scope_changed)
        self.radio_range.toggled.connect(self._on_scope_changed)
        self.edit_range.textChanged.connect(self._on_range_text_changed)
        self.edit_range.returnPressed.connect(self._on_range_submitted)
        self.cmb_paper.currentIndexChanged.connect(self._on_layout_changed)
        self.cmb_orientation.currentIndexChanged.connect(self._on_layout_changed)
        self.spin_margin.valueChanged.connect(self._on_layout_changed)
        self.cmb_scale.currentIndexChanged.connect(self._on_layout_changed)
        self.spin_copies.valueChanged.connect(self._on_copies_changed)

    # ------------------------------------------------------------------ #
    # 读写设置
    # ------------------------------------------------------------------ #
    def _set_combo_data(self, combo: QComboBox, value: str) -> None:
        index = combo.findData(value)
        combo.setCurrentIndex(index if index >= 0 else 0)

    def _load_saved(self) -> None:
        s = self.settings

        def saved(key: str, default):
            if s is None:
                return default
            try:
                return s.get(key, default)
            except Exception:  # noqa: BLE001
                return default

        self._set_combo_data(self.cmb_paper, str(saved("print_paper", DEFAULT_PAPER)))
        self._set_combo_data(self.cmb_orientation,
                             str(saved("print_orientation", DEFAULT_ORIENTATION)))
        try:
            margin = float(saved("print_margin_mm", DEFAULT_MARGIN_MM))
        except (TypeError, ValueError):
            margin = DEFAULT_MARGIN_MM
        if not (MARGIN_MIN_MM <= margin <= MARGIN_MAX_MM):
            margin = DEFAULT_MARGIN_MM
        self.spin_margin.setValue(margin)
        self._set_combo_data(self.cmb_scale, str(saved("print_scale", DEFAULT_SCALE)))
        try:
            copies = int(saved("print_copies", DEFAULT_COPIES))
        except (TypeError, ValueError):
            copies = DEFAULT_COPIES
        if not (1 <= copies <= 99):
            copies = DEFAULT_COPIES
        self.spin_copies.setValue(copies)
        # 有选中页时默认打选中页（延续 V5 Ctrl+P 的习惯），否则全部页
        if self.selected_refs:
            self.radio_selected.setChecked(True)
        else:
            self.radio_all.setChecked(True)

    def _persist(self, setup: PrintSetup) -> None:
        if self.settings is None:
            return
        try:
            self.settings.set("print_paper", setup.paper)
            self.settings.set("print_orientation", setup.orientation)
            self.settings.set("print_margin_mm", float(setup.margin_mm))
            self.settings.set("print_scale", setup.scale_mode)
            self.settings.set("print_copies", int(setup.copies))
            self.settings.save()
        except Exception:  # noqa: BLE001
            _LOG.warning("保存打印设置失败", exc_info=True)

    def current_setup(self) -> PrintSetup:
        orientation = str(self.cmb_orientation.currentData() or DEFAULT_ORIENTATION)
        if orientation not in ("portrait", "landscape"):
            orientation = DEFAULT_ORIENTATION
        paper = str(self.cmb_paper.currentData() or DEFAULT_PAPER)
        if paper not in PAPER_CHOICES:
            paper = DEFAULT_PAPER
        scale_mode = str(self.cmb_scale.currentData() or DEFAULT_SCALE)
        if scale_mode not in ("fit", "actual"):
            scale_mode = DEFAULT_SCALE
        return PrintSetup(paper=paper, orientation=orientation,
                          margin_mm=float(self.spin_margin.value()),
                          scale_mode=scale_mode, copies=int(self.spin_copies.value()))

    # ------------------------------------------------------------------ #
    # 范围 / 刷新
    # ------------------------------------------------------------------ #
    def _on_scope_changed(self, _checked: bool = False) -> None:
        if self._loading:
            return
        self.edit_range.setEnabled(self.radio_range.isChecked())
        if self.radio_range.isChecked():
            self.edit_range.setFocus()
        self._refresh_refs(reset_index=not self.radio_range.isChecked())

    def _on_range_text_changed(self, _text: str) -> None:
        if self._loading:
            return
        self._refresh_refs(reset_index=True)

    def _on_range_submitted(self) -> None:
        if self._loading:
            return
        self._refresh_refs(reset_index=True)

    def _on_layout_changed(self, *_args) -> None:
        if self._loading:
            return
        self._refresh_preview()

    def _on_copies_changed(self, *_args) -> None:
        if self._loading:
            return
        self._update_footer(len(self._print_refs))

    def _collect_refs(self) -> tuple[list, str]:
        """按当前范围选项返回 (页面引用列表, 错误提示)。"""
        if self.radio_selected.isChecked() and self.selected_refs:
            return list(self.selected_refs), ""
        if self.radio_range.isChecked():
            try:
                indices = parse_page_range(self.edit_range.text(), len(self.all_refs))
            except ValueError as exc:
                return [], str(exc)
            return [self.all_refs[i] for i in indices], ""
        return list(self.all_refs), ""

    def _refresh_refs(self, reset_index: bool = False) -> None:
        refs, error = self._collect_refs()
        self._print_refs = refs
        self._range_error = error
        self.lbl_range_error.setVisible(bool(error))
        self.lbl_range_error.setText(error)
        if reset_index:
            self._preview_index = 0
        if refs:
            self._preview_index = max(0, min(self._preview_index, len(refs) - 1))
        else:
            self._preview_index = 0
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        paper_w, paper_h = paper_size_pt(self.current_setup().paper,
                                         self.current_setup().orientation)
        margin = float(self.spin_margin.value())
        refs = self._print_refs
        n = len(refs)
        if n == 0:
            message = self._range_error or "没有可打印的页面"
            self.preview.set_content(None, (paper_w, paper_h), margin, None, message)
            self.lbl_nav.setText("第 0 / 0 张")
            self.btn_prev.setEnabled(False)
            self.btn_next.setEnabled(False)
        else:
            ref = refs[self._preview_index]
            message = ""
            try:
                pm, page_rect = self._render_preview_page(ref, paper_w, paper_h, margin)
            except Exception as exc:  # noqa: BLE001
                _LOG.warning("预览渲染失败: %s", exc)
                pm, page_rect, message = None, None, "这一页渲染失败"
            self.preview.set_content(pm, (paper_w, paper_h), margin, page_rect, message)
            self.lbl_nav.setText(f"第 {self._preview_index + 1} / {n} 张")
            self.btn_prev.setEnabled(n > 1)
            self.btn_next.setEnabled(n > 1)
        self._update_footer(n)

    def _render_preview_page(self, ref, paper_w: float, paper_h: float,
                             margin_mm: float) -> tuple[QPixmap, tuple[float, float, float, float]]:
        setup = self.current_setup()
        margin_pt = margin_mm * MM_TO_PT
        area_w = max(1.0, paper_w - 2.0 * margin_pt)
        area_h = max(1.0, paper_h - 2.0 * margin_pt)
        disp_w, disp_h = self.model.display_size(ref)
        dx, dy, w, h = fit_rect(disp_w, disp_h, area_w, area_h, setup.scale_mode)
        page_rect = (margin_pt + dx, margin_pt + dy, w, h)
        target_w = max(180.0, min(float(PREVIEW_MAX_PX), w / 72.0 * PREVIEW_DPI))
        key = (ref.uid, int(ref.rotate or 0) % 360, int(round(target_w)))
        pm = self._cache.get(key)
        if pm is not None:
            self._cache.move_to_end(key)
        else:
            pw, ph = self.model.page_size(ref)
            # render_ref_pixmap 的宽度指旋转前页面渲染像素宽；
            # 旋转 90°/270° 时位图宽高互换，按旋转前的宽高比换算成显示宽度像素
            rot = int(ref.rotate or 0) % 360
            render_w = target_w * (pw / ph if (rot in (90, 270) and ph > 0) else 1.0)
            pm = render_ref_pixmap(self.model, ref, render_w, PREVIEW_MAX_PX)
            self._cache[key] = pm
            while len(self._cache) > PREVIEW_CACHE_PAGES:
                self._cache.popitem(last=False)
        return pm, page_rect

    def _update_footer(self, count: int) -> None:
        setup = self.current_setup()
        orient = "横向" if setup.orientation == "landscape" else "纵向"
        paper = setup.paper
        if count:
            parts = [f"共 {count} 页", f"{PAPER_SHORT.get(paper, paper)} {orient}",
                     f"页边距 {setup.margin_mm:g} mm"]
            if setup.copies > 1:
                parts.append(f"每页 {setup.copies} 份")
        else:
            parts = ["没有可打印的页面"]
        self.lbl_summary.setText(" · ".join(parts))
        self.btn_print.setEnabled(bool(count) and bool(self._printers) and not self._range_error)
        self.btn_print.setToolTip("" if self._printers else "系统里没有可用打印机")

    def _step_preview(self, delta: int) -> None:
        n = len(self._print_refs)
        if n <= 1:
            return
        self._preview_index = (self._preview_index + int(delta)) % n
        self._refresh_preview()

    # ------------------------------------------------------------------ #
    # 打印
    # ------------------------------------------------------------------ #
    def _build_printer(self) -> QPrinter:
        printer = QPrinter(QPrinter.HighResolution)
        name = self.cmb_printer.currentText()
        if name and self._printers:
            printer.setPrinterName(name)
        return printer

    def start_print(self) -> None:
        refs = list(self._print_refs)
        if not refs or self._range_error:
            return
        if not self._printers:
            return
        setup = self.current_setup()
        printer = self._printer_factory() if self._printer_factory else self._build_printer()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            total, failures = print_refs(printer, self.model, refs, setup)
        except PrintError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "无法打印", str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            _LOG.exception("打印失败")
            QMessageBox.warning(self, "打印失败", str(exc))
            return
        QApplication.restoreOverrideCursor()
        self._persist(setup)
        self.total_printed = total
        if failures:
            QMessageBox.warning(self, "打印", f"有 {failures} 页渲染失败，已跳过")
        if total <= 0:
            QMessageBox.warning(self, "打印", "没有任何页面发送到打印机")
            return
        self.accept()