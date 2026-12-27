"""V6.5 界面截图：页面裁剪 + Alt 矩形框选文字（全部使用虚构示例 PDF）。

运行：.venv\\Scripts\\python.exe tests\\shot_v6_5.py
输出：docs\\img\\v6_5-crop.png
      docs\\img\\v6_5-crop-applied.png
      docs\\img\\v6_5-alt-select.png
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PySide6.QtCore import QPointF, QRectF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette, system_theme  # noqa: E402

SHOTS = os.path.join(ROOT, "docs", "img")
MSYH = r"C:\Windows\Fonts\msyh.ttc"


def pump(ms: int = 220) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def make_crop_sample(path: str) -> None:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    dark = (0.10, 0.12, 0.16)
    gray = (0.42, 0.45, 0.50)
    accent = (0.18, 0.42, 0.85)
    page.draw_rect(fitz.Rect(0, 0, 595, 8), color=None, fill=accent)
    page.insert_text((56, 64), "示例文件 · 仅用于功能演示", fontname="yh", fontfile=MSYH,
                     fontsize=10.5, color=gray)
    page.insert_text((56, 118), "示例项目验收材料", fontname="yh", fontfile=MSYH,
                     fontsize=26, color=dark)
    page.draw_line((56, 136), (539, 136), color=(0.82, 0.84, 0.88), width=1.2)
    lines = [
        "本文件为页面裁剪功能演示样张，单位、人员、数据均为虚构。",
        "",
        "一、项目概述",
        "    本示例用于展示页面裁剪：进入裁剪模式后拖动四周手柄选择保留范围，",
        "    点击「应用裁剪」后仅保留框内页面，其余页面不受影响。",
        "",
        "二、交付清单",
        "    01  示例需求说明书",
        "    02  示例设计稿",
        "    03  示例测试记录",
        "",
        "三、备注",
        "    裁剪前已放置的签名、标注、涂黑框保持原位置不动。",
    ]
    y = 178
    for line in lines:
        if line:
            page.insert_text((56, y), line, fontname="yh", fontfile=MSYH,
                             fontsize=12.5, color=dark)
        y += 30
    page.draw_rect(fitz.Rect(56, 600, 539, 760), color=(0.84, 0.86, 0.90),
                   fill=(0.97, 0.98, 0.99), width=0.8)
    page.insert_text((72, 635), "示例附属信息（裁剪后可去除）", fontname="yh",
                     fontfile=MSYH, fontsize=12, color=gray)
    page.insert_text((72, 670), "编号：DEMO-2026-001", fontname="yh", fontfile=MSYH,
                     fontsize=11, color=gray)
    page.insert_text((72, 702), "说明：此区域为虚构示例内容", fontname="yh", fontfile=MSYH,
                     fontsize=11, color=gray)
    doc.save(path)
    doc.close()


def make_table_sample(path: str) -> None:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    dark = (0.10, 0.12, 0.16)
    gray = (0.42, 0.45, 0.50)
    accent = (0.18, 0.42, 0.85)
    page.draw_rect(fitz.Rect(0, 0, 595, 8), color=None, fill=accent)
    page.insert_text((56, 64), "示例文件 · 仅用于功能演示", fontname="yh", fontfile=MSYH,
                     fontsize=10.5, color=gray)
    page.insert_text((56, 118), "示例统计表", fontname="yh", fontfile=MSYH,
                     fontsize=24, color=dark)
    page.draw_line((56, 136), (539, 136), color=(0.82, 0.84, 0.88), width=1.2)

    rows = [
        ("统计数据", "说明描述"),
        ("6 500", "示例项目平均处理量"),
        ("140 K", "一个示例用户一天接收的平均条目数"),
        ("15 K", "示例小信箱容量"),
        ("40 M", "示例大信箱容量"),
        ("18 000 M", "示例公司一天发送出去的平均消息量"),
        ("55 000 M", "示例公司一天接收进来的平均消息量"),
    ]
    left_x, right_x = 76, 280
    y = 190
    row_h = 42
    page.draw_rect(fitz.Rect(56, y - 28, 539, y - 28 + row_h * len(rows)),
                   color=(0.75, 0.78, 0.84), width=1.0)
    for i, (left, right) in enumerate(rows):
        top = y - 28 + i * row_h
        if i:
            page.draw_line((56, top), (539, top), color=(0.84, 0.86, 0.90), width=0.7)
        fontsize = 13.5
        color = dark
        page.insert_text((left_x, top + 27), left, fontname="yh", fontfile=MSYH,
                         fontsize=fontsize, color=color)
        page.insert_text((right_x, top + 27), right, fontname="yh", fontfile=MSYH,
                         fontsize=fontsize, color=color)
    page.insert_text((56, 500), "提示：按住 Alt 拖动鼠标，只选中矩形框覆盖到的字符。",
                     fontname="yh", fontfile=MSYH, fontsize=12, color=gray)
    doc.save(path)
    doc.close()


def save(widget, name: str) -> None:
    os.makedirs(SHOTS, exist_ok=True)
    path = os.path.join(SHOTS, name)
    widget.grab().save(path)
    print("saved", path)


def main() -> int:
    app = QApplication(sys.argv)
    apply_palette(app, system_theme())
    tmp = tempfile.mkdtemp(prefix="pdfmodify_v65_shots_")
    crop_pdf = os.path.join(tmp, "示例文档-裁剪演示.pdf")
    table_pdf = os.path.join(tmp, "示例统计表.pdf")
    make_crop_sample(crop_pdf)
    make_table_sample(table_pdf)

    win = MainWindow(Settings(os.path.join(tmp, "settings.json")))
    win._ask_on_close = False
    win.resize(1360, 900)
    win.show()
    pump(250)
    try:
        # 1) 裁剪模式：Word 风格裁剪框（四角 L 形 + 四边短条，中间留间隙）
        win.open_files([crop_pdf])
        pump(450)
        win.act_fit_page.trigger()
        pump(250)
        win.act_crop.trigger()
        pump(220)
        canvas = win.canvas
        ref = win.model.pages[0]
        canvas.set_crop_rect(QRectF(44, 48, 470, 610))
        pump(260)
        save(win, "v6_5-crop.png")

        # 2) 应用裁剪后的结果（只保留框内区域）
        win.btn_crop_apply.click()
        pump(450)
        save(win, "v6_5-crop-applied.png")

        # 3) Alt 矩形框选：只选中左侧统计列，右侧描述不选
        win.close_document(ask=False)
        pump(150)
        win.open_files([table_pdf])
        pump(450)
        win.act_fit_page.trigger()
        pump(250)
        canvas = win.canvas
        ref = win.model.pages[0]
        page = canvas.items[ref.uid]
        tl = canvas.mapFromScene(page.mapToScene(QPointF(60, 155)))
        br = canvas.mapFromScene(page.mapToScene(QPointF(235, 458)))
        canvas._finish_text_marquee(QRectF(tl, br).toRect().normalized())
        pump(280)
        save(win, "v6_5-alt-select.png")
    finally:
        win._ask_on_close = False
        win.close()
        pump(100)
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())