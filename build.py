"""打包脚本：PyInstaller 目录版（仅目录版发布），自动生成图标、配置目录、使用说明，并打带一级目录的发布 zip。

用法：
    .venv\\Scripts\\python.exe build.py            # 打包目录版 + 生成 delivery\\PDFModify-<版本>-win64.zip
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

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
]  # 注意：Pillow（PIL）现在用于签名 PNG 的透明通道/任意角旋转，不能再排除

README = """PDFModify —— 高效 PDF 修改工具（绿色版，免安装）
=====================================================

运行
----
双击 PDFModify.exe 即可（V7 启动提速：目录版热启动约 0.3 秒出窗口，签名图片改为后台懒加载，重装后首次约 0.5~0.9 秒）。所有文件都在这个目录里，删掉目录就是卸载。
  PDFModify.exe      主程序
  _internal\\         程序依赖（目录版才有，别删）
  config\\            配置文件（可以直接用记事本改）
    templates.json        拼版模板
    split_templates.json  拆分模板（保存过拆分模板后才会生成）
    settings.json         初始缩放、窗口位置、标注/水印选项等（深浅色不在这里，自动跟随系统）
  signature\\         签名图片（「编辑 → 设置签名...」添加的带透明通道 PNG 都保存在这里）

基本用法（所有操作都在中间的页面区里做）
----------------------------------------
工具栏按钮都是“图标在上、短文字在下”，分组用竖线隔开：打开 保存 打印｜查找｜删页 提取 拼版 拆页 裁剪｜填表 涂黑 标注 水印｜签名｜左转 右转｜适合；菜单里保留完整名称，100%~200% 显示缩放下都能完整显示（缩小 / 放大保留在“视图”菜单和 Ctrl+- / Ctrl+= 快捷键）。
「文件」菜单只保留 打开 / 保存/导出 / 另存... / 打印 / 关闭当前文档 / 关联 PDF / 退出；提取、拼版、拆分页面统一从工具栏按钮进入（快捷键 Ctrl+E / Ctrl+M / Ctrl+Shift+M 照常可用），文件菜单不再重复列出。
多页时每页顶部页外有勾选框（勾选=选中该页），勾选框右侧显示该页页码“第 N 页”；页码随页序重排/增删自动更新，字号固定不随缩放变形，不压在页面内容上。
1. 拖入一个或多个 PDF 或图片（JPG / PNG / BMP / TIFF），按拖入顺序接在现有页后面。
   拖入时会检查文件真实内容（不只看扩展名）：PDF 必须带有效 %PDF- 文件头，
   图片按实际内容识别格式；损坏或不支持的文件（如 GIF / WebP / 文本改名）会跳过并提示。
   图片只支持拖入，菜单「打开」和命令行仍然只接受 PDF。
   图片会转换成一个（多帧 TIFF 每帧一页）普通 PDF 页面，和 PDF 页一样可排序、旋转、
   裁剪、标注、涂黑、填表、加水印、签名、拼版、拆分、打印、另存 JPG，保存结果一定是 PDF。
   图片页按原 DPI 换算尺寸（无 DPI 或异常 DPI 回退 96 DPI），自动按 EXIF 方向摆正，
   透明 PNG 保留透明通道。
   已经打开文档时再拖入，页与页之间、第一页之前、最后一页之后都会出现一条
   亮色竖线，把鼠标停在你想插入的位置松手，新页面就插在那儿。
   同时打开了多个文档时，每页背面会带一圈浅色，同一个文档同一种颜色，
   一眼就能看出哪些页来自哪个文件（只有一个文档时不染色）。
   所有拖入的图片页统一使用同一种图片色，并在页边画出羽化光晕，和 PDF 来源的实色背板区分；
   图片页不占用 PDF 文档的颜色序号。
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
9. 标注（浮在原 PDF 内容上方，支持选中后编辑）：工具栏「标注」、编辑菜单 → 标注，或浏览模式在页面上右键选第一项「标注」（单独一栏，不设快捷键）
   （与填写表单、涂黑互斥）。工具栏「标注」紧跟在「涂黑」后同一栏；进入后工具栏下方出现标注条：
   形状：矩形 / 椭圆 / 箭头 / 文本 4 种；颜色：红（默认）/ 橙 / 黄 / 绿 / 青 / 蓝 / 紫 / 品红 / 黑 / 灰；
   粗细：横向滑条拖动，或在右侧数字框直接输入（0.5~100 pt；文本字号 = 粗细×4，默认 3 pt→12 pt）。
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
     · 文本样式：选中文本标注后，属性编辑条提供「字体」下拉（本机已安装字体）、B 加粗、I 倾斜。
       在「内容」框里选中部分文字再设置，只改选中的字符（同一段可逐字使用不同字体/粗斜体）；
       不选中文字时作用于整条标注。改字时保留原有逐字样式；导出 PDF 按逐字样式分别嵌入字体子集。
     · 「完成编辑」或点页面空白处取消选中，形状下拉恢复可用，继续画新标注。
   标注条右边三个按钮：「清除标注」丢弃本次未应用的标注；「应用标注」把标注写成独立的矢量标注
   （文本按逐字符字体/加粗/倾斜分别嵌入字体子集；应用后 Ctrl+Z 可撤销，之后仍可继续选中修改）；「退出标注」回浏览。
   标注条左侧显示「编辑矩形 · 已标 N 处」/「标注 · 已标 N 处」。保存 / 打印 / 提取 / 拼版 / 拆分前会自动先应用未应用的标注。
   上次选的形状、颜色、粗细会写进 config\settings.json（annot_shape / annot_color / annot_width），
   下次启动自动恢复；配置写坏了会回退到 矩形 / 红色#E53935 / 3 pt。
   旋转页面时标注跟着转（矩形/椭圆/箭头保持自身旋转角，文本同步转朝向）；删除页时该页未应用的标注一起清掉。
   旋转后的标注在画布与导出的 PDF 中朝向一致（矩形/椭圆/箭头按旋转后几何绘制，文本按旋转角写出）。
   画布文本字号、行距与旋转中心按导出 PDF 的像素/基线口径统一：旋转文本不再跑位；
   即使源 PDF 页面本身带 /Rotate（扫描件常见 90°/180°/270°），应用标注的落点与朝向也与画布一致。
