"""打包脚本：PyInstaller 目录版 + 单文件版，自动生成图标、配置目录、使用说明。

用法：
    .venv\\Scripts\\python.exe build.py            # 打包两个版本
    .venv\\Scripts\\python.exe build.py --onedir   # 只打目录版
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "src")
ASSETS = os.path.join(ROOT, "assets")
BUILD = os.path.join(ROOT, "build_out")
DIST = os.path.join(ROOT, "dist")
DELIVERY = os.path.join(ROOT, "delivery")
ICON = os.path.join(ASSETS, "app.ico")
PY = sys.executable

EXCLUDES = [
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtQuick3D",
    "PySide6.QtNetwork", "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDBus",
    "PySide6.QtSvg", "PySide6.QtXml", "PySide6.QtConcurrent", "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets", "PySide6.QtMultimedia", "PySide6.QtWebEngineCore",
    "tkinter", "unittest", "pydoc_data", "test", "lib2to3", "xmlrpc", "pdb",
    "PIL", "pillow",
]

README = """PDFModify —— 简易 PDF 修改工具（绿色版，免安装）
=====================================================

运行
----
双击 PDFModify.exe 即可。所有文件都在这个目录里，删掉目录就是卸载。
  PDFModify.exe      主程序
  _internal\\         程序依赖（目录版才有，别删）
  config\\            配置文件（可以直接用记事本改）
    templates.json        拼版模板
    split_templates.json  拆分模板（保存过拆分模板后才会生成）
    settings.json         初始缩放、窗口位置、标注选项等（深浅色不在这里，自动跟随系统）

基本用法（所有操作都在中间的页面区里做）
----------------------------------------
工具栏按钮都是“图标在上、短文字在下”，分组用竖线隔开：打开 保存 打印｜查找｜删页 提取 拼版 拆页 填表 涂黑 标注｜左转 右转｜缩小 放大 适合；菜单里保留完整名称，100%~200% 显示缩放下都能完整显示。
「文件」菜单只保留 打开 / 保存/导出 / 打印 / 关闭当前文档 / 关联 PDF / 退出；提取、拼版、拆分页面统一从工具栏按钮进入（快捷键 Ctrl+E / Ctrl+M / Ctrl+Shift+M 照常可用），文件菜单不再重复列出。
多页时每页顶部页外有勾选框（勾选=选中该页），勾选框右侧显示该页页码“第 N 页”；页码随页序重排/增删自动更新，字号固定不随缩放变形，不压在页面内容上。
1. 拖入一个或多个 PDF，按拖入顺序接在现有页后面。
   已经打开文档时再拖入，页与页之间、第一页之前、最后一页之后都会出现一条
   亮色竖线，把鼠标停在你想插入的位置松手，新页面就插在那儿。
   同时打开了多个文档时，每页背面会带一圈浅色，同一个文档同一种颜色，
   一眼就能看出哪些页来自哪个文件（只有一个文档时不染色）。
   注意：菜单「打开」和 Ctrl+O 是"换一个文档"——会先关掉当前文档再打开新的；
   要把别的文件并进来，直接拖进窗口。
2. 浏览：
   Ctrl + 鼠标滚轮 缩放；缩到能看见多页时，每页**页面外面的左上角**出现勾选框。
   普通滚轮 上下滚屏；Shift + 滚轮 左右滚；按住鼠标中键拖动平移
   （按住时鼠标会变成抓手，松开恢复）。
   放大到很大时，看得见的那一块会按屏幕像素重新渲染，文字和线条不会糊
   （图片本身分辨率不够的除外，那是原图就那么大）。
3. 选择：点页面 = 只选它；Ctrl + 点 = 加减选；Shift + 点 = 连选；
   空白处拖框 = 框选；勾选框 = 打勾选择。
4. 排序：按住选中的页面往别处拖，页与页之间会出现一条亮色竖线，松手即插入。
5. 旋转：Ctrl+R 右转 90°，Ctrl+Shift+R 左转 90°（对选中的所有页生效）。
   旋转时已经画好的预览图会继续显示，不会闪成空白；标记密文模式下已经拉好的框
   会跟着页面一起转（框里压住的内容不变）。
