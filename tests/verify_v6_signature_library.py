"""V6.3 多签名自检：signature 目录、缩略图 combo、右键「签名」下级菜单与按文件名置入。

运行：.venv\\Scripts\\python.exe tests\\verify_v6_signature_library.py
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
from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pdfmodify import dialogs as dlgmod  # noqa: E402
from pdfmodify import paths  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402
from pdfmodify.signature import (delete_signature_file, import_signature_png,  # noqa: E402
                                 list_signature_files, signature_display_name,
                                 validate_signature_png)
from pdfmodify.theme import apply_palette  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_siglib_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def make_rgba_png(path: str, color=(230, 30, 30, 255), w: int = 120, h: int = 60) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    for y in range(h):
        for x in range(w):
            if x < w // 2:
                img.putpixel((x, y), color)
            else:
                img.putpixel((x, y), (30, 60, 230, 255))
    img.save(path, format="PNG")
    return path


def make_opaque_png(path: str) -> str:
    Image.new("RGB", (60, 30), (255, 255, 255)).save(path, format="PNG")
    return path


def make_plain_pdf(path: str) -> str:
    doc = fitz.open()
    page = doc.new_page(width=400, height=600)
    page.insert_text((40, 60), "signature library test", fontsize=16)
    doc.save(path)
    doc.close()
    return path


def main() -> None:
    app = QApplication(sys.argv)
    apply_palette(app, "dark")

    # ---------------- 1. signature 目录工具函数 ----------------
    print("\n[signature 目录管理]")
    src_a = make_rgba_png(os.path.join(TMP, "src_a", "张三.png"))
    src_b = make_rgba_png(os.path.join(TMP, "src_b", "李四.png"), color=(20, 160, 40, 255), w=100, h=50)
    src_a_other = make_rgba_png(os.path.join(TMP, "src_c", "张三.png"), color=(10, 10, 200, 255), w=90, h=45)
    opaque = make_opaque_png(os.path.join(TMP, "src_a", "不透明.png"))
    sig_dir = os.path.join(TMP, "signature_lib")

    saved_a, err_a = import_signature_png(src_a, sig_dir)
    check("添加签名会复制到 signature 目录",
          bool(saved_a) and not err_a and os.path.dirname(saved_a) == os.path.abspath(sig_dir)
          and os.path.isfile(src_a) and os.path.isfile(saved_a),
          f"saved={os.path.basename(saved_a)} err={err_a!r}")
    saved_a2, _ = import_signature_png(src_a, sig_dir)
    check("同一张图再次添加复用已有文件（不重复）", saved_a2 == saved_a, os.path.basename(saved_a2))
    saved_other, err_other = import_signature_png(src_a_other, sig_dir)
    check("同名但内容不同的 PNG 自动改名保存（不覆盖）",
          bool(saved_other) and not err_other and saved_other != saved_a
          and os.path.basename(saved_other) == "张三_2.png"
          and os.path.isfile(saved_other),
          os.path.basename(saved_other))
    saved_b, err_b = import_signature_png(src_b, sig_dir)
    check("可添加第二张不同文件名的签名",
          bool(saved_b) and not err_b and os.path.basename(saved_b) == "李四.png",
          os.path.basename(saved_b))
    bad_saved, bad_err = import_signature_png(opaque, sig_dir)
    check("无透明通道的 PNG 被拒绝且不会复制进目录",
          not bad_saved and "透明通道" in bad_err and not os.path.exists(os.path.join(sig_dir, "不透明.png")),
          bad_err)
    # 手工丢进目录的坏图应被列表忽略
    with open(os.path.join(sig_dir, "broken.png"), "wb") as handle:
        handle.write(b"not a png")
    make_opaque_png(os.path.join(sig_dir, "opaque.png"))
    listed = list_signature_files(sig_dir)
    check("列表只列出可用的带透明通道 PNG", len(listed) == 3 and all(os.path.isfile(p) for p in listed),
          str([os.path.basename(p) for p in listed]))
    check("列表按 PNG 文件名升序（Windows 资源管理器顺序：拼音/自然数字）",
          [os.path.basename(p) for p in listed] == ["李四.png", "张三.png", "张三_2.png"],
          str([os.path.basename(p) for p in listed]))
    check("签名显示名去掉 .png 扩展名",
          signature_display_name(saved_b) == "李四" and signature_display_name(saved_a) == "张三",
          f"{signature_display_name(saved_a)} / {signature_display_name(saved_b)}")
    ok_del_out, err_del_out = delete_signature_file(src_a, sig_dir)
    check("不允许删除签名目录外的原图", not ok_del_out and os.path.isfile(src_a), err_del_out)
    ok_del, _ = delete_signature_file(saved_other, sig_dir)
    check("可移除签名目录里的签名副本", ok_del and not os.path.exists(saved_other))

    # ---------------- 2. 设置签名对话框（带缩略图的 combo） ----------------
    print("\n[设置签名对话框]")
    dlg_dir = os.path.join(TMP, "signature_dlg")
    dlg = dlgmod.SignatureDialog(None, dlg_dir)
    check("对话框绑定签名目录", os.path.normcase(dlg._dir) == os.path.normcase(os.path.abspath(dlg_dir)))
    check("空签名目录时 combo 为空且禁用", dlg.combo.count() == 0 and not dlg.combo.isEnabled())
    check("空签名目录时移除按钮禁用", not dlg.btn_remove.isEnabled())
    ok1 = dlg.import_path(src_a)
    check("对话框添加第一张签名成功", ok1 and dlg.combo.count() == 1, str(dlg.combo.count()))
    check("combo 直接带缩略图图标（非空）",
          not dlg.combo.itemIcon(0).isNull() and dlg.combo.iconSize().width() >= 80,
          f"size={dlg.combo.iconSize().width()}x{dlg.combo.iconSize().height()}")
    check("combo 显示 PNG 文件名（无扩展名）", dlg.combo.currentText() == "张三", dlg.combo.currentText())
    check("添加后 combo 可用并显示预览图", dlg.combo.isEnabled() and not dlg.preview.pixmap().isNull())
    ok2 = dlg.import_path(src_b)
    check("对话框可添加多张签名", ok2 and dlg.combo.count() == 2
          and len(dlg.signature_paths()) == 2, str(dlg.combo.count()))
    check("对话框下拉框按 PNG 文件名升序排列（李四 在 张三 前）",
          [dlg.combo.itemText(i) for i in range(dlg.combo.count())] == ["李四", "张三"],
          str([dlg.combo.itemText(i) for i in range(dlg.combo.count())]))
    check("新添加的签名自动选中", dlg.combo.currentText() == "李四" and dlg.combo.currentIndex() == 0,
          f"{dlg.combo.currentIndex()} {dlg.combo.currentText()}")
    check("签名文件保存在对话框指定目录", all(os.path.dirname(p) == os.path.abspath(dlg_dir)
          for p in dlg.signature_paths()))
    # 非法图：拦截并提示，不加入列表
    orig_warn = dlgmod.QMessageBox.warning
    warned = []
    dlgmod.QMessageBox.warning = lambda *a, **k: warned.append(a)
    try:
        ok_bad = dlg.import_path(opaque)
    finally:
        dlgmod.QMessageBox.warning = orig_warn
    check("对话框拒绝无透明通道 PNG 并弹提示", not ok_bad and bool(warned) and dlg.combo.count() == 2)
    # 移除：模拟确认 Yes
    orig_question = dlgmod.QMessageBox.question
    dlgmod.QMessageBox.question = lambda *a, **k: dlgmod.QMessageBox.Yes
    try:
        dlg.combo.setCurrentIndex(0)
        dlg.remove_selected()
    finally:
        dlgmod.QMessageBox.question = orig_question
    check("移除选中签名后 combo 和目录同步减少",
          dlg.combo.count() == 1 and len(list_signature_files(dlg_dir)) == 1
          and dlg.combo.currentText() == "张三", dlg.combo.currentText())
    dlg.close()

    # ---------------- 3. 主窗口：旧配置迁移、右键多签名子菜单 ----------------
    print("\n[主窗口与右键菜单]")
    win_dir = os.path.join(TMP, "win_signature")
    old_sig = make_rgba_png(os.path.join(TMP, "legacy", "旧签名.png"))
    win_settings_path = os.path.join(TMP, "win_settings.json")
    st = Settings(win_settings_path)
    st.set("signature_path", old_sig)
    st.save()

    orig_sig_dir = paths.signature_dir
    paths.signature_dir = lambda: win_dir
    win = None
    try:
        win = MainWindow(Settings(win_settings_path))
        win._ask_on_close = False
        win.resize(1360, 880)
        win.show()
        pump()
        lib = win.canvas.signature_paths
        check("旧版 signature_path 启动时自动复制进 signature 目录",
              len(lib) == 1 and os.path.dirname(lib[0]) == os.path.abspath(win_dir)
              and os.path.basename(lib[0]) == "旧签名.png" and os.path.isfile(old_sig),
              str([os.path.basename(p) for p in lib]))
        check("迁移后设置里的 signature_path 指向 signature 目录",
              os.path.dirname(str(win.settings.get("signature_path"))) == os.path.abspath(win_dir))

        win.canvas.set_signature_path("")
        menu0, actions0 = win.canvas.build_browse_context_menu(win.canvas.viewport().rect().center())
        check("没有签名时右键签名置灰", not actions0["signature"].isEnabled()
              and actions0["signature_menu"] is None)

        # 再往目录里加一张签名，刷新后应变成多签名子菜单
        extra_src = make_rgba_png(os.path.join(TMP, "extra", "王五.png"), color=(150, 30, 200, 255))
        extra_saved, _ = import_signature_png(extra_src, win_dir)
        win._refresh_signature_library()
        lib = win.canvas.signature_paths
        check("刷新后加载到多张签名", len(lib) == 2, str([os.path.basename(p) for p in lib]))

        pdf_path = make_plain_pdf(os.path.join(TMP, "sample.pdf"))
        win.open_files([pdf_path])
        pump()
        canvas = win.canvas
        page = canvas.items[win.model.pages[0].uid]
        canvas.fit_page()
        pump()
        center = QPointF(page.display_width() / 2.0, page.display_height() / 2.0)
        vp = canvas.mapFromScene(page.mapToScene(center))

        menu, actions = canvas.build_browse_context_menu(vp)
        check("多签名时右键菜单最下方仍是「签名」", menu.actions()[-1].text() == "签名",
              menu.actions()[-1].text())
        check("多签名时「签名」上方有分隔线", bool(menu.actions()[-2].isSeparator()))
        check("多签名时「签名」带下级菜单且可用",
              actions["signature"].isEnabled() and actions["signature"].menu() is not None
              and actions["signature_menu"] is not None)
        submenu = actions["signature"].menu()
        sub_names = [a.text() for a in submenu.actions()]
        check("下级签名菜单用 PNG 文件名命名",
              sub_names == [signature_display_name(p) for p in lib]
              and "旧签名" in sub_names and "王五" in sub_names, str(sub_names))
        check("下级签名菜单项数量与签名数量一致",
              len(actions["signature_items"]) == 2 and all(a.isEnabled() for a, _ in actions["signature_items"]))

        # 点第二项（王五.png）应置入对应图片（而不是第一张）
        act_second = submenu.actions()[1]
        start_count = canvas.signature_count()
        canvas._context_choice(act_second, actions, vp)
        pump()
        check("点击下级菜单项置入对应签名的 PNG",
              canvas.signature_count() == start_count + 1
              and page.signatures[-1].signature().image_path == extra_saved
              and page.signatures[-1].signature().image_path == lib[1],
              page.signatures[-1].signature().image_path)
        check("置入的签名图元缩略图有效", not page.signatures[-1]._pixmap.isNull())

        # 多签名时直接点父项「签名」不置入任何一张
        before = canvas.signature_count()
        canvas._context_choice(actions["signature"], actions, vp)
        pump()
        check("多签名时父菜单「签名」本身不直接置入", canvas.signature_count() == before)
        canvas.clear_signatures()
        pump()

        # 删到只剩一张：右键「签名」回到直接置入
        delete_signature_file(extra_saved, win_dir)
        win._refresh_signature_library()
        lib1 = canvas.signature_paths
        check("移除一张后只剩一张签名", len(lib1) == 1, str(len(lib1)))
        menu1, actions1 = canvas.build_browse_context_menu(vp)
        check("单签名时「签名」没有下级菜单且可用",
              actions1["signature"].isEnabled() and actions1["signature"].menu() is None
              and actions1["signature_menu"] is None and not actions1["signature_items"])
        canvas._context_choice(actions1["signature"], actions1, vp)
        pump()
        check("单签名时点「签名」直接置入唯一那张",
              canvas.signature_count() == 1
              and page.signatures[-1].signature().image_path == lib1[0],
              page.signatures[-1].signature().image_path)
        canvas.clear_signatures()

        # choose_signature 会把当前签名目录传给对话框并刷新签名列表
        class FakeDialog:
            last = {}

            def __init__(self, parent=None, signature_dir=None):
                FakeDialog.last = {"parent": parent, "dir": signature_dir}

            def exec(self):
                return 1

            def current_path(self):
                return lib1[0]

        orig_dialog = dlgmod.SignatureDialog
        import pdfmodify.mainwindow as mwmod
        orig_mw_dialog = mwmod.SignatureDialog
        mwmod.SignatureDialog = FakeDialog
        try:
            win.choose_signature()
        finally:
            mwmod.SignatureDialog = orig_mw_dialog
        check("choose_signature 打开对话框并传入 signature 目录",
              os.path.normcase(FakeDialog.last.get("dir", "")) == os.path.normcase(win_dir),
              str(FakeDialog.last))
        check("choose_signature 状态提示包含签名数量",
              "1" in win.lbl_hint.text() and "signature" in win.lbl_hint.text(), win.lbl_hint.text())
    finally:
        paths.signature_dir = orig_sig_dir
        if win is not None:
            win.close()
            pump()

    print(f"\n===== V6.3 多签名自检：{len(PASS)} 项通过，{len(FAIL)} 项失败 =====")
    if FAIL:
        print("失败项：")
        for item in FAIL:
            print("  -", item)
        raise SystemExit(1)


if __name__ == "__main__":
    main()