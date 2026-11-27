# 生成 PWA 图标：绿色圆角方块 + 白色监控波形
from PIL import Image, ImageDraw

def make(size, path):
    s = size
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = int(s * 0.22)
    d.rounded_rectangle([0, 0, s, s], radius=r, fill=(14, 131, 69, 255))  # #0E8345
    # 中央白色圆角"屏幕"
    pad = int(s * 0.22)
    d.rounded_rectangle([pad, pad, s - pad, s - pad], radius=int(s * 0.1),
                        outline=(255, 255, 255, 255), width=max(2, s // 34))
    # 折线（心跳/波形）
    pts_rel = [(0.30, 0.55), (0.42, 0.55), (0.48, 0.38), (0.56, 0.68), (0.62, 0.55), (0.70, 0.55)]
    pts = [(x * s, y * s) for x, y in pts_rel]
    d.line(pts, fill=(255, 255, 255, 255), width=max(3, s // 22), joint="curve")
    # 底部支架线
    d.line([(s * 0.30, 0.72 * s), (s * 0.30, 0.80 * s), (s * 0.70, 0.80 * s), (s * 0.70, 0.72 * s)],
           fill=(255, 255, 255, 255), width=max(2, s // 30), joint="curve")
    img.save(path)
    print("saved", path)

make(512, "icons/icon-512.png")
make(192, "icons/icon-192.png")