10. 提取：选中若干页 → 工具栏「提取」或 Ctrl+E 打开提取对话框。
    顶部单选模式：单页模式（每页提取为单个文件）/ 整体模式（选中页提取为一整个文件）。
    切换模式时下方「提取位置」自动设为桌面默认：
      单页模式 → 桌面新建 <原文件名>-单页提取-YYYYMMddHHmmss 目录，每页一个 <原文件名>_001.pdf；
      整体模式 → 桌面 <原文件名>-提取-YYYYMMddHHmmss.pdf（选中页合并）。
    「浏览…」可改位置：单页模式选择放到哪个目录（仍按规则新建时间戳子目录），整体模式另存为。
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
    裁剪页面：工具栏「裁剪」（拆页后）或「编辑 → 裁剪页面」进入。当前页四周出现
    Word 风格裁剪框（四角 L 形 + 四边中点短条，不整圈覆盖页面；浅/深色模式自动换反差色），
    框外区域压暗；拖四角/四边手柄调整保留范围，框内拖动可整体移动，最小 12pt 且自动夹在页面内。
    「重置范围」恢复整页，Esc 退出；点「应用裁剪」后只把当前页 CropBox 收窄到框内，
    页面显示与导出尺寸同步变化，其它页不受影响；页面旋转 / 源 PDF 自带 /Rotate 都按显示方向对齐，
    可 Ctrl+Z 撤销 / 重做。裁剪前已放置的签名、标注、涂黑框保持原位置不动，超出部分直接裁掉。
