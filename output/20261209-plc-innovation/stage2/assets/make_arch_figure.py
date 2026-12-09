# -*- coding: utf-8 -*-
"""生成「三层职责分离与降级路径」示意图（PNG，产品深蓝配色）。

设计取舍：图形只承载结构，细节交给正文表格，因此字号可以放大，
保证插入 A4 后正文标签不小于 6.5pt。
"""
import os
from PIL import Image, ImageDraw, ImageFont

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "arch-flow.png")
S = 2
W, H = 1360, 900

C_INK, C_INK2, C_INK3 = "#00274F", "#4A6680", "#5E7F9C"
C_ACC, C_ACC_S = "#0074C5", "#E8F3FB"
C_LINE, C_RED, C_GREEN = "#D7E3EF", "#B23A2E", "#1F8A4C"

F_REG = "C:/Windows/Fonts/msyh.ttc"
F_BLD = "C:/Windows/Fonts/msyhbd.ttc"


def font(size, bold=False):
    return ImageFont.truetype(F_BLD if bold else F_REG, int(size * S))


img = Image.new("RGB", (W * S, H * S), "#FFFFFF")
d = ImageDraw.Draw(img)


def sc(v):
    return int(v * S)


def text(xy, s, size, color=C_INK, bold=False, anchor="lt"):
    d.text((sc(xy[0]), sc(xy[1])), s, font=font(size, bold), fill=color, anchor=anchor)


def tw(s, size, bold=False):
    b = d.textbbox((0, 0), s, font=font(size, bold))
    return (b[2] - b[0]) / S


def box(x, y, w, h, fill="#FFFFFF", outline=C_LINE, width=2, radius=12):
    d.rounded_rectangle([sc(x), sc(y), sc(x + w), sc(y + h)],
                        radius=sc(radius), fill=fill, outline=outline, width=int(width * S))


def chip(x, y, s, size=16, color=C_ACC, bg=C_ACC_S):
    w = tw(s, size, True) + 26
    d.rounded_rectangle([sc(x), sc(y), sc(x + w), sc(y + 32)], radius=sc(16), fill=bg)
    text((x + 13, y + 7), s, size, color, True)
    return w


def arrow_h(x1, x2, y, label_lines, dashed=False, color=C_INK2, size=18, lcolor=None):
    y0 = sc(y)
    head = 15
    if dashed:
        cx, on, step = x1, 8, 13
        while cx < x2 - head:
            d.line([sc(cx), y0, sc(min(cx + on, x2 - head)), y0], fill=color, width=sc(2))
            cx += step
    else:
        d.line([sc(x1), y0, sc(x2 - head + 2), y0], fill=color, width=sc(2))
    d.polygon([(sc(x2), y0), (sc(x2 - head), y0 - sc(7)), (sc(x2 - head), y0 + sc(7))], fill=color)
    cx = (x1 + x2) / 2
    for i, ln in enumerate(label_lines):
        col = (lcolor or {}).get(i, color)
        bold = lcolor is not None and i in (lcolor or {})
        text((cx, y - (size + 6) * (len(label_lines) - i) - 10), ln, size, col, bold, anchor="mt")


# ── 现场层 ────────────────────────────────────────────────
AX, AY, AW, AH = 28, 250, 206, 250
box(AX, AY, AW, AH)
chip(AX + 22, AY + 20, "现场层", 15)
text((AX + 22, AY + 62), "S7-1200", 34, C_INK, True)
text((AX + 22, AY + 108), "PLC · DB 数据块", 19, C_INK3)
d.line([sc(AX + 22), sc(AY + 148), sc(AX + AW - 22), sc(AY + 148)], fill=C_LINE, width=sc(1))
text((AX + 22, AY + 168), "变量位 / 模拟量", 19, C_INK2)
text((AX + 22, AY + 200), "默认 2 s 轮询", 19, C_INK2)

