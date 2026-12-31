"""主窗口：工具栏 + 搜索条 + 标密条 + 表单条 + 页面画布 + 状态栏。"""

from __future__ import annotations

import os
import secrets
import string
import traceback
from datetime import datetime

from PySide6.QtCore import (QEvent, QPoint, QRect, QRectF, QSize, QStandardPaths, Qt, QTimer, Signal)
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QKeySequence
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QFontComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
                               QMenu, QMessageBox, QPlainTextEdit, QProgressDialog, QPushButton,
                               QSlider, QToolBar, QToolButton, QVBoxLayout, QWidget, QWidgetAction)

from . import APP_NAME, __version__, fileassoc, paths, pdfcore, systemfonts, templates
from .canvas import Canvas
from .icons import app_icon, make_icon
from .model import Model
from .paths import native_path
from .search import SearchEngine
from .settings import (ANNOT_COLORS, ANNOT_DEFAULT_COLOR, ANNOT_DEFAULT_SHAPE,
                       ANNOT_DEFAULT_WIDTH, ANNOT_SHAPES, ANNOT_WIDTH_MAX, ANNOT_WIDTH_MIN,
                       JPG_DPI_DEFAULT, JPG_DPI_MAX, JPG_DPI_MIN, JPG_QUALITY_CHOICES,
                       JPG_QUALITY_DEFAULT, Settings)
from .signature import (import_signature_png, list_signature_files, signature_display_name,
                        sort_signature_paths, validate_signature_png)
from .textstyle import DEFAULT_ANNOT_FONT
from .theme import apply_palette, system_theme

# V7 启动提速：对话框（dialogs）和打印预览（printpreview，含 QtPrintSupport）
# 只有点菜单/工具栏时才用到，启动时不导入。仍通过模块属性懒加载，
# 所以 `from pdfmodify.mainwindow import SaveDialog` 以及测试里
# `mainwindow.SaveDialog = ...` 的替换写法都照常有效。
_LAZY_ATTRS: dict[str, str] = {
    "ExtractDialog": "dialogs", "JpegExportDialog": "dialogs", "NupDialog": "dialogs",
    "PasswordDialog": "dialogs", "SaveDialog": "dialogs", "SignatureDialog": "dialogs",
    "SplitDialog": "dialogs", "signature_preview_pixmap": "dialogs",
    # V7.3：水印设置对话框及其参数/预览全部懒加载——不点「水印」不导入 watermarks
    "WatermarkDialog": "watermarks",
    "PrintError": "printpreview", "PrintPreviewDialog": "printpreview", "print_refs": "printpreview",
}


def __getattr__(name: str):
    module_name = _LAZY_ATTRS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    value = getattr(importlib.import_module(f".{module_name}", __package__), name)
    globals()[name] = value   # 缓存成普通模块属性（之后测试替换 / 再次访问都直接命中）
    return value


def _lazy_attr(name: str):
    """取懒加载的对话框/打印类：已加载（或被测试替换）就直接用，否则按需导入。"""
    value = globals().get(name)
    return value if value is not None else __getattr__(name)


def _rects_close(a: QRectF, b: QRectF, tol: float = 1.0) -> bool:
    """两个矩形是不是同一处（容差 tol pt）。"""
    return (abs(a.x() - b.x()) <= tol and abs(a.y() - b.y()) <= tol
            and abs(a.width() - b.width()) <= tol and abs(a.height() - b.height()) <= tol)


