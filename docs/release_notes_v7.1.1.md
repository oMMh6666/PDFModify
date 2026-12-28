# PDFModify 7.1.1（修复打包版懒加载界面模块缺失）

修复 7.1.0 打包版里「编辑 → 设置签名...」点了没反应、工具栏「签名」按钮没有下拉缩略图 combobox 的问题；启动提速与签名后台懒加载逻辑不变。

## 原因

V7 把 `mainwindow` 里的 `dialogs`（设置签名、保存、拼版、拆分、密码、JPG 导出等对话框）和 `printpreview`（打印预览）改成了 `importlib.import_module` 动态懒加载，但 `build.py` 只给 `fitz` / `PIL` 加了 `--hidden-import`，PyInstaller 静态分析看不到这两个模块，打包版里根本没有打进 exe：

- 点「编辑 → 设置签名...」→ `choose_signature` 导入 `pdfmodify.dialogs` 抛 `ModuleNotFoundError`（窗口版无控制台，所以表面看就是“没反应/界面不出来”）；
- 打开 PDF 后工具栏重建签名下拉框时调用 `signature_preview_pixmap`（同样在 `dialogs`）失败，导致多签名 combobox 建不出来。

开发态（源码运行）能直接 import 到 `pdfmodify.dialogs`，所以测试发现不了；这是只在打包版复现的问题。

## 修复

1. `build.py` 增加 `--hidden-import pdfmodify.dialogs --hidden-import pdfmodify.printpreview`，确保懒加载界面模块打进 exe（仍然保持启动时不 import，不影响启动速度）。
2. `smoke.py` 增加自检项：`--smoke` 时实际 import `pdfmodify.dialogs` / `pdfmodify.printpreview` 并检查 `SignatureDialog`、`signature_preview_pixmap`、`PrintPreviewDialog` 存在，以后漏打会直接报失败。
3. 版本号 7.1.1；发布 zip 仍为 `PDFModify-7.1.1-win64.zip`，压缩包内一级目录 `PDFModify_V7.1.1/`，`signature/` 内置签名 PNG。

## 验证

- 打包后 `Analysis-00.toc` 确认包含 `pdfmodify.dialogs` 与 `pdfmodify.printpreview`；打包版 `PDFModify.exe --smoke` 新增自检通过。
- 开发态实测：工具加载 35 张签名后，`SignatureDialog` 正常构造且下拉 35 项、`act_set_signature.trigger()` 正常进入对话框；打开 PDF 后工具栏签名 combobox 为 35 项。