13. 打印预览：Ctrl+P（或工具栏「打印」/「文件 → 打印」）打开打印预览窗口。
    左边按真实纸张比例画出当前这一张纸（白纸、页边距虚线、页面内容的位置和大小），
    滚轮、方向键、PgUp/PgDn 或「上一张 / 下一张」循环翻页；
    右边选打印机、打印范围（全部页 / 选中的页 / 自定义页码，如 1-3,5）、
    纸张（A4 / A3 / A5 / B5 / Letter）、方向（纵向 / 横向）、页边距（0~50mm，默认 10mm）、
    缩放（适合纸张 / 实际大小 100%）、份数（1~99）。
    默认沿用旧习惯：有选中页就打选中页，没选中打全部页；
    每页按可打印区等比居中适配，页面旋转一并保留，点「打印」按 300dpi 输出。
    上次的纸张 / 方向 / 页边距 / 缩放 / 份数记在 config\\settings.json，下次自动沿用；
    系统里没有打印机时仍可预览，打印按钮禁用并提示。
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
    首次保存的默认文件名是「原文件名_修改_YYYYMMDD_HHMMSS.pdf」，例如
    示例文件.pdf → 示例文件_修改_20261227_212020.pdf；已保存过的文档再次保存沿用当前路径。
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
20. 选择文字与复制：浏览模式下把鼠标移到页面文字上，光标会变成大写 I（工字型），
    在空白处是标准箭头，页外勾选框仍是手形。
    · 在文字上按住左键拖动即可选中文字：支持跨行拖动、从后往前反向拖、Shift+点击 延长选区、
      Esc 取消；单击文字会直接选中并保持该字符的高亮（不用拖动，可直接 Ctrl+C）；
      双击文字会选中它所在文本对象（整段 / 整个文本框）的全部文字，多行段落一起选中。
      双击页面空白仍保留原来的「双击页面进入填写表单」行为。
    · Ctrl+C / Ctrl+Insert，或右键选区选「复制」，可复制选中的文字。
      复制只写入纯文本（剪贴板只有 text/plain，不带 HTML、字体、颜色等任何格式），中文按 Unicode 写入。
    · 在页面空白处右键还能「全选本页文字」「取消选择」。
    · 按住 Alt 时鼠标光标仍保持大写 I 形，按住左键拖动改为矩形框选：只选中矩形框
      实际覆盖到的字符（类似 Word 列选择，不会把整行/整个文本块扩选），适合在表格、
      分栏中只选左侧或纵向一部分文字；Ctrl+C 或右键「复制」按阅读顺序复制为纯文本。
    · 纯图片 / 扫描件没有文字层，鼠标保持箭头且拖不出选区；进入涂黑 / 标注 / 填写 / 裁剪模式时文字选区自动清除；
      在页面空白处拖动仍然按原来的方式调整页序。
21. 文本块在位编辑（V8）：浏览模式下选中文字（整个文本块、或其中一部分都行），
    在选区上点右键，菜单里「复制」后面新增「编辑」。点「编辑」后，选区所在的整个
    文本块上会直接盖出一个与块位置、字号相称的编辑框（原来的文字、字号、颜色就是底稿），
    直接在框里删字、改字、加字、换行即可——这就是对原 PDF 文本块的原位改写。
    · 编辑单位是「文本块」（一个段落 / 一个独立文本对象）：只选中其中一部分文字，
      编辑框里也会带出整块文字，并自动把刚才选中的那部分先选中，方便直接改写或删除。
    · Ctrl+Enter（或小键盘 Enter + Ctrl）应用；Esc 取消；点击编辑框以外的地方也会应用。
      清空全部文字后按 Ctrl+Enter = 删除整个文本块的文字；只是清空后点到别处则按取消处理，
      不会误删整块（状态栏会提示）。滚轮滚屏/缩放、切换工具模式、旋转页面会自动结束编辑。
    · 应用后按原文本块的位置、基线、字号、颜色、对齐方式把新文字写回 PDF：
      原块的旧文字被真正移除（不是盖一层白块），可以删内容也可以加内容（支持多行，
      多行沿用原行距）；页面里的图片、矢量图形、其它文字和表单控件原样保留。
    · 字体：纯西文且原字体是 Helvetica / Times / Courier 等标准字体时直接用内置字体；
      中文或其它字体按原字形风格用系统字体（微软雅黑 / 宋体 / 黑体等）按用字裁子集嵌入，
      文件只增大十几 KB。编辑后整个文本块统一按原块的主样式（主字号/主颜色/主字体风格）重排。
    · 选区跨了多个文本块、竖排/旋转文字块、或还有未应用的标注/签名时，「编辑」置灰并提示原因；
      扫描页/纯图片页没有文字层，不能编辑。每次编辑记一步 Ctrl+Z 撤销，Ctrl+S 保存前会先应用。
