"""主题自检：深浅色只跟随系统，没有手动开关、没有配置项。

运行：.venv\\Scripts\\python.exe tests\\verify_theme_follow.py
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

from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

from pdfmodify import mainwindow as mw, settings as settings_mod, theme  # noqa: E402
from pdfmodify.mainwindow import MainWindow  # noqa: E402
from pdfmodify.settings import Settings  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pdfmodify_theme_")
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  [OK]   " if ok else "  [FAIL] ") + name + (f"  ({detail})" if detail else ""))


def pump(ms: int = 80) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def reg_apps_light():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return int(winreg.QueryValueEx(k, "AppsUseLightTheme")[0])
    except OSError:
        return None


def main() -> int:
    QApplication(sys.argv)

    print("\n[1. system_theme() 读的是系统的深/浅色设置]")
    val = reg_apps_light()
    got = theme.system_theme()
    expect = ("light" if val else "dark") if val is not None else "dark"
    check("system_theme() 与注册表 AppsUseLightTheme 一致", got == expect,
          f"AppsUseLightTheme={val} → {got}")
    check("只返回 dark / light", got in ("dark", "light"), got)

    print("\n[2. 配置里没有主题选项]")
    check("settings.DEFAULTS 里没有 theme", "theme" not in settings_mod.DEFAULTS, str(list(settings_mod.DEFAULTS)))
    path = os.path.join(TMP, "settings.json")
    # 老配置里带 theme=light 也不该起作用、也不该再写回去
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"theme": "light", "gap_pt": 16.0}, fh)
    s = Settings(path)
    check("老配置里的 theme 被忽略（不读成 light）", s.get("theme") is None, repr(s.get("theme")))
    s.save()
    with open(path, "r", encoding="utf-8") as fh:
        saved = json.load(fh)
    check("保存后 json 里不再有 theme", "theme" not in saved, str(list(saved)))

    print("\n[3. 界面里没有切换入口]")
    win = MainWindow(Settings(os.path.join(TMP, "s2.json")))
    win._ask_on_close = False
    win.resize(1200, 800)
    win.show()
    pump(150)
    check("没有 act_theme 动作", not hasattr(win, "act_theme"))
    check("没有 toggle_theme 方法", not hasattr(win, "toggle_theme"))
    texts = []
    for m in win.findChildren(QMenu):
        texts += [a.text() for a in m.actions()]
    check("没有任何菜单项提到 深色/浅色/主题", not any(("深色" in t or "浅色" in t or "主题" in t) for t in texts), str(texts))
    ctrl_t = [a for a in win.actions() if (a.shortcut().toString() or "") == "Ctrl+T"]
    check("Ctrl+T 只绑定「填写表单」（V5 起），不是主题切换", len(ctrl_t) == 1 and ctrl_t[0] is win.act_form,
          str([a.text() for a in ctrl_t]))
    check("窗口初始主题 = 系统主题", win.theme_name == theme.system_theme(), win.theme_name)

    print("\n[4. 跟随：apply_system_theme() 不带参数就看系统；系统变了界面跟着变]")
    win.apply_system_theme("light")
    check("切到浅色 → 画布变浅", win.canvas.is_dark() is False)
    win.apply_system_theme("dark")
    check("切回深色 → 画布变深", win.canvas.is_dark() is True)

    orig = mw.system_theme
    try:
        mw.system_theme = lambda: "light"  # 模拟系统当前是浅色
        win.apply_system_theme()           # 不带参数 = 重读系统
        check("系统是浅色 → 窗口变浅色", win.theme_name == "light" and win.canvas.is_dark() is False,
              win.theme_name)
        mw.system_theme = lambda: "dark"
        win.apply_system_theme()
        check("系统是深色 → 窗口变深色", win.theme_name == "dark" and win.canvas.is_dark() is True,
              win.theme_name)
    finally:
        mw.system_theme = orig

    # 写配置也不再落 theme
    win.settings.set("last_dir", TMP)
    win.settings.save()
    with open(win.settings.path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    check("窗口保存设置后 json 里也没有 theme", "theme" not in raw, str(list(raw)))
    win.close()

    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())