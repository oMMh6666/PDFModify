"""深色/浅色主题：自动跟随系统（Windows 的 设置 → 个性化 → 颜色 → 选择模式：深色/浅色）。

不提供手动切换，也不存配置项；系统是深色就是深色，系统是浅色就是浅色。
"""

from __future__ import annotations

import sys

from PySide6.QtGui import QColor, QPalette


def system_theme() -> str:
    """系统当前的深浅色：'light' 或 'dark'。

    Windows 10/11：HKCU\\...\\Themes\\Personalize\\AppsUseLightTheme（0 = 深色，1 = 浅色）。
    读不到（非 Windows / 键被删）时退回深色。
    """
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                apps_light = winreg.QueryValueEx(key, "AppsUseLightTheme")[0]
            return "light" if int(apps_light) else "dark"
        except (OSError, ValueError):
            pass
    return "dark"

DARK = {
    "bg": "#17181A",
    "panel": "#1E1F22",
    "panel_alt": "#25272B",
    "border": "#33363B",
    "text": "#E6E9EE",
    "text_dim": "#9AA0A8",
    # 禁用控件（工具栏图标/按钮文字）用：深色底上压到约 3:1 对比度，一眼看出不可用，
    # 又不像纯黑那样看不见形状（参考 VS Code Dark+ / GitHub Dark 的 disabled 灰阶）
    "text_disabled": "#6C727A",
    "accent": "#2F7BF6",
    "accent_hover": "#4A8CF8",
    "danger": "#E5484D",
    "warn": "#F5A524",
    # 菜单状态图标用的低饱和绿/红（不刺眼，深色底上仍清晰）
    "ok_muted": "#7FA88A",
    "danger_muted": "#CE8A8A",
}

LIGHT = {
    "bg": "#F4F5F7",
    "panel": "#FFFFFF",
    "panel_alt": "#ECEEF1",
    "border": "#D6DAE0",
    "text": "#1F2328",
    "text_dim": "#6B7280",
    "text_disabled": "#6B7280",
    "accent": "#2F7BF6",
    "accent_hover": "#4A8CF8",
    "danger": "#D93F42",
    "warn": "#B45309",
    # 菜单状态图标用的低饱和绿/红（浅色底上不鲜艳、不刺眼）
    "ok_muted": "#5A8F68",
    "danger_muted": "#B56A6A",
}


def colors(theme: str) -> dict:
    return LIGHT if str(theme).lower() == "light" else DARK


# 区分"这一页来自哪个文档"的背面颜色。
# 色相按 30° 均分（12 种），相邻色差最大；明度/饱和度分主题调：
# 深色底上要够亮才看得出，浅色底上要够淡才不抢页面内容。
DOC_COLOR_HUES = (210, 22, 150, 45, 275, 190, 100, 330, 165, 62, 240, 300)

DOC_COLOR_COUNT = len(DOC_COLOR_HUES)


def doc_color(index: int, dark: bool = True) -> QColor:
    """第 index 个来源文档的背面颜色；index < 0 返回全透明（不画）。"""
    if index < 0:
        return QColor(0, 0, 0, 0)
    hue = DOC_COLOR_HUES[int(index) % DOC_COLOR_COUNT]
    if dark:
        sat, light = 0.62, 0.60
    else:
        sat, light = 0.52, 0.74
    color = QColor()
    color.setHsl(hue, int(round(sat * 255)), int(round(light * 255)))
    return color


# V7.7：拖入图片生成的页面统一用同一个颜色，并配合页面图元上的羽化边缘区分。
IMAGE_SOURCE_HUE = 172  # 青绿色，和 PDF 多文档配色错开且深浅底都清楚


def image_source_color(dark: bool = True) -> QColor:
    """拖入图片页面的统一背面颜色（深浅主题各一档）。"""
    if dark:
        sat, light = 0.72, 0.58
    else:
        sat, light = 0.62, 0.42
    color = QColor()
    color.setHsl(IMAGE_SOURCE_HUE, int(round(sat * 255)), int(round(light * 255)))
    return color