22. 签名：「编辑」菜单最下方（分隔线后）新增「设置签名...」，
    打开签名管理对话框：下拉框直接带缩略图展示签名目录里的每一张 PNG（按文件名升序排列）。
    点「添加签名...」选择一张带透明通道（alpha）的 PNG 图片，通过校验后自动复制保存到
    程序目录下的 signature 文件夹（同名同内容复用；同名不同内容自动改名 名字_2.png，不覆盖）；
    不带透明通道的 PNG / 非 PNG 会被拒绝并提示。「移除」可删除选中签名（只删 signature 目录里的副本）。
    可设置多张签名，每张对应 signature 目录里的一张 PNG；
    浏览模式下工具栏「标注」后新增单独一栏「签名」：
    · 未打开任何 PDF 页面、未设置签名、或处于非浏览模式（含裁剪模式）时，工具栏「签名」按钮置灰不可用，
      也不会出现多签名下拉 combobox；只有打开页面、处于浏览模式且已设置至少一张签名时才可用/出现下拉；
    · 只有一张签名时，点击直接把该签名放到当前页面的正中央；
    · 设置多张签名时，点击弹出下拉层，内置带图片缩略图的组合框（按 PNG 文件名升序显示，
      中文按拼音、数字按数值），选中哪张就把哪张放到当前页面的正中央。
    当前页面按视图正在看的那一页确定（当前页完整可见时优先当前页）；仅浏览模式可用。
    在浏览模式下，页面右键菜单最下方（分隔线后）同样有「签名」：
    · 未设置签名时置灰不可用；
    · 只有一张签名时，点击「签名」直接把该 PNG 放到鼠标所在位置；
    · 设置多张签名时，「签名」带下级菜单，按 PNG 文件名（不带 .png）列出每张签名，点哪张就置入哪张。
    置入的签名默认保持原图比例、限制在页面内。
    · 置入后可拖动移动、拖四角/边手柄等比例缩放（默认锁定原图横纵比例，按住 Shift 自由缩放）、
      拖上方圆形手柄旋转；Del 删除选中签名，Esc 取消选中；
      页面旋转时未应用的签名会跟着一起转；可放多个签名，也可「清除签名」全部放弃。
      大幅面页面上放大签名后再点应用也不会闪退。
    · 置入后工具栏下方出现签名条，点「应用签名」才真正写入 PDF（保留透明背景，叠加在原内容上方，
      应用后 Ctrl+Z 可撤销）；还有未应用签名时，保存 / 打印 / 提取 / 拼版 / 拆分前会提示先应用。
    · 置入过签名的文件在点「应用签名」时会自动生成一个编辑密码（形如 Sig-XXXXXXXXXX，状态栏会显示），
      保存时自动填入保存对话框的「编辑密钥」并随 PDF 以 AES-256 加密保存；即使清空编辑密钥也会自动补回，
      只设编辑密钥时打开文件不需要密码、修改需要该编辑密钥。
23. 另存为 JPG：「文件 → 另存...」（只在文件菜单里，保存和打印之间；工具栏没有按钮）。
    把页面按所选 DPI 导出成 JPG 图片：有选中页只导出选中页，没有选中导出全部页
    （打开文件后默认选中第 1 页，对话框顶部会提示"已选中 N 页 / 共 M 页：只导出选中页"）。
    导出的是当前文档状态：已应用的涂黑 / 裁剪 / 标注 / 签名 / 旋转 / 删页 / 排序都生效。
    · 导出目录：对话框里默认就是桌面（可点「浏览…」改选）；确定后在所选目录下新建
      "<原文件名>_导出_YYYYMMDDHHmmss" 子目录（如 合同_导出_20261228153045），JPG 全放进去；
      同一秒重名时自动加 _2、_3，不会覆盖上一次的导出。
    · 文件名：<原文件名>_001.jpg，页码补零位数按当前文档总页数（至少 3 位，1000 页及以上 4 位）；
      只导出选中页时保留原页码（如只导出第 2 页 → 原文件名_002.jpg）。
    · 分辨率（DPI）：下拉 72 / 96 / 150 / 300 / 600 / 1200，也可直接输入 36–1200 的整数，默认 300。
      像素尺寸 = 页面尺寸 × DPI / 72（A4 300 DPI 约 2481×3508 像素）；DPI 翻倍像素数就是 4 倍，
      对话框会实时显示像素尺寸，超过 600 DPI 会提示文件很大；单页超过约 4 亿像素会提示降低 DPI。
    · JPEG 质量：100 最高 / 90 标准 / 75 小体积（默认 90）；DPI 与质量会记进 config\settings.json，
      下次打开沿用；导出目录每次默认回桌面，不记忆。
    · 导出过程有进度条可取消；取消时一张都没写出来会顺手删掉刚建的空目录。
