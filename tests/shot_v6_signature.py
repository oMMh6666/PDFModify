"""V6 界面截图：签名功能演示（全部为虚构示例，用于 README / Release 说明）。

生成虚构的带透明通道 PNG 签名/盖章素材到 tests\\demo\\signatures（素材永久保留），
再生成一份虚构的《合同签署页》样张，在独立演示目录运行并截图。

运行：.venv\\Scripts\\python.exe tests\\shot_v6_signature.py
输出：docs\\img\\v6-signature-dialog.png
      docs\\img\\v6-signature-dropdown.png
      docs\\img\\v6-signature-place.png
      docs\\img\\v6-signature-applied.png
      tests\\demo\\signatures\\*.png（虚构示例签名/印章素材）
"""
from __future__ import annotations

import os
import shutil
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402
from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import paths  # noqa: E402
from pdfmodify.dialogs import SignatureDialog  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette, system_theme  # noqa: E402

SHOTS = os.path.join(ROOT, "docs", "img")
DEMO_ROOT = os.path.join(os.environ.get("SystemDrive", "D:") + os.sep, "PDFModifyDemo")
# 虚构签名/盖章素材固定保存在仓库 tests\demo\signatures，后续截图和测试直接复用
SIG_ASSETS = os.path.join(HERE, "demo", "signatures")
# 截图演示运行时放在通用演示目录，避免对话框里出现本机工程路径
DEMO_SIG_DIR = os.path.join(DEMO_ROOT, "signature")
DEMO_PDF = os.path.join(DEMO_ROOT, "示例合同-签名演示.pdf")
KAI = r"C:\Windows\Fonts\simkai.ttf"
MSYH = r"C:\Windows\Fonts\msyh.ttc"


