"""延迟导入工具（V7 启动提速）：把启动时用不到的重模块推迟到第一次真正用到时再加载。

PyMuPDF（fitz）在本项目里只在打开/渲染/导出 PDF 时才用到，但它 import 要 300ms 以上；
启动只显示空窗口时完全不需要它，所以用 LazyModule 包一层：模块级代码里
`fitz.xxx` 照常写，第一次访问属性时才真正 `import fitz`。
"""

from __future__ import annotations

import importlib


class LazyModule:
    """代理一个模块：第一次访问属性时才 import。"""

    def __init__(self, name: str) -> None:
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_module", None)

    def _load(self):
        module = object.__getattribute__(self, "_module")
        if module is None:
            module = importlib.import_module(object.__getattribute__(self, "_name"))
            object.__setattr__(self, "_module", module)
        return module

    def __getattr__(self, attr: str):
        return getattr(self._load(), attr)

    def __repr__(self) -> str:
        module = object.__getattribute__(self, "_module")
        if module is None:
            return f"<LazyModule {object.__getattribute__(self, '_name')!r} (not loaded)>"
        return repr(module)


def lazy_module(name: str) -> LazyModule:
    return LazyModule(name)