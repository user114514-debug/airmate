"""把生成的方形图标做成 Flet 要的 assets/icon.png。

生成的图四周留了一圈白边（模型爱画圆角卡片），Android 桌面会把整个方块裁成
圆角或圆形，白边会跟着露出来，很难看。这里按"与纯白的差异"求出内容框，
裁掉白边，再统一缩放成 1024×1024。
"""

from PIL import Image, ImageChops

RAW = "D:/py/airmate/assets/_raw_icon.png"
OUT = "D:/py/airmate/assets/icon.png"

im = Image.open(RAW).convert("RGB")
w, h = im.size
print("原图:", im.size)

# 白边不是纯 255，用亮度阈值求"非白内容"的范围
lum = im.convert("L")
mask = lum.point(lambda v: 0 if v > 248 else 255)
bbox = mask.getbbox()
print("内容框:", bbox)

if bbox:
    l, t, r, b = bbox
    # 卡片本身是圆角，四角仍是白的。再把框往里收 13%，
    # 让绿色一直铺到四边，剩下的事交给 Android 自己的图标遮罩。
    cw, ch = r - l, b - t
    inset = int(min(cw, ch) * 0.13)
    l, t = min(l + inset, w // 2), min(t + inset, h // 2)
    r, b = max(r - inset, w // 2), max(b - inset, h // 2)
    im = im.crop((l, t, r, b))
    print("裁切后:", im.size)

# 裁成正方形（防裁切后不是正比）
s = min(im.size)
cx, cy = im.size[0] // 2, im.size[1] // 2
im = im.crop((cx - s // 2, cy - s // 2, cx + s // 2, cy + s // 2))

im = im.resize((1024, 1024), Image.LANCZOS)
im.save(OUT, "PNG", optimize=True)
print("已保存:", OUT, im.size)
