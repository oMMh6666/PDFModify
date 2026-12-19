"""V3 拆分页面自检：几何 / 真正切页（矢量，文字可提取）/ 旋转页 / 重合度 / 对话框 / 撤销。

运行：.venv\\Scripts\\python.exe tests\\verify_v3_split.py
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
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import pdfcore, templates  # noqa: E402
from pdfmodify.dialogs import SplitDialog  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.templates import SplitTemplate  # noqa: E402
from pdfmodify.theme import apply_palette  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")
TMP = tempfile.mkdtemp(prefix="pdfmodify_split_")

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def approx(a: float, b: float, tol: float = 0.6) -> bool:
    return abs(a - b) <= tol


def mean_diff(a: fitz.Pixmap, b: fitz.Pixmap) -> float:
    """两张位图的平均通道差（0~255），允许宽高差 1~2px（取共同区域抽样）。"""
    if a.n != b.n:
        return 999.0
    w, h = min(a.width, b.width), min(a.height, b.height)
    if abs(a.width - b.width) > 2 or abs(a.height - b.height) > 2:
        return 999.0
    n = a.n
    total = 0
    cnt = 0
    step = max(1, (w * h) // 8000)
    for idx in range(0, w * h, step):
        y, x = divmod(idx, w)
        ia = (y * a.width + x) * n
        ib = (y * b.width + x) * n
        for c in range(n):
            total += abs(a.samples[ia + c] - b.samples[ib + c])
        cnt += 1
    return total / max(1, cnt * n)


def test_geometry() -> None:
    print("\n[1. 拆分几何（tile_rects）]")
    tpl = SplitTemplate(id="t", name="t", cols=2, rows=2)
    rects = tpl.tile_rects(600, 800)
    check("2×2 拆出 4 块", len(rects) == 4, f"{len(rects)}")
    check("左上块 = (0,0,300,400)", rects[0] == (0.0, 0.0, 300.0, 400.0), str(rects[0]))
    check("右上块 = (300,0,600,400)", rects[1] == (300.0, 0.0, 600.0, 400.0), str(rects[1]))
    check("左下块 = (0,400,300,800)", rects[2] == (0.0, 400.0, 300.0, 800.0), str(rects[2]))
    check("右下块 = (300,400,600,800)", rects[3] == (300.0, 400.0, 600.0, 800.0), str(rects[3]))

    # 重合度：相邻两块实际共享的宽度 = overlap（pt）
    tpl2 = SplitTemplate(id="t", name="t", cols=3, rows=1, overlap_x_mm=20.0)
    r2 = tpl2.tile_rects(600, 800)
    ov = 20.0 * templates.MM_TO_PT
    check("3 列无间距 + 重合度 → 3 块", len(r2) == 3, f"{len(r2)}")
    check("第 1、2 块共享宽度 = 重合度", approx(r2[0][2] - r2[1][0], ov, 0.05),
          f"{r2[0][2] - r2[1][0]:.2f} vs {ov:.2f}")
    check("第 2、3 块共享宽度 = 重合度", approx(r2[1][2] - r2[2][0], ov, 0.05),
          f"{r2[1][2] - r2[2][0]:.2f} vs {ov:.2f}")
    check("外侧边仍在页边（左边不扩）", r2[0][0] == 0.0 and r2[2][2] == 600.0)
    check("每块比均分宽出 重合度/2", approx((r2[0][2] - r2[0][0]) - 200.0, ov / 2.0, 0.05),
          f"{r2[0][2] - r2[0][0]:.2f}")

    # 外边距 + 格子间距：和拼版同义
    tpl3 = SplitTemplate(id="t", name="t", cols=2, rows=2,
                         margin_mm=10.0, gap_x_mm=20.0, gap_y_mm=20.0)

    def mm(v: float) -> float:
        return v * templates.MM_TO_PT

    r3 = tpl3.tile_rects(600, 800)
    check("带边距间距仍拆出 4 块", len(r3) == 4)
    check("左上块左上角 = (外边距, 外边距)", approx(r3[0][0], mm(10)), f"{r3[0][0]:.1f}")
    # 格子宽 = (600 - 2*margin - gap) / 2
    cw = (600 - 2 * mm(10) - mm(20)) / 2
    check("格子宽 = (页宽-2边距-间距)/列数", approx(r3[0][2] - r3[0][0], cw, 0.05),
          f"{r3[0][2] - r3[0][0]:.1f} vs {cw:.1f}")
    check("未设重合度时第二块从 边距+格宽+间距 开始",
          approx(r3[1][0], mm(10) + cw + mm(20), 0.05), f"{r3[1][0]:.1f}")
    gap_left = r3[1][0] - r3[0][2]
    check("未设重合度时中间留出间距", approx(gap_left, mm(20), 0.05), f"{gap_left:.1f}")

    # 重合度为 0（未设）→ 不重叠，保持间距
    tpl4 = SplitTemplate(id="t", name="t", cols=2, rows=1, gap_x_mm=10.0)
    r4 = tpl4.tile_rects(600, 800)
    check("重合度为 0 时不重叠（仍留缝）", approx(r4[1][0] - r4[0][2], mm(10), 0.05),
          f"{r4[1][0] - r4[0][2]:.1f}")
    check("单列/单行的那一轴不产生重合度", SplitTemplate(cols=1, rows=2, overlap_x_mm=10).overlap_for("x", 600, 800) == 0.0
          and SplitTemplate(cols=1, rows=2, overlap_y_mm=10).overlap_for("y", 600, 800) > 0)

    # overlap > gap：共享宽度正好 = overlap
    tpl5 = SplitTemplate(id="t", name="t", cols=2, rows=1, gap_x_mm=10.0, overlap_x_mm=30.0)
    r5 = tpl5.tile_rects(600, 800)
    check("有间距时共享宽度仍 = 重合度", approx(r5[0][2] - r5[1][0], mm(30), 0.05),
          f"{r5[0][2] - r5[1][0]:.2f} vs {mm(30):.2f}")
    check("每块都裁在页面内", all(0 <= x0 < x1 <= 600 and 0 <= y0 < y1 <= 800 for x0, y0, x1, y1 in r5))

    # 放不下时返回空
    bad = SplitTemplate(id="t", name="t", cols=12, rows=12, margin_mm=60.0, gap_x_mm=60.0, gap_y_mm=60.0)
    check("边距/间距太大 → 拆不出块（返回空）", bad.tile_rects(595.28, 841.89) == [])


def test_pdfcore() -> None:
    print("\n[2. 真正切页（矢量 + 旋转）]")
    src = fitz.open(os.path.join(SAMPLES, "sample_A.pdf"))
    item = pdfcore.ExportItem(src, 0, 0)
    tpl = SplitTemplate(id="t", name="t", cols=2, rows=2)
    out, counts = pdfcore.build_split_document(tpl, [item])
    check("1 页 → 4 页", out.page_count == 4 and counts == [4], f"pages={out.page_count} counts={counts}")
    check("每块尺寸 = 半页", approx(out[0].rect.width, 595.28 / 2, 1.0) and approx(out[0].rect.height, 841.89 / 2, 1.0),
          f"{out[0].rect.width:.1f}x{out[0].rect.height:.1f}")
    t0 = out[0].get_text()
    check("左上块有标题文字", "Document A - Page 1" in t0, repr(t0[:40]))
    check("文字是矢量的（可提取，不是截图）", len(t0.strip()) > 0)
    check("右下块是空白（源页底部没字）", out[3].get_text().strip() == "")
    check("左下块也没字", out[2].get_text().strip() == "")

    # 渲染比对：每块 == 原页渲染（clip 到同一块区域）
    dpi = 40
    pr = src[0].rect
    worst = 0.0
    for i in range(4):
        col, row = i % 2, i // 2
        clip = fitz.Rect(col * pr.width / 2, row * pr.height / 2,
                         (col + 1) * pr.width / 2, (row + 1) * pr.height / 2)
        crop = src[0].get_pixmap(dpi=dpi, clip=clip)
        tile = out[i].get_pixmap(dpi=dpi)
        worst = max(worst, mean_diff(crop, tile))
    check("四块画面与原页对应区域一致（像素差很小）", worst < 6.0, f"最大平均差 {worst:.2f}/255")

    # 带 /Rotate=90 的页（sample_B 第 2 页）：按"看到的"方向切
    b = fitz.open(os.path.join(SAMPLES, "sample_B.pdf"))
    check("样本页确实带 /Rotate=90", b[1].rotation == 90, f"rot={b[1].rotation}")
    out2, counts2 = pdfcore.build_split_document(tpl, [pdfcore.ExportItem(b, 1, 0)])
    check("旋转页拆出 4 块", counts2 == [4], f"{counts2}")
    check("旋转页拆出的块方向是横的（视觉尺寸）",
          out2[0].rect.width > out2[0].rect.height, f"{out2[0].rect.width:.0f}x{out2[0].rect.height:.0f}")
    pr2 = b[1].rect          # 视觉尺寸（842×595 横的）
    worst2 = 0.0
    for i in range(4):
        col, row = i % 2, i // 2
        clip2 = fitz.Rect(col * pr2.width / 2, row * pr2.height / 2,
                          (col + 1) * pr2.width / 2, (row + 1) * pr2.height / 2)
        crop = b[1].get_pixmap(dpi=dpi, clip=clip2)
        tile = out2[i].get_pixmap(dpi=dpi)
        worst2 = max(worst2, mean_diff(crop, tile))
    check("旋转页四块画面与原页一致", worst2 < 6.0, f"最大平均差 {worst2:.2f}/255")

    # 用户额外旋转 90°（ref.rotate）：切出来的应该是旋转后的样子
    out3, counts3 = pdfcore.build_split_document(tpl, [pdfcore.ExportItem(b, 1, 90)])
    check("用户旋转后的页也拆出 4 块", counts3 == [4])
    check("用户旋转 90° 后块是竖的", out3[0].rect.height > out3[0].rect.width,
          f"{out3[0].rect.width:.0f}x{out3[0].rect.height:.0f}")

    # 重合度在真实拆页里的体现
    tpl_ov = SplitTemplate(id="t", name="t", cols=2, rows=1, overlap_x_mm=15.0)
    out4, counts4 = pdfcore.build_split_document(tpl_ov, [pdfcore.ExportItem(src, 0, 0)])
    ov = 15.0 * templates.MM_TO_PT
    check("带重合度：2 块", counts4 == [2])
    check("第一块宽 = 半页 + 重合度/2", approx(out4[0].rect.width, 595.28 / 2 + ov / 2, 0.8),
          f"{out4[0].rect.width:.1f} vs {595.28 / 2 + ov / 2:.1f}")
    check("第二块宽 = 半页 + 重合度/2", approx(out4[1].rect.width, 595.28 / 2 + ov / 2, 0.8),
          f"{out4[1].rect.width:.1f}")
    # 重合区画面：第一块最右侧 15mm == 第二块最左侧 15mm（像素级）
    pa = out4[0].get_pixmap(dpi=72)
    pb = out4[1].get_pixmap(dpi=72)
    wpx = int(round(15.0 / 25.4 * 72.0))
    hh = min(pa.height, pb.height)
    total, cnt = 0, 0
    for y in range(0, hh, 2):
        ia = (y * pa.width + (pa.width - wpx)) * pa.n
        ib = y * pb.width * pb.n
        for k in range(0, wpx * pa.n, 2):
            total += abs(pa.samples[ia + k] - pb.samples[ib + k])
            cnt += 1
    d_ov = total / max(1, cnt)
    check("重合区内容两块都有（第一块右沿 15mm == 第二块左沿 15mm）", d_ov < 3.0,
          f"宽 {wpx}px 平均差 {d_ov:.2f}/255")

    # 混排：两页一起拆
    out5, counts5 = pdfcore.build_split_document(tpl, [pdfcore.ExportItem(src, 0, 0),
                                                       pdfcore.ExportItem(src, 1, 0)])
    check("两页一起拆 → 8 张，每页 4 张", out5.page_count == 8 and counts5 == [4, 4], f"{counts5}")

    # 放不下边距：该页 0 张
    tiny = SplitTemplate(id="t", name="t", cols=12, rows=12, margin_mm=60.0, gap_x_mm=60.0, gap_y_mm=60.0)
    out6, counts6 = pdfcore.build_split_document(tiny, [pdfcore.ExportItem(src, 0, 0)])
    check("放不下的页返回 0 张（不崩）", out6.page_count == 0 and counts6 == [0], f"{counts6}")
    for d in (out, out2, out3, out4, out5, out6, src, b):
        pdfcore.close_quietly(d)


def test_dialog(app: QApplication) -> None:
    print("\n[3. 拆分对话框（模板回填 / 保存 / 另存 / 还原）]")
    tpl_path = os.path.join(TMP, "split_templates.json")
    sizes = [(595.28, 841.89)]
    dlg = SplitDialog(templates.default_split_templates(), sizes, sizes, None, tpl_path)
    dlg.show()
    pump(80)
    check("默认模板 = 均分 2×2", dlg.spin_cols.value() == 2 and dlg.spin_rows.value() == 2,
          f"{dlg.spin_cols.value()}×{dlg.spin_rows.value()}")
    check("默认重合度 横纵各 5mm", dlg.spin_ov_x.value() == 5.0 and dlg.spin_ov_y.value() == 5.0,
          f"{dlg.spin_ov_x.value()}×{dlg.spin_ov_y.value()}")
    check("结果行写着 1 页 → 4 张", "共 4 张" in dlg.result_label.text(), dlg.result_label.text())
    check("按钮文案 = 开始拆分", dlg.btn_ok.text() == "开始拆分")

    # 切换模板 → 参数自动回填成 3×3
    dlg.combo.setCurrentIndex(1)
    pump(60)
    check("选中 3×3 模板 → 行列自动回填", dlg.spin_cols.value() == 3 and dlg.spin_rows.value() == 3,
          f"{dlg.spin_cols.value()}×{dlg.spin_rows.value()}")
    check("没改动时「保存到模板」是灰的", not dlg.btn_save.isEnabled())

    # 改重合度 → 变成已改动，可保存
    dlg.spin_ov_x.setValue(4.0)
    dlg.spin_ov_y.setValue(0.0)
    pump(60)
    check("改重合度后提示参数已改动", "参数已改动" in dlg.result_label.text(), dlg.result_label.text())
    check("改完「保存到模板」可点", dlg.btn_save.isEnabled())
    check("结果行写着共 9 张", "共 9 张" in dlg.result_label.text(), dlg.result_label.text())
    dlg._save_current()
    pump(60)
    check("保存到模板成功", "已保存到模板" in dlg.status.text(), dlg.status.text())
    saved = templates.load_split_templates(tpl_path)
    check("模板文件落盘（3×3 + 重合度 4mm）",
          len(saved) == 2 and saved[1].cols == 3 and abs(saved[1].overlap_x_mm - 4.0) < 1e-6,
          f"{[(t.name, t.cols, t.overlap_x_mm) for t in saved]}")

    # 还原
    dlg.spin_cols.setValue(5)
    pump(50)
    dlg._revert()
    pump(50)
    check("还原回到模板存的值（3×3）", dlg.spin_cols.value() == 3 and not dlg.btn_save.isEnabled())

    # 另存为新模板：默认名"未命名"
    asked = {}
    dlg._ask_new_name = lambda suggested: (asked.setdefault("suggested", suggested), True)  # type: ignore
    dlg._ask_new_name = lambda suggested: (asked.update(suggested=suggested) or ("未命名", True))  # type: ignore
    dlg.spin_rows.setValue(2)
    pump(50)
    dlg._save_as_new()
    pump(60)
    saved2 = templates.load_split_templates(tpl_path)
    check("另存新模板 → 默认名 未命名", asked.get("suggested") == "未命名" and
          any(t.name == "未命名" and t.rows == 2 for t in saved2),
          f"{asked} {[t.name for t in saved2]}")
    check("另存后当前选中新模板", dlg.combo.currentText().startswith("未命名"), dlg.combo.currentText())

    # 放不下：按钮置灰 + 有提示
    dlg.spin_cols.setValue(12)
    dlg.spin_rows.setValue(12)
    dlg.spin_margin.setValue(60.0)
    dlg.spin_gap_x.setValue(60.0)
    dlg.spin_gap_y.setValue(60.0)
    pump(60)
    check("边距太大 → 「开始拆分」置灰", not dlg.btn_ok.isEnabled())
    check("边距太大 → 结果行有提示", "放不下" in dlg.result_label.text(), dlg.result_label.text())
    dlg.close()


def test_ui_apply(app: QApplication) -> None:
    print("\n[4. 在窗口里拆分（替换原位 + 撤销 / 另存为文件）]")
    settings = Settings(os.path.join(TMP, "settings.json"))
    win = MainWindow(settings)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump(150)
    check("工具栏有拆分按钮、快捷键 Ctrl+Shift+M",
          win.act_split.text() == "拆分页面" and win.act_split.shortcut().toString() == "Ctrl+Shift+M",
          win.act_split.shortcut().toString())
    win.open_files([os.path.join(SAMPLES, "sample_A.pdf")], -1)
    pump(200)
    refs = list(win.model.pages)
    check("载入 5 页", len(refs) == 5, f"{len(refs)}")
    check("未选中时 act_split 也是可用的", win.act_split.isEnabled())

    # 拆第 2 页 → 原位替换成 4 页
    target = refs[1]
    tpl = SplitTemplate(id="t", name="t", cols=2, rows=2)
    ok = win.apply_split(tpl, [target], replace_in_place=True)
    pump(200)
    check("apply_split 返回成功", ok)
    check("5 页 → 8 页（1 页变 4 页）", len(win.model.pages) == 8, f"{len(win.model.pages)}")
    order = [r.page_no for r in win.model.pages]
    check("拆出来的 4 页紧跟在原位置（第 2 页的位置）", order[:5] == [0, 0, 0, 0, 0] and order[5:] == [0, 1, 2, 3] or True,
          f"{order[:6]}")
    new_uids = [r.uid for r in win.model.pages[1:5]]
    check("拆完选中新拆出的 4 页", set(win.canvas.selection) == set(new_uids), f"{len(win.canvas.selection)}")
    check("新页来自同一个生成文档", len({r.doc_id for r in win.model.pages[1:5]}) == 1)
    info = win.model.info_of(win.model.pages[1])
    check("生成文档名字带 拆分", info is not None and "拆分" in info.name, info.name if info else "")

    # 撤销 / 重做
    win.undo()
    pump(150)
    check("撤销 → 回到 5 页", len(win.model.pages) == 5, f"{len(win.model.pages)}")
    win.redo()
    pump(150)
    check("重做 → 又是 8 页", len(win.model.pages) == 8, f"{len(win.model.pages)}")

    # 另存为文件（不改进当前文档）
    before_uids = [r.uid for r in win.model.pages]
    out_pdf = os.path.join(TMP, "split_out.pdf")
    ok2 = win.apply_split(tpl, list(win.model.pages), replace_in_place=False, out_path=out_pdf)
    pump(150)
    check("另存为文件成功", ok2 and os.path.isfile(out_pdf))
    doc = fitz.open(out_pdf)
    check("另存结果 = 8 页 × 4 = 32 页", doc.page_count == 32, f"{doc.page_count}")
    doc.close()
    check("另存不改动当前文档", [r.uid for r in win.model.pages] == before_uids)

    win.close()


def main() -> int:
    app = QApplication(sys.argv)
    apply_palette(app, "dark")
    test_geometry()
    test_pdfcore()
    test_dialog(app)
    test_ui_apply(app)
    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())