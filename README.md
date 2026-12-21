<div align="center">

<img src="assets/app_icon_256.png" width="120" alt="PDFModify">

# PDFModify

**Windows 上的轻量 PDF 拼装 + 拆分 + 真涂黑 + 填写表单 + 搜索工具。** 打开就是页面网格，排序、旋转、删页、插页、标密、填写表单、拼版、拆分、搜索、打印全在这一个视图里完成。

PySide6 + PyMuPDF · 免安装绿色版 · 全程本地处理，文件不外传

</div>

---

## 项目背景

现在的 PDF 阅读/编辑软件，要么越做越臃肿，装完占几百兆、开个文档先转圈十几秒；要么把基础功能锁在付费墙后面，还时不时弹更新、弹升级、弹评分，正事没干几下被打断好几回（说的是谁，大家心里都有数）。

日常真正要干的活其实很小：**调个页序、删几页、转个方向、抽几页出来、把某块内容涂黑、填一下带表单的申请表、多页拼到一张纸上、把一页按格子拆成多张**。为这点事去装一个全家桶，不值当。

所以有了 PDFModify：只做上面这几件事，打开即页面网格，没有启动画面、没有账号、没有广告位、没有更新提示，全程本地处理不上传任何文件。目标是**轻量、够快、不打扰**——解压双击就能用，删掉目录就等于卸载。

## 界面

深色主题，多份文档同时打开时每页背面按来源染一圈颜色（左 6 页来自「验收报告」蓝、中间 3 页来自「报价单」橙、右边 1 页扫描件绿），页外勾选框用来选页：

![主界面](docs/img/01-main.png)

标记密文（涂黑）：在页面上拉框，点「应用涂黑」后文字、线条、位图像素被真正删除，复制不到原文：

![标记密文](docs/img/02-redact.png)

拼版：选中模板自动回填参数，改完可以存回模板或另存新模板：

![拼版](docs/img/03-nup.png)

浅色模式（深浅色自动跟随系统，下面就是 Windows 为浅色时的样子）：

![浅色主题](docs/img/04-light.png)

拆分页面（拼版的反向）：一页按行列切成多张，可选重合度（相邻两张共享的宽度），切出来仍是矢量文字：

![拆分页面](docs/img/05-split.png)

![拆分结果](docs/img/06-split-result.png)

搜索（`Ctrl+F`，或点工具栏的放大镜「查找」按钮 / 编辑菜单 →「查找」）：工具栏正下方弹出搜索条，全部命中黄色高亮、当前项橙色描边并自动滚动定位，`上一条` / `下一条` 循环跳转（下图 2 / 12 处）；定位到哪一处，页外 checkbox 就只勾中它所在的那一页：

![搜索](docs/img/v4-search.png)

浅色主题下的搜索条：

![搜索-浅色](docs/img/v4-search-light.png)

整份文件一页文字都没有（纯图片 / 扫描件）：搜索条直接提示「纯图片 PDF：所有页面都没有文字，不支持搜索」，不显示搜索框：

![纯图片不支持搜索](docs/img/v4-search-image.png)

填写表单（`Ctrl+T`，或工具栏「填写表单」/ 编辑菜单 →「填写表单」，**含表单的 PDF 在浏览时直接双击页面也能进入**；没有表单的 PDF 双击无动作）：PDF 里带 AcroForm 控件时，文本域变成页面上的蓝色输入框、复选框变成可点的方框，直接点击输入即可；底部表单条实时显示「可填 N 项 · 已改 M 项」，按「应用填写」一次性写入（可 `Ctrl+Z` 撤销）：

![填写表单](docs/img/v5-form.png)

应用后的成品：中文用嵌入子集字体写出外观，不丢字、不破坏原稿排版；复选框是真正的勾选状态，其它阅读器打开同样看得到，控件本身也还在、还能继续编辑：

![填写表单成品](docs/img/v5-form-applied.png)

浅色主题下的填写模式：

![填写表单-浅色](docs/img/v5-form-light.png)

## 功能

