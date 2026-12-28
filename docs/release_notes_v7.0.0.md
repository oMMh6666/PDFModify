# PDFModify 7.0.0（启动提速版）

以 V6.5.0 为基础（含 V6.6 另存为 JPG），**功能与界面不变**，只优化“双击/点任务栏图标 → 主窗口可见”的启动耗时。

## 实测（Windows 11，目录版 onedir `PDFModify.exe`）

| 版本 | 启动到主窗口可见（热） | 重装 / 缓存较冷后首次 |
| --- | --- | --- |
| V6.5.0 目录版 | 1520 ~ 1903 ms（5 次：1903 / 1520 / 1526 / 1528 / 1516） | 1903 ms |
| V7.0.0 目录版 | 285 ~ 300 ms（5 次：478 / 291 / 285 / 294 / 300） | 478 ms（另一次重打后首次 948 ms） |

约 **5 倍**提速（省掉约 1.2 秒）。

## 做了什么

1. **QSS 多字体族回退（约 −550ms）**
   `QWidget { font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif; }` 写成多个回退族时，Qt 会在第一次 polish 时枚举全部字体回退方案，导致第一个控件显示前白卡约 550ms。改成单字体族 `"Microsoft YaHei UI"` 后走快速路径（缺字时 Qt 仍自动找系统后备字体，已核对 中/英文、`· → — °` 等符号覆盖正常）。
2. **PyMuPDF 延迟导入（约 −250~350ms）**
   新增 `src/pdfmodify/_lazy.py`（`LazyModule` 代理），`pdfcore / model / render / textlayout` 里的 `import fitz` 改为 `fitz = lazy_module("fitz")`，第一次真正访问 `fitz.xxx`（打开/渲染/导出 PDF）时才加载；启动只显示空窗口不加载。`pdfcore` 模块级依赖 fitz 的三个涂黑枚举常量改为用的时候直接取 `fitz.PDF_REDACT_*`。
3. **对话框、打印预览延迟导入（约 −40ms）**
   `mainwindow` 不再在启动时导入 `dialogs` 和 `printpreview`（后者带 `QtPrintSupport`）。通过模块级 `__getattr__` + `_lazy_attr()` 懒加载：
   - 老写法 `from pdfmodify.mainwindow import SaveDialog` 照常可用；
   - 测试里 `mainwindow.SaveDialog = 替身类` 的替换照常生效；
   - `_print_refs` 的 `QPrinter` 仅作类型注释（`from __future__ import annotations` 下不触发导入）。
4. **应用图标缓存（约 −10ms）**
   `icons.app_icon()` 原先被 `main` 与主窗口各调用一次、每次重读 10 张 PNG，现缓存复用。
5. **启动计时开关**
   环境变量 `PDFMODIFY_PROFILE=1` 时，把各阶段“进程创建至今毫秒数”追加写入 `%TEMP%\pdfmodify_startup.log`（含 PyInstaller 引导 / Qt import / 项目 import / QApplication / MainWindow / show / 首帧）；未设置时零开销。
6. **打包**
   `build.py` 增加 `--hidden-import fitz`、`--hidden-import PIL.Image`、`--hidden-import PIL.ImageQt`（因为 `fitz` 改为 `LazyModule("fitz")` 后静态分析看不到 `import fitz`）。

## V7 实测阶段拆解（目录版热启动）

```
122.7 ms  入口模块开始（PyInstaller 引导 + Python 启动完成）
142.0 ms  PySide6(QtCore/QtGui/QtWidgets) import 完成
180.3 ms  项目模块 import 完成
207.0 ms  QApplication 创建完成
216.8 ms  设置/主题/字体完成
252.4 ms  MainWindow 构建完成
308.0 ms  window.show() 返回
323.5 ms  首帧事件处理完成（窗口已可见）
```

## 回归验证

- `tests/selftest_core.py` 55 项通过；`tests/selftest_ui.py` 55 项通过。
- `tests/verify_print.py`、`verify_v6_print_preview.py`（85）、`verify_v5_annot.py`（59）、`verify_v5_form.py`（122）、`verify_paths_native.py`（15）、`verify_v6_6_jpg_export.py`（70）、`verify_v6_signature.py`（71）、`verify_v6_signature_tool.py`（39）、`verify_v6_alt_text_selection.py`（21）、`verify_v6_crop.py`（36）、`verify_nup_templates.py`（36）、`verify_v3_split.py`（69）全部 0 失败。
- 打包版 `PDFModify.exe --smoke` 全部通过；打包版命令行带 PDF 打开并退出正常。