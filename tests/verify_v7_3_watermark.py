"""V7.3 文字水印自检：

1) 工具栏「水印」紧跟「标注」且同一栏；编辑菜单同样在「标注」后；懒加载（不点水印不导入 watermarks）。
2) 水印设置对话框：多行文本 / 颜色(默认灰 #808080) / 透明度 / 倾斜角度 / 密度 / 字号 / 粗体 / 应用范围，
   默认值齐全、修改后写回 settings.json 并在下次打开恢复（取消也保留最后配置）、恢复默认可用。
3) 应用水印：铺满整页（矢量文字 + 透明度）、不破坏原内容、只在选中页加、支持旋转页与裁剪页、
   可一步 Ctrl+Z 撤销/重做、保存后水印仍在。
4) 工具互斥：未应用标注/签名/裁剪等状态下水印按钮置灰并被拦截。
5) 配置容错：损坏的水印配置项逐项回退默认值。

运行：.venv\\Scripts\\python.exe tests\\verify_v7_3_watermark.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import fitz  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QToolBar  # noqa: E402

import pdfmodify.mainwindow as mw  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_v73_wm_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def make_pdf(path: str, pages: int = 3, *, rotate_last: bool = False, crop_first: bool = False) -> str:
    doc = fitz.open()
    for i in range(pages):
        page = doc.new_page(width=595, height=842)
        page.insert_text((60, 70), f"Watermark regression page {i + 1}", fontsize=15)
        for y in range(130, 760, 36):
            page.insert_text((60, y), "Original body text stays untouched.", fontsize=10)
        if rotate_last and i == pages - 1:
            page.set_rotation(90)
        if crop_first and i == 0:
            page.set_cropbox(fitz.Rect(40, 40, 555, 800))
    doc.save(path)
    doc.close()
    return path


def menu_by_title(win, title):
    from PySide6.QtWidgets import QMenu
    for menu in win.findChildren(QMenu):
        if menu.title() == title:
            return menu
    return None


def count_gray_pixels(page, lo: int = 205, hi: int = 240) -> int:
    """统计页面渲染中浅灰（#808080 以 25% 叠加白底 ≈ 223）像素数。"""
    pix = page.get_pixmap(matrix=fitz.Matrix(1.0, 1.0))
    cnt = 0
    for y in range(pix.height):
        for x in range(pix.width):
            r, g, b = pix.pixel(x, y)
            if lo <= r <= hi and abs(r - g) <= 3 and abs(g - b) <= 3:
                cnt += 1
    return cnt