6. 删除：Delete 键（Ctrl+Z 可撤销）。
7. 标记密文（涂黑）：Ctrl+B，或从工具栏「标记密文」/「编辑 → 标记密文(涂黑)」进入
   （双击页面不再进入涂黑）。进入时保持你当前的缩放和滚动位置，
   不会把视野跳走。
   拖出一个框 → 框内拖动可移动、拖边角可缩放、Delete 删除选中框。
   标密条上显示"已标 N 处"，点"应用涂黑"才真正写入。
   涂黑是真删除：该区域的文字、图形、位图像素都会被抹掉，再盖上黑块，
   复制文本或提取内容都拿不到原文。应用后可用 Ctrl+Z 撤销。
8. 填写表单：Ctrl+T，或工具栏「填写表单」/「编辑 → 填写表单」进入（当前文档里
   有 PDF 表单控件时才可用；和标记密文互斥）。有可填表单的 PDF 在浏览时
   直接双击页面也能进入填写模式（没有表单的 PDF 双击无动作；涂黑不会因双击触发）。
   进入后，PDF 里的文本域原位变成输入框（多行的出差事由等变成多行输入框），
   复选框变成可点击的小方框——悬停鼠标变手型，点一下打勾/取消。
   底部表单条实时显示"可填 N 项 · 已改 M 项"：
     · 直接点字段输入即可，支持中文、数字和换行；Enter/Tab 跳到下一项，
       Shift+Tab 上一项，多行框里 Ctrl+Enter 也算下一项；Esc 放弃未应用的输入并退出；
     · 「还原修改」丢弃这次填的内容，恢复成 PDF 里的原值；
     · 「应用填写」把改过的项写成真正的 PDF 表单值并刷新页面（Ctrl+Z 可整步撤销）。
   原 PDF 自带的自动计算字段（如差旅报销单示例的「合计」= 上方几项费用之和）会在输入
   费用时实时自动重算，不用手动算；导出的 PDF 也会保留计算脚本，在 Acrobat 等
   支持 PDF 表单 JS 的阅读器里继续自动计算。填写时的输入框是不透明白底，不会把
   原表单默认的「¥ 0.00」等旧外观透出来叠在填写的数字下面。
   中文会用系统黑体等按实际用到的字切成很小的子集字体嵌进 PDF，所以其它阅读器
   （Acrobat / Edge / WPS / 浏览器）打开也能正常显示中文、还能继续编辑；
   保存/导出（Ctrl+S）会保留表单控件和已填的值，填写过程中按 Ctrl+S 会先自动应用。
   目前支持文本域（单行/多行）和复选框；单选按钮、下拉框、签名域等其它控件类型会跳过。
