# -*- coding: utf-8 -*-
"""从 build-r4 同源模型生成 MCGS嵌入版手工制作蓝图与素材。
坐标取文字扩框后的最终模型（pages.json -> session/models/*.json），与 McgsPro 会话一致。
"""
import base64, csv, json, re
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(r"D:/HMI-WORK/hmi-plc-monitor")
BUILD = ROOT / "build-r4/session"
OUT = ROOT / "mcgs-emb-package"
SLICES = OUT / "切片"
REFS = OUT / "参考图"
for d in (OUT, SLICES, REFS):
    d.mkdir(parents=True, exist_ok=True)

F_R = r"C:/Windows/Fonts/msyh.ttc"
F_B = r"C:/Windows/Fonts/msyhbd.ttc"
_font_cache = {}
def font(size, bold=False):
    key = (size, bold)
    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(F_B if bold else F_R, size, index=0)
    return _font_cache[key]

def hx(c, default=(0, 0, 0)):
    if not isinstance(c, str):
        return default
    m = re.fullmatch(r"#([0-9a-fA-F]{6})", c)
    if not m:
        return default
    v = m.group(1)
    return tuple(int(v[i:i+2], 16) for i in (0, 2, 4))

def svg_fills(svg):
    return re.findall(r'fill="#([0-9a-fA-F]{6})"', svg)

def rounded(d, box, r, fill, outline=None, width=1):
    d.rounded_rectangle(box, radius=r, fill=fill, outline=outline, width=width)

# ---------- 1. 切片 ----------
def slice_bg():
    img = Image.new("RGB", (800, 480), "#eef2f6")
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 800, 40], fill="#ffffff")
    d.rectangle([0, 40, 88, 480], fill="#ffffff")
    d.rectangle([88, 40, 800, 68], fill="#f5f8fb")
    d.line([0, 39, 800, 39], fill="#d8e1ea")
    d.line([87, 40, 87, 480], fill="#d8e1ea")
    img.save(SLICES / "bg_800x480.png")

