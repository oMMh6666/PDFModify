from PIL import Image
import os
ico = "assets/app.ico"
sizes = [16, 20, 24, 32]
imgs = {}
for s in sizes:
    im = Image.open(ico)
    im.size = (s, s)
    imgs[s] = im.convert("RGBA")
# 8x zoom row
sheet = Image.new("RGB", (8*16*len(sizes) + 30*(len(sizes)+1), 8*16+40), (28,30,34))
x = 30
for s in sizes:
    big = imgs[s].resize((s*8, s*8), Image.NEAREST)
    sheet.paste(big.convert("RGB"), (x, 20), big)
    x += s*8 + 30
os.makedirs("tests/shots/icon", exist_ok=True)
sheet.save("tests/shots/icon/ico_small_8x.png")
# taskbar strip simulation: 16px icons at real size on dark + light bg
strip = Image.new("RGB", (60*10, 140), (32,34,38))
for i in range(10):
    strip.paste(imgs[16].convert("RGB"), (20+i*24, 20), imgs[16])
strip.paste((240,240,240), (0, 70, 600, 140))
for i in range(10):
    strip.paste(imgs[16].convert("RGB"), (20+i*24, 90), imgs[16])
strip.save("tests/shots/icon/ico_taskbar_sim.png")
print("ok")