24. 文字水印：工具栏「水印」（紧跟「标注」且同一栏）或「编辑 → 水印」打开水印设置对话框。
    · 水印文本：多行输入框（每行叠成一块水印），默认「内部资料」。
    · 颜色：默认灰色 #808080（RGB 128,128,128，水印最常用的中灰，配合透明度压淡）；
      点颜色按钮可自选任意颜色。
    · 透明度默认 25%、倾斜角度默认 -45°（左下→右上斜向）、密度默认 50%（10 稀疏~100 密集）、
      字号默认 36 pt、默认粗体；可勾选加粗，也可点「恢复默认」一键还原。
    · 对话框右侧有实时预览，和实际写入用同一套铺满排版。
    · 应用范围默认：有选中页时「仅选中页」，未选页/全选时「全部页面」；上次选择的
      全部/仅选中页会写回 watermark_scope，下次打开自动恢复。
    · 点「应用水印」后对话框直接关闭，主窗口同步一次性完成全部页面的水印（不弹进度条、
      没有取消按钮；页面较多时会短暂卡住界面）；任意一页失败会整体回滚，原文档保持不变。
    · 完成后以矢量文字 + 透明通道叠加到页面最上方，原正文清晰可读，
      旋转页和裁剪页同样按页面显示方向铺满；多页/多文档一步 Ctrl+Z 可整体撤销。
    · 页面框（MediaBox/CropBox）不规范的空白页、扫描排版页也能正常加水印：无法临时
      展开 CropBox 时自动按当前可见页直接贴图，不改原页面的 MediaBox/CropBox。
    · 所有参数（含应用范围）改过（点应用或取消关闭都算）会写进 config\\settings.json 的
      watermark_* 项，下次打开自动恢复；水印模块、参数与预览控件都是懒加载，不点「水印」不会加载。
    · 和裁剪/填表/涂黑/标注/签名互斥：这些工具有未应用内容时水印入口置灰并提示。
25. 拖入图片（JPG / PNG / BMP / TIFF）：只支持从窗口或画布拖入，菜单打开/命令行仍只支持 PDF。
    · 真实格式校验：先检查 %PDF- 文件头识别 PDF，否则用 Pillow 按内容识别图片格式；
      扩展名与实际内容不符时按内容处理（例如 PNG 改名 .pdf 会按图片处理，文本改名 .png 会被拒绝）。
    · 支持单页 JPEG / PNG / BMP / TIFF 以及多帧 TIFF（每一帧生成一页）；GIF、WebP 等其它格式不支持。
    · 尺寸换算：按图片 DPI 换算为 pt（96 DPI 时 600×400px → 450×300pt）；DPI 缺失或不在
      24–2400 合理范围时回退 96 DPI；EXIF Orientation 自动摆正；透明 PNG 保留透明通道。
    · 拖入后就是普通 PDF 页面：旋转、裁剪、标注、涂黑、填表、水印、签名、排序、删页、提取、
      拼版、拆分、打印、另存 JPG 全部可用；保存/提取的结果一律是 PDF 文件。
    · 图片页统一用一种颜色背板并带羽化边缘，不参与 PDF 多文档来源配色；多张图片也同色同羽化。
    · 一次拖入里混有非法/损坏文件时，逐个列出原因并跳过，合法的 PDF/图片照常导入。