| 能力 | 说明 |
| --- | --- |
| 网格浏览 | `Ctrl+滚轮` 缩放，缩到能看见多页时每页**页面外**左上角出现勾选框（不压页面内容）；中键拖动画布，光标变抓手 |
| 多文档合并 | 拖入 PDF = 追加，落点有竖线提示，可插在首页前、尾页后或任意两页之间；菜单/`Ctrl+O` 打开 = 替换当前文档 |
| 来源配色 | 多份文档同屏时按来源给页面背板染 12 色之一，同源同色，方便看出哪些页来自哪个文件 |
| 排序 / 旋转 / 删页 | 拖动改顺序、`Ctrl+R` / `Ctrl+Shift+R` 旋转 ±90°、`Del` 删页，全部可撤销。**撤销的根是「刚打开文档时」**：首次打开文件不算一步撤销，`Ctrl+Z` 最多撤到刚打开时的样子，不可能把打开的文档整个撤掉、回到空白/刚启动软件的状态；之后再拖入追加的文件仍可撤销（退回刚打开的文件）；关闭文档或重新打开别的文件后，新文档成为新的根 |
| 真涂黑标密 | `Ctrl+B` 进入（**只能从工具栏「标记密文」或 编辑 菜单 →「标记密文(涂黑)」进入，双击页面不再触发**），拉框标记敏感区域；应用后走 MuPDF `add_redact_annot` + `apply_redactions`，区域内的文字与像素被移除，再画纯黑块，事后仍可撤销。带表单的文档涂黑同样可撤销，撤销不会把表单控件弄丢 |
| 填写表单 | `Ctrl+T`（或工具栏「填写表单」/ 编辑菜单 →「填写表单」；**含可填表单的文档在浏览模式下双击页面也可直接进入**，没有表单的文档双击无动作；仅当当前文档含 AcroForm 控件时入口可用）进入：文本域原位变成输入框（单行 `QLineEdit` / 多行 `QPlainTextEdit`），复选框变成可点击的方框（悬停变手型，点一下打勾），底部表单条显示「可填 N 项 · 已改 M 项」。`Enter` / `Tab` 跳到下一项、`Shift+Tab` 上一项、`Esc` 放弃未应用内容退出；「还原修改」丢弃本次输入、「应用填写」一次性写入并退出，`Ctrl+Z` 可整步撤销。「填写表单」与「标记密文」互斥，填写时旋转/删除页/拼版/拆分/提取被禁用，`Ctrl+S` 会先自动应用再保存。中文用系统黑体等按用字**子集化后嵌入**（`fontTools`，约十几 KB），外观流手写 `/AP`，根治原稿默认字体缺简体字形导致中文不显示的问题；同时修正原稿里上下颠倒的字段 `/Rect`。保存/导出时重建控件，值和填写外观都保留 |
| 拼版 | `Ctrl+M`，多页缩排到一张纸（发票 2×2 等），纸张/方向/行列/边距/间距/填充顺序/自动旋转都可调，模板存在 `config\templates.json` |
| 拆分页面 | `Ctrl+Shift+M`，拼版的反向：把一页按行列切成多张，模板与拼版同构（行列 / 外边距 / 间距）另有**重合度**（相邻两张共享的宽度，mm，默认横纵各 5mm，0 = 不重叠），切出的是矢量页、文字仍可提取复制；可原位替换原页（可撤销）或另存为新文件，模板存在 `config\split_templates.json` |
| 查找 / 搜索 | 入口三处等价：`Ctrl+F`、工具栏「查找」按钮（放大镜图标，位于 打开/保存/打印 与 删除 之间）、编辑菜单 →「查找」（菜单项同样带放大镜图标并显示快捷键 `Ctrl+F`）。打开后在工具栏正下方弹出搜索条。**只要有任意一页有文字**：搜索框 + `上一条` / `下一条` + `当前 / 总数` 计数，全部命中黄色高亮、当前项橙色描边并滚动定位（循环跳转），`上一条` / `下一条`（含 Enter / Shift+Enter）定位后**只勾选当前命中所在的那一页**（页外 checkbox 同步，原有多选会被替换成这一页）；支持中文/英文、不区分大小写、同页多处逐处走；页面旋转、排序、删页、涂黑/撤销后高亮自动刷新（这种后台刷新不会清掉用户已有的选择）；搜索条开着时任意位置按 `Esc` 均可关闭。**所有页面都没有文字（纯图片 / 扫描件）**：同一位置直接提示「纯图片 PDF：所有页面都没有文字，不支持搜索」 |
| 关联 PDF | 文件菜单里「关联 PDF 打开（未关联）」：点一下就让系统用本程序打开 .pdf，再点一下取消并还原原来的默认程序；不弹窗、不强制，关联丢失时菜单里显示「未关联」 |
| 加密 | 保存时设打开密钥与编辑密钥，可勾选禁止修改/复制/打印 |
| 提取 / 打印 | `Ctrl+E` 把选中页另存为新 PDF；`Ctrl+P` 走系统打印，有选中打选中、没选中打全部，保留页面旋转 |
| 深浅色 | 自动跟随系统（Windows 设置 → 个性化 → 颜色 → 选择模式）：系统深色就深色、系统浅色就浅色，运行中系统切换也立即跟上；没有手动切换菜单，配置里也没有这个选项 |
| 窗口记忆 | 窗口位置/大小写在 `config\settings.json`，下次原位打开；无记录或屏幕变了则居中。若上次保存的大小超过当前屏幕可用区（例如系统缩放从 100% 调到 150%），启动时会自动缩回可用区，不会压到任务栏下面 |
| 屏幕缩放 / 高 DPI | 跟随 Windows 显示缩放（实测 100% / 125% / 150% / 175% / 200%）：界面、图标、页面按比例放大不变形；窗口启动、恢复位置、拖到另一块不同缩放的屏幕后，自动收进当前屏幕可用区。逻辑宽度变窄时，工具栏自动把带文字的按钮收成纯图标（悬停仍显示名称和快捷键），所有按钮直接可见，不会被挤进末尾的 `»` 溢出菜单；拼版 / 拆分对话框高度不够时内容区可上下滚动，「开始拼版 / 开始拆分」「取消」按钮始终可见 |

