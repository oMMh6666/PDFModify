"""从锚点大图 icon/app_icon.png 生成多尺寸 ICO（并落地运行时用的 RGBA 主图）。

为什么不用简单缩放了事：
- 锚点图是**带深灰背景的 RGB 图**，直接缩会得到一个深灰方块，任务栏上很难看。
  这里按"红通道比绿蓝高多少"（饱和度）抠出圆角方形，边缘做软过渡；
- 透明区域的 RGB 先填成红色再缩，避免 LANCZOS 平均到深灰背景后产生黑边；
- 16/20/24/32 这种小尺寸缩完字会糊，单独加一道轻度锐化，保证任务栏上 P/D/F 还认得出。

运行（必须是带 Pillow 的开发环境）：
    .venv\\Scripts\\python.exe scripts\\make_icon.py
输出：
    assets\\app_icon.png   运行时窗口/任务栏图标用的 RGBA 主图（1024）
    assets\\app.ico        多尺寸 ICO，PyInstaller 打包用
    tests\\shots\\icon\\ico_from_png.png   各尺寸检视图
"""

from __future__ import annotations

import os
import struct

from PIL import Image, ImageChops, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "icon", "app_icon.png")
ASSETS = os.path.join(ROOT, "assets")
OUT_PNG = os.path.join(ASSETS, "app_icon.png")
OUT_ICO = os.path.join(ASSETS, "app.ico")
SHOTS = os.path.join(ROOT, "tests", "shots", "icon")

# ico 里放的尺寸：16~32 用锐化版，40 以上直接缩
SIZES = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]
SHARPEN_BELOW = 40          # 小于这个尺寸的加锐化
# 小尺寸把构图往里收：字母相对更大，任务栏上才认得出（1.0 = 不收）
CROP_FOR_SMALL = {16: 0.94, 20: 0.96, 24: 0.98}
MASTER = 1024               # 运行时主图尺寸
FILL = (232, 62, 48)        # 透明区填充色（红），防缩放产生黑边


def _alpha_from_background(img: Image.Image) -> Image.Image:
    """按"跟背景色差多少"抠图：锚点图外面是一圈深灰，图形本身是红/白/金。

    不能用饱和度判断——白色 P 的饱和度是 0，会被当成背景抠掉。这里取
    max(|R-bgR|, |G-bgG|, |B-bgB|)：深灰背景≈2~6，图形边缘 14~60，白色 P 约 212。
    8→30 的线性斜坡做软边，既没锯齿也不会把背景噪点带进来。
    """
    bg = img.getpixel((2, 2))
    diff = ImageChops.difference(img, Image.new("RGB", img.size, bg))
    r, g, b = diff.split()
    far = ImageChops.lighter(ImageChops.lighter(r, g), b)
    low, high = 8, 30
    scale = 255.0 / (high - low)

    def ramp(v: int) -> int:
        if v <= low:
            return 0
        if v >= high:
            return 255
        return int(round((v - low) * scale))

    return far.point(ramp)


