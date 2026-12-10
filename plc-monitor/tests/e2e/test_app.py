# -*- coding: utf-8 -*-
"""E2E 测试（阶段3/5/6）— Playwright 无头浏览器，验收标准 A1–A13 中可自动化部分。

隔离性：
  - 每个用例使用独立的浏览器 Context（IndexedDB 完全隔离）；
  - 桥接服务使用独立端口 8092/8093/8094，不影响 8080 正式服务；
  - 不触碰用户真实数据。

运行：python tests/e2e/test_app.py
"""
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parent.parent.parent   # plc-monitor 目录
PORT = 8092          # E2E 专用桥接端口
URL = f"http://127.0.0.1:{PORT}"
TMP = Path(__file__).resolve().parent / "tmp"

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append((name, detail))
    print(f"  {'✓' if cond else '✗'} {name}" + (f"  [{detail}]" if detail and not cond else ""))


class Bridge:
    def __init__(self, port, extra_args=None, llm_config=None):
        self.port = port
        self.extra_args = list(extra_args or [])   # 例如 ["--password", "xxx"]
        self.llm_config = llm_config               # AI 兜底配置 dict（切片六 E2E）
        self.proc = None

    def start(self):
        TMP.mkdir(exist_ok=True)
        self.data_dir = TMP / f"data-{self.port}"   # 每个端口独立数据目录，不碰真实数据
        # 每次测试运行前清空：避免上一次运行的报警历史同步进本次页面，
        # 干扰"全新浏览器应只有本地数据"的断言（仅清测试目录，不碰真实数据）
        if self.data_dir.exists():
            import shutil
            shutil.rmtree(self.data_dir)
        self.data_dir.mkdir(exist_ok=True)
        args = [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo",
                "--port", str(self.port), "--data-dir", str(self.data_dir)] + self.extra_args
        if self.llm_config is not None:
            cfg_path = self.data_dir / "llm-config.json"
            cfg_path.write_text(json.dumps(self.llm_config, ensure_ascii=False), encoding="utf-8")
            args += ["--llm-config", str(cfg_path)]
        self.log = open(TMP / f"bridge-{self.port}.log", "ab")
        self.proc = subprocess.Popen(args, stdout=self.log, stderr=subprocess.STDOUT)
        time.sleep(1.8)
        if self.proc.poll() is not None:
            raise RuntimeError(f"bridge({self.port}) 启动即退出，见 tmp/bridge-{self.port}.log")
        import urllib.request
        urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=3).read()

    def stop(self):
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None


# ---------- 通用操作 ----------
def setup_dialogs(page, mode="accept"):
    """注册 dialog 处理器：记录消息并按 mode 自动 accept/dismiss。

    同一 page 重复调用只注册一次处理器（多次注册会叠加，先注册的
    处理器会抢先处理 dialog，导致 mode 混乱），后续调用仅更新 mode。
    """
    state = getattr(page, "_dlg_state", None)
    if state is None:
        state = {"mode": mode, "messages": []}

        def on_dialog(d):
            state["messages"].append(d.message)
            try:
                (d.accept() if state["mode"] == "accept" else d.dismiss())
            except Exception:
                pass

        page.on("dialog", on_dialog)
        page._dlg_state = state
    else:
        state["mode"] = mode
        state["messages"].clear()
    return state
def add_device(page, name, ip="192.168.0.1", var_name="温度", var_type="Real",
               key=True, alarm=False, unit="℃", extra_var=None, url=URL):
    """通过 UI 添加一台设备（含一个变量行），返回 None。"""
    page.goto(url)
    page.click('[data-tab="settings"]')
    page.click('[data-tab="devices"]')
    page.click('#btn-add-device')
    page.fill('#f-name', name)
    page.fill('#f-ip', ip)
    item = page.locator('.var-editor-item').first
    item.locator('.ve-name').fill(var_name)
    item.locator('.ve-type').select_option(var_type)
    item.locator('.ve-db').fill('1')
    item.locator('.ve-off').fill('0')
    item.locator('.ve-unit').fill(unit)
    if key:
        item.locator('.ve-key').check()
    if alarm:
        item.locator('.ve-alarm').check()
    if extra_var:
        page.click('#btn-editor-add-var')
        item2 = page.locator('.var-editor-item').nth(1)
        item2.locator('.ve-name').fill(extra_var['name'])
        item2.locator('.ve-type').select_option(extra_var.get('type', 'Real'))
        if extra_var.get('key'):
            item2.locator('.ve-key').check()
        if extra_var.get('alarm'):
            item2.locator('.ve-alarm').check()
    page.click('#editor-save')
    page.wait_for_timeout(300)
    # 同步时代：新端可能从桥接收到了其他端的历史设备并自动选中第一台——
    # 显式切换到刚添加的设备，保证后续断言针对的就是它（行点击 = switchDevice）
    page.locator('.device-row', has_text=name).first.locator('.dev-name').click()
    page.wait_for_timeout(300)


def goto_data(page):
    page.click('[data-tab="data"]')


def open_alarm_page(page, tab="current"):
    page.click('[data-tab="alarms"]')
    page.click(f'#alarm-seg [data-tab="{tab}"]')


# ---------- 用例 ----------
def t1_empty_states(browser):
    print("\n[T1] A13 首次安装空状态")
    ctx = browser.new_context()
    page = ctx.new_page()
    page.goto(URL)
    page.wait_for_selector('#status-text')
    st = page.locator('#status-text').inner_text()
    check("状态卡显示连接状态(桥接在线则'在线')", st in ("在线", "未连接", "重连中"), st)
    check("总览状态卡渲染正常", True)
    check("左侧窄轨渲染 8 个平级标签(总览/数据/孪生/报警/智能体/设备/指引/设置)",
          page.locator('.siderail .tab-btn[data-tab]').count() == 8)
    check("窄轨激活态在总览上", 'active' in page.locator('.siderail .tab-btn[data-tab="overview"]').get_attribute('class'))
    # 宽屏断点（≥760px，Playwright 默认 1280 宽即命中）：窄轨必须贴屏幕最左
    # （iPad 横屏回归：曾因 #shell 限宽居中导致窄轨悬在屏幕中间）
    rail_x = page.locator('.siderail').bounding_box()['x']
    check("宽屏下窄轨贴屏幕最左", rail_x == 0, f"rail x={rail_x}")
    check("关键指标显示引导提示", "请先添加设备" in page.locator('#key-cards').inner_text())
    check("状态卡提示添加设备", "添加" in page.locator('#status-sub').inner_text())
    page.click('[data-tab="data"]')
    check("数据页提示先添加设备", "添加设备" in page.locator('#var-empty').inner_text())
    page.click('[data-tab="alarms"]')
    check("报警页空状态", "没有报警" in page.locator('#alarm-current').inner_text())
    ctx.close()


def t2_validation(browser):
    print("\n[T2] A7 输入校验")
    ctx = browser.new_context()
    page = ctx.new_page()
    page.goto(URL)
    page.click('[data-tab="settings"]')
    page.click('[data-tab="devices"]')
    page.click('#btn-add-device')
    # 名称与 IP 都为空 → 拦截
    page.click('#editor-save')
    page.wait_for_selector('#toast:not([hidden])')
    check("空名称被拦截", "设备名称" in page.locator('#toast').inner_text())
    # 非法 IP → 拦截
    page.fill('#f-name', '校验设备')
    page.fill('#f-ip', '999.168.0.1')
    page.click('#editor-save')
    page.wait_for_timeout(400)
    check("非法 IP 被拦截", "IP" in page.locator('#toast').inner_text())
    # 变量位号超界（Bool, bit=9）→ 拦截
    page.fill('#f-ip', '192.168.0.1')
    item = page.locator('.var-editor-item').first
    item.locator('.ve-name').fill('开关')
    item.locator('.ve-type').select_option('Bool')
    item.locator('.ve-bit').fill('9')
    page.click('#editor-save')
    page.wait_for_timeout(400)
    check("位号 9 被拦截", "位号" in page.locator('#toast').inner_text())
    # 数据库中不应存在设备
    devices = page.evaluate("() => new Promise(r => { const q=indexedDB.open('plc-monitor'); q.onsuccess=()=>{const db=q.result; const rq=db.transaction('devices').objectStore('devices').getAll(); rq.onsuccess=()=>r(rq.result);} })")
    check("校验失败未产生脏数据", len(devices) == 0, str(len(devices)))
    ctx.close()


def t3_persistence_and_delete_confirm(browser):
    print("\n[T3] A1 持久化 + A8 删除确认")
    ctx = browser.new_context()
    page = ctx.new_page()
    add_device(page, "测试设备A", var_name="温度", key=True, unit="℃")
    check("保存后设备出现在列表", page.locator('.device-row').count() == 1)
    check("当前徽标显示", "当前" in page.locator('.device-row').first.inner_text())
    # 刷新页面验证持久化
    page.reload()
    page.wait_for_selector('#status-text')
    page.click('[data-tab="settings"]')
    page.click('[data-tab="devices"]')
    page.wait_for_selector('.device-row')
    check("重开后设备仍存在(A1)", "测试设备A" in page.locator('.device-row').first.inner_text())
    # 删除确认：取消 → 设备保留
    dlg = setup_dialogs(page, mode="dismiss")
    page.click('.device-row .dev-edit')
    page.click('#editor-delete')
    page.wait_for_timeout(600)
    check("删除弹出确认框(A8)", dlg["messages"] and "确定删除" in dlg["messages"][-1],
          str(dlg["messages"]))
    check("取消后设备保留", page.locator('.device-row').count() == 1)
    # 关闭编辑器，重新打开后删除（接受确认）
    page.click('#editor-close')
    page.wait_for_timeout(300)
    dlg["mode"] = "accept"
    page.click('.device-row .dev-edit')
    page.click('#editor-delete')
    page.wait_for_timeout(600)
    check("确认后设备删除", page.locator('.device-row').count() == 0)
    ctx.close()