def stylesheet(theme: str) -> str:
    c = colors(theme)
    return f"""
    QWidget {{
        background: {c['panel']};
        color: {c['text']};
        /* V7 启动提速：这里只能写单个字体族。写多个回退族（"Microsoft YaHei UI", "Segoe UI", sans-serif）
           会让 Qt 在第一次 polish 时枚举全部字体回退方案，白卡约 550ms 才出窗口；
           单个字体族走快速路径（缺字时 Qt 仍会自动找系统后备字体）。 */
        font-family: "Microsoft YaHei UI";
        font-size: 9.5pt;
    }}
    QMainWindow, QDialog {{ background: {c['panel']}; }}
    QToolBar {{
        background: {c['panel_alt']};
        border: none;
        border-bottom: 1px solid {c['border']};
        spacing: 0px;
        padding: 2px 4px;
    }}
    QToolBar::separator {{
        background: {c['border']};
        width: 1px;
        margin: 3px 2px;
    }}
    QToolButton, QPushButton {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: 5px;
        padding: 5px 10px;
        color: {c['text']};
    }}
    /* 工具栏：图标在上、短文字在下，按钮收窄；各 DPI 缩放下 100%~200% 都能一行排下 */
    QToolBar QToolButton {{
        padding: 2px 0px;
        font-size: 12px;
        min-width: 48px;
        max-width: 52px;
    }}
    /* 极窄屏幕（可用宽度放不下全部文字）退回纯图标时，按钮跟着收窄，避免挤进 » 溢出菜单 */
    QToolBar[compact="true"] QToolButton {{
        padding: 2px 2px;
        min-width: 26px;
        max-width: 34px;
    }}
    QToolButton:hover, QPushButton:hover {{
        background: {c['panel']};
        border: 1px solid {c['border']};
    }}
    QToolButton:pressed, QPushButton:pressed {{ background: {c['border']}; }}
    QToolButton:checked {{
        background: {c['accent']};
        color: #FFFFFF;
    }}
    QToolButton:disabled, QPushButton:disabled {{ color: {c['text_disabled']}; }}
    QPushButton#primary {{
        background: {c['accent']};
        color: #FFFFFF;
        border: none;
        font-weight: 600;
        padding: 6px 18px;
    }}
    QPushButton#primary:hover {{ background: {c['accent_hover']}; }}
    QPushButton#danger {{
        background: {c['danger']};
        color: #FFFFFF;
        border: none;
        padding: 6px 14px;
    }}
    QLabel {{ background: transparent; }}
    QLabel#hint {{ color: {c['text_dim']}; }}
    QLabel#warn {{ color: {c['warn']}; }}
    QLabel#title {{ font-size: 13pt; font-weight: 600; }}
    /* 注意：QSpinBox/QDoubleSpinBox 故意不放进这里。
       一给它们加 border/padding，上下箭头子控件就没尺寸了，数字会被挤成 "?"；
       让它们走调色板的默认绘制，深色下一样好看。 */
    QLineEdit, QPlainTextEdit, QComboBox {{
        background: {c['bg']};
        border: 1px solid {c['border']};
        border-radius: 5px;
        padding: 5px 8px;
        selection-background-color: {c['accent']};
    }}
    QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border: 1px solid {c['accent']}; }}
    QComboBox QAbstractItemView {{
        background: {c['panel_alt']};
        border: 1px solid {c['border']};
        selection-background-color: {c['accent']};
    }}
    QCheckBox, QRadioButton {{ spacing: 7px; background: transparent; }}
    QCheckBox::indicator, QRadioButton::indicator {{
        width: 15px; height: 15px;
    }}
    QGroupBox {{
        border: 1px solid {c['border']};
        border-radius: 6px;
        margin-top: 12px;
        padding: 10px 12px 8px 12px;
    }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        left: 10px;
        padding: 0 4px;
        color: {c['text_dim']};
    }}
    QScrollBar:vertical {{
        background: transparent; width: 12px; margin: 0;
    }}
    QScrollBar::handle:vertical {{
        background: {c['border']}; border-radius: 6px; min-height: 40px;
    }}
    QScrollBar::handle:vertical:hover {{ background: {c['text_dim']}; }}
    QScrollBar:horizontal {{
        background: transparent; height: 12px; margin: 0;
    }}
    QScrollBar::handle:horizontal {{
        background: {c['border']}; border-radius: 6px; min-width: 40px;
    }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QStatusBar {{
        background: {c['panel_alt']};
        border-top: 1px solid {c['border']};
        color: {c['text_dim']};
    }}
    QStatusBar QLabel {{ color: {c['text_dim']}; padding: 0 6px; }}
    QMenuBar {{ background: {c['panel_alt']}; }}
    QMenuBar::item {{ padding: 5px 10px; background: transparent; }}
    QMenuBar::item:selected {{ background: {c['panel']}; }}
    QMenu {{
        background: {c['panel_alt']};
        border: 1px solid {c['border']};
        padding: 4px;
    }}
    QMenu::item {{ padding: 6px 24px 6px 20px; border-radius: 4px; }}
    QMenu::item:selected {{ background: {c['accent']}; color: #FFFFFF; }}
    QFrame#redactBar {{
        background: {c['panel_alt']};
        border-bottom: 1px solid {c['border']};
    }}
    QFrame#cropBar {{
        background: {c['panel_alt']};
        border-bottom: 1px solid {c['border']};
    }}
    QFrame#annotBar {{
        background: {c['panel_alt']};
        border-bottom: 1px solid {c['border']};
    }}
    QFrame#annotEditBar {{
        background: {c['panel']};
        border-bottom: 1px solid {c['border']};
        border-top: 1px solid {c['border']};
    }}
    QFrame#formBar {{
        background: {c['panel_alt']};
        border-bottom: 1px solid {c['border']};
    }}
    QFrame#searchBar {{
        background: {c['panel_alt']};
        border-bottom: 1px solid {c['border']};
    }}
    QLabel#searchTag {{ font-weight: 600; }}
    QLabel#searchHint {{ color: {c['warn']}; font-weight: 600; }}
    QLabel#searchCount {{ color: {c['text_dim']}; }}
    QScrollArea#dialogScroll {{ background: transparent; border: none; }}
    QScrollArea#dialogScroll > QWidget > QWidget {{ background: transparent; }}
    QToolTip {{
        background: {c['panel_alt']};
        color: {c['text']};
        border: 1px solid {c['border']};
        padding: 4px 6px;
    }}
    """


def apply_palette(app, theme: str) -> None:
    c = colors(theme)
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor(c["panel"]))
    palette.setColor(QPalette.WindowText, QColor(c["text"]))
    palette.setColor(QPalette.Base, QColor(c["bg"]))
    palette.setColor(QPalette.AlternateBase, QColor(c["panel_alt"]))
    palette.setColor(QPalette.Text, QColor(c["text"]))
    palette.setColor(QPalette.Button, QColor(c["panel"]))
    palette.setColor(QPalette.ButtonText, QColor(c["text"]))
    palette.setColor(QPalette.Highlight, QColor(c["accent"]))
    palette.setColor(QPalette.HighlightedText, QColor("#FFFFFF"))
    palette.setColor(QPalette.ToolTipBase, QColor(c["panel_alt"]))
    palette.setColor(QPalette.ToolTipText, QColor(c["text"]))
    palette.setColor(QPalette.PlaceholderText, QColor(c["text_dim"]))
    palette.setColor(QPalette.Disabled, QPalette.Text, QColor(c["text_disabled"]))
    palette.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(c["text_disabled"]))
    app.setPalette(palette)
    app.setStyleSheet(stylesheet(theme))