def slice_logo():
    img = Image.new("RGBA", (28, 28), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    rounded(d, [0, 0, 27, 27], 6, "#1668c7")
    d.ellipse([7, 6, 21, 20], fill="#ffffff")
    d.ellipse([10, 9, 13, 12], fill="#1668c7")
    d.ellipse([15, 9, 18, 12], fill="#1668c7")
    img.save(SLICES / "logo_28x28.png")

def slice_proc():
    img = Image.new("RGBA", (260, 312), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    rounded(d, [115, 8, 145, 18], 2, "#e6a23c")
    rounded(d, [80, 20, 180, 110], 6, "#f5f8fb", "#1668c7", 2)
    d.line([130, 110, 130, 170], fill="#1668c7", width=4)
    d.ellipse([181, 126, 209, 154], fill="#f5f8fb", outline="#1668c7", width=2)
    d.line([209, 140, 240, 140], fill="#1668c7", width=3)
    d.line([130, 170, 130, 214], fill="#1668c7", width=4)
    d.ellipse([104, 214, 156, 266], fill="#f5f8fb", outline="#1668c7", width=2)
    d.line([118, 240, 142, 240], fill="#1668c7", width=3)
    d.line([130, 240, 138, 228], fill="#1668c7", width=3)
    rounded(d, [40, 290, 220, 296], 3, "#d8e1ea")
    img.save(SLICES / "proc_260x312.png")

def slice_lamps():
    for name, color in (("lamp_on", "#18a058"), ("lamp_off", "#c3cdd6"), ("lamp_err", "#d03050")):
        img = Image.new("RGBA", (24, 24), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse([1, 1, 23, 23], fill=color)
        if name != "lamp_off":
            d.ellipse([7, 7, 17, 17], fill="#ffffff")
        img.save(SLICES / f"{name}_24x24.png")

def slice_btns():
    for name, color in (("btn_green", "#18a058"), ("btn_green_p", "#0f7a41"),
                        ("btn_red", "#d03050"), ("btn_red_p", "#a02038"),
                        ("btn_blue", "#1668c7"), ("btn_blue_p", "#0e4f96")):
        img = Image.new("RGBA", (180, 34), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        rounded(d, [0, 0, 179, 33], 5, color)
        img.save(SLICES / f"{name}_180x34.png")

def slice_nav():
    for name, fill, outline in (("nav_idle", "#f5f8fb", "#d8e1ea"), ("nav_pressed", "#1668c7", None)):
        img = Image.new("RGBA", (80, 48), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        rounded(d, [0, 0, 79, 47], 5, fill, outline, 1)
        img.save(SLICES / f"{name}_80x48.png")

def slice_cards():
    for name, size in (("card", (220, 44)), ("card_s", (160, 24))):
        w, h = size
        img = Image.new("RGBA", size, (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        rounded(d, [0, 0, w-1, h-1], 6 if name == "card" else 4, "#ffffff", "#d8e1ea", 1)
        img.save(SLICES / f"{name}_{w}x{h}.png")

slice_bg(); slice_logo(); slice_proc(); slice_lamps(); slice_btns(); slice_nav(); slice_cards()

PIC_CACHE = {
    "@bg": SLICES / "bg_800x480.png", "@logo": SLICES / "logo_28x28.png",
    "@proc": SLICES / "proc_260x312.png", "@lamp_on": SLICES / "lamp_on_24x24.png",
    "@lamp_off": SLICES / "lamp_off_24x24.png", "@lamp_err": SLICES / "lamp_err_24x24.png",
    "@btn_green": SLICES / "btn_green_180x34.png", "@btn_green_p": SLICES / "btn_green_p_180x34.png",
    "@btn_red": SLICES / "btn_red_180x34.png", "@btn_red_p": SLICES / "btn_red_p_180x34.png",
    "@btn_blue": SLICES / "btn_blue_180x34.png", "@btn_blue_p": SLICES / "btn_blue_p_180x34.png",
    "@nav_idle": SLICES / "nav_idle_80x48.png", "@nav_pressed": SLICES / "nav_pressed_80x48.png",
}

PIC_BY_ID = {"bg": SLICES / "bg_800x480.png", "logo": SLICES / "logo_28x28.png",
             "proc": SLICES / "proc_260x312.png"}

def resolve(svg_str, ident=None):
    if isinstance(svg_str, str) and svg_str.startswith("@"):
        return PIC_CACHE.get(svg_str)
    return PIC_BY_ID.get(ident)

# 变量 -> 建议S7地址（与HTML演示一致，标注为命名建议）
VAR_ADDR = {
    "sys_run": "M0.0", "com_ok": "（设计变量·通讯状态）", "motor_run": "Q0.0",
    "heater_run": "Q0.1", "pump_run": "Q0.2", "jog_out": "Q0.3", "estop": "I0.1",
    "ext_start": "I0.0", "fault_in": "I0.2", "auto_mode": "M0.1",
    "temp_set": "DB1.DBD0 REAL", "temp_fb": "DB1.DBD4 REAL", "press_fb": "DB1.DBW8 REAL",
    "press_max": "DB1.DBD20 REAL", "flow_fb": "DB1.DBW10 REAL", "flow_min": "DB1.DBW22 REAL",
    "sample_sec": "DB1.DBW24 INT", "run_hours": "DB1.DBD12 REAL", "start_count": "DB1.DBW16 INT",
    "oil_life": "（设计占位·维护台账）", "filter_life": "（设计占位·维护台账）", "belt_life": "（设计占位·维护台账）",
}
VAR_DESC = {
    "sys_run": "系统运行标志", "com_ok": "通讯正常", "motor_run": "主电机运行", "heater_run": "加热器运行",
    "pump_run": "循环泵运行", "jog_out": "点动输出", "estop": "急停输入", "ext_start": "外部启动按钮",
    "fault_in": "电机故障反馈", "auto_mode": "自动模式", "temp_set": "温度设定", "temp_fb": "温度反馈",
    "press_fb": "压力反馈", "press_max": "压力上限", "flow_fb": "流量反馈", "flow_min": "流量下限报警",
    "sample_sec": "采样周期", "run_hours": "累计运行小时", "start_count": "启停次数",
    "oil_life": "润滑油寿命%", "filter_life": "滤芯寿命%", "belt_life": "皮带寿命%",
}
KIND_EMB = {
    "picture": "图片构件",
    "label": "标签构件",
    "numeric_output": "数值构件（输出）",
    "numeric_input": "输入框构件（数值输入）",
    "bit_switch": "按钮构件（按1松0/取反，见动作列）",
    "lamp": "指示灯构件（或标签+可见度动画）",
    "navigation": "按钮构件+窗口跳转脚本",
    "alarm_strip": "标签构件作底 + 报警显示构件",
    "alarm_browser": "报警显示构件（实时）/ 历史报警构件",
    "gauge": "仪表构件",
    "percentage_fill": "填充构件",
    "realtime_trend": "实时曲线构件",
}
KIND_CN = {
    "picture": "图片", "label": "文字", "numeric_output": "数值显示", "numeric_input": "数值输入",
    "bit_switch": "位命令按钮", "lamp": "指示灯", "navigation": "画面跳转", "alarm_strip": "报警条",
    "alarm_browser": "报警浏览", "gauge": "仪表", "percentage_fill": "百分比填充", "realtime_trend": "实时趋势",
}

pages_json = json.load(open(BUILD / "pages.json", encoding="utf-8"))
models = {}
for pg in pages_json["pages"]:
    models[pg["id"]] = json.load(open(BUILD / pg["model"], encoding="utf-8"))

# ---------- 2. 页面参考图 ----------
def draw_page(pid):
    m = models[pid]
    img = Image.new("RGB", (m["width"], m["height"]), "#eef2f6")
    d = ImageDraw.Draw(img)
    initials = m["preview_initial"]
    for c in sorted(m["components"], key=lambda x: x.get("z", 0)):
        k, r, ident = c["kind"], c["rect"], c["id"]
        l, t, ri, b = r
        if k == "picture":
            src = resolve(c.get("svg"), ident)
            if src:
                pic = Image.open(src).convert("RGBA")
                if pic.size != (ri - l, b - t):
                    pic = pic.resize((ri - l, b - t))
                img.paste(pic, (l, t), pic)
        elif k == "alarm_strip":
            d.rectangle(r, fill=hx(c.get("background_color"), "#f5f8fb"))
        elif k == "label":
            f = c["font"]
            d.text((l + 2, t + 2), c["text"], font=font(f["size_px"], f["weight"] == 700), fill=hx(f["color"]))
        elif k in ("numeric_output", "numeric_input"):
            bg = c.get("background", {}).get("svg", "")
            fills = svg_fills(bg)
            d.rectangle([l, t, ri, b], fill=hx(fills[0], "#ffffff") if fills else "#ffffff",
                        outline="#d8e1ea")
            v = initials.get((c.get("binding") or {}).get("name"), 0)
            dig = c.get("digits", 0)
            txt = f"{v:.{dig}f}" if isinstance(v, (int, float)) else str(v)
            f = c["font"]
            bb = d.textbbox((0, 0), txt, font=font(f["size_px"], f["weight"] == 700))
            d.text(((l + ri - (bb[2] - bb[0])) // 2, (t + b - (bb[3] - bb[1])) // 2 - 2),
                   txt, font=font(f["size_px"], f["weight"] == 700), fill=hx(f["color"], "#1e2a35"))
        elif k == "bit_switch":
            s0 = svg_fills(c["states"]["s0"])
            cap = c["captions"]["s0"]
            col = hx(s0[0], "#1668c7") if s0 else "#1668c7"
            rounded(d, [l, t, ri, b], 5, col)
            f = c["font"]
            fnt = font(f["size_px"], f["weight"] == 700)
            bb = d.textbbox((0, 0), cap, font=fnt)
            d.text(((l + ri - (bb[2] - bb[0])) // 2, (t + b - (bb[3] - bb[1])) // 2 - 2),
                   cap, font=fnt, fill=hx(c["state_colors"]["s0"], "#ffffff"))
        elif k == "lamp":
            s1 = c["states"]["s1"]
            fills = svg_fills(s1)
            col = hx(fills[0], "#18a058") if fills else "#18a058"
            d.ellipse([l, t, ri, b], fill=col)
        elif k == "navigation":
            s0 = svg_fills(c["states"]["s0"])
            rounded(d, [l, t, ri, b], 5, hx(s0[0], "#f5f8fb") if s0 else "#f5f8fb",
                    "#d8e1ea", 1)
            f = c["font"]
            fnt = font(f["size_px"])
            bb = d.textbbox((0, 0), c["text"], font=fnt)
            d.text(((l + ri - (bb[2] - bb[0])) // 2, (t + b - (bb[3] - bb[1])) // 2 - 2),
                   c["text"], font=fnt, fill=hx(f["color"], "#24334A"))
        elif k == "alarm_browser":
            d.rectangle(r, fill="#ffffff", outline="#d8e1ea")
            mode = "实时报警浏览" if c.get("alarm_mode") == "realtime" else "历史报警浏览"
            d.text((l + 6, t + 4), mode + "（嵌入版报警构件）", font=font(11), fill="#5b6b7a")
        elif k == "realtime_trend":
            d.rectangle(r, fill="#ffffff", outline="#d8e1ea")
            d.text((l + 6, t + 4), "实时趋势曲线（嵌入版实时曲线构件）", font=font(11), fill="#5b6b7a")
            step = max(1, (ri - l) // (c.get("x_major", 6) + 1))
            for gx in range(l + step, ri, step):
                d.line([gx, t + 24, gx, b - 2], fill="#eef2f6")
            d.line([l + 2, b - 2, ri - 2, b - 2], fill="#1668c7", width=2)
        elif k == "percentage_fill":
            d.rectangle(r, fill=hx(c.get("background_color"), "#f5f8fb"), outline="#d8e1ea")
            vmax = c.get("max", 100)
            v = initials.get((c.get("binding") or {}).get("name"), 0)
            wbar = int((ri - l) * max(0.0, min(1.0, v / vmax)))
            d.rectangle([l + 1, t + 1, l + wbar, b - 1], fill=hx(c.get("fill_color"), "#18a058"))
            if not c.get("hide_text"):
                d.text(((l + ri) // 2 - 14, (t + b) // 2 - 8), f"{v}%", font=font(11), fill="#ffffff")
    img.save(REFS / f"{pid}.png")

for pid in models:
    draw_page(pid)

# ---------- 3. 变量表 CSV ----------
src = json.load(open(ROOT / "project/project.json", encoding="utf-8"))
with open(OUT / "变量表.csv", "w", newline="", encoding="utf-8-sig") as fp:
    w = csv.writer(fp)
    w.writerow(["变量名", "类型", "初值", "量程下限", "量程上限", "小数位", "建议S7地址", "说明"])
    for v in src["variables"]:
        w.writerow([
            v["name"], "开关型" if v["kind"] == 1 else "数值型", v["initial"],
            v.get("min", ""), v.get("max", ""), v.get("digits", ""),
            VAR_ADDR.get(v["name"], "待定"), VAR_DESC.get(v["name"], ""),
        ])

# ---------- 4. 控件清单 CSV ----------
with open(OUT / "控件清单.csv", "w", newline="", encoding="utf-8-sig") as fp:
    w = csv.writer(fp)
    w.writerow(["页面", "控件ID", "设计类型", "嵌入版构件建议", "左", "上", "右", "下",
                "文字/状态0文字", "状态1文字", "变量", "动作", "量程", "小数位", "备注"])
    for pg in pages_json["pages"]:
        m = models[pg["id"]]
        for c in m["components"]:
            k = c["kind"]
            b = c.get("binding") or {}
            txt0 = c.get("text", c.get("captions", {}).get("s0", ""))
            txt1 = c.get("captions", {}).get("s1", "")
            rng = f"{c.get('min','')}~{c.get('max','')}" if "min" in c else ""
            note = ""
            if k == "navigation":
                note = "跳转目标窗口：" + c.get("target_name", "")
            if k == "alarm_browser":
                note = "模式：" + c.get("alarm_mode", "")
            if k == "realtime_trend":
                note = f"时长{c.get('time_minutes')}分钟 Y上限{c.get('y_max')}"
            w.writerow([pg["name"], c["id"], KIND_CN.get(k, k), KIND_EMB.get(k, "待定"),
                        c["rect"][0], c["rect"][1], c["rect"][2], c["rect"][3],
                        txt0, txt1, b.get("name", ""), c.get("action", ""), rng,
                        c.get("digits", ""), note])

# ---------- 5. 蓝图 HTML ----------
def b64(path):
    return base64.b64encode(open(path, "rb").read()).decode("ascii")

page_sections = []
for pg in pages_json["pages"]:
    pid, m = pg["id"], models[pg["id"]]
    rows = []
    for c in m["components"]:
        b = c.get("binding") or {}
        k = c["kind"]
        txt = c.get("text") or c.get("captions", {}).get("s0", "")
        cap = f"{txt}"
        extra = ""
        if k == "navigation":
            extra = f" → {c.get('target_name')}"
        if k in ("numeric_output", "numeric_input"):
            extra = f" 量程{c.get('min')}~{c.get('max')} · {c.get('digits',0)}位小数"
        if k == "bit_switch" and c.get("action"):
            extra = f" 动作:{'按1松0' if c['action']=='momentary' else '取反'}"
        if k == "realtime_trend":
            extra = f" {c.get('time_minutes')}分钟 Y≤{c.get('y_max')}"
        rows.append(
            f"<tr><td>{c['id']}</td><td>{KIND_CN.get(k,k)}</td><td>{KIND_EMB.get(k,'')}</td>"
            f"<td>{c['rect'][0]},{c['rect'][1]},{c['rect'][2]},{c['rect'][3]}</td>"
            f"<td>{cap}{extra}</td><td>{b.get('name','') or ''}</td>"
            f"<td>{VAR_ADDR.get(b.get('name',''),'')}</td></tr>")
    page_sections.append(f"""
    <section>
      <h2>{pg["name"]}（{pg["id"]}）</h2>
      <img class="ref" src="data:image/png;base64,{b64(REFS / (pid + '.png'))}" width="800" height="480" alt="{pg['name']}">
      <table>
        <tr><th>控件ID</th><th>设计类型</th><th>嵌入版构件建议</th><th>坐标 L,T,R,B</th><th>文字/参数</th><th>设计变量</th><th>建议S7地址</th></tr>
        {''.join(rows)}
      </table>
    </section>""")

var_rows = "".join(
    f"<tr><td>{v['name']}</td><td>{'开关型' if v['kind']==1 else '数值型'}</td><td>{v['initial']}</td>"
    f"<td>{v.get('min','')}{'' if v['kind']==1 else ' ~ '+str(v.get('max'))}</td>"
    f"<td>{v.get('digits','') if v['kind']==2 else ''}</td><td>{VAR_ADDR.get(v['name'],'待定')}</td>"
    f"<td>{VAR_DESC.get(v['name'],'')}</td></tr>"
    for v in src["variables"])

html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8"><title>MCGS嵌入版制作蓝图 · PLC设备监控（800×480）</title>
<style>
 body{{font-family:"Microsoft YaHei",sans-serif;background:#f0f2f5;color:#1e2a35;margin:0;padding:24px;max-width:900px;margin:0 auto;}}
 h1{{font-size:20px;}} h2{{font-size:16px;margin:26px 0 8px;border-left:4px solid #1668c7;padding-left:8px;}}
 table{{border-collapse:collapse;width:100%;font-size:12px;background:#fff;}}
 th,td{{border:1px solid #d8e1ea;padding:4px 7px;text-align:left;}} th{{background:#f5f8fb;color:#5b6b7a;font-weight:normal;}}
 .ref{{border:1px solid #d8e1ea;background:#fff;display:block;margin:10px 0;}}
 .warn{{background:#fff7e8;border:1px solid #f0c67e;padding:10px 14px;border-radius:6px;font-size:13px;}}
 .step{{background:#fff;border:1px solid #d8e1ea;border-radius:6px;padding:10px 16px;margin:10px 0;font-size:13px;line-height:1.7;}}
 code{{background:#f5f8fb;padding:0 4px;border-radius:3px;}}
</style></head><body>
<h1>MCGS嵌入版制作蓝图 · PLC设备监控系统（7英寸 800×480）</h1>
<p>坐标单位：像素（L,T,R,B），与文字扩框后的最终设计一致。页面顺序：运行总览 → 手动操作 → 参数设置 → 报警记录 → IO监控 → 设备维护（窗口名即页名）。</p>

<div class="warn"><b>重要声明：</b>本蓝图按设计稿整理，用于在 MCGS<b>嵌入版</b>组态环境中手工排布。
嵌入版构件名称以您所用版本的“工具箱”实际名称为准；本蓝图未经嵌入版实测验证。
S7 地址列为<b>命名建议</b>，请按实际 PLC 程序核对后再绑定。</div>

<h2>制作步骤</h2>
<div class="step">
1. 新建工程，窗口分辨率选 <b>800×480</b>（与触摸屏一致），新建 6 个窗口，按页名命名。<br>
2. 在“实时数据库”中按<a href="#vars">变量表</a>建立变量（开关型/数值型，量程与小数位照抄），数值型按建议挂接通道地址。<br>
3. 每页按“控件清单”逐个放置构件：<code>bg_800x480.png</code> 作整页底图（图片构件，坐标 0,0,800,480）；顶部栏、导航、内容区按坐标摆放。<br>
4. 图片类：把 <code>切片/</code> 文件夹里的 PNG 按对应尺寸放入图片构件（logo、工艺图、指示灯、按钮底图、卡片底图）。<br>
5. 按钮动作：启停类按钮用“取反”或“按1松0”模式绑定对应开关型变量；急停/点动用“按1松0”；画面跳转按钮在“脚本程序”里用窗口跳转函数指向目标窗口名。<br>
6. 报警：在实时数据库中为 temp_fb/press_fb/flow_fb/fault_in 等设置报警上下限与报警属性；实时报警放“报警显示”构件，历史报警用历史报警构件并开启数据保存。<br>
7. 参数页数值输入框设置输入上下限（照控件清单量程列）；趋势页实时曲线绑定 temp_fb。<br>
8. 全部完成后进入“下载配置/模拟运行”逐页核对坐标与绑定。
</div>

<h2>变量表（22个设计变量）</h2>
<table id="vars">
 <tr><th>变量名</th><th>类型</th><th>初值</th><th>量程</th><th>小数位</th><th>建议S7地址</th><th>说明</th></tr>
 {var_rows}
</table>
<p style="font-size:12px;color:#5b6b7a;">同名 CSV 已随包输出（变量表.csv / 控件清单.csv，Excel 可直接打开）。</p>

{''.join(page_sections)}

<div class="warn" style="margin-top:20px;"><b>能力缺项记录：</b>本包不生成嵌入版工程文件、不自动写入组态环境；
工艺流程图为静态示意图（含加热器/泵/电机的状态表达需按步骤5用按钮或可见度动画实现）；
安全联锁（急停优先、启停互锁）属于PLC与嵌入版脚本逻辑，请按现场规程实现并验证。</div>
</body></html>"""

open(OUT / "嵌入版制作蓝图.html", "w", encoding="utf-8").write(html)
print("OK ->", OUT)
print("slices:", len(list(SLICES.glob("*.png"))), "| refs:", len(list(REFS.glob("*.png"))))