9. 标注（V5.2 新增，浮在原 PDF 内容上方；V5.3 支持选中后编辑）：工具栏「标注」或「编辑 → 标注」进入（不设快捷键）
   （与填写表单、涂黑互斥）。工具栏「标注」紧跟在「涂黑」后同一栏；进入后工具栏下方出现标注条：
   形状：矩形 / 椭圆 / 箭头 / 文本 4 种；颜色：红（默认）/ 橙 / 黄 / 绿 / 青 / 蓝 / 紫 / 品红 / 黑 / 灰；
   粗细：横向滑条拖动，或在右侧数字框直接输入（0.5~20 pt；文本字号 = 粗细×4，默认 3 pt→12 pt）。
   选好形状后在页面上拖画矩形/椭圆/箭头；文本是点一下要写的位置，出现多行输入框直接打字，
   Enter 换行、Ctrl+Enter 确认、Esc 取消（点击别处也会确认）；输入框随行数自动增高。
   点已有标注可选中，按住拖动可移动（限制在当前页内），
   Delete / Backspace 删除选中的标注；标注模式下 Ctrl+Z 先撤销最后一条未应用的标注。
   选中标注后，标注条下方会出现“属性编辑条”：
     · 改颜色 / 粗细：直接用标注条上的色块和粗细滑条/数字框，改的是选中的那一条，并记为下次默认；
     · 旋转：拖属性编辑条里的旋转滑条或输入 0~359°；也可以直接拖画布上方的圆形旋转手柄；
     · 缩放：矩形/椭圆选中后有 8 个白色小方块手柄，拖它们缩放（旋转后也能沿自身方向缩放）；
       箭头选中后两端各有一个端点手柄，拖动即可改起点/终点；
     · 改文字：选中文本后可在属性编辑条「内容」框里直接改；也可以双击页面上的文字，
       或按 F2，弹出预填原文字的输入框（改的是同一条标注，不会新增；清空或 Esc 视为取消）；
     · 「完成编辑」或点页面空白处取消选中，形状下拉恢复可用，继续画新标注。
   标注条右边三个按钮：「清除标注」丢弃本次未应用的标注；「应用标注」把标注写成独立的矢量叠加层
   （浮在原 PDF 上方，不删改原文字、图片、表单控件；应用后 Ctrl+Z 可撤销）；「退出标注」回浏览。
   标注条左侧显示「编辑矩形 · 已标 N 处」/「标注 · 已标 N 处」。保存 / 打印 / 提取 / 拼版 / 拆分前会自动先应用未应用的标注。
   上次选的形状、颜色、粗细会写进 config\settings.json（annot_shape / annot_color / annot_width），
   下次启动自动恢复；配置写坏了会回退到 矩形 / 红色#E53935 / 3 pt。
   旋转页面时标注跟着转（矩形/椭圆/箭头保持自身旋转角，文本同步转朝向）；删除页时该页未应用的标注一起清掉。
   旋转后的标注在画布与导出的 PDF 中朝向一致（矩形/椭圆/箭头按旋转后几何绘制，文本按旋转角写出）。
   画布文本字号、行距与旋转中心按导出 PDF 的像素/基线口径统一：旋转文本不再跑位；
   即使源 PDF 页面本身带 /Rotate（扫描件常见 90°/180°/270°），应用标注的落点与朝向也与画布一致。
10. 提取：选中若干页 → Ctrl+E，单独存成一个 PDF。
11. 拼版：Ctrl+M，把多页缩小后排到一张纸上（模板在 config\\templates.json）。
   选中一个模板，下面的参数会自动填好：纸张、方向、列数、行数、外边距、
   格子间距、填充顺序、是否自动旋转。按需要改，改完可以：
     · 「保存到模板」把参数写回当前模板，下次打开还是这套；
     · 「另存为新模板…」存成一个新模板，名字默认就是"未命名"；
     · 「还原」放弃改动，回到模板保存时的参数。
   内置模板只有一个：发票 2×2，A4 横向（842×595pt），每张放 4 页。
   默认"在当前位置替换原页"，也可以另存为新文件。
12. 拆分页面：Ctrl+Shift+M，拼版的反向——把一页按行列切成多张。
    模板和拼版同构：列数、行数、外边距、格子间距，另外多了"重合度"（横/纵，毫米，默认各 5mm）：
    重合度 = 相邻两张实际共享的宽度，0 就是不重叠、直接按格子均分；
    调大一点，边界上的文字/表格线就会同时出现在相邻两张里，拼回去不会缺。
    和拼版一样：选中模板自动回填参数，可「保存到模板」「另存为新模板…」「还原」，
    模板存在 config\\split_templates.json。切出来的是矢量页，文字仍可复制；
    可以"在当前位置替换原页"（Ctrl+Z 可撤销），也可以"单独另存为新 PDF 文件"。
13. 打印：Ctrl+P，弹出系统打印对话框；有选中页就打选中页，没选中打全部。每页按纸张比例居中适配，页面旋转一并保留。
14. 查找 / 搜索：Ctrl+F，或点工具栏的放大镜「查找」按钮，或「编辑 → 查找」（三处等价）。
    打开后工具栏正下方弹出搜索条。
    · 只要有任何一页含文字：显示搜索框 + 「上一条」「下一条」+「当前 / 总数」。
      边输入边高亮所有命中（黄色），当前项橙色描边并自动滚动到眼前；
      「下一条」/「上一条」（或输入框里 Enter / Shift+Enter）循环跳转；
      定位到哪一处，页面外的复选框（checkbox）就只勾选它所在的那一页，其他页自动取消勾选；
      新搜索落到第一处结果时同样只勾命中页；旋转/涂黑等后台刷新不会打乱你已有的勾选；
      支持中文和英文，不区分大小写，同一页多处会逐处走；
      旋转页面、排序、涂黑/撤销涂黑之后高亮自动跟着刷新；
      Esc 收起搜索条并清掉高亮——只要搜索条开着，焦点在画布、按钮或工具栏上按 Esc 都会关闭
      （和标密模式叠加时，第一次 Esc 先关搜索条，再按一次才退出标密）；再次 Ctrl+F 沿用上次关键词。
    · 整份文件每一页都是图片（扫描件、没有文本层）：同一位置直接提示
      「纯图片 PDF：所有页面都没有文字，不支持搜索」，不显示搜索框。
