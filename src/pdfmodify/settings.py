"""config/settings.json 的读写。用户可以手改，改坏也不会让程序起不来。"""

from __future__ import annotations

import json
import os
from typing import Any

from . import paths

# 标注（V5.2）：形状 / 常用色 / 粗细。默认红色、线宽 3pt；选项存进 settings.json。
ANNOT_SHAPES: tuple[tuple[str, str], ...] = (
    ("rect", "矩形"), ("ellipse", "椭圆"), ("arrow", "箭头"), ("text", "文本"),
)
ANNOT_COLORS: tuple[tuple[str, str], ...] = (
    ("红", "#E53935"), ("橙", "#FB8C00"), ("黄", "#FDD835"), ("绿", "#43A047"),
    ("青", "#00ACC1"), ("蓝", "#1E88E5"), ("紫", "#8E24AA"), ("品红", "#D81B60"),
    ("黑", "#111111"), ("灰", "#757575"),
)
ANNOT_DEFAULT_SHAPE = "rect"
ANNOT_DEFAULT_COLOR = "#E53935"
ANNOT_DEFAULT_WIDTH = 3.0
ANNOT_WIDTH_MIN = 0.5
ANNOT_WIDTH_MAX = 100.0

# 另存为 JPG（V6.6）：DPI 档位与 JPEG 质量档位（都存进 settings.json 记住上次选择）
JPG_DPI_CHOICES: tuple[int, ...] = (72, 96, 150, 300, 600, 1200)
JPG_DPI_DEFAULT = 300
JPG_DPI_MIN = 36
JPG_DPI_MAX = 1200
# (质量值, 下拉显示文案)。默认 90：比质量 100 体积小一个量级，肉眼基本看不出差别
JPG_QUALITY_CHOICES: tuple[tuple[int, str], ...] = (
    (100, "100 最高"), (90, "90 标准"), (75, "75 小体积"),
)
JPG_QUALITY_DEFAULT = 90

DEFAULTS: dict[str, Any] = {
    # 深浅色不在这里：自动跟随系统（见 theme.system_theme），没有选项可配
    # 普通滚轮是否缩放（默认只滚屏，缩放用 Ctrl+滚轮 / 工具栏）
    "plain_wheel_zoom": False,
    # 页面之间的间隙（pt，视图单位），缩小时会自动放大到至少 10px
    "gap_pt": 16.0,
    # 打开文件时是否按"适合整页高度"起始（否则按整页宽度）
    "initial_zoom": "fit_height",
    # 拼版时是否允许自动旋转源页以更好填满格子
    "nup_auto_rotate": True,
    # 上次使用的目录
    "last_dir": "",
    # 记住窗口大小（老配置只有宽高，留着兼容）
    "window": [1360, 880],
    # 记住窗口位置和大小 [x, y, w, h]；没有记录、或那块屏幕已经不在了就居中
    "window_rect": None,
    # 关闭时是不是最大化状态
    "window_maximized": False,
    # 标注（V5.2）上次选择的形状 / 颜色 / 粗细
    "annot_shape": ANNOT_DEFAULT_SHAPE,
    "annot_color": ANNOT_DEFAULT_COLOR,
    "annot_width": ANNOT_DEFAULT_WIDTH,
    # 签名（V6.2）：上次选择的带透明通道 PNG 签名图片路径
    "signature_path": "",
    # 打印预览（V6）：上次用的纸张 / 方向 / 页边距 / 缩放 / 份数
    "print_paper": "A4",
    "print_orientation": "portrait",
    "print_margin_mm": 10.0,
    "print_scale": "fit",
    "print_copies": 1,
    # 另存为 JPG（V6.6）：上次选择的 DPI 与 JPEG 质量
    "jpg_export_dpi": JPG_DPI_DEFAULT,
    "jpg_export_quality": JPG_QUALITY_DEFAULT,
}


class Settings:
    def __init__(self, path: str | None = None) -> None:
        self.path = path or os.path.join(paths.config_dir(), "settings.json")
        self._data: dict[str, Any] = dict(DEFAULTS)
        self.load()

    # ------------------------------------------------------------------ #
    def load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
            if isinstance(raw, dict):
                for key, value in raw.items():
                    # 保留所有字符串键：水印参数由懒加载的水印对话框模块自行校验/回退默认，
                    # 启动时不导入它、也不把水印默认值塞进 DEFAULTS（保持启动轻量）。
                    if isinstance(key, str):
                        self._data[key] = value
        except (OSError, ValueError):
            pass  # 文件缺失/写坏 → 用默认值，绝不打扰用户

    def save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as handle:
                json.dump(self._data, handle, ensure_ascii=False, indent=2)
        except OSError:
            pass

    # ------------------------------------------------------------------ #
    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, DEFAULTS.get(key, default))

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value

    def __getitem__(self, key: str) -> Any:
        return self.get(key)