快捷键
------
Ctrl+O 打开（替换当前文档）   Ctrl+W 关闭当前文档   Ctrl+P 打印预览   Ctrl+S 保存/导出
Ctrl+C 复制选中的页面文字（仅纯文本）   Ctrl+Insert 同上   Alt+左键拖动 矩形框选文字（只选框内字符）
文本块在位编辑：选中文字后右键选「编辑」，直接在原文本块上改字；Ctrl+Enter 应用   Esc 取消   点击别处也会应用
Ctrl+E 提取选中页   Ctrl+M 拼版   Ctrl+Shift+M 拆分页面
Ctrl+B 标记密文(涂黑)   Ctrl+T 填写表单   Ctrl+F 查找   Ctrl+R 右转   Ctrl+Shift+R 左转   Del 删除页
Ctrl+Z 撤销      Ctrl+Y 重做         Ctrl+A 全选
Ctrl+滚轮 缩放   Ctrl+0 适合整页   Ctrl+9 适合宽度
F5 重新渲染（某页显示不正常时用，会丢掉预览缓存重画）
搜索框内：Enter 下一条   Shift+Enter 上一条   Esc 关闭搜索（搜索条开着时任意位置按 Esc 均可）
说明：深浅色自动跟随系统（Windows 设置 → 个性化 → 颜色），程序里没有切换菜单，也不用配置。
标记密文（涂黑）只能从工具栏「标记密文」或「编辑」菜单（或 Ctrl+B）进入，双击页面不再进入涂黑。
填写表单：输入框里 Enter / Tab 下一项   Shift+Tab 上一项   Esc 退出（未应用的输入丢弃）。
标注不设快捷键，只能从工具栏「标注」、编辑菜单或页面右键菜单第一项「标注」进入（原 Ctrl+Shift+A 已移除；右键菜单里「标注」单独一栏）。
水印不设快捷键：点工具栏「水印」或「编辑 → 水印」打开设置对话框。
标注：文本输入框里 Enter 换行   Ctrl+Enter 确认   Esc 取消   点击别处也会确认   选中标注后 Del / Backspace 删除   标注模式 Ctrl+Z 撤销最后一条。
标注文本支持多行：画布输入框与属性编辑条「内容」框里 Enter 都只换行，不会提前结束输入。
标注编辑：选中标注后点色块/拖粗细滑条改样式，拖属性编辑条或画布圆形手柄旋转，拖白色小方块缩放/箭头端点，
          双击文字或 F2 预填改字，点「完成编辑」或页面空白取消选中。
标注文字样式：属性编辑条「字体」下拉选本机字体，B 加粗，I 倾斜；在「内容」框里选中部分文字只改这几个字，
          不选文字改整条；同一段标注可逐字符使用不同字体/粗斜体。
关于对话框：点弹窗内任意位置或弹窗外任意位置都直接关闭。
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
- 拖入图片支持 JPG / PNG / BMP / TIFF（含多帧 TIFF），仅用于拖入；菜单打开、命令行启动仍只接受 PDF。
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


