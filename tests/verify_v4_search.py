"""V4 搜索（Ctrl+F）自检：文本检测 / 纯图片提示 / 高亮 / 上一条下一条定位 / 旋转与涂黑联动。

运行：.venv\\Scripts\\python.exe tests\\verify_v4_search.py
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
from PySide6.QtCore import QPoint, QRectF, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu, QToolBar  # noqa: E402

from pdfmodify import pdfcore, theme  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.model import Model  # noqa: E402
from pdfmodify.search import SearchEngine, visual_rect_to_display  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
SHOTS = os.path.join(HERE, "shots")
TMP = tempfile.mkdtemp(prefix="pdfmodify_search_")

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def approx(a: float, b: float, tol: float = 0.8) -> bool:
    return abs(a - b) <= tol


def rect_close(a: QRectF, b: QRectF, tol: float = 0.8) -> bool:
    return (approx(a.x(), b.x(), tol) and approx(a.y(), b.y(), tol)
            and approx(a.width(), b.width(), tol) and approx(a.height(), b.height(), tol))


def shot(widget, name: str) -> None:
    os.makedirs(SHOTS, exist_ok=True)
    widget.grab().save(os.path.join(SHOTS, name))
    print(f"    截图 -> {name}")


# --------------------------------------------------------------------------- #
# 样张
# --------------------------------------------------------------------------- #
CJK_FONT = ""
for _name in ("msyh.ttc", "simsun.ttc", "simhei.ttf"):
    _p = os.path.join(r"C:\Windows\Fonts", _name)
    if os.path.isfile(_p):
        CJK_FONT = _p
        break


def make_rotated_pdf(path: str) -> None:
    doc = fitz.open()
    for rot in (0, 90, 180, 270):
        page = doc.new_page(width=320, height=480)
        page.insert_text((40, 80), f"NEEDLE-{rot} sample text", fontsize=16)
        page.set_rotation(rot)
    doc.save(path)
    doc.close()


def make_multi_pdf(path: str) -> None:
    doc = fitz.open()
    p0 = doc.new_page(width=400, height=300)
    p0.insert_text((30, 60), "apple one", fontsize=14)
    p0.insert_text((30, 100), "apple two Apple", fontsize=14)
    p0.insert_text((30, 140), "APPLE three", fontsize=14)
    p1 = doc.new_page(width=400, height=300)
    p1.insert_text((30, 60), "nothing here", fontsize=14)
    p2 = doc.new_page(width=400, height=300)
    p2.insert_text((30, 60), "apple final", fontsize=14)
    doc.save(path)
    doc.close()


def make_cjk_pdf(path: str) -> bool:
    if not CJK_FONT:
        return False
    doc = fitz.open()
    page = doc.new_page(width=500, height=300)
    page.insert_text((40, 70), "发票合计金额 100 元", fontsize=14, fontfile=CJK_FONT, fontname="cjk")
    page.insert_text((40, 110), "小计 200 元", fontsize=14, fontfile=CJK_FONT, fontname="cjk")
    page.insert_text((40, 150), "合计 300 元", fontsize=14, fontfile=CJK_FONT, fontname="cjk")
    doc.save(path)
    doc.close()
    return True


def region_mean(doc, page_no: int, rect) -> float:
    pix = pdfcore.render_region_pixmap(doc, page_no, fitz.Rect(rect), 240)
    data = pix.samples
    return sum(data) / max(1, len(data))


# --------------------------------------------------------------------------- #
# [1] pdfcore 文本检测 + 逐页搜索 + 旋转坐标
# --------------------------------------------------------------------------- #
def test_pdfcore() -> None:
    print("\n[1. pdfcore：文本检测 / 搜索 / 旋转坐标]")
    doc_a = pdfcore.open_document(os.path.join(SAMPLES, "sample_A.pdf"))
    doc_c = pdfcore.open_document(os.path.join(SAMPLES, "sample_C_scan.pdf"))
    check("文字页检测为有文本", pdfcore.page_has_text(doc_a, 0) is True)
    check("扫描页检测为无文本", pdfcore.page_has_text(doc_c, 0) is False)

    hits = pdfcore.search_page(doc_a, 0, "MARKER-A-001")
    check("sample_A 第 1 页命中 1 处 MARKER-A-001", len(hits) == 1, str(hits))
    x0, y0, x1, y1 = hits[0]
    check("命中矩形在页面范围内且尺寸合理",
          0 <= x0 < x1 <= 595 and 0 <= y0 < y1 <= 842 and (x1 - x0) > 40,
          f"{x0:.1f},{y0:.1f},{x1:.1f},{y1:.1f}")
    check("不区分大小写（小写查询同命中）",
          len(pdfcore.search_page(doc_a, 0, "marker-a-001")) == 1)
    check("同一页多处命中（MARKER-A 出现在 Page/标记行里 → 至少 1 处）",
          len(pdfcore.search_page(doc_a, 0, "Document A")) == 1)
    check("查无此词返回空列表", pdfcore.search_page(doc_a, 0, "NOT-EXIST-999") == [])
    check("空查询返回空列表", pdfcore.search_page(doc_a, 0, "") == [])
    check("纯图片页无文本层可搜（扫描件）", pdfcore.search_page(doc_c, 0, "SCAN-MARKER") == [])

    # 四个 /Rotate 角度：命中矩形必须落在视觉页内，渲染出来那块确实有字（不是空白）
    rot_path = os.path.join(TMP, "rot.pdf")
    make_rotated_pdf(rot_path)
    doc_r = pdfcore.open_document(rot_path)
    for i, rot in enumerate((0, 90, 180, 270)):
        page = doc_r[i]
        pw, ph = page.rect.width, page.rect.height
        h = pdfcore.search_page(doc_r, i, f"NEEDLE-{rot}")
        inside = (len(h) == 1 and 0 <= h[0][0] < h[0][2] <= pw + 0.01
                  and 0 <= h[0][1] < h[0][3] <= ph + 0.01)
        check(f"/Rotate={rot} 命中且矩形在视觉页内 ({pw:.0f}×{ph:.0f})", inside, str(h[:1]))
        if not inside:
            continue
        mean_hit = region_mean(doc_r, i, h[0])
        bg = fitz.Rect(pw - 60, ph - 50, pw - 5, ph - 5)
        mean_bg = region_mean(doc_r, i, bg)
        check(f"/Rotate={rot} 命中位置渲染确有文字（命中区 {mean_hit:.1f} < 背景 {mean_bg:.1f}）",
              mean_hit < 245 and mean_bg > 250 and mean_hit < mean_bg)
        if rot:
            # 若没乘 rotation_matrix，直接用未旋转坐标裁剪会落在别的区域/越界
            raw = page.search_for(f"NEEDLE-{rot}")[0]
            raw_in_visual = (0 <= raw.x0 and raw.x1 <= pw and 0 <= raw.y0 and raw.y1 <= ph
                             and abs(raw.x0 - h[0][0]) < 0.5 and abs(raw.y0 - h[0][1]) < 0.5)
            check(f"/Rotate={rot} 已换算到视觉坐标（未旋转坐标不重合）", not raw_in_visual,
                  f"raw={raw.x0:.1f},{raw.y0:.1f} visual={h[0][0]:.1f},{h[0][1]:.1f}")

    # 中文
    cjk_path = os.path.join(TMP, "cjk.pdf")
    if make_cjk_pdf(cjk_path):
        doc_cjk = pdfcore.open_document(cjk_path)
        check("中文 PDF 检测为有文本", pdfcore.page_has_text(doc_cjk, 0) is True)
        cjk_hits = pdfcore.search_page(doc_cjk, 0, "合计")
        check("中文搜索：合计 命中 2 处", len(cjk_hits) == 2, str(len(cjk_hits)))
        check("中文 + 数字混排能搜到（100）", len(pdfcore.search_page(doc_cjk, 0, "100")) == 1)
        pdfcore.close_quietly(doc_cjk)
    else:
        print("    （系统没有中文字体，跳过中文样例）")

    pdfcore.close_quietly(doc_a)
    pdfcore.close_quietly(doc_c)
    pdfcore.close_quietly(doc_r)


# --------------------------------------------------------------------------- #
# [2] 坐标换算（视觉 → 显示）
# --------------------------------------------------------------------------- #
def test_coords() -> None:
    print("\n[2. 坐标换算：视觉坐标 → 页面显示坐标]")
    src = QRectF(10, 20, 20, 20)      # x0=10,y0=20,x1=30,y1=40
    pw, ph = 595.0, 842.0

    def mapped(rot: int) -> QRectF:
        return visual_rect_to_display(10, 20, 30, 40, pw, ph, rot)

    check("rotate=0 原样", rect_close(mapped(0), src, 1e-6))
    check("rotate=90 → (ph-y, x)", rect_close(mapped(90), QRectF(802, 10, 20, 20), 1e-6),
          str(mapped(90)))
    check("rotate=180 → (pw-x, ph-y)", rect_close(mapped(180), QRectF(565, 802, 20, 20), 1e-6),
          str(mapped(180)))
    check("rotate=270 → (y, pw-x)", rect_close(mapped(270), QRectF(20, 565, 20, 20), 1e-6),
          str(mapped(270)))
    # 旋转 90 后显示页宽高互换：矩形必须落在 (ph, pw) 内
    r90 = mapped(90)
    check("rotate=90 结果落在互换后的显示页内",
          r90.left() >= 0 and r90.right() <= ph and r90.top() >= 0 and r90.bottom() <= pw)


# --------------------------------------------------------------------------- #
# [3] SearchEngine（模型层）
# --------------------------------------------------------------------------- #
def test_engine() -> None:
    print("\n[3. SearchEngine：是否可搜 / 命中列表 / 缓存与版本]")
    model = Model()
    _info, _refs = model.open_document(os.path.join(SAMPLES, "sample_C_scan.pdf"))
    model.insert_refs(_refs)
    eng = SearchEngine(model)
    check("只有扫描页 → has_any_text() False", eng.has_any_text() is False)
    check("page_counts = (0, 1)", eng.page_counts() == (0, 1), str(eng.page_counts()))
    check("扫描件搜索无结果", eng.search("SCAN") == [])

    # 追加一份有文字的 PDF（多文档混合）→ 有文字就算可搜
    _info, refs_a = model.open_document(os.path.join(SAMPLES, "sample_A.pdf"))
    model.insert_refs(refs_a)
    check("混入文字 PDF 后 has_any_text() True", eng.has_any_text() is True)
    check("page_counts = (5, 6)", eng.page_counts() == (5, 6), str(eng.page_counts()))

    hits = eng.search("MARKER-A")
    check("sample_A 每页 1 处 → 5 处命中", len(hits) == 5, str(len(hits)))
    check("命中按页面顺序、uid 与页面一致",
          [h.uid for h in hits] == [r.uid for r in model.pages[1:]])
    check("page_index 正确（第 1 页起）", [h.page_index for h in hits] == [1, 2, 3, 4, 5])
    check("命中矩形都在页面显示尺寸内",
          all(0 <= h.rect.x() and h.rect.right() <= 595.5
              and 0 <= h.rect.y() and h.rect.bottom() <= 842.5 for h in hits))
    check("空白查询返回空", eng.search("   ") == [])

    # 缓存：同一查询第二次走缓存、结果一致
    again = eng.search("marker-a")
    check("大小写不同共享缓存、结果一致", len(again) == 5 and again[0].rect == hits[0].rect)

    # 用户追加旋转：同一页 rotate 90 后命中矩形随之旋转到显示坐标
    first_uid = model.pages[1].uid
    before = hits[0].rect
    model.rotate_refs([first_uid], 90)
    rotated = [h for h in eng.search("MARKER-A") if h.uid == first_uid][0]
    check("ref.rotate=90 后命中矩形变化", not rect_close(rotated.rect, before))
    dw, dh = model.display_size(model.find(first_uid))
    check("旋转后的命中仍在显示页内",
          0 <= rotated.rect.x() and rotated.rect.right() <= dw + 0.5
          and 0 <= rotated.rect.y() and rotated.rect.bottom() <= dh + 0.5,
          f"display={dw:.0f}x{dh:.0f}")
    # 旋转只是坐标变换，换回视觉坐标应和原来一致
    pw, ph = model.page_size(model.find(first_uid))
    back = visual_rect_to_display(rotated.rect.x(), rotated.rect.y(),
                                  rotated.rect.right(), rotated.rect.bottom(), ph, pw, 270)
    check("rotate 90 的显示矩形逆变换回原视觉矩形",
          approx(back.x(), before.x()) and approx(back.y(), before.y())
          and approx(back.width(), before.width()) and approx(back.height(), before.height()),
          f"{back} vs {before}")

    # 版本变更（模拟涂黑后 bump）→ 旧缓存作废
    r0 = model.pages[1]
    model.bump(r0.doc_id, r0.page_no)
    check("bump 版本后 prune 掉旧缓存仍能正常搜索",
          len([h for h in eng.search("MARKER-A") if h.uid == first_uid]) == 1)

    model.close_all()
    check("关闭文档后 has_any_text() False", eng.has_any_text() is False)
    model.deleteLater()


# --------------------------------------------------------------------------- #
# [4~7] 界面
# --------------------------------------------------------------------------- #
def hit_canvas_rect(win, hit) -> QRectF:
    canvas = win.canvas
    item = canvas.items.get(hit.uid)
    if item is None:
        return QRectF()
    return canvas.mapFromScene(item.mapRectToScene(QRectF(hit.rect))).boundingRect()


def hit_in_viewport(win, hit) -> bool:
    r = hit_canvas_rect(win, hit)
    return win.canvas.viewport().rect().intersects(r)


def tint_of(win, hit):
    """抓当前视口，统计命中区域里的平均颜色（黄色高亮 → 红高蓝低）。"""
    view_rect = hit_canvas_rect(win, hit)
    img = win.canvas.viewport().grab().toImage()
    vp = win.canvas.viewport().rect()
    r = view_rect.adjusted(2, 2, -2, -2).intersected(vp)
    if r.width() < 2 or r.height() < 2:
        r = view_rect.intersected(vp)
    rs = gs = bs = 0
    n = 0
    for y in range(r.top(), r.bottom() + 1):
        for x in range(r.left(), r.right() + 1):
            c = img.pixelColor(x, y)
            rs += c.red()
            gs += c.green()
            bs += c.blue()
            n += 1
    if n == 0:
        return (0.0, 0.0, 0.0)
    return (rs / n, gs / n, bs / n)


def load_only(win, paths_in) -> None:
    win.close_document(ask=False)
    pump(60)
    win.open_files(paths_in, -1)
    pump(260)


def test_ui() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    settings = Settings(os.path.join(TMP, "settings.json"))
    theme.apply_palette(app, "dark")
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    win.activateWindow()
    pump(220)

    print("\n[4. 入口与布局：编辑菜单 + 工具栏放大镜按钮 + Ctrl+F 快捷键]")
    check("有 act_find 动作且快捷键是 Ctrl+F",
          hasattr(win, "act_find") and win.act_find.shortcut().toString() == "Ctrl+F",
          win.act_find.shortcut().toString() if hasattr(win, "act_find") else "无")
    edit_menu = None
    for menu in win.findChildren(QMenu):
        if menu.title() == "编辑":
            edit_menu = menu
            break
    check("「编辑」菜单里有「查找」项（同一个 act_find）",
          edit_menu is not None and win.act_find in edit_menu.actions()
          and win.act_find.text() == "查找",
          win.act_find.text())
    check("查找动作带放大镜图标（菜单/工具栏共用）",
          not win.act_find.icon().isNull())
    icon_img = win.act_find.icon().pixmap(24, 24).toImage()
    zoom_img = win.act_zoom_in.icon().pixmap(24, 24).toImage()
    ink = sum(1 for y in range(icon_img.height()) for x in range(icon_img.width())
              if icon_img.pixelColor(x, y).alpha() > 40)
    check("放大镜图标确实画出了线条（不是空图）", ink > 20, f"着色像素 {ink}")
    check("查找图标与缩放图标不是同一张（放大镜里无 +/-）", icon_img != zoom_img)
    toolbar = win.findChild(QToolBar)
    btn_find = toolbar.widgetForAction(win.act_find)
    check("工具栏上有查找按钮（图标在上 + 文字在下）",
          btn_find is not None and btn_find.text() == "查找"
          and btn_find.toolButtonStyle() == Qt.ToolButtonTextUnderIcon
          and not btn_find.icon().isNull(),
          "" if btn_find is None else f"{btn_find.text()} style={btn_find.toolButtonStyle()}")
    check("查找按钮提示里写有快捷键 Ctrl+F",
          btn_find is not None and "Ctrl+F" in btn_find.toolTip(), 
          "" if btn_find is None else btn_find.toolTip())
    win.apply_system_theme("light")
    pump(80)
    light_img = win.act_find.icon().pixmap(24, 24).toImage()
    check("切浅色主题后图标重新着色（与深色不同）", light_img != icon_img)
    win.apply_system_theme("dark")
    pump(80)
    check("未打开文档时搜索动作为禁用", win.act_find.isEnabled() is False)
    check("搜索条默认隐藏", win.search_bar.isVisible() is False)
    win.open_search()
    pump(50)
    check("未打开文档按 Ctrl+F 不弹搜索条", win.search_bar.isVisible() is False)
    check("并有状态栏提示", "先打开 PDF" in win.lbl_hint.text(), win.lbl_hint.text())

    # ---------------- 纯图片 PDF ----------------
    print("\n[5. 纯图片 PDF：工具栏下方提示不支持搜索]")
    load_only(win, [os.path.join(SAMPLES, "sample_C_scan.pdf")])
    check("导入扫描件 1 页", len(win.model.pages) == 1)
    check("有文档后搜索动作可用", win.act_find.isEnabled() is True)
    check("工具栏查找按钮随之启用", btn_find is not None and btn_find.isEnabled())
    QTest.mouseClick(btn_find, Qt.LeftButton)     # 点工具栏放大镜按钮打开搜索条
    pump(150)
    check("点工具栏「查找」按钮 → 搜索条出现", win.search_bar.isVisible() is True
          and win.search_mode == "image", f"visible={win.search_bar.isVisible()} mode={win.search_mode!r}")
    tb_bottom = toolbar.mapTo(win, QPoint(0, toolbar.height())).y()
    sb_top = win.search_bar.mapTo(win, QPoint(0, 0)).y()
    check("搜索条显示", win.search_bar.isVisible() is True)
    check("搜索条紧贴工具栏下方（无空隙）", abs(sb_top - tb_bottom) <= 1, f"{sb_top} vs {tb_bottom}")
    check("搜索条在画布上方", win.search_bar.geometry().top() < win.canvas.geometry().top())
    check("模式 = image（纯图片提示）", win.search_mode == "image", win.search_mode)
    check("提示文字可见且写明纯图片/不支持搜索",
          win.search_hint.isVisible() and "纯图片" in win.search_hint.text()
          and "不支持搜索" in win.search_hint.text(), win.search_hint.text())
    check("搜索框 / 上一条 / 下一条 都不显示",
          not win.search_input.isVisible() and not win.btn_search_prev.isVisible()
          and not win.btn_search_next.isVisible())
    check("没有任何高亮", win.canvas._search_marks == {} and win.search_hits == [])
    shot(win, "v4_search_image.png")
    win.btn_search_close.click()
    pump(60)
    check("点关闭 → 搜索条收起", win.search_bar.isVisible() is False and win.search_mode == "")

    # ---------------- 文本 PDF ----------------
    print("\n[6. 文字 PDF：搜索框 + 上一条/下一条 + 高亮]")
    load_only(win, [os.path.join(SAMPLES, "sample_A.pdf")])
    check("导入 sample_A 5 页", len(win.model.pages) == 5)
    t0 = time.perf_counter()
    win.act_find.trigger()
    pump(150)
    open_cost = time.perf_counter() - t0
    check("搜索条显示", win.search_bar.isVisible() is True)
    check("模式 = text", win.search_mode == "text", win.search_mode)
    check("搜索框可见且拿到焦点", win.search_input.isVisible()
          and (win.focusWidget() is win.search_input or win.search_input.hasFocus()),
          f"focus={type(win.focusWidget()).__name__}")
    check("纯图片提示隐藏", not win.search_hint.isVisible())
    check("上一条/下一条按钮可见（无结果时禁用）",
          win.btn_search_prev.isVisible() and win.btn_search_next.isVisible()
          and win.btn_search_prev.text() == "上一条" and win.btn_search_next.text() == "下一条"
          and not win.btn_search_prev.isEnabled() and not win.btn_search_next.isEnabled(),
          f"{win.btn_search_prev.text()} / {win.btn_search_next.text()}")
    check("打开搜索（5 页文字检测）耗时 < 0.5s", open_cost < 0.5, f"{open_cost * 1000:.0f}ms")

    win.search_input.setText("MARKER-A")
    pump(60)
    check("输入后防抖：160ms 内还没开始高亮（避免每敲一个字就全量搜）",
          win.search_hits == [])
    pump(320)
    check("防抖后命中 5 处（每页 1 处）", len(win.search_hits) == 5, str(len(win.search_hits)))
    check("计数显示 1 / 5", win.search_label.text() == "1 / 5", win.search_label.text())
    check("上一条/下一条按钮已启用",
          win.btn_search_prev.isEnabled() and win.btn_search_next.isEnabled())
    check("5 页各自画了 1 个高亮矩形",
          all(len(win.canvas.search_marks_for(r.uid)) == 1 for r in win.model.pages))
    check("当前项 = 第 1 页第 0 处",
          win.canvas.current_search_mark() == (win.model.pages[0].uid, 0),
          str(win.canvas.current_search_mark()))
    check("搜到结果后只勾选命中页（第 1 页）",
          win.canvas.selection == {win.model.pages[0].uid}
          and win.canvas.current_uid == win.model.pages[0].uid,
          str(len(win.canvas.selection)))
    pump(250)
    avg = tint_of(win, win.search_hits[0])
    check(f"高亮确实画在页面上（当前项橙黄：R-B={avg[0] - avg[2]:.0f}）",
          avg[0] - avg[2] > 40 and avg[0] > 150, f"RGB≈({avg[0]:.0f},{avg[1]:.0f},{avg[2]:.0f})")

    # 先把多页勾上，验证点上一条/下一条会把勾选改成「只有命中的那一页」
    win.canvas.select([win.model.pages[2].uid, win.model.pages[3].uid, win.model.pages[4].uid])
    pump(40)
    check("预置：先勾选第 3/4/5 页（3 页）", len(win.canvas.selection) == 3)
    # 下一条：定位到第 2 页
    win.btn_search_next.click()
    pump(160)
    check("点「下一条」→ 2 / 5", win.search_index == 1 and win.search_label.text() == "2 / 5",
          win.search_label.text())
    check("当前高亮切到第 2 页第 0 处",
          win.canvas.current_search_mark() == (win.model.pages[1].uid, 0),
          str(win.canvas.current_search_mark()))
    check("点「下一条」后 checkbox 只勾第 2 页（原多选被清掉，其余页未勾）",
          win.canvas.selection == {win.model.pages[1].uid}
          and win.canvas.current_uid == win.model.pages[1].uid
          and [win.canvas.items[r.uid].is_selected() for r in win.model.pages]
          == [False, True, False, False, False],
          str([win.canvas.items[r.uid].is_selected() for r in win.model.pages]))
    check("第 2 页命中已滚进视口（定位生效）", hit_in_viewport(win, win.search_hits[1]))
    check("状态栏显示定位页码", "第 2 页" in win.lbl_hint.text(), win.lbl_hint.text())
    # 非当前项的普通高亮（黄色，不含橙色描边）——抓第 1 页重新滚回去看颜色不如直接查绘制结果
    # 这里用页面渲染检查：普通高亮也带黄色调（把视口滚到第 1 页）
    win.canvas.centerOn(win.canvas.items[win.model.pages[0].uid].sceneBoundingRect().center())
    pump(160)
    avg0 = tint_of(win, win.search_hits[0])
    check(f"非当前命中仍是黄色高亮（R-B={avg0[0] - avg0[2]:.0f}）",
          avg0[0] - avg0[2] > 35 and avg0[0] > 150,
          f"RGB≈({avg0[0]:.0f},{avg0[1]:.0f},{avg0[2]:.0f})")

    win._goto_search(1)
    pump(120)
    win._goto_search(1)
    pump(160)
    check("连续下一条到 4 / 5（第 4 页）",
          win.search_index == 3 and win.canvas.current_search_mark()[0] == win.model.pages[3].uid
          and hit_in_viewport(win, win.search_hits[3]), win.search_label.text())
    check("checkbox 跟着走到第 4 页，仍只勾这一页",
          win.canvas.selection == {win.model.pages[3].uid},
          str([win.canvas.items[r.uid].is_selected() for r in win.model.pages]))
    win._goto_search(1)
    pump(220)
    check("到最后一处 5 / 5（第 5 页）并定位过去",
          win.search_index == 4 and win.search_label.text() == "5 / 5"
          and hit_in_viewport(win, win.search_hits[4]), win.search_label.text())
    check("checkbox 只勾第 5 页", win.canvas.selection == {win.model.pages[4].uid})
    shot(win, "v4_search_text.png")
    win._goto_search(1)
    pump(160)
    check("最后一个再点下一条 → 循环回 1 / 5（第 1 页）",
          win.search_index == 0 and hit_in_viewport(win, win.search_hits[0]))
    check("循环回来 checkbox 也只勾第 1 页", win.canvas.selection == {win.model.pages[0].uid})
    win._goto_search(-1)
    pump(160)
    check("第一个点上一条 → 循环到 5 / 5（第 5 页）",
          win.search_index == 4 and hit_in_viewport(win, win.search_hits[4]))
    check("点上一条 checkbox 只勾第 5 页", win.canvas.selection == {win.model.pages[4].uid})

    # 键盘：Enter 下一条 / Shift+Enter 上一条 / Esc 关闭
    QTest.keyClick(win.search_input, Qt.Key_Return)
    pump(160)
    check("Enter = 下一条（循环到 1 / 5）", win.search_index == 0, str(win.search_index))
    check("Enter 定位后 checkbox 只勾第 1 页", win.canvas.selection == {win.model.pages[0].uid})
    QTest.keyClick(win.search_input, Qt.Key_Return, Qt.ShiftModifier)
    pump(160)
    check("Shift+Enter = 上一条（回到 5 / 5）", win.search_index == 4, str(win.search_index))
    check("Shift+Enter 定位后 checkbox 只勾第 5 页", win.canvas.selection == {win.model.pages[4].uid})
    QTest.keyClick(win.search_input, Qt.Key_Escape)
    pump(80)

    # Esc 全局生效：焦点不在输入框（画布 / 按钮 / 工具栏）时也要能关掉搜索条
    win.act_find.trigger()
    pump(150)
    check("重开搜索条：Esc 快捷键动作随搜索条启用",
          win.search_bar.isVisible() and win.act_close_search.isEnabled())
    win.canvas.setFocus()
    pump(60)
    QTest.keyClick(win.canvas, Qt.Key_Escape)
    pump(80)
    check("焦点在画布上按 Esc → 关闭搜索条并清掉高亮",
          win.search_bar.isVisible() is False and win.search_mode == ""
          and win.canvas._search_marks == {} and win.search_hits == []
          and not win.act_close_search.isEnabled(),
          f"visible={win.search_bar.isVisible()} mode={win.search_mode!r}")
    win.act_find.trigger()
    pump(150)
    win.btn_search_next.setFocus()
    pump(40)
    QTest.keyClick(win.btn_search_next, Qt.Key_Escape)
    pump(80)
    check("焦点在「下一条」按钮上按 Esc → 同样关闭搜索条",
          win.search_bar.isVisible() is False and win.canvas._search_marks == {})
    win.act_find.trigger()
    pump(150)
    win.canvas.setFocus()
    pump(40)
    QTest.keyClick(win, Qt.Key_Escape)      # 发给主窗口（焦点控件仍是画布）
    pump(80)
    check("发给主窗口的 Esc 也关闭搜索条", win.search_bar.isVisible() is False)

    # 与标密模式叠加：搜索条开着时 Esc 先关搜索条，再按 Esc 才退出标密模式
    win._set_redact_mode(True)
    pump(60)
    win.act_find.trigger()
    pump(150)
    check("标密模式 + 搜索条同时开着（两条都在）",
          win.canvas.mode == "redact" and win.redact_bar.isVisible() and win.search_bar.isVisible())
    win.canvas.setFocus()
    pump(40)
    QTest.keyClick(win.canvas, Qt.Key_Escape)
    pump(80)
    check("第一次 Esc：只关搜索条，标密模式还在",
          win.search_bar.isVisible() is False and win.canvas.mode == "redact"
          and win.redact_bar.isVisible(),
          f"mode={win.canvas.mode} bar={win.search_bar.isVisible()}")
    QTest.keyClick(win.canvas, Qt.Key_Escape)
    pump(80)
    check("第二次 Esc：退出标密模式", win.canvas.mode == "browse" and not win.redact_bar.isVisible())

    # 纯图片提示条同样支持 Esc 关闭
    load_only(win, [os.path.join(SAMPLES, "sample_C_scan.pdf")])
    win.act_find.trigger()
    pump(150)
    check("纯图片提示条显示", win.search_bar.isVisible() and win.search_mode == "image")
    win.canvas.setFocus()
    pump(40)
    QTest.keyClick(win.canvas, Qt.Key_Escape)
    pump(80)
    check("纯图片提示条下焦点在画布按 Esc → 关闭提示条",
          win.search_bar.isVisible() is False and win.search_mode == "")
    # 回到 sample_A 继续后面的检查
    load_only(win, [os.path.join(SAMPLES, "sample_A.pdf")])
    win.act_find.trigger()
    pump(150)
    win.search_input.setText("MARKER-A")
    pump(340)
    check("重新搜索命中 5 处", len(win.search_hits) == 5 and win.search_bar.isVisible())
    QTest.keyClick(win.search_input, Qt.Key_Escape)
    pump(80)
    check("焦点在输入框按 Esc → 关闭搜索条并清掉高亮",
          win.search_bar.isVisible() is False and win.search_mode == ""
          and win.canvas._search_marks == {} and win.search_hits == [])

    # 再次 Ctrl+F：记住上次关键词，直接重新搜
    win.act_find.trigger()
    pump(150)
    check("再次 Ctrl+F 沿用上次关键词并重新高亮",
          win.search_input.text() == "MARKER-A" and len(win.search_hits) == 5,
          f"{win.search_input.text()!r} hits={len(win.search_hits)}")

    # 改关键词：从当前页开始定位；唯一命中
    win.search_input.setText("MARKER-A-003")
    pump(340)
    check("改词为 MARKER-A-003 → 1 / 1，定位到第 3 页",
          len(win.search_hits) == 1 and win.search_label.text() == "1 / 1"
          and win.search_hits[0].uid == win.model.pages[2].uid
          and hit_in_viewport(win, win.search_hits[0]),
          f"label={win.search_label.text()} uid_ok={win.search_hits and win.search_hits[0].uid == win.model.pages[2].uid}")
    check("其他页不再有高亮",
          len(win.canvas.search_marks_for(win.model.pages[0].uid)) == 0
          and len(win.canvas.search_marks_for(win.model.pages[2].uid)) == 1)
    win.search_input.setText("marker-a-003")
    pump(340)
    check("小写查询同样命中（不区分大小写）", len(win.search_hits) == 1)
    win.search_input.setText("NOPE-NOT-THERE")
    pump(340)
    check("查无结果：显示「无匹配」，无高亮，按钮禁用",
          win.search_label.text() == "无匹配" and win.canvas._search_marks == {}
          and not win.btn_search_prev.isEnabled() and not win.btn_search_next.isEnabled(),
          win.search_label.text())
    win.search_input.setText("   ")
    pump(340)
    check("全是空白：不搜索、清空计数和高亮",
          win.search_hits == [] and win.search_label.text() == "" and win.canvas._search_marks == {})
    win.search_input.setText("  Document  ")
    pump(340)
    check("首尾空格自动忽略（Document 命中 5 页），并从当前勾选的第 3 页开始定位（3 / 5）",
          len(win.search_hits) == 5 and win.search_label.text() == "3 / 5"
          and win.canvas.selection == {win.model.pages[2].uid}
          and win.canvas.current_search_mark() == (win.model.pages[2].uid, 0),
          f"{len(win.search_hits)} {win.search_label.text()}")

    # ---------------- 同页多处命中 + 中文 ----------------
    print("\n[7. 同页多处高亮 / 中文搜索]")
    multi_path = os.path.join(TMP, "multi.pdf")
    make_multi_pdf(multi_path)
    load_only(win, [multi_path])
    win.search_bar.setVisible(True)
    win._activate_central_layout()
    win.open_search()
    pump(120)
    win.search_input.setText("apple")
    pump(340)
    uids = [r.uid for r in win.model.pages]
    check("apple 共 5 处命中（第 1 页 4 处 + 第 3 页 1 处）", len(win.search_hits) == 5,
          str(len(win.search_hits)))
    marks0 = win.canvas.search_marks_for(uids[0])
    check("第 1 页有 4 个高亮矩形且互不重合",
          len(marks0) == 4 and len({(round(m.x(), 1), round(m.y(), 1)) for m in marks0}) == 4,
          str(len(marks0)))
    seen = []
    seen_sel = []
    for _ in range(5):
        seen.append(win.canvas.current_search_mark())
        seen_sel.append(win.canvas.selection == {win.search_hits[win.search_index].uid})
        win._goto_search(1)
        pump(80)
    check("下一条依次走过同页 4 处再切到第 3 页（页内序号 0..3）",
          seen[:4] == [(uids[0], i) for i in range(4)] and seen[4] == (uids[2], 0), str(seen))
    check("同页多处切换时始终只勾选所在的那一页（第 3 页那处才把勾移到第 3 页）",
          all(seen_sel), str(seen_sel))
    check("循环一圈回到 (第 1 页, 第 0 处)", win.canvas.current_search_mark() == (uids[0], 0))
    check("循环回来 checkbox 只勾第 1 页", win.canvas.selection == {uids[0]},
          str(len(win.canvas.selection)))
    check("计数显示 1 / 5", win.search_label.text() == "1 / 5", win.search_label.text())

    cjk_path = os.path.join(TMP, "cjk.pdf")
    if make_cjk_pdf(cjk_path):
        load_only(win, [cjk_path])
        win.open_search()
        pump(120)
        win.search_input.setText("合计")
        pump(340)
        check("中文「合计」命中 2 处", len(win.search_hits) == 2, str(len(win.search_hits)))
        check("同页 2 个高亮矩形", len(win.canvas.search_marks_for(win.model.pages[0].uid)) == 2)
        check("计数 1 / 2", win.search_label.text() == "1 / 2", win.search_label.text())
        win._goto_search(1)
        pump(120)
        check("中文下一条 → 2 / 2", win.search_label.text() == "2 / 2"
              and win.canvas.current_search_mark() == (win.model.pages[0].uid, 1),
              str(win.canvas.current_search_mark()))

    # ---------------- 带 /Rotate 的页 + 用户旋转 ----------------
    print("\n[8. 带 /Rotate 页面 + 旋转页面后的高亮联动]")
    load_only(win, [os.path.join(SAMPLES, "sample_B.pdf")])
    win.open_search()
    pump(120)
    win.search_input.setText("MARKER-B-002")
    pump(360)
    check("sample_B 搜到 1 处（第 2 页，文档 /Rotate=90）", len(win.search_hits) == 1
          and win.search_hits[0].uid == win.model.pages[1].uid, str(len(win.search_hits)))
    ref = win.model.pages[1]
    hit = win.search_hits[0]
    dw, dh = win.model.display_size(ref)
    check("命中矩形在旋转后的显示页内", 0 <= hit.rect.x() and hit.rect.right() <= dw + 0.5
          and 0 <= hit.rect.y() and hit.rect.bottom() <= dh + 0.5,
          f"rect=({hit.rect.x():.1f},{hit.rect.y():.1f},{hit.rect.width():.1f},{hit.rect.height():.1f}) display={dw:.0f}x{dh:.0f}")
    visual = pdfcore.search_page(win.model.doc_of(ref), ref.page_no, "MARKER-B-002")[0]
    visual_xywh = (visual[0], visual[1], visual[2] - visual[0], visual[3] - visual[1])
    back = win.canvas._display_to_visual(ref, hit.rect)
    check("显示坐标经画布逆变换 = pdfcore 视觉坐标",
          all(approx(a, b) for a, b in zip(back, visual_xywh)),
          f"back={tuple(round(v, 1) for v in back)} visual={tuple(round(v, 1) for v in visual_xywh)}")
    check("命中已滚进视口", hit_in_viewport(win, hit))
    check("命中页（第 2 页）被唯一勾选",
          win.canvas.selection == {ref.uid}
          and [win.canvas.items[r.uid].is_selected() for r in win.model.pages] == [False, True],
          str([win.canvas.items[r.uid].is_selected() for r in win.model.pages]))
    pump(250)
    avg = tint_of(win, hit)
    check(f"旋转页上的高亮位置正确（R-B={avg[0] - avg[2]:.0f}）", avg[0] - avg[2] > 40,
          f"RGB≈({avg[0]:.0f},{avg[1]:.0f},{avg[2]:.0f})")

    # 用户把这一页再右转 90°：命中跟着页面转，仍保持当前项
    win.canvas.select([ref.uid])
    win.rotate(90)
    pump(300)
    ref2 = win.model.pages[1]
    check("旋转后仍 1 处命中、当前项保留", len(win.search_hits) == 1
          and win.search_index == 0 and win.search_hits[0].uid == ref2.uid and ref2.rotate == 90,
          f"rotate={ref2.rotate} hits={len(win.search_hits)} idx={win.search_index}")
    hit2 = win.search_hits[0]
    dw2, dh2 = win.model.display_size(ref2)
    check("旋转后命中矩形落在新的显示页内（宽高互换）",
          0 <= hit2.rect.x() and hit2.rect.right() <= dw2 + 0.5
          and 0 <= hit2.rect.y() and hit2.rect.bottom() <= dh2 + 0.5,
          f"display={dw2:.0f}x{dh2:.0f}")
    check("旋转后高亮矩形跟着变（不是旧位置）", not rect_close(hit2.rect, hit.rect))
    back2 = win.canvas._display_to_visual(ref2, hit2.rect)
    check("旋转后逆变换仍 = 原视觉命中矩形",
          all(approx(a, b) for a, b in zip(back2, visual_xywh)),
          f"back={tuple(round(v, 1) for v in back2)} visual={tuple(round(v, 1) for v in visual_xywh)}")
    pump(200)
    avg2 = tint_of(win, hit2)
    check(f"旋转后高亮画在新位置（R-B={avg2[0] - avg2[2]:.0f}）", avg2[0] - avg2[2] > 40)
    win.undo()
    pump(300)
    ref3 = win.model.pages[1]
    check("撤销旋转后命中回到原位", len(win.search_hits) == 1 and ref3.rotate == 0
          and rect_close(win.search_hits[0].rect, hit.rect),
          f"rotate={ref3.rotate}")

    # 搜索开着时再拖入一份纯图片 PDF：仍可搜（有文字的页还在）
    win.open_files([os.path.join(SAMPLES, "sample_C_scan.pdf")], -1)
    pump(300)
    check("追加扫描页后仍为文字模式，命中不变",
          len(win.model.pages) == 3 and win.search_mode == "text"
          and len(win.search_hits) == 1 and win.search_label.text() == "1 / 1",
          f"mode={win.search_mode} hits={len(win.search_hits)}")
    win.close_document(ask=False)
    pump(120)
    check("关闭文档 → 搜索条收起、高亮清空",
          win.search_bar.isVisible() is False and win.search_mode == ""
          and win.canvas._search_marks == {} and win.search_hits == [])

    # ---------------- 涂黑 / 撤销 与搜索联动 ----------------
    print("\n[9. 涂黑 / 撤销后自动刷新命中]")
    load_only(win, [os.path.join(SAMPLES, "sample_A.pdf")])
    win.open_search()
    pump(120)
    win.search_input.setText("MARKER-A")
    pump(360)
    check("涂黑前 5 处命中", len(win.search_hits) == 5)
    check("涂黑前 checkbox 勾在第 1 页（当前命中页）",
          win.canvas.selection == {win.model.pages[0].uid})
    # 用户另选了别的页（多选）：涂黑刷新属于后台重算，不应清掉用户的选择
    win.canvas.select([win.model.pages[2].uid, win.model.pages[3].uid])
    pump(40)
    ref0 = win.model.pages[0]
    visual0 = pdfcore.search_page(win.model.doc_of(ref0), ref0.page_no, "MARKER-A-001")
    win.model.apply_redactions(ref0, visual0)
    pump(320)
    check("涂黑抹掉第 1 页的标记后：命中变 4 处，第 1 页不再高亮",
          len(win.search_hits) == 4
          and all(h.uid != ref0.uid for h in win.search_hits)
          and win.canvas.search_marks_for(ref0.uid) == [],
          f"hits={len(win.search_hits)}")
    check("当前项自动顺延到下一处（第 2 页，1 / 4）",
          win.search_label.text() == "1 / 4"
          and win.canvas.current_search_mark() == (win.model.pages[1].uid, 0),
          f"{win.search_label.text()} {win.canvas.current_search_mark()}")
    check("后台刷新不打乱用户已有的多选（仍是第 3/4 页）",
          win.canvas.selection == {win.model.pages[2].uid, win.model.pages[3].uid})
    win.btn_search_next.click()
    pump(120)
    check("点「下一条」后 checkbox 改成只勾新命中页（第 3 页）",
          win.canvas.selection == {win.model.pages[2].uid}
          and win.search_label.text() == "2 / 4",
          f"{win.search_label.text()} sel={len(win.canvas.selection)}")
    win.undo()
    pump(360)
    check("撤销涂黑后恢复 5 处命中、第 1 页重新高亮，当前项停在原命中页",
          len(win.search_hits) == 5
          and len(win.canvas.search_marks_for(ref0.uid)) == 1
          and win.canvas.current_search_mark() == (win.model.pages[2].uid, 0)
          and win.search_label.text() == "3 / 5"
          and win.canvas.selection == {win.model.pages[2].uid},
          f"hits={len(win.search_hits)} label={win.search_label.text()}")

    # ---------------- 删到只剩图片页：自动切回纯图片提示；撤销恢复 ----------------
    print("\n[9b. 删掉所有文字页 → 自动切纯图片提示，撤销恢复搜索]")
    load_only(win, [os.path.join(SAMPLES, "sample_A.pdf"),
                    os.path.join(SAMPLES, "sample_C_scan.pdf")])
    win.open_search()
    pump(120)
    win.search_input.setText("MARKER-A")
    pump(360)
    check("5 页文字 + 1 页扫描：命中 5 处", len(win.search_hits) == 5, str(len(win.search_hits)))
    scan_uid = win.model.pages[5].uid
    text_uids = [r.uid for r in win.model.pages[:5]]
    win.canvas.select(text_uids)
    win.delete_pages()
    pump(320)
    check("删光文字页后只剩 1 页扫描件 → 自动切到纯图片提示",
          len(win.model.pages) == 1 and win.search_mode == "image"
          and win.search_hint.isVisible() and not win.search_input.isVisible()
          and win.search_hits == [] and win.canvas._search_marks == {},
          f"mode={win.search_mode} hits={len(win.search_hits)}")
    win.undo()
    pump(380)
    win.canvas.select([1])
    win.canvas.clear_selection()
    check("撤销删除 → 自动切回搜索模式并按原关键词重新高亮",
          len(win.model.pages) == 6 and win.search_mode == "text"
          and win.search_input.isVisible() and len(win.search_hits) == 5
          and win.search_label.text() == "1 / 5",
          f"mode={win.search_mode} hits={len(win.search_hits)} {win.search_label.text()}")
    check("扫描页仍无高亮、文字页各有 1 个高亮",
          win.canvas.search_marks_for(scan_uid) == []
          and all(len(win.canvas.search_marks_for(r.uid)) == 1 for r in win.model.pages[:5]))

    # ---------------- 浅色主题样式 ----------------
    print("\n[10. 主题样式]")
    check("深/浅两套样式都有 searchBar 与提示色",
          "searchBar" in theme.stylesheet("dark") and "searchBar" in theme.stylesheet("light")
          and theme.colors("dark")["warn"] != theme.colors("light")["warn"])
    win.apply_system_theme("light")
    pump(120)
    check("切浅色主题后搜索条仍正常显示",
          win.search_bar.isVisible() and win.search_mode == "text")
    win.apply_system_theme("dark")
    pump(80)

    # ---------------- 模拟「双击关联的 PDF 启动」：命令行打开 + 真实快捷键 ----------------
    print("\n[11. 启动时由命令行打开 PDF（文件关联双击）→ Ctrl+F / Esc]")
    w2 = MainWindow(Settings(os.path.join(TMP, "settings_startup.json")))
    w2._ask_on_close = False
    w2.resize(1360, 880)
    w2.show()
    w2.activateWindow()
    pump(220)
    files = pdfcore.iter_pdf_paths([os.path.join(SAMPLES, "sample_A.pdf")])
    QTimer.singleShot(30, lambda: w2.open_files(files, -1))   # 与 main.py 启动时一致
    pump(650)
    check("命令行启动后自动打开 PDF（5 页）", len(w2.model.pages) == 5, str(len(w2.model.pages)))
    check("启动路径下搜索动作可用、搜索条初始隐藏",
          w2.act_find.isEnabled() and w2.search_bar.isVisible() is False)
    w2.canvas.setFocus()
    pump(40)
    QTest.keyClick(w2.canvas, Qt.Key_F, Qt.ControlModifier)        # 真实 Ctrl+F 快捷键
    pump(200)
    check("命令行打开后按 Ctrl+F（焦点在画布）→ 搜索条出现且为文字模式",
          w2.search_bar.isVisible() and w2.search_mode == "text"
          and w2.search_input.isVisible(),
          f"visible={w2.search_bar.isVisible()} mode={w2.search_mode!r}")
    check("Ctrl+F 后输入框拿到焦点", w2.focusWidget() is w2.search_input,
          type(w2.focusWidget()).__name__)
    w2.search_input.setText("MARKER-A")
    pump(340)
    check("启动路径下搜索照常命中 5 处并高亮",
          len(w2.search_hits) == 5 and w2.search_label.text() == "1 / 5"
          and all(len(w2.canvas.search_marks_for(r.uid)) == 1 for r in w2.model.pages),
          f"hits={len(w2.search_hits)}")
    w2.canvas.setFocus()
    pump(40)
    QTest.keyClick(w2.canvas, Qt.Key_Escape)
    pump(100)
    check("启动路径下焦点在画布按 Esc → 搜索条关闭",
          w2.search_bar.isVisible() is False and w2.canvas._search_marks == {})

    # 同样的启动方式换成纯图片 PDF
    w2.close_document(ask=False)
    pump(120)
    files = pdfcore.iter_pdf_paths([os.path.join(SAMPLES, "sample_C_scan.pdf")])
    QTimer.singleShot(30, lambda: w2.open_files(files, -1))
    pump(600)
    check("命令行启动后自动打开扫描件（1 页）", len(w2.model.pages) == 1)
    w2.canvas.setFocus()
    pump(40)
    QTest.keyClick(w2.canvas, Qt.Key_F, Qt.ControlModifier)
    pump(200)
    check("扫描件启动后按 Ctrl+F → 显示纯图片提示条",
          w2.search_bar.isVisible() and w2.search_mode == "image"
          and w2.search_hint.isVisible(),
          f"visible={w2.search_bar.isVisible()} mode={w2.search_mode!r}")
    QTest.keyClick(w2.canvas, Qt.Key_Escape)
    pump(100)
    check("提示条下按 Esc → 关闭", w2.search_bar.isVisible() is False)
    w2.close()
    pump(100)
    w2.deleteLater()

    win.close()
    pump(100)
    win.deleteLater()


def main() -> int:
    test_pdfcore()
    test_coords()
    test_engine()
    test_ui()
    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    if FAIL:
        print("失败项：" + "、".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())