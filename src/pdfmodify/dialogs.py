"""对话框：打开密码、保存（含两行明文密钥）、拼版模板选择。"""

from __future__ import annotations

import math
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QIntValidator, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QFrame, QGridLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QRadioButton, QScrollArea,
                               QSpinBox, QVBoxLayout, QWidget)

from . import paths, pdfcore
from .paths import native_path
from .settings import (JPG_DPI_CHOICES, JPG_DPI_DEFAULT, JPG_DPI_MAX, JPG_DPI_MIN,
                       JPG_QUALITY_CHOICES, JPG_QUALITY_DEFAULT)
from .signature import (delete_signature_file, import_signature_png, list_signature_files,
                        signature_display_name)
from .templates import (UNNAMED, NupTemplate, PAPER_SIZES, ORDER_LABELS, SplitTemplate,
                        default_split_templates, default_templates, save_split_templates,
                        save_templates, split_templates_path, templates_path, unique_id,
                        unique_name)


def _fit_dialog_to_screen(dlg: QDialog) -> None:
    """高 DPI 缩放 / 小屏时，把对话框收进当前屏幕可用区域（不压到任务栏下面）。"""
    screen = dlg.screen() or QApplication.primaryScreen()
    if screen is None:
        return
    avail = screen.availableGeometry()
    frame = dlg.frameGeometry()
    extra_w = max(0, frame.width() - dlg.width())
    extra_h = max(0, frame.height() - dlg.height())
    max_w = max(dlg.minimumWidth(), avail.width() - extra_w)
    max_h = max(200, avail.height() - extra_h)
    new_w = min(dlg.width(), max_w)
    new_h = min(dlg.height(), max_h)
    if new_w != dlg.width() or new_h != dlg.height():
        dlg.resize(new_w, new_h)
        frame = dlg.frameGeometry()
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
        dlg.move(dlg.x() + dx, dlg.y() + dy)


class FitDialog(QDialog):
    """显示时自动收进屏幕可用区域的对话框基类。"""

    def showEvent(self, event) -> None:  # noqa: N802
        # 带滚动区的对话框，Qt 给的 sizeHint 只是滚动区的默认小高度；
        # 屏幕够大时先撑到内容自然高度（不出现多余滚动条），再由下面收进屏幕。
        preferred_h = getattr(self, "_preferred_height", 0)
        if preferred_h:
            self.resize(max(self.width(), self.minimumWidth()), preferred_h)
        super().showEvent(event)
        _fit_dialog_to_screen(self)


class PasswordDialog(FitDialog):
    """打开加密 PDF 时输入密码。"""

    def __init__(self, filename: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("需要密码")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)

        title = QLabel("这个 PDF 设置了打开密码")
        title.setObjectName("title")
        layout.addWidget(title)
        name = QLabel(filename)
        name.setObjectName("hint")
        name.setWordWrap(True)
        layout.addWidget(name)

        self.edit = QLineEdit()
        self.edit.setPlaceholderText("请输入打开密码")
        self.edit.setEchoMode(QLineEdit.Normal)
        layout.addWidget(self.edit)

        self.error = QLabel("")
        self.error.setStyleSheet("color:#E5484D;")
        layout.addWidget(self.error)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("确定")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.edit.returnPressed.connect(self.accept)

    def password(self) -> str:
        return self.edit.text()


@dataclass
class SaveRequest:
    path: str
    options: pdfcore.SaveOptions


class SaveDialog(FitDialog):
    """保存/导出：目标路径 + 打开密钥 + 编辑密钥（都是明文两行）。"""

    def __init__(self, default_path: str, page_count: int, parent=None, *,
                 owner_default: str = "", signed: bool = False) -> None:
        super().__init__(parent)
        self._signed = bool(signed)
        self._owner_default = str(owner_default or "")
        self.setWindowTitle("保存 PDF")
        self.setMinimumWidth(560)
        self._options = pdfcore.SaveOptions()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)

        title = QLabel(f"另存为新的 PDF（{page_count} 页）")
        title.setObjectName("title")
        layout.addWidget(title)

        row = QHBoxLayout()
        self.path_edit = QLineEdit(native_path(default_path))
        browse = QPushButton("浏览…")
        browse.clicked.connect(self._browse)
        row.addWidget(self.path_edit, 1)
        row.addWidget(browse)
        layout.addLayout(row)

        group = QGroupBox("加密（留空 = 不加密）")
        form = QFormLayout(group)
        form.setLabelAlignment(Qt.AlignLeft)
        form.setSpacing(9)

        self.user_edit = QLineEdit()
        self.user_edit.setPlaceholderText("打开文件时需要输入的密钥，留空则直接打开")
        self.user_edit.setEchoMode(QLineEdit.Normal)
        form.addRow("打开密钥", self.user_edit)

        self.owner_edit = QLineEdit()
        self.owner_edit.setPlaceholderText("用于限制权限（编辑/复制/打印），留空则自动生成随机密钥")
        self.owner_edit.setEchoMode(QLineEdit.Normal)
        if self._owner_default:
            self.owner_edit.setText(self._owner_default)
        if self._signed:
            group.setTitle("加密（已置入签名：保存时自动加上编辑密钥）")
            self.owner_edit.setPlaceholderText("已置入签名会自动补上编辑密钥（可在此修改）")
        form.addRow("编辑密钥", self.owner_edit)
        layout.addWidget(group)

        perms = QHBoxLayout()
        self.forbid_modify = QCheckBox("禁止修改")
        self.forbid_copy = QCheckBox("禁止复制")
        self.forbid_print = QCheckBox("禁止打印")
        self.forbid_modify.setChecked(True)
        for box in (self.forbid_modify, self.forbid_copy, self.forbid_print):
            perms.addWidget(box)
        perms.addStretch(1)
        layout.addLayout(perms)

        hint = QLabel("提示：只填一个密钥时，程序会自动补一个随机编辑密钥，"
                      "这样权限限制才真正生效（否则 PDF 规范会忽略权限位）。")
        if self._signed:
            hint.setText("提示：这份文件已置入签名，保存时会自动加上编辑密钥（AES-256）并随 PDF 一并保存；"
                         "编辑密钥可在此修改，留空会自动补回。")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("保存")
        buttons.button(QDialogButtonBox.Save).setObjectName("primary")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _browse(self) -> None:
        # QFileDialog 在 Windows 上返回的是 / 分隔，落到输入框里一律换回 \。
        path, _ = QFileDialog.getSaveFileName(self, "保存 PDF",
                                              native_path(self.path_edit.text()),
                                              "PDF 文件 (*.pdf)")
        if path:
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
            self.path_edit.setText(native_path(path))

    def request(self) -> SaveRequest:
        options = pdfcore.SaveOptions(
            user_pw=self.user_edit.text().strip(),
            owner_pw=self.owner_edit.text().strip(),
            forbid_modify=self.forbid_modify.isChecked(),
            forbid_copy=self.forbid_copy.isChecked(),
            forbid_print=self.forbid_print.isChecked(),
        )
        # 手输的路径也统一成原生分隔符（Windows 下不允许 / 出现在显示与保存里）
        return SaveRequest(native_path(self.path_edit.text().strip()), options)

    def accept(self) -> None:  # noqa: D102
        if not self.path_edit.text().strip():
            self.path_edit.setFocus()
            return
        super().accept()