def _write_version_info(version: str) -> str:
    """按 __version__ 生成 PyInstaller 版本资源，避免升版本后 exe 属性里的版本号还停在旧值。"""
    nums = [int(x) for x in (version.split(".") + ["0", "0", "0", "0"])[:4]]
    text = open(os.path.join(ASSETS, "version_info.txt"), encoding="utf-8").read()
    quad = ", ".join(str(n) for n in nums)
    dotted = ".".join(str(n) for n in nums)
    text = re.sub(r"filevers=\(\d+, \d+, \d+, \d+\)", f"filevers=({quad})", text)
    text = re.sub(r"prodvers=\(\d+, \d+, \d+, \d+\)", f"prodvers=({quad})", text)
    text = re.sub(r"StringStruct\('FileVersion', '[^']*'\)", f"StringStruct('FileVersion', '{dotted}')", text)
    text = re.sub(r"StringStruct\('ProductVersion', '[^']*'\)", f"StringStruct('ProductVersion', '{dotted}')", text)
    path = os.path.join(BUILD, f"version_info_{version}.txt")
    os.makedirs(BUILD, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    return path


def build(onefile: bool) -> str:
    name = "PDFModify" if not onefile else "PDFModify_single"
    distpath = os.path.join(DIST, name)
    workpath = os.path.join(BUILD, name)
    version_info = _write_version_info(app_version())
    cmd = [
        PY, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--windowed", "--noupx",
        "--name", "PDFModify",
        "--icon", ICON,
        "--version-file", version_info,
        "--distpath", distpath,
        "--workpath", workpath,
        "--specpath", workpath,
        "--paths", SRC,
        "--add-data", f"{ASSETS}{os.pathsep}assets",
        "--onefile" if onefile else "--onedir",
    ]
    for module in EXCLUDES:
        cmd += ["--exclude-module", module]
    # V7：PyMuPDF 改成延迟导入（模块里写的是 LazyModule("fitz")，静态分析看不到 import fitz），
    # 显式告诉 PyInstaller 把它打进去，打开 PDF 时才按需加载
    cmd += ["--hidden-import", "fitz", "--hidden-import", "PIL.Image", "--hidden-import", "PIL.ImageQt",
            "--hidden-import", "PIL.ImageOps", "--hidden-import", "PIL.JpegImagePlugin",
            "--hidden-import", "PIL.PngImagePlugin", "--hidden-import", "PIL.BmpImagePlugin",
            "--hidden-import", "PIL.TiffImagePlugin"]
    # V7.1：mainwindow 里 dialogs / printpreview 也是动态 importlib 懒加载，静态分析同样看不到，
    # 不显式声明的话打包版里「设置签名/保存/打印预览」等会因 ModuleNotFoundError 静默打不开
    cmd += ["--hidden-import", "pdfmodify.dialogs", "--hidden-import", "pdfmodify.printpreview",
            "--hidden-import", "pdfmodify.watermarks"]
    cmd.append(os.path.join(SRC, "main.py"))
    print(" ".join(cmd))
    started = time.time()
    subprocess.run(cmd, check=True)
    print(f"PyInstaller 完成，用时 {time.time() - started:.1f}s")
    return distpath


def _snapshot_user_data(target: str) -> str:
    """打包前暂存用户数据：signature/ 里的签名 PNG 和 config/ 里的个人配置，避免重建目录时被清掉。"""
    if not os.path.isdir(target):
        return ""
    snap = tempfile.mkdtemp(prefix="keep_userdata_", dir=BUILD)
    for name in ("signature", "config"):
        src = os.path.join(target, name)
        if os.path.isdir(src):
            shutil.copytree(src, os.path.join(snap, name), dirs_exist_ok=True)
    return snap


def _restore_user_data(snap: str, target: str) -> None:
    if not snap or not os.path.isdir(snap):
        return
    try:
        for name in ("signature", "config"):
            src = os.path.join(snap, name)
            dst = os.path.join(target, name)
            if os.path.isdir(src):
                shutil.copytree(src, dst, dirs_exist_ok=True)
    finally:
        shutil.rmtree(snap, ignore_errors=True)


def _copy_tree_contents(source: str, dest: str) -> None:
    os.makedirs(dest, exist_ok=True)
    for item in os.listdir(source):
        src = os.path.join(source, item)
        dst = os.path.join(dest, item)
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst)


def stage_onedir(distpath: str, target: str) -> None:
    """先在旁边的临时目录完整生成新目录版，再整体换上去。

    不能先 rmtree 旧目录：用户可能正开着交付版 PDFModify.exe，Windows 会删掉没锁的依赖、
    复制到被锁的 DLL 时失败，把交付目录拆坏。新目录准备完毕后才改名替换，旧目录只做尽力清理
    （还被运行中的进程占用时保留，等下一次打包或用户关闭程序后删）。
    """
    os.makedirs(BUILD, exist_ok=True)
    snap = _snapshot_user_data(target)
    stage = target + ".staging"
    time.sleep(0.05)  # 避免同秒两次打包产生同名备份目录
    if os.path.isdir(stage):
        shutil.rmtree(stage, ignore_errors=True)
    try:
        _copy_tree_contents(os.path.join(distpath, "PDFModify"), stage)
        trim_payload(stage)
        _write_extras(stage)
        _restore_user_data(snap, stage)
        snap = ""
        backup = ""
        if os.path.isdir(target):
            backup = f"{target}.old_{int(time.time() * 1000)}"
            try:
                os.rename(target, backup)
            except OSError as exc:
                raise RuntimeError(
                    f"{target} 正在被使用，请先关闭 PDFModify 再重新打包（现有交付目录未被改动）。"
                ) from exc
        try:
            os.rename(stage, target)
        except OSError:
            if backup and os.path.isdir(backup) and not os.path.isdir(target):
                try:
                    os.rename(backup, target)
                except OSError:
                    pass
            raise
        if backup:
            shutil.rmtree(backup, ignore_errors=True)
    finally:
        if snap:
            _restore_user_data(snap, target)
        if os.path.isdir(stage):
            shutil.rmtree(stage, ignore_errors=True)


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
    os.makedirs(os.path.join(target, "signature"), exist_ok=True)
    # 程序同目录附带 readme.pdf（本软件 README 的 PDF 版，含截图），方便直接打开测试 PDF 文件关联
    shutil.copy2(os.path.join(ROOT, "docs", "readme.pdf"), os.path.join(target, "readme.pdf"))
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