## 下载与运行

Windows 10 / 11，免安装：

1. 到 [Releases](../../releases) 下载最新的 `PDFModify-5.0.0-win64.zip`（约 51MB，单文件 exe）；
2. 解压到任意目录，双击 `PDFModify.exe`（单文件版首次启动会自解压到 `%TEMP%`，约 2~4 秒，之后快很多）；
3. 配置文件在同目录的 `config\`，删掉整个目录即卸载。

也可以自行打包（见下方「从源码构建」）；`build.py` 默认出目录版（启动更快），`build.py --single` 出单文件 exe。

## 快捷键

| 键 | 作用 |
| --- | --- |
| `Ctrl+O` / `Ctrl+W` | 打开（替换当前文档） / 关闭当前文档 |
| `Ctrl+S` | 保存 / 导出 |
| `Ctrl+E` / `Ctrl+M` / `Ctrl+Shift+M` / `Ctrl+P` | 提取选中页 / 拼版 / 拆分页面 / 打印 |
| `Ctrl+T` | 填写表单（含 AcroForm 控件的 PDF 才可用；单行/多行文本域 + 复选框；浏览时双击页面同样可进入）。输入框里 `Enter`（多行为 `Ctrl+Enter`）/ `Tab` 下一项、`Shift+Tab` 上一项、`Esc` 退出并放弃未应用输入 |
| `Ctrl+B` | 标记密文（涂黑）——只能从工具栏「标记密文」或编辑菜单进入，双击页面不再进入 |
| `Ctrl+F` | 查找 / 搜索（与工具栏「查找」按钮、编辑菜单「查找」等价）：弹出搜索条并聚焦输入框；输入框内 `Enter` 下一条、`Shift+Enter` 上一条；**搜索条开着时，窗口内任意位置按 `Esc` 都会关闭搜索条并清掉高亮**（焦点在画布、按钮、工具栏上也生效；若同时在标密模式，第一次 Esc 先关搜索条、第二次 Esc 再退出标密） |
| `Ctrl+R` / `Ctrl+Shift+R` | 右转 / 左转 90° |
| `Ctrl+Z` / `Ctrl+Y` | 撤销 / 重做（只在「编辑」菜单里，工具栏没有按钮，避免误点）。撤销到底停在「刚打开文档时」的状态，不会把文档撤没、回到空白窗口 |
| `Ctrl+A` / `Del` | 全选 / 删除选中页 |
| `Ctrl+滚轮`、`Ctrl+0`、`Ctrl+9` | 缩放、适合整页、适合宽度 |
| `F5` | 重新渲染（深浅色自动跟随系统，没有快捷键也没有菜单开关） |
| `Shift+滚轮` | 左右滚动 |

## 从源码构建

```powershell
git clone https://github.com/oMMh6666/PDFModify.git
cd PDFModify
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt

