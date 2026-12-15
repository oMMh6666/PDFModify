"""config/settings.json 的读写。用户可以手改，改坏也不会让程序起不来。"""

from __future__ import annotations

import json
import os
from typing import Any

from . import paths

DEFAULTS: dict[str, Any] = {
    # 深色模式交付：默认 dark；"light" 可切浅色
    "theme": "dark",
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
                    if key in DEFAULTS:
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