def app_version() -> str:
    """从 src/pdfmodify/__init__.py 读 __version__（不 import 项目，避免启动依赖）。"""
    path = os.path.join(SRC, "pdfmodify", "__init__.py")
    with open(path, "r", encoding="utf-8") as fh:
        match = re.search(r'__version__\s*=\s*"([^"]+)"', fh.read())
    return match.group(1) if match else "0.0.0"


def _default_settings_bytes() -> bytes:
    """发布 zip 内的 config/settings.json 重置为默认值，避免带出本机目录/签名路径等个人配置。"""
    if SRC not in sys.path:
        sys.path.insert(0, SRC)
    from pdfmodify.settings import DEFAULTS
    return json.dumps(dict(DEFAULTS), ensure_ascii=False, indent=2).encode("utf-8")


def make_release_zip(folder: str, version: str) -> str:
    """只发目录版 zip：压缩包内必须有一层顶级目录 PDFModify_V<版本号>，文件都在它下面。

    注意：zip 是给别人/发布用的，signature/ 里的个人签名图片一律不打进包（只保留空目录），
    config/settings.json 也重置为默认值；delivery/PDFModify 本地目录里的签名和配置不受影响。
    """
    top = f"PDFModify_V{version}"
    zip_path = os.path.join(DELIVERY, f"PDFModify-{version}-win64.zip")
    if os.path.exists(zip_path):
        os.remove(zip_path)
    base = os.path.abspath(folder)
    clean_settings = _default_settings_bytes()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr(top + "/signature/", b"")
        for dirpath, dirnames, filenames in os.walk(base):
            rel_dir = os.path.relpath(dirpath, base)
            if rel_dir == "signature" or rel_dir.startswith("signature" + os.sep):
                dirnames[:] = []
                continue
            for name in sorted(filenames):
                if name == "smoke_report.txt" or name.lower().endswith((".old", ".tmp", ".bak")):
                    continue
                full = os.path.join(dirpath, name)
                rel = name if rel_dir == "." else os.path.join(rel_dir, name)
                rel_posix = rel.replace(os.sep, "/")
                if rel_posix.lower().startswith("signature/"):
                    continue
                arc = top + "/" + rel_posix
                if rel_posix == "config/settings.json":
                    zf.writestr(arc, clean_settings)
                else:
                    zf.write(full, arc)
    return zip_path


def main() -> None:
    """只打目录版（启动最快）；单文件 exe 不再构建、不再发布。"""
    if "--single" in sys.argv or "--both" in sys.argv:
        print("单文件 exe 版本已停止构建与发布，只提供目录版。")
        raise SystemExit(2)
    ensure_icon()

    os.makedirs(DELIVERY, exist_ok=True)
    dist = build(onefile=False)
    target = os.path.join(DELIVERY, "PDFModify")
    stage_onedir(dist, target)
    print(f"目录版 -> {target}  ({dir_size(target) / 1048576:.1f} MB)")
    version = app_version()
    zip_path = make_release_zip(target, version)
    print(f"发布 zip -> {zip_path}  ({os.path.getsize(zip_path) / 1048576:.1f} MB，一级目录 PDFModify_V{version}/)")


if __name__ == "__main__":
    main()