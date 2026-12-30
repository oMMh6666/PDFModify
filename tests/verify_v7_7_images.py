"""V7.7 拖入图片功能自检：

1) 真实格式校验：JPG/PNG/BMP/TIFF 按内容识别；伪装 .pdf 被拒；损坏/不支持格式被拒；
   打开入口（open_files 默认）仍只接受 PDF，不允许图片。
2) 图片转 PDF 页面：DPI 换算、无 DPI/1DPI 回退 96、EXIF 方向、PNG 透明通道、多帧 TIFF。
3) 拖入图片 / 混合拖入：页面顺序、类型登记、所有图片页统一颜色 + 羽化边；
   PDF 多文档来源配色不受影响；只拖入一张图片也显示图片羽化标记。
4) 图片页完整参与旋转、裁剪、标注、水印、撤销与导出保存为 PDF。
5) 非法文件混在合法拖入里只跳过非法项并提示；不阻塞合法文件。

运行：.venv\\Scripts\\python.exe tests\\verify_v7_7_images.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PIL import Image  # noqa: E402
from PySide6.QtCore import QPoint, QPointF  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from pdfmodify import pdfcore  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.theme import apply_palette, image_source_color  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_v77_img_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 100) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.004)


def make_pdf(path: str, pages: int = 3) -> str:
    doc = fitz.open()
    for i in range(pages):
        page = doc.new_page(width=595, height=842)
        page.insert_text((60, 80), f"PDF page {i + 1}", fontsize=16)
    doc.save(path)
    doc.close()
    return path


class _FakeMime:
    def __init__(self, paths):
        self._paths = list(paths)

    def hasUrls(self):  # noqa: N802
        return True

    def urls(self):
        from PySide6.QtCore import QUrl
        return [QUrl.fromLocalFile(p) for p in self._paths]


class _FakeDropEvent:
    def __init__(self, pos: QPoint, paths):
        self._mime = _FakeMime(paths)
        self._pos = QPointF(pos)

    def mimeData(self):  # noqa: N802
        return self._mime

    def position(self):
        return self._pos

    def acceptProposedAction(self):  # noqa: N802
        pass


def drop_on_canvas(canvas, paths):
    pos = QPoint(200, 200)
    ev = _FakeDropEvent(pos, paths)
    canvas.dragEnterEvent(ev)
    canvas.dropEvent(ev)
    pump(250)


def make_images():
    paths = {}
    p = os.path.join(TMP, "pic_red.jpg")
    Image.new("RGB", (600, 400), (200, 70, 50)).save(p, format="JPEG")
    paths["jpg"] = p

    p = os.path.join(TMP, "pic_alpha.png")
    im = Image.new("RGBA", (300, 500), (0, 0, 0, 0))
    for y in range(500):
        for x in range(300):
            if x >= 150:
                im.putpixel((x, y), (20, 150, 220, 200))
    im.save(p, format="PNG")
    paths["png"] = p

    p = os.path.join(TMP, "pic_blue.bmp")
    Image.new("RGB", (400, 300), (40, 90, 180)).save(p, format="BMP")
    paths["bmp"] = p

    p = os.path.join(TMP, "pic_dpi.tiff")
    Image.new("RGB", (600, 400), (60, 170, 80)).save(p, format="TIFF", dpi=(300, 300))
    paths["tiff"] = p

    p = os.path.join(TMP, "multi_frame.tiff")
    f1 = Image.new("RGB", (200, 100), (220, 40, 40))
    f2 = Image.new("RGB", (100, 200), (30, 180, 60))
    f1.save(p, format="TIFF", save_all=True, append_images=[f2])
    paths["multi_tiff"] = p

    p = os.path.join(TMP, "exif_rot.jpg")
    exif = Image.Exif()
    exif[0x0112] = 6   # 顺时针旋转 90°
    Image.new("RGB", (200, 100), (120, 80, 200)).save(p, format="JPEG", exif=exif, dpi=(96, 96))
    paths["exif_jpg"] = p
    return paths


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    apply_palette(app, "dark")
    imgs = make_images()

    print("\n[1. 真实格式校验（不靠扩展名）]")
    for key, expected in (("jpg", "image"), ("png", "image"), ("bmp", "image"),
                          ("tiff", "image"), ("multi_tiff", "image")):
        check(f"{os.path.basename(imgs[key])} 按内容识别为图片",
              pdfcore.inspect_import_file(imgs[key]) == expected)
    fake_pdf = os.path.join(TMP, "fake_is_png.pdf")
    Image.new("RGB", (40, 30), (10, 20, 30)).save(fake_pdf, format="PNG")
    check("伪装成 .pdf 的 PNG：真实格式仍识别为 image",
          pdfcore.inspect_import_file(fake_pdf) == "image")
    fake_rejected = False
    try:
        pdfcore.open_document(fake_pdf)
    except pdfcore.PdfError:
        fake_rejected = True
    check("伪装成 .pdf 的 PNG：PDF 打开入口拒绝", fake_rejected)

    fake_img = os.path.join(TMP, "fake_is_pdf.jpg")
    pdf_path = make_pdf(fake_img, 1)   # 内容是 PDF，只是叫 .jpg
    check("后缀为 .jpg 但内容是 PDF：按内容识别为 pdf",
          pdfcore.inspect_import_file(fake_img) == "pdf")

    text_png = os.path.join(TMP, "not_image.png")
    with open(text_png, "w", encoding="utf-8") as f:
        f.write("this is not an image")
    text_rejected = False
    try:
        pdfcore.inspect_import_file(text_png)
    except pdfcore.PdfError:
        text_rejected = True
    check("纯文本伪装 .png 被拒绝", text_rejected)

    gif_path = os.path.join(TMP, "anim.gif")
    Image.new("RGB", (20, 20), (1, 2, 3)).save(gif_path, format="GIF")
    gif_rejected = False
    try:
        pdfcore.inspect_import_file(gif_path)
    except pdfcore.PdfError as exc:
        gif_rejected = "不支持的图片格式" in str(exc)
    check("GIF 不在支持列表被拒绝并提示格式", gif_rejected)

    corrupt_png = os.path.join(TMP, "corrupt.png")
    with open(corrupt_png, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20)
    corrupt_rejected = False
    try:
        pdfcore.open_image_document(corrupt_png)
    except pdfcore.PdfError:
        corrupt_rejected = True
    check("损坏 PNG 打开图片页时被 verify/校验拒绝", corrupt_rejected)

    print("\n[2. 图片转 PDF 页面（尺寸 / EXIF / 透明 / 多帧）]")
    d_jpg = pdfcore.open_image_document(imgs["jpg"])
    pg = d_jpg.load_page(0)
    check("JPG 默认 96DPI：600×400px → 450×300pt",
          abs(pg.rect.width - 450.0) < 0.5 and abs(pg.rect.height - 300.0) < 0.5,
          f"{pg.rect}")
    pix = pg.get_pixmap(matrix=fitz.Matrix(0.2, 0.2), alpha=False)
    check("JPG 图片页可正常渲染且含嵌入图片", pix.width > 0 and len(pg.get_images()) >= 1)
    d_jpg.close()

    d_tiff = pdfcore.open_image_document(imgs["tiff"])
    pg = d_tiff.load_page(0)
    check("TIFF 带 300DPI：600×400px → 144×96pt",
          abs(pg.rect.width - 144.0) < 0.5 and abs(pg.rect.height - 96.0) < 0.5,
          f"{pg.rect}")
    d_tiff.close()

    d_alpha = pdfcore.open_image_document(imgs["png"])
    pg = d_alpha.load_page(0)
    check("PNG 透明图 300×500px → 225×375pt 且渲染成功",
          abs(pg.rect.width - 225.0) < 0.5 and abs(pg.rect.height - 375.0) < 0.5
          and pg.get_pixmap(matrix=fitz.Matrix(0.2, 0.2), alpha=False).width > 0)
    d_alpha.close()

    d_multi = pdfcore.open_image_document(imgs["multi_tiff"])
    check("多帧 TIFF 每帧一页（2 帧 → 2 页）", d_multi.page_count == 2)
    r0 = d_multi.load_page(0).rect
    r1 = d_multi.load_page(1).rect
    check("多帧 TIFF 无 DPI（Pillow 默认 1DPI）回退 96DPI，不撑到 14400pt",
          abs(r0.width - 150.0) < 0.5 and abs(r0.height - 75.0) < 0.5
          and abs(r1.width - 75.0) < 0.5 and abs(r1.height - 150.0) < 0.5,
          f"{r0} / {r1}")
    d_multi.close()

    d_exif = pdfcore.open_image_document(imgs["exif_jpg"])
    pg = d_exif.load_page(0)
    check("JPEG EXIF Orientation=6 自动摆正为竖页",
          abs(pg.rect.width - 75.0) < 0.5 and abs(pg.rect.height - 150.0) < 0.5,
          f"{pg.rect}")
    d_exif.close()

    print("\n[3. 打开入口不支持图片 / 拖入入口支持图片]")
    cfg_path = os.path.join(TMP, "settings.json")
    win = MainWindow(Settings(cfg_path))
    win._ask_on_close = False
    win.resize(1360, 900)
    win.show()
    pump(150)
    flashes = []
    warnings = []
    win._flash = lambda msg: flashes.append(str(msg))
    orig_warn = QMessageBox.warning
    QMessageBox.warning = staticmethod(lambda *a, **k: warnings.append(a[2] if len(a) > 2 else str(a)))

    try:
        win.open_files([imgs["jpg"]], -1)   # 默认 open_files 只能 PDF
        pump(120)
        check("open_files 默认入口拒绝直接打开图片（只支持拖入）",
              len(win.model.pages) == 0 and flashes and "只支持 PDF" in flashes[-1],
              str(flashes[-1:]))

        drop_on_canvas(win.canvas, [imgs["png"]])
        check("画布拖入单张 PNG 生成 1 页并登记 kind=image",
              len(win.model.pages) == 1
              and win.model.info_of(win.model.pages[0]).kind == "image")
        item = win.canvas.items[win.model.pages[0].uid]
        check("只拖入一张图片也显示图片标记色 + 羽化边",
              item.is_image_source() and item._back.isVisible() and item._back._feather
              and item._back._color.name().lower() == image_source_color(True).name().lower(),
              f"feather={item._back._feather} color={item._back._color.name()}")
        check("图片页不占用 PDF 文档配色序号（source_index=-1）", item.source_index() == -1)
        win.grab().save(os.path.join(TMP, "single_image_marker.png"))

        print("\n[4. 混合拖入 PDF + JPG/PNG/BMP/TIFF 多帧与统一图片色]")
        win.close_document(ask=False); pump(150)
        pdf_a = make_pdf(os.path.join(TMP, "mix_a.pdf"), 2)
        pdf_b = make_pdf(os.path.join(TMP, "mix_b.pdf"), 1)
        # 拖入顺序：PDF A → PDF B → 4 个图片（多帧 TIFF 占 2 页）
        win.open_dropped_files([pdf_a, pdf_b, imgs["jpg"], imgs["png"],
                                imgs["bmp"], imgs["tiff"], imgs["multi_tiff"]], -1)
        pump(400)
        kinds = [win.model.info_of(r).kind for r in win.model.pages]
        check("混合拖入页数正确（PDF2+PDF1+图片1+1+1+1+2=9）",
              len(win.model.pages) == 9, str(len(win.model.pages)))
        check("页序保持拖入顺序：先 PDF 再图片，多帧 TIFF 2 页连续",
              kinds == ["pdf", "pdf", "pdf", "image", "image", "image", "image", "image", "image"],
              str(kinds))
        img_items = [win.canvas.items[r.uid] for r in win.model.pages
                     if win.model.info_of(r).kind == "image"]
        check("所有图片页统一同一个颜色（同主题）",
              len({it._back._color.name().lower() for it in img_items}) == 1
              and all(it._back._color.name().lower() == image_source_color(True).name().lower()
                      for it in img_items))
        check("所有图片页衬底均开启羽化",
              all(it._back._feather and it._back.isVisible() for it in img_items))
        pdf_items = [win.canvas.items[r.uid] for r in win.model.pages
                     if win.model.info_of(r).kind == "pdf"]
        check("混合场景下 PDF 页仍按来源使用实色配色（非羽化）",
              all(it._back.isVisible() and not it._back._feather and it.source_index() >= 0
                  for it in pdf_items)
              and len({it.source_index() for it in pdf_items}) >= 2,
              str([it.source_index() for it in pdf_items]))
        check("所有图片页的 source_index 都为 -1（不参与 PDF 色轮换）",
              all(it.source_index() == -1 for it in img_items))
        win.canvas.set_zoom(0.25); pump(300)
        win.grab().save(os.path.join(TMP, "mixed_sources.png"))

        print("\n[5. 合法+非法混拖：非法跳过并提示，合法照常导入]")
        win.close_document(ask=False); pump(150)
        warnings.clear()
        win.open_dropped_files([imgs["bmp"], text_png, gif_path], -1)
        pump(250)
        check("跳过非法文件，仅导入合法 BMP",
              len(win.model.pages) == 1 and win.model.info_of(win.model.pages[0]).kind == "image")
        check("弹窗列出被拒绝文件及原因",
              bool(warnings) and "not_image.png" in warnings[-1] and "anim.gif" in warnings[-1],
              str(warnings[-1:]))

        print("\n[6. 图片页全套操作：旋转 / 裁剪 / 标注 / 水印 / 撤销 / 保存 PDF]")
        win.close_document(ask=False); pump(150)
        drop_on_canvas(win.canvas, [imgs["jpg"]])   # 600x400 → 450x300pt
        pump(300)
        ref = win.model.pages[0]
        win.canvas.select([ref.uid]); pump(80)
        cropped = win.model.crop_page(ref, (20.0, 30.0, 400.0, 280.0))
        pump(200)
        check("图片页可裁剪并更新页面尺寸",
              cropped and abs(win.model.page_size(ref)[0] - 380.0) < 0.5
              and abs(win.model.page_size(ref)[1] - 250.0) < 0.5,
              str(win.model.page_size(ref)))
        win.rotate(90); pump(250)
        check("图片页旋转 90° 后显示尺寸互换",
              tuple(round(v) for v in win.model.display_size(ref)) == (250, 380),
              str(win.model.display_size(ref)))
        annot_n = win.model.apply_annotations(ref, [
            {"shape": "text", "pos": (40, 60), "text": "图片注释ABC",
             "color": "#E53935", "width": 3.0},
        ])
        check("图片页可叠加标注", annot_n == 1)
        wm_pages, wm_tiles = win.model.apply_watermarks([ref], {
            "text": "内部资料", "color": "#808080", "opacity": 0.25,
            "angle": -45.0, "density": 50, "size": 36, "bold": True,
        })
        check("图片页可加文字水印", wm_pages == 1 and wm_tiles >= 1)
        out_pdf = os.path.join(TMP, "image_result.pdf")
        written, problems = pdfcore.export_pages(win.model.export_items(), out_pdf)
        check("图片页导出保存为 PDF", written == 1 and not problems and os.path.isfile(out_pdf),
              f"{written} {problems}")
        with open(out_pdf, "rb") as f:
            head = f.read(8)
        check("保存结果是真正的 PDF 文件头", head.startswith(b"%PDF-"), repr(head))
        saved = fitz.open(out_pdf)
        spg = saved.load_page(0)
        stext = spg.get_text()
        check("保存后的 PDF 保留标注文字与水印文字",
              "图片注释ABC" in stext and "内部资料" in stext)
        check("保存后的 PDF 页面尺寸等于裁剪旋转后的 250×380pt（旋转已烘焙）",
              abs(spg.rect.width - 250.0) < 0.5 and abs(spg.rect.height - 380.0) < 0.5,
              str(spg.rect))
        check("保存后的 PDF 可正常渲染", spg.get_pixmap(matrix=fitz.Matrix(0.4, 0.4)).width > 0)
        saved.close()
        win.undo(); pump(250)   # 撤销水印
        doc_after_undo = win.model.doc_of(ref)
        check("图片页水印可 Ctrl+Z 撤销",
              "内部资料" not in doc_after_undo.load_page(ref.page_no).get_text())
        # 打开该图片（无扩展名改名 .png 的文本已测试）；确保 drop 内容识别支持错误后缀
        win.close_document(ask=False); pump(150)
        renamed = os.path.join(TMP, "actually_png.bin")
        Image.new("RGB", (80, 120), (255, 180, 0)).save(renamed, format="PNG")
        win.open_dropped_files([renamed], -1)
        pump(250)
        check("后缀不是图片扩展名但内容是 PNG，拖入仍按真实格式导入",
              len(win.model.pages) == 1 and win.model.info_of(win.model.pages[0]).kind == "image")
    finally:
        QMessageBox.warning = orig_warn

    print(f"\n==== 结果：{len(PASS)} 通过，{len(FAIL)} 失败 ====")
    for name in FAIL:
        print("  FAIL:", name)
    win.close()
    pump(80)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())