# 开发态直接跑
.\.venv\Scripts\python.exe src\main.py

# 打包成目录版：delivery\PDFModify\（PDFModify.exe + _internal\ + config\）
.\.venv\Scripts\python.exe build.py
.\.venv\Scripts\python.exe build.py --single   # 单文件 exe，首次启动慢一些

# 打包后核心层自检，结果写到 exe 同目录的 smoke_report.txt
delivery\PDFModify\PDFModify.exe --smoke
```

程序图标以 `icon\app_icon.png` 为唯一锚点图：`scripts\make_icon.py` 按 16/20/24/32/40/48/64/96/128/256 十个尺寸分别出图（小尺寸单独内收 + 轻锐化），
生成 `assets\app.ico` 与 `assets\app_icon_<size>.png`；`build.py` 检测到锚点图或脚本变新会自动重跑。

## 测试

```powershell
.\.venv\Scripts\python.exe tests\selftest_core.py            # 核心层 55 项
.\.venv\Scripts\python.exe tests\selftest_ui.py              # 界面 55 项
.\.venv\Scripts\python.exe tests\verify_nup_templates.py     # 拼版模板 36 项
.\.venv\Scripts\python.exe tests\verify_insert_and_colors.py # 插入位置 + 来源配色 21 项
.\.venv\Scripts\python.exe tests\verify_v2_ux.py             # 交互细调 26 项
.\.venv\Scripts\python.exe tests\verify_print.py             # 打印 7 项
.\.venv\Scripts\python.exe tests\verify_window_and_cursor.py # 窗口记忆 + 抓手 18 项
.\.venv\Scripts\python.exe tests\verify_paths_native.py      # 路径分隔符 14 项
.\.venv\Scripts\python.exe tests\verify_v3_split.py          # 拆分页面 69 项（v3）
.\.venv\Scripts\python.exe tests\verify_v3_fileassoc.py      # PDF 关联 44 项（v3，在临时注册表根里测）
.\.venv\Scripts\python.exe tests\verify_theme_follow.py      # 深浅色跟随系统 15 项（v3，无手动切换/无配置项）
.\.venv\Scripts\python.exe tests\verify_v4_search.py         # 查找 Ctrl+F 167 项（v4：编辑菜单/工具栏按钮/放大镜图标/快捷键、文本检测/纯图片提示/高亮/上下条定位并只勾命中页/全局 Esc/命令行启动/旋转与涂黑联动）
.\.venv\Scripts\python.exe tests\verify_v4_undo_root.py      # 撤销根 47 项（v4：首次打开不入撤销栈、撤销停在刚打开时、追加可撤销、关/换文档后新根）
.\.venv\Scripts\python.exe tests\verify_v4_scaling.py       # 界面缩放 153 项（v4，真实桌面 QT_SCALE_FACTOR 100%~200% 五档：窗口/工具栏自适应/搜索条/标密条/状态栏/对话框不出屏）
.\.venv\Scripts\python.exe tests\verify_v5_form.py           # 填写表单 107 项（v5：18 个控件识别/中文与多行回填/嵌入子集字体/渲染墨迹/二次改新字/导出保留控件/撤销重做/带表单涂黑撤销/界面内联输入/复选框点选/Enter·Tab 跳转/Esc/还原/应用/保存自动应用/双击含表单页进入填写且不进涂黑/普通 PDF 双击无动作/涂黑仅从工具栏菜单进入）
.\.venv\Scripts\python.exe tests\shot_v4_search.py           # 搜索界面截图（真实桌面）
.\.venv\Scripts\python.exe tests\shot_v5_form.py             # 填写表单界面截图（真实桌面）
```

样张由 `tests\make_samples.py` 生成；README 截图由 `tests\make_readme_shots.py` 生成（需真实桌面，不能设 `QT_QPA_PLATFORM=offscreen`，否则字体库不加载）。

## 目录结构

```
PDFModify/
├─ src/main.py                 入口（--smoke 自检、--exit-after 测速、命令行传入 PDF）
├─ src/pdfmodify/
│  ├─ pdfcore.py               唯一接触 PyMuPDF 的层：渲染 / 真涂黑 / 表单读取与中文回填 / 拼版 / 拆分 / 加密 / 文本检测与搜索
│  ├─ search.py                搜索逻辑：文本检测缓存、逐页匹配、视觉坐标→显示坐标换算
│  ├─ canvas.py                页面网格画布：流式布局、缩放、框选、拖放、标密交互、搜索高亮层、表单内联编辑层
│  ├─ pageitem.py              页面图元 + 标密框（8 手柄缩放）+ 来源色背板 + 表单复选框覆盖层
│  ├─ model.py / render.py     页面模型与撤销栈（含整份文档快照撤销） / 位图缓存（按缩放档位分桶）
│  ├─ templates.py             拼版模板 + 拆分模板（JSON 读写、几何计算）
│  ├─ fileassoc.py             .pdf 文件关联（只写 HKCU，可一键还原）
│  ├─ dialogs.py               保存、拼版、拆分、密码输入
│  ├─ mainwindow.py            工具栏、菜单、状态栏、脏标记、关闭提示
│  ├─ icons.py / theme.py      矢量图标 / 深浅两套配色
│  └─ smoke.py                 打包态自检
├─ config/                     默认模板与设置（运行时会写在程序目录）
├─ assets/                     图标（ICO + 各尺寸 PNG）
├─ icon/app_icon.png           图标锚点大图
├─ scripts/make_icon.py        锚点图 → 多尺寸 ICO
├─ tests/                      自检脚本、样张、截图脚本
├─ build.py                    PyInstaller 打包
└─ docs/                       截图与开发笔记
```

## 已知边界

- 只做页面级改动（排序、旋转、删除、提取、标密、拼版、拆分、打印）和 AcroForm 表单填写，不编辑页面里已有的正文文字，也不插入空白页。
- 填写表单目前支持**文本域（单行/多行）和复选框**；单选按钮、下拉框/列表框、签名域、密码域、组合域等其它控件类型会跳过不处理（打开仍可正常浏览/导出，原控件保留）。原稿里字段的 `/Rect` 颠倒、默认字体缺简体字形这类问题会在回填时顺手修正；中文外观依赖系统自带字体（优先黑体 `simhei.ttf`，其次等线/微软雅黑/宋体/楷体/仿宋），用字子集化后嵌入，所以只给文档加十几 KB。
- 搜索只查 PDF 的**文本层**：扫描件/图片里的文字（没有文本层的纯图片 PDF）搜不到，程序会直接提示「纯图片 PDF…不支持搜索」，需要先自行 OCR 出文本层再搜。
- 拆分层是按矩形硬裁的：正好压在切线上的字会被一分为二，想让重叠区盖住边界上的文字，把重合度调大即可。
- 文件关联只改当前用户的设置（HKCU），不需要管理员权限；如果系统里其它软件把 .pdf 默认程序抢了回去，菜单会自动显示回「未关联」，再点一下即可。
- 极少数带复杂透明蒙版或特殊字体的 PDF，涂黑后若仍有残留，程序会在状态栏提示并栅格化兜底。
- 仅支持 Windows 10 / 11。

## 许可

[MIT](LICENSE)