15. 关联 PDF 打开：在「文件」菜单里，显示"关联 PDF 打开（未关联）"。
    点一下，系统就用本程序打开 .pdf（只改当前用户的设置，不需要管理员权限）；
    关联成功后菜单变成"PDF 已关联本程序（点击取消关联）"，再点一下就取消并还原原来的默认程序。
    不弹窗、不强制；别的软件把默认程序抢回去时，菜单会自动显示回"未关联"。
16. 保存：Ctrl+S，可同时设置"打开密钥"和"编辑密钥"（都是明文两行输入）。
    只填打开密钥时，程序会自动补一个随机编辑密钥，权限限制才真正生效。
17. 关闭当前文档：Ctrl+W 或「文件 → 关闭当前文档」，回到空白状态（程序不退出）。
    有没导出的改动时会问"保存 / 丢弃 / 取消"。
18. 窗口位置和大小会自动记住，下次打开回到上次的位置（最大化时也是最大化）。
    第一次运行没有记录，窗口会居中。换了显示器导致原位置不在屏幕上时也退回居中，
    不会把窗口扔到看不见的地方。如果上次保存的窗口大小超过当前屏幕可用区
    （比如显示缩放从 100% 调到了 150%），会自动缩到刚好放得下，不会压到任务栏下面。
19. 屏幕缩放 / 高 DPI：界面、图标和页面跟随 Windows 显示缩放（100%~200%）等比放大。
    窗口被拖到另一块缩放比例不同的屏幕后，若超出那块屏幕会自动缩回可用区。
    逻辑宽度变窄时，工具栏自动把带文字的按钮收成纯图标（鼠标悬停仍能看到名称和快捷键），
    所有按钮都直接留在工具栏上，不会被挤进末尾的 » 溢出菜单。
    拼版 / 拆分对话框在高度不够的屏幕上内容区可以上下滚动，「确定」「取消」始终可见。

快捷键
------
Ctrl+O 打开（替换当前文档）   Ctrl+W 关闭当前文档   Ctrl+P 打印   Ctrl+S 保存/导出
Ctrl+E 提取选中页   Ctrl+M 拼版   Ctrl+Shift+M 拆分页面
Ctrl+B 标记密文(涂黑)   Ctrl+T 填写表单   Ctrl+F 查找   Ctrl+R 右转   Ctrl+Shift+R 左转   Del 删除页
Ctrl+Z 撤销      Ctrl+Y 重做         Ctrl+A 全选
Ctrl+滚轮 缩放   Ctrl+0 适合整页   Ctrl+9 适合宽度
F5 重新渲染（某页显示不正常时用，会丢掉预览缓存重画）
搜索框内：Enter 下一条   Shift+Enter 上一条   Esc 关闭搜索（搜索条开着时任意位置按 Esc 均可）
说明：深浅色自动跟随系统（Windows 设置 → 个性化 → 颜色），程序里没有切换菜单，也不用配置。
标记密文（涂黑）只能从工具栏「标记密文」或「编辑」菜单（或 Ctrl+B）进入，双击页面不再进入涂黑。
填写表单：输入框里 Enter / Tab 下一项   Shift+Tab 上一项   Esc 退出（未应用的输入丢弃）。
标注不设快捷键，只能从工具栏「标注」或「编辑」菜单进入（原 Ctrl+Shift+A 已移除）。
标注：文本输入框里 Enter 换行   Ctrl+Enter 确认   Esc 取消   点击别处也会确认   选中标注后 Del / Backspace 删除   标注模式 Ctrl+Z 撤销最后一条。
标注文本支持多行：画布输入框与属性编辑条「内容」框里 Enter 都只换行，不会提前结束输入。
标注编辑：选中标注后点色块/拖粗细滑条改样式，拖属性编辑条或画布圆形手柄旋转，拖白色小方块缩放/箭头端点，
          双击文字或 F2 预填改字，点「完成编辑」或页面空白取消选中。