def t4_device_switch(browser):
    print("\n[T4] A2 多设备切换")
    ctx = browser.new_context()
    page = ctx.new_page()
    add_device(page, "一号机", var_name="温度")
    add_device(page, "二号机", var_name="压力")
    page.wait_for_timeout(300)
    check("两台设备都在列表", page.locator('.device-row').count() == 2)
    # 通过底部弹层切换
    page.click('[data-tab="overview"]')
    page.click('#quick-device-btn')
    page.wait_for_selector('#device-sheet:not([hidden])')
    page.click('[data-pick] >> nth=1')
    page.wait_for_timeout(400)
    check("弹层切换后总览显示二号机", "二号机" in page.locator('#quick-device-name').inner_text())
    check("数据页联动", "二号机" in page.locator('#data-device-name').inner_text())
    # 通过设备管理页行点击切回
    page.click('[data-tab="settings"]')
    page.click('[data-tab="devices"]')
    page.locator('.device-row').first.click()
    page.wait_for_timeout(400)
    page.wait_for_timeout(300)
    page.click('[data-tab="overview"]')
    check("行点击切回一号机", "一号机" in page.locator('#quick-device-name').inner_text())
    ctx.close()


def t5_live_data_and_alarm(browser, bridge):
    print("\n[T5] A3 实时刷新 + A5 报警判定 + ★关键")
    ctx = browser.new_context()
    page = ctx.new_page()
    add_device(page, "在线设备", var_name="温度", key=True, unit="℃",
               extra_var={"name": "报警开关", "type": "Bool", "alarm": True})
    page.wait_for_timeout(1500)
    # A3：状态在线且数值更新
    page.wait_for_function("document.getElementById('status-text').textContent === '在线'", timeout=15000)
    check("状态卡显示在线", True)
    goto_data(page)
    page.wait_for_selector('.var-value:not(.stale)')
    t1 = page.locator('#last-update-time').inner_text()
    v1 = page.locator('.var-row').first.locator('.var-value').inner_text()
    page.wait_for_timeout(2600)
    t2 = page.locator('#last-update-time').inner_text()
    v2 = page.locator('.var-row').first.locator('.var-value').inner_text()
    check("最后更新时间在推进", t1 != t2, f"{t1} vs {t2}")
    # 数值刷新的确定性证据：趋势缓冲区随每次到达的数据增长
    # （demo 的 Real 是慢正弦波，短窗口内四舍五入后数值可能相同，不能作为断言依据）
    grew = page.wait_for_function(
        """() => {
            const dev = state.devices.find(d => d.id === state.currentDeviceId);
            if (!dev) return false;
            const tr = (state.trends[dev.id] || {})[dev.variables[0].name] || [];
            return tr.length >= 3;
        }""", timeout=15000)
    check("趋势缓冲随真实数据增长", bool(grew))
    check("无 '--' 占位（真数据非假数据）", "--" not in v1)
    # ★ 关键 → 总览出现/消失关键指标卡（以 .key-card 数量为准）
    page.click('.var-star >> nth=0')  # 取消★
    page.click('[data-tab="overview"]')
    page.wait_for_timeout(300)
    check("取消★后总览无关键卡", page.locator('.key-card').count() == 0)
    page.click('[data-tab="data"]')
    page.click('.var-star >> nth=0')
    page.click('[data-tab="overview"]')
    page.wait_for_timeout(300)
    check("设置★后总览出现关键卡", page.locator('.key-card').count() >= 1)
    # A5：报警位翻转 → 当前报警出现"报警中"
    open_alarm_page(page, "current")
    page.wait_for_selector('.alarm-item.active', timeout=60000)
    check("报警触发进入当前报警(A5)", "报警中" in page.locator('.alarm-item.active').first.inner_text())
    ctx.close()


def t6_offline_reconnect(browser, bridge):
    print("\n[T6] A6 断线与重连（独立桥接进程 8093）")
    b2 = Bridge(8093)
    b2.start()
    ctx = browser.new_context()
    page = ctx.new_page()
    base = "http://127.0.0.1:8093"
    add_device(page, "断线测试机", var_name="温度", url=base)
    page.wait_for_function("document.getElementById('status-text').textContent === '在线'", timeout=15000)
    page.wait_for_function("Object.keys(state.snapshot).length > 0", timeout=15000)
    check("初始在线且有数据快照", True)
    # 断开桥接
    b2.stop()
    page.wait_for_function(
        "() => ['重连中','未连接','连接失败','桥接未响应','网络不通','口令错误'].includes(document.getElementById('status-text').textContent)",
        timeout=15000)
    check("桥接停止后状态离开'在线'", True)
    # v1.1-④：手机有网但电脑侧不可达 → 细分状态应显示「桥接未响应」
    page.wait_for_function(
        "() => document.getElementById('status-text').textContent === '桥接未响应'",
        timeout=15000)
    check("细分状态显示'桥接未响应'", True)
    page.wait_for_timeout(2500)
    snap_ts = page.locator('#status-meta').inner_text()
    check("显示最后更新快照时间", "最后更新" in snap_ts, snap_ts)
    # 重启桥接 → 自动恢复在线
    b2.start()
    page.wait_for_function("document.getElementById('status-text').textContent === '在线'", timeout=15000)
    check("重启桥接后自动恢复在线", True)
    ctx.close()
    b2.stop()