# ── 判定层 ────────────────────────────────────────────────
BX, BY, BW, BH = 360, 140, 380, 560
box(BX, BY, BW, BH, fill="#FBFDFF", outline=C_ACC, width=2.5)
chip(BX + 26, BY + 22, "判定层", 15)
text((BX + 26, BY + 64), "桥接服务", 36, C_INK, True)
text((BX + 26, BY + 114), "Python · aiohttp · 7×24 常驻", 19, C_INK3)
d.line([sc(BX + 26), sc(BY + 158), sc(BX + BW - 26), sc(BY + 158)], fill="#CFE3F3", width=sc(1))

rows = ["报警判定与落盘", "本地语音播报", "对策库（口缓解锁）", "确认与静音"]
rows[2] = "对策库与编辑口令"
for i, s in enumerate(rows):
    cy = BY + 190 + i * 74
    d.ellipse([sc(BX + 26), sc(cy), sc(BX + 50), sc(cy + 24)], fill=C_ACC_S)
    text((BX + 38, cy + 12), str(i + 1), 14, C_ACC, True, anchor="mm")
    text((BX + 64, cy + 1), s, 23, C_INK, True)

text((BX + 26, BY + BH - 52), "本层闭环，不依赖网络与 AI", 19, C_ACC)

# ── 显示层 ────────────────────────────────────────────────
CX, CW = 870, 450
box(CX, 140, CW, 260)
chip(CX + 26, 162, "显示层", 15)
text((CX + 26, 204), "移动工作台（PWA）", 30, C_INK, True)
text((CX + 26, 252), "实时数据 · 趋势 · 报警卡", 20, C_INK2)
text((CX + 26, 284), "智能体问答 · 备份恢复", 20, C_INK2)
text((CX + 26, 336), "配置以桥接为权威，可换端、可离线", 19, C_INK3)

# ── 决策层 ────────────────────────────────────────────────
DY, DH = 440, 260
box(CX, DY, CW, DH, fill="#FCFDFE", outline="#B9D2E6")
chip(CX + 26, DY + 22, "决策层 · 旁路", 15, C_INK2, "#F2F7FB")
text((CX + 26, DY + 64), "Dify Chatflow · 8 节点", 28, C_INK, True)
text((CX + 26, DY + 112), "对策检索 · 模型推理", 20, C_INK2)
text((CX + 26, DY + 144), "安全过滤 · 结构化输出", 20, C_INK2)
text((CX + 26, DY + 196), "可整体关闭；不可用时回退免密钥通道", 19, C_INK3)

# ── 链路 ──────────────────────────────────────────────────
arrow_h(AX + AW, BX, 375, ["snap7", "只读 db_read"], lcolor={1: C_RED}, size=17)

arrow_h(BX + BW, CX, 270, ["WebSocket", "推送"])
arrow_h(BX + BW, CX, 570, ["报警事件", "异步外发"], dashed=True)

# ── 失效场景条 ────────────────────────────────────────────
FY = 760
d.line([sc(28), sc(FY - 18), sc(1320), sc(FY - 18)], fill=C_LINE, width=sc(1))
text((28, FY), "失效场景下的可用性", 18, C_INK3, True)
band = [
    ("断网 / 断 AI", "报警仍落盘并语音播报", C_GREEN),
    ("手机关屏", "桥接判定不受影响", C_GREEN),
    ("桥接连不上", "七态给出处置指向", C_ACC),
]
bx0 = 28
for k, v, col in band:
    d.ellipse([sc(bx0), sc(FY + 40), sc(bx0 + 11), sc(FY + 51)], fill=col)
    text((bx0 + 22, FY + 34), k, 20, C_INK, True)
    text((bx0 + 22 + tw(k, 20, True) + 14, FY + 34), "— " + v, 20, C_INK2)
    bx0 += tw(k, 20, True) + 14 + tw("— " + v, 20) + 90

img.crop((sc(14), sc(120), sc(1338), sc(840))).resize(
    (1324, 720), Image.LANCZOS).save(OUT, "PNG", dpi=(300, 300))
print("saved:", OUT, os.path.getsize(OUT), "bytes")
