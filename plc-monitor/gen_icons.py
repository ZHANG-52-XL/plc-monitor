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


def make_maskable(size, path):
    """maskable 图标：背景铺满画布，内容缩进中心 80% 安全区（Android 自适应图标裁剪安全）。"""
    s = size
    img = Image.new("RGBA", (s, s), (14, 131, 69, 255))  # 背景铺满（无透明边）
    d = ImageDraw.Draw(img)
    # 内容画在中心 78% 区域，再整体贴回安全区
    inner = int(s * 0.78)
    content = Image.new("RGBA", (inner, inner), (0, 0, 0, 0))
    dc = ImageDraw.Draw(content)
    pad = int(inner * 0.22)
    dc.rounded_rectangle([pad, pad, inner - pad, inner - pad], radius=int(inner * 0.1),
                         outline=(255, 255, 255, 255), width=max(2, inner // 34))
    pts_rel = [(0.30, 0.55), (0.42, 0.55), (0.48, 0.38), (0.56, 0.68), (0.62, 0.55), (0.70, 0.55)]
    pts = [(x * inner, y * inner) for x, y in pts_rel]
    dc.line(pts, fill=(255, 255, 255, 255), width=max(3, inner // 22), joint="curve")
    dc.line([(inner * 0.30, 0.72 * inner), (inner * 0.30, 0.80 * inner),
             (inner * 0.70, 0.80 * inner), (inner * 0.70, 0.72 * inner)],
            fill=(255, 255, 255, 255), width=max(2, inner // 30), joint="curve")
    off = (s - inner) // 2
    img.alpha_composite(content, (off, off))
    img.save(path)
    print("saved", path)


make(512, "icons/icon-512.png")
make(192, "icons/icon-192.png")
make_maskable(512, "icons/icon-512-maskable.png")
make_maskable(192, "icons/icon-192-maskable.png")