def signature_preview_pixmap(path: str, width: int, height: int) -> QPixmap:
    """把透明 PNG 画在浅色棋盘格上，缩略图能看清签名本身并看出透明背景。"""
    canvas = QPixmap(width, height)
    canvas.fill(QColor("#FFFFFF"))
    painter = QPainter(canvas)
    tile = 8
    light = QColor("#E9ECF0")
    for row in range(0, height, tile):
        for col in range(0, width, tile):
            if ((row // tile) + (col // tile)) % 2 == 0:
                painter.fillRect(col, row, tile, tile, light)
    pixmap = QPixmap(path)
    if not pixmap.isNull():
        scaled = pixmap.scaled(max(1, width - 10), max(1, height - 10),
                               Qt.KeepAspectRatio, Qt.SmoothTransformation)
        painter.drawPixmap((width - scaled.width()) // 2,
                           (height - scaled.height()) // 2, scaled)
    painter.end()
    return canvas


class SignatureDialog(FitDialog):
    """设置签名：管理 <程序目录>/signature 下的多张签名 PNG，下拉框带缩略图展示。"""

    def __init__(self, parent=None, signature_dir: str | None = None) -> None:
        super().__init__(parent)
        self._dir = os.path.abspath(signature_dir or paths.signature_dir())
        self._paths: list[str] = []
        self.setWindowTitle("设置签名")
        self.setMinimumWidth(640)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)

        title = QLabel("签名图片")
        title.setObjectName("title")
        layout.addWidget(title)

        hint = QLabel("签名图片保存在程序目录下的 signature 文件夹。可添加多张带透明通道的 PNG；"
                      "浏览 PDF 时右键菜单最下方「签名」：只有一张时直接置入，"
                      "有多张时在「签名」下级菜单按 PNG 文件名选择。")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.combo = QComboBox()
        self.combo.setIconSize(QSize(112, 40))
        self.combo.setMinimumHeight(54)
        self.combo.setMaxVisibleItems(10)
        self.combo.currentIndexChanged.connect(self._on_current_changed)
        row.addWidget(self.combo, 1)
        self.btn_add = QPushButton("添加签名...")
        self.btn_add.clicked.connect(self.browse_and_add)
        row.addWidget(self.btn_add)
        self.btn_remove = QPushButton("移除")
        self.btn_remove.clicked.connect(self.remove_selected)
        row.addWidget(self.btn_remove)
        layout.addLayout(row)

        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumHeight(110)
        self.preview.setStyleSheet("border:1px solid #3A3F47; border-radius:4px; padding:4px;")
        layout.addWidget(self.preview)

        self.count_label = QLabel("")
        self.count_label.setObjectName("hint")
        self.count_label.setWordWrap(True)
        layout.addWidget(self.count_label)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok)
        buttons.button(QDialogButtonBox.Ok).setText("确定")
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

        self._refresh()

    # ------------------------------------------------------------------ #
    def signature_paths(self) -> list[str]:
        return list(self._paths)

    def current_path(self) -> str:
        index = self.combo.currentIndex()
        if 0 <= index < len(self._paths):
            return self._paths[index]
        return ""

    def _refresh(self, select_path: str | None = None) -> None:
        self._paths = list_signature_files(self._dir)
        self.combo.blockSignals(True)
        self.combo.clear()
        for path in self._paths:
            icon = QIcon(signature_preview_pixmap(path, 112, 40))
            self.combo.addItem(icon, signature_display_name(path), path)
            self.combo.setItemData(self.combo.count() - 1, path, Qt.ToolTipRole)
        if not self._paths:
            self.combo.setCurrentIndex(-1)
            self.combo.setPlaceholderText("还没有签名：点「添加签名...」选择带透明通道的 PNG")
            self.combo.setEnabled(False)
        else:
            self.combo.setEnabled(True)
            index = 0
            if select_path:
                wanted = os.path.normcase(os.path.abspath(select_path))
                for i, path in enumerate(self._paths):
                    if os.path.normcase(os.path.abspath(path)) == wanted:
                        index = i
                        break
            self.combo.setCurrentIndex(index)
        self.combo.blockSignals(False)
        self._on_current_changed(self.combo.currentIndex())

    def _on_current_changed(self, _index: int) -> None:
        path = self.current_path()
        has = bool(path)
        self.btn_remove.setEnabled(has)
        if has:
            self.preview.setPixmap(signature_preview_pixmap(path, 280, 110))
            self.count_label.setText(
                f"共 {len(self._paths)} 张签名 · 保存在 {self._dir}")
        else:
            self.preview.setText("暂无签名")
            self.count_label.setText(f"暂无签名 · 保存在 {self._dir}")

    def import_path(self, src: str) -> bool:
        """校验并把 src 保存进签名目录，成功后刷新下拉框并选中新加的那张。"""
        saved, error = import_signature_png(src, self._dir)
        if error:
            QMessageBox.warning(self, "签名图片不可用", error)
            return False
        self._refresh(select_path=saved)
        return True

    def browse_and_add(self) -> None:
        start = os.path.dirname(self.current_path()) if self.current_path() else self._dir
        path, _ = QFileDialog.getOpenFileName(
            self, "添加签名图片（带透明通道的 PNG）", native_path(start), "PNG 图片 (*.png)")
        if not path:
            return
        self.import_path(native_path(path))

    def remove_selected(self) -> None:
        path = self.current_path()
        if not path:
            return
        name = os.path.basename(path)
        answer = QMessageBox.question(
            self, "移除签名",
            f"确定从签名目录移除「{name}」吗？\n只会删除 signature 文件夹里的这张图片，不影响原始文件。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        ok, error = delete_signature_file(path, self._dir)
        if not ok:
            QMessageBox.warning(self, "移除签名失败", error)
            return
        self._refresh()


class NupDialog(FitDialog):
    """拼版（N-up）：选模板 → 参数自动回填 → 可直接改了保存回模板或另存新模板。"""

    def __init__(self, templates: list[NupTemplate], selected: int, total: int,
                 parent=None, templates_path_override: str | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("拼版（多页合并到一页）")
        self.setMinimumWidth(660)
        self._templates = [t.sanitized() for t in templates] or default_templates()
        self._selected = selected
        self._total = total
        self._path = templates_path_override or templates_path()
        self._loading = False

        # 内容放进可滚动区域、底部按钮固定：高 DPI 缩放（如 150%/200%）下屏幕逻辑高度
# 变小时窗口自动收进屏幕，参数区可上下滚动，确定/取消始终可见。
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea(self)
        scroll.setObjectName("dialogScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(20, 18, 20, 10)
        layout.setSpacing(11)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        title = QLabel("把多页缩小后排到一张纸上")
        title.setObjectName("title")
        layout.addWidget(title)

        # ---- 模板选择 + 模板操作 ----
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(QLabel("模板"))
        self.combo = QComboBox()
        self.combo.setMinimumWidth(240)
        self.combo.currentIndexChanged.connect(self._on_template_changed)
        top.addWidget(self.combo, 1)
        self.btn_save = QPushButton("保存到模板")
        self.btn_save.setToolTip("把下面改过的参数写回当前选中的模板")
        self.btn_save.clicked.connect(self._save_current)
        top.addWidget(self.btn_save)
        self.btn_save_as = QPushButton("另存为新模板…")
        self.btn_save_as.setToolTip("用当前参数新建一个模板，默认名字是“未命名”")
        self.btn_save_as.clicked.connect(self._save_as_new)
        top.addWidget(self.btn_save_as)
        layout.addLayout(top)

        # ---- 参数区（两列，选中模板时自动回填）----
        params = QGroupBox("模板参数")
        cols = QHBoxLayout(params)
        cols.setSpacing(18)
        left = QFormLayout()
        left.setSpacing(7)
        right = QFormLayout()
        right.setSpacing(7)

        self.edit_name = QLineEdit()
        self.edit_name.setPlaceholderText("模板名字")
        self.edit_name.setMaximumWidth(230)
        self.edit_name.textChanged.connect(self._refresh)
        left.addRow("名称", self.edit_name)

        self.cmb_paper = QComboBox()
        for name in list(PAPER_SIZES) + ["Custom"]:
            self.cmb_paper.addItem(name)
        self.cmb_paper.currentTextChanged.connect(self._refresh)
        left.addRow("纸张", self.cmb_paper)

        self.cmb_orientation = QComboBox()
        self.cmb_orientation.addItem("横向", "landscape")
        self.cmb_orientation.addItem("纵向", "portrait")
        self.cmb_orientation.currentIndexChanged.connect(self._refresh)
        left.addRow("方向", self.cmb_orientation)

        self.spin_margin = QDoubleSpinBox()
        self.spin_margin.setRange(0.0, 60.0)
        self.spin_margin.setSingleStep(1.0)
        self.spin_margin.setDecimals(1)
        self.spin_margin.setSuffix(" mm")
        self.spin_margin.setFixedWidth(140)
        self.spin_margin.valueChanged.connect(self._refresh)
        left.addRow("外边距", self.spin_margin)

        custom_row = QHBoxLayout()
        custom_row.setSpacing(6)
        self.spin_w = QDoubleSpinBox()
        self.spin_w.setRange(20.0, 2000.0)
        self.spin_w.setDecimals(1)
        self.spin_w.setSuffix(" mm")
        self.spin_w.setFixedWidth(120)
        self.spin_w.valueChanged.connect(self._refresh)
        self.spin_h = QDoubleSpinBox()
        self.spin_h.setRange(20.0, 2000.0)
        self.spin_h.setDecimals(1)
        self.spin_h.setSuffix(" mm")
        self.spin_h.setFixedWidth(120)
        self.spin_h.valueChanged.connect(self._refresh)
        custom_row.addWidget(self.spin_w)
        custom_row.addWidget(QLabel("×"))
        custom_row.addWidget(self.spin_h)
        custom_row.addStretch(1)
        self.custom_row_widgets = [self.spin_w, self.spin_h]
        left.addRow("自定义尺寸", custom_row)
        self._left_form = left
        self._custom_row_index = left.rowCount() - 1

        self.spin_cols = QSpinBox()
        self.spin_cols.setRange(1, 12)
        self.spin_cols.setFixedWidth(80)
        self.spin_cols.valueChanged.connect(self._refresh)
        right.addRow("列数", self.spin_cols)

        self.spin_rows = QSpinBox()
        self.spin_rows.setRange(1, 12)
        self.spin_rows.setFixedWidth(80)
        self.spin_rows.valueChanged.connect(self._refresh)
        right.addRow("行数", self.spin_rows)

        gap_row = QHBoxLayout()
        gap_row.setSpacing(6)
        self.spin_gap_x = QDoubleSpinBox()
        self.spin_gap_x.setRange(0.0, 60.0)
        self.spin_gap_x.setSingleStep(1.0)
        self.spin_gap_x.setDecimals(1)
        self.spin_gap_x.setSuffix(" mm")
        self.spin_gap_x.setFixedWidth(100)
        self.spin_gap_x.valueChanged.connect(self._refresh)
        self.spin_gap_y = QDoubleSpinBox()
        self.spin_gap_y.setRange(0.0, 60.0)
        self.spin_gap_y.setSingleStep(1.0)
        self.spin_gap_y.setDecimals(1)
        self.spin_gap_y.setSuffix(" mm")
        self.spin_gap_y.setFixedWidth(100)
        self.spin_gap_y.valueChanged.connect(self._refresh)
        gap_row.addWidget(QLabel("横"))
        gap_row.addWidget(self.spin_gap_x)
        gap_row.addWidget(QLabel("纵"))
        gap_row.addWidget(self.spin_gap_y)
        right.addRow("格子间距", gap_row)

        self.cmb_order = QComboBox()
        for key, text in ORDER_LABELS.items():
            self.cmb_order.addItem(text, key)
        self.cmb_order.currentIndexChanged.connect(self._refresh)
        right.addRow("填充顺序", self.cmb_order)

        cols.addLayout(left, 1)
        cols.addLayout(right, 1)
        layout.addWidget(params)

        flags = QHBoxLayout()
        self.chk_rotate = QCheckBox("自动旋转以填满格子")
        self.chk_rotate.toggled.connect(self._refresh)
        self.chk_border = QCheckBox("画格子边框")
        self.chk_border.toggled.connect(self._refresh)
        flags.addWidget(self.chk_rotate)
        flags.addWidget(self.chk_border)
        flags.addStretch(1)
        btn_revert = QPushButton("还原")
        btn_revert.setToolTip("放弃改动，回到所选模板保存时的参数")
        btn_revert.clicked.connect(self._revert)
        flags.addWidget(btn_revert)
        btn_json = QPushButton("打开模板文件…")
        btn_json.setToolTip("用记事本打开 config/templates.json")
        btn_json.clicked.connect(self._open_templates)
        flags.addWidget(btn_json)
        layout.addLayout(flags)

        self.summary = QLabel("")
        self.summary.setObjectName("hint")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.status = QLabel("")
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        # ---- 拼哪些页 / 结果怎么放 ----
        scope_row = QHBoxLayout()
        scope = QGroupBox("拼哪些页")
        scope_layout = QVBoxLayout(scope)
        self.radio_selected = QRadioButton(f"选中的 {selected} 页")
        self.radio_all = QRadioButton(f"全部 {total} 页")
        if selected <= 0:
            self.radio_selected.setEnabled(False)
            self.radio_all.setChecked(True)
        else:
            self.radio_selected.setChecked(True)
        self.radio_selected.toggled.connect(self._refresh)
        scope_layout.addWidget(self.radio_selected)
        scope_layout.addWidget(self.radio_all)
        scope_row.addWidget(scope, 1)

        output = QGroupBox("结果怎么放")
        out_layout = QVBoxLayout(output)
        self.radio_replace = QRadioButton("在当前位置替换原页（推荐）")
        self.radio_file = QRadioButton("单独另存为新 PDF 文件")
        self.radio_replace.setChecked(True)
        self.radio_replace.toggled.connect(self._refresh)
        out_layout.addWidget(self.radio_replace)
        out_layout.addWidget(self.radio_file)
        scope_row.addWidget(output, 1)
        layout.addLayout(scope_row)

        self.result_label = QLabel("")
        self.result_label.setObjectName("hint")
        layout.addWidget(self.result_label)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("开始拼版")
        buttons.button(QDialogButtonBox.Ok).setObjectName("primary")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        footer = QWidget()
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(20, 6, 20, 16)
        footer_layout.addWidget(buttons)
        outer.addWidget(footer, 0)

        self._reload_combo()
        self._refresh()
        self._preferred_height = body.sizeHint().height() + footer.sizeHint().height() + 6

    # ---- 模板列表 ----
    def _reload_combo(self, select_id: str | None = None) -> None:
        self._loading = True
        self.combo.clear()
        for tpl in self._templates:
            self.combo.addItem(tpl.label(), tpl.id)
        index = 0
        if select_id:
            for i, tpl in enumerate(self._templates):
                if tpl.id == select_id:
                    index = i
                    break
        self.combo.setCurrentIndex(index)
        self._loading = False
        self._fill_form(self._templates[index])

    def _current_index(self) -> int:
        return max(0, min(len(self._templates) - 1, self.combo.currentIndex()))

    def _on_template_changed(self, _index: int) -> None:
        if self._loading:
            return
        self._fill_form(self._templates[self._current_index()])
        self.status.setText("")

    def _fill_form(self, tpl: NupTemplate) -> None:
        """选中模板 → 参数全部回填。"""
        self._loading = True
        self.edit_name.setText(tpl.name)
        paper = "Custom" if str(tpl.paper).lower() == "custom" else tpl.paper
        self.cmb_paper.setCurrentText(paper)
        self.cmb_orientation.setCurrentIndex(0 if tpl.orientation == "landscape" else 1)
        self.spin_cols.setValue(int(tpl.cols))
        self.spin_rows.setValue(int(tpl.rows))
        self.spin_margin.setValue(float(tpl.margin_mm))
        self.spin_gap_x.setValue(float(tpl.gap_x_mm))
        self.spin_gap_y.setValue(float(tpl.gap_y_mm))
        self.spin_w.setValue(float(tpl.width_mm))
        self.spin_h.setValue(float(tpl.height_mm))
        order_index = max(0, self.cmb_order.findData(tpl.order))
        self.cmb_order.setCurrentIndex(order_index)
        self.chk_rotate.setChecked(bool(tpl.auto_rotate))
        self.chk_border.setChecked(bool(tpl.draw_border))
        self._loading = False
        self._refresh()

    def edited_template(self) -> NupTemplate:
        """把界面上的参数读成一个模板对象（id 用当前选中模板的 id）。"""
        base = self._templates[self._current_index()]
        paper = self.cmb_paper.currentText()
        tpl = NupTemplate(
            id=base.id,
            name=self.edit_name.text().strip() or base.name or UNNAMED,
            paper=paper,
            orientation=self.cmb_orientation.currentData(),
            cols=self.spin_cols.value(),
            rows=self.spin_rows.value(),
            margin_mm=self.spin_margin.value(),
            gap_x_mm=self.spin_gap_x.value(),
            gap_y_mm=self.spin_gap_y.value(),
            fit=base.fit,
            order=self.cmb_order.currentData() or "row_major",
            draw_border=self.chk_border.isChecked(),
            auto_rotate=self.chk_rotate.isChecked(),
            width_mm=self.spin_w.value(),
            height_mm=self.spin_h.value(),
        )
        return tpl.sanitized()

    # 兼容旧调用
    def template(self) -> NupTemplate:
        return self.edited_template()

    def _is_modified(self) -> bool:
        return self.edited_template() != self._templates[self._current_index()].sanitized()

    # ---- 保存 ----
    def _persist(self) -> bool:
        ok = save_templates(self._templates, self._path)
        if not ok:
            self.status.setText("保存失败：无法写入模板文件")
        return ok

    def _save_current(self) -> None:
        index = self._current_index()
        tpl = self.edited_template()
        # 改了名字要保证不重名
        tpl.name = unique_name(tpl.name, self._templates, skip_id=tpl.id)
        self._templates[index] = tpl
        if not self._persist():
            return
        self._reload_combo(select_id=tpl.id)
        self.status.setText(f"已保存到模板「{tpl.name}」")

    def _ask_new_name(self, suggested: str) -> tuple[str, bool]:
        """问新模板名字（单独拎出来，方便自检脚本替换掉弹窗）。"""
        return QInputDialog.getText(self, "另存为新模板", "新模板的名字：",
                                    QLineEdit.Normal, suggested)

    def _save_as_new(self) -> None:
        name, ok = self._ask_new_name(UNNAMED)
        if not ok:
            return
        base = self.edited_template()
        base.name = unique_name(name, self._templates)
        base.id = unique_id(base.name, self._templates)
        self._templates.append(base)
        if not self._persist():
            self._templates.pop()
            return
        self._reload_combo(select_id=base.id)
        self.status.setText(f"已另存为新模板「{base.name}」")

    def _revert(self) -> None:
        self._fill_form(self._templates[self._current_index()])
        self.status.setText("已还原为模板保存时的参数")

    # ---- 状态 ----
    def use_selected(self) -> bool:
        return self.radio_selected.isChecked() and self.radio_selected.isEnabled()

    def replace_in_place(self) -> bool:
        return self.radio_replace.isChecked()

    def auto_rotate(self) -> bool:
        return self.chk_rotate.isChecked()

    def _refresh(self) -> None:
        if self._loading:
            return
        tpl = self.edited_template()
        self.summary.setText(tpl.summary())
        is_custom = str(tpl.paper).lower() == "custom"
        for widget in self.custom_row_widgets:
            widget.setEnabled(is_custom)
        self._left_form.setRowVisible(self._custom_row_index, is_custom)
        count = self._selected if self.use_selected() else self._total
        capacity = tpl.capacity
        sheets = (count + capacity - 1) // capacity if count else 0
        modified = "" if not self._is_modified() else "　·　参数已改动（可保存到模板）"
        self.result_label.setText(
            f"{count} 页 → 每张 {capacity} 页 → 共 {sheets} 张拼版页"
            + ("" if self.replace_in_place() else "（另存为新文件）") + modified)
        self.btn_save.setEnabled(self._is_modified())

    def _open_templates(self) -> None:
        try:
            if not os.path.isfile(self._path):
                save_templates(self._templates, self._path)
            if sys.platform.startswith("win"):
                os.startfile(self._path)  # noqa: S606
            else:
                subprocess.Popen(["xdg-open", self._path])  # noqa: S603,S607
        except OSError:
            pass


class SplitDialog(FitDialog):
    """拆分页面（拼版的反向）：把一页按模板的行列切成多张，可选重合度。

    模板与拼版模板同构（行列 / 外边距 / 间距），另加重合度；存在 config/split_templates.json。
    选中模板 → 参数自动回填；改完可「保存到模板」或「另存为新模板」（默认名"未命名"）。
    """

    def __init__(self, templates_list: list[SplitTemplate], sizes_selected: list[tuple[float, float]],
                 sizes_all: list[tuple[float, float]], parent=None,
                 templates_path_override: str | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("拆分页面（把一页按行列切成多张）")
        self.setMinimumWidth(620)
        self._templates = [t.sanitized() for t in templates_list] or default_split_templates()
        self._sizes_selected = list(sizes_selected)
        self._sizes_all = list(sizes_all)
        self._path = templates_path_override or split_templates_path()
        self._loading = False

        # 与拼版对话框一致：内容可滚动、按钮固定，缩放后窗口不超过屏幕可用高度。
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea(self)
        scroll.setObjectName("dialogScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(20, 18, 20, 10)
        layout.setSpacing(11)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        title = QLabel("把一页按行列切成多张页面（拼版的反向）")
        title.setObjectName("title")
        layout.addWidget(title)

        # ---- 模板选择 + 模板操作 ----
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(QLabel("模板"))
        self.combo = QComboBox()
        self.combo.setMinimumWidth(220)
        self.combo.currentIndexChanged.connect(self._on_template_changed)
        top.addWidget(self.combo, 1)
        self.btn_save = QPushButton("保存到模板")
        self.btn_save.setToolTip("把下面改过的参数写回当前选中的模板")
        self.btn_save.clicked.connect(self._save_current)
        top.addWidget(self.btn_save)
        self.btn_save_as = QPushButton("另存为新模板…")
        self.btn_save_as.setToolTip("用当前参数新建一个模板，默认名字是“未命名”")
        self.btn_save_as.clicked.connect(self._save_as_new)
        top.addWidget(self.btn_save_as)
        layout.addLayout(top)

        # ---- 参数区 ----
        params = QGroupBox("模板参数")
        grid = QGridLayout(params)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        grid.setContentsMargins(12, 10, 12, 10)

        self.edit_name = QLineEdit()
        self.edit_name.setPlaceholderText("模板名字")
        self.edit_name.setMaximumWidth(260)
        self.edit_name.textChanged.connect(self._refresh)
        grid.addWidget(QLabel("名称"), 0, 0)
        grid.addWidget(self.edit_name, 0, 1, 1, 2)

        self.spin_cols = QSpinBox()
        self.spin_cols.setRange(1, 12)
        self.spin_cols.setFixedWidth(80)
        self.spin_cols.valueChanged.connect(self._refresh)
        grid.addWidget(QLabel("列数"), 1, 0)
        grid.addWidget(self.spin_cols, 1, 1)

        self.spin_rows = QSpinBox()
        self.spin_rows.setRange(1, 12)
        self.spin_rows.setFixedWidth(80)
        self.spin_rows.valueChanged.connect(self._refresh)
        grid.addWidget(QLabel("行数"), 1, 2)
        grid.addWidget(self.spin_rows, 1, 3)

        self.spin_margin = QDoubleSpinBox()
        self.spin_margin.setRange(0.0, 60.0)
        self.spin_margin.setSingleStep(1.0)
        self.spin_margin.setDecimals(1)
        self.spin_margin.setSuffix(" mm")
        self.spin_margin.setFixedWidth(130)
        self.spin_margin.setToolTip("先去掉页面四周这么宽的外边距，再开始分格（拼版时的外边距）")
        self.spin_margin.valueChanged.connect(self._refresh)
        grid.addWidget(QLabel("外边距"), 1, 4)
        grid.addWidget(self.spin_margin, 1, 5)

        self.spin_gap_x = QDoubleSpinBox()
        self.spin_gap_x.setRange(0.0, 60.0)
        self.spin_gap_x.setSingleStep(1.0)
        self.spin_gap_x.setDecimals(1)
        self.spin_gap_x.setSuffix(" mm")
        self.spin_gap_x.setFixedWidth(100)
        self.spin_gap_x.setToolTip("相邻格子之间的缝（拼版时的格子间距），切的时候跳过这条缝")
        self.spin_gap_x.valueChanged.connect(self._refresh)
        self.spin_gap_y = QDoubleSpinBox()
        self.spin_gap_y.setRange(0.0, 60.0)
        self.spin_gap_y.setSingleStep(1.0)
        self.spin_gap_y.setDecimals(1)
        self.spin_gap_y.setSuffix(" mm")
        self.spin_gap_y.setFixedWidth(100)
        self.spin_gap_y.setToolTip("相邻格子之间的缝（拼版时的格子间距），切的时候跳过这条缝")
        self.spin_gap_y.valueChanged.connect(self._refresh)
        grid.addWidget(QLabel("格子间距"), 2, 0)
        grid.addWidget(QLabel("横"), 2, 1)
        grid.addWidget(self.spin_gap_x, 2, 2)
        grid.addWidget(QLabel("纵"), 2, 3)
        grid.addWidget(self.spin_gap_y, 2, 4)

        self.spin_ov_x = QDoubleSpinBox()
        self.spin_ov_x.setRange(0.0, 60.0)
        self.spin_ov_x.setSingleStep(1.0)
        self.spin_ov_x.setDecimals(1)
        self.spin_ov_x.setSuffix(" mm")
        self.spin_ov_x.setFixedWidth(100)
        self.spin_ov_x.setToolTip("相邻两张之间多包含的重叠宽度（0 = 不重叠）；拼起来对齐用")
        self.spin_ov_x.valueChanged.connect(self._refresh)
        self.spin_ov_y = QDoubleSpinBox()
        self.spin_ov_y.setRange(0.0, 60.0)
        self.spin_ov_y.setSingleStep(1.0)
        self.spin_ov_y.setDecimals(1)
        self.spin_ov_y.setSuffix(" mm")
        self.spin_ov_y.setFixedWidth(100)
        self.spin_ov_y.setToolTip("相邻两张之间多包含的重叠宽度（0 = 不重叠）；拼起来对齐用")
        self.spin_ov_y.valueChanged.connect(self._refresh)
        grid.addWidget(QLabel("重合度"), 3, 0)
        grid.addWidget(QLabel("横"), 3, 1)
        grid.addWidget(self.spin_ov_x, 3, 2)
        grid.addWidget(QLabel("纵"), 3, 3)
        grid.addWidget(self.spin_ov_y, 3, 4)
        grid.setColumnStretch(6, 1)
        layout.addWidget(params)

        flags = QHBoxLayout()
        hint = QLabel("重合度 = 相邻两张实际重叠的宽度；0 即刚好切成 cols×rows 等份")
        hint.setObjectName("hint")
        flags.addWidget(hint)
        flags.addStretch(1)
        btn_revert = QPushButton("还原")
        btn_revert.setToolTip("放弃改动，回到所选模板保存时的参数")
        btn_revert.clicked.connect(self._revert)
        flags.addWidget(btn_revert)
        btn_json = QPushButton("打开模板文件…")
        btn_json.setToolTip("用记事本打开 config/split_templates.json")
        btn_json.clicked.connect(self._open_templates)
        flags.addWidget(btn_json)
        layout.addLayout(flags)

        self.summary = QLabel("")
        self.summary.setObjectName("hint")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.status = QLabel("")
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        # ---- 拆哪些页 / 结果怎么放 ----
        scope_row = QHBoxLayout()
        scope = QGroupBox("拆哪些页")
        scope_layout = QVBoxLayout(scope)
        selected = len(self._sizes_selected)
        total = len(self._sizes_all)
        self.radio_selected = QRadioButton(f"选中的 {selected} 页")
        self.radio_all = QRadioButton(f"全部 {total} 页")
        if selected <= 0:
            self.radio_selected.setEnabled(False)
            self.radio_all.setChecked(True)
        else:
            self.radio_selected.setChecked(True)
        self.radio_selected.toggled.connect(self._refresh)
        scope_layout.addWidget(self.radio_selected)
        scope_layout.addWidget(self.radio_all)
        scope_row.addWidget(scope, 1)

        output = QGroupBox("结果怎么放")
        out_layout = QVBoxLayout(output)
        self.radio_replace = QRadioButton("在当前位置替换原页（推荐）")
        self.radio_file = QRadioButton("单独另存为新 PDF 文件")
        self.radio_replace.setChecked(True)
        self.radio_replace.toggled.connect(self._refresh)
        out_layout.addWidget(self.radio_replace)
        out_layout.addWidget(self.radio_file)
        scope_row.addWidget(output, 1)
        layout.addLayout(scope_row)

        self.result_label = QLabel("")
        self.result_label.setObjectName("hint")
        self.result_label.setWordWrap(True)
        layout.addWidget(self.result_label)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.btn_ok = self.buttons.button(QDialogButtonBox.Ok)
        self.btn_ok.setText("开始拆分")
        self.btn_ok.setObjectName("primary")
        self.buttons.button(QDialogButtonBox.Cancel).setText("取消")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        footer = QWidget()
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(20, 6, 20, 16)
        footer_layout.addWidget(self.buttons)
        outer.addWidget(footer, 0)

        self._reload_combo()
        self._refresh()
        self._preferred_height = body.sizeHint().height() + footer.sizeHint().height() + 6

    # ---- 模板列表 ----
    def _reload_combo(self, select_id: str | None = None) -> None:
        self._loading = True
        self.combo.clear()
        for tpl in self._templates:
            self.combo.addItem(tpl.label(), tpl.id)
        index = 0
        if select_id:
            for i, tpl in enumerate(self._templates):
                if tpl.id == select_id:
                    index = i
                    break
        self.combo.setCurrentIndex(index)
        self._loading = False
        self._fill_form(self._templates[index])

    def _current_index(self) -> int:
        return max(0, min(len(self._templates) - 1, self.combo.currentIndex()))

    def _on_template_changed(self, _index: int) -> None:
        if self._loading:
            return
        self._fill_form(self._templates[self._current_index()])
        self.status.setText("")

    def _fill_form(self, tpl: SplitTemplate) -> None:
        """选中模板 → 参数全部回填。"""
        self._loading = True
        self.edit_name.setText(tpl.name)
        self.spin_cols.setValue(int(tpl.cols))
        self.spin_rows.setValue(int(tpl.rows))
        self.spin_margin.setValue(float(tpl.margin_mm))
        self.spin_gap_x.setValue(float(tpl.gap_x_mm))
        self.spin_gap_y.setValue(float(tpl.gap_y_mm))
        self.spin_ov_x.setValue(float(tpl.overlap_x_mm))
        self.spin_ov_y.setValue(float(tpl.overlap_y_mm))
        self._loading = False
        self._refresh()

    def edited_template(self) -> SplitTemplate:
        """把界面上的参数读成一个拆分模板对象（id 用当前选中模板的 id）。"""
        base = self._templates[self._current_index()]
        tpl = SplitTemplate(
            id=base.id,
            name=self.edit_name.text().strip() or base.name or UNNAMED,
            cols=self.spin_cols.value(),
            rows=self.spin_rows.value(),
            margin_mm=self.spin_margin.value(),
            gap_x_mm=self.spin_gap_x.value(),
            gap_y_mm=self.spin_gap_y.value(),
            overlap_x_mm=self.spin_ov_x.value(),
            overlap_y_mm=self.spin_ov_y.value(),
        )
        return tpl.sanitized()

    def template(self) -> SplitTemplate:
        return self.edited_template()

    def _is_modified(self) -> bool:
        return self.edited_template() != self._templates[self._current_index()].sanitized()

    # ---- 保存 ----
    def _persist(self) -> bool:
        ok = save_split_templates(self._templates, self._path)
        if not ok:
            self.status.setText("保存失败：无法写入模板文件")
        return ok

    def _save_current(self) -> None:
        index = self._current_index()
        tpl = self.edited_template()
        tpl.name = unique_name(tpl.name, self._templates, skip_id=tpl.id)
        self._templates[index] = tpl
        if not self._persist():
            return
        self._reload_combo(select_id=tpl.id)
        self.status.setText(f"已保存到模板「{tpl.name}」")

    def _ask_new_name(self, suggested: str) -> tuple[str, bool]:
        """问新模板名字（单独拎出来，方便自检脚本替换掉弹窗）。"""
        return QInputDialog.getText(self, "另存为新模板", "新模板的名字：",
                                    QLineEdit.Normal, suggested)

    def _save_as_new(self) -> None:
        name, ok = self._ask_new_name(UNNAMED)
        if not ok:
            return
        base = self.edited_template()
        base.name = unique_name(name, self._templates)
        base.id = unique_id(base.name, self._templates)
        self._templates.append(base)
        if not self._persist():
            self._templates.pop()
            return
        self._reload_combo(select_id=base.id)
        self.status.setText(f"已另存为新模板「{base.name}」")

    def _revert(self) -> None:
        self._fill_form(self._templates[self._current_index()])
        self.status.setText("已还原为模板保存时的参数")

    # ---- 状态 ----
    def use_selected(self) -> bool:
        return self.radio_selected.isChecked() and self.radio_selected.isEnabled()

    def replace_in_place(self) -> bool:
        return self.radio_replace.isChecked()

    def scope_sizes(self) -> list[tuple[float, float]]:
        return self._sizes_selected if self.use_selected() else self._sizes_all

    def _refresh(self) -> None:
        if self._loading:
            return
        tpl = self.edited_template()
        sizes = self.scope_sizes()
        first = sizes[0] if sizes else None
        self.summary.setText(tpl.summary(first[0] if first else None, first[1] if first else None))

        total_tiles = 0
        bad = 0
        for w, h in sizes:
            tiles = tpl.tile_rects(w, h)
            if tiles:
                total_tiles += len(tiles)
            else:
                bad += 1
        count = len(sizes)
        modified = "" if not self._is_modified() else "　·　参数已改动（可保存到模板）"
        if count and bad == count:
            self.result_label.setText(
                "边距/间距太大，这些页面放不下 " + f"{tpl.cols}×{tpl.rows} 的格子，请调小外边距或间距")
        else:
            text = (f"{count} 页 → 每页 {tpl.cols}×{tpl.rows} = {tpl.capacity} 张 → 共 {total_tiles} 张"
                    + ("" if self.replace_in_place() else "（另存为新文件）") + modified)
            if tpl.overlap_x_mm > 0 or tpl.overlap_y_mm > 0:
                text += f"　·　相邻页重叠 横 {tpl.overlap_x_mm:g}mm / 纵 {tpl.overlap_y_mm:g}mm"
            if bad:
                text += f"；有 {bad} 页放不下会被跳过"
            self.result_label.setText(text)
        self.btn_ok.setEnabled(bool(total_tiles))
        self.btn_save.setEnabled(self._is_modified())

    def _open_templates(self) -> None:
        try:
            if not os.path.isfile(self._path):
                save_split_templates(self._templates, self._path)
            if sys.platform.startswith("win"):
                os.startfile(self._path)  # noqa: S606
            else:
                subprocess.Popen(["xdg-open", self._path])  # noqa: S603,S607
        except OSError:
            pass


class JpegExportDialog(FitDialog):
    """另存为 JPG（V6.6）：导出目录（默认桌面）+ DPI + JPEG 质量。

    目录规则：在所选目录下新建 <原文件名>_导出_YYYYMMDDHHmmss 子目录，JPG 全放进去。
    时间戳在对话框打开时取一次，预览和真正导出用同一个；同一秒重名时自动加 _2、_3。
    """

    def __init__(self, stem: str, page_numbers, total_pages: int,
                 first_page_pt: tuple[float, float], default_dir: str,
                 parent=None, *, dpi: int = JPG_DPI_DEFAULT,
                 quality: int = JPG_QUALITY_DEFAULT) -> None:
        super().__init__(parent)
        self._stem = stem or "PDF"
        self._numbers = [int(n) for n in page_numbers] or [1]
        self._total_pages = max(1, int(total_pages))
        self._pad = max(3, len(str(self._total_pages)))
        self._first_page_pt = (float(first_page_pt[0]), float(first_page_pt[1]))
        self.stamp = datetime.now().strftime("%Y%m%d%H%M%S")
        self.setWindowTitle("另存为 JPG")
        self.setMinimumWidth(600)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)

        title = QLabel(f"另存为 JPG（{len(self._numbers)} 页）")
        title.setObjectName("title")
        layout.addWidget(title)
        if len(self._numbers) < self._total_pages:
            scope_note = QLabel(
                f"已选中 {len(self._numbers)} 页 / 共 {self._total_pages} 页：只导出选中页"
                "（在画布空白处单击取消选中后再另存，可导出全部页）")
            scope_note.setObjectName("hint")
            scope_note.setWordWrap(True)
            layout.addWidget(scope_note)

        group = QGroupBox("导出设置")
        form = QFormLayout(group)
        form.setLabelAlignment(Qt.AlignLeft)
        form.setSpacing(9)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(8)
        self.dir_edit = QLineEdit(native_path(default_dir))
        self.dir_edit.setPlaceholderText("选择导出目录（默认是桌面）")
        self.dir_edit.textChanged.connect(self._refresh_summary)
        browse = QPushButton("浏览…")
        browse.clicked.connect(self._browse)
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(browse)
        form.addRow("导出目录", dir_row)

        dpi_row = QHBoxLayout()
        dpi_row.setSpacing(8)
        self.dpi_combo = QComboBox()
        self.dpi_combo.setEditable(True)
        self.dpi_combo.setInsertPolicy(QComboBox.NoInsert)
        self.dpi_combo.addItems([str(v) for v in JPG_DPI_CHOICES])
        self.dpi_combo.setEditText(str(int(dpi)))
        if self.dpi_combo.lineEdit() is not None:
            self.dpi_combo.lineEdit().setValidator(QIntValidator(JPG_DPI_MIN, JPG_DPI_MAX, self))
        self.dpi_combo.currentTextChanged.connect(self._refresh_summary)
        dpi_row.addWidget(self.dpi_combo)
        dpi_hint = QLabel(f"DPI（{JPG_DPI_MIN}–{JPG_DPI_MAX}，可手动输入；常规 150–300）")
        dpi_hint.setObjectName("hint")
        dpi_row.addWidget(dpi_hint, 1)
        form.addRow("分辨率", dpi_row)

        self.quality_combo = QComboBox()
        for value, label in JPG_QUALITY_CHOICES:
            self.quality_combo.addItem(label, value)
        q_index = self.quality_combo.findData(int(quality))
        if q_index < 0:
            q_index = self.quality_combo.findData(JPG_QUALITY_DEFAULT)
        self.quality_combo.setCurrentIndex(max(0, q_index))
        self.quality_combo.currentIndexChanged.connect(self._refresh_summary)
        form.addRow("JPEG 质量", self.quality_combo)
        layout.addWidget(group)

        self.size_label = QLabel("")
        self.size_label.setObjectName("hint")
        self.size_label.setWordWrap(True)
        layout.addWidget(self.size_label)

        self.warn_label = QLabel("")
        self.warn_label.setObjectName("warn")
        self.warn_label.setWordWrap(True)
        self.warn_label.setVisible(False)
        layout.addWidget(self.warn_label)

        self.target_label = QLabel("")
        self.target_label.setObjectName("hint")
        self.target_label.setWordWrap(True)
        layout.addWidget(self.target_label)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("导出")
        buttons.button(QDialogButtonBox.Ok).setObjectName("primary")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._refresh_summary()

    # ------------------------------------------------------------------ #
    def _browse(self) -> None:
        start = native_path(self.dir_edit.text().strip())
        if not start or not os.path.isdir(start):
            start = native_path(os.path.expanduser("~"))
        chosen = QFileDialog.getExistingDirectory(
            self, "选择导出目录", start, QFileDialog.Option.ShowDirsOnly)
        if chosen:
            self.dir_edit.setText(native_path(chosen))

    def base_dir(self) -> str:
        return native_path(self.dir_edit.text().strip())

    def dpi(self) -> int:
        return int(self.dpi_combo.currentText().strip())

    def quality(self) -> int:
        try:
            return int(self.quality_combo.currentData())
        except (TypeError, ValueError):
            return JPG_QUALITY_DEFAULT

    def folder_name(self) -> str:
        """导出子目录名：<原文件名>_导出_YYYYMMDDHHmmss。"""
        return f"{self._stem}_导出_{self.stamp}"

    def target_dir(self) -> str:
        """最终导出目录：所选目录下的 <原文件名>_导出_时间戳（重名时自动加 _2、_3）。"""
        base = self.base_dir()
        if not base:
            return ""
        return paths.unique_dir_path(base, self.folder_name())

    def _first_jpeg_name(self) -> str:
        return f"{self._stem}_{self._numbers[0]:0{self._pad}d}.jpg"

    def _refresh_summary(self, *_args) -> None:
        dpi_text = self.dpi_combo.currentText().strip()
        dpi = int(dpi_text) if dpi_text.isdigit() else -1
        w_pt, h_pt = self._first_page_pt
        warn = ""
        if not (JPG_DPI_MIN <= dpi <= JPG_DPI_MAX):
            self.size_label.setText(f"请输入 {JPG_DPI_MIN}–{JPG_DPI_MAX} 之间的整数 DPI")
        else:
            zoom = dpi / 72.0
            # 与 MuPDF 栅格化一致向上取整（595.28pt @300dpi → 2481 像素），数字和实际导出对得上
            px_w = max(1, int(math.ceil(w_pt * zoom - 1e-6)))
            px_h = max(1, int(math.ceil(h_pt * zoom - 1e-6)))
            megapixels = px_w * px_h / 1_000_000.0
            self.size_label.setText(
                f"{dpi} DPI：首张页面约 {px_w} × {px_h} 像素（{megapixels:.1f} 百万像素）"
                f" · 质量 {self.quality()}")
            if dpi > 600:
                warn = (f"DPI 超过 600：单页约 {px_w}×{px_h} 像素，JPG 会非常大、导出也更慢；"
                        "一般 150–300 DPI 就够用。")
            elif megapixels > 60:
                warn = (f"注意：单页约 {px_w}×{px_h} 像素（{megapixels:.0f} 百万像素），"
                        "JPG 会比较大。")
        self.warn_label.setText(warn)
        self.warn_label.setVisible(bool(warn))

        target = self.target_dir()
        if target:
            count = len(self._numbers)
            files = (self._first_jpeg_name() if count == 1
                     else f"{self._first_jpeg_name()} 等 {count} 张")
            self.target_label.setText(
                f"将新建目录：{target}\nJPG 文件名：{files}（页码补零 {self._pad} 位）")
        else:
            self.target_label.setText("请选择导出目录")

    def accept(self) -> None:  # noqa: D102
        base = self.base_dir()
        if not base or not os.path.isdir(base):
            QMessageBox.warning(self, "导出目录无效", "请选择一个已存在的导出目录（默认是桌面）。")
            self.dir_edit.setFocus()
            return
        dpi_text = self.dpi_combo.currentText().strip()
        dpi = int(dpi_text) if dpi_text.isdigit() else -1
        if not (JPG_DPI_MIN <= dpi <= JPG_DPI_MAX):
            QMessageBox.warning(self, "DPI 无效",
                                f"请输入 {JPG_DPI_MIN}–{JPG_DPI_MAX} 之间的整数 DPI。")
            edit = self.dpi_combo.lineEdit()
            if edit is not None:
                edit.setFocus()
                edit.selectAll()
            return
        super().accept()


# --------------------------------------------------------------------------- #
# 现代文件夹选择窗口（V7.6）：Windows IFileOpenDialog + FOS_PICKFOLDERS
# --------------------------------------------------------------------------- #
_SIGDN_FILESYSPATH = 0x80058000
_FOS_NOCHANGEDIR = 0x00000008
_FOS_PICKFOLDERS = 0x00000020
_FOS_FORCEFILESYSTEM = 0x00000040
_FOS_PATHMUSTEXIST = 0x00000800
_CLSCTX_INPROC_SERVER = 0x1
_COINIT_APARTMENTTHREADED = 0x2


def _com_method(ptr, index: int, restype, *argtypes):
    """取 COM 接口 vtable 第 index 个方法，返回绑好 this 指针的可调用对象。"""
    import ctypes

    table = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    func = proto(table[index])
    return lambda *args: func(ptr, *args)


def pick_folder_modern(parent, title: str, start_dir: str = "") -> str:
    """现代文件夹选择窗口：Windows 走 IFileOpenDialog + FOS_PICKFOLDERS（COM）。

    不使用传统 FolderBrowserDialog，也不用 Qt 自带的目录对话框。
    返回选中的目录（原生分隔符）；用户取消或失败返回空串。非 Windows 退回 Qt 目录选择。
    """
    if sys.platform != "win32":
        chosen = QFileDialog.getExistingDirectory(parent, title, start_dir,
                                                  QFileDialog.Option.ShowDirsOnly)
        return native_path(chosen) if chosen else ""
    import ctypes
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    def _guid(d1: int, d2: int, d3: int, tail: tuple[int, ...]) -> _GUID:
        g = _GUID()
        g.Data1, g.Data2, g.Data3 = d1, d2, d3
        for i, byte in enumerate(tail):
            g.Data4[i] = byte
        return g

    clsid_file_open = _guid(0xDC1C5A9C, 0xE88A, 0x4DDE,
                            (0xA5, 0xA1, 0x60, 0xF8, 0x2A, 0x20, 0xAE, 0xF7))
    iid_file_open = _guid(0xD57C7288, 0xD4AD, 0x4768,
                          (0xBE, 0x02, 0x9D, 0x96, 0x95, 0x32, 0xD9, 0x60))
    iid_shell_item = _guid(0x43826D1E, 0xE718, 0x42EE,
                           (0xBC, 0x55, 0xA1, 0xE2, 0x61, 0xC3, 0x7B, 0xFE))
    HRESULT = ctypes.c_long

    ole32 = ctypes.WinDLL("ole32")
    shell32 = ctypes.WinDLL("shell32")
    co_init = ole32.CoInitializeEx
    co_init.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    co_init.restype = HRESULT
    co_uninit = ole32.CoUninitialize
    co_uninit.argtypes = []
    co_uninit.restype = None
    co_create = ole32.CoCreateInstance
    co_create.argtypes = [ctypes.POINTER(_GUID), ctypes.c_void_p, wintypes.DWORD,
                          ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
    co_create.restype = HRESULT
    shell_create = shell32.SHCreateItemFromParsingName
    shell_create.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(_GUID),
                             ctypes.POINTER(ctypes.c_void_p)]
    shell_create.restype = HRESULT
    task_free = ole32.CoTaskMemFree
    task_free.argtypes = [ctypes.c_void_p]
    task_free.restype = None

    init_hr = co_init(None, _COINIT_APARTMENTTHREADED)
    need_uninit = init_hr == 0     # S_OK：本次完成初始化，退出时要配对 CoUninitialize
    dialog = ctypes.c_void_p()
    start_item = ctypes.c_void_p()
    result = ""
    try:
        hr = co_create(ctypes.byref(clsid_file_open), None, _CLSCTX_INPROC_SERVER,
                       ctypes.byref(iid_file_open), ctypes.byref(dialog))
        if hr < 0 or not dialog.value:
            return ""
        get_options = _com_method(dialog, 10, HRESULT, ctypes.POINTER(wintypes.DWORD))
        set_options = _com_method(dialog, 9, HRESULT, wintypes.DWORD)
        options = wintypes.DWORD()
        if get_options(ctypes.byref(options)) >= 0:
            set_options(options.value | _FOS_PICKFOLDERS | _FOS_FORCEFILESYSTEM
                        | _FOS_PATHMUSTEXIST | _FOS_NOCHANGEDIR)
        set_title = _com_method(dialog, 17, HRESULT, wintypes.LPCWSTR)
        set_title(title or "选择文件夹")
        set_ok_label = _com_method(dialog, 18, HRESULT, wintypes.LPCWSTR)
        set_ok_label("选择此文件夹")
        if start_dir and os.path.isdir(start_dir):
            if shell_create(start_dir, None, ctypes.byref(iid_shell_item),
                            ctypes.byref(start_item)) >= 0 and start_item.value:
                set_folder = _com_method(dialog, 12, HRESULT, ctypes.c_void_p)
                set_folder(start_item)
        hwnd = 0
        if parent is not None:
            try:
                handle = parent.windowHandle()
                if handle is not None:
                    hwnd = int(handle.winId())
            except Exception:  # noqa: BLE001
                hwnd = 0
        show = _com_method(dialog, 3, HRESULT, ctypes.c_void_p)
        if show(hwnd) < 0:      # 取消（ERROR_CANCELLED）或其他失败
            return ""
        shell_item = ctypes.c_void_p()
        get_result = _com_method(dialog, 20, HRESULT, ctypes.POINTER(ctypes.c_void_p))
        if get_result(ctypes.byref(shell_item)) < 0 or not shell_item.value:
            return ""
        try:
            get_display = _com_method(shell_item, 5, HRESULT, wintypes.DWORD,
                                      ctypes.POINTER(wintypes.LPWSTR))
            name = wintypes.LPWSTR()
            if get_display(_SIGDN_FILESYSPATH, ctypes.byref(name)) >= 0 and name.value:
                result = native_path(name.value)
                task_free(ctypes.cast(name, ctypes.c_void_p))
        finally:
            _com_method(shell_item, 2, wintypes.ULONG)()      # IShellItem::Release
        return result
    finally:
        if start_item.value:
            _com_method(start_item, 2, wintypes.ULONG)()       # IShellItem::Release
        if dialog.value:
            _com_method(dialog, 2, wintypes.ULONG)()           # IFileOpenDialog::Release
        if need_uninit:
            co_uninit()


class ExtractDialog(FitDialog):
    """提取选中页（V7.6）：顶部选模式，下方自动填好提取位置。

    - 单页模式：每页提取为单个文件；默认位置 <桌面>\\<原文件名>-单页提取-YYYYMMddHHmmss（新建目录），
      目录内每页一个 PDF：<原文件名>_001.pdf（页码按当前文档总页数补零，至少 3 位）；
    - 整体模式：选中页提取为一整个文件；默认位置 <桌面>\\<原文件名>-提取-YYYYMMddHHmmss.pdf。
    切换模式时，提取位置自动重置为该模式的桌面默认路径。时间戳在对话框打开时取一次。
    """

    MODE_SINGLE = "single"
    MODE_WHOLE = "whole"

    def __init__(self, stem: str, page_numbers, total_pages: int, default_dir: str,
                 parent=None) -> None:
        super().__init__(parent)
        self._stem = stem or "PDF"
        self._numbers = [int(n) for n in page_numbers] or [1]
        self._total_pages = max(1, int(total_pages))
        self._pad = max(3, len(str(self._total_pages)))
        desktop = native_path(default_dir) if default_dir else ""
        self._desktop = desktop or native_path(os.path.expanduser("~"))
        self.stamp = datetime.now().strftime("%Y%m%d%H%M%S")
        self.setWindowTitle("提取选中页")
        self.setMinimumWidth(640)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)

        title = QLabel(f"提取选中页（{len(self._numbers)} 页）")
        title.setObjectName("title")
        layout.addWidget(title)
        if len(self._numbers) < self._total_pages:
            scope_note = QLabel(
                f"已选中 {len(self._numbers)} 页 / 共 {self._total_pages} 页：只提取选中的页面")
            scope_note.setObjectName("hint")
            scope_note.setWordWrap(True)
            layout.addWidget(scope_note)

        mode_group = QGroupBox("提取模式")
        mode_layout = QVBoxLayout(mode_group)
        mode_layout.setSpacing(8)
        self.radio_single = QRadioButton("单页模式（每页提取为单个文件）")
        self.radio_whole = QRadioButton("整体模式（选中页提取为一整个文件）")
        self.mode_buttons = QButtonGroup(self)
        self.mode_buttons.setExclusive(True)
        self.mode_buttons.addButton(self.radio_single)
        self.mode_buttons.addButton(self.radio_whole)
        self.radio_single.setChecked(True)
        mode_layout.addWidget(self.radio_single)
        mode_layout.addWidget(self.radio_whole)
        layout.addWidget(mode_group)

        loc_group = QGroupBox("提取位置")
        loc_layout = QVBoxLayout(loc_group)
        loc_layout.setSpacing(8)
        loc_row = QHBoxLayout()
        loc_row.setSpacing(8)
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("提取位置")
        self.path_edit.textChanged.connect(self._refresh_info)
        self.browse_btn = QPushButton("浏览…")
        self.browse_btn.clicked.connect(self._browse)
        loc_row.addWidget(self.path_edit, 1)
        loc_row.addWidget(self.browse_btn)
        loc_layout.addLayout(loc_row)
        self.info_label = QLabel("")
        self.info_label.setObjectName("hint")
        self.info_label.setWordWrap(True)
        loc_layout.addWidget(self.info_label)
        layout.addWidget(loc_group)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("提取")
        buttons.button(QDialogButtonBox.Ok).setObjectName("primary")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.radio_single.toggled.connect(self._on_mode_toggled)
        self.radio_whole.toggled.connect(self._on_mode_toggled)
        self._apply_mode_default()

    # ------------------------------------------------------------------ #
    def mode(self) -> str:
        return self.MODE_WHOLE if self.radio_whole.isChecked() else self.MODE_SINGLE

    def folder_name(self) -> str:
        """单页模式新建的目录名：<原文件名>-单页提取-YYYYMMddHHmmss。"""
        return f"{self._stem}-单页提取-{self.stamp}"

    def file_name(self) -> str:
        """整体模式默认文件名：<原文件名>-提取-YYYYMMddHHmmss.pdf。"""
        return f"{self._stem}-提取-{self.stamp}.pdf"

    def default_location(self, mode: str) -> str:
        name = self.folder_name() if mode == self.MODE_SINGLE else self.file_name()
        return native_path(os.path.join(self._desktop, name))

    def page_file_name(self, number: int) -> str:
        """单页模式某一页（按当前文档页码）的文件名：<原文件名>_001.pdf。"""
        return f"{self._stem}_{int(number):0{self._pad}d}.pdf"

    def target(self) -> str:
        """最终提取位置（原生分隔符）：单页模式是目录，整体模式是 .pdf 文件。"""
        text = native_path(self.path_edit.text().strip())
        if text and self.mode() == self.MODE_WHOLE and not text.lower().endswith(".pdf"):
            text += ".pdf"
        return text

    # ------------------------------------------------------------------ #
    def _on_mode_toggled(self, checked: bool) -> None:
        # 只有新选中的那个 radio 触发：切换模式后提取位置自动恢复为该模式的桌面默认位置
        if checked:
            self._apply_mode_default()

    def _apply_mode_default(self) -> None:
        self.path_edit.setText(self.default_location(self.mode()))
        self._refresh_info()

    def _refresh_info(self, *_args) -> None:
        count = len(self._numbers)
        target = self.target()
        if self.mode() == self.MODE_SINGLE:
            if count == 1:
                files = self.page_file_name(self._numbers[0])
            else:
                files = f"{self.page_file_name(self._numbers[0])} 等 {count} 个"
            if target:
                self.info_label.setText(
                    f"将新建目录，每页保存为一个独立 PDF：{files}（页码补零 {self._pad} 位）")
            else:
                self.info_label.setText("请填写或选择提取目录")
        else:
            if target:
                self.info_label.setText(f"把选中的 {count} 页合并保存为 1 个 PDF 文件")
            else:
                self.info_label.setText("请填写或选择提取文件位置")

    def _browse(self) -> None:
        current = native_path(self.path_edit.text().strip())
        if self.mode() == self.MODE_SINGLE:
            # 选一个“放到哪”：在该目录下仍按 <原文件名>-单页提取-时间戳 新建子目录
            start = current if os.path.isdir(current) else os.path.dirname(current)
            if not start or not os.path.isdir(start):
                start = self._desktop if os.path.isdir(self._desktop) else os.path.expanduser("~")
            chosen = pick_folder_modern(self, "选择提取到哪个目录（将在其中新建提取文件夹）", start)
            if chosen:
                self.path_edit.setText(native_path(os.path.join(chosen, self.folder_name())))
        else:
            start = current or self.default_location(self.MODE_WHOLE)
            path, _ = QFileDialog.getSaveFileName(self, "提取为 PDF", native_path(start),
                                                  "PDF 文件 (*.pdf)")
            if path:
                path = native_path(path)
                if not path.lower().endswith(".pdf"):
                    path += ".pdf"
                self.path_edit.setText(path)

    def _focus_path(self) -> None:
        self.path_edit.setFocus()
        self.path_edit.selectAll()

    def accept(self) -> None:  # noqa: D102
        if not self.path_edit.text().strip():
            QMessageBox.warning(self, "提取位置无效", "请填写提取位置。")
            self._focus_path()
            return
        target = self.target()
        parent = os.path.dirname(target)
        if self.mode() == self.MODE_SINGLE:
            if os.path.exists(target) and not os.path.isdir(target):
                QMessageBox.warning(self, "提取位置无效",
                                    f"提取位置已存在同名文件：\n{target}\n请换一个目录名或位置。")
                self._focus_path()
                return
            if not parent or not os.path.isdir(parent):
                QMessageBox.warning(self, "提取位置无效",
                                    f"上级目录不存在：\n{parent or target}")
                self._focus_path()
                return
            if os.path.isdir(target) and os.listdir(target):
                answer = QMessageBox.question(
                    self, "目录已存在",
                    f"目录已存在且不为空：\n{target}\n\n继续将把同名 PDF 写入该目录（同名文件会被覆盖），"
                    "是否继续？", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if answer != QMessageBox.Yes:
                    self._focus_path()
                    return
        else:
            if os.path.isdir(target):
                QMessageBox.warning(self, "提取位置无效",
                                    f"提取位置是一个目录，请填写 .pdf 文件路径：\n{target}")
                self._focus_path()
                return
            if not parent or not os.path.isdir(parent):
                QMessageBox.warning(self, "提取位置无效",
                                    f"目标目录不存在：\n{parent or target}")
                self._focus_path()
                return
            if os.path.exists(target):
                answer = QMessageBox.question(
                    self, "文件已存在",
                    f"文件已存在：\n{target}\n\n是否覆盖？",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if answer != QMessageBox.Yes:
                    self._focus_path()
                    return
        self.path_edit.setText(target)
        super().accept()