def pump(ms: int = 180) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def make_demo_signatures(folder: str) -> list[str]:
    os.makedirs(folder, exist_ok=True)
    out: list[str] = []
    specs = [
        ("示例签名A.png", "示例签名 A", (24, 52, 128, 255), -4.0),
        ("示例签名B.png", "示例签名 B", (18, 88, 74, 255), 3.0),
    ]
    for filename, text, color, angle in specs:
        img = Image.new("RGBA", (520, 170), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        font = ImageFont.truetype(KAI, 92)
        bbox = draw.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        x = (520 - tw) // 2 - bbox[0]
        y = (170 - th) // 2 - bbox[1] - 4
        draw.text((x, y), text, font=font, fill=color)
        # 一条手写感下划线
        draw.line([(58, 138), (462, 132)], fill=color, width=5)
        img = img.rotate(angle, resample=Image.BICUBIC, expand=False)
        path = os.path.join(folder, filename)
        img.save(path, format="PNG")
        out.append(path)

    def make_stamp(filename: str, text: str, color, subtext: str) -> None:
        """虚构的合格/通过类盖章素材：透明底 PNG，明确带示例小字，不作真实公章。"""
        img = Image.new("RGBA", (320, 180), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle([8, 8, 312, 172], radius=16, outline=color, width=9)
        draw.rounded_rectangle([22, 22, 298, 158], radius=10, outline=color, width=2)
        font = ImageFont.truetype(KAI, 76)
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
        draw.text(((320 - tw) / 2 - bbox[0], 26 - bbox[1]), text, font=font, fill=color)
        small = ImageFont.truetype(MSYH, 19)
        sb = draw.textbbox((0, 0), subtext, font=small)
        draw.text(((320 - (sb[2] - sb[0])) / 2 - sb[0], 124 - sb[1]), subtext,
                  font=small, fill=color)
        img.save(os.path.join(folder, filename), format="PNG")

    make_stamp("合格.png", "合格", (196, 36, 36, 238), "示例印章 · DEMO")
    make_stamp("通过.png", "通过", (22, 102, 166, 238), "示例印章 · DEMO")
    make_stamp("已审.png", "已审", (34, 128, 82, 238), "示例印章 · DEMO")

    # 虚构的「示例签章」：矩形双线框 + 明确写有“示例”，不是任何真实公章
    img = Image.new("RGBA", (300, 170), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    red = (196, 36, 36, 235)
    draw.rounded_rectangle([8, 8, 292, 162], radius=14, outline=red, width=9)
    draw.rounded_rectangle([20, 20, 280, 150], radius=9, outline=red, width=2)
    font = ImageFont.truetype(KAI, 68)
    text = "示例签章"
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    draw.text(((300 - tw) / 2 - bbox[0], 34 - bbox[1]), text, font=font, fill=red)
    small = ImageFont.truetype(MSYH, 20)
    stext = "DEMO ONLY · 虚构示例"
    sb = draw.textbbox((0, 0), stext, font=small)
    draw.text(((300 - (sb[2] - sb[0])) / 2 - sb[0], 116 - sb[1]), stext, font=small, fill=red)
    path = os.path.join(folder, "示例签章.png")
    img.save(path, format="PNG")
    out.append(path)
    return out


def make_demo_pdf(path: str) -> str:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    dark = (0.10, 0.12, 0.16)
    gray = (0.42, 0.45, 0.50)
    accent = (0.18, 0.42, 0.85)

    page.draw_rect(fitz.Rect(0, 0, 595, 8), color=None, fill=accent)
    page.insert_text((56, 66), "示例文件 · 仅用于功能演示", fontname="yh", fontfile=MSYH,
                     fontsize=11, color=gray)
    page.insert_text((56, 122), "合同签署页", fontname="yh", fontfile=MSYH,
                     fontsize=28, color=dark)
    page.draw_line((56, 140), (539, 140), color=(0.82, 0.84, 0.88), width=1.2)

    lines = [
        "本文件为 PDFModify 签名功能演示样张，所有单位、人员与内容均为虚构。",
        "",
        "甲方（示例单位）：示例科技有限公司",
        "乙方（示例个人）：演示用户",
        "签署日期：2026 年 12 月 25 日",
        "",
        "说明：置入签名后可拖动、旋转、等比例缩放；点击「应用签名」后写入 PDF，",
        "并自动为文件添加编辑密码，防止签署后的内容被随意修改。",
    ]
    y = 185
    for line in lines:
        if line:
            page.insert_text((56, y), line, fontname="yh", fontfile=MSYH,
                             fontsize=12.5, color=dark)
        y += 30

    # 两条签署区
    page.insert_text((72, 600), "甲方盖章（示例）：", fontname="yh", fontfile=MSYH,
                     fontsize=13, color=dark)
    page.draw_line((72, 720), (270, 720), color=(0.55, 0.58, 0.63), width=1.0)
    page.insert_text((326, 600), "乙方签名（示例）：", fontname="yh", fontfile=MSYH,
                     fontsize=13, color=dark)
    page.draw_line((326, 720), (524, 720), color=(0.55, 0.58, 0.63), width=1.0)

    page.draw_rect(fitz.Rect(56, 770, 539, 806), color=(0.86, 0.88, 0.92), fill=(0.96, 0.97, 0.99), width=0.8)
    page.insert_text((68, 792), "演示样张 · 单位、人员与内容均为虚构示例", fontname="yh",
                     fontfile=MSYH, fontsize=10, color=gray)
    doc.save(path)
    doc.close()
    return path


def save_widget(widget, name: str) -> None:
    path = os.path.join(SHOTS, name)
    widget.grab().save(path)
    print("saved", path)


def save_composite(window, extras: list, name: str) -> None:
    """把主窗口和弹出层（菜单/下拉列表）按屏幕相对位置合成为一张图。"""
    os.makedirs(SHOTS, exist_ok=True)
    tmp_dir = os.path.join(DEMO_ROOT, "_tmp_grab")
    os.makedirs(tmp_dir, exist_ok=True)
    base_path = os.path.join(tmp_dir, "base.png")
    window.grab().save(base_path)
    base = Image.open(base_path).convert("RGBA")
    origin = window.mapToGlobal(QPoint(0, 0))
    for i, widget in enumerate(extras):
        if widget is None or not widget.isVisible():
            continue
        part_path = os.path.join(tmp_dir, f"part_{i}.png")
        widget.grab().save(part_path)
        part = Image.open(part_path).convert("RGBA")
        pos = widget.mapToGlobal(QPoint(0, 0))
        base.alpha_composite(part, (pos.x() - origin.x(), pos.y() - origin.y()))
    out_path = os.path.join(SHOTS, name)
    base.convert("RGB").save(out_path)
    print("saved", out_path)


def main() -> int:
    app = QApplication(sys.argv)
    apply_palette(app, system_theme())
    if os.path.isdir(DEMO_ROOT):
        shutil.rmtree(DEMO_ROOT, ignore_errors=True)
    os.makedirs(DEMO_ROOT, exist_ok=True)
    os.makedirs(SIG_ASSETS, exist_ok=True)
    make_demo_signatures(SIG_ASSETS)
    os.makedirs(DEMO_SIG_DIR, exist_ok=True)
    for name in os.listdir(SIG_ASSETS):
        if name.lower().endswith(".png"):
            shutil.copy2(os.path.join(SIG_ASSETS, name), os.path.join(DEMO_SIG_DIR, name))
    make_demo_pdf(DEMO_PDF)

    orig_sig_dir = paths.signature_dir
    paths.signature_dir = lambda: DEMO_SIG_DIR
    win = None
    try:
        win = MainWindow(Settings(os.path.join(DEMO_ROOT, "settings.json")))
        win._ask_on_close = False
        win.resize(1360, 900)
        win.show()
        pump(220)
        win._refresh_signature_library()
        win.open_files([DEMO_PDF])
        pump(600)
        win.act_fit_page.trigger()
        pump(300)

        # 1) 设置签名对话框：三张虚构签名带缩略图
        dlg = SignatureDialog(win, DEMO_SIG_DIR)
        dlg.show()
        pump(220)
        save_widget(dlg, "v6-signature-dialog.png")
        dlg.close()
        pump(80)

        # 2) 工具栏多签名下拉层 + 展开的缩略图 combobox
        btn_sig = win.toolbar.widgetForAction(win.act_signature)
        QTest.mouseClick(btn_sig, Qt.LeftButton)
        pump(220)
        menu = win._sig_toolbar_menu
        combo = win._sig_toolbar_combo
        combo_popup = None
        if menu is not None and menu.isVisible():
            # 菜单已经弹出；展开 combobox 让三张带缩略图的签名同时可见
            if combo is not None:
                combo.showPopup()
                pump(200)
                combo_popup = combo.view().window()
            save_composite(win, [menu, combo_popup], "v6-signature-dropdown.png")
            if combo is not None:
                combo.hidePopup()
            menu.hide()
            pump(120)

        # 3) 页面放置两张签名，选中其中一张展示缩放/旋转手柄和签名条
        canvas = win.canvas
        page = canvas.items[canvas.model.pages[0].uid]
        stamp = os.path.join(DEMO_SIG_DIR, "示例签章.png")
        sig_a = os.path.join(DEMO_SIG_DIR, "示例签名A.png")
        canvas.place_signature_at(page, QPointF(170, 655), stamp)
        canvas.place_signature_at(page, QPointF(428, 665), sig_a)
        pump(260)
        win._flash("已放置签名：拖动移动 · 拖四角/边等比例缩放（按住 Shift 自由缩放）· 拖圆形手柄旋转 · 点「应用签名」写入")
        pump(120)
        save_widget(win, "v6-signature-place.png")

        # 4) 应用签名：写入页面并自动生成编辑密码
        win._apply_signatures()
        pump(300)
        save_widget(win, "v6-signature-applied.png")

        win.close()
        pump(120)
    finally:
        paths.signature_dir = orig_sig_dir
        if win is not None:
            win._ask_on_close = False
            win.close()
        shutil.rmtree(DEMO_ROOT, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())