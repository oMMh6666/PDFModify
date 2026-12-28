# PDFModify 7.1.0（签名库后台懒加载）

在 7.0.0 的启动提速基础上，修复 `signature\` 目录里签名图片多时首屏变慢的问题。功能与界面不变。

## 问题

7.0.0 把空签名目录下的目录版热启动降到了约 0.3 秒，但签名目录有真实图片时仍慢：

- 启动时 `MainWindow` 会同步扫描 `signature\`，对每张 PNG 用 `QImage` 完整解码校验（还要做资源管理器同款排序），再交给画布做两次 `QPixmap` 全量预解码；
- 35 张真实签名实测：`MainWindow()` 构建从约 34ms 涨到约 665ms，窗口可见总耗时约 950~1080ms。

## 改了什么

1. **启动不再碰签名图片**
   `MainWindow.__init__` 先以空签名列表构建界面，主窗口显示后再用 `QTimer.singleShot(0)` 启一个守护线程后台扫描/校验 `signature\` 目录、迁移旧版 `signature_path`。后台完成后通过 `signatureLibraryLoaded` 信号回到主线程回填画布、工具栏签名栏和菜单状态。
2. **画布不再全量预解码**
   `canvas.set_signature_paths` 只记录路径并保留已有缓存，不再逐张 `QPixmap(path)` 解码；签名真正被置入（或工具栏下拉框显示缩略图）时才用 `_signature_pixmap_for` 按需解码并缓存。坏图仍然在置入时提示“签名图片无法读取”。
3. **时序保护**
   后台加载带代次号：窗口期间如果用户通过「设置签名...」等手动刷新了签名库，或已经手动 `set_signature_path(s)` 设过签名，后台结果会被丢弃，不会覆盖手工设置。同步版的 `_load_signature_library()` 保留，手动刷新 `_refresh_signature_library()` 仍是同步立即生效。

## 实测（目录版 onedir `PDFModify.exe`，`signature\` 内 35 张真实签名 PNG）

| 版本 | 启动到主窗口可见（热） | 说明 |
| --- | --- | --- |
| V6 目录版 | 约 1.5~1.9 秒 | 基线 |
| V7.0.0 目录版 | 约 0.95~1.08 秒 | `MainWindow` 构建约 665ms 花在签名解码 |
| V7.1.0 目录版 | 280 ~ 291 ms（首次 639 ms）；5 次：639 / 287 / 288 / 291 / 280 | 与空签名目录时基本一致 |

V7.1.0 带 35 张签名的阶段拆解：`MainWindow 构建完成 235ms → show 返回 295ms → 首帧可见 313ms`，后台线程此后约 0.26 秒加载完 35 张签名；开发态实测 `MainWindow` 构建 36ms、首次置入某张签名按需解码约 20ms。

> 后台线程加载签名库的耗时只影响签名可用时间，不影响窗口显示。

## 发布包格式

- 只发布目录版 zip：`PDFModify-7.1.0-win64.zip`，压缩包内有一层顶级目录 `PDFModify_V7.1.0/`，`PDFModify.exe`、`_internal/`、`config/`、`signature/`（含签名 PNG）、`使用说明.txt` 都在该目录下。
- 不再构建/发布单文件 exe 版本（`build.py --single/--both` 会直接拒绝，`build.py` 默认打目录版并自动生成上述 zip）。

## 回归验证

- 签名相关：`verify_v6_signature.py`（71）、`verify_v6_signature_library.py`（40）、`verify_v6_signature_sort.py`（15）、`verify_v6_signature_tool.py`（39）、`verify_v6_signature_aspect.py`（24）、`verify_v6_signature_resize.py`（12）全部 0 失败。
- 核心/界面自测、`--smoke`、其余 V5/V6 验证脚本全部 0 失败。