class FakeDialog:
    """替换真实对话框，验证 MainWindow 的调用链与参数传递。"""
    instance = None
    next_cfg = None
    next_scope = "all"
    next_result = QDialog.Accepted

    def __init__(self, parent, settings, page_size, selected_count, total_pages):
        FakeDialog.instance = self
        self.page_size = page_size
        self.selected_count = selected_count
        self.total_pages = total_pages
        self.result = FakeDialog.next_result
        from pdfmodify.watermarks import WatermarkConfig
        self._cfg = FakeDialog.next_cfg or WatermarkConfig()
        self._scope = FakeDialog.next_scope
        FakeDialog.next_cfg = None
        FakeDialog.next_scope = "all"

    def exec(self):
        return self.result

    def config(self):
        return self._cfg

    def scope(self):
        return self._scope


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    check("启动后未导入水印模块（懒加载基线）", "pdfmodify.watermarks" not in sys.modules)
    check("MainWindow 模块不含水印参数默认值（参数在懒加载模块里）",
          not hasattr(mw, "WATERMARK_DEFAULT_COLOR"))

    cfg_path = os.path.join(TMP, "settings.json")
    settings = Settings(cfg_path)
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 900)
    win.show()
    pump(200)
    check("创建 MainWindow 后仍未导入水印模块", "pdfmodify.watermarks" not in sys.modules)

    print("\n[1. 工具栏 / 菜单入口与分组]")
    toolbar = win.findChild(QToolBar)
    bar_actions = [a for a in toolbar.actions() if not a.isSeparator()]
    bar_texts = [toolbar.widgetForAction(a).text() for a in bar_actions if toolbar.widgetForAction(a)]
    check("工具栏顺序：标注 后紧跟 水印，水印在 签名 前",
          bar_texts == ["打开", "保存", "打印", "查找", "删页", "提取", "拼版", "拆页", "裁剪",
                        "填表", "涂黑", "标注", "水印", "签名", "左转", "右转", "适合"],
          str(bar_texts))
    groups, cur = [], []
    for a in toolbar.actions():
        if a.isSeparator():
            if cur:
                groups.append(tuple(cur)); cur = []
        else:
            w = toolbar.widgetForAction(a)
            if w:
                cur.append(w.text())
    if cur:
        groups.append(tuple(cur))
    check("分组：填表/涂黑/标注/水印 同一栏，签名仍单独一栏",
          ("填表", "涂黑", "标注", "水印") in groups and ("签名",) in groups, str(groups))
    edit_menu = menu_by_title(win, "编辑")
    edit_actions = edit_menu.actions() if edit_menu else []
    if win.act_annot in edit_actions and win.act_watermark in edit_actions:
        check("编辑菜单里水印紧跟标注", edit_actions.index(win.act_watermark) == edit_actions.index(win.act_annot) + 1)
    else:
        check("编辑菜单里水印紧跟标注", False)
    check("无页面时水印按钮禁用", not win.act_watermark.isEnabled())

    print("\n[2. 水印对话框：默认值 / 配置记忆 / 恢复默认 / 懒加载]")
    pdf = make_pdf(os.path.join(TMP, "in.pdf"))
    win.open_files([pdf])
    pump(500)
    check("打开文档后仍不加载水印模块（未点水印）", "pdfmodify.watermarks" not in sys.modules)
    check("打开文档且浏览模式下水印按钮可用", win.act_watermark.isEnabled())

    from pdfmodify import watermarks as wm
    check("默认灰色为水印常用中灰 #808080", wm.WATERMARK_DEFAULT_COLOR == "#808080")
    dlg = wm.WatermarkDialog(win, win.settings,
                             win.model.page_size(win.model.pages[0]),
                             len(win.canvas.selection), len(win.model.pages))
    dlg.show(); pump(120)
    cfg0 = dlg.config()
    check("默认值齐全且为常规数值：内部资料/#808080/25%/-45°/密度50/36pt/粗体",
          cfg0.text == "内部资料" and cfg0.color == "#808080" and cfg0.opacity == 25
          and cfg0.angle == -45.0 and cfg0.density == 50 and cfg0.size == 36 and cfg0.bold is True,
          str(cfg0))
    check("水印文本是多行输入框（QPlainTextEdit）", dlg.text_edit.toPlainText() == "内部资料")
    check("颜色按钮显示默认灰与色值", "#808080" in dlg.btn_color.text(), dlg.btn_color.text())
    check("对话框内含实时预览且页面尺寸传入", dlg.preview is not None
          and dlg.preview._page_w == win.model.page_size(win.model.pages[0])[0])
    dlg.reject(); pump(80)
    raw_before = open(cfg_path, "r", encoding="utf-8").read() if os.path.exists(cfg_path) else ""
    check("未修改参数时不写水印配置", "watermark_" not in raw_before)

    dlg = wm.WatermarkDialog(win, win.settings,
                             win.model.page_size(win.model.pages[0]), 0, len(win.model.pages))
    dlg.show(); pump(80)
    dlg.text_edit.setPlainText("机密资料\n请勿外传")
    dlg.opacity_spin.setValue(40)
    dlg.angle_spin.setValue(-30)
    dlg.density_spin.setValue(70)
    dlg.size_spin.setValue(48)
    dlg.chk_bold.setChecked(False)
    dlg.set_color("#c0392b")
    pump(80)
    dlg.reject(); pump(80)
    saved = json.loads(open(cfg_path, "r", encoding="utf-8").read())
    check("修改后取消关闭也写回配置（保留最后用户配置）",
          saved.get("watermark_text") == "机密资料\n请勿外传"
          and saved.get("watermark_color") == "#C0392B"
          and saved.get("watermark_opacity") == 40
          and saved.get("watermark_angle") == -30.0
          and saved.get("watermark_density") == 70
          and saved.get("watermark_size") == 48
          and saved.get("watermark_bold") is False, str(saved))

    settings2 = Settings(cfg_path)
    dlg2 = wm.WatermarkDialog(win, settings2, (595, 842), 0, 3)
    cfg2 = dlg2.config()
    check("重新打开（重读配置文件）恢复上次用户配置",
          cfg2.text == "机密资料\n请勿外传" and cfg2.color == "#C0392B" and cfg2.opacity == 40
          and cfg2.angle == -30.0 and cfg2.density == 70 and cfg2.size == 48 and cfg2.bold is False,
          str(cfg2))
    dlg2.btn_reset.click(); pump(80)
    cfg_r = dlg2.config()
    check("「恢复默认」把参数恢复为默认值",
          cfg_r.text == "内部资料" and cfg_r.color == "#808080" and cfg_r.opacity == 25
          and cfg_r.angle == -45.0 and cfg_r.density == 50 and cfg_r.size == 36 and cfg_r.bold is True,
          str(cfg_r))
    dlg2.reject(); pump(50)

    # 选中页范围选项只在有选中且不是全选时出现
    win.canvas.select([win.model.pages[1].uid]); pump(120)
    dlg3 = wm.WatermarkDialog(win, settings2, (595, 842), 1, 3)
    check("有选中页时应用范围可选「仅选中页」，默认仍是全部页面",
          dlg3.scope_combo.count() == 2 and dlg3.scope_combo.currentData() == "all"
          and dlg3.scope_combo.itemData(1) == "selected", str(dlg3.scope()))
    dlg3.reject(); pump(50)
    win.canvas.clear_selection(); pump(80)

    # 损坏配置逐项回退默认
    bad_path = os.path.join(TMP, "bad.json")
    with open(bad_path, "w", encoding="utf-8") as f:
        json.dump({"watermark_text": "", "watermark_color": "red", "watermark_opacity": 999,
                   "watermark_angle": -400, "watermark_density": -5, "watermark_size": 1,
                   "watermark_bold": "maybe"}, f)
    bad_cfg = wm.WatermarkConfig.from_settings(Settings(bad_path))
    check("损坏的配置逐项回退默认值",
          bad_cfg.text == "内部资料" and bad_cfg.color == "#808080" and bad_cfg.opacity == 100
          and bad_cfg.angle == -90.0 and bad_cfg.density == 10 and bad_cfg.size == 8
          and bad_cfg.bold is True, str(bad_cfg))

    print("\n[3. 应用水印：铺满整页 / 原内容保留 / 撤销重做]")
    # 重新打开干净样张
    check("关闭当前文档回到空白", win.close_document(ask=False))
    pump(150)
    win.open_files([pdf]); pump(400)
    page_before = win.model.doc_of(win.model.pages[0]).load_page(win.model.pages[0].page_no)
    gray_before = count_gray_pixels(page_before)
    old_mw_dialog = getattr(mw, "WatermarkDialog", None)
    mw.WatermarkDialog = FakeDialog
    FakeDialog.instance = None
    try:
        win.act_watermark.trigger(); pump(600)
    finally:
        if old_mw_dialog is None and hasattr(mw, "WatermarkDialog"):
            delattr(mw, "WatermarkDialog")
        else:
            mw.WatermarkDialog = old_mw_dialog
    fd = FakeDialog.instance
    check("点工具栏水印弹出设置对话框并传入页面尺寸/页数",
          fd is not None and fd.page_size == (595.0, 842.0) and fd.total_pages == 3, str(fd))
    doc0 = win.model.doc_of(win.model.pages[0])
    p1 = doc0.load_page(win.model.pages[0].page_no)
    p2 = doc0.load_page(win.model.pages[1].page_no)
    p3 = doc0.load_page(win.model.pages[2].page_no)
    check("3 页都写入水印文字（默认参数）",
          all("内部资料" in p.get_text() for p in (p1, p2, p3)))
    check("原正文内容保留", "Original body text stays untouched." in p1.get_text())
    gray_after = count_gray_pixels(p1)
    check("页面渲染出现水印灰色像素（#808080 25% 叠加）", gray_after - gray_before > 800,
          f"{gray_before} -> {gray_after}")
    check("应用水印后标记为已修改（可保存/Ctrl+Z）", win.is_dirty())
    win.undo(); pump(300)
    doc_u = win.model.doc_of(win.model.pages[0])
    check("Ctrl+Z 一步撤销：3 页水印一起消失、原内容仍在",
          all("内部资料" not in doc_u.load_page(i).get_text() for i in range(3))
          and "Original body text stays untouched." in doc_u.load_page(0).get_text())
    win.redo(); pump(300)
    doc_r = win.model.doc_of(win.model.pages[0])
    check("重做恢复水印", all("内部资料" in doc_r.load_page(i).get_text() for i in range(3)))

    from pdfmodify import pdfcore
    saved_pdf = os.path.join(TMP, "out.pdf")
    written, problems = pdfcore.export_pages(win.model.export_items(), saved_pdf)
    check("导出保存成功且无水印写入问题", written == 3 and not problems, f"{written} {problems}")
    sd = fitz.open(saved_pdf)
    check("保存后的 PDF 仍带水印且可正常渲染",
          "内部资料" in sd.load_page(0).get_text()
          and sd.load_page(0).get_pixmap(matrix=fitz.Matrix(0.5, 0.5)).width > 0)
    sd.close()

    print("\n[4. 仅选中页 / 多行文本 / 自定义样式]")
    win.close_document(ask=False); pump(150)
    win.open_files([make_pdf(os.path.join(TMP, "sel.pdf"), 3)])
    pump(400)
    win.canvas.select([win.model.pages[1].uid]); pump(120)
    from pdfmodify.watermarks import WatermarkConfig
    mw.WatermarkDialog = FakeDialog
    FakeDialog.instance = None
    FakeDialog.next_cfg = WatermarkConfig(text="第一行\n第二行", color="#C0392B", opacity=60,
                                          angle=-30.0, density=80, size=24, bold=False)
    FakeDialog.next_scope = "selected"
    try:
        win.act_watermark.trigger(); pump(500)
    finally:
        if old_mw_dialog is None and hasattr(mw, "WatermarkDialog"):
            delattr(mw, "WatermarkDialog")
        else:
            mw.WatermarkDialog = old_mw_dialog
    doc_sel = win.model.doc_of(win.model.pages[0])
    texts = [doc_sel.load_page(i).get_text() for i in range(3)]
    check("仅选中页（第 2 页）写入多行水印",
          "第一行" not in texts[0] and "第一行" in texts[1] and "第二行" in texts[1]
          and "第一行" not in texts[2], str([("第一行" in t) for t in texts]))
    pix = doc_sel.load_page(1).get_pixmap(matrix=fitz.Matrix(0.5, 0.5))
    colored = sum(1 for y in range(pix.height) for x in range(pix.width)
                  if (lambda r, g, b: r > g + 25 and r > b + 25)(*pix.pixel(x, y)))
    check("自定义红色水印实际渲染出红色像素", colored > 50, str(colored))

    print("\n[5. 旋转页 / 裁剪页 / 双文档一步撤销]")
    special = make_pdf(os.path.join(TMP, "special.pdf"), 2, rotate_last=True, crop_first=True)
    win.close_document(ask=False); pump(150)
    win.open_files([special]); pump(400)
    d2 = win.model
    crop_before = d2.doc_of(d2.pages[0]).load_page(d2.pages[0].page_no).cropbox
    mw.WatermarkDialog = FakeDialog
    FakeDialog.instance = None
    FakeDialog.next_cfg = WatermarkConfig()
    try:
        win.act_watermark.trigger(); pump(500)
    finally:
        if old_mw_dialog is None and hasattr(mw, "WatermarkDialog"):
            delattr(mw, "WatermarkDialog")
        else:
            mw.WatermarkDialog = old_mw_dialog
    ok_special = True
    for i in range(2):
        pg = d2.doc_of(d2.pages[0]).load_page(i)
        txt = pg.get_text()
        px = pg.get_pixmap(matrix=fitz.Matrix(0.6, 0.6))
        ok_special = ok_special and ("内部资料" in txt) and px.width > 0 and px.height > 0
    check("旋转页和裁剪页都能加水印并正常渲染", ok_special)
    pg0 = d2.doc_of(d2.pages[0]).load_page(d2.pages[0].page_no)
    check("裁剪页加水印后 CropBox 保持不变", abs(pg0.cropbox.x0 - crop_before.x0) < 0.5
          and abs(pg0.cropbox.y1 - crop_before.y1) < 0.5,
          f"{crop_before} -> {pg0.cropbox}")

    # 双文档一步撤销
    p_a = make_pdf(os.path.join(TMP, "a.pdf"), 2)
    p_b = make_pdf(os.path.join(TMP, "b.pdf"), 2)
    win.close_document(ask=False); pump(150)
    win.open_files([p_a, p_b]); pump(500)
    refs = list(win.model.pages)
    win.model.apply_watermarks(refs, WatermarkConfig().to_spec())
    docs = {r.doc_id: win.model.doc_of(r) for r in refs}
    check("双文档 4 页全部加水印",
          all("内部资料" in docs[r.doc_id].load_page(r.page_no).get_text() for r in refs))
    win.undo(); pump(200)
    docs_after_undo = {r.doc_id: win.model.doc_of(r) for r in refs}
    check("双文档水印一步撤销全部消失",
          all("内部资料" not in docs_after_undo[r.doc_id].load_page(r.page_no).get_text() for r in refs))

    print("\n[6. 工具互斥：有未应用标注/签名时水印入口禁用并拦截]")
    win.close_document(ask=False); pump(150)
    win.open_files([pdf]); pump(400)
    # 进入标注模式：水印置灰，强行调用被拦截并提示
    win.act_annot.trigger(); pump(150)
    check("进入标注模式后水印按钮置灰", not win.act_watermark.isEnabled())
    shown = []
    orig_info = QMessageBox.information
    QMessageBox.information = staticmethod(lambda *a, **k: shown.append(a))
    try:
        win._open_watermark_dialog()
        pump(80)
        check("强制调用水印被拦截并提示先退出标注", bool(shown) and "标注" in str(shown[-1]),
              str(shown[-1:]))
    finally:
        QMessageBox.information = orig_info
    win.act_annot.trigger(); pump(150)
    check("退出标注回浏览后水印恢复可用", win.act_watermark.isEnabled())

    print(f"\n==== 结果：{len(PASS)} 通过，{len(FAIL)} 失败 ====")
    if FAIL:
        for name in FAIL:
            print("  FAIL:", name)
    win.close()
    pump(100)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())