"""PDFModify —— 轻量 PDF 拼装 / 拆分 / 标密工具。

包内分层：
    paths / settings / templates   配置层（config 目录，用户可直接用记事本改）
    pdfcore                       唯一接触 PyMuPDF 的一层（渲染、真涂黑、拼版、加密）
    model                         页面模型与撤销栈
    render                        位图缓存与按需渲染调度
    pageitem / canvas             中部页面画布（缩放、选择、拖放、标密框）
    dialogs / mainwindow          界面
"""

__version__ = "7.7.1"
APP_NAME = "PDFModify"