def t7_backup_roundtrip(browser):
    print("\n[T7] A9 备份导出 + A10 导入覆盖")
    ctx = browser.new_context()
    page = ctx.new_page()
    add_device(page, "备份前设备", var_name="温度")
    TMP.mkdir(exist_ok=True)
    out_file = TMP / "export_test.json"
    page.click('[data-tab="settings"]')
    page.click('[data-open="sub-backup"]')
    with page.expect_download() as dl:
        page.click('#btn-export')
    download = dl.value
    check("导出文件名含时间戳", "plc-monitor-备份-" in download.suggested_filename and download.suggested_filename.endswith(".json"),
          download.suggested_filename)
    download.save_as(str(out_file))
    data = json.loads(out_file.read_text(encoding="utf-8"))
    check("备份含设备配置", any(d.get("name") == "备份前设备" for d in data.get("devices", [])),
          f"devices={[d.get('name') for d in data.get('devices', [])]}")
    check("备份含设置/快照字段", "settings" in data and "lastSnapshot" in data)
    # 修改备份后导入 → 全量覆盖
    data["devices"][0]["name"] = "恢复测试机"
    (TMP / "import_test.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    dlg = setup_dialogs(page, mode="accept")
    # 注入文件触发 onchange（原生文件选择对话框是浏览器 UI，无法自动化；
    # 注入后走的 input.onchange -> importBackup 与真实点击选择文件完全一致）
    import_content = (TMP / "import_test.json").read_text(encoding="utf-8")
    page.evaluate(
        """(content) => {
            const file = new File([content], 'import_test.json', {type: 'application/json'});
            const dt = new DataTransfer();
            dt.items.add(file);
            const input = document.getElementById('import-file');
            input.files = dt.files;
            input.dispatchEvent(new Event('change', {bubbles: true}));
        }""",
        import_content)
    page.wait_for_timeout(800)
    check("导入前弹出覆盖确认", dlg["messages"] and "覆盖" in dlg["messages"][-1], str(dlg["messages"]))
    page.wait_for_timeout(600)
    page.click('#sub-backup .back-btn')  # 关闭备份子页
    page.wait_for_timeout(300)
    page.click('[data-tab="devices"]')
    page.wait_for_selector('.device-row')
    check("导入覆盖后设备名为恢复测试机", page.locator('.device-row', has_text="恢复测试机").count() >= 1)
    ctx.close()


def t8_sw_offline_shell(browser):
    print("\n[T8] A11 Service Worker 离线外壳")
    ctx = browser.new_context()
    page = ctx.new_page()
    page.goto(URL)
    page.wait_for_timeout(2500)  # 等待 SW 安装并缓存外壳
    # 桥接不停止，但用 context.set_offline 模拟无网络
    ctx.set_offline(True)
    try:
        page.reload()
        page.wait_for_selector('#status-text', timeout=8000)
        check("离线时页面外壳仍可打开", True)
        # v1.1-④：断网 reload → WS/auth-check 全失败 + 浏览器离线 → 应显示「网络不通」
        page.wait_for_function(
            "() => ['未连接','连接失败','网络不通','桥接未响应'].includes(document.getElementById('status-text').textContent)",
            timeout=8000)
        check("离线时显示断连类状态(细分含'网络不通')",
              page.locator('#status-text').inner_text() in ("未连接", "连接失败", "网络不通", "桥接未响应"),
              page.locator('#status-text').inner_text())
    except Exception:
        check("离线时页面外壳仍可打开", False, "离线 reload 失败")
    ctx.set_offline(False)
    ctx.close()


def t9_offline_alarm_sync(browser):
    print("\n[T9] 报警 7×24：页面关闭期间报警仍记录，重开后同步")
    # 第一个浏览器实例：注册带报警位的设备后关闭（模拟手机不在收集现场）
    ctx1 = browser.new_context()
    page1 = ctx1.new_page()
    add_device(page1, "常驻设备", var_name="温度",
               extra_var={"name": "报警开关", "type": "Bool", "alarm": True})
    page1.wait_for_function(
        "() => state.devices.some(d => d.name === '常驻设备')", timeout=5000)
    ctx1.close()
    gap_start = int(time.time() * 1000)
    time.sleep(25)   # demo Bool 周期 12–17s，窗口内必有翻转；此期间无任何浏览器连接
    gap_end = int(time.time() * 1000)
    # 第二个浏览器实例（全新 IndexedDB）：打开 App 应回放桥接侧报警历史
    ctx2 = browser.new_context()
    page2 = ctx2.new_page()
    page2.goto(URL)
    page2.wait_for_function("state.wsStatus === 'online'", timeout=15000)
    page2.wait_for_function("state.alarms.length > 0", timeout=15000)
    # #13 重触发合并后可能并入更早的记录（triggeredAt 在窗口外，lastTriggeredAt 在窗口内），
    # 判定改为「该报警在窗口内被更新过」，语义不变：页面关闭期间桥接仍在判定并落盘。
    in_gap = page2.evaluate(
        f"state.alarms.filter(a => (a.lastTriggeredAt || a.triggeredAt) >= {gap_start}"
        f" && (a.lastTriggeredAt || a.triggeredAt) <= {gap_end}).length")
    check("页面关闭期间的报警被桥接记录并同步", in_gap >= 1, f"in_gap={in_gap}")
    check("同步的记录含设备名", "常驻设备" in page2.evaluate(
        "JSON.stringify(state.alarms.map(a => a.deviceName || a.name))"))
    # 刷新后依然保留（已入库 IndexedDB）
    page2.reload()
    page2.wait_for_function("state.alarms.length > 0", timeout=15000)
    check("刷新后报警历史仍保留", page2.evaluate("state.alarms.length") > 0)
    # 报警页按当前设备过滤（设备中心设计）：同步后本端可能自动选中了别的设备，
    # 先切回常驻设备再断言历史列表
    page2.click('[data-tab="devices"]')
    page2.locator('.device-row', has_text="常驻设备").first.locator('.dev-name').click()
    page2.wait_for_timeout(300)
    open_alarm_page(page2, "history")
    check("报警页可见历史记录", page2.locator('.alarm-item').count() >= 1)
    ctx2.close()


def t10_edge_cases(browser):
    """边界场景：导入坏文件/取消导入保留原数据、编辑设备改名、清空历史需确认。"""
    print("\n[T10] 边界场景：坏文件导入、取消导入、设备编辑")
    ctx = browser.new_context()
    page = ctx.new_page()
    add_device(page, "边界设备", var_name="温度")
    TMP.mkdir(exist_ok=True)

    def inject_file(content):
        page.evaluate(
            """(content) => {
                const file = new File([content], 'bad.json', {type: 'application/json'});
                const dt = new DataTransfer();
                dt.items.add(file);
                const input = document.getElementById('import-file');
                input.files = dt.files;
                input.dispatchEvent(new Event('change', {bubbles: true}));
            }""", content)

    page.click('[data-tab="settings"]')
    page.click('[data-open="sub-backup"]')
    dlg = setup_dialogs(page, mode="dismiss")  # 一律取消，验证原数据保留
    # 1) 非法 JSON
    inject_file("这不是JSON{{{")
    page.wait_for_timeout(500)
    check("坏 JSON 被拦截且不弹覆盖确认", "文件格式不正确" in page.locator('#toast').inner_text()
          and not dlg["messages"], str(dlg["messages"]))
    # 2) 合法 JSON 但不是备份文件
    inject_file(json.dumps({"hello": "world"}))
    page.wait_for_timeout(500)
    check("非备份格式被拦截", "不是有效的备份文件" in page.locator('#toast').inner_text())
    # 3) 有效备份但用户取消确认 → 原数据保留
    good = {"app": "plc-monitor", "devices": [{"id": "x1", "name": "导入源设备", "ip": "10.0.0.5",
            "rack": 0, "slot": 1, "port": 102, "variables": []}],
            "alarms": [], "currentDeviceId": "x1", "settings": {}, "lastSnapshot": {}}
    inject_file(json.dumps(good, ensure_ascii=False))
    page.wait_for_timeout(500)
    check("有效备份弹出覆盖确认", dlg["messages"] and "覆盖" in dlg["messages"][-1])
    dlg["mode"] = "accept"  # 先改回避免后续误判，但 confirm 已 dismiss
    page.click('#sub-backup .back-btn')
    page.wait_for_timeout(300)
    page.click('[data-tab="devices"]')
    page.wait_for_selector('.device-row')
    check("取消导入后原设备保留", page.locator('.device-row', has_text="边界设备").count() >= 1)
    check("取消导入未写入导入源设备", page.locator('.device-row', has_text="导入源设备").count() == 0)
    # 4) 编辑设备改名（修改路径）
    dlg2 = setup_dialogs(page, mode="accept")
    page.click('.device-row .dev-edit')
    page.fill('#f-name', '改名后设备')
    page.click('#editor-save')
    page.wait_for_timeout(400)
    check("编辑后设备名已更新", "改名后设备" in page.locator('.device-row').first.inner_text())
    # 5) 刷新后改名持久化
    page.reload()
    page.wait_for_selector('#status-text')
    page.click('[data-tab="settings"]')
    page.click('[data-tab="devices"]')
    page.wait_for_selector('.device-row')
    check("改名刷新后仍保留", "改名后设备" in page.locator('.device-row').first.inner_text())
    # 6) 清空报警历史：取消 → 保留（无报警时按钮隐藏，先注入一条历史）
    page.evaluate("""() => {
        const rec = {id: 'e2e-a1', deviceId: state.currentDeviceId, deviceName: '改名后设备',
                     name: '温度越限', triggeredAt: Date.now() - 60000, restoredAt: Date.now()};
        state.alarms.unshift(rec);
        dbPut('alarms', rec);
        renderAlarms();
    }""")
    page.click('[data-tab="alarms"]')
    page.click('#alarm-seg [data-tab="history"]')
    page.wait_for_selector('#clear-history-wrap:not([hidden])')
    dlg3 = setup_dialogs(page, mode="dismiss")
    page.click('#btn-clear-history')
    page.wait_for_timeout(400)
    check("清空历史弹出确认", dlg3["messages"] and "清空" in dlg3["messages"][-1], str(dlg3["messages"]))
    # 桥接侧 7×24 监控的报警会持续广播进来，alarms.length 是动态值；
    # 断言改为：注入的记录仍在（取消清空 → 原数据保留）
    check("取消清空后历史保留", page.evaluate("state.alarms.some(a => a.id === 'e2e-a1')"))
    # 确认清空 → 注入的记录被删除
    dlg3["mode"] = "accept"
    page.click('#btn-clear-history')
    page.wait_for_timeout(500)
    check("确认清空后记录被删除", page.evaluate("!state.alarms.some(a => a.id === 'e2e-a1')"))
    ctx.close()


# ---------- 主流程 ----------
def t11_bridge_password(browser):
    """桥接访问口令：拒连提示 → 错误口令 → 正确口令在线 → 刷新持久化。"""
    print("\n[T11] 桥接访问口令全流程（独立桥接进程 8094，口令 e2e-pass）")
    b4 = Bridge(8094, extra_args=["--password", "e2e-pass"])
    b4.start()
    try:
        ctx = browser.new_context()
        page = ctx.new_page()
        base = "http://127.0.0.1:8094"
        # 1) 未填口令：无法在线，状态卡提示需填写口令
        page.goto(base)
        page.wait_for_selector('#status-text')
        page.wait_for_function(
            "() => document.getElementById('status-sub').textContent.includes('口令保护')",
            timeout=15000)
        check("未填口令时状态卡提示桥接已启用口令保护", True)
        check("未填口令时无法在线", page.locator('#status-text').inner_text() != '在线')
        # 2) 添加设备（设备本地保存不受口令影响，口令通过后自动上报）
        add_device(page, "口令设备", var_name="温度", url=base)
        # 3) 错误口令：状态卡提示口令不正确
        page.click('[data-tab="settings"]')
        page.fill('#bridge-token-input', 'wrong-pass')
        page.click('#btn-save-token')
        page.wait_for_function(
            "() => document.getElementById('status-sub').textContent.includes('口令不正确')",
            timeout=15000)
        check("错误口令时状态卡提示口令不正确", True)
        # 4) 正确口令：恢复在线并收到实时数据
        page.fill('#bridge-token-input', 'e2e-pass')
        page.click('#btn-save-token')
        page.wait_for_function("document.getElementById('status-text').textContent === '在线'", timeout=15000)
        check("正确口令后恢复在线", True)
        page.wait_for_function("Object.keys(state.snapshot).length > 0", timeout=15000)
        check("口令通过后收到实时数据", True)
        # 5) 刷新：口令持久化（IndexedDB），自动恢复在线
        page.reload()
        page.wait_for_selector('#status-text')
        page.wait_for_function("document.getElementById('status-text').textContent === '在线'", timeout=15000)
        check("刷新后口令保留并自动恢复在线", True)
        check("口令状态已持久化", page.evaluate("state.bridgeToken") == 'e2e-pass',
              str(page.evaluate("state.bridgeToken")))
        ctx.close()
    finally:
        b4.stop()


def t12_status_breakdown(browser):
    """v1.1-④ 在线状态细分：WS 在线但 PLC 读取失败 → 「PLC 异常」；数据恢复 → 自动回「在线」。"""
    print("\n[T12] 状态细分：PLC 异常显示与自动恢复（独立桥接进程 8092）")
    ctx = browser.new_context()
    page = ctx.new_page()
    add_device(page, "异常设备", var_name="温度")
    page.wait_for_function("document.getElementById('status-text').textContent === '在线'", timeout=15000)
    # 拉长轮询间隔到 60s 制造"无数据窗口"，让注入的异常态稳定。
    # （同步时代 unregister 会作为删除广播到所有端并立墓碑，不能再用于"只停监控"）
    page.evaluate("""() => {
        const dev = state.devices.find(d => d.id === state.currentDeviceId);
        dev.pollInterval = 60;
        sendDeviceConfig(dev);
    }""")
    page.wait_for_timeout(3000)   # 等在途的最后一个周期数据落地，下一周期按 60s 排程
    # 注入桥接 error 广播的最终效果（与真实消息走同一 state.deviceError 通道）
    page.evaluate("""() => {
        const dev = state.devices.find(d => d.id === state.currentDeviceId);
        state.deviceError[dev.id] = 'PLC 读取失败：连接超时';
        renderStatus();
    }""")
    page.wait_for_function("document.getElementById('status-text').textContent === 'PLC 异常'", timeout=5000)
    check("PLC 读取失败时状态卡显示'PLC 异常'", True)
    check("异常提示含检查/到场建议", "检查 PLC" in page.locator('#status-sub').inner_text(),
          page.locator('#status-sub').inner_text())
    check("PLC 异常圆点为警示色(warn)", 'warn' in page.locator('#status-dot').get_attribute('class'))
    check("状态卡左侧语义条随状态变色", 'state-warn' in page.locator('#status-card').get_attribute('class'))
    # 数据恢复到达（真实 onData 入口）→ 自动回到在线
    page.evaluate("""() => {
        const dev = state.devices.find(d => d.id === state.currentDeviceId);
        onData({type: 'data', deviceId: dev.id, ts: Date.now(), values: {温度: 36.5}});
    }""")
    page.wait_for_function("document.getElementById('status-text').textContent === '在线'", timeout=5000)
    check("数据恢复后状态卡自动回到在线", True)
    ctx.close()


def t13_backup_reminder(browser):
    """v1.1-③ 备份提醒：有设备未导出 → 角标；导出 → 消失；超 30 天 → 重现。"""
    print("\n[T13] 备份提醒角标（独立桥接进程 8092）")
    ctx = browser.new_context()
    page = ctx.new_page()
    page.goto(URL)
    page.wait_for_selector('#status-text')
    page.wait_for_timeout(400)
    check("无设备时不显示备份角标", page.locator('#backup-badge').is_hidden())
    # 添加设备后仍未导出 → 提醒
    # （rail 独立入口后，add_device 从总览直接进设备管理、返回仍落在总览；
    #   角标挂在设置入口上，先切到设置标签再断言可见性）
    add_device(page, "备份提醒设备", var_name="温度")
    page.click('[data-tab="settings"]')
    page.wait_for_selector('#backup-badge:not([hidden])', timeout=5000)
    check("有设备且从未导出时显示提醒角标", True)
    page.click('[data-tab="settings"]')
    page.click('[data-open="sub-backup"]')
    page.wait_for_selector('#backup-due-hint:not([hidden])', timeout=5000)
    check("备份子页显示超期提示", True)
    # 导出 → 角标与提示消失
    with page.expect_download() as dl:
        page.click('#btn-export')
    dl.value.save_as(str(TMP / "t13_export.json"))
    page.wait_for_selector('#backup-badge', state='hidden', timeout=5000)
    check("导出后角标消失", True)
    page.wait_for_selector('#backup-due-hint', state='hidden', timeout=5000)
    check("导出后超期提示消失", True)
    # 模拟距上次导出 31 天 → 重现
    # （reload 后 App 停在总览标签，角标在设置视图内需先切过去才可断言可见性）
    page.evaluate("() => localStorage.setItem('lastExportAtTs', String(Date.now() - 31 * 86400000))")
    page.reload()
    page.wait_for_selector('#status-text')
    page.click('[data-tab="settings"]')
    page.wait_for_selector('#backup-badge:not([hidden])', timeout=8000)
    check("距上次导出超 31 天角标重现", True)
    ctx.close()


def t14_ipad_and_phone_viewports(browser):
    """T14 视口适配：iPad 横屏（宽屏断点）与手机竖屏下窄轨都贴屏幕最左。"""
    print("\n[T14] 视口适配：iPad 横屏 + 手机竖屏")
    # iPad 横屏 1180×820（宽屏断点 ≥760px：rail 贴最左，内容区居中限宽）
    ctx = browser.new_context(viewport={"width": 1180, "height": 820})
    page = ctx.new_page()
    page.goto(URL)
    page.wait_for_selector('#status-text')
    rail_x = page.locator('.siderail').bounding_box()['x']
    check("iPad 横屏：窄轨贴屏幕最左", rail_x == 0, f"rail x={rail_x}")
    body_w = page.evaluate("document.body.scrollWidth")
    check("iPad 横屏：无水平溢出", body_w <= 1180, f"scrollWidth={body_w}")
    # 品牌区：Logo + 加粗中心名称（位于总览正上方，rail 加宽容纳）
    rail_w = page.locator('.siderail').bounding_box()['width']
    check("iPad 横屏：rail 加宽至 140px", int(rail_w) == 140, f"w={rail_w}")
    title = page.locator('.rail-brand .rail-title')
    check("iPad 横屏：品牌标题可见且加粗(font-weight 700)",
          title.is_visible() and title.evaluate("el => getComputedStyle(el).fontWeight") == '700')
    check("iPad 横屏：品牌标题文字正确",
          title.inner_text().replace("\n", "") == "厂区设备全流程数据反馈中心")
    logo_ok = page.evaluate("() => { const i = document.querySelector('.rail-logo'); return i.complete && i.naturalWidth > 0; }")
    check("iPad 横屏：Logo 图片加载成功", logo_ok)
    # 设置按钮位置稳定性：切换导航不得跳动（iOS dvh 跳动回归）
    y1 = page.locator('.siderail .rail-sink').bounding_box()['y']
    page.click('[data-tab="data"]'); page.wait_for_timeout(300)
    y2 = page.locator('.siderail .rail-sink').bounding_box()['y']
    page.click('[data-tab="overview"]'); page.wait_for_timeout(300)
    y3 = page.locator('.siderail .rail-sink').bounding_box()['y']
    check("iPad 横屏：切换导航时设置按钮位置稳定", y1 == y2 == y3, f"y={y1},{y2},{y3}")
    sink = page.locator('.siderail .rail-sink').bounding_box()
    check("iPad 横屏：设置按钮钉在屏幕最下方", sink['y'] + sink['height'] >= 820 - 12,
          f"按钮底缘={sink['y'] + sink['height']}, 视口=820")
    line = page.evaluate("""() => { const s = getComputedStyle(document.querySelector('#shell'), '::before');
        return { pos: s.position, top: s.top, bottom: s.bottom, width: s.width }; }""")
    check("iPad 横屏：rail 竖线直达屏幕最底端(fixed 上下贴边)",
          line['pos'] == 'fixed' and line['top'] == '0px' and line['bottom'] == '0px', str(line))
    # 滚动右侧内容时左侧导航纹丝不动（guide 页内容较长，可产生滚动）
    page.click('[data-tab="guide"]')
    page.evaluate("window.scrollTo(0, 600)")
    page.wait_for_timeout(200)
    rail_y = page.locator('.siderail').bounding_box()['y']
    check("iPad 横屏：滚动内容时导航纹丝不动", abs(rail_y) <= 1,
          f"rail y={rail_y}（≤1px 亚像素容差）")
    page.evaluate("window.scrollTo(0, 0)")
    ctx.close()
    # 手机竖屏 390×844（窄屏断点：shell 限宽 704px 居中，手机宽 < 704 → 容器即屏宽）
    ctx = browser.new_context(viewport={"width": 390, "height": 844})
    page = ctx.new_page()
    page.goto(URL)
    page.wait_for_selector('#status-text')
    rail_x = page.locator('.siderail').bounding_box()['x']
    check("手机竖屏：窄轨贴屏幕最左", rail_x == 0, f"rail x={rail_x}")
    check("手机竖屏：无水平溢出", page.evaluate("document.body.scrollWidth") <= 390)
    # 窄屏品牌区：rail 保持 80px 不被标题挤压，仅显示 Logo
    rail_w = page.locator('.siderail').bounding_box()['width']
    check("手机竖屏：rail 保持 80px", int(rail_w) == 80, f"w={rail_w}")
    check("手机竖屏：标题隐藏、仅显 Logo",
          not page.locator('.rail-brand .rail-title').is_visible()
          and page.locator('.rail-logo').is_visible())
    ctx.close()
    # 桌面 1440×900（≥1200 断点：内容区加宽 + 总览仪表盘两栏）
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    page.goto(URL)
    page.wait_for_selector('#status-text')
    app_w = page.locator('#app').bounding_box()['width']
    check("桌面宽屏：内容区加宽至 1100px", int(app_w) == 1100, f"w={app_w}")
    keys_box = page.locator('#key-cards').bounding_box()
    sum_box = page.locator('#alarm-summary').bounding_box()
    check("桌面宽屏：报警摘要位于关键指标右侧（仪表盘两栏）",
          sum_box['x'] > keys_box['x'] + keys_box['width'], f"keys_x={keys_box['x']}, sum_x={sum_box['x']}")
    check("桌面宽屏：无水平溢出", page.evaluate("document.body.scrollWidth") <= 1440)
    ctx.close()


def t15_cross_client_sync(browser):
    """T15 跨端配置实时同步：A 端添加/删除设备，B 端实时出现/消失（桥接中枢广播）。"""
    print("\n[T15] 跨端配置实时同步")
    ctx_a = browser.new_context(viewport={"width": 390, "height": 844})
    ctx_b = browser.new_context(viewport={"width": 1180, "height": 820})
    pa, pb = ctx_a.new_page(), ctx_b.new_page()
    pa.goto(URL)
    pa.wait_for_selector('#status-text')
    pb.goto(URL)
    pb.wait_for_selector('#status-text')
    # A 端添加设备 → 桥接广播 → B 端实时出现
    add_device(pa, "同步测试设备", var_name="温度")
    pb.click('[data-tab="devices"]')
    pb.wait_for_selector('text=同步测试设备', timeout=8000)
    check("A 添加设备 → B 实时出现", True)
    # A 端删除该设备（编辑器 → 删除 → 确认）→ B 端实时消失
    dlg = setup_dialogs(pa, mode="accept")
    pa.locator('.device-row', has_text="同步测试设备").locator('.dev-edit').click()
    pa.click('#editor-delete')
    pa.wait_for_timeout(600)
    pb.wait_for_selector('text=同步测试设备', state='detached', timeout=8000)
    check("A 删除设备 → B 实时消失", True)
    ctx_a.close()
    ctx_b.close()


def t16_remote_guide(browser):
    print("\n[T16] 远程访问指引（Tailscale）")
    ctx = browser.new_context()
    page = ctx.new_page()
    page.goto(URL)
    page.wait_for_selector('#status-text')
    page.click('[data-tab="guide"]')
    body = page.locator('#view-guide').inner_text()
    check("指引页含远程访问步骤卡（第 5 步 Tailscale）",
          "Tailscale" in body and "远程访问" in body)
    check("指引页含 serve 命令示例", "tailscale serve --bg 8080" in body)
    check("指引页常见问题含远程排查", "远程打不开" in body)
    # 设置页桥接地址提示支持远程写法
    page.click('[data-tab="settings"]')
    hint = page.locator('#view-settings .bridge-card .field-hint').first.inner_text()
    check("设置页地址提示含 wss/Tailscale 写法", "tailnet" in hint and "wss://" in hint)
    ctx.close()


def t17_kb_ui(browser):
    """[T17] 对策库三态：只读（未设口令）→ 只读+可解锁（设口令）→ 解锁后编辑生效。"""
    print("\n[T17] 智能体对策库：只读 / 解锁 / 编辑")
    # —— 第一段：未配置编辑口令的桥接（端口 8096）→ 完全只读 ——
    b1 = Bridge(8096)
    b1.start()
    try:
        ctx = browser.new_context()
        page = ctx.new_page()
        page.goto(f"http://127.0.0.1:8096/")
        page.wait_for_selector('#status-text')
        page.click('[data-tab="agent"]')
        page.wait_for_selector('#kb-list .kb-item')
        cards = page.locator('#kb-list .kb-item').count()
        check("对策库初始模板渲染（5 条卡片）", cards == 5, f"cards={cards}")
        check("锁条显示只读（未配置口令）", "只读" in page.locator('#kb-lock-state').inner_text())
        check("解锁按钮隐藏（未配置口令）", not page.locator('#kb-unlock-btn').is_visible())
        check("新增按钮禁用", page.locator('#kb-add-btn').is_disabled())
        check("卡片编辑按钮全部禁用", all(page.locator('.kb-edit-one').nth(i).is_disabled()
                                          for i in range(page.locator('.kb-edit-one').count())))
        ctx.close()
    finally:
        b1.stop()
    # —— 第二段：配置编辑口令的桥接（端口 8097）→ 解锁 → 编辑 ——
    b2 = Bridge(8097, extra_args=["--kb-password", "e2e-kb-123"])
    b2.start()
    try:
        ctx = browser.new_context()
        page = ctx.new_page()
        page.goto(f"http://127.0.0.1:8097/")
        page.wait_for_selector('#status-text')
        page.click('[data-tab="agent"]')
        page.wait_for_selector('#kb-list .kb-item')
        check("锁条显示可解锁", "只读" in page.locator('#kb-lock-state').inner_text())
        check("解锁按钮可见", page.locator('#kb-unlock-btn').is_visible())
        # 错口令 → 提示错误
        page.click('#kb-unlock-btn')
        page.fill('#kb-unlock-pwd', 'wrong-pass')
        page.click('#kb-unlock-submit')
        page.wait_for_selector('#kb-unlock-hint:has-text("不正确")', timeout=5000)
        check("错口令提示不正确", "不正确" in page.locator('#kb-unlock-hint').inner_text())
        check("错误后仍为只读", page.locator('#kb-add-btn').is_disabled())
        # 正确口令 → 解锁（编辑按钮可用、倒计时显示）
        page.fill('#kb-unlock-pwd', 'e2e-kb-123')
        page.click('#kb-unlock-submit')
        page.wait_for_selector('#kb-lock-state.unlocked', timeout=5000)
        check("解锁后状态条变为已解锁", "已解锁" in page.locator('#kb-lock-state').inner_text())
        check("解锁后显示剩余时间", page.locator('#kb-lock-timer').is_visible())
        check("新增按钮启用", not page.locator('#kb-add-btn').is_disabled())
        check("卡片编辑按钮启用", not page.locator('.kb-edit-one').first.is_disabled())
        # 编辑一条对策 → 保存 → 列表即时更新
        page.locator('.kb-edit-one').first.click()
        page.wait_for_selector('#kb-edit-sheet:not([hidden])')
        page.fill('#kb-f-title', '改后标题验证')
        page.fill('#kb-f-steps', '1. 新步骤一\n2. 新步骤二')
        page.click('#kb-edit-submit')
        page.wait_for_selector('#kb-list:has-text("改后标题验证")', timeout=5000)
        body = page.locator('#kb-list').inner_text()
        check("编辑保存后卡片即时更新", "改后标题验证" in body and "新步骤一" in body)
        # WS 广播回推：刷新页面后仍为新值（桥接持久化）
        page.reload()
        page.wait_for_selector('#status-text')
        page.click('[data-tab="agent"]')
        page.wait_for_selector('#kb-list .kb-item')
        check("刷新后编辑已持久化", "改后标题验证" in page.locator('#kb-list').inner_text())
        ctx.close()
    finally:
        b2.stop()


def t18_agent_alarms(browser):
    """[T18] 智能体活跃报警：demo 阈值方波 → 卡片出现（徽标/名称/数值/关联对策）→ 恢复消失。"""
    print("\n[T18] 智能体活跃报警（阈值越限 demo）")
    b = Bridge(8098)
    b.start()
    try:
        ctx = browser.new_context(viewport={"width": 1280, "height": 900})
        page = ctx.new_page()
        page.goto(f"http://127.0.0.1:8098/")
        page.wait_for_selector('#status-text')
        # 添加演示设备：变量“炉温” Real ★关键 + 上限 80 + 关联第一条模板对策
        page.click('[data-tab="devices"]')
        page.click('#btn-add-device')
        page.fill('#f-name', '演示机')
        page.fill('#f-ip', '192.168.0.1')
        item = page.locator('.var-editor-item').first
        item.locator('.ve-name').fill('炉温')
        item.locator('.ve-type').select_option('Real')
        item.locator('.ve-db').fill('1')
        item.locator('.ve-off').fill('0')
        item.locator('.ve-unit').fill('℃')
        item.locator('.ve-key').check()
        page.wait_for_selector('.ve-ext:not([hidden])')   # 勾 ★关键 后扩展行展开
        item.locator('.ve-limit-hi').fill('80')
        item.locator('.ve-kb').select_option(index=1)     # 关联第一条对策模板
        page.click('#editor-save')
        page.wait_for_timeout(600)
        # 切到智能体面板，等 demo 方波越限（16 秒周期：9 秒越限 + 7 秒正常）
        page.click('[data-tab="agent"]')
        page.wait_for_selector('.agent-alarm-card', timeout=35000)
        card = page.locator('.agent-alarm-card').first.inner_text()
        check("越限后活跃报警卡片出现", True)
        check("卡片含超上限徽标", "超上限" in card)
        check("卡片含设备与变量名", "演示机" in card and "炉温" in card)
        check("卡片显示当前值（数字）", any(ch.isdigit() for ch in card))
        check("卡片展示关联对策步骤", "处置步骤" in card and "1." in card)
        # 等方波回到限内 → 恢复 → 回到安静态
        page.wait_for_selector('#agent-alarms .agent-quiet', timeout=35000)
        check("恢复后回到安静态（活跃报警清空）", True)
        ctx.close()
    finally:
        b.stop()


def main():
    bridge = Bridge(PORT)
    bridge.start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            t1_empty_states(browser)
            t2_validation(browser)
            t3_persistence_and_delete_confirm(browser)
            t4_device_switch(browser)
            t5_live_data_and_alarm(browser, bridge)
            t6_offline_reconnect(browser, bridge)
            t7_backup_roundtrip(browser)
            t8_sw_offline_shell(browser)
            t9_offline_alarm_sync(browser)
            t10_edge_cases(browser)
            t11_bridge_password(browser)
            t12_status_breakdown(browser)
            t13_backup_reminder(browser)
            t14_ipad_and_phone_viewports(browser)
            t15_cross_client_sync(browser)
            t16_remote_guide(browser)
            t17_kb_ui(browser)
            t18_agent_alarms(browser)
            t19_ack_mute(browser)
            t20_tts_settings(browser)
            t21_agent_search(browser)
            t22_ai_assistant(browser)
            t23_ai_trace(browser)
            t24_twin_3d(browser, bridge)
            browser.close()
    finally:
        bridge.stop()

    print(f"\n结果：通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        for name, detail in FAIL:
            print(f"  ✗ {name} {detail}")
        sys.exit(1)
    print("E2E TESTS PASSED")


def t19_ack_mute(browser):
    """[T19] 智能体报警确认/静音：确认、单条静音、全局静音、跨端同步与桥接快照。"""
    print("\n[T19] 智能体报警确认/静音（demo 阈值越限）")
    b = Bridge(8099)
    b.start()
    try:
        ctx_a = browser.new_context(viewport={"width": 1280, "height": 900})
        page_a = ctx_a.new_page()
        page_a.goto("http://127.0.0.1:8099/")
        page_a.wait_for_selector('#status-text')
        # 演示设备：★关键 + 上限 80（demo 16 秒方波，9 秒越限）
        page_a.click('[data-tab="devices"]')
        page_a.click('#btn-add-device')
        page_a.fill('#f-name', '静音演示机')
        page_a.fill('#f-ip', '192.168.0.1')
        item = page_a.locator('.var-editor-item').first
        item.locator('.ve-name').fill('炉温')
        item.locator('.ve-type').select_option('Real')
        item.locator('.ve-db').fill('1')
        item.locator('.ve-off').fill('0')
        item.locator('.ve-key').check()
        page_a.wait_for_selector('.ve-ext:not([hidden])')
        item.locator('.ve-limit-hi').fill('80')
        page_a.click('#editor-save')
        page_a.wait_for_timeout(600)
        page_a.click('[data-tab="agent"]')

        def click_in_window(selector):
            """报警方波每 16 秒有 9 秒活跃窗口：卡片的按钮可能在点击前恢复消失，重试下一轮。"""
            end = time.time() + 75
            while time.time() < end:
                try:
                    page_a.wait_for_selector('.agent-alarm-card', timeout=4000)
                    page_a.locator(selector).first.click(timeout=2500)
                    return True
                except Exception:
                    continue
            return False

        check("活跃报警卡片可点击确认", click_in_window('.agent-alarm-card [data-aa="ack"]'))
        page_a.wait_for_selector('.agent-alarm-card [data-aa="unack"]', timeout=5000)
        meta = page_a.locator('.agent-alarm-card .aa-meta').first.inner_text()
        check("确认后卡片标记已确认", "已确认" in meta)
        check("活跃报警卡片可点击静音30分钟", click_in_window('.agent-alarm-card [data-aa="mute"][data-min="30"]'))
        page_a.wait_for_selector('.agent-alarm-card [data-aa="unmute"]', timeout=5000)
        meta = page_a.locator('.agent-alarm-card .aa-meta').first.inner_text()
        check("静音后卡片标记静音中", "静音中" in meta)

        # 桥接快照：确认人/静音到期时间已落盘（权威源，不受 UI 刷新影响）
        state = json.loads(urllib.request.urlopen("http://127.0.0.1:8099/api/alarms/state", timeout=3).read())
        patches = state.get("patches", [])
        check("桥接状态快照含确认人与静音到期时间",
              bool(patches) and patches[0].get("ackBy") == "值班"
              and patches[0].get("mutedUntil", 0) > time.time() * 1000)

        # 全局静音 + 跨端同步
        page_a.click('[data-aa="mute-global"][data-min="60"]')
        page_a.wait_for_selector('.aa-global-bar', timeout=5000)
        check("全局静音条出现", "全局静音中" in page_a.locator('.aa-global-bar').inner_text())
        ctx_b = browser.new_context()
        page_b = ctx_b.new_page()
        page_b.goto("http://127.0.0.1:8099/")
        page_b.wait_for_selector('#status-text')
        page_b.click('[data-tab="agent"]')
        page_b.wait_for_selector('.aa-global-bar', timeout=5000)
        check("另一客户端同步全局静音", "全局静音中" in page_b.locator('.aa-global-bar').inner_text())
        page_a.click('[data-aa="global-cancel"]')
        page_b.wait_for_selector('.aa-global-bar', state='detached', timeout=5000)
        check("解除后另一客户端同步取消", page_b.locator('.aa-global-bar').count() == 0)

        # 报警页标记同步可见（进行中或已恢复都带确认标记）
        page_a.click('[data-tab="alarms"]')
        page_a.wait_for_timeout(400)
        body = page_a.locator('#alarm-current').inner_text() + page_a.locator('#alarm-history').inner_text()
        check("报警页显示已确认标记", "已确认" in body)
        ctx_b.close()
        ctx_a.close()
    finally:
        b.stop()



def t20_tts_settings(browser):
    """[T20] 语音播报设置：开关/范围/音量/测试播报/静默历史/跨端同步。
    桥接以 --tts-driver noop 启动：整条链路真实运行但不发声。"""
    print("\n[T20] 语音播报设置（noop 静默驱动）")
    b = Bridge(8094, extra_args=["--tts-driver", "noop"])
    b.start()
    try:
        ctx_a = browser.new_context(viewport={"width": 1280, "height": 900})
        page_a = ctx_a.new_page()
        page_a.goto(f"http://127.0.0.1:8094/")
        page_a.click('[data-tab="agent"]')
        page_a.wait_for_function("document.getElementById('tts-enabled') && !document.getElementById('tts-enabled').disabled")
        check("TTS 设置卡片显示引擎状态", "静默模式" in page_a.locator('#tts-status-text').inner_text())
        check("TTS 默认关闭时详情隐藏", not page_a.locator('#tts-detail').is_visible())

        # 开启 → 详情展开 + 桥接配置落盘
        page_a.locator('#tts-enabled').check()
        page_a.wait_for_selector('#tts-detail:visible', timeout=5000)
        state = json.loads(urllib.request.urlopen("http://127.0.0.1:8094/api/tts", timeout=3).read())
        check("TTS 开启后桥接配置 enabled=true", state["config"]["enabled"] is True)

        # 范围切到「仅关键指标」→ 桥接快照同步
        page_a.click('#tts-scope [data-scope="key"]')
        page_a.wait_for_function("document.querySelector('#tts-scope [data-scope=key]').classList.contains('active')")
        state = json.loads(urllib.request.urlopen("http://127.0.0.1:8094/api/tts", timeout=3).read())
        check("TTS 播报范围已保存到桥接", state["config"]["scope"] == "key")

        # 音量滑块 → 桥接快照
        page_a.locator('#tts-volume').fill('45')
        page_a.locator('#tts-volume').dispatch_event('change')
        page_a.wait_for_timeout(400)
        state = json.loads(urllib.request.urlopen("http://127.0.0.1:8094/api/tts", timeout=3).read())
        check("TTS 音量已保存到桥接", state["config"]["volume"] == 45)

        # 测试播报 → 最近记录出现（静默模式只记录不发声）
        page_a.click('#tts-test-btn')
        page_a.wait_for_function(
            "document.querySelectorAll('#tts-history .tts-hist-row').length > 0 && "
            "document.getElementById('tts-history').innerText.includes('语音播报测试')", timeout=6000)
        check("TTS 测试播报写入最近记录", "语音播报测试" in page_a.locator('#tts-history').inner_text())

        # 跨端同步：另一客户端连上即拿到相同配置与历史
        ctx_b = browser.new_context()
        page_b = ctx_b.new_page()
        page_b.goto("http://127.0.0.1:8094/")
        page_b.click('[data-tab="agent"]')
        page_b.wait_for_selector('#tts-detail:visible', timeout=5000)
        check("TTS 另一客户端同步开启状态", page_b.locator('#tts-enabled').is_checked())
        check("TTS 另一客户端同步播报范围",
              "active" in page_b.locator('#tts-scope [data-scope="key"]').get_attribute('class'))
        check("TTS 另一客户端同步最近记录", "语音播报测试" in page_b.locator('#tts-history').inner_text())

        # 关闭 → 两端详情都收起
        page_a.locator('#tts-enabled').uncheck()
        page_b.wait_for_selector('#tts-detail', state='hidden', timeout=5000)
        check("TTS 关闭后另一客户端同步收起", not page_b.locator('#tts-detail').is_visible())
        ctx_b.close()
        ctx_a.close()
    finally:
        b.stop()



def t21_agent_search(browser):
    """[T21] 智能体本地搜索 + 快捷指令：四类结果、空态、跳转、今日报警/产量/状态/AI 占位。"""
    print("\n[T21] 智能体本地搜索与快捷指令（纯前端，零外网）")
    b = Bridge(8095)
    b.start()
    try:
        ctx = browser.new_context(viewport={"width": 1280, "height": 900})
        page = ctx.new_page()
        page.goto("http://127.0.0.1:8095/")
        page.wait_for_selector('#status-text')
        # 建设备：关键变量"炉温"（demo 方波越限报警）+ 产量变量"产量计数"
        page.click('[data-tab="devices"]')
        page.click('#btn-add-device')
        page.fill('#f-name', '搜索演示机')
        page.fill('#f-ip', '192.168.0.1')
        row = page.locator('.var-editor-item').first
        row.locator('.ve-name').fill('炉温')
        row.locator('.ve-type').select_option('Real')
        row.locator('.ve-key').check()
        page.wait_for_selector('.ve-ext:not([hidden])')
        row.locator('.ve-limit-hi').fill('80')
        page.click('#btn-editor-add-var')
        row2 = page.locator('.var-editor-item').nth(1)
        row2.locator('.ve-name').fill('产量计数')
        row2.locator('.ve-type').select_option('Int')
        page.click('#editor-save')
        page.wait_for_timeout(600)

        page.click('[data-tab="agent"]')
        page.wait_for_selector('#agent-search')

        # --- 本地搜索：四类结果 ---
        page.fill('#agent-search', '炉温')
        page.wait_for_selector('#agent-search-result:not([hidden])')
        check("T21 搜索变量命中结果", "炉温" in page.locator('#agent-search-result').inner_text())
        page.fill('#agent-search', '急停')
        page.wait_for_timeout(300)
        check("T21 搜索对策库命中(桥接初始模板)", "急停" in page.locator('#agent-search-result').inner_text())
        page.fill('#agent-search', '搜索演示机')
        page.wait_for_timeout(300)
        check("T21 搜索设备命中", "搜索演示机" in page.locator('#agent-search-result').inner_text())
        page.fill('#agent-search', 'zzz不存在的词zzz')
        page.wait_for_timeout(300)
        check("T21 无匹配显示空态", "没有找到" in page.locator('#agent-search-result').inner_text())
        check("T21 清除按钮在有输入时显示", page.locator('#agent-search-clear').is_visible())
        page.click('#agent-search-clear')
        page.wait_for_timeout(200)
        check("T21 清除后搜索结果收起", page.locator('#agent-search-result').is_hidden())

        # --- 快捷指令 ---
        page.click('[data-quick="todayOutput"]')
        page.wait_for_selector('#agent-quick-result .aq-card')
        check("T21 今日产量列出计数变量", "产量计数" in page.locator('#agent-quick-result').inner_text())
        page.click('[data-quick="activeAlarms"]')
        page.wait_for_timeout(250)
        check("T21 当前报警状态卡片出现", "当前报警状态" in page.locator('#agent-quick-result').inner_text())
        page.click('[data-quick="todayAlarms"]')
        page.wait_for_timeout(250)
        check("T21 今日报警快捷指令卡片出现", "今日报警" in page.locator('#agent-quick-result').inner_text())
        page.click('[data-quick="aiSearch"]')
        page.wait_for_timeout(250)
        check("T21 AI 入口说明需联网启用", "联网并启用" in page.locator('#agent-quick-result').inner_text())
        check("T21 AI 入口有打开助手按钮", page.locator('#agent-quick-result .aq-action[data-quick-tab="ai"]').count() == 1)
        page.click('.aq-close')
        check("T21 收起快捷结果", page.locator('#agent-quick-result').is_hidden())

        # --- 搜索结果跳转：点设备结果切到总览并切换设备 ---
        page.fill('#agent-search', '搜索演示机')
        page.wait_for_timeout(300)
        dev_row = page.locator('.as-row.sk-device').first
        check("T21 设备结果行可点击", dev_row.count() == 1)
        dev_row.click()
        page.wait_for_timeout(300)
        check("T21 搜索结果跳转到总览", "active" in page.locator('#view-overview').get_attribute('class'))

        ctx.close()
    finally:
        b.stop()


def t22_ai_assistant(browser):
    """[T22] AI 兜底问答：未启用诚实提示 + mock SSE 成功回答/免责声明 + 失败降级。"""
    print("\n[T22] AI 兜底问答（本地 mock LLM，不联网不消耗额度）")
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    def mock_llm(port, fail=False):
        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                self.rfile.read(n)
                if fail:
                    self.send_response(500); self.end_headers()
                    self.wfile.write(b'{"error":"mock"}'); return
                raw = ("data: " + json.dumps({"choices": [{"delta": {"content": "先看现场安全，再查指示灯。"}}]}) + "\n\n"
                       + "data: [DONE]\n\n").encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers(); self.wfile.write(raw)
            def log_message(self, *a): pass
        srv = ThreadingHTTPServer(("127.0.0.1", port), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv

    # --- 场景一：AI 未启用（默认）→ 状态提示 + 发送禁用 ---
    b1 = Bridge(8096, llm_config={"enabled": False, "endpoint": "http://127.0.0.1:8199",
                                  "origin": "https://x", "publishableKey": "wbpk_test"})
    b1.start()
    try:
        ctx = browser.new_context()
        page = ctx.new_page()
        page.goto("http://127.0.0.1:8096/")
        page.wait_for_selector('#status-text')
        page.click('[data-tab="agent"]')
        page.click('[data-quick="aiSearch"]')
        page.wait_for_selector('.aq-action[data-quick-tab="ai"]')
        page.click('.aq-action[data-quick-tab="ai"]')
        page.wait_for_selector('#ai-sheet:not([hidden])')
        page.wait_for_selector('#ai-status')
        page.wait_for_timeout(400)
        check("T22 AI 未启用时状态行如实提示", "未启用" in page.locator('#ai-status').inner_text())
        check("T22 AI 未启用时输入框禁用", page.locator('#ai-question').is_disabled())
        check("T22 AI 未启用时发送按钮禁用", page.locator('#ai-send').is_disabled())
        page.click('#ai-sheet-close')
        check("T22 AI 面板可关闭", page.locator('#ai-sheet').is_hidden())
        ctx.close()
    finally:
        b1.stop()

    # --- 场景二：AI 启用 + mock SSE → 成功回答/免责声明 ---
    m1 = mock_llm(8199)
    b2 = Bridge(8097, llm_config={"enabled": True, "endpoint": "http://127.0.0.1:8199",
                                  "origin": "https://zxl-workbench-69134.app.workbuddy.host",
                                  "publishableKey": "wbpk_test"})
    b2.start()
    try:
        ctx = browser.new_context()
        page = ctx.new_page()
        page.goto("http://127.0.0.1:8097/")
        page.wait_for_selector('#status-text')
        page.click('[data-tab="agent"]')
        page.click('[data-quick="aiSearch"]')
        page.click('.aq-action[data-quick-tab="ai"]')
        page.wait_for_selector('#ai-sheet:not([hidden])')
        page.wait_for_function("document.getElementById('ai-status').innerText.includes('已就绪')", timeout=5000)
        check("T22 AI 就绪状态显示", "已就绪" in page.locator('#ai-status').inner_text())
        check("T22 AI 输入框可用", not page.locator('#ai-question').is_disabled())
        page.fill('#ai-question', '炉温报警怎么排查？')
        check("T22 有输入后发送按钮可用", page.locator('#ai-send').is_enabled())
        page.click('#ai-send')
        page.wait_for_function("document.getElementById('ai-thread').innerText.includes('指示灯')", timeout=8000)
        check("T22 AI 回答显示(mock SSE 拼接)", "指示灯" in page.locator('#ai-thread').inner_text())
        check("T22 AI 回答附带免责声明", "仅供参考" in page.locator('#ai-thread').inner_text())
        check("T22 AI 提问后输入框清空", page.locator('#ai-question').input_value() == '')
        ctx.close()
    finally:
        b2.stop()
        m1.shutdown()

    # --- 场景三：AI 服务失败 → 如实降级，不编造答案 ---
    m2 = mock_llm(8200, fail=True)
    b3 = Bridge(8098, llm_config={"enabled": True, "endpoint": "http://127.0.0.1:8200",
                                  "origin": "https://x", "publishableKey": "wbpk_test"})
    b3.start()
    try:
        ctx = browser.new_context()
        page = ctx.new_page()
        page.goto("http://127.0.0.1:8098/")
        page.wait_for_selector('#status-text')
        page.click('[data-tab="agent"]')
        page.click('[data-quick="aiSearch"]')
        page.click('.aq-action[data-quick-tab="ai"]')
        page.wait_for_selector('#ai-sheet:not([hidden])')
        page.wait_for_function("document.getElementById('ai-status').innerText.includes('已就绪')", timeout=5000)
        page.fill('#ai-question', '设备停机怎么办？')
        page.click('#ai-send')
        page.wait_for_selector('.ai-a.ai-error', timeout=8000)
        txt = page.locator('#ai-thread').inner_text()
        check("T22 AI 失败显示错误而非编造答案", "AI 服务返回错误" in txt and "指示灯" not in txt)
        check("T22 AI 失败提示本地功能不受影响", "不受影响" in txt)
        ctx.close()
    finally:
        b3.stop()
        m2.shutdown()


def t23_ai_trace(browser):
    """[T23] AI 思考轨迹（切片七）：分步真实轨迹（安全边界+四步）+ 真流式逐字 + 失败标红如实。"""
    print("\n[T23] AI 思考轨迹（本地 mock 多段 delta，不联网不消耗额度）")
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    def mock_llm(port, fail=False):
        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if fail:
                    self.send_response(500); self.end_headers()
                    self.wfile.write(b'{"error":"mock"}'); return
                chunks = ["data: " + json.dumps({"choices": [{"delta": {"content": "先查"}}]}) + "\n\n",
                          "data: " + json.dumps({"choices": [{"delta": {"content": "急停按钮。"}}]}) + "\n\n",
                          "data: [DONE]\n\n"]
                raw = "".join(chunks).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers(); self.wfile.write(raw)
            def log_message(self, *a): pass
        srv = ThreadingHTTPServer(("127.0.0.1", port), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv

    m1 = mock_llm(8210)
    b1 = Bridge(8099, llm_config={"enabled": True, "endpoint": "http://127.0.0.1:8210",
                                  "origin": "https://zxl-workbench-69134.app.workbuddy.host",
                                  "publishableKey": "wbpk_test"})
    b1.start()
    try:
        ctx = browser.new_context()
        page = ctx.new_page()
        page.goto("http://127.0.0.1:8099/")
        page.wait_for_selector('#status-text')
        page.click('[data-tab="agent"]')
        page.click('[data-quick="aiSearch"]')
        page.click('.aq-action[data-quick-tab="ai"]')
        page.wait_for_function("document.getElementById('ai-status').innerText.includes('已就绪')", timeout=5000)
        page.fill('#ai-question', '炉温报警怎么排查？')
        page.click('#ai-send')
        page.wait_for_selector('#ai-trace:not([hidden])', timeout=8000)
        page.wait_for_function("document.querySelectorAll('#ai-trace .ai-trace-step').length >= 5", timeout=8000)
        trace = page.locator('#ai-trace').inner_text()
        check("T23 轨迹含安全边界节点（不写 PLC）", "安全边界" in trace and "不写 PLC" in trace)
        check("T23 轨迹含四步（上下文/对策/模型/回答）",
              all(x in trace for x in ("收集现场上下文", "检索对策库", "调用模型思考", "生成回答")))
        check("T23 轨迹步骤均为完成态（含对勾）",
              page.locator('#ai-trace .ai-trace-step.done').count() >= 5)
        check("T23 轨迹含真实统计摘要", "条对策" in trace)
        page.wait_for_function("document.getElementById('ai-thread').innerText.includes('急停按钮')", timeout=8000)
        check("T23 真流式回答逐段显示（拼接完成）", "先查急停按钮。" in page.locator('#ai-thread').inner_text())
        check("T23 回答附带免责声明", "仅供参考" in page.locator('#ai-thread').inner_text())
        check("T23 提问后输入框清空", page.locator('#ai-question').input_value() == '')
        ctx.close()
    finally:
        b1.stop()
        m1.shutdown()

    m2 = mock_llm(8211, fail=True)
    b2 = Bridge(8100, llm_config={"enabled": True, "endpoint": "http://127.0.0.1:8211",
                                  "origin": "https://x", "publishableKey": "wbpk_test"})
    b2.start()
    try:
        ctx = browser.new_context()
        page = ctx.new_page()
        page.goto("http://127.0.0.1:8100/")
        page.wait_for_selector('#status-text')
        page.click('[data-tab="agent"]')
        page.click('[data-quick="aiSearch"]')
        page.click('.aq-action[data-quick-tab="ai"]')
        page.wait_for_function("document.getElementById('ai-status').innerText.includes('已就绪')", timeout=5000)
        page.fill('#ai-question', '设备停机怎么办？')
        page.click('#ai-send')
        page.wait_for_selector('.ai-trace-step.error', timeout=8000)
        check("T23 失败轨迹标红在对应步骤", page.locator('.ai-trace-step.error').count() >= 1)
        page.wait_for_selector('.ai-a.ai-error', timeout=8000)
        txt = page.locator('#ai-thread').inner_text()
        check("T23 失败显示错误而非编造答案", "AI 服务返回错误" in txt and "急停" not in txt)
        check("T23 失败提示本地功能不受影响", "不受影响" in txt)
        ctx.close()
    finally:
        b2.stop()
        m2.shutdown()


def t24_twin_3d(browser, bridge):
    """[T24] 数字孪生 S2b：twin 标签、canvas 渲染、无设备/非 cell 设备如实降级。
    使用主 demo bridge；不联网（three 与 GLB 均为本地静态资源）。"""
    print("\n[T24] 数字孪生 3D 链路（本地 GLB + 状态映射）")
    ctx = browser.new_context()
    try:
        page = ctx.new_page()
        page.goto(URL)
        page.wait_for_selector('#status-text')

        # 1) 无设备：切到孪生页应出现"未选择设备"，且不报 3D 崩溃
        page.click('[data-tab="twin"]')
        check("T24 twin 标签可切换", 'active' in page.locator('[data-tab="twin"]').get_attribute('class'))
        check("T24 twin 视图可见", page.locator('#view-twin').is_visible())
        # 设备名应如实显示（无设备=未选择；若前面用例在 bridge data-dir 留下设备则显示其名）
        dev_name = page.locator('#twin-device-name').inner_text()
        check("T24 设备名如实显示", bool(dev_name), dev_name)
        check("T24 canvas 存在", page.locator('#twin-canvas').count() == 1)

        # 2) 注入普通设备（无 kind）：应给出如实提示，不伪造 3D
        page.evaluate("""() => {
          const dev = {id:'plc-1', name:'普通PLC', ip:'192.168.1.9',
                       variables:[{name:'温度',type:'Real',db:1,offset:0}]};
          return new Promise((res,rej)=>{
            const rq=indexedDB.open('plc-monitor',1);
            rq.onsuccess=()=>{const db=rq.result,tx=db.transaction('devices','readwrite');
              tx.objectStore('devices').put(dev); tx.oncomplete=()=>res(); tx.onerror=()=>rej(tx.error);};
            rq.onerror=()=>rej(rq.error);
          });
        }""")
        page.reload()
        page.wait_for_selector('#status-text')
        page.click('[data-tab="twin"]')
        page.wait_for_timeout(300)
        check("T24 非 cell 设备如实提示", "不是工作站" in page.locator('#twin-msg').inner_text())

        # 3) 注入 cell 设备 + 命名空间快照：验证状态面板映射
        page.evaluate("""() => {
          const dev = {id:'cell-1', name:'YL-569工作站', kind:'cell', ip:'192.168.1.50',
                       variables:[{name:'robot.step',type:'Int',db:1,offset:0},
                                  {name:'robot.busy',type:'Bool',db:1,offset:2,bit:0},
                                  {name:'vision.ok',type:'Bool',db:1,offset:3,bit:0}]};
          return new Promise((res,rej)=>{
            const rq=indexedDB.open('plc-monitor',1);
            rq.onsuccess=()=>{const db=rq.result,tx=db.transaction(['devices','kv'],'readwrite');
              tx.objectStore('devices').put(dev);
              tx.objectStore('kv').put('cell-1','currentDeviceId');
              tx.oncomplete=()=>res(); tx.onerror=()=>rej(tx.error);};
            rq.onerror=()=>rej(rq.error);
          });
        }""")
        page.reload()
        page.wait_for_selector('#status-text')
        page.click('[data-tab="twin"]')
        page.wait_for_timeout(1500)
        check("T24 cell 设备名显示", "YL-569" in page.locator('#twin-device-name').inner_text())
        # demo 模式下 bridge 会推送命名空间变量；状态面板应显示机器人/视觉
        page.wait_for_timeout(1500)
        twin_text = page.locator('#twin-values').inner_text()
        check("T24 状态面板显示现场状态文本", ("机器人" in twin_text or "等待数据" in twin_text), twin_text[:80])
        # canvas 实际有绘制（WebGL 上下文已建立）：检查 canvas 尺寸非 0
        size = page.locator('#twin-canvas').evaluate("el => ({w: el.width, h: el.height})")
        check("T24 canvas 已初始化尺寸", size['w'] > 0 and size['h'] > 0, str(size))

        # 4) 真实 UI 保存 cell 设备：验证 kind 经 sendDeviceConfig/mergeDevices 不丢失
        ctx2 = browser.new_context(service_workers='block')
        try:
            p2 = ctx2.new_page()
            p2.goto(URL); p2.wait_for_selector('#status-text')
            p2.click('[data-tab="devices"]'); p2.click('#btn-add-device')
            p2.fill('#f-name', 'UI工作站'); p2.select_option('#f-kind', 'cell')
            p2.fill('#f-ip', '192.168.1.60')
            p2.locator('.ve-name').first.fill('robot.step')
            p2.locator('.ve-type').first.select_option('Int')
            p2.locator('.ve-db').first.fill('1'); p2.locator('.ve-off').first.fill('0')
            p2.click('#editor-save'); p2.wait_for_timeout(1000)
            saved = p2.evaluate("""() => new Promise(res=>{const rq=indexedDB.open('plc-monitor',1);
              rq.onsuccess=()=>{const r=rq.result.transaction('devices','readonly').objectStore('devices').getAll();
                r.onsuccess=()=>res(r.result);};})""")
            ui_cell = [d for d in saved if d.get('name') == 'UI工作站']
            check("T24 UI 保存的 cell 设备保留 kind", len(ui_cell) == 1 and ui_cell[0].get('kind') == 'cell',
                  str(ui_cell)[:120])
            # 明确选中刚保存的 cell 设备（桥接旧列表可能已把当前设备切到别的设备）
            if ui_cell:
                p2.evaluate("(id) => switchDevice(id)", ui_cell[0]['id'])
                p2.wait_for_timeout(400)
            p2.click('[data-tab="twin"]')
            # 等 canvas 完成初始化（真实 3D 证据），而非依赖瞬时提示文本
            try:
                p2.wait_for_function("document.getElementById('twin-canvas').width > 300", timeout=8000)
                ok3d = True
            except Exception:
                ok3d = False
            check("T24 UI 流程可显示 3D", ok3d,
                  "msg=" + p2.locator('#twin-msg').inner_text()[:60])
        finally:
            ctx2.close()
    finally:
        ctx.close()


if __name__ == "__main__":
    main()