含可填表单的 PDF：浏览时双击页面进入填写模式；双击不会进入涂黑。
自动计算：原 PDF 里带计算脚本的字段（如「合计」）在输入相关字段时实时重算。
撤销 / 重做 只在「编辑」菜单里（Ctrl+Z / Ctrl+Y），工具栏上没有按钮，避免误点。
撤销的根是"刚打开文档时"：第一次打开文件本身不算一步撤销，Ctrl+Z 最多撤到刚打开时的样子，
不会把打开的文档整个撤掉、回到空白（刚启动软件）的状态；之后再拖入追加的文件可以撤销掉
（退回刚打开的文件）；关闭文档或换开别的文件后，新打开的文档就是新的撤销根。

拼版模板（config\\templates.json）
---------------------------------
每一个模板是一段 JSON，字段都可以直接改（每个模板都显式带纸张大小和方向）：
  name        显示名称
  paper       A3 / A4 / A5 / A6 / B5 / Letter / Legal / Custom（Custom 用 width_mm、height_mm）
  orientation portrait（纵向）/ landscape（横向）
  cols, rows  每张纸上放几列几行
  margin_mm   四周外边距（毫米）
  gap_x_mm    格子之间的横向间距（毫米）
  gap_y_mm    格子之间的纵向间距（毫米）
  order       row_major 横向填充 / col_major 纵向填充 / row_major_rtl / col_major_btt
  draw_border 是否画格子边框（true/false）
  auto_rotate 源页方向和格子不合时是否自动转 90° 填满（true/false）

内置示例：发票 2×2，A4 横向，外边距 8mm，格间距 5mm
  {"id":"invoice_2x2","name":"发票 2×2","paper":"A4","orientation":"landscape",
   "cols":2,"rows":2,"margin_mm":8,"gap_x_mm":5,"gap_y_mm":5,
   "fit":"contain","order":"row_major","draw_border":false,"auto_rotate":true}

改完保存，重新打开"拼版"对话框即可生效。
（也可以直接在拼版对话框里改参数，然后「保存到模板」或「另存为新模板」。）

说明
----
- 只支持 Windows 10 / 11。
- PDF 由 MuPDF 渲染与改写，扫描件、带旋转的页面、带打开密码的文件都能处理。
- 打开带密码的 PDF 时会提示输入打开密码。
- 填写表单支持 AcroForm 文本域（单行/多行）和复选框，中文外观用系统字体子集嵌入；
  单选按钮、下拉框/列表框、签名域、密码域等其它控件类型暂不支持填写（原样保留）。