def _trim_square(rgba: Image.Image) -> Image.Image:
    """按不透明区域裁掉外围空白，再补成正方形（图形本身略有 1.5% 的长宽差）。"""
    alpha = rgba.getchannel("A")
    bbox = alpha.point(lambda v: 255 if v > 24 else 0).getbbox()
    if bbox is None:
        return rgba
    box = rgba.crop(bbox)
    side = max(box.size)
    canvas = Image.new("RGBA", (side, side), FILL + (0,))
    canvas.paste(box, ((side - box.width) // 2, (side - box.height) // 2))
    return canvas


def build_master() -> Image.Image:
    src = Image.open(SRC).convert("RGB")
    alpha = _alpha_from_background(src)
    # 透明区先用红色打底：这样缩小时边缘平均到的是红，不是外侧的深灰
    filled = Image.composite(src, Image.new("RGB", src.size, FILL), alpha)
    rgba = filled.convert("RGBA")
    rgba.putalpha(alpha)
    return _trim_square(rgba)


def render_size(master: Image.Image, size: int) -> Image.Image:
    """按尺寸出图：小尺寸先把构图往里收一点（字母更大），再缩放 + 轻度锐化。"""
    keep = CROP_FOR_SMALL.get(size, 1.0)
    img = master
    if keep < 1.0:
        w, h = master.size
        dx, dy = (w - int(w * keep)) // 2, (h - int(h * keep)) // 2
        img = master.crop((dx, dy, w - dx, h - dy))
    img = img.resize((size, size), Image.LANCZOS)
    if size < SHARPEN_BELOW:
        # 只锐化 RGB，alpha 单独处理，避免边缘出现硬圈
        alpha = img.getchannel("A")
        rgb = img.convert("RGB").filter(
            ImageFilter.UnsharpMask(radius=0.7, percent=60, threshold=1))
        img = rgb.convert("RGBA")
        img.putalpha(alpha)
    return img


def write_ico(images: list[tuple[int, Image.Image]]) -> bytes:
    """手写 ICO 容器：每个尺寸一张 PNG，256 记成 0。"""
    chunks: list[bytes] = []
    for _size, img in images:
        from io import BytesIO

        buf = BytesIO()
        img.save(buf, "PNG", optimize=True)
        chunks.append(buf.getvalue())

    offset = 6 + 16 * len(images)
    entries, body = [], b""
    for (size, _img), png in zip(images, chunks):
        dim = 0 if size == 256 else size
        entries.append(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset))
        body += png
        offset += len(png)
    return struct.pack("<HHH", 0, 1, len(images)) + b"".join(entries) + body


def preview(images: list[tuple[int, Image.Image]]) -> None:
    """各尺寸检视图：上排按显示大小(小于 64 的放到 64 看)，下排小尺寸放大 4 倍。"""
    os.makedirs(SHOTS, exist_ok=True)
    pad, row_h = 18, 300
    cells = [(size, max(size, 64), max(size, 300)) for size, _ in images]
    width = sum(max(c[1], min(c[0] * 4, 256)) for c in cells) + pad * (len(cells) + 1)
    sheet = Image.new("RGB", (width, row_h * 2), (28, 30, 34))

    x = pad
    for (size, img), c in zip(images, cells):
        cw = c[1]
        canvas = Image.new("RGBA", (cw, cw), FILL + (0,))
        scaled = img if size >= 64 else img.resize((cw, cw), Image.LANCZOS)
        canvas.alpha_composite(scaled)
        sheet.paste(canvas.convert("RGB"), (x, 40), canvas)
        x += max(cw, min(size * 4, 256)) + pad

    x = pad
    for (size, img), c in zip(images, cells):
        cw = c[1]
        big = min(size * 4, 256)
        scaled = img.resize((big, big), Image.NEAREST)
        canvas = Image.new("RGBA", (max(cw, big), max(cw, big)), FILL + (0,))
        canvas.alpha_composite(scaled, ((max(cw, big) - big) // 2, 0))
        sheet.paste(canvas.convert("RGB"), (x, row_h + 40), canvas)
        x += max(cw, big) + pad
    sheet.save(os.path.join(SHOTS, "ico_from_png.png"))


def main() -> int:
    master = build_master()
    os.makedirs(ASSETS, exist_ok=True)
    master.resize((MASTER, MASTER), Image.LANCZOS).save(OUT_PNG, optimize=True)
    images = [(size, render_size(master, size)) for size in SIZES]
    with open(OUT_ICO, "wb") as handle:
        handle.write(write_ico(images))
    # 逐尺寸另存一份 PNG：运行期 QIcon 直接用，避免 Qt 再插值一次把 16px 弄糊
    for size, img in images:
        img.save(os.path.join(ASSETS, f"app_icon_{size}.png"), optimize=True)
    preview(images)
    print(f"主图 -> {OUT_PNG}  ({master.width}x{master.height} 源，落盘 {MASTER})")
    print(f"ICO  -> {OUT_ICO}  ({os.path.getsize(OUT_ICO)} bytes, sizes={SIZES})")
    print(f"分尺寸 PNG -> {ASSETS}\\app_icon_<size>.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())