class MainWindow(QMainWindow):
    # V7.1：signature 目录后台加载完成（代次, 可用路径列表, 旧版 signature_path 迁移后的路径）
    signatureLibraryLoaded = Signal(int, list, str)

    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self.settings = settings
        self.theme_name = system_theme()   # 深浅色自动跟随系统，没有手动切换
        self.model = Model(self)
        self._saved_path: str = ""
        self._edit_count = 0
        self._baseline = 0
        # 签名（V7.1）：library 改为窗口出来之后后台线程加载（校验/迁移/解码都不占首屏）
        self._sig_library_gen = 0
        self._sig_library_ready = False
        self._sig_library_thread = None
        # 签名（V6.2）：置入过签名的文档集合；保存时自动补上编辑密码并随 PDF 写入
        self._signed_docs: set[int] = set()
        self._signature_edit_pw: str = ""
        self._ask_on_close = True
        self._pending_center = False
        self._screen_hooked = False
        self.toolbar: QToolBar | None = None
        self._toolbar_compact = False
        self._toolbar_busy = False
        self._toolbar_layout_pending = False
        self._toolbar_icon_only_actions: tuple[QAction, ...] = ()
        self._sig_toolbar_menu: QMenu | None = None
        self._sig_toolbar_combo: QComboBox | None = None
        self._sig_toolbar_paths: list[str] = []
        self._sig_toolbar_has_pages: bool = False
        self._sig_button: QToolButton | None = None
        self._templates = templates.load_templates()
        self._icon_map: dict[QAction, str] = {}
        self.search_engine = SearchEngine(self.model)
        self.search_hits: list = []
        self.search_index: int = -1
        self.search_mode: str = ""          # "" 条隐藏 / "text" 可搜索 / "image" 纯图片提示
        # 标注（V5.2）上次选项：形状 / 颜色 / 粗细（默认红色），非法值回退默认
        shape_values = {key for key, _label in ANNOT_SHAPES}
        color_values = {value.upper() for _label, value in ANNOT_COLORS}
        saved_shape = str(settings.get("annot_shape") or ANNOT_DEFAULT_SHAPE)
        saved_color = str(settings.get("annot_color") or ANNOT_DEFAULT_COLOR).upper()
        self._annot_shape = saved_shape if saved_shape in shape_values else ANNOT_DEFAULT_SHAPE
        self._annot_color = saved_color if saved_color in color_values else ANNOT_DEFAULT_COLOR
        try:
            saved_width = float(settings.get("annot_width"))
        except (TypeError, ValueError):
            saved_width = ANNOT_DEFAULT_WIDTH
        if not (ANNOT_WIDTH_MIN <= saved_width <= ANNOT_WIDTH_MAX):
            saved_width = ANNOT_DEFAULT_WIDTH
        self._annot_width = saved_width
        # 另存为 JPG（V6.6）上次选项：DPI 与 JPEG 质量，非法值回退默认
        try:
            saved_jpg_dpi = int(settings.get("jpg_export_dpi"))
        except (TypeError, ValueError):
            saved_jpg_dpi = JPG_DPI_DEFAULT
        if not (JPG_DPI_MIN <= saved_jpg_dpi <= JPG_DPI_MAX):
            saved_jpg_dpi = JPG_DPI_DEFAULT
        self._jpg_dpi = saved_jpg_dpi
        try:
            saved_jpg_quality = int(settings.get("jpg_export_quality"))
        except (TypeError, ValueError):
            saved_jpg_quality = JPG_QUALITY_DEFAULT
        if saved_jpg_quality not in {value for value, _label in JPG_QUALITY_CHOICES}:
            saved_jpg_quality = JPG_QUALITY_DEFAULT
        self._jpg_quality = saved_jpg_quality

        self.setWindowTitle(f"{APP_NAME} V{__version__}")
        self.setWindowIcon(app_icon())
        self.setAcceptDrops(True)

        self._restore_window(settings)

        self.canvas = Canvas(self.model, self)
        self.canvas.plain_wheel_zoom_enabled = bool(settings.get("plain_wheel_zoom"))
        self.canvas.set_annotation_style(shape=self._annot_shape, color=self._annot_color,
                                         width=self._annot_width)
        # V7.1：启动这里不再同步扫描/解码 signature 目录（35 张签名实测要 ~660ms），
        # 先给空列表把界面画出来，窗口显示后由后台线程加载再回填
        self.canvas.set_signature_paths([])

        central = QWidget(self)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 顺序：搜索条（Ctrl+F）→ 标密条（Ctrl+B）→ 表单条（Ctrl+T）→ 页面画布，都在工具栏正下方
        self.search_bar = self._build_search_bar()
        layout.addWidget(self.search_bar)
        self.redact_bar = self._build_redact_bar()
        layout.addWidget(self.redact_bar)
        self.crop_bar = self._build_crop_bar()
        layout.addWidget(self.crop_bar)
        self.annot_bar = self._build_annot_bar()
        layout.addWidget(self.annot_bar)
        self.annot_edit_bar = self._build_annot_edit_bar()
        layout.addWidget(self.annot_edit_bar)
        self.form_bar = self._build_form_bar()
        layout.addWidget(self.form_bar)
        self.signature_bar = self._build_signature_bar()
        layout.addWidget(self.signature_bar)
        self._form_total = 0
        layout.addWidget(self.canvas, 1)
        self.setCentralWidget(central)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(160)
        self._search_keep_current = False
        self._search_timer.timeout.connect(self._run_pending_search)

        self._build_actions()
        self._build_toolbar()
        self._build_menus()
        self._build_statusbar()
        self._refresh_assoc_action()

        self.canvas.selectionChanged.connect(self._on_selection_changed)
        self.canvas.zoomChanged.connect(self._on_zoom_changed)
        self.canvas.marksChanged.connect(self._on_marks_changed)
        self.canvas.currentChanged.connect(lambda _ref: self._refresh_actions())
        self.canvas.statusMessage.connect(self._flash)
        self.canvas.filesDropped.connect(self.open_dropped_files)
        self.canvas.modeChanged.connect(self._on_mode_changed)
        self.canvas.formChanged.connect(self._on_form_changed)
        self.canvas.annotationsChanged.connect(self._on_annotations_changed)
        self.canvas.annotationSelected.connect(self._on_annotation_selected)
        self.canvas.annotationEdited.connect(self._on_annotation_edited)
        self.canvas.signaturesChanged.connect(self._on_signatures_changed)
        self.canvas.signatureCommitted.connect(self._on_signature_committed)
        self.canvas.pageDoubleClicked.connect(self._on_page_double_clicked)
        self.canvas.annotRequested.connect(self._enter_annot_from_context)
        self.model.structureChanged.connect(self._on_edit)
        self.model.contentChanged.connect(lambda *_: self._on_edit())
        self.model.contentBatchChanged.connect(lambda *_: self._on_edit())
        self.model.structureChanged.connect(self._on_search_structure_changed)
        self.model.contentChanged.connect(lambda *_: self._on_search_content_changed())
        self.model.contentBatchChanged.connect(lambda *_: self._on_search_content_changed())
        self.model.fillableChecked.connect(self._on_fillable_checked)
        # 撤销栈一变就同步「撤销/重做」按钮与 Ctrl+Z / Ctrl+Y 的可用状态
        self.model.historyChanged.connect(self._refresh_actions)
        self.signatureLibraryLoaded.connect(self._on_signature_library_loaded)

        self.search_bar.setVisible(False)
        self.redact_bar.setVisible(False)
        self.crop_bar.setVisible(False)
        self.annot_bar.setVisible(False)
        self.annot_edit_bar.setVisible(False)
        self.form_bar.setVisible(False)
        self.signature_bar.setVisible(False)
        self.canvas.apply_theme(self.theme_name)
        self._on_annotations_changed(0)
        self._on_signatures_changed(0)
        self._refresh_actions()
        self._update_status()
        QTimer.singleShot(0, lambda: self.canvas.setFocus())
        # V7.1：首帧事件循环一开始就起后台线程加载签名库，不阻塞界面显示
        QTimer.singleShot(0, self._start_signature_library_load)

    # ------------------------------------------------------------------ #
    # 界面搭建
    # ------------------------------------------------------------------ #
    def _build_search_bar(self) -> QFrame:
        """工具栏正下方的搜索条（Ctrl+F）。

        同一行里按文档情况切换两种样貌：
        - 有文字：搜索框 + 上一条 / 下一条 + "当前 / 总数" + 关闭；
        - 全是图片（没有一页有文本）：直接显示"纯图片 PDF，不支持搜索"的提示。
        """
        bar = QFrame(self)
        bar.setObjectName("searchBar")
        bar.setFixedHeight(46)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 6, 14, 6)
        layout.setSpacing(8)

        tag = QLabel("搜索")
        tag.setObjectName("searchTag")
        layout.addWidget(tag)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("输入要搜索的文字（Enter 下一条，Shift+Enter 上一条）")
        self.search_input.setToolTip("支持中文与英文，不区分大小写；Esc 关闭搜索")
        self.search_input.setMinimumWidth(280)
        self.search_input.setMaximumWidth(420)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._on_search_text_changed)
        self.search_input.installEventFilter(self)
        layout.addWidget(self.search_input)

        self.btn_search_prev = QPushButton("上一条")
        self.btn_search_prev.setToolTip("上一条搜索结果（Shift+Enter）")
        self.btn_search_prev.clicked.connect(lambda: self._goto_search(-1))
        layout.addWidget(self.btn_search_prev)

        self.btn_search_next = QPushButton("下一条")
        self.btn_search_next.setToolTip("下一条搜索结果（Enter）")
        self.btn_search_next.clicked.connect(lambda: self._goto_search(1))
        layout.addWidget(self.btn_search_next)

        self.search_label = QLabel("")
        self.search_label.setObjectName("searchCount")
        self.search_label.setMinimumWidth(72)
        layout.addWidget(self.search_label)

        self.search_hint = QLabel("纯图片 PDF：所有页面都没有文字，不支持搜索")
        self.search_hint.setObjectName("searchHint")
        self.search_hint.setToolTip("这份 PDF 每一页都是图片（扫描件），没有文本层，无法搜索")
        layout.addWidget(self.search_hint)

        layout.addStretch(1)

        self.btn_search_close = QPushButton("关闭")
        self.btn_search_close.setToolTip("关闭搜索（Esc）")
        self.btn_search_close.clicked.connect(self.close_search)
        layout.addWidget(self.btn_search_close)

        self._set_search_mode("")
        return bar

    def _set_search_mode(self, mode: str) -> None:
        """切换搜索条内容：text = 搜索框，image = 纯图片提示，"" = 清空。"""
        self.search_mode = mode
        text = mode == "text"
        image = mode == "image"
        self.search_input.setVisible(text)
        self.btn_search_prev.setVisible(text)
        self.btn_search_next.setVisible(text)
        self.search_label.setVisible(text)
        self.search_hint.setVisible(image)
        # 搜索条可见时，Esc（窗口级快捷键）随时关闭它——焦点在画布/按钮/工具栏上都生效
        act = getattr(self, "act_close_search", None)
        if act is not None:
            act.setEnabled(mode != "")

    def _build_redact_bar(self) -> QFrame:
        bar = QFrame(self)
        bar.setObjectName("redactBar")
        bar.setFixedHeight(46)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 6, 14, 6)
        layout.setSpacing(12)

        tag = QLabel("标记密文(涂黑)")
        tag.setStyleSheet("font-weight:600; color:#FF8A8A;")
        layout.addWidget(tag)

        self.mark_label = QLabel("已标 0 处")
        layout.addWidget(self.mark_label)

        hint = QLabel("在页面上拖出方框 · 框内可拖动位置 · 边角可缩放 · Del 删除选中框")
        hint.setObjectName("hint")
        layout.addWidget(hint)
        layout.addStretch(1)

        self.btn_clear_marks = QPushButton("清除标记")
        self.btn_clear_marks.clicked.connect(self.canvas.clear_marks)
        layout.addWidget(self.btn_clear_marks)

        self.btn_apply = QPushButton("应用涂黑")
        self.btn_apply.setObjectName("primary")
        self.btn_apply.setToolTip("把标出的区域从 PDF 内容中真正删除，再盖上黑块")
        self.btn_apply.clicked.connect(self._apply_marks)
        layout.addWidget(self.btn_apply)

        self.btn_leave_redact = QPushButton("退出涂黑")
        self.btn_leave_redact.clicked.connect(lambda: self._set_redact_mode(False))
        layout.addWidget(self.btn_leave_redact)
        return bar

    def _build_crop_bar(self) -> QFrame:
        """工具栏正下方的裁剪条（V6.5）：拖动四角/四边选择保留区域，再应用裁剪。"""
        bar = QFrame(self)
        bar.setObjectName("cropBar")
        bar.setFixedHeight(46)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 6, 14, 6)
        layout.setSpacing(12)

        tag = QLabel("裁剪")
        tag.setStyleSheet("font-weight:600; color:#4D9BFF;")
        layout.addWidget(tag)

        hint = QLabel("拖动四角 / 四边调整保留范围（框内可整体移动）· 框外区域会被裁掉 · 点「应用裁剪」生效")
        hint.setObjectName("hint")
        layout.addWidget(hint)
        layout.addStretch(1)

        self.btn_crop_reset = QPushButton("重置范围")
        self.btn_crop_reset.setToolTip("把裁剪框恢复成当前整页")
        self.btn_crop_reset.clicked.connect(self._reset_crop)
        layout.addWidget(self.btn_crop_reset)

        self.btn_crop_apply = QPushButton("应用裁剪")
        self.btn_crop_apply.setObjectName("primary")
        self.btn_crop_apply.setToolTip("只保留裁剪框内的页面区域，框外部分裁掉；之后可用 Ctrl+Z 撤销")
        self.btn_crop_apply.clicked.connect(self._apply_crop)
        layout.addWidget(self.btn_crop_apply)

        self.btn_crop_leave = QPushButton("退出裁剪")
        self.btn_crop_leave.clicked.connect(lambda: self._set_crop_mode(False))
        layout.addWidget(self.btn_crop_leave)
        return bar

    def _build_annot_bar(self) -> QFrame:
        """工具栏正下方的标注条（V5.2）：形状 / 颜色 / 粗细 + 清除 / 应用 / 退出。"""
        bar = QFrame(self)
        bar.setObjectName("annotBar")
        bar.setFixedHeight(46)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(4)

        self.annot_label = QLabel("标注 · 已标 0 处")
        self.annot_label.setStyleSheet("font-weight:600; color:#E53935;")
        self.annot_label.setToolTip("在页面上拖动绘制标注；点已有标注可拖动，Del 删除，Esc 退出")
        layout.addWidget(self.annot_label)

        shape_tag = QLabel("形状")
        shape_tag.setObjectName("hint")
        layout.addWidget(shape_tag)
        self.annot_shape_combo = QComboBox()
        self.annot_shape_combo.setFixedWidth(74)
        for key, label in ANNOT_SHAPES:
            self.annot_shape_combo.addItem(label, key)
        index = self.annot_shape_combo.findData(self._annot_shape)
        if index >= 0:
            self.annot_shape_combo.setCurrentIndex(index)
        self.annot_shape_combo.currentIndexChanged.connect(self._on_annot_shape_changed)
        layout.addWidget(self.annot_shape_combo)

        color_tag = QLabel("颜色")
        color_tag.setObjectName("hint")
        layout.addWidget(color_tag)
        self._annot_swatches: dict[str, QPushButton] = {}
        for label, value in ANNOT_COLORS:
            btn = QPushButton()
            btn.setToolTip(label)
            btn.setCheckable(True)
            btn.setFixedSize(19, 19)
            btn.clicked.connect(lambda _checked=False, v=value: self._on_annot_color_chosen(v))
            self._annot_swatches[value.upper()] = btn
            layout.addWidget(btn)
        self._refresh_annot_swatches()

        width_tag = QLabel("粗细")
        width_tag.setObjectName("hint")
        layout.addWidget(width_tag)
        self.annot_width_slider = QSlider(Qt.Horizontal)
        self.annot_width_slider.setRange(int(round(ANNOT_WIDTH_MIN * 10)),
                                         int(round(ANNOT_WIDTH_MAX * 10)))
        self.annot_width_slider.setSingleStep(5)
        self.annot_width_slider.setPageStep(10)
        self.annot_width_slider.setValue(int(round(self._annot_width * 10)))
        self.annot_width_slider.setFixedWidth(84)
        self.annot_width_slider.setToolTip("横向拖动调整标注粗细（0.5–100 pt）")
        self.annot_width_slider.valueChanged.connect(self._on_annot_width_slider)
        layout.addWidget(self.annot_width_slider)

        self.annot_width_spin = QDoubleSpinBox()
        self.annot_width_spin.setRange(ANNOT_WIDTH_MIN, ANNOT_WIDTH_MAX)
        self.annot_width_spin.setDecimals(1)
        self.annot_width_spin.setSingleStep(0.5)
        self.annot_width_spin.setSuffix(" pt")
        self.annot_width_spin.setValue(self._annot_width)
        self.annot_width_spin.setFixedWidth(84)
        self.annot_width_spin.setToolTip("也可以直接输入粗细（0.5–100 pt）；文本时字号 = 粗细 × 4")
        self.annot_width_spin.valueChanged.connect(self._on_annot_width_spin)
        layout.addWidget(self.annot_width_spin)

        layout.addStretch(1)
        self.btn_clear_annotations = QPushButton("清除标注")
        self.btn_clear_annotations.setStyleSheet("padding: 4px 8px;")
        self.btn_clear_annotations.clicked.connect(self._clear_annotations)
        layout.addWidget(self.btn_clear_annotations)

        self.btn_annot_apply = QPushButton("应用标注")
        self.btn_annot_apply.setObjectName("primary")
        self.btn_annot_apply.setStyleSheet("padding: 4px 10px;")
        self.btn_annot_apply.setToolTip("把标注叠加到 PDF 页面上方（只加一层标注，不改原 PDF 内容）；之后可用 Ctrl+Z 撤销")
        self.btn_annot_apply.clicked.connect(self._apply_annotations)
        layout.addWidget(self.btn_annot_apply)

        self.btn_leave_annot = QPushButton("退出标注")
        self.btn_leave_annot.setStyleSheet("padding: 4px 8px;")
        self.btn_leave_annot.clicked.connect(lambda: self._set_annot_mode(False))
        layout.addWidget(self.btn_leave_annot)
        return bar

    def _build_annot_edit_bar(self) -> QFrame:
        """选中一条已有标注时出现的属性编辑条（V5.3）：旋转 / 文本内容 / 完成编辑。

        颜色与粗细沿用上方标注条的色块和滑条：选中标注后直接改它们就是改这条标注。
        """
        bar = QFrame(self)
        bar.setObjectName("annotEditBar")
        bar.setFixedHeight(42)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(6)

        self.annot_edit_label = QLabel("正在编辑标注")
        self.annot_edit_label.setStyleSheet("font-weight:600; color:#4D9BFF;")
        self.annot_edit_label.setMinimumWidth(112)
        layout.addWidget(self.annot_edit_label)

        rot_tag = QLabel("旋转")
        rot_tag.setObjectName("hint")
        layout.addWidget(rot_tag)
        self.annot_rot_slider = QSlider(Qt.Horizontal)
        self.annot_rot_slider.setRange(0, 359)
        self.annot_rot_slider.setSingleStep(5)
        self.annot_rot_slider.setPageStep(15)
        self.annot_rot_slider.setFixedWidth(96)
        self.annot_rot_slider.setToolTip("横向拖动旋转选中的标注（0–359°；也可以直接拖画布上的圆形旋转手柄）")
        self.annot_rot_slider.valueChanged.connect(self._on_annot_rot_slider)
        layout.addWidget(self.annot_rot_slider)
        self.annot_rot_spin = QDoubleSpinBox()
        self.annot_rot_spin.setRange(0.0, 359.0)
        self.annot_rot_spin.setDecimals(0)
        self.annot_rot_spin.setSingleStep(5.0)
        self.annot_rot_spin.setWrapping(True)
        self.annot_rot_spin.setSuffix("°")
        self.annot_rot_spin.setFixedWidth(68)
        self.annot_rot_spin.setToolTip("直接输入旋转角度（0–359°）")
        self.annot_rot_spin.valueChanged.connect(self._on_annot_rot_spin)
        layout.addWidget(self.annot_rot_spin)

        self.annot_text_tag = QLabel("内容")
        self.annot_text_tag.setObjectName("hint")
        layout.addWidget(self.annot_text_tag)
        self.annot_text_edit = QPlainTextEdit()
        self.annot_text_edit.setPlaceholderText("修改标注文字（Enter 换行）")
        self.annot_text_edit.setFixedWidth(160)
        self.annot_text_edit.setFixedHeight(30)
        self.annot_text_edit.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.annot_text_edit.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.annot_text_edit.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.annot_text_edit.setTabChangesFocus(True)
        self.annot_text_edit.setToolTip("修改选中文本标注的内容（支持多行，Enter 换行）；输入即时生效")
        self.annot_text_edit.textChanged.connect(
            lambda: self._on_annot_text_edited(self.annot_text_edit.toPlainText()))
        self.annot_text_edit.cursorPositionChanged.connect(self._on_annot_edit_cursor_changed)
        self.annot_text_edit.selectionChanged.connect(self._on_annot_edit_cursor_changed)
        layout.addWidget(self.annot_text_edit)

        # V8.1：文本标注的字体 / 加粗 / 倾斜（作用于文本框里选中的字符；未选中时作用于整条）
        self.annot_font_tag = QLabel("字体")
        self.annot_font_tag.setObjectName("hint")
        layout.addWidget(self.annot_font_tag)
        self.annot_font_combo = QFontComboBox()
        # Qt 在个别平台（如 offscreen 测试环境）字体数据库为空：用本机字体目录扫描结果兜底，
        # 保证下拉框始终列出本机已安装字体。
        if self.annot_font_combo.count() < 10:
            try:
                self.annot_font_combo.clear()
                for _family in systemfonts.available_families():
                    self.annot_font_combo.addItem(_family)
            except Exception:  # noqa: BLE001
                pass
        self.annot_font_combo.setFixedWidth(138)
        self.annot_font_combo.setToolTip("选择本机已安装字体；作用于选中的文字（未选中时作用于整条标注）")
        self.annot_font_combo.currentTextChanged.connect(self._on_annot_font_changed)
        self.annot_font_combo.activated.connect(self._on_annot_font_activated)
        layout.addWidget(self.annot_font_combo)
        self.annot_bold_btn = QPushButton("B")
        self.annot_bold_btn.setCheckable(True)
        self.annot_bold_btn.setFixedSize(28, 26)
        self.annot_bold_btn.setStyleSheet("font-weight:800; padding: 0px;")
        self.annot_bold_btn.setToolTip("加粗选中的文字（未选中时作用于整条标注）")
        self.annot_bold_btn.clicked.connect(self._on_annot_bold_clicked)
        layout.addWidget(self.annot_bold_btn)
        self.annot_italic_btn = QPushButton("I")
        self.annot_italic_btn.setCheckable(True)
        self.annot_italic_btn.setFixedSize(28, 26)
        self.annot_italic_btn.setStyleSheet("font-style:italic; font-weight:700; padding: 0px;")
        self.annot_italic_btn.setToolTip("倾斜选中的文字（未选中时作用于整条标注）")
        self.annot_italic_btn.clicked.connect(self._on_annot_italic_clicked)
        layout.addWidget(self.annot_italic_btn)

        layout.addStretch(1)
        hint = QLabel("选中文字改字体/加粗/倾斜 · 双击文字改字 · Del 删除")
        hint.setObjectName("hint")
        layout.addWidget(hint)

        self.btn_annot_deselect = QPushButton("完成编辑")
        self.btn_annot_deselect.setStyleSheet("padding: 4px 8px;")
        self.btn_annot_deselect.setToolTip("取消选中这条标注，回到继续绘制 / 选择状态")
        self.btn_annot_deselect.clicked.connect(self.canvas.clear_annotation_selection)
        layout.addWidget(self.btn_annot_deselect)
        return bar

    def _refresh_annot_swatches(self, checked_color: str | None = None) -> None:
        target = (checked_color or self._annot_color).upper()
        for value, btn in self._annot_swatches.items():
            checked = value == target
            btn.setChecked(checked)
            border = "2px solid #2F7BF6" if checked else "1px solid #6B7280"
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {value}; border: {border};"
                f" border-radius: 4px; padding: 0px; min-width: 15px; max-width: 15px;"
                f" min-height: 15px; max-height: 15px; }}"
                f"QPushButton:hover {{ border: 2px solid #2F7BF6; }}")

    def _show_annot_width_ui(self, value: float) -> None:
        """只更新粗细控件的显示值，不写默认值/配置、不改标注。"""
        value = max(ANNOT_WIDTH_MIN, min(ANNOT_WIDTH_MAX, round(float(value), 1)))
        if self.annot_width_slider.value() != int(round(value * 10)):
            self.annot_width_slider.blockSignals(True)
            self.annot_width_slider.setValue(int(round(value * 10)))
            self.annot_width_slider.blockSignals(False)
        if abs(self.annot_width_spin.value() - value) > 0.001:
            self.annot_width_spin.blockSignals(True)
            self.annot_width_spin.setValue(value)
            self.annot_width_spin.blockSignals(False)

    def _show_annot_rotation_ui(self, rotation: float) -> None:
        deg = int(round(float(rotation))) % 360
        if self.annot_rot_slider.value() != deg:
            self.annot_rot_slider.blockSignals(True)
            self.annot_rot_slider.setValue(deg)
            self.annot_rot_slider.blockSignals(False)
        if abs(self.annot_rot_spin.value() - deg) > 0.01:
            self.annot_rot_spin.blockSignals(True)
            self.annot_rot_spin.setValue(float(deg))
            self.annot_rot_spin.blockSignals(False)

    def _update_annot_label(self) -> None:
        if not hasattr(self, "annot_label"):
            return
        count = self.canvas.annotation_count()
        sel = self.canvas.selected_annotation
        if sel is not None:
            label = dict(ANNOT_SHAPES).get(sel.annotation().shape, sel.annotation().shape)
            self.annot_label.setText(f"编辑{label} · 已标 {count} 处")
        else:
            self.annot_label.setText(f"标注 · 已标 {count} 处")

    def _sync_annot_controls_from_selection(self) -> None:
        """选中/取消选中标注时，把标注条与属性编辑条同步到这条标注的状态。"""
        sel = self.canvas.selected_annotation
        if sel is None:
            self.annot_edit_bar.setVisible(False)
            if hasattr(self, "annot_font_combo"):
                self.annot_font_combo.setVisible(False)
                self.annot_font_tag.setVisible(False)
                self.annot_bold_btn.setVisible(False)
                self.annot_italic_btn.setVisible(False)
            if hasattr(self, "annot_shape_combo"):
                self.annot_shape_combo.setEnabled(True)
            self._show_annot_width_ui(self._annot_width)
            self._refresh_annot_swatches()
            self._update_annot_label()
            return
        ann = sel.annotation()
        self.annot_edit_bar.setVisible(self.canvas.mode == "annot")
        shape_label = dict(ANNOT_SHAPES).get(ann.shape, ann.shape)
        self.annot_edit_label.setText(f"正在编辑{shape_label}")
        self.annot_shape_combo.setEnabled(False)
        self.annot_shape_combo.setToolTip("正在编辑已有标注：形状固定；先点空白处或「完成编辑」取消选中，再选形状画新标注")
        self._refresh_annot_swatches(ann.color)
        self._show_annot_width_ui(ann.width)
        self._show_annot_rotation_ui(ann.rotation)
        is_text = ann.shape == "text"
        self.annot_text_tag.setVisible(is_text)
        self.annot_text_edit.setVisible(is_text)
        self.annot_font_tag.setVisible(is_text)
        self.annot_font_combo.setVisible(is_text)
        self.annot_bold_btn.setVisible(is_text)
        self.annot_italic_btn.setVisible(is_text)
        if is_text and not self.annot_text_edit.hasFocus():
            if self.annot_text_edit.toPlainText() != ann.text:
                self.annot_text_edit.blockSignals(True)
                self.annot_text_edit.setPlainText(ann.text)
                self.annot_text_edit.blockSignals(False)
        if is_text:
            self._sync_annot_font_controls(ann)
        self._update_annot_label()

    def _sync_annot_font_controls(self, ann=None) -> None:
        """把字体下拉 / B / I 同步成当前选区（或整条）的样式，期间不发信号。"""
        if not hasattr(self, "annot_font_combo"):
            return
        sel = self.canvas.selected_annotation
        if ann is None:
            if sel is None or sel.annotation().shape != "text":
                return
            ann = sel.annotation()
        styles = ann.normalized_char_styles()
        if not styles:
            return
        cursor = self.annot_text_edit.textCursor()
        ref: list[dict]
        if cursor.hasSelection():
            a = max(0, min(len(styles), cursor.selectionStart()))
            b = max(a, min(len(styles), cursor.selectionEnd()))
            ref = styles[a:b] or styles
        elif self.annot_text_edit.hasFocus():
            pos = max(0, min(len(styles) - 1, cursor.position()))
            ref = [styles[pos]]
        else:
            ref = styles
        # 选中的字符字体可能不一致：下拉显示第一个（或出现最多的）字体
        families = [s["font"] for s in ref if s["font"]]
        if families:
            family = max(set(families), key=families.count)
        else:
            family = DEFAULT_ANNOT_FONT
        self.annot_font_combo.blockSignals(True)
        idx = self.annot_font_combo.findText(family)
        if idx >= 0:
            self.annot_font_combo.setCurrentIndex(idx)
        else:
            self.annot_font_combo.setCurrentFont(QFont(family))
        self.annot_font_combo.blockSignals(False)
        all_bold = all(bool(s["bold"]) for s in ref)
        all_italic = all(bool(s["italic"]) for s in ref)
        for btn, val in ((self.annot_bold_btn, all_bold), (self.annot_italic_btn, all_italic)):
            btn.blockSignals(True)
            btn.setChecked(bool(val))
            btn.blockSignals(False)

    def _on_annot_edit_cursor_changed(self) -> None:
        sel = self.canvas.selected_annotation
        if sel is not None and sel.annotation().shape == "text":
            self._sync_annot_font_controls(sel.annotation())

    def _on_annot_font_changed(self, family: str) -> None:
        sel = self.canvas.selected_annotation
        if sel is None or sel.annotation().shape != "text":
            return
        name = str(family or "").strip()
        if not name:
            return
        self._apply_annot_text_format(font=name)

    def _on_annot_font_activated(self, _index: int) -> None:
        # 用户点了下拉里当前已显示的同名字体也要应用（选区可能是混合字体）
        self._on_annot_font_changed(self.annot_font_combo.currentText())

    def _on_annot_bold_clicked(self) -> None:
        sel = self.canvas.selected_annotation
        if sel is None or sel.annotation().shape != "text":
            return
        self._apply_annot_text_format(bold=self.annot_bold_btn.isChecked())

    def _on_annot_italic_clicked(self) -> None:
        sel = self.canvas.selected_annotation
        if sel is None or sel.annotation().shape != "text":
            return
        self._apply_annot_text_format(italic=self.annot_italic_btn.isChecked())

    def _apply_annot_text_format(self, font: str | None = None, bold: bool | None = None,
                                 italic: bool | None = None) -> None:
        sel = self.canvas.selected_annotation
        if sel is None or sel.annotation().shape != "text":
            return
        cursor = self.annot_text_edit.textCursor()
        if cursor.hasSelection():
            start, end = cursor.selectionStart(), cursor.selectionEnd()
        else:
            start, end = None, None
        self.canvas.format_selected_annotation_text(
            start, end, font=font, bold=bold, italic=italic)
        self._sync_annot_font_controls(self.canvas.selected_annotation.annotation()
                                       if self.canvas.selected_annotation is not None else None)

    def _on_annotation_selected(self, _item) -> None:
        self._sync_annot_controls_from_selection()

    def _on_annotation_edited(self) -> None:
        self._sync_annot_controls_from_selection()

    def _on_annot_rot_slider(self, value: int) -> None:
        if self.canvas.selected_annotation is None:
            return
        self.canvas.update_selected_annotation(rotation=float(value))

    def _on_annot_rot_spin(self, value: float) -> None:
        if self.canvas.selected_annotation is None:
            return
        self.canvas.update_selected_annotation(rotation=float(value))

    def _on_annot_text_edited(self, text: str) -> None:
        if self.canvas.selected_annotation is None:
            return
        if text.strip():
            self.canvas.update_selected_annotation(text=text)

    def _persist_annot_options(self) -> None:
        self.settings.set("annot_shape", self._annot_shape)
        self.settings.set("annot_color", self._annot_color)
        self.settings.set("annot_width", float(self._annot_width))
        self.settings.save()

    def _on_annot_shape_changed(self, index: int) -> None:
        shape = self.annot_shape_combo.itemData(index)
        if shape not in {key for key, _label in ANNOT_SHAPES}:
            return
        self._annot_shape = shape
        self.canvas.set_annotation_style(shape=shape)
        self._persist_annot_options()

    def _on_annot_color_chosen(self, color: str) -> None:
        self._annot_color = str(color).upper()
        self.canvas.set_annotation_style(color=self._annot_color)
        if self.canvas.selected_annotation is not None:
            self.canvas.update_selected_annotation(color=self._annot_color)
        self._refresh_annot_swatches()
        self._persist_annot_options()

    def _on_annot_width_slider(self, value: int) -> None:
        self._set_annot_width_ui(value / 10.0)

    def _on_annot_width_spin(self, value: float) -> None:
        self._set_annot_width_ui(float(value))

    def _set_annot_width_ui(self, value: float) -> None:
        value = max(ANNOT_WIDTH_MIN, min(ANNOT_WIDTH_MAX, round(float(value), 1)))
        self._annot_width = value
        self._show_annot_width_ui(value)
        self.canvas.set_annotation_style(width=value)
        if self.canvas.selected_annotation is not None:
            self.canvas.update_selected_annotation(width=value)
        self._persist_annot_options()

    def _build_form_bar(self) -> QFrame:
        """工具栏正下方的填写表单条（V5，Ctrl+T）。开着时页面上的字段变成可输入状态。"""
        bar = QFrame(self)
        bar.setObjectName("formBar")
        bar.setFixedHeight(46)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 6, 14, 6)
        layout.setSpacing(12)

        tag = QLabel("填写表单")
        tag.setStyleSheet("font-weight:600; color:#4D9BFF;")
        layout.addWidget(tag)

        self.form_label = QLabel("可填 0 项")
        layout.addWidget(self.form_label)

        hint = QLabel("直接点字段输入 · Enter/Tab 跳到下一项 · 点复选框勾选 · Esc 退出")
        hint.setObjectName("hint")
        layout.addWidget(hint)
        layout.addStretch(1)

        self.btn_form_reset = QPushButton("还原修改")
        self.btn_form_reset.setToolTip("放弃还没应用的输入，恢复成 PDF 里的原值")
        self.btn_form_reset.clicked.connect(self._reset_form_edits)
        layout.addWidget(self.btn_form_reset)

        self.btn_form_apply = QPushButton("应用填写")
        self.btn_form_apply.setObjectName("primary")
        self.btn_form_apply.setToolTip("把填好的内容写进 PDF（用嵌入的中文字体生成外观，各阅读器都能正常显示）；之后可用 Ctrl+Z 撤销")
        self.btn_form_apply.clicked.connect(self._apply_form)
        layout.addWidget(self.btn_form_apply)

        self.btn_form_leave = QPushButton("退出填写")
        self.btn_form_leave.clicked.connect(lambda: self._set_form_mode(False))
        layout.addWidget(self.btn_form_leave)
        return bar

    def _build_signature_bar(self) -> QFrame:
        """置入签名后出现的签名条（V6.2）：不占工具栏位置，只负责调整/清除/应用签名。"""
        bar = QFrame(self)
        bar.setObjectName("signatureBar")
        bar.setFixedHeight(46)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 6, 14, 6)
        layout.setSpacing(10)

        self.signature_label = QLabel("签名 · 待应用 0 处")
        self.signature_label.setStyleSheet("font-weight:600; color:#4D9BFF;")
        layout.addWidget(self.signature_label)

        hint = QLabel("拖动移动 · 拖四角/边等比例缩放（Shift 自由）· 拖圆形手柄旋转 · Del 删除选中 · 点「应用签名」才写入 PDF")
        hint.setObjectName("hint")
        layout.addWidget(hint)
        layout.addStretch(1)

        self.btn_clear_signatures = QPushButton("清除签名")
        self.btn_clear_signatures.setToolTip("放弃还没应用的签名，不写入 PDF")
        self.btn_clear_signatures.setStyleSheet("padding: 4px 8px;")
        self.btn_clear_signatures.clicked.connect(self._clear_signatures)
        layout.addWidget(self.btn_clear_signatures)

        self.btn_signature_apply = QPushButton("应用签名")
        self.btn_signature_apply.setObjectName("primary")
        self.btn_signature_apply.setStyleSheet("padding: 4px 10px;")
        self.btn_signature_apply.setToolTip("把签名图片叠加到 PDF 页面上方（保留透明背景）；之后可用 Ctrl+Z 撤销。"
                                            "置入过签名的文件保存时会自动加上编辑密码")
        self.btn_signature_apply.clicked.connect(self._apply_signatures)
        layout.addWidget(self.btn_signature_apply)
        return bar

    def _build_actions(self) -> None:
        self.act_open = QAction("打开", self)
        self.act_open.setShortcut(QKeySequence.Open)
        self.act_open.triggered.connect(self.choose_files)

        self.act_save = QAction("保存/导出", self)
        self.act_save.setShortcut(QKeySequence.Save)
        self.act_save.triggered.connect(self.save_as)

        # V6.6：另存为 JPG —— 只在「文件」菜单（保存和打印之间），不占工具栏
        self.act_export_jpg = QAction("另存...", self)
        self.act_export_jpg.triggered.connect(self.export_jpg_as)

        self.act_close_doc = QAction("关闭当前文档", self)
        self.act_close_doc.setShortcut(QKeySequence("Ctrl+W"))
        self.act_close_doc.setToolTip("关闭当前文档（Ctrl+W）——回到空白状态，程序不退出")
        self.act_close_doc.triggered.connect(lambda: self.close_document())

        self.act_print = QAction("打印", self)
        self.act_print.setShortcut(QKeySequence.Print)
        self.act_print.setToolTip("打印预览（Ctrl+P）：先看纸面效果，再选打印机、范围、纸张与缩放")
        self.act_print.triggered.connect(self.print_pages)

        self.act_extract = QAction("提取选中页", self)
        self.act_extract.setShortcut("Ctrl+E")
        self.act_extract.triggered.connect(self.extract_selected)

        self.act_nup = QAction("拼版", self)
        self.act_nup.setShortcut("Ctrl+M")
        self.act_nup.triggered.connect(self.nup)

        self.act_split = QAction("拆分页面", self)
        self.act_split.setShortcut("Ctrl+Shift+M")
        self.act_split.triggered.connect(self.split_pages)

        # 关联 PDF：只在「文件」菜单里（不提醒、不强制），文案随系统关联状态动态变
        self.act_assoc = QAction("关联 PDF 打开（未关联）", self)
        self.act_assoc.triggered.connect(self.toggle_pdf_association)

        self.act_rot_left = QAction("左转 90°", self)
        self.act_rot_left.setShortcut("Ctrl+Shift+R")
        self.act_rot_left.triggered.connect(lambda: self.rotate(-90))

        self.act_rot_right = QAction("右转 90°", self)
        self.act_rot_right.setShortcut("Ctrl+R")
        self.act_rot_right.triggered.connect(lambda: self.rotate(90))

        self.act_delete = QAction("删除页", self)
        self.act_delete.setShortcut(QKeySequence.Delete)
        self.act_delete.setShortcutContext(Qt.WindowShortcut)
        self.act_delete.triggered.connect(self.delete_pages)

        self.act_undo = QAction("撤销", self)
        self.act_undo.setShortcut(QKeySequence.Undo)
        self.act_undo.triggered.connect(self.undo)

        self.act_redo = QAction("重做", self)
        self.act_redo.setShortcut(QKeySequence("Ctrl+Y"))
        self.act_redo.triggered.connect(self.redo)

        self.act_select_all = QAction("全选", self)
        self.act_select_all.setShortcut(QKeySequence.SelectAll)
        self.act_select_all.triggered.connect(self.canvas.select_all)

        self.act_form = QAction("填写表单", self)
        self.act_form.setCheckable(True)
        self.act_form.setShortcut("Ctrl+T")
        self.act_form.toggled.connect(self._set_form_mode)

        self.act_redact = QAction("标记密文(涂黑)", self)
        self.act_redact.setCheckable(True)
        self.act_redact.setShortcut("Ctrl+B")
        self.act_redact.setToolTip("标记密文(涂黑)（Ctrl+B，工具栏或 编辑 菜单进入）：框选后彻底抹除内容")
        self.act_redact.toggled.connect(self._set_redact_mode)

        self.act_annot = QAction("标注", self)
        self.act_annot.setCheckable(True)
        self.act_annot.setToolTip("标注（工具栏或 编辑 菜单进入）：矩形/椭圆/箭头/文本浮在页面之上，不改原 PDF 内容")
        self.act_annot.toggled.connect(self._set_annot_mode)

        # V7.3：文字水印（工具栏紧跟「标注」且同一栏）——点击弹出水印设置对话框
        self.act_watermark = QAction("水印", self)
        self.act_watermark.setToolTip("水印（工具栏或 编辑 菜单）：设置文字水印的文本/颜色/透明度/倾斜角度/密度，确认后后台逐页处理并显示进度（可取消），完成可 Ctrl+Z 撤销")
        self.act_watermark.triggered.connect(self._open_watermark_dialog)

        # V6.5：裁剪页面（工具栏「拆页」后）——Word 式裁剪框，应用后只保留框内区域
        self.act_crop = QAction("裁剪页面", self)
        self.act_crop.setCheckable(True)
        self.act_crop.setToolTip("裁剪（工具栏或 编辑 菜单进入）：拖动四角/四边选择保留范围，点「应用裁剪」裁掉当前页多余部分")
        self.act_crop.toggled.connect(self._set_crop_mode)

        # V6.4：工具栏「签名」栏——无签名提示设置；唯一签名直接居中置入；多签名弹出带缩略图的下拉框
        self.act_signature = QAction("签名", self)
        self.act_signature.setIconText("签名")
        self.act_signature.setToolTip("签名（工具栏）：把签名居中放到当前页面；未设置时先去菜单「编辑」最下方「设置签名...」添加 PNG")
        self.act_signature.triggered.connect(self._on_toolbar_signature_triggered)

        self.act_set_signature = QAction("设置签名...", self)
        self.act_set_signature.setToolTip("管理签名图片：添加多张带透明通道的 PNG 到程序目录 signature 文件夹，右键「签名」选择置入")
        self.act_set_signature.triggered.connect(self.choose_signature)

        self.act_find = QAction("查找", self)
        self.act_find.setShortcut(QKeySequence.Find)
        self.act_find.triggered.connect(self.open_search)

        # 搜索条开着时 Esc 一律关掉搜索条（不放进菜单/工具栏，只在可见时启用，免得抢别的 Esc）
        self.act_close_search = QAction("关闭搜索", self)
        self.act_close_search.setShortcut(QKeySequence("Esc"))
        self.act_close_search.setShortcutContext(Qt.WindowShortcut)
        self.act_close_search.setEnabled(False)
        self.act_close_search.triggered.connect(self.close_search)

        self.act_zoom_in = QAction("放大", self)
        self.act_zoom_in.setShortcut(QKeySequence.ZoomIn)
        self.act_zoom_in.triggered.connect(self.canvas.zoom_in)

        self.act_zoom_out = QAction("缩小", self)
        self.act_zoom_out.setShortcut(QKeySequence.ZoomOut)
        self.act_zoom_out.triggered.connect(self.canvas.zoom_out)

        self.act_fit_page = QAction("适合整页", self)
        self.act_fit_page.setShortcut("Ctrl+0")
        self.act_fit_page.triggered.connect(self.canvas.fit_page)

        self.act_fit_width = QAction("适合宽度", self)
        self.act_fit_width.setShortcut("Ctrl+9")
        self.act_fit_width.triggered.connect(self.canvas.fit_width)

        self.act_refresh = QAction("重新渲染", self)
        self.act_refresh.setShortcut("F5")
        self.act_refresh.setToolTip("重新渲染所有页面（F5）——页面显示异常时用")
        self.act_refresh.triggered.connect(self.refresh_view)

        self.act_about = QAction("关于", self)
        self.act_about.triggered.connect(self.show_about)

        self.addActions([self.act_open, self.act_save, self.act_print, self.act_extract, self.act_nup,
                         self.act_close_doc,
                         self.act_rot_left, self.act_rot_right, self.act_delete,
                         self.act_undo, self.act_redo, self.act_form, self.act_redact, self.act_annot,
                         self.act_watermark, self.act_crop, self.act_find,
                         self.act_close_search, self.act_refresh])

        for act, name in ((self.act_open, "open"), (self.act_save, "save"),
                          (self.act_print, "print"),
                          (self.act_rot_left, "rotate_left"), (self.act_rot_right, "rotate_right"),
                          (self.act_delete, "delete"), (self.act_nup, "nup"),
                          (self.act_split, "split"),
                          (self.act_extract, "extract"), (self.act_form, "form"),
                          (self.act_redact, "redact"), (self.act_annot, "annot"),
                          (self.act_watermark, "watermark"),
                          (self.act_crop, "crop"),
                          (self.act_signature, "sign"),
                          (self.act_find, "find"),
                          (self.act_undo, "undo"), (self.act_redo, "redo"),
                          (self.act_zoom_in, "zoom_in"), (self.act_zoom_out, "zoom_out"),
                          (self.act_fit_page, "fit"),
                          (self.act_about, "about")):
            self._icon_map[act] = name
        self._apply_icons()

        tips = {
            self.act_open: "打开 PDF（Ctrl+O）——替换当前文档；要多个文件拼在一起请拖入",
            self.act_save: "保存/导出为新的 PDF（Ctrl+S）——可加打开密钥与编辑密钥",
            self.act_export_jpg: "另存为 JPG：把页面按 DPI 导出成 JPG 图片（有选中页只导出选中页，否则导出全部页）",
            self.act_close_doc: "关闭当前文档（Ctrl+W），回到空白状态",
            self.act_print: "打印（Ctrl+P）：打开打印预览，确认范围/纸张/方向/边距后再打印",
            self.act_rot_left: "左转 90°（Ctrl+Shift+R）",
            self.act_rot_right: "右转 90°（Ctrl+R）",
            self.act_delete: "删除选中页（Del）",
            self.act_extract: "提取选中页（Ctrl+E）：单页模式每页一个 PDF，或整体模式合并成一个 PDF",
            self.act_nup: "拼版：多页合并到一张纸（Ctrl+M）",
            self.act_split: "拆分页面：把一页按行列切成多张（Ctrl+Shift+M）——拼版的反向，可设重合度",
            self.act_assoc: "把 .pdf 文件交给本程序打开（只改当前用户的关联设置，可随时取消）",
            self.act_form: "填写表单（Ctrl+T）：在页面上直接填写 PDF 的文本域 / 复选框，再写入 PDF；含表单的 PDF 双击页面也可进入",
            self.act_redact: "标记密文(涂黑)（Ctrl+B，工具栏或 编辑 菜单进入）",
            self.act_annot: "标注：矩形 / 椭圆 / 箭头 / 文本浮在页面之上，不改原 PDF 内容",
            self.act_watermark: "水印：弹出设置对话框（文字/颜色/透明度/倾斜角度/密度/范围），确认后后台逐页处理并显示进度（可取消），完成可 Ctrl+Z 撤销",
            self.act_crop: "裁剪页面：拖动四角/四边调整保留范围，框外区域会被裁掉；点「应用裁剪」才写入，可 Ctrl+Z 撤销",
            self.act_signature: "签名：把签名图片居中放到当前页面；唯一签名直接置入，多个签名弹出缩略图下拉框；未设置时请到「编辑」最下方「设置签名...」添加",
            self.act_set_signature: "设置签名：添加/管理多张带透明通道的 PNG（保存在程序目录 signature 文件夹），之后在浏览页面右键菜单最下方「签名」选择置入",
            self.act_find: "查找（Ctrl+F）：在当前文档里查找文字，高亮全部结果，上一条/下一条定位",
            self.act_undo: "撤销（Ctrl+Z）",
            self.act_redo: "重做（Ctrl+Y）",
            self.act_zoom_in: "放大（Ctrl+=）",
            self.act_zoom_out: "缩小（Ctrl+-）",
            self.act_fit_page: "适合整页（Ctrl+0）",
            self.act_fit_width: "适合宽度（Ctrl+9）",
            self.act_about: "关于",
        }
        for act, tip in tips.items():
            act.setToolTip(tip)
            act.setStatusTip(tip)

    def _apply_icons(self) -> None:
        for act, name in self._icon_map.items():
            act.setIcon(make_icon(name, self.theme_name))
        if hasattr(self, "act_assoc"):
            self._refresh_assoc_action()

    # 工具栏按钮上显示在图标下方的短文字（菜单里仍保留完整名称）
    TOOLBAR_LABELS = (
        ("act_open", "打开"), ("act_save", "保存"), ("act_print", "打印"),
        ("act_find", "查找"), ("act_delete", "删页"), ("act_extract", "提取"),
        ("act_nup", "拼版"), ("act_split", "拆页"), ("act_crop", "裁剪"),
        ("act_form", "填表"), ("act_redact", "涂黑"), ("act_annot", "标注"),
        ("act_watermark", "水印"), ("act_signature", "签名"),
        ("act_rot_left", "左转"), ("act_rot_right", "右转"),
        ("act_fit_page", "适合"),
    )

    def _build_toolbar(self) -> None:
        # 图标下方带短文字说明（QAction.iconText 只影响按钮，菜单仍是全名）。
        # 所有按钮统一走 ToolButtonTextUnderIcon，各 DPI 缩放下保持“图标在上、文字在下”。
        for attr, short in self.TOOLBAR_LABELS:
            act = getattr(self, attr)
            act.setIconText(short)
        bar = QToolBar("主工具栏", self)
        self.toolbar = bar
        bar.setMovable(False)
        bar.setIconSize(QSize(24, 24))
        bar.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.addToolBar(bar)

        bar.addAction(self.act_open)
        bar.addAction(self.act_save)
        bar.addAction(self.act_print)
        bar.addSeparator()
        # 查找单独一栏
        bar.addAction(self.act_find)
        bar.addSeparator()
        # 撤销/重做只留在"编辑"菜单和快捷键里：放工具栏上最容易被误点，
        # 而且日常用得少，按用户要求不占工具栏位置。
        # 删页 / 提取 / 拼版 / 拆页 / 裁剪 同一栏
        bar.addAction(self.act_delete)
        bar.addAction(self.act_extract)
        bar.addAction(self.act_nup)
        bar.addAction(self.act_split)
        bar.addAction(self.act_crop)
        # 填表 / 涂黑 / 标注 / 水印 同一栏
        bar.addSeparator()
        bar.addAction(self.act_form)
        bar.addAction(self.act_redact)
        bar.addAction(self.act_annot)
        bar.addAction(self.act_watermark)
        bar.addSeparator()
        # 单独一栏：签名（功能与浏览页面右键「签名」一致，置入当前页居中）
        bar.addAction(self.act_signature)
        bar.addSeparator()
        bar.addAction(self.act_rot_left)
        bar.addAction(self.act_rot_right)
        bar.addSeparator()
        # 缩放按钮只保留「适合」：缩小/放大仍保留在 视图 菜单和 Ctrl+- / Ctrl+= 快捷键里
        bar.addAction(self.act_fit_page)

        # 兼容旧字段；现在没有单独强制纯图标的按钮，全部是图标+下方文字。
        self._toolbar_icon_only_actions = ()
        # 按签名数量刷新工具栏签名按钮：唯一签名直接置入，多签名点击弹出带缩略图的下拉框
        self._rebuild_signature_toolbar()
        # 窗口被拖到极窄（低于最小常用宽度）时才退回纯图标避免 » 溢出；
        # 常见 100%~200% 缩放下（逻辑宽 ≥ 960）都能完整显示图标+文字。
        bar.installEventFilter(self)
        self._schedule_toolbar_layout()

    # ------------------------------------------------------------------ #
    # 工具栏「签名」按钮（V6.4）
    # ------------------------------------------------------------------ #
    def _rebuild_signature_toolbar(self) -> None:
        """按当前签名库刷新工具栏签名按钮：0/1 张直接触发，多张点击弹出带缩略图组合框的下拉菜单。"""
        bar = self.toolbar
        if bar is None:
            return
        btn = bar.widgetForAction(self.act_signature)
        if not isinstance(btn, QToolButton):
            return
        if btn is not self._sig_button:
            if self._sig_button is not None:
                self._sig_button.removeEventFilter(self)
            self._sig_button = btn
            btn.installEventFilter(self)
        old_menu = self._sig_toolbar_menu
        self._sig_toolbar_menu = None
        self._sig_toolbar_combo = None
        paths_list = sort_signature_paths(list(self.canvas.signature_paths))
        self._sig_toolbar_paths = paths_list
        has_pages = bool(self.model.pages)
        self._sig_toolbar_has_pages = has_pages
        # 没有打开任何 PDF 页面时不建下拉 combobox：按钮本身禁用且不出现任何签名选项
        if has_pages and len(paths_list) >= 2:
            menu = QMenu(btn)
            menu.setObjectName("signatureToolMenu")
            holder = QWidget(menu)
            holder.setObjectName("signatureToolHolder")
            holder.setMinimumWidth(300)
            holder.setStyleSheet("QWidget#signatureToolHolder { background: transparent; }")
            lay = QVBoxLayout(holder)
            lay.setContentsMargins(10, 8, 10, 8)
            lay.setSpacing(6)
            title = QLabel("选择签名（置入当前页居中）", holder)
            title.setObjectName("hint")
            lay.addWidget(title)
            combo = QComboBox(holder)
            combo.setObjectName("signatureToolCombo")
            combo.setIconSize(QSize(112, 40))
            combo.setMinimumWidth(276)
            combo.setMaxVisibleItems(10)
            for path in paths_list:
                combo.addItem(QIcon(_lazy_attr("signature_preview_pixmap")(path, 112, 40)),
                              signature_display_name(path), path)
            combo.activated.connect(self._on_toolbar_signature_combo_activated)
            lay.addWidget(combo)
            widget_action = QWidgetAction(menu)
            widget_action.setDefaultWidget(holder)
            menu.addAction(widget_action)
            self._sig_toolbar_menu = menu
            self._sig_toolbar_combo = combo
        if old_menu is not None and old_menu is not self._sig_toolbar_menu:
            old_menu.close()
            old_menu.deleteLater()

    def _show_signature_toolbar_menu(self) -> None:
        if not self.act_signature.isEnabled() or not self.model.pages:
            return
        if self._sig_toolbar_menu is None and len(self.canvas.signature_paths) >= 2:
            self._rebuild_signature_toolbar()
        menu = self._sig_toolbar_menu
        btn = self._sig_button
        if menu is None or btn is None:
            return
        menu.popup(btn.mapToGlobal(QPoint(0, btn.height())))

    def _signature_setup_hint(self) -> None:
        text = ("尚未设置签名。\n请到菜单「编辑」最下方点击「设置签名...」"
                "添加带透明通道的 PNG 签名图片。")
        self._flash("尚未设置签名：请到菜单「编辑」最下方「设置签名...」设置签名")
        QMessageBox.information(self, "还没有设置签名", text)

    def _on_toolbar_signature_triggered(self, _checked: bool = False) -> None:
        """工具栏「签名」按钮：无页面/无签名时按钮禁用；唯一签名直接居中置入当前页。"""
        if not self.model.pages:
            return
        if self.canvas.mode != "browse":
            return
        paths = sort_signature_paths(list(self.canvas.signature_paths))
        if not paths:
            return
        if len(paths) == 1:
            self._place_signature_centered(paths[0])
            return
        # 多签名：弹出带缩略图 combobox 的下拉层
        self._show_signature_toolbar_menu()

    def _on_toolbar_signature_combo_activated(self, index: int) -> None:
        combo = self._sig_toolbar_combo
        menu = self._sig_toolbar_menu
        path = ""
        if combo is not None:
            path = str(combo.itemData(index) or "")
        if not path and 0 <= index < len(self._sig_toolbar_paths):
            path = self._sig_toolbar_paths[index]
        if menu is not None:
            menu.close()
        if path:
            self._place_signature_centered(path)

    def _place_signature_centered(self, image_path: str) -> None:
        if not self.model.pages:
            self._flash("请先打开 PDF 再置入签名")
            return
        if self._block_tool("signature"):
            return
        self.canvas.place_signature_centered(image_path)

    def _schedule_toolbar_layout(self) -> None:
        if self._toolbar_layout_pending:
            return
        self._toolbar_layout_pending = True
        QTimer.singleShot(0, self._update_toolbar_layout)

    def _update_toolbar_layout(self) -> None:
        """按工具栏当前宽度适配：优先“图标+下方文字”，极窄时才暂时收成纯图标。"""
        self._toolbar_layout_pending = False
        bar = self.toolbar
        if bar is None or self._toolbar_busy:
            return
        width = bar.width()
        if width <= 0:
            return
        self._toolbar_busy = True
        try:
            # 先按完整“图标+下方文字”模式量一次需要多宽
            bar.setMinimumWidth(0)
            bar.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            full_w = bar.sizeHint().width()
            screen = self.screen()
            avail_w = screen.availableGeometry().width() if screen is not None else 0
            # 屏幕放得下完整文字工具栏时，把工具栏最小宽度锁成完整宽度：
            # 窗口再缩也不会把按钮压成纯图标或挤进 »（窗口最小宽度随之被托住）。
            keep_full = avail_w <= 0 or avail_w >= full_w
            if keep_full:
                bar.setMinimumWidth(full_w)
                compact = False
            else:
                compact = full_w > width
            if compact:
                bar.setToolButtonStyle(Qt.ToolButtonIconOnly)
            bar.setProperty("compact", compact)
            bar.style().unpolish(bar)
            bar.style().polish(bar)
            for btn in bar.findChildren(QToolButton):
                btn.style().unpolish(btn)
                btn.style().polish(btn)
            self._toolbar_compact = compact
        finally:
            self._toolbar_busy = False

    def _build_menus(self) -> None:
        menubar = self.menuBar()
        file_menu = menubar.addMenu("文件")
        file_menu.addAction(self.act_open)
        file_menu.addAction(self.act_save)
        file_menu.addAction(self.act_export_jpg)
        file_menu.addAction(self.act_print)
        file_menu.addSeparator()
        file_menu.addAction(self.act_close_doc)
        file_menu.addSeparator()
        file_menu.addAction(self.act_assoc)
        file_menu.aboutToShow.connect(self._refresh_assoc_action)
        file_menu.addSeparator()
        file_menu.addAction(QAction("退出", self, triggered=self.close))

        edit_menu = menubar.addMenu("编辑")
        # 填写表单 / 标记密文只从工具栏或菜单（以及它们的快捷键）进入
        edit_menu.addAction(self.act_form)
        edit_menu.addAction(self.act_redact)
        edit_menu.addAction(self.act_annot)
        edit_menu.addAction(self.act_watermark)
        edit_menu.addAction(self.act_crop)
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_find)
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_undo)
        edit_menu.addAction(self.act_redo)
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_select_all)
        edit_menu.addAction(self.act_delete)
        edit_menu.addAction(self.act_rot_left)
        edit_menu.addAction(self.act_rot_right)
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_set_signature)

        view_menu = menubar.addMenu("视图")
        view_menu.addAction(self.act_zoom_in)
        view_menu.addAction(self.act_zoom_out)
        view_menu.addAction(self.act_fit_page)
        view_menu.addAction(self.act_fit_width)
        view_menu.addSeparator()
        view_menu.addAction(self.act_refresh)

        help_menu = menubar.addMenu("帮助")
        help_menu.addAction(self.act_about)

    def _build_statusbar(self) -> None:
        bar = self.statusBar()
        self.lbl_stats = QLabel("")
        self.lbl_hint = QLabel("拖动 PDF 到这里，或按 Ctrl+O 打开")
        self.lbl_zoom = QLabel("100%")
        bar.addWidget(self.lbl_stats)
        bar.addWidget(self.lbl_hint, 1)
        bar.addPermanentWidget(self.lbl_zoom)

    # ------------------------------------------------------------------ #
    # 状态刷新
    # ------------------------------------------------------------------ #
    def _tool_conflict_message(self, target: str) -> str:
        """工具不穿插（裁剪 / 标注 / 签名同一时刻只能有一个待应用）。

        返回不能进入 target 的原因；空串表示可以进入。
        """
        canvas = self.canvas
        if target == "crop":
            if canvas.annotation_count() > 0:
                return ("还有未应用的标注。\n"
                        "请先点标注条上的「应用标注」或「清除标注」，再来裁剪页面。")
            if canvas.signature_count() > 0:
                return ("还有未应用的签名。\n"
                        "请先点签名条上的「应用签名」或「清除签名」，再来裁剪页面。")
            return ""
        if target == "annot":
            if canvas.mode == "crop":
                return ("裁剪还没有完成。\n"
                        "请先点裁剪条上的「应用裁剪」（或退出裁剪），再用标注。")
            if canvas.signature_count() > 0:
                return ("还有未应用的签名。\n"
                        "请先点签名条上的「应用签名」或「清除签名」，再用标注。")
            return ""
        if target == "signature":
            if canvas.mode == "crop":
                return ("裁剪还没有完成。\n"
                        "请先点裁剪条上的「应用裁剪」（或退出裁剪），再置入签名。")
            if canvas.annotation_count() > 0:
                return ("还有未应用的标注。\n"
                        "请先点标注条上的「应用标注」或「清除标注」，再置入签名。")
            return ""
        if target == "watermark":
            if canvas.mode == "crop":
                return ("裁剪还没有完成。\n"
                        "请先点裁剪条上的「应用裁剪」（或退出裁剪），再添加水印。")
            if canvas.mode == "form":
                return ("正在填写表单。\n"
                        "请先点表单条上的「应用填写」或退出填写，再添加水印。")
            if canvas.mode == "redact":
                return ("正在标记密文(涂黑)。\n"
                        "请先应用涂黑或退出涂黑，再添加水印。")
            if canvas.mode == "annot":
                return ("正在标注。\n"
                        "请先退出标注（有未应用的标注先应用或清除），再添加水印。")
            if canvas.annotation_count() > 0:
                return ("还有未应用的标注。\n"
                        "请先点标注条上的「应用标注」或「清除标注」，再添加水印。")
            if canvas.signature_count() > 0:
                return ("还有未应用的签名。\n"
                        "请先点签名条上的「应用签名」或「清除签名」，再添加水印。")
            return ""
        return ""

    def _block_tool(self, target: str) -> bool:
        """工具互斥检查：不能进入时提示并返回 True；可以进入返回 False。"""
        message = self._tool_conflict_message(target)
        if not message:
            return False
        self._flash(message.replace("\n", " "))
        QMessageBox.information(self, "工具不能穿插使用", message)
        return True

    def _refresh_tool_exclusion(self) -> None:
        """按「工具不穿插」同步 裁剪 / 标注 / 签名 三个入口的可用状态与提示。

        - 裁剪进行中（裁剪框还没应用）→ 不能进标注、不能置入签名
        - 有未应用的标注 → 不能进裁剪、不能置入签名
        - 有未应用的签名 → 不能进裁剪、不能进标注
        当前正在用的那项始终可点（用来退出）；被挡住的那项置灰并把原因写进悬停提示。
        """
        if not hasattr(self, "act_annot") or not hasattr(self, "act_crop"):
            return
        has_pages = bool(self.model.pages)
        if not hasattr(self, "_tool_tip_defaults"):
            self._tool_tip_defaults = {
                "annot": self.act_annot.toolTip(),
                "crop": self.act_crop.toolTip(),
                "signature": self.act_signature.toolTip(),
                "watermark": self.act_watermark.toolTip(),
            }
        tip = self._tool_tip_defaults
        canvas = self.canvas
        mode = canvas.mode
        annot_pending = canvas.annotation_count() > 0
        sig_pending = canvas.signature_count() > 0
        crop = mode == "crop"
        annot = mode == "annot"
        annot_ok = has_pages and not sig_pending and (annot or not crop)
        annot_msg = self._tool_conflict_message("annot") if has_pages else ""
        crop_ok = (has_pages and mode != "form"
                   and not annot_pending and not sig_pending)
        crop_msg = self._tool_conflict_message("crop") if has_pages else ""
        sig_ok = (has_pages and mode == "browse" and bool(canvas.signature_paths)
                  and not annot_pending and not sig_pending)
        sig_msg = self._tool_conflict_message("signature") if has_pages else ""
        # 水印是直接写入页面的操作：只在浏览模式、没有未应用标注/签名时可用
        wm_ok = (has_pages and mode == "browse"
                 and not annot_pending and not sig_pending)
        wm_msg = self._tool_conflict_message("watermark") if has_pages else ""
        self.act_annot.setEnabled(annot_ok)
        self.act_crop.setEnabled(crop_ok)
        self.act_signature.setEnabled(sig_ok)
        self.act_watermark.setEnabled(wm_ok)
        self.act_annot.setToolTip(annot_msg.replace("\n", " ") if annot_msg and not annot_ok else tip["annot"])
        self.act_crop.setToolTip(crop_msg.replace("\n", " ") if crop_msg and not crop_ok else tip["crop"])
        self.act_signature.setToolTip(sig_msg.replace("\n", " ") if sig_msg and not sig_ok else tip["signature"])
        self.act_watermark.setToolTip(wm_msg.replace("\n", " ") if wm_msg and not wm_ok else tip["watermark"])

    def _on_fillable_checked(self, doc_id: int, has_fillable: bool) -> None:
        """V7.8：后台表单检测完成 → 刷新「填写」按钮可用状态。"""
        if self.model.pages:
            self._refresh_actions()

    def _refresh_actions(self) -> None:
        has_pages = bool(self.model.pages)
        has_sel = bool(self.canvas.selection)
        mode = self.canvas.mode
        redact = mode == "redact"
        annot = mode == "annot"
        form = mode == "form"
        crop = mode == "crop"
        has_form = has_pages and self.model.has_fillable_fields()
        self.act_save.setEnabled(has_pages)
        self.act_export_jpg.setEnabled(has_pages)
        self.act_print.setEnabled(has_pages)
        self.act_close_doc.setEnabled(has_pages)
        self.act_rot_left.setEnabled(has_sel and not form and not crop)
        self.act_rot_right.setEnabled(has_sel and not form and not crop)
        self.act_delete.setEnabled(has_sel and not redact and not form and not annot and not crop)
        self.act_extract.setEnabled(has_sel and not form and not crop)
        self.act_nup.setEnabled(has_pages and not form and not crop)
        self.act_split.setEnabled(has_pages and not form and not crop)
        self.act_form.setEnabled(has_form)
        self.act_redact.setEnabled(has_pages)
        # 裁剪 / 标注 / 签名：工具不穿插，互斥状态统一在这里刷新
        self._refresh_tool_exclusion()
        # 签名栏与浏览页面右键「签名」一致：置灰时收起下拉层
        if not self.act_signature.isEnabled() and self._sig_toolbar_menu is not None and self._sig_toolbar_menu.isVisible():
            self._sig_toolbar_menu.close()
        if has_pages != self._sig_toolbar_has_pages:
            self._rebuild_signature_toolbar()
        self._on_annotations_changed(self.canvas.annotation_count())
        # 不在填写模式时：表单条虽然隐藏，计数也要跟当前文档同步（进入时不会先闪一下旧数字）
        if not form:
            total = 0
            if has_form:
                for ref in self.model.pages:
                    total += sum(1 for f in self.model.form_fields(ref)
                                 if f.editable and f.kind in ("text", "checkbox"))
            self._form_total = total
            self.form_label.setText(f"可填 {total} 项 · 已改 0 项" if total else "可填 0 项")
            self.btn_form_apply.setEnabled(False)
            self.btn_form_reset.setEnabled(False)
        self.act_undo.setEnabled(self.model.can_undo())
        self.act_redo.setEnabled(self.model.can_redo())
        self.act_zoom_in.setEnabled(has_pages)
        self.act_zoom_out.setEnabled(has_pages)
        self.act_fit_page.setEnabled(has_pages)
        self.act_fit_width.setEnabled(has_pages)
        self.act_select_all.setEnabled(has_pages)
        self.act_find.setEnabled(has_pages)
        if self.act_redact.isChecked() != redact:
            self.act_redact.blockSignals(True)
            self.act_redact.setChecked(redact)
            self.act_redact.blockSignals(False)
        if self.act_form.isChecked() != form:
            self.act_form.blockSignals(True)
            self.act_form.setChecked(form)
            self.act_form.blockSignals(False)
        if self.act_annot.isChecked() != annot:
            self.act_annot.blockSignals(True)
            self.act_annot.setChecked(annot)
            self.act_annot.blockSignals(False)
        if self.act_crop.isChecked() != crop:
            self.act_crop.blockSignals(True)
            self.act_crop.setChecked(crop)
            self.act_crop.blockSignals(False)
        self.redact_bar.setVisible(redact)
        if self.crop_bar.isVisible() != crop:
            self.crop_bar.setVisible(crop)
            self._activate_central_layout()
        if self.annot_bar.isVisible() != annot:
            self.annot_bar.setVisible(annot)
            self._activate_central_layout()
        if self.form_bar.isVisible() != form:
            self.form_bar.setVisible(form)
            self._activate_central_layout()
        self._update_status()

    def is_dirty(self) -> bool:
        """有没有"还没导出就会丢"的改动。刚导入文件本身不算改。"""
        return (self._edit_count > self._baseline or self.canvas.annotation_count() > 0
                or self.canvas.signature_count() > 0)

    def _on_edit(self) -> None:
        self._edit_count += 1
        self._update_status()

    def _update_status(self) -> None:
        pages = len(self.model.pages)
        if not pages:
            self.lbl_stats.setText("未打开文件")
            self.setWindowTitle(f"{APP_NAME} V{__version__}")
        else:
            text = f"{len(self.model.docs)} 个文件 · {pages} 页"
            sel = len(self.canvas.selection)
            if sel:
                text += f" · 已选 {sel} 页"
            self.lbl_stats.setText(text)
            name = self._title_name()
            star = " *" if self.is_dirty() else ""
            self.setWindowTitle(f"{name}{star} — {APP_NAME} V{__version__}")
        self.lbl_zoom.setText(f"{self.canvas.zoom_percent()}%")

    def _title_name(self) -> str:
        if self._saved_path:
            return os.path.basename(self._saved_path)
        infos = list(self.model.docs.values())
        if not infos:
            return APP_NAME
        if len(infos) == 1:
            return infos[0].name
        return f"{infos[0].name} 等 {len(infos)} 个文件"

    def _on_selection_changed(self) -> None:
        self._refresh_actions()

    def _on_zoom_changed(self, _zoom: float) -> None:
        self.lbl_zoom.setText(f"{self.canvas.zoom_percent()}%")

    def _on_marks_changed(self, count: int) -> None:
        self.mark_label.setText(f"已标 {count} 处")
        self.btn_apply.setEnabled(count > 0)
        self.btn_clear_marks.setEnabled(count > 0)

    def _on_annotations_changed(self, count: int) -> None:
        if hasattr(self, "annot_label"):
            self._update_annot_label()
        if hasattr(self, "btn_annot_apply"):
            self.btn_annot_apply.setEnabled(count > 0)
            self.btn_clear_annotations.setEnabled(count > 0)
        # 标注待应用状态变了：裁剪 / 签名的入口跟着互斥刷新
        self._refresh_tool_exclusion()
        if hasattr(self, "lbl_stats"):
            self._update_status()

    def _flash(self, message: str) -> None:
        self.lbl_hint.setText(message)
        QTimer.singleShot(6000, lambda: self.lbl_hint.setText(
            "" if self.model.pages else "拖动 PDF 到这里，或按 Ctrl+O 打开"))

    def _on_mode_changed(self, mode: str) -> None:
        """画布自己切模式（Esc 等）时，同步工具栏、标密条与表单条。"""
        self._refresh_actions()

    def _on_form_changed(self, count: int) -> None:
        """画布里的填写改动数变了（输入、勾选、还原）：刷新表单条上的计数与按钮。"""
        if self.canvas.mode == "form":
            texts, checks = self.canvas.form_field_counts()
            self._form_total = texts + checks
            self.form_label.setText(f"可填 {self._form_total} 项 · 已改 {count} 项")
        self.btn_form_apply.setEnabled(count > 0)
        self.btn_form_reset.setEnabled(count > 0)

    # ------------------------------------------------------------------ #
    # 搜索（Ctrl+F）
    # ------------------------------------------------------------------ #
    def _activate_central_layout(self) -> None:
        """显示/隐藏工具栏下方的条之后立刻让布局生效，画布视口高度才是最终值。"""
        central = self.centralWidget()
        if central is not None and central.layout() is not None:
            central.layout().activate()

    def open_search(self) -> None:
        """Ctrl+F：在工具栏下方展开搜索条；纯图片 PDF 则只显示"不支持搜索"的提示。"""
        if not self.model.pages:
            self._flash("先打开 PDF 再搜索")
            return
        if not self.search_bar.isVisible():
            self.search_bar.setVisible(True)
            self._activate_central_layout()
        if self.search_engine.has_any_text():
            self._set_search_mode("text")
            self.search_input.setFocus(Qt.ShortcutFocusReason)
            self.search_input.selectAll()
            if self.search_hits and self.search_input.text().strip():
                # 再次按 Ctrl+F：已有结果就保留当前项并定位过去，不从头开始
                self._apply_search_current(scroll=True)
            else:
                self._run_search(keep_current=False)
        else:
            # 一页有文字的都没有 → 纯图片（扫描件），不支持搜索
            self._set_search_mode("image")
            self._reset_search_state()
            self._flash("该 PDF 全部为图片，没有可搜索的文字，不支持搜索")

    def close_search(self) -> None:
        """收起搜索条并清掉所有高亮（Esc / 关闭按钮）。"""
        was_visible = self.search_bar.isVisible()
        self._search_timer.stop()
        self._reset_search_state()
        self.search_bar.setVisible(False)
        self._set_search_mode("")
        if was_visible:
            self.canvas.setFocus()

    def _reset_search_state(self) -> None:
        self.search_hits = []
        self.search_index = -1
        self.canvas.clear_search_marks()
        self.search_label.setText("")
        self._update_search_nav()

    def _on_search_text_changed(self, _text: str) -> None:
        if self.search_mode != "text":
            return
        self._search_keep_current = False
        self._search_timer.start()          # 防抖：连续输入时只在停顿后搜一次

    def _run_pending_search(self) -> None:
        self._run_search(keep_current=self._search_keep_current)

    def _run_search(self, keep_current: bool = False) -> None:
        """按搜索框当前文字重新匹配所有页面并高亮；keep_current=保留当前命中项。"""
        self._search_timer.stop()
        if self.search_mode != "text":
            return
        query = self.search_input.text().strip()
        prev_hit = (self.search_hits[self.search_index]
                    if 0 <= self.search_index < len(self.search_hits) else None)

        if not query:
            self._reset_search_state()
            return

        hits = self.search_engine.search(query)
        self.search_hits = hits
        if not hits:
            self.search_index = -1
            self.canvas.clear_search_marks()
            self.search_label.setText("无匹配")
            self.search_label.setToolTip("")
            self._update_search_nav()
            return

        index = -1
        if keep_current and prev_hit is not None:
            index = self._find_same_hit(prev_hit)
        if index < 0:
            # 从当前页开始往后找第一处（找不到就回到第 1 处）
            anchor = self.model.index_of(self.canvas.current_uid)
            if anchor < 0:
                anchor = 0
            for i, hit in enumerate(hits):
                if hit.page_index >= anchor:
                    index = i
                    break
            if index < 0:
                index = 0
        self.search_index = index
        self._apply_search_current(scroll=True)
        if not keep_current:
            # 新搜索落到第一处命中：顺便只勾选命中所在页（页外 checkbox）
            self._select_search_page(self.search_hits[index])

    def _select_search_page(self, hit) -> None:
        """把当前命中所在页设为**唯一**选中页（页外 checkbox 只勾这一页）。"""
        if hit.uid not in self.canvas.items:
            return
        self.canvas.current_uid = hit.uid
        self.canvas.select([hit.uid])        # 覆盖原有选择：只勾命中的这一页

    def _find_same_hit(self, prev) -> int:
        """刷新结果后找回原来那一处：先比 uid+矩形，再看同页，最后按页序就近。"""
        for i, hit in enumerate(self.search_hits):
            if hit.uid == prev.uid and _rects_close(hit.rect, prev.rect):
                return i
        for i, hit in enumerate(self.search_hits):
            if hit.uid == prev.uid:
                return i
        for i, hit in enumerate(self.search_hits):
            if hit.page_index >= prev.page_index:
                return i
        return len(self.search_hits) - 1 if self.search_hits else -1

    def _apply_search_current(self, scroll: bool = True) -> None:
        if not (0 <= self.search_index < len(self.search_hits)):
            return
        hit = self.search_hits[self.search_index]
        self.canvas.set_search_marks(self.search_hits, self.search_index)
        self.search_label.setText(f"{self.search_index + 1} / {len(self.search_hits)}")
        self.search_label.setToolTip(
            f"共 {len(self.search_hits)} 处匹配，当前第 {self.search_index + 1} 处（第 {hit.page_index + 1} 页）")
        self._update_search_nav()
        if scroll:
            self.canvas.reveal_search_hit(hit)

    def _goto_search(self, step: int) -> None:
        """上一条 / 下一条（循环）：更新当前高亮并滚动定位。"""
        if self.search_mode != "text":
            return
        if self._search_timer.isActive():
            # 刚输入完还没到防抖时间就按了 Enter：先立刻搜出来
            self._search_timer.stop()
            self._run_search(keep_current=self._search_keep_current)
            return
        if not self.search_hits:
            return
        self.search_index = (self.search_index + step) % len(self.search_hits)
        self._apply_search_current(scroll=True)
        hit = self.search_hits[self.search_index]
        # 上一条 / 下一条：页外 checkbox 只勾当前命中所在的这一页
        self._select_search_page(hit)
        self._flash(f"搜索：第 {hit.page_index + 1} 页 · 第 {self.search_index + 1} / "
                    f"{len(self.search_hits)} 处")

    def _update_search_nav(self) -> None:
        has_hits = bool(self.search_hits)
        self.btn_search_prev.setEnabled(has_hits)
        self.btn_search_next.setEnabled(has_hits)

    def _on_search_structure_changed(self) -> None:
        """页面增删/排序/旋转/拼版/拆分/撤销后：重新判断是否可搜并刷新高亮。"""
        if not self.search_bar.isVisible():
            return
        if not self.model.pages:
            self.close_search()
            return
        if self.search_engine.has_any_text():
            self._set_search_mode("text")
            self._search_keep_current = True
            self._search_timer.start(0)      # 合并同一次操作里的多次变化，稍后统一重算
        else:
            self._set_search_mode("image")
            self._search_timer.stop()
            self._reset_search_state()

    def _on_search_content_changed(self) -> None:
        """页面内容变了（涂黑/撤销涂黑）：命中位置可能失效，保留当前项重算。"""
        if self.search_bar.isVisible() and self.search_mode == "text":
            self._search_keep_current = True
            self._search_timer.start(0)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is getattr(self, "toolbar", None) and event.type() in (QEvent.Resize, QEvent.Show):
            self._schedule_toolbar_layout()
        # 多签名时点击工具栏「签名」按钮：不触发默认动作，改为弹出带缩略图 combobox 的下拉层
        if (obj is getattr(self, "_sig_button", None)
                and event.type() == QEvent.MouseButtonRelease
                and event.button() == Qt.LeftButton):
            if (self.act_signature.isEnabled() and self.model.pages
                    and len(self.canvas.signature_paths) >= 2):
                try:
                    inside = obj.rect().contains(event.position().toPoint())
                except Exception:  # noqa: BLE001
                    inside = True
                obj.setDown(False)
                if inside:
                    self._show_signature_toolbar_menu()
                return True
        if obj is self.search_input and event.type() == QEvent.KeyPress:
            key = event.key()
            if key == Qt.Key_Escape:
                self.close_search()
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                step = -1 if event.modifiers() & Qt.ShiftModifier else 1
                self._goto_search(step)
                return True
        return super().eventFilter(obj, event)

    # ------------------------------------------------------------------ #
    # 打开文件
    # ------------------------------------------------------------------ #
    def choose_files(self) -> None:
        """菜单/Ctrl+O：打开 = 换一个文档（先关掉当前的），不是插入。

        要把别的 PDF 追加进来，直接拖进窗口即可（拖入才是插入）。
        """
        start = self.settings.get("last_dir") or ""
        files, _ = QFileDialog.getOpenFileNames(self, "打开 PDF", native_path(start),
                                                "PDF 文件 (*.pdf)")
        if not files:
            return
        files = [native_path(f) for f in files]
        if not self.close_document():      # 有未导出的改动时先问，用户取消就不换
            return
        self.settings.set("last_dir", os.path.dirname(files[0]))
        self.settings.save()
        self.open_files(files, -1)

    def close_document(self, ask: bool = True) -> bool:
        """关闭当前文档，回到空白状态（程序不退出）。返回是否真的关掉了。"""
        if not self.model.pages:
            return True
        if ask and self.is_dirty():
            box = QMessageBox(self)
            box.setWindowTitle("关闭前保存吗？")
            box.setText("当前文档的改动还没有导出成 PDF。")
            box.setInformativeText("“保存”会打开保存对话框；“丢弃”直接关闭。")
            save_button = box.addButton("保存…", QMessageBox.AcceptRole)
            discard_button = box.addButton("丢弃", QMessageBox.DestructiveRole)
            box.addButton("取消", QMessageBox.RejectRole)
            box.setDefaultButton(save_button)
            box.exec()
            clicked = box.clickedButton()
            if clicked is save_button:
                self.save_as()
                if self.is_dirty():        # 保存对话框里点了取消
                    return False
            elif clicked is not discard_button:
                return False

        self.canvas.clear_selection()
        self.canvas.clear_annotations()
        self.canvas.clear_signatures()
        self.canvas.marks.clear()
        if self.search_bar.isVisible():
            self.close_search()
        if self.canvas.mode != "browse":     # 关文档时顺手退出标记密文模式，别留个空条
            self.canvas.set_mode("browse")
        self.model.close_all()
        self.canvas.cache.clear()
        self.canvas.rebuild()
        self._saved_path = ""
        self._edit_count = 0
        self._baseline = 0
        self._signed_docs.clear()
        self._signature_edit_pw = ""
        self._refresh_actions()
        self._flash("已关闭文档")
        return True

    def open_dropped_files(self, paths_in, index: int = -1) -> None:
        """拖入文件（画布/窗口）：支持 PDF 以及 JPG / PNG / BMP / TIFF 图片（V7.7）。"""
        self.open_files(paths_in, index, allow_images=True)

    def open_files(self, paths_in, index: int = -1, *, allow_images: bool = False) -> None:
        """导入文件。

        默认（菜单打开 / 命令行 / 测试旧调用）只接受 PDF，并做真实内容校验；
        拖入入口传 allow_images=True，按真实内容额外接受 JPG / PNG / BMP / TIFF 图片，
        每张图片转成内存中的 PDF 页面，后续所有页面功能与 PDF 页一致。
        """
        # 入口统一分隔符：拖放/命令行拿到的路径可能有正斜杠，后面保存、显示都用反斜杠
        raw_paths = list(paths_in)
        files: list[tuple[str, str]] = []
        pre_errors: list[str] = []
        skipped = 0
        for raw in raw_paths:
            path = native_path(raw)
            if allow_images:
                try:
                    kind = pdfcore.inspect_import_file(path)
                except pdfcore.PdfError as exc:
                    skipped += 1
                    pre_errors.append(f"{os.path.basename(path)}：{exc}")
                    continue
                files.append((path, kind))
            else:
                if not path.lower().endswith(".pdf"):
                    skipped += 1
                    continue
                files.append((path, "pdf"))
        if not files:
            if allow_images:
                self._flash("没有可导入的 PDF 或图片文件")
                if pre_errors:
                    QMessageBox.warning(self, "导入时有问题", "\n".join(pre_errors[:10]))
            else:
                self._flash("只支持 PDF 文件")
            return
        insert_at = len(self.model.pages) if index < 0 or index > len(self.model.pages) else index
        want_at = insert_at          # 记住拖进来的落点，导入后滚过去让人确认
        total_before = len(self.model.pages)
        errors: list[str] = list(pre_errors)
        added = 0
        first_batch = not self.model.pages
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            # 首次打开（空 → 有页）不记撤销：撤销的根就是刚打开的这个文档，
            # 不能 Ctrl+Z 把打开的文档整个撤回到空白/刚启动的状态。
            # 之后拖入/追加的文件仍按普通编辑入栈，可以撤销掉（退回刚打开时的样子）。
            with self.model.edit("导入文件" if allow_images else "导入 PDF", record=not first_batch):
                for path, kind in files:
                    if kind == "image":
                        try:
                            _info, refs = self.model.open_image(path)
                        except pdfcore.PdfError as exc:
                            errors.append(f"{os.path.basename(path)}：{exc}")
                            continue
                        self.model.insert_refs(refs, insert_at)
                        insert_at += len(refs)
                        added += len(refs)
                        continue
                    try:
                        _info, refs = self.model.open_document(path, None)
                    except pdfcore.PasswordRequired:
                        password = self._ask_password(os.path.basename(path))
                        if password is None:
                            continue
                        try:
                            _info, refs = self.model.open_document(path, password)
                        except pdfcore.PdfError as exc:
                            errors.append(f"{os.path.basename(path)}：{exc}")
                            continue
                    except pdfcore.PdfError as exc:
                        errors.append(f"{os.path.basename(path)}：{exc}")
                        continue
                    self.model.insert_refs(refs, insert_at)
                    insert_at += len(refs)
                    added += len(refs)
        finally:
            QApplication.restoreOverrideCursor()

        if added:
            self.canvas.rebuild()
            self.canvas.setFocus()
            if self._baseline == 0:
                self._baseline = self._edit_count
            if first_batch:
                self.canvas.current_uid = self.model.pages[0].uid
                self.canvas.select([self.model.pages[0].uid])
                mode = str(self.settings.get("initial_zoom") or "fit_height")
                if mode == "fit_width":
                    self.canvas.fit_width()
                else:
                    self.canvas.fit_page()
                self._flash(f"已导入 {added} 页")
            else:
                # 插在已有文档中间时，选中刚插进来的页并滚过去，方便确认位置对不对
                new_refs = self.model.pages[want_at:want_at + added]
                uids = [r.uid for r in new_refs]
                if uids:
                    self.canvas.select(uids)
                    self.canvas.current_uid = uids[0]
                    self.canvas.ensure_visible(uids[0])
                where = f"插在第 {want_at + 1} 页位置" if want_at < total_before else "追加到最后"
                self._flash(f"已导入 {added} 页（{where}）")
        if not allow_images and skipped:
            errors.append(f"忽略 {skipped} 个非 PDF 文件")
        self._refresh_actions()
        if errors:
            shown = errors[:10]
            if len(errors) > 10:
                shown.append(f"……还有 {len(errors) - 10} 个问题")
            QMessageBox.warning(self, "导入时有问题", "\n".join(shown))

    def _ask_password(self, filename: str) -> str | None:
        password_dialog = _lazy_attr("PasswordDialog")
        while True:
            dialog = password_dialog(filename, self)
            if dialog.exec() != password_dialog.Accepted:
                return None
            password = dialog.password()
            if password:
                return password

    # ------------------------------------------------------------------ #
    # 页面操作
    # ------------------------------------------------------------------ #
    def rotate(self, delta: int) -> None:
        if not self.canvas.selection:
            return
        if self.canvas.mode == "form":
            self._flash("正在填写表单：请先点「应用填写」或按 Esc 退出再旋转")
            return
        if self.canvas.mode == "crop":
            self._flash("正在裁剪：请先点「应用裁剪」或按 Esc 退出裁剪再旋转")
            return
        uids = list(self.canvas.selection)
        self.canvas.rotate_marks(uids, delta)   # 没应用的标密框跟着页面一起转
        self.canvas.rotate_annotations(uids, delta)   # 没应用的标注也跟着页面转
        self.canvas.rotate_signatures(uids, delta)    # 没应用的签名也跟着页面转
        with self.model.edit("旋转页面"):
            self.model.rotate_refs(uids, delta)
        for uid in uids:                        # 转完别让页面被挤出视口
            self.canvas.ensure_visible(uid)
        self._flash("已旋转 90°" if delta else "")

    def delete_pages(self) -> None:
        if not self.canvas.selection or self.canvas.mode in ("redact", "form", "annot", "crop"):
            return
        uids = set(self.canvas.selection)
        count = len(uids)
        with self.model.edit("删除页面"):
            self.model.remove_refs(uids)
        self.canvas.drop_annotations(uids)
        self.canvas.clear_selection()
        self._flash(f"已删除 {count} 页（Ctrl+Z 可撤销）")

    def undo(self) -> None:
        if self.canvas.mode == "annot" and self.canvas.annotation_count() > 0:
            if self.canvas.undo_last_annotation():
                self._flash("已撤销上一条标注（尚未应用到 PDF）")
                return
        if self.canvas.mode == "crop":
            self.canvas.set_mode("browse")
            self._refresh_actions()
            self._flash("已退出裁剪模式（未应用的裁剪已丢弃）")
            return
        if self.canvas.mode == "form":
            pending = self.canvas.form_pending_count()
            self.canvas.set_mode("browse")      # 先退出填写；有没应用的输入就只丢弃、不再往下撤
            self._refresh_actions()
            if pending:
                self._flash("已退出填写模式（未应用的修改已丢弃）")
                return
        if not self.model.can_undo():       # 已经在撤销根（刚打开文档时的状态）：什么都不动
            self._flash("没有可撤销的操作")
            return
        label = self.model.undo()
        self.canvas.marks.clear()
        self.canvas.clear_annotations()
        self.canvas.rebuild()
        self._flash(f"已撤销：{label}" if label else "没有可撤销的操作")

    def redo(self) -> None:
        if self.canvas.mode == "annot" and self.canvas.annotation_count() > 0:
            self._flash("请先应用或清除未应用的标注，再重做页面操作")
            return
        if self.canvas.mode == "crop":
            self.canvas.set_mode("browse")
            self._refresh_actions()
            self._flash("已退出裁剪模式（未应用的裁剪已丢弃）")
            return
        if self.canvas.mode == "form":
            pending = self.canvas.form_pending_count()
            self.canvas.set_mode("browse")
            self._refresh_actions()
            if pending:
                self._flash("已退出填写模式（未应用的修改已丢弃）")
                return
        if not self.model.can_redo():
            self._flash("没有可重做的操作")
            return
        label = self.model.redo()
        self.canvas.marks.clear()
        self.canvas.clear_annotations()
        self.canvas.rebuild()
        self._flash(f"已重做：{label}" if label else "没有可重做的操作")

    # ------------------------------------------------------------------ #
    # 标密
    # ------------------------------------------------------------------ #
    def _set_redact_mode(self, enabled: bool) -> None:
        if enabled and not self.model.pages:
            self._refresh_actions()
            return
        if enabled:
            ref = self.canvas.current_ref()
            # 先把标密条显示出来并让布局生效，视口高度才是最终值，
            # 否则"适合整页高度"会按旧高度算，页面底部被裁掉。
            self.redact_bar.setVisible(True)
            central = self.centralWidget()
            if central is not None and central.layout() is not None:
                central.layout().activate()
            self.canvas.set_mode("redact", ref.uid if ref else None)
            self._flash("标记密文(涂黑)：拖出方框标记要涂黑的区域，点“应用涂黑”生效")
        else:
            self.canvas.set_mode("browse")
            self._flash("已退出标记密文模式")
        self._refresh_actions()
        self.canvas.setFocus()
        self._on_marks_changed(self.canvas.mark_count())

    def _apply_marks(self) -> None:
        if self.canvas.mark_count() == 0:
            self._flash("还没有标出任何区域")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            message = self.canvas.apply_marks()
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            self._show_error("涂黑失败", exc)
            return
        QApplication.restoreOverrideCursor()
        self._on_marks_changed(0)
        self._flash(message)
        self._refresh_actions()

    # ------------------------------------------------------------------ #
    # 裁剪（V6.5）：Word 式裁剪框，放在工具栏「拆页」后
    # ------------------------------------------------------------------ #
    def _set_crop_mode(self, enabled: bool) -> None:
        if enabled and not self.model.pages:
            self._refresh_actions()
            return
        if enabled and self._block_tool("crop"):
            # 还有未应用的标注 / 签名：不允许穿插进裁剪，按钮勾选状态退回去
            self._refresh_actions()
            return
        if enabled:
            ref = self.canvas.current_ref()
            self.crop_bar.setVisible(True)
            self._activate_central_layout()
            self.canvas.set_mode("crop", ref.uid if ref else None)
            self._flash("裁剪：拖动四角/四边调整保留范围，框外区域会被裁掉；点「应用裁剪」生效")
        else:
            if self.canvas.mode == "crop":
                self.canvas.set_mode("browse")
                self._flash("已退出裁剪")
        self._refresh_actions()
        self.canvas.setFocus()

    def _reset_crop(self) -> None:
        if self.canvas.mode != "crop":
            return
        self.canvas.reset_crop_rect()
        self._flash("裁剪范围已重置为整页")

    def _apply_crop(self) -> None:
        if self.canvas.mode != "crop":
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            ok, message = self.canvas.apply_crop()
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            self._show_error("裁剪失败", exc)
            return
        QApplication.restoreOverrideCursor()
        self._flash(message)
        self._refresh_actions()
        if ok:
            self.canvas.setFocus()

    # ------------------------------------------------------------------ #
    # 标注（V5.2）
    # ------------------------------------------------------------------ #
    def _enter_annot_from_context(self) -> None:
        """浏览模式右键菜单第一项「标注」：按工具栏同一入口进入标注模式。"""
        if self.canvas.mode == "annot":
            return
        if not self.act_annot.isEnabled():
            self._flash(self.act_annot.toolTip())
            return
        self.act_annot.trigger()

    def _set_annot_mode(self, enabled: bool) -> None:
        if enabled and not self.model.pages:
            self._refresh_actions()
            return
        if enabled and self._block_tool("annot"):
            # 裁剪还没应用完 / 还有未应用的签名：不允许穿插进标注，勾选状态退回去
            self._refresh_actions()
            return
        if enabled:
            ref = self.canvas.current_ref()
            self.annot_bar.setVisible(True)
            self._activate_central_layout()
            self.canvas.set_mode("annot", ref.uid if ref else None)
            self._flash("标注：选形状 / 颜色 / 粗细后在页面上拖动绘制；文本点页输入，Enter 换行、Ctrl+Enter 确认")
        else:
            if self.canvas.mode == "annot":
                self.canvas.set_mode("browse")
                self._flash("已退出标注")
        self._refresh_actions()
        self.canvas.setFocus()
        self._on_annotations_changed(self.canvas.annotation_count())
        self._sync_annot_controls_from_selection()

    def _apply_annotations(self) -> None:
        if self.canvas.annotation_count() == 0:
            self._flash("还没有待应用的标注")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            message = self.canvas.apply_annotations()
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            self._show_error("应用标注失败", exc)
            return
        QApplication.restoreOverrideCursor()
        self._flash(message)
        self._refresh_actions()

    def _clear_annotations(self) -> None:
        if self.canvas.annotation_count() == 0:
            self._flash("没有待清除的标注")
            return
        self.canvas.clear_annotations()
        self._flash("已清除未应用的标注")
        self._refresh_actions()

    def _open_watermark_dialog(self) -> None:
        """工具栏/编辑菜单「水印」（V7.3/V7.5/V7.7）：设置对话框确认后同步一次性应用。

        对话框模块（watermarks.py）及水印参数/预览仍全部懒加载；V7.7 按要求去掉
        进度条和取消按钮，点「应用水印」后对话框直接关闭，主窗口等待光标下同步完成，
        短暂卡住界面可接受，逻辑更简单。
        """
        if not self.model.pages:
            return
        if self._block_tool("watermark"):
            return
        ref = self.canvas.current_ref() or self.model.pages[0]
        page_w, page_h = self.model.ensure_page_size(ref)
        selected = len(self.canvas.selection)
        dialog = _lazy_attr("WatermarkDialog")(
            self, self.settings, (page_w, page_h), selected, len(self.model.pages))
        if dialog.exec() != QDialog.Accepted:
            return
        cfg = dialog.config()
        scope = dialog.scope()
        if scope == "selected" and self.canvas.selection:
            refs = [r for r in self.model.pages if r.uid in self.canvas.selection]
        else:
            refs = list(self.model.pages)
        if not refs:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            pages, _tiles = self.model.apply_watermarks(refs, cfg.to_spec())
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            self._show_error("添加水印失败", exc)
            return
        QApplication.restoreOverrideCursor()
        if pages:
            self._flash(f"已为 {pages} 页添加水印（叠加在原内容上方，Ctrl+Z 可撤销）")
        else:
            self._flash("水印没有应用成功：请检查水印文字是否为空")
        self._refresh_actions()

    def _commit_pending_annotations(self) -> bool:
        """保存 / 打印 / 提取 / 拼版 / 拆分前，把还没应用的标注先叠进页面。"""
        if self.canvas.signature_count() > 0:
            self._flash("还有未应用的签名：请先点签名条上的「应用签名」写入 PDF")
            QMessageBox.information(
                self, "还有未应用的签名",
                "当前有还没应用的签名。\n请先点签名条上的「应用签名」写入 PDF，再继续保存 / 打印 / 另存为 JPG / 提取 / 拼版 / 拆分。")
            return False
        if self.canvas.annotation_count() == 0:
            return True
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            message = self.canvas.apply_annotations()
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            self._show_error("应用标注失败", exc)
            return False
        QApplication.restoreOverrideCursor()
        self._flash(message)
        self._refresh_actions()
        return True

    # ------------------------------------------------------------------ #
    # 签名（V6.2 / V6.3）：多张签名 PNG 保存在 <程序目录>/signature 下
    # ------------------------------------------------------------------ #
    def _load_signature_library(self) -> list[str]:
        """（同步版，保留给旧调用/测试）加载签名目录；旧版 signature_path 指向目录外的有效 PNG 自动复制进来。"""
        folder = paths.signature_dir()
        saved = str(self.settings.get("signature_path") or "")
        if saved:
            saved_native = native_path(saved)
            if validate_signature_png(saved_native)[0]:
                try:
                    same_dir = (os.path.normcase(os.path.dirname(os.path.abspath(saved_native)))
                                == os.path.normcase(os.path.abspath(folder)))
                except OSError:
                    same_dir = False
                if not same_dir:
                    migrated, _error = import_signature_png(saved_native, folder)
                    if migrated:
                        self.settings.set("signature_path", migrated)
                        self.settings.save()
        return list_signature_files(folder)

    def _start_signature_library_load(self) -> None:
        """V7.1：窗口先显示，signature 目录的扫描/校验/迁移/解码放到后台线程。"""
        if self._sig_library_ready:
            return
        import threading

        gen = self._sig_library_gen
        folder = paths.signature_dir()
        saved = str(self.settings.get("signature_path") or "")
        thread = threading.Thread(target=self._signature_library_worker, args=(gen, folder, saved),
                                  name="PDFModify-SignatureLoad", daemon=True)
        self._sig_library_thread = thread
        thread.start()

    def _signature_library_worker(self, gen: int, folder: str, saved: str) -> None:
        """后台线程：只做文件和图片校验（QImage 解码，不碰任何界面控件）。"""
        migrated = ""
        try:
            if saved:
                saved_native = native_path(saved)
                if validate_signature_png(saved_native)[0]:
                    try:
                        same_dir = (os.path.normcase(os.path.dirname(os.path.abspath(saved_native)))
                                    == os.path.normcase(os.path.abspath(folder)))
                    except OSError:
                        same_dir = False
                    if not same_dir:
                        migrated_path, _error = import_signature_png(saved_native, folder)
                        if migrated_path:
                            migrated = migrated_path
            library = list_signature_files(folder)
        except Exception:  # noqa: BLE001
            library = []
        try:
            self.signatureLibraryLoaded.emit(gen, list(library), migrated)
        except RuntimeError:
            pass  # 窗口/程序已经退出，信号目标已销毁

    def _on_signature_library_loaded(self, gen: int, library: list, migrated: str) -> None:
        """后台签名库加载完成（主线程）：回到界面线程里回填画布和工具栏。"""
        if gen != self._sig_library_gen:
            return   # 期间用户手动设置/刷新过签名库，丢弃这次旧结果
        if self.canvas.signature_paths:
            return   # 期间已经被手动 set_signature_path(s) 设过，以手动设置为准
        self._sig_library_ready = True
        if migrated:
            self.settings.set("signature_path", migrated)
            self.settings.save()
        self._apply_signature_library(library, persist=False)

    def _apply_signature_library(self, library: list[str], selected: str = "",
                                 *, persist: bool = True) -> None:
        """把签名库列表应用到画布/工具栏；persist=True 时同步写回 settings.signature_path。"""
        self.canvas.set_signature_paths(library)
        self._rebuild_signature_toolbar()
        if persist:
            if library:
                current = selected if selected in library else library[0]
                if str(self.settings.get("signature_path") or "") != current:
                    self.settings.set("signature_path", current)
                    self.settings.save()
            elif str(self.settings.get("signature_path") or ""):
                self.settings.set("signature_path", "")
                self.settings.save()
        self._refresh_actions()

    def _refresh_signature_library(self, selected: str = "") -> None:
        """手动刷新（设置签名/移除后）：同步执行，让还在跑的后台首轮加载结果作废。"""
        self._sig_library_gen += 1
        self._sig_library_ready = True
        library = list_signature_files(paths.signature_dir())
        self._apply_signature_library(library, selected, persist=True)

    def choose_signature(self) -> None:
        """编辑菜单：管理多张签名 PNG（下拉框带缩略图），保存到 signature 目录。"""
        dialog = _lazy_attr("SignatureDialog")(self, paths.signature_dir())
        dialog.exec()
        self._refresh_signature_library(dialog.current_path())
        count = len(self.canvas.signature_paths)
        if count:
            self._flash(f"已更新签名：共 {count} 张（保存在 signature 目录）· 浏览页面右键「签名」选择置入")
        else:
            self._flash("还没有签名图片：点「编辑 → 设置签名...」添加带透明通道的 PNG")

    def _on_signatures_changed(self, count: int) -> None:
        if hasattr(self, "signature_label"):
            self.signature_label.setText(f"签名 · 待应用 {count} 处")
            self.btn_signature_apply.setEnabled(count > 0)
            self.btn_clear_signatures.setEnabled(count > 0)
        if hasattr(self, "signature_bar") and self.signature_bar is not None:
            want = count > 0
            if self.signature_bar.isVisible() != want:
                self.signature_bar.setVisible(want)
                self._activate_central_layout()
        # 签名待应用状态变了：裁剪 / 标注的入口跟着互斥刷新
        self._refresh_tool_exclusion()
        if hasattr(self, "lbl_stats"):
            self._update_status()

    def _ensure_signature_edit_password(self) -> str:
        """置入过签名的文档在保存时必须有编辑密码；没有就生成一个并在对话框里明文显示。"""
        if not self._signature_edit_pw:
            alphabet = string.ascii_letters + string.digits
            self._signature_edit_pw = "Sig-" + "".join(secrets.choice(alphabet) for _ in range(10))
        return self._signature_edit_pw

    def _on_signature_committed(self, doc_id: int) -> None:
        self._signed_docs.add(int(doc_id))
        self._ensure_signature_edit_password()

    def _apply_signatures(self) -> None:
        if self.canvas.signature_count() == 0:
            self._flash("还没有待应用的签名")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            message = self.canvas.apply_signatures()
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            self._show_error("应用签名失败", exc)
            return
        QApplication.restoreOverrideCursor()
        if self._signed_docs:
            pw = self._ensure_signature_edit_password()
            message += f" · 已自动加编辑密码：{pw}（保存时一并写入 PDF）"
        self._flash(message)
        self._refresh_actions()

    def _clear_signatures(self) -> None:
        if self.canvas.signature_count() == 0:
            self._flash("没有待清除的签名")
            return
        self.canvas.clear_signatures()
        self._flash("已清除未应用的签名")
        self._refresh_actions()

    # ------------------------------------------------------------------ #
    # 填写表单（V5）
    # ------------------------------------------------------------------ #
    def _on_page_double_clicked(self, _uid: str) -> None:
        """浏览模式下双击页面：当前文档有可填表单 → 进入填写模式；没有表单则无动作。

        涂黑（标密）不在这里触发——它只能从工具栏 / 编辑菜单 / Ctrl+B 进入。
        """
        if self.canvas.mode != "browse":
            return
        if not self.model.has_fillable_fields() or not self.act_form.isEnabled():
            return
        if not self.act_form.isChecked():
            self.act_form.setChecked(True)

    def _set_form_mode(self, enabled: bool) -> None:
        if enabled:
            if not self.model.pages:
                self._refresh_actions()
                return
            if not self.model.has_fillable_fields():
                self._refresh_actions()
                self._flash("当前文档没有可填写的表单字段（文本域 / 复选框）")
                return
            ref = self.canvas.current_ref()
            # 先把表单条显示出来并让布局生效，视口高度才是最终值
            self.form_bar.setVisible(True)
            self._activate_central_layout()
            self.canvas.set_mode("form", ref.uid if ref else None)
            self._flash("填写表单：直接点字段输入或勾选，填完点「应用填写」写入 PDF")
        else:
            if self.canvas.mode == "form":
                self.canvas.set_mode("browse")
                self._flash("已退出填写模式（未应用的修改已丢弃）")
            self.canvas.setFocus()
        self._refresh_actions()
        if self.canvas.mode == "form":
            self._on_form_changed(self.canvas.form_pending_count())

    def _apply_form(self) -> bool:
        """「应用填写」按钮：把界面上改过的字段写进 PDF，成功后自动退出填写模式。"""
        if self.canvas.mode != "form":
            return False
        if self.canvas.form_pending_count() == 0:
            self._flash("没有需要写入的填写内容")
            return False
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            ok, message = self.canvas.apply_form()
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            self._show_error("应用填写失败", exc)
            return False
        QApplication.restoreOverrideCursor()
        self._flash(message)
        self._refresh_actions()
        return ok

    def _reset_form_edits(self) -> None:
        if self.canvas.mode != "form":
            return
        self.canvas.reset_form_edits()
        self._flash("已还原为 PDF 原值")

    # ------------------------------------------------------------------ #
    # 拼版 / 提取 / 保存
    # ------------------------------------------------------------------ #
    def nup(self) -> None:
        if not self.model.pages:
            return
        if self.canvas.mode == "form":
            self._flash("正在填写表单：请先点「应用填写」或按 Esc 退出再拼版")
            return
        self._templates = templates.load_templates()
        selected = len(self.canvas.selection)
        nup_dialog = _lazy_attr("NupDialog")
        dialog = nup_dialog(self._templates, selected, len(self.model.pages), self)
        if dialog.exec() != nup_dialog.Accepted:
            return
        tpl = dialog.template()
        self._templates = templates.load_templates()   # 对话框里可能刚存过模板
        refs = self.canvas.selected_refs() if dialog.use_selected() else list(self.model.pages)
        if not refs:
            refs = list(self.model.pages)
        if not self._commit_pending_annotations():
            return
        items = self.model.export_items(refs)

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            doc, sheets = pdfcore.build_nup_document(tpl, items, auto_rotate=tpl.auto_rotate)
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            self._show_error("拼版失败", exc)
            return
        QApplication.restoreOverrideCursor()

        if sheets == 0:
            pdfcore.close_quietly(doc)
            QMessageBox.warning(self, "拼版", "没有可拼版的页面")
            return

        if dialog.replace_in_place():
            new_refs = self.model.add_generated_document(doc, f"拼版 {tpl.name}")
            uids = [r.uid for r in refs]
            with self.model.edit("拼版"):
                self.model.replace_refs(uids, new_refs)
            self.canvas.clear_selection()
            if new_refs:
                self.canvas.current_uid = new_refs[0].uid
                self.canvas.select([new_refs[0].uid])
            self._flash(f"拼版完成：{len(refs)} 页 → {sheets} 张拼版页")
        else:
            start = self.settings.get("last_dir") or ""
            default = os.path.join(start, f"{tpl.id}-拼版.pdf")
            path, _ = QFileDialog.getSaveFileName(self, "保存拼版结果", native_path(default),
                                                  "PDF 文件 (*.pdf)")
            if not path:
                pdfcore.close_quietly(doc)
                return
            path = native_path(path)
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
            try:
                pdfcore.save_new_document(doc, path)
            except pdfcore.PdfError as exc:
                QMessageBox.warning(self, "保存失败", str(exc))
                return
            finally:
                pdfcore.close_quietly(doc)
            self.settings.set("last_dir", os.path.dirname(path))
            self.settings.save()
            self._flash(f"已保存拼版文件：{os.path.basename(path)}（{sheets} 页）")
        self._refresh_actions()

    def split_pages(self) -> None:
        """拆分页面（拼版的反向）：把一页按模板的行列切成多张，可选重合度。"""
        if not self.model.pages:
            return
        if self.canvas.mode == "form":
            self._flash("正在填写表单：请先点「应用填写」或按 Esc 退出再拆分")
            return
        split_tpls = templates.load_split_templates()
        self.model.ensure_all_sizes()   # V7.8：后台还在取尺寸时先补齐，拆页要精确几何
        selected_refs = self.canvas.selected_refs()
        sizes_selected = [self.model.display_size(r) for r in selected_refs]
        sizes_all = [self.model.display_size(r) for r in self.model.pages]
        split_dialog = _lazy_attr("SplitDialog")
        dialog = split_dialog(split_tpls, sizes_selected, sizes_all, self)
        if dialog.exec() != split_dialog.Accepted:
            return
        tpl = dialog.template()
        refs = selected_refs if dialog.use_selected() else list(self.model.pages)
        if not refs:
            refs = list(self.model.pages)
        self.apply_split(tpl, refs, replace_in_place=dialog.replace_in_place())

    def apply_split(self, tpl, refs: list, *, replace_in_place: bool = True,
                    out_path: str | None = None) -> bool:
        """执行拆分（对话框确认之后的部分；out_path 仅测试用，跳过另存为对话框）。"""
        if not self._commit_pending_annotations():
            return False
        items = self.model.export_items(refs)

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            doc, counts = pdfcore.build_split_document(tpl, items)
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            self._show_error("拆分失败", exc)
            return False
        QApplication.restoreOverrideCursor()

        total = doc.page_count
        if total == 0:
            pdfcore.close_quietly(doc)
            self._flash("没有可拆分的页面（边距/间距太大，页面放不下这些格子）")
            return False

        skipped = sum(1 for c in counts if c == 0)
        if replace_in_place:
            new_refs = self.model.add_generated_document(doc, f"拆分 {tpl.name}")
            with self.model.edit("拆分页面"):
                cursor = 0
                for ref, cnt in zip(refs, counts):
                    chunk = new_refs[cursor:cursor + cnt]
                    cursor += cnt
                    self.model.replace_refs([ref.uid], chunk)
            self.canvas.clear_selection()
            first_chunk = new_refs[:counts[0]] if counts else []
            if first_chunk:
                self.canvas.current_uid = first_chunk[0].uid
                self.canvas.select([r.uid for r in first_chunk])
                self.canvas.ensure_visible(first_chunk[0].uid)
            self._flash(f"拆分完成：{len(refs)} 页 → {total} 页"
                        + (f"（{skipped} 页放不下，保持原样）" if skipped else ""))
        else:
            path = out_path
            if not path:
                start = self.settings.get("last_dir") or ""
                default = os.path.join(start, f"{tpl.id}-拆分.pdf")
                path, _ = QFileDialog.getSaveFileName(self, "保存拆分结果", native_path(default),
                                                      "PDF 文件 (*.pdf)")
                if not path:
                    pdfcore.close_quietly(doc)
                    return False
            path = native_path(path)
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
            try:
                pdfcore.save_new_document(doc, path)
            except pdfcore.PdfError as exc:
                QMessageBox.warning(self, "保存失败", str(exc))
                return False
            finally:
                pdfcore.close_quietly(doc)
            self.settings.set("last_dir", os.path.dirname(path))
            self.settings.save()
            self._flash(f"已保存拆分文件：{os.path.basename(path)}（{total} 页）")
        self._refresh_actions()
        return True

    # ------------------------------------------------------------------ #
    # 关联 PDF（文件菜单里，点一下关联/取消，不弹窗）
    # ------------------------------------------------------------------ #
    def _refresh_assoc_action(self) -> None:
        self.act_assoc.setText(fileassoc.menu_text())
        self.act_assoc.setEnabled(fileassoc.winreg is not None)
        associated = fileassoc.is_associated() if fileassoc.winreg is not None else False
        self.act_assoc.setIcon(make_icon("assoc_on" if associated else "assoc_off", self.theme_name))

    def toggle_pdf_association(self) -> None:
        if fileassoc.is_associated():
            ok, message = fileassoc.unassociate()
        else:
            ok, message = fileassoc.associate()
        self._refresh_assoc_action()
        self._flash(message)

    def print_pages(self) -> None:
        """打开「打印预览」：先看纸面效果、调好范围/纸张/方向/页边距/缩放，再点「打印」。

        默认范围延续 V5 习惯：有选中页就打选中页，没选中打全部页。
        预览里会先把还没应用的标注叠进页面，保证预览和打印结果一致。
        """
        if self.canvas.mode == "form":
            self._flash("正在填写表单：请先点「应用填写」或按 Esc 退出再打印")
            return
        if not self.model.pages:
            return
        if not self._commit_pending_annotations():
            return
        self.model.ensure_all_sizes()   # V7.8：后台还在取尺寸时先补齐，打印要精确分页
        dialog = _lazy_attr("PrintPreviewDialog")(self.model, list(self.model.pages),
                                                  self.canvas.selected_refs(), self.settings, self)
        if dialog.exec() != QDialog.Accepted:
            return
        self._flash(f"已发送到打印机：{dialog.total_printed} 页")

    def _print_refs(self, printer, refs: list) -> tuple[int, int]:
        """把给定页引用绘制到 printer 上（沿用 printer 当前设置），返回 (总页数, 失败页数)。

        保留给自检 / 直接传入 QPrinter 的场景；主流程走 PrintPreviewDialog。
        """
        try:
            return _lazy_attr("print_refs")(printer, self.model, refs)
        except _lazy_attr("PrintError"):
            QMessageBox.warning(self, "打印", "无法启动打印机")
            return 0, len(refs)

    def extract_selected(self) -> None:
        """提取选中页（V7.6）：弹出 ExtractDialog 选「单页模式 / 整体模式」，位置自动默认到桌面。

        - 单页模式：桌面新建 <原文件名>-单页提取-YYYYMMddHHmmss 目录，每页一个 <原文件名>_001.pdf；
        - 整体模式：桌面保存 <原文件名>-提取-YYYYMMddHHmmss.pdf（合并选中页）。
        """
        if self.canvas.mode == "form":
            self._flash("正在填写表单：请先点「应用填写」或按 Esc 退出再提取")
            return
        refs = self.canvas.selected_refs()
        if not refs:
            self._flash("先选中要提取的页面")
            return
        infos = list(self.model.docs.values())
        stem = os.path.splitext(infos[0].name)[0] if infos else "提取"
        total_pages = len(self.model.pages)
        # 提取出的页保留当前文档里的页码（1 起），方便对回原文件
        numbers = [self.model.index_of(ref.uid) + 1 for ref in refs]
        extract_dialog = _lazy_attr("ExtractDialog")
        dialog = extract_dialog(stem, numbers, total_pages, self._desktop_dir(), self)
        if dialog.exec() != QDialog.Accepted:
            return
        if not self._commit_pending_annotations():
            return
        target = native_path(dialog.target())
        if dialog.mode() == dialog.MODE_SINGLE:
            self._extract_pages_as_files(refs, numbers, total_pages, stem, target)
        else:
            self._extract_pages_to_file(refs, target)

    def _extract_pages_to_file(self, refs: list, path: str) -> None:
        """整体模式：把选中页合并提取成一个 PDF 文件。"""
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            written, problems = pdfcore.export_pages(self.model.export_items(refs), path)
        except pdfcore.PdfError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "提取失败", str(exc))
            return
        QApplication.restoreOverrideCursor()
        self._flash(f"已提取 {written} 页 → {os.path.basename(path)}")
        if problems:
            QMessageBox.warning(self, "提取时有问题", "\n".join(problems[:6]))

    def _extract_pages_as_files(self, refs: list, numbers: list[int], total_pages: int,
                                stem: str, out_dir: str) -> None:
        """单页模式：每页单独提取成一个 PDF，全部放进 out_dir（不存在则新建）。"""
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "无法创建提取目录", f"{out_dir}\n{exc}")
            return
        pad = max(3, len(str(total_pages)))
        total = len(refs)
        progress = QProgressDialog("正在提取 PDF…", "取消", 0, total, self)
        progress.setWindowTitle("提取选中页")
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)
        QApplication.processEvents()
        written = 0
        problems: list[str] = []
        cancelled = False
        for index, ref in enumerate(refs):
            if progress.wasCanceled():
                cancelled = True
                break
            number = numbers[index]
            out_path = os.path.join(out_dir, f"{stem}_{number:0{pad}d}.pdf")
            progress.setLabelText(
                f"正在提取 PDF…（{index + 1}/{total}）{os.path.basename(out_path)}")
            QApplication.processEvents()
            try:
                items = self.model.export_items([ref])
                if not items:
                    raise pdfcore.PdfError("来源文档已关闭")
                page_written, page_problems = pdfcore.export_pages(items, out_path)
                written += page_written
                problems.extend(f"第 {number} 页：{p}" for p in page_problems)
            except Exception as exc:  # noqa: BLE001
                problems.append(f"第 {number} 页：{exc}")
            progress.setValue(index + 1)
        progress.close()
        progress.deleteLater()

        folder_name = os.path.basename(out_dir)
        if cancelled and written == 0:
            try:
                os.rmdir(out_dir)   # 一份都没写出来：别留一个空目录
            except OSError:
                pass
        if written == 0:
            if cancelled:
                self._flash("已取消提取")
            else:
                QMessageBox.warning(self, "提取失败",
                                    "\n".join(problems[:8]) or "没有提取出任何页面")
            return
        if cancelled:
            self._flash(f"已取消：已提取 {written}/{total} 页 → {folder_name}")
        else:
            self._flash(f"已将 {written} 页分别提取为独立 PDF → {folder_name}")
        if problems:
            QMessageBox.warning(self, "提取时有问题", "\n".join(problems[:8]))

    @staticmethod
    def _desktop_dir() -> str:
        """默认起始目录：当前用户桌面；取不到时退回用户主目录。"""
        try:
            desktop = QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.DesktopLocation)
            if desktop and os.path.isdir(desktop):
                return native_path(desktop)
        except Exception:  # noqa: BLE001
            pass
        return native_path(os.path.expanduser("~"))

    def export_jpg_as(self) -> None:
        """文件 → 另存...（V6.6）：把页面按所选 DPI 导出成 JPG 图片。

        - 有选中页只导出选中页，没选中导出全部页；
        - 在所选目录（默认桌面）下新建 <原文件名>_导出_YYYYMMDDHHmmss 子目录，JPG 全放进去；
        - 文件名 <原文件名>_001.jpg，页码补零位数按当前文档总页数（至少 3 位）。
        """
        if not self.model.pages:
            return
        if self.canvas.mode == "form":
            self._flash("正在填写表单：请先点「应用填写」或按 Esc 退出再另存")
            return
        selected = self.canvas.selected_refs()
        refs = selected or list(self.model.pages)
        if not self._commit_pending_annotations():
            return
        infos = list(self.model.docs.values())
        stem = os.path.splitext(infos[0].name)[0] if infos else "PDF"
        total_pages = len(self.model.pages)
        # 导出的页在当前文档里的页码（1 起）：导出选中页时保留原页码，方便对回原文件
        numbers = [self.model.index_of(ref.uid) + 1 for ref in refs]
        self.model.ensure_page_size(refs[0])
        first_pt = self.model.display_size(refs[0])
        dialog = _lazy_attr("JpegExportDialog")(stem, numbers, total_pages, first_pt, self._desktop_dir(),
                                                self, dpi=self._jpg_dpi, quality=self._jpg_quality)
        if dialog.exec() != QDialog.Accepted:
            return
        base_dir = dialog.base_dir()
        dpi = dialog.dpi()
        quality = dialog.quality()
        # 记住上次的 DPI 与质量；导出目录按约定每次默认桌面，不记
        self._jpg_dpi = dpi
        self._jpg_quality = quality
        self.settings.set("jpg_export_dpi", dpi)
        self.settings.set("jpg_export_quality", quality)
        self.settings.save()
        # 目录名用对话框打开时取的时间戳（与预览一致）；重名自动加 _2、_3
        out_dir = dialog.target_dir()
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "无法创建导出目录", f"{out_dir}\n{exc}")
            return
        pad = max(3, len(str(total_pages)))
        total = len(refs)
        progress = QProgressDialog("正在导出 JPG…", "取消", 0, total, self)
        progress.setWindowTitle("另存为 JPG")
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)
        QApplication.processEvents()
        written = 0
        problems: list[str] = []
        cancelled = False
        for index, ref in enumerate(refs):
            if progress.wasCanceled():
                cancelled = True
                break
            number = numbers[index]
            out_path = os.path.join(out_dir, f"{stem}_{number:0{pad}d}.jpg")
            progress.setLabelText(
                f"正在导出 JPG…（{index + 1}/{total}）{os.path.basename(out_path)}")
            QApplication.processEvents()
            try:
                doc = self.model.doc_of(ref)
                if doc is None:
                    raise pdfcore.PdfError("来源文档已关闭")
                pdfcore.export_page_jpeg(doc, ref.page_no, out_path,
                                         dpi=dpi, quality=quality, rotate=ref.rotate)
                written += 1
            except Exception as exc:  # noqa: BLE001
                problems.append(f"第 {number} 页：{exc}")
            progress.setValue(index + 1)
        progress.close()
        progress.deleteLater()

        if cancelled and written == 0:
            try:
                os.rmdir(out_dir)   # 一张都没写出来：别留一个空目录
            except OSError:
                pass
        if written == 0:
            if cancelled:
                self._flash("已取消另存为 JPG")
            else:
                QMessageBox.warning(self, "导出失败",
                                    "\n".join(problems[:8]) or "没有导出任何页面")
            return
        folder_name = os.path.basename(out_dir)
        if cancelled:
            self._flash(f"已取消：已导出 {written}/{total} 页 JPG → {folder_name}")
        else:
            self._flash(f"已导出 {written} 页 JPG → {folder_name}（{dpi} DPI · 质量 {quality}）")
        if problems:
            QMessageBox.warning(self, "导出时有问题", "\n".join(problems[:8]))

    def save_as(self) -> None:
        if not self.model.pages:
            return
        # V8：文本块编辑框还开着时先应用（Ctrl+S 不会抢焦点触发失焦提交）
        self.canvas.commit_text_edit_if_any()
        # 正在填写表单时按 Ctrl+S：先把改过的字段写进 PDF（写不进就中止保存，避免静默丢内容）
        if self.canvas.mode == "form":
            if self.canvas.form_pending_count() > 0:
                if not self._apply_form():
                    return
            else:
                self.canvas.set_mode("browse")
                self._refresh_actions()
        if not self._commit_pending_annotations():
            return
        start = self.settings.get("last_dir") or ""
        if self._saved_path:
            default = self._saved_path
        else:
            infos = list(self.model.docs.values())
            name = os.path.splitext(infos[0].name)[0] if infos else "PDF"
            folder = start or (os.path.dirname(infos[0].path) if infos and infos[0].path else "")
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            default = os.path.join(folder, f"{name}_修改_{stamp}.pdf")
        signed = bool(self._signed_docs)
        owner_default = self._ensure_signature_edit_password() if signed else ""
        save_dialog = _lazy_attr("SaveDialog")
        if signed:
            dialog = save_dialog(native_path(default), len(self.model.pages), self,
                                 owner_default=owner_default, signed=True)
        else:
            # 保持普通保存的构造参数不变（兼容只接受三个参数的旧调用/自检替身）
            dialog = save_dialog(native_path(default), len(self.model.pages), self)
        if dialog.exec() != save_dialog.Accepted:
            return
        request = dialog.request()
        if signed:
            # 置入过签名的文件必须带编辑密码：用户在对话框里清空也自动补回
            if not request.options.owner_pw:
                request.options.owner_pw = self._ensure_signature_edit_password()
            self._signature_edit_pw = request.options.owner_pw
        path = native_path(request.path)      # 对话框无论给什么分隔符，落地一律用 \
        items = self.model.export_items()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            written, problems = pdfcore.export_pages(items, path, request.options)
        except pdfcore.PdfError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        QApplication.restoreOverrideCursor()

        self._saved_path = path
        self._baseline = self._edit_count
        self.settings.set("last_dir", os.path.dirname(path))
        self.settings.save()
        self._update_status()

        extra = request.options.extra
        notes = [f"已保存 {written} 页 → {os.path.basename(path)}"]
        if extra.get("encrypted"):
            if request.options.user_pw:
                notes.append("已用打开密钥加密（AES-256）")
            if signed:
                notes.append("签名文件已加编辑密钥（AES-256）")
            if extra.get("owner_generated"):
                notes.append("编辑密钥自动生成，权限限制已生效")
        elif extra.get("restriction_ignored"):
            notes.append("未填密钥，权限限制不会生效")
        if problems:
            notes.append("有 " + str(len(problems)) + " 处问题：" + "、".join(problems[:3]))
        self._flash(" · ".join(notes))

    # ------------------------------------------------------------------ #
    # 其它
    # ------------------------------------------------------------------ #
    def refresh_view(self) -> None:
        """F5：丢掉位图重新渲染。页面显示不对时的兜底。"""
        if not self.model.pages:
            return
        self.canvas.refresh_all()
        self._flash("已重新渲染")
        self._refresh_actions()

    def apply_system_theme(self, theme: str | None = None) -> None:
        """深浅色跟随系统：系统主题变了（或传入 theme）就重刷调色板、图标、画布。

        没有手动开关——菜单里不提供切换，配置里也没有 theme 项。
        """
        new = theme or system_theme()
        if new == self.theme_name:
            return
        self.theme_name = new
        app = QApplication.instance()
        if app is not None:
            apply_palette(app, new)
        self._apply_icons()
        self.canvas.apply_theme(new)

    def show_about(self) -> None:
        from .templates import templates_path
        shortcuts = (
            ("Ctrl+O", "打开"),
            ("Ctrl+W", "关闭文档"),
            ("Ctrl+S", "保存"),
            ("Ctrl+P", "打印预览"),
            ("Ctrl+滚轮", "缩放"),
            ("Ctrl+B", "标记密文"),
            ("Ctrl+T", "填写表单"),
            ("Ctrl+F", "查找/搜索"),
            ("Ctrl+R / Shift+R", "旋转"),
            ("Ctrl+M", "拼版"),
            ("Ctrl+Shift+M", "拆分页面"),
            ("Del", "删除页"),
            ("Ctrl+Z", "撤销"),
        )
        rows = "".join(
            f"<tr><td width='140' style='padding-right:18px;'><b>{key}</b></td>"
            f"<td>{desc}</td></tr>"
            for key, desc in shortcuts
        )
        link_color = "#4A8CF8" if self.theme_name == "dark" else "#2F7BF6"
        repo_url = "https://github.com/oMMh6666/PDFModify"
        html = (
            f"<b>{APP_NAME} {__version__}</b><br>"
            "高效 PDF 修改工具：拖页排序、旋转、标记密文涂黑、填写表单、文本标注（逐字字体/加粗/倾斜）、文本块在位编辑、拼版、拆分页面、打印（带预览）、加密。<br><br>"
            f"配置文件目录：<br>{paths.config_dir()}<br><br>"
            f"拼版模板：<br>{templates_path()}<br><br>"
            "开源协议：<b>MIT License</b>（详见仓库 LICENSE）<br>"
            f"GitHub：<a href='{repo_url}' style='color:{link_color};'>{repo_url}</a><br><br>"
            "<b>快捷键</b><br>"
            f"<table cellspacing='0' cellpadding='3'>{rows}</table>"
        )
        box = QMessageBox(self)
        box.setWindowTitle(f"关于 {APP_NAME}")
        box.setIconPixmap(app_icon().pixmap(56, 56))
        box.setTextFormat(Qt.RichText)
        box.setTextInteractionFlags(Qt.TextBrowserInteraction)
        box.setText(html)
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        for label in box.findChildren(QLabel):
            label.setOpenExternalLinks(True)

        # V8.1：关于弹窗点任意位置（空白/文字/链接/按钮/弹窗外）都直接关闭
        from PySide6.QtCore import QObject

        class _AboutClickCloser(QObject):
            def __init__(self, target) -> None:
                super().__init__(target)
                self._target = target

            def eventFilter(self, obj, event):  # noqa: N802
                if event.type() == QEvent.MouseButtonPress and self._target.isVisible():
                    self._target.done(int(QMessageBox.StandardButton.Ok))
                    return True
                return False

        app = QApplication.instance()
        closer = _AboutClickCloser(box)
        if app is not None:
            app.installEventFilter(closer)
        try:
            box.exec()
        finally:
            if app is not None:
                app.removeEventFilter(closer)
            # 关掉后销毁弹窗（其子对象 closer 一并释放）；不要单独 deleteLater closer，
            # 否则 Qt 在下次打开模态弹窗时会异常中止
            box.deleteLater()

    def _show_error(self, title: str, exc: Exception) -> None:
        detail = traceback.format_exc(limit=3)
        QMessageBox.critical(self, title, f"{exc}\n\n{detail}")

    # ---- 拖放（窗口级，画布之外的区域） ----
    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            files = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            self.open_dropped_files(files, -1)
            event.acceptProposedAction()

    # ------------------------------------------------------------------ #
    # 窗口位置 / 大小
    # ------------------------------------------------------------------ #
    DEFAULT_SIZE = (1360, 880)
    MIN_SIZE = (560, 400)
    # 恢复位置时，至少要在这个屏幕上露出这么大一块，否则重新居中
    MIN_VISIBLE = (140, 70)

    def _restore_window(self, settings: Settings) -> None:
        """恢复上次关闭时的位置和大小。

        - 有完整记录（window_rect）且那块位置现在还在某块屏幕上 → 连位置一起恢复；
        - 只有宽高（老配置）、或位置已经不在任何屏幕上（拔了副屏、分辨率变了）→ 只恢复大小并居中；
        - 什么都没有 → 默认大小居中。
        """
        want = self._saved_rect(settings)
        placed = False
        if want is not None and settings.get("window_rect") and self._rect_visible(want):
            self.setGeometry(want)
            placed = True
        elif want is not None:
            self.resize(want.size())
        else:
            self.resize(*self.DEFAULT_SIZE)

        if not placed:
            self._pending_center = True

        if bool(settings.get("window_maximized")):
            self.setWindowState(self.windowState() | Qt.WindowMaximized)

    def _saved_rect(self, settings: Settings) -> QRect | None:
        rect = settings.get("window_rect")
        if isinstance(rect, (list, tuple)) and len(rect) == 4:
            try:
                x, y, w, h = (int(v) for v in rect)
            except (TypeError, ValueError):
                x = y = w = h = -1
            if w >= self.MIN_SIZE[0] and h >= self.MIN_SIZE[1]:
                return QRect(x, y, w, h)
        size = settings.get("window")
        if isinstance(size, (list, tuple)) and len(size) == 2:
            try:
                w, h = int(size[0]), int(size[1])
            except (TypeError, ValueError):
                return None
            if w >= self.MIN_SIZE[0] and h >= self.MIN_SIZE[1]:
                return QRect(0, 0, w, h)
        return None

    def _rect_visible(self, rect: QRect) -> bool:
        need_w, need_h = self.MIN_VISIBLE
        for screen in QApplication.screens():
            avail = screen.availableGeometry()
            overlap = avail.intersected(rect)
            if overlap.width() < need_w or overlap.height() < need_h:
                continue
            # 标题栏得能点到，不能整条缩在屏幕上方
            if rect.top() < avail.top() - 2 or rect.top() > avail.bottom() - need_h:
                continue
            return True
        return False

    def _center_on_screen(self) -> None:
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        frame = self.frameGeometry()      # 含标题栏和边框，按它算才是"看上去居中"
        w, h = frame.width(), frame.height()
        x = avail.left() + max(0, (avail.width() - w) // 2)
        y = avail.top() + max(0, (avail.height() - h) // 2)
        self.move(x, y)

    def _fit_window_to_screen(self) -> None:
        """缩放/小屏下，把窗口收进当前屏幕的可用区域（任务栏之上）。

        高 DPI（125%/150%/175%/200%）时逻辑像素变少，100% 下保存的窗口大小
        或默认 1360×880 可能比当前可用桌面还大；这里按「标题栏 + 边框」占用的
        额外尺寸把窗口缩到刚好放得下，并把整个外框挪回可用区域里。
        offscreen 测试平台的虚拟屏固定只有 800×800，会误伤测试里手动设置的
        1360 宽布局，所以跳过（真实 Windows 上不会走 offscreen）。
        """
        if QApplication.platformName() == "offscreen":
            return
        if self.isMaximized() or self.isFullScreen():
            return
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        frame = self.frameGeometry()
        extra_w = max(0, frame.width() - self.width())
        extra_h = max(0, frame.height() - self.height())
        max_w = max(self.MIN_SIZE[0], avail.width() - extra_w)
        max_h = max(self.MIN_SIZE[1], avail.height() - extra_h)
        new_w = max(self.MIN_SIZE[0], min(self.width(), max_w))
        new_h = max(self.MIN_SIZE[1], min(self.height(), max_h))
        if new_w != self.width() or new_h != self.height():
            self.resize(new_w, new_h)
        frame = self.frameGeometry()
        dx = dy = 0
        if frame.left() < avail.left():
            dx = avail.left() - frame.left()
        elif frame.right() > avail.right():
            dx = avail.right() - frame.right()
        if frame.top() < avail.top():
            dy = avail.top() - frame.top()
        elif frame.bottom() > avail.bottom():
            dy = avail.bottom() - frame.bottom()
        if dx or dy:
            self.move(self.x() + dx, self.y() + dy)
        self._schedule_toolbar_layout()

    def _on_screen_changed(self, _screen=None) -> None:
        # 窗口被拖到另一块（缩放比例不同的）屏幕后，尺寸可能超出那块屏幕，重新收一遍
        QTimer.singleShot(0, self._fit_window_to_screen)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # 窗口没显示时拿不到标题栏高度，居中要等真正显示出来再算
        pending = self._pending_center
        if pending:
            self._pending_center = False
            self._fit_window_to_screen()
            self._center_on_screen()
        else:
            self._fit_window_to_screen()
        self._schedule_toolbar_layout()
        if not self._screen_hooked:
            handle = self.windowHandle()
            if handle is not None:
                handle.screenChanged.connect(self._on_screen_changed)
                self._screen_hooked = True

    def closeEvent(self, event) -> None:  # noqa: N802
        # 和"关闭当前文档"同一套询问逻辑：保存/丢弃/取消
        if self._ask_on_close and self.model.pages and not self.close_document():
            event.ignore()
            return
        self._remember_window()
        self.settings.save()
        self.model.close_all()
        super().closeEvent(event)

    def _remember_window(self) -> None:
        """最大化时记 normalGeometry（还原后的框），否则记当前框。"""
        maximized = self.isMaximized() or self.isFullScreen()
        geo = self.normalGeometry() if maximized else self.geometry()
        if not geo.isValid() or geo.width() < self.MIN_SIZE[0]:
            geo = self.geometry()
        self.settings.set("window_rect", [geo.x(), geo.y(), geo.width(), geo.height()])
        self.settings.set("window", [geo.width(), geo.height()])
        self.settings.set("window_maximized", bool(self.isMaximized()))