"""


def ensure_icon() -> None:
    """准备图标：以 icon\\app_icon.png 锚点大图为源，生成 assets\\app.ico + 各尺寸 PNG。

    重生成条件：ICO/分尺寸 PNG 缺失，或锚点图、make_icon.py 比已生成的东西新。
    没有锚点图时退回老的矢量导出脚本（offscreen 字体库不加载，不能在那画字）。
    """
    os.makedirs(ASSETS, exist_ok=True)
    anchor = os.path.join(ROOT, "icon", "app_icon.png")
    maker = os.path.join(ROOT, "scripts", "make_icon.py")
    if not os.path.isfile(anchor):
        if not os.path.isfile(ICON):
            subprocess.run([PY, os.path.join(ROOT, "scripts", "export_icon.py")], check=True)
        return

    frames = [os.path.join(ASSETS, f"app_icon_{s}.png")
              for s in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)]
    stale = not os.path.isfile(ICON) or not all(os.path.isfile(f) for f in frames)
    if not stale:
        built = os.path.getmtime(ICON)
        stale = max(os.path.getmtime(anchor), os.path.getmtime(maker)) > built
    if stale:
        print("图标：从 icon\\app_icon.png 重新生成 ICO")
        subprocess.run([PY, maker], check=True)


def build(onefile: bool) -> str:
    name = "PDFModify" if not onefile else "PDFModify_single"
    distpath = os.path.join(DIST, name)
    workpath = os.path.join(BUILD, name)
    cmd = [
        PY, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--windowed", "--noupx",
        "--name", "PDFModify",
        "--icon", ICON,
        "--version-file", os.path.join(ASSETS, "version_info.txt"),
        "--distpath", distpath,
        "--workpath", workpath,
        "--specpath", workpath,
        "--paths", SRC,
        "--add-data", f"{ASSETS}{os.pathsep}assets",
        "--onefile" if onefile else "--onedir",
    ]
    for module in EXCLUDES:
        cmd += ["--exclude-module", module]
    cmd.append(os.path.join(SRC, "main.py"))
    print(" ".join(cmd))
    started = time.time()
    subprocess.run(cmd, check=True)
    print(f"PyInstaller 完成，用时 {time.time() - started:.1f}s")
    return distpath


def stage_onedir(distpath: str, target: str) -> None:
    if os.path.isdir(target):
        shutil.rmtree(target, ignore_errors=True)
    os.makedirs(target, exist_ok=True)
    source = os.path.join(distpath, "PDFModify")
    for item in os.listdir(source):
        src = os.path.join(source, item)
        dst = os.path.join(target, item)
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst)
    trim_payload(target)
    _write_extras(target)


def stage_single(distpath: str, target: str) -> None:
    if os.path.isdir(target):
        shutil.rmtree(target, ignore_errors=True)
    os.makedirs(target, exist_ok=True)
    shutil.copy2(os.path.join(distpath, "PDFModify.exe"), os.path.join(target, "PDFModify.exe"))
    _write_extras(target)


def trim_payload(target: str) -> None:
    """删掉用不到、只占体积和启动时间的东西。"""
    internal = os.path.join(target, "_internal")
    if not os.path.isdir(internal):
        return
    # Qt 自带翻译只留中文（其余语言用不到）
    translations = os.path.join(internal, "PySide6", "translations")
    if os.path.isdir(translations):
        for name in os.listdir(translations):
            if not (name.startswith("qt_zh") or name.startswith("qtbase_zh")):
                path = os.path.join(translations, name)
                if os.path.isdir(path):
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    try:
                        os.remove(path)
                    except OSError:
                        pass
    # 软件 OpenGL 兜底（约 5MB），纯 QtWidgets 用不到
    for junk in ("PySide6/opengl32sw.dll", "PySide6/d3dcompiler_47.dll"):
        path = os.path.join(internal, *junk.split("/"))
        if os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                pass


def _write_extras(target: str) -> None:
    report = os.path.join(target, "smoke_report.txt")
    if os.path.isfile(report):
        os.remove(report)
    config = os.path.join(target, "config")
    os.makedirs(config, exist_ok=True)
    shutil.copy2(os.path.join(ROOT, "config", "templates.json"),
                 os.path.join(config, "templates.json"))
    if not os.path.isfile(os.path.join(config, "settings.json")):
        shutil.copy2(os.path.join(ROOT, "config", "settings.json"),
                     os.path.join(config, "settings.json"))
    with open(os.path.join(target, "使用说明.txt"), "w", encoding="utf-8-sig") as handle:
        handle.write(README)


def dir_size(path: str) -> int:
    total = 0
    for base, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(base, name))
            except OSError:
                pass
    return total


def main() -> None:
    """默认只打目录版（开发/日常都用它，启动最快）；单文件版用 --single 或 --both 才打。"""
    both = "--both" in sys.argv
    only_single = "--single" in sys.argv and not both
    only_onedir = not both and not only_single
    ensure_icon()

    os.makedirs(DELIVERY, exist_ok=True)

    if only_onedir or both:
        dist = build(onefile=False)
        target = os.path.join(DELIVERY, "PDFModify")
        stage_onedir(dist, target)
        print(f"目录版 -> {target}  ({dir_size(target) / 1048576:.1f} MB)")
    if only_single or both:
        dist = build(onefile=True)
        target = os.path.join(DELIVERY, "PDFModify-单文件")
        stage_single(dist, target)
        print(f"单文件版 -> {target}  ({dir_size(target) / 1048576:.1f} MB)")


if __name__ == "__main__":
    main()