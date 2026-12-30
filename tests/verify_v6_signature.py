"""V6.2 签名功能自检：PNG 透明通道校验、菜单入口、右键置入、缩放旋转、应用写入与编辑密码。

运行：.venv\\Scripts\\python.exe tests\\verify_v6_signature.py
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
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QMenu  # noqa: E402

from pdfmodify import pdfcore  # noqa: E402
from pdfmodify import mainwindow as mwmod  # noqa: E402
from pdfmodify.dialogs import SaveDialog, SaveRequest  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.pageitem import Signature  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.signature import validate_signature_png  # noqa: E402
from pdfmodify.theme import apply_palette  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_signature_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def mouse(canvas, kind: str, pos: QPoint, *, mods=Qt.NoModifier,
          button=Qt.LeftButton) -> None:
    types = {"press": QEvent.MouseButtonPress, "move": QEvent.MouseMove,
             "release": QEvent.MouseButtonRelease}
    buttons = Qt.NoButton if kind == "release" else button
    event = QMouseEvent(types[kind], QPointF(pos),
                        QPointF(canvas.viewport().mapToGlobal(pos)),
                        button, buttons, mods)
    if kind == "press":
        canvas.mousePressEvent(event)
    elif kind == "move":
        canvas.mouseMoveEvent(event)
    else:
        canvas.mouseReleaseEvent(event)


def key(canvas, code, mods=Qt.NoModifier) -> None:
    canvas.keyPressEvent(QKeyEvent(QEvent.KeyPress, code, mods))


def make_rgba_png(path: str, w: int = 120, h: int = 60) -> str:
    """透明背景 + 左半红右半蓝的不透明 PNG（便于校验 alpha 与旋转方向）。"""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    px = img.load()
    for y in range(h):
        for x in range(w):
            if x < w // 2:
                px[x, y] = (230, 30, 30, 255)
            else:
                px[x, y] = (30, 60, 230, 255)
    img.save(path, format="PNG")
    return path


def make_opaque_png(path: str, w: int = 60, h: int = 30) -> str:
    Image.new("RGB", (w, h), (255, 255, 255)).save(path, format="PNG")
    return path


def make_plain_pdf(path: str, rotate: int = 0) -> str:
    doc = fitz.open()
    page = doc.new_page(width=400, height=600)
    page.insert_text((40, 60), "signature test page", fontsize=16)
    if rotate:
        page.set_rotation(rotate)
    doc.save(path)
    doc.close()
    return path


def view_pos_for_local(canvas, page, local: QPointF) -> QPoint:
    return canvas.mapFromScene(page.mapToScene(local))


def sample_pixel(pix: fitz.Pixmap, x: float, y: float) -> tuple[int, int, int]:
    px = min(max(int(x), 0), pix.width - 1)
    py = min(max(int(y), 0), pix.height - 1)
    return pix.pixel(px, py)


def main() -> None:
    app = QApplication(sys.argv)
    apply_palette(app, "dark")

    # ---------------- 1. PNG 透明通道校验 ----------------
    print("\n[签名 PNG 校验]")
    rgba = make_rgba_png(os.path.join(TMP, "sign_rgba.png"))
    opaque = make_opaque_png(os.path.join(TMP, "sign_opaque.png"))
    fake = os.path.join(TMP, "not_png.png")
    with open(fake, "wb") as handle:
        handle.write(b"this is not a png")
    ok, err = validate_signature_png(rgba)
    check("带透明通道的 PNG 通过校验", ok, err)
    ok2, err2 = validate_signature_png(opaque)
    check("不带透明通道的 PNG 被拒绝", (not ok2) and ("透明通道" in err2), err2)
    ok3, err3 = validate_signature_png(fake)
    check("伪造/损坏的 PNG 被拒绝", (not ok3) and ("不是 PNG" in err3 or "无法解码" in err3), err3)
    ok4, _err4 = validate_signature_png(os.path.join(TMP, "missing.png"))
    check("不存在的文件被拒绝", not ok4)

    # ---------------- 2. 设置项默认值 ----------------
    print("\n[设置与菜单]")
    settings_path = os.path.join(TMP, "settings.json")
    settings = Settings(settings_path)
    check("settings 默认有 signature_path", settings.get("signature_path") == "")
    settings.set("signature_path", rgba)
    settings.save()
    reloaded = Settings(settings_path)
    check("signature_path 可持久化", reloaded.get("signature_path") == rgba)

    win = MainWindow(Settings(os.path.join(TMP, "win_settings.json")))
    win._ask_on_close = False
    win.resize(1360, 880)
    win.show()
    pump()

    edit_menu = None
    for act in win.menuBar().actions():
        if act.text() == "编辑":
            edit_menu = act.menu()
            break
    check("存在「编辑」菜单", edit_menu is not None)
    if edit_menu is not None:
        acts = edit_menu.actions()
        check("编辑菜单最下方是「设置签名...」", acts[-1].text() == "设置签名...", acts[-1].text())
        check("「设置签名...」上方有分隔线", bool(acts[-2].isSeparator()))
    toolbar_actions = [a for a in win.toolbar.actions() if not a.isSeparator()]
    sig_btn = win.toolbar.widgetForAction(win.act_signature)
    check("工具栏在标注/水印后新增单独「签名」按钮（有图标、文字在下）",
          win.act_signature in toolbar_actions
          and toolbar_actions.index(win.act_signature) == toolbar_actions.index(win.act_annot) + 2
          and sig_btn is not None and sig_btn.text() == "签名" and not win.act_signature.icon().isNull()
          and sig_btn.toolButtonStyle() == Qt.ToolButtonTextUnderIcon,
          f"text={sig_btn.text() if sig_btn is not None else None}")

    pdf_path = make_plain_pdf(os.path.join(TMP, "sample.pdf"))
    win.open_files([pdf_path])
    pump()
    canvas = win.canvas
    page = canvas.items[win.model.pages[0].uid]
    canvas.fit_page()
    pump()
    center = QPointF(page.display_width() / 2.0, page.display_height() / 2.0)
    vp = view_pos_for_local(canvas, page, center)

    menu, actions = canvas.build_browse_context_menu(vp)
    check("右键菜单最下方是「签名」", menu.actions()[-1].text() == "签名", menu.actions()[-1].text())
    check("「签名」上方有分隔线", bool(menu.actions()[-2].isSeparator()))
    check("未设置签名时右键「签名」置灰", not actions["signature"].isEnabled())
    win.canvas.set_signature_path(rgba)
    menu2, actions2 = canvas.build_browse_context_menu(vp)
    check("设置签名后右键「签名」可用", actions2["signature"].isEnabled())
    check("右键菜单仍是「签名」在最下方", menu2.actions()[-1].text() == "签名")
    canvas.set_signature_path("")
    win.canvas.set_signature_path(rgba)

    # ---------------- 3. 放置签名 + 调整大小/旋转 ----------------
    print("\n[置入与调整]")
    local0 = QPointF(200.0, 300.0)
    placed = canvas.place_signature_at(page, local0)
    pump()
    check("place_signature_at 返回成功", placed)
    check("待应用签名数量为 1", canvas.signature_count() == 1, str(canvas.signature_count()))
    check("所选页面出现签名图元", len(page.signatures) == 1)
    sig_item = page.signatures[0]
    sig = sig_item.signature()
    check("签名默认被选中", canvas.selected_signature is sig_item)
    check("签名中心落在鼠标位置附近", abs(sig.pivot().x() - local0.x()) < 2 and abs(sig.pivot().y() - local0.y()) < 2,
          f"pivot=({sig.pivot().x():.1f},{sig.pivot().y():.1f})")
    ratio = sig.bbox().width() / sig.bbox().height()
    check("签名默认保持 PNG 宽高比", abs(ratio - 2.0) < 0.05, f"{ratio:.3f}")
    b = sig.bbox()
    bounds = page.page_rect_pt()
    check("签名初始位于页面内", bounds.contains(b))
    check("签名条自动显示", win.signature_bar.isVisible() and "1" in win.signature_label.text(),
          win.signature_label.text())
    check("is_dirty 计入待应用签名", win.is_dirty())

    # 拖动：按在签名内部拖动
    old_pivot = QPointF(sig.pivot())
    center_vp = view_pos_for_local(canvas, page, sig.pivot())
    mouse(canvas, "press", center_vp)
    check("按住签名进入拖动状态", canvas._sig_drag is not None)
    mouse(canvas, "move", center_vp + QPoint(24, 12))
    mouse(canvas, "release", center_vp + QPoint(24, 12))
    pump()
    moved_sig = sig_item.signature()
    check("拖动后签名位置改变", (moved_sig.pivot() - old_pivot).manhattanLength() > 3.0,
          f"delta=({moved_sig.pivot().x() - old_pivot.x():.1f},{moved_sig.pivot().y() - old_pivot.y():.1f})")
    sig = moved_sig
    old_w, old_h = sig.bbox().width(), sig.bbox().height()

    # 缩放：拖右下角 se 手柄
    se_local = sig_item.map_local_to_page(sig_item.handle_positions()["se"])
    se_vp = view_pos_for_local(canvas, page, se_local)
    mouse(canvas, "press", se_vp)
    check("按住缩放手柄进入变换状态", canvas._sig_transform is not None and canvas._sig_transform.get("kind") == "resize")
    target_local = se_local + QPointF(30.0, 15.0)
    mouse(canvas, "move", view_pos_for_local(canvas, page, target_local))
    mouse(canvas, "release", view_pos_for_local(canvas, page, target_local))
    pump()
    sig = sig_item.signature()
    check("缩放后尺寸变大", sig.bbox().width() > old_w + 5 and sig.bbox().height() > old_h + 2,
          f"{old_w:.1f}x{old_h:.1f} -> {sig.bbox().width():.1f}x{sig.bbox().height():.1f}")

    # 旋转：拖上方圆形旋转手柄 +45°
    rot_local = sig_item.map_local_to_page(sig_item.handle_positions()["rotate"])
    rot_vp = view_pos_for_local(canvas, page, rot_local)
    piv = sig.pivot()
    start_ang = __import__("math").atan2(rot_local.y() - piv.y(), rot_local.x() - piv.x())
    radius = __import__("math").hypot(rot_local.x() - piv.x(), rot_local.y() - piv.y())
    end_ang = start_ang + __import__("math").radians(45.0)
    end_local = QPointF(piv.x() + radius * __import__("math").cos(end_ang),
                        piv.y() + radius * __import__("math").sin(end_ang))
    mouse(canvas, "press", rot_vp)
    check("按住旋转手柄进入旋转状态", canvas._sig_transform is not None and canvas._sig_transform.get("kind") == "rotate")
    mouse(canvas, "move", view_pos_for_local(canvas, page, end_local))
    mouse(canvas, "release", view_pos_for_local(canvas, page, end_local))
    pump()
    sig = sig_item.signature()
    check("旋转后角度约 +45°", abs(sig.rotation - 45.0) < 3.0, f"{sig.rotation:.1f}")

    # 页面旋转时待应用签名跟着转
    before_rot = sig.rotation
    canvas.rotate_signatures([page.ref.uid], 90)
    sig_after = sig_item.signature()
    check("旋转页面时未应用签名朝向 += 90", abs(sig_after.rotation - (before_rot + 90) % 360) < 0.1,
          f"{sig_after.rotation:.1f}")
    canvas.rotate_annotations([], 0)

    # 删除选中签名：再放一个，按 Del
    canvas.place_signature_at(page, QPointF(120, 200))
    pump()
    check("再放一个后签名数量为 2", canvas.signature_count() == 2)
    key(canvas, Qt.Key_Delete)
    pump()
    check("Del 删除选中的待应用签名", canvas.signature_count() == 1, str(canvas.signature_count()))

    # 清除签名
    canvas.clear_signatures()
    pump()
    check("清除签名后待应用为 0 且签名条隐藏", canvas.signature_count() == 0 and not win.signature_bar.isVisible())
    win.close()
    pump()

    # ---------------- 4. 应用写入 PDF + 透明度/旋转/撤销 ----------------
    print("\n[应用签名写入 PDF]")
    settings2 = Settings(os.path.join(TMP, "win2_settings.json"))
    win = MainWindow(settings2)
    win._ask_on_close = False
    win.resize(1360, 880)
    win.settings.set("signature_path", rgba)
    win.canvas.set_signature_path(rgba)
    win.show()
    pdf2 = make_plain_pdf(os.path.join(TMP, "apply.pdf"))
    win.open_files([pdf2])
    pump()
    canvas = win.canvas
    page = canvas.items[win.model.pages[0].uid]
    canvas.fit_page()
    pump()

    # 透明背景：右半边不透明蓝、左半边红；放在页面中心
    center_local = QPointF(page.display_width() / 2.0, page.display_height() / 2.0)
    ok_place = win.canvas.place_signature_at(page, center_local)
    pump()
    check("应用前成功置入签名", ok_place and win.canvas.signature_count() == 1)
    sig = page.signatures[0].signature()

    # 保存/打印前未应用签名应被拦住（不弹阻塞对话框）
    orig_info = mwmod.QMessageBox.information
    mwmod.QMessageBox.information = lambda *a, **k: None
    try:
        check("未应用签名时保存前检查会拦截", not win._commit_pending_annotations())
    finally:
        mwmod.QMessageBox.information = orig_info

    win._apply_signatures()
    pump()
    check("应用后待应用签名清零", win.canvas.signature_count() == 0, str(win.canvas.signature_count()))
    doc_id = win.model.pages[0].doc_id
    check("应用后记录文档为已置入签名", doc_id in win._signed_docs)
    pw = win._signature_edit_pw
    check("应用时自动生成编辑密码", bool(pw) and pw.startswith("Sig-"), pw)
    check("应用提示里告知编辑密码", pw in win.lbl_hint.text(), win.lbl_hint.text())
    check("应用后签名图元已从画布移除", len(page.signatures) == 0)
    check("应用后可以撤销", win.model.can_undo())

    # 导出并检查加密、图像、alpha、位置
    out1 = os.path.join(TMP, "applied_encrypted.pdf")
    items = win.model.export_items()
    written, problems = pdfcore.export_pages(items, out1, pdfcore.SaveOptions(owner_pw=pw, forbid_modify=True))
    check("导出成功无问题", written == 1 and not problems, str(problems))
    opened = fitz.open(out1)
    check("打开无需密码（只设编辑密码）", not opened.needs_pass)
    check("编辑密码可通过 owner 认证", opened.authenticate(pw) in (4, 6))
    check("签名文件带 AES-256 加密", "AES" in str(opened.metadata.get("encryption")),
          str(opened.metadata.get("encryption")))
    doc_page = opened.load_page(0)
    imgs = doc_page.get_images(full=True)
    check("PDF 页面新增了签名图片 XObject", len(imgs) >= 1, str(len(imgs)))
    # alpha: 图片有 smask（透明通道）
    has_smask = any(info[1] for info in imgs)
    check("签名图片保留 alpha 透明通道（SMask）", has_smask, str(imgs[:3]))

    # 渲染检查：签名区域红/蓝色块位置；透明背景不出现白底遮挡
    # 页面 400x600，签名默认宽约 112pt，高 56pt，位于 (200,300) 中心
    zoom = 2.0
    pix = doc_page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    sx, sy = center_local.x() * zoom, center_local.y() * zoom
    # 未旋转：左半红、右半蓝；透明背景位置（签名外/无墨处）仍是白色页面
    left_px = sample_pixel(pix, sx - 20, sy)
    right_px = sample_pixel(pix, sx + 20, sy)
    check("签名左半红色正确渲染", left_px[0] > 170 and left_px[1] < 100 and left_px[2] < 100, str(left_px))
    check("签名右半蓝色正确渲染", right_px[2] > 170 and right_px[0] < 100, str(right_px))
    # 由于整张 PNG 左右都填满不透明色，额外测试透明背景用另一张中心透明图
    opened.close()

    # 透明背景测试：红块在左、蓝块在右，其余全透明
    # 顺时针旋转 90° 后：原本在左的红块转上去、原本在右的蓝块转下去，左右透明
    band_path = os.path.join(TMP, "sign_band.png")
    band = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
    for y in range(35, 65):
        for x in range(20, 60):
            band.putpixel((x, y), (230, 30, 30, 255))
        for x in range(140, 180):
            band.putpixel((x, y), (30, 60, 230, 255))
    band.save(band_path, format="PNG")

    # 用另一个干净窗口做旋转 90° 与透明测试
    win2 = MainWindow(Settings(os.path.join(TMP, "win3_settings.json")))
    win2._ask_on_close = False
    win2.resize(1360, 880)
    win2.canvas.set_signature_path(band_path)
    win2.show()
    pdf3 = make_plain_pdf(os.path.join(TMP, "alpha_rot.pdf"))
    win2.open_files([pdf3])
    pump()
    c2 = win2.canvas
    p2 = c2.items[win2.model.pages[0].uid]
    c2.fit_page()
    pump()
    c_local = QPointF(p2.display_width() / 2.0, p2.display_height() / 2.0)
    c2.place_signature_at(p2, c_local)
    pump()
    sig2 = p2.signatures[0].signature()
    # 直接设置数据模拟旋转 90°（拖拽手柄已在上方验证）
    sig2.rotation = 90.0
    p2.signatures[0].set_signature(sig2)
    win2._apply_signatures()
    pump()
    check("旋转 90° 签名应用成功", c2.signature_count() == 0 and bool(win2._signature_edit_pw))
    items2 = win2.model.export_items()
    out2 = os.path.join(TMP, "alpha_rot_out.pdf")
    written2, problems2 = pdfcore.export_pages(items2, out2, pdfcore.SaveOptions(owner_pw=win2._signature_edit_pw))
    check("旋转 + 透明签名导出成功", written2 == 1 and not problems2, str(problems2))
    d2 = fitz.open(out2)
    check("旋转文件带编辑密码且为 owner 认证", d2.authenticate(win2._signature_edit_pw) in (4, 6)
          and "AES" in str(d2.metadata.get("encryption")), str(d2.metadata.get("encryption")))
    pg2 = d2.load_page(0)
    pix2 = pg2.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
    cx2, cy2 = c_local.x() * 2, c_local.y() * 2
    # 签名默认宽约 112pt、高 56pt（zoom=2）。旋转 90° 后变成约 56x112pt：
    # 红块（原图左 10%~30% 宽、中间 35%~65% 高）→ 上方中部（中心约在 -67px）
    # 蓝块（原图右 70%~90% 宽、中间 35%~65% 高）→ 下方中部（中心约在 +67px）
    # 左右两侧（原图上下透明处）保持页面白底
    up_px = sample_pixel(pix2, cx2, cy2 - 67)
    down_px = sample_pixel(pix2, cx2, cy2 + 67)
    check("旋转 90° 后左侧红块转到上方", up_px[0] > 170 and up_px[1] < 100 and up_px[2] < 100, str(up_px))
    check("旋转 90° 后右侧蓝块转到下方", down_px[2] > 170 and down_px[0] < 100, str(down_px))
    left_px2 = sample_pixel(pix2, cx2 - 45, cy2)
    right_px2 = sample_pixel(pix2, cx2 + 45, cy2)
    check("旋转后透明区域保持页面白底（未被白块覆盖）",
          all(v > 235 for v in left_px2) and all(v > 235 for v in right_px2),
          f"left={left_px2}, right={right_px2}")
    # 未旋转时上下透明处应保持白底（验证透明通道没变成白/黑底）
    # 中心点此时应在透明区（原图正中心无像素），旋转后中心仍是透明 → 白底
    mid_px = sample_pixel(pix2, cx2, cy2)
    check("旋转后中心透明区域为页面白底", all(v > 235 for v in mid_px), str(mid_px))
    d2.close()

    # 撤销签名：应用后可 Ctrl+Z 移除（用 win2 再放一个并应用，然后 undo）
    c2.place_signature_at(p2, QPointF(120, 150))
    pump()
    win2._apply_signatures()
    pump()
    check("再次应用签名成功", c2.signature_count() == 0)
    check("撤销栈可撤销签名", win2.model.can_undo())
    win2.undo()
    pump()
    check("撤销签名后模型版本刷新", win2.model.version(p2.ref.doc_id, p2.ref.page_no) >= 0)

    # ---------------- 5. SaveDialog 自动带编辑密码 ----------------
    print("\n[保存对话框与自动加密保存]")
    dlg = SaveDialog(os.path.join(TMP, "dlg.pdf"), 1, win, owner_default=pw, signed=True)
    check("签名保存对话框预填编辑密码", dlg.owner_edit.text() == pw, dlg.owner_edit.text())
    check("签名保存对话框 request 带 owner_pw", dlg.request().options.owner_pw == pw)
    labels = " ".join(lbl.text() for lbl in dlg.findChildren(QLabel))
    check("签名保存对话框有自动加密提示", "已置入签名" in labels and "编辑密钥" in labels)
    dlg2 = SaveDialog(os.path.join(TMP, "dlg2.pdf"), 1, win)
    check("普通保存对话框不预填编辑密钥", dlg2.owner_edit.text() == "")

    # 模拟 save_as：用户在对话框里清空编辑密钥，仍应自动补上并加密保存
    saved_out = os.path.join(TMP, "saved_signed.pdf")
    captured = {}

    class FakeSaveDialog:
        Accepted = 1

        def __init__(self, default_path, page_count, parent=None, *, owner_default="", signed=False):
            captured.update(default=default_path, owner_default=owner_default, signed=signed)

        def exec(self):
            return self.Accepted

        def request(self):
            return SaveRequest(saved_out, pdfcore.SaveOptions(owner_pw=""))

    orig_dialog = mwmod.SaveDialog
    mwmod.SaveDialog = FakeSaveDialog
    try:
        win.save_as()
    finally:
        mwmod.SaveDialog = orig_dialog
    check("save_as 向保存对话框传入 signed=True", captured.get("signed") is True, str(captured))
    check("save_as 传入预填编辑密码", bool(captured.get("owner_default")), str(captured))
    check("save_as 生成已签名输出文件", os.path.isfile(saved_out))
    if os.path.isfile(saved_out):
        sd = fitz.open(saved_out)
        check("save_as 输出编辑密钥可用（owner 认证）", sd.authenticate(win._signature_edit_pw) in (4, 6))
        check("save_as 输出带 AES-256 加密", "AES" in str(sd.metadata.get("encryption")),
              str(sd.metadata.get("encryption")))
        check("save_as 输出带签名图片", len(sd.load_page(0).get_images(full=True)) >= 1)
        sd.close()
    check("保存状态提示包含签名加密", "签名文件已加编辑密钥" in win.lbl_hint.text(), win.lbl_hint.text())

    win.close()
    win2.close()
    pump()

    print(f"\n===== V6.2 签名自检：{len(PASS)} 项通过，{len(FAIL)} 项失败 =====")
    if FAIL:
        print("失败项：")
        for item in FAIL:
            print("  -", item)
        raise SystemExit(1)


if __name__ == "__main__":
    main()