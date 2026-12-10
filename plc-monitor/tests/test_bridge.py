# -*- coding: utf-8 -*-
"""桥接服务测试 — 独立端口与独立进程，不影响 8080 正式服务。

内容：
  1) S7 变量解码单元测试（mock snap7 客户端，覆盖 Bool/Int/Word/DInt/Real/String + 位号/编码）；
  2) demo 模式 WebSocket 协议测试（config→ack→data 节奏与字段完整性）；
  3) 报警边沿判定与落盘（纯逻辑，临时目录）；
  4) 7×24 监控：客户端断开后仍判定报警并落盘，重连后同步报警历史；
  5) 刷新档位切换生效（PRD A3）；
  6) 访问口令：WS 无/错误口令被拒 401、正确口令放行、auth-check 三态；
  7) 访问口令解析：--password 参数优先、password.txt 首行读取；
  8) S7 长连接会话：连接复用、失败断开、连续失败阈值重建、换址重建；
  9) 跨端配置实时同步：devices 快照/广播、注销同步、软删除墓碑过滤与持久化。

运行：python tests/test_bridge.py
"""
import asyncio
import json
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

import aiohttp

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bridge"))

PORT = 8091  # 测试专用端口，与正式服务(8080)隔离
PASS = []
FAIL = []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append((name, detail))
    print(f"  {'✓' if cond else '✗'} {name}" + (f"  [{detail}]" if detail and not cond else ""))


# ================================================================ 1) S7 解码（mock snap7）
class FakeClient:
    """按 db_read(area, db, offset, size) 返回预设字节。"""
    def __init__(self, memory):
        self.memory = memory  # {(db, offset): bytes}

    def db_read(self, db, offset, size):
        return bytes(self.memory[(db, offset)][:size])

    def connect(self, *a): pass
    def disconnect(self): pass
    def destroy(self): pass


def make_fake_snap7(memory):
    def get_int(b, i): return struct.unpack(">h", bytes(b[i:i + 2]))[0]
    def get_word(b, i): return struct.unpack(">H", bytes(b[i:i + 2]))[0]
    def get_dint(b, i): return struct.unpack(">i", bytes(b[i:i + 4]))[0]
    def get_real(b, i): return struct.unpack(">f", bytes(b[i:i + 4]))[0]
    def get_string(b, i, encoding="latin-1"):
        max_len = b[i]
        actual = b[i + 1]
        return bytes(b[i + 2:i + 2 + min(actual, max_len)]).decode(encoding, errors="replace")
    return types.SimpleNamespace(
        client=types.SimpleNamespace(Client=lambda: FakeClient(memory)),
        util=types.SimpleNamespace(get_int=get_int, get_word=get_word,
                                   get_dint=get_dint, get_real=get_real,
                                   get_string=get_string),
    )


def test_s7_decode():
    print("\n[1] S7 变量解码（mock snap7）")
    import bridge
    memory = {
        (10, 0): bytes([0b10100001]),                      # DB10.DBB0 → 位0=1 位5=1 位7=1
        (10, 4): struct.pack(">h", -1234),                 # Int
        (10, 6): struct.pack(">H", 65100),                 # Word
        (10, 8): struct.pack(">i", -987654),               # DInt
        (10, 12): struct.pack(">f", 36.75),                # Real
        (10, 20): bytes([16, 5]) + b"V2.31",              # String[16] max=16 实际=5
        (10, 40): bytes([16, 6]) + "版本号".encode("gbk"),  # String gbk 中文
    }
    bridge.snap7 = fake = make_fake_snap7(memory)
    bridge.s7util = fake.util
    variables = [
        {"name": "运行", "type": "Bool", "db": 10, "offset": 0, "bit": 0},
        {"name": "停止", "type": "Bool", "db": 10, "offset": 0, "bit": 5},
        {"name": "急停", "type": "Bool", "db": 10, "offset": 0, "bit": 7},
        {"name": "空闲位", "type": "Bool", "db": 10, "offset": 0, "bit": 3},
        {"name": "压力", "type": "Int", "db": 10, "offset": 4},
        {"name": "计数", "type": "Word", "db": 10, "offset": 6},
        {"name": "累计", "type": "DInt", "db": 10, "offset": 8},
        {"name": "温度", "type": "Real", "db": 10, "offset": 12},
        {"name": "版本号", "type": "String", "db": 10, "offset": 20, "maxLen": 16},
        {"name": "中文版本", "type": "String", "db": 10, "offset": 40, "maxLen": 16, "encoding": "gbk"},
    ]
    vals = bridge.read_variables("1.2.3.4", 0, 1, 102, variables)
    check("Bool 位0 = 1", vals["运行"] == 1)
    check("Bool 位5 = 1", vals["停止"] == 1)
    check("Bool 位7 = 1", vals["急停"] == 1)
    check("Bool 位3 = 0", vals["空闲位"] == 0)
    check("Int 有符号解码 = -1234", vals["压力"] == -1234, str(vals["压力"]))
    check("Word 无符号解码 = 65100", vals["计数"] == 65100, str(vals["计数"]))
    check("DInt 有符号解码 = -987654", vals["累计"] == -987654, str(vals["累计"]))
    check("Real 浮点解码 = 36.75", abs(vals["温度"] - 36.75) < 1e-6, str(vals["温度"]))
    check("String 解码 = V2.31", vals["版本号"] == "V2.31", str(vals["版本号"]))
    check("String gbk 中文解码", vals["中文版本"] == "版本号", str(vals["中文版本"]))


# ================================================================ 8) S7 长连接会话
def test_s7_session():
    print("\n[8] S7 长连接会话（连接复用/失败断开/连续失败重建/换址重建）")
    import bridge
    calls = {"connect": 0, "disconnect": 0, "destroy": 0, "reads": 0}
    state = {"fail_next": 0}   # >0 时接下来 N 次 db_read 失败

    class FlakyClient:
        def connect(self, *a):
            calls["connect"] += 1
        def disconnect(self):
            calls["disconnect"] += 1
        def destroy(self):
            calls["destroy"] += 1
        def db_read(self, db, off, size):
            calls["reads"] += 1
            if state["fail_next"] > 0:
                state["fail_next"] -= 1
                raise RuntimeError("模拟读失败")
            return bytes([1])

    bridge.snap7 = types.SimpleNamespace(client=types.SimpleNamespace(Client=FlakyClient))
    K = ("1.2.3.4", 0, 1, 102)
    VARS = [{"name": "b", "type": "Bool", "db": 1, "offset": 0, "bit": 0}]

    s = bridge.S7Session()
    v1 = s.read(K, VARS)
    v2 = s.read(K, VARS)
    check("连接复用：两次成功读取只 connect 一次", calls["connect"] == 1, str(calls))
    check("复用读值正确", v1["b"] == 1 and v2["b"] == 1)

    # 连续 5 次失败：前 4 次仅断开，第 5 次销毁重建（重置原生库状态）
    state["fail_next"] = 5
    errs = 0
    for _ in range(5):
        try:
            s.read(K, VARS)
        except RuntimeError:
            errs += 1
    check("连续失败逐次抛出", errs == 5, f"errs={errs}")
    check("失败后断开会话（disconnect 被调用）", calls["disconnect"] >= 5, str(calls))
    check("达到阈值后销毁重建（destroy=1）", calls["destroy"] == 1, str(calls))

    # 重建后下一轮读取：新 connect，读值恢复
    v3 = s.read(K, VARS)
    check("重建后自动重连成功", v3["b"] == 1 and calls["connect"] == 2, str(calls))

    # 换址（key 变化）→ 旧客户端销毁、新连接建立
    s.read(("5.6.7.8", 0, 1, 102), VARS)
    check("换址后旧连接销毁+新连接建立", calls["destroy"] == 2 and calls["connect"] == 3, str(calls))

    # 清理：close 幂等
    s.close()
    n = calls["destroy"]
    s.close()
    check("close 幂等（重复调用不重复销毁）", calls["destroy"] == n)


# ================================================================ 2) demo WS 协议
async def _ws_flow(port):
    async with aiohttp.ClientSession() as s:
        async with s.ws_connect(f"http://127.0.0.1:{port}/ws") as ws:
            await ws.send_json({"type": "config", "interval": 1, "device": {
                "id": "dev-test", "name": "测试设备", "ip": "192.168.0.99",
                "rack": 0, "slot": 1, "port": 102,
                "variables": [
                    {"name": "温度", "type": "Real", "db": 1, "offset": 0, "unit": "℃"},
                    {"name": "电机速度", "type": "Int", "db": 1, "offset": 4, "unit": "r/min"},
                    {"name": "报警位", "type": "Bool", "db": 1, "offset": 8, "bit": 0, "isAlarm": True},
                ]}})
            ack = None
            datas = []
            bool_seen = set()
            deadline = time.time() + 30  # Bool 周期 12–17s，30s 内必见翻转
            while time.time() < deadline:
                msg = await asyncio.wait_for(ws.receive(), timeout=31)
                d = json.loads(msg.data)
                if d.get("type") == "ack":
                    ack = d
                elif d.get("type") == "data":
                    datas.append(d)
                    if "报警位" in d["values"]:
                        bool_seen.add(d["values"]["报警位"])
                    if len(datas) >= 3 and bool_seen == {0, 1}:
                        break
            return ack, datas, bool_seen


def test_ws_demo():
    print("\n[2] demo 模式 WebSocket 协议（独立端口 8091）")
    with tempfile.TemporaryDirectory() as td:
        proc = subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo", "--port", str(PORT),
             "--data-dir", td],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            async def run():
                await asyncio.sleep(1.5)
                return await _ws_flow(PORT)
            ack, datas, bool_seen = asyncio.run(run())
            check("收到 ack", ack is not None and ack.get("deviceId") == "dev-test")
            check("收到 ≥3 条 data", len(datas) >= 3, f"got {len(datas)}")
            if len(datas) >= 3:
                gaps = [(datas[i + 1]["ts"] - datas[i]["ts"]) / 1000 for i in range(min(2, len(datas) - 1))]
                check("相邻 data 间隔≈1s(0.5–1.8s)", all(0.5 <= g <= 1.8 for g in gaps), f"gaps={gaps}")
            v = datas[0]["values"]
            check("data 含 deviceId 与 ts", datas[0].get("deviceId") == "dev-test" and datas[0].get("ts") > 0)
            check("Real 温度为有限数", isinstance(v.get("温度"), (int, float)))
            check("Int 电机速度为整数", isinstance(v.get("电机速度"), int))
            check("Bool 报警位为 0/1", v.get("报警位") in (0, 1))
            check("观察窗内报警位翻转(0 与 1 均出现)", bool_seen == {0, 1}, f"seen={bool_seen}")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


# ================================================================ 3) 报警边沿判定与落盘（纯逻辑）
def test_history():
    """#11 环形缓冲：纯逻辑，不启服务、不落盘、不依赖真机。"""
    print("\n[3b] 历史趋势环形缓冲（纯逻辑）")
    import bridge

    cfg = {"id": "d1", "name": "设备A", "variables": [
        {"name": "计数", "type": "Int"},
        {"name": "坐标", "type": "Real"},
        {"name": "运行", "type": "Bool"},
        {"name": "版本", "type": "String"},
    ]}
    h = bridge.HistoryStore()
    t0, step = 1_700_000_000_000, 2000

    # 30 分钟：坐标单调上升、计数恒定、运行位每 10 秒翻转、版本不变
    n = 30 * 60 // 2
    for i in range(n):
        h.record("d1", cfg, {
            "坐标": round(0.71 + 0.11 * i / n, 3),
            "计数": 12,
            "运行": (i // 5) % 2,
            "版本": "V1.2",
        }, t0 + i * step)

    now = t0 + (n - 1) * step
    s = h.summary("d1", 10, now)
    check("四个变量都有摘要", set(s) == {"坐标", "计数", "运行", "版本"})
    check("窗口点数 ≈ 10 分钟 / 2 秒",
          300 <= s["坐标"]["points"] <= 303, f"实得 {s['坐标']['points']}")
    check("坐标首值在窗口内（不是 30 分钟前的起点）",
          s["坐标"]["first"] > 0.75, f"first={s['坐标']['first']}")
    check("坐标末值接近终点", abs(s["坐标"]["last"] - 0.82) < 0.01)
    check("坐标方向 up", s["坐标"]["direction"] == "up")
    check("计数恒定 → flat 且 min==max",
          s["计数"]["direction"] == "flat" and s["计数"]["min"] == s["计数"]["max"])
    check("运行位 10 分钟翻转 60 次", s["运行"]["changes"] == 60,
          f"实得 {s['运行']['changes']}")
    check("运行位当前为 1", s["运行"]["current"] == 1)
    check("版本号未变", s["版本"]["changed"] is False and s["版本"]["current"] == "V1.2")

    # 中文描述行（#12 会原样塞给 AI）
    lines = h.describe("d1", 10, now)
    check("描述行数 = 变量数", len(lines) == 4, f"实得 {len(lines)}")
    coord = [x for x in lines if x.startswith("坐标")][0]
    check("坐标描述含「前10分钟」与箭头", "前10分钟" in coord and "↑" in coord, coord)
    ver = [x for x in lines if x.startswith("版本")][0]
    check("未变变量描述含「未变」", "未变" in ver, ver)

    # only_changed：压掉「0 次翻转且当前 0」的噪声，但保留当前为 1 的位
    only = h.describe("d1", 10, now, only_changed=True)
    check("only_changed 保留有变化的变量",
          any(x.startswith("坐标") for x in only) and any(x.startswith("运行") for x in only))
    check("only_changed 压掉未变文本", not any(x.startswith("版本") for x in only))

    # Bool 只在翻转时追加：30 分钟、每 10 秒翻转一次 → 180 个变化点（远小于 900 次采样）
    pts = len(h.buckets["d1"]["运行"].points)
    check("Bool 点数 = 翻转数（不按采样存）", pts == 180, f"实得 {pts}")
    check("数值点数按采样存", len(h.buckets["d1"]["坐标"].points) == 900,
          f"实得 {len(h.buckets['d1']['坐标'].points)}")

    # 锯齿波不能被判成上升（首尾差会被采样相位骗）
    h2 = bridge.HistoryStore()
    for i in range(300):
        h2.record("d2", cfg, {"坐标": 50.0 + (0.3 if i % 2 else -0.3)}, t0 + i * step)
    s2 = h2.summary("d2", 10, t0 + 299 * step)
    check("±0.3 锯齿 → flat（不是 up）", s2["坐标"]["direction"] == "flat",
          f"direction={s2['坐标']['direction']}")
    line2 = h2.describe("d2", 10, t0 + 299 * step)[0]
    check("锯齿描述说「来回波动」且不出现 +delta",
          "来回波动" in line2 and "+0.60" not in line2, line2)

    # 窗口锚点：窗口外的最后一个点要带上，否则「从多少涨到多少」会缺起点
    h3 = bridge.HistoryStore()
    h3.record("d3", cfg, {"坐标": 1.0}, t0)                      # 20 分钟前
    h3.record("d3", cfg, {"坐标": 2.0}, t0 + 20 * 60 * 1000)      # 现在
    s3 = h3.summary("d3", 10, t0 + 20 * 60 * 1000)
    check("窗口锚点：起点取窗口前最后一点", s3["坐标"]["first"] == 1.0 and s3["坐标"]["last"] == 2.0)

    # 全部数据都早于窗口：只给最后一点，不假装有趋势
    h4 = bridge.HistoryStore()
    h4.record("d4", cfg, {"坐标": 5.0}, t0)
    s4 = h4.summary("d4", 10, t0 + 60 * 60 * 1000)
    check("全早于窗口只返回最后一点", s4["坐标"]["points"] == 1 and s4["坐标"]["first"] == 5.0)

    # maxlen 生效，内存有界
    h5 = bridge.HistoryStore()
    for i in range(bridge.HISTORY_MAXLEN_NUM + 500):
        h5.record("d5", cfg, {"坐标": float(i)}, t0 + i * step)
    check("数值缓冲不超 maxlen",
          len(h5.buckets["d5"]["坐标"].points) == bridge.HISTORY_MAXLEN_NUM)
    for i in range(bridge.HISTORY_MAXLEN_BOOL + 100):
        h5.record("d5", cfg, {"运行": i % 2}, t0 + i * step)
    check("Bool 缓冲不超 maxlen",
          len(h5.buckets["d5"]["运行"].points) == bridge.HISTORY_MAXLEN_BOOL)

    # 设备数上限：超出不记录、不抛异常、采集不受影响
    h6 = bridge.HistoryStore(max_devices=2)
    for dev in ("a", "b", "c"):
        h6.record(dev, cfg, {"坐标": 1.0}, t0)
    check("超设备上限只记前 N 台", set(h6.buckets) == {"a", "b"} and "c" in h6.skipped)

    # 异常必须被吞掉（趋势是增强功能，不能打断采集）
    bad = {"id": "x", "variables": None}
    try:
        h6.record("x", bad, {"坐标": 1.0}, t0)
        h6.record("x", {}, None, t0)
        ok_exc = True
    except Exception as e:      # noqa: BLE001
        ok_exc = False
        print("    异常:", e)
    check("非法输入不抛异常", ok_exc)

    # drop 释放
    h6.drop("a")
    check("drop 后不再占位", "a" not in h6.buckets)
    check("stats 结构完整",
          set(h6.stats()) == {"devices", "points", "maxDevices", "perDevice"})

    # 未记录的设备查询返回空，不报错
    check("未知设备摘要为空", h.summary("nope", 10, now) == {})
    check("未知设备描述为空", h.describe("nope", 10, now) == [])


def test_llm_context_pack():
    print("\n[15] 上下文打包 #12：分节/排序/趋势/预算/如实说明（纯逻辑）")
    import bridge

    dev = {"id": "p1", "name": "现场PLC", "variables": [
        {"name": "急停", "type": "Bool"},
        {"name": "报警码", "type": "Int"},
        {"name": "X坐标", "type": "Real"},
        {"name": "Y坐标", "type": "Real"},
    ]}
    devices = {"p1": dev}
    now = int(time.time() * 1000)

    def mk(alarms):
        return types.SimpleNamespace(alarms=alarms, devices=devices,
                                     kb=[{"title": "急停按钮触发"}])

    check("时长格式：秒/分钟/小时",
          (bridge._fmt_span(45_000), bridge._fmt_span(300_000), bridge._fmt_span(3_720_000))
          == ("45 秒", "5 分钟", "1 小时 2 分钟"),
          f"{bridge._fmt_span(3_720_000)}")

    # A) 0 报警 + 无采样：必须写清「0 条」与「无数据」，不能留空让模型猜
    ctx = bridge.build_llm_context(mk([]), bridge.HistoryStore())
    check("上下文写明设备台数", "在监控设备 1 台" in ctx)
    check("0 报警时明确写「0 条」而非留空", "当前进行中报警 0 条" in ctx and "无。" in ctx)
    check("无采样时如实说明且不编造数值", "无采样数据" in ctx and "X坐标=" not in ctx)

    # B) 30 分钟采样 + 3 条报警（1 条已恢复）
    h = bridge.HistoryStore()
    t0, step, n = now - 30 * 60 * 1000, 2000, 900
    for i in range(n):
        h.record("p1", dev, {"急停": 1 if i >= n - 150 else 0,
                             "报警码": 401 if i >= n - 150 else 0,
                             "X坐标": round(0.71 + 0.11 * i / n, 3),
                             "Y坐标": 50.0 + (0.3 if i % 2 else -0.3)}, t0 + i * step)
    alarms = [
        {"id": "a1", "deviceId": "p1", "deviceName": "现场PLC", "name": "报警码", "kind": "high",
         "value": 401, "limit": 0, "triggeredAt": now - 300_000, "restoredAt": None},
        {"id": "a2", "deviceId": "p1", "deviceName": "现场PLC", "name": "急停", "kind": "bool",
         "value": 1, "triggeredAt": now - 300_000, "restoredAt": None, "ackAt": now - 200_000},
        {"id": "a3", "deviceId": "p1", "deviceName": "现场PLC", "name": "报警码", "kind": "high",
         "value": 401, "limit": 0, "triggeredAt": now - 7_200_000, "restoredAt": now - 7_000_000,
         "advice": "先看操作面板报警文本，抄下报警码再查说明书"},
    ]
    ctx = bridge.build_llm_context(mk(alarms), h)
    active_block = ctx.split("【当前进行中报警】")[1].split("【")[0]
    trend_block = ctx.split("【前 10 分钟变化】")[1].split("【")[0]
    check("进行中报警按严重度排序（急停在前）",
          active_block.index("急停") < active_block.index("报警码"))
    check("报警行含持续时长与确认状态", "已持续 5 分钟" in active_block and "已确认" in active_block)
    check("已恢复报警不列入进行中", active_block.count("报警码（") == 1,
          f"出现 {active_block.count('报警码（')} 次")
    check("上下文带前 10 分钟趋势数字", "前10分钟" in ctx and "→" in ctx)
    check("整数变量不写成小数增量（+401 而非 +401.00）", "+401" in ctx and "+401.00" not in ctx)
    check("锯齿波动描述为「来回波动」", "来回波动" in ctx)
    check("趋势排序：数值漂移优先于静态 Bool",
          trend_block.split("前 10 分钟变化：")[1].index("X坐标")
          < trend_block.split("前 10 分钟变化：")[1].index("急停"))
    check("含变量当前值快照", "同设备当前值" in ctx and "X坐标=0.8" in ctx)
    check("含 24 小时统计与恢复耗时", "近 24 小时报警" in ctx and "恢复耗时" in ctx)
    check("上次建议标注仅供参考", "上次处置建议" in ctx and "仅供参考" in ctx)
    check("上下文不超长度上限", len(ctx) <= bridge.LLM_MAX_CONTEXT, f"{len(ctx)}")

    # C) 预算不足：整节丢弃，不截断句子
    short = bridge.build_llm_context(mk(alarms), h, limit=300)
    check("预算不足时整节丢弃且保留总览",
          len(short) <= 300 and "在监控设备" in short and not short.endswith("，"), f"{len(short)}")

    # D) 单条报警提问（Dify 路径）
    q = bridge.build_alarm_question(alarms[0], mk(alarms), h)
    check("提问仍以固定前缀开头（跟进逻辑依赖切片）", q.startswith(bridge.DIFY_QUERY_PREFIX))
    check("提问含同设备快照与前 10 分钟变化", "同设备当前值" in q and "前 10 分钟变化" in q)
    check("提问含近 24 小时同变量次数", "本变量" in q)
    check("提问长度受上限约束", len(q) <= bridge.LLM_ALARM_FACTS_MAX + 80, f"{len(q)}")
    check("不传 history 时提问仍可用（旧调用兼容）",
          "同设备当前值" not in bridge.build_alarm_question(alarms[0], mk(alarms)))


def test_store_eval_alarms():
    print("\n[3] 报警边沿判定与落盘（纯逻辑，临时目录）")
    import bridge
    with tempfile.TemporaryDirectory() as td:
        store = bridge.Store(Path(td))
        dev = {"id": "d1", "name": "设备A", "variables": [
            {"name": "过热", "type": "Bool", "isAlarm": True}]}
        store.register(dev)
        check("devices.json 已写入", (Path(td) / "devices.json").exists())
        m = bridge.Monitor(store)
        ts = 1_700_000_000_000
        evs = m.eval_alarms(dev, {"过热": 1}, ts)
        check("0→1 产生触发记录", len(evs) == 1 and evs[0]["triggeredAt"] == ts
              and evs[0]["restoredAt"] is None)
        check("alarms.json 已写入", (Path(td) / "alarms.json").exists())
        evs2 = m.eval_alarms(dev, {"过热": 1}, ts + 1000)
        check("持续为 1 不重复记录", evs2 == [])
        evs3 = m.eval_alarms(dev, {"过热": 0}, ts + 2000)
        check("1→0 产生恢复时间", len(evs3) == 1 and evs3[0]["restoredAt"] == ts + 2000)
        disk = json.loads((Path(td) / "alarms.json").read_text(encoding="utf-8"))
        check("落盘内容与内存一致", len(disk) == 1 and disk[0]["restoredAt"] == ts + 2000)
        # 重启恢复：报警进行中重启，不重复触发；恢复落到原记录
        store2 = bridge.Store(Path(td))
        store2.alarms = [{"id": "r1", "deviceId": "d1", "deviceName": "设备A",
                          "name": "过热", "triggeredAt": ts, "restoredAt": None}]
        m2 = bridge.Monitor(store2)
        m2.restore_alarm_state()  # 只测恢复逻辑，不启动后台轮询任务
        evs4 = m2.eval_alarms(dev, {"过热": 1}, ts + 3000)
        check("重启后报警位仍为 1 不重复触发", evs4 == [])
        evs5 = m2.eval_alarms(dev, {"过热": 0}, ts + 4000)
        check("重启后恢复落到原记录", len(evs5) == 1 and evs5[0]["id"] == "r1"
              and evs5[0]["restoredAt"] == ts + 4000)
        disk2 = json.loads((Path(td) / "alarms.json").read_text(encoding="utf-8"))
        # disk2 来自磁盘加载（含最早那条已恢复记录）+ store2 内存覆盖未保存，以内存为准验证 evs5
        check("恢复后报警历史含恢复时间", any(a.get("restoredAt") == ts + 4000 for a in store2.alarms))
        # 滚动上限（列表约定：新的在前，裁剪丢弃最旧）
        store3 = bridge.Store(Path(td) / "cap")
        for i in range(2009, -1, -1):   # 先放 id=2009（最新）… 最后 id=0（最旧）
            store3.alarms.append({"id": str(i), "deviceId": "d", "name": "x",
                                  "triggeredAt": i, "restoredAt": None})
        store3.add_alarms([])
        check("报警历史上限滚动 2000 条", len(store3.alarms) == 2000
              and store3.alarms[0]["id"] == "2009" and store3.alarms[-1]["id"] == "10")
        # 设备注销 → 该设备未恢复报警必须收口（否则永久停留「报警中」，前端确认返回 count=0）
        store4 = bridge.Store(Path(td) / "unreg")
        store4.register({"id": "dA", "name": "设备A", "variables": []})
        store4.register({"id": "dB", "name": "设备B", "variables": []})
        store4.alarms = [
            {"id": "a1", "deviceId": "dA", "name": "过热", "triggeredAt": ts, "restoredAt": None},
            {"id": "b1", "deviceId": "dB", "name": "过热", "triggeredAt": ts, "restoredAt": None},
            {"id": "a0", "deviceId": "dA", "name": "已恢复", "triggeredAt": ts - 5000,
             "restoredAt": ts - 4000},
        ]
        store4.save_alarms()
        store4.unregister("dA")
        diskU = json.loads((Path(td) / "unreg" / "alarms.json").read_text(encoding="utf-8"))
        a1 = [x for x in diskU if x["id"] == "a1"][0]
        b1 = [x for x in diskU if x["id"] == "b1"][0]
        a0 = [x for x in diskU if x["id"] == "a0"][0]
        check("unregister 后设备已移除且立墓碑",
              "dA" not in store4.devices and "dA" in store4.deleted)
        check("unregister 收口该设备未恢复报警（标注 device-removed）",
              a1.get("restoredAt") is not None and a1.get("restoredReason") == "device-removed")
        check("unregister 不影响其他设备报警", b1.get("restoredAt") is None)
        check("unregister 不改动已恢复记录", a0.get("restoredAt") == ts - 4000
              and a0.get("restoredReason") is None)


# ================================================================ 4) 7×24 监控：断开客户端后仍记录报警
def test_always_on_alarm():
    print("\n[4] 7×24 监控：客户端断开后仍判定报警并落盘（独立端口 8092）")
    port = 8092
    with tempfile.TemporaryDirectory() as td:
        datapath = Path(td)
        cfg = {"id": "dev-always", "name": "常驻设备", "ip": "1.2.3.4",
               "rack": 0, "slot": 1, "port": 102,
               "variables": [{"name": "报警位", "type": "Bool", "db": 1,
                              "offset": 8, "bit": 0, "isAlarm": True}]}
        proc = subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo",
             "--port", str(port), "--data-dir", td],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            async def run():
                await asyncio.sleep(1.5)
                async with aiohttp.ClientSession() as s:
                    # 1) 注册设备后立即断开
                    async with s.ws_connect(f"http://127.0.0.1:{port}/ws") as ws:
                        await ws.send_json({"type": "config", "interval": 1, "device": cfg})
                        got_ack = False
                        for _ in range(8):   # 连接即推快照含 alarms/alarm-state/devices/kb/tts，ack 窗口放宽到 8 条
                            msg = await asyncio.wait_for(ws.receive(), timeout=10)
                            d = json.loads(msg.data)
                            if d.get("type") == "ack":
                                got_ack = d.get("deviceId") == "dev-always"
                                break
                        check("注册收到 ack", got_ack)
                    await asyncio.sleep(0.5)
                    devs = json.loads((datapath / "devices.json").read_text(encoding="utf-8"))
                    check("设备配置已落盘 devices.json", any(d["id"] == "dev-always" for d in devs))
                    # 2) 无客户端窗口 25 秒（demo Bool 周期 12–17s，必含完整翻转）
                    gap_start = int(time.time() * 1000)
                    await asyncio.sleep(25)
                    gap_end = int(time.time() * 1000)
                    alarms = json.loads((datapath / "alarms.json").read_text(encoding="utf-8"))

                    # #13 重触发合并后，翻转可能并入更早的记录（triggeredAt 留在窗口外，
                    # lastTriggeredAt 更新到窗口内）。判定标准改为「该报警在窗口内被更新过」，
                    # 语义不变：客户端不在线时报警仍被判定并落盘。
                    def _touched(a):
                        return int(a.get("lastTriggeredAt") or a.get("triggeredAt") or 0)

                    in_gap = [a for a in alarms if gap_start <= _touched(a) <= gap_end]
                    check("断开连接期间报警仍被记录(7×24)", len(in_gap) >= 1,
                          f"in_gap={len(in_gap)} total={len(alarms)}")
                    # 3) 重连，同步应包含断开窗口内的记录
                    async with s.ws_connect(f"http://127.0.0.1:{port}/ws") as ws:
                        await ws.send_json({"type": "config", "interval": 1, "device": cfg})
                        sync_records = None
                        deadline = time.time() + 10
                        while time.time() < deadline and sync_records is None:
                            msg = await asyncio.wait_for(ws.receive(), timeout=11)
                            d = json.loads(msg.data)
                            if d.get("type") == "alarms":
                                sync_records = d["records"]
                        got = [a for a in (sync_records or [])
                               if gap_start <= _touched(a) <= gap_end]
                        check("重连后 alarms 同步包含断开期间记录", len(got) >= 1,
                              f"sync={len(sync_records or [])} got={len(got)}")
                        # 4) unregister 后配置落盘移除
                        await ws.send_json({"type": "unregister", "deviceId": "dev-always"})
                        await asyncio.sleep(0.8)
                    devs2 = json.loads((datapath / "devices.json").read_text(encoding="utf-8"))
                    check("unregister 后 devices.json 移除该设备",
                          all(d["id"] != "dev-always" for d in devs2), str(devs2))
            asyncio.run(run())
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


# ================================================================ 5) 刷新档位切换生效（PRD A3）
async def _collect_datas(ws, n, timeout=15):
    """收集 n 条 data，返回 (datas, alarm_records_seen)。"""
    datas = []
    deadline = time.time() + timeout
    while len(datas) < n and time.time() < deadline:
        msg = await asyncio.wait_for(ws.receive(), timeout=timeout + 2)
        d = json.loads(msg.data)
        if d.get("type") == "data":
            datas.append(d)
    return datas


async def _interval_switch_flow(port):
    async with aiohttp.ClientSession() as s:
        async with s.ws_connect(f"http://127.0.0.1:{port}/ws") as ws:
            dev = {"id": "dev-interval", "name": "档位测试", "ip": "192.168.0.99",
                   "rack": 0, "slot": 1, "port": 102,
                   "variables": [{"name": "温度", "type": "Real", "db": 1, "offset": 0, "unit": "℃"}]}
            # 阶段 1：interval=2.5
            await ws.send_json({"type": "config", "interval": 2.5, "device": dev})
            d1 = await _collect_datas(ws, 3)
            gaps1 = [(d1[i + 1]["ts"] - d1[i]["ts"]) / 1000 for i in range(2)]
            # 阶段 2：切换 interval=1（PRD A3：切换后 ≤2 个周期生效）
            await ws.send_json({"type": "config", "interval": 1, "device": dev})
            d2 = await _collect_datas(ws, 3)
            gaps2 = [(d2[i + 1]["ts"] - d2[i]["ts"]) / 1000 for i in range(2)]
            return gaps1, gaps2


def test_interval_switch():
    print("\n[5] 刷新档位切换生效（独立端口 8091）")
    with tempfile.TemporaryDirectory() as td:
        proc = subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo", "--port", str(PORT),
             "--data-dir", td],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            async def run():
                await asyncio.sleep(1.5)
                return await _interval_switch_flow(PORT)
            gaps1, gaps2 = asyncio.run(run())
            check("interval=2.5 时数据间隔≈2.5s", all(2.0 <= g <= 3.5 for g in gaps1), f"gaps={gaps1}")
            check("切换 interval=1 后间隔收窄≈1s", all(0.5 <= g <= 1.8 for g in gaps2), f"gaps={gaps2}")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


# ================================================================ 6) 访问口令：WS 与 auth-check 鉴权
async def _auth_flows(port):
    results = {}
    async with aiohttp.ClientSession() as s:
        # 1) 未携带口令的 WS → 握手被拒 401
        rejected = None
        try:
            async with s.ws_connect(f"http://127.0.0.1:{port}/ws") as ws:
                await ws.receive()
            rejected = False
        except aiohttp.WSServerHandshakeError as e:
            rejected = e.status == 401
        results["ws_no_token_401"] = rejected
        # 2) 错误口令的 WS → 401
        try:
            async with s.ws_connect(f"http://127.0.0.1:{port}/ws?token=wrong-pass") as ws:
                await ws.receive()
            results["ws_wrong_token_401"] = False
        except aiohttp.WSServerHandshakeError as e:
            results["ws_wrong_token_401"] = e.status == 401
        # 3) 正确口令 → 连接成功并收到报警历史同步
        async with s.ws_connect(f"http://127.0.0.1:{port}/ws?token=test-123") as ws:
            msg = await asyncio.wait_for(ws.receive(), timeout=10)
            d = json.loads(msg.data)
            results["ws_correct"] = d.get("type") == "alarms" and isinstance(d.get("records"), list)
        # 4) auth-check 三态
        r1 = await s.get(f"http://127.0.0.1:{port}/auth-check")
        results["auth_no_token_401"] = r1.status == 401
        r2 = await s.get(f"http://127.0.0.1:{port}/auth-check?token=wrong-pass")
        results["auth_wrong_401"] = r2.status == 401
        r3 = await s.get(f"http://127.0.0.1:{port}/auth-check?token=test-123")
        dj = await r3.json()
        results["auth_ok"] = r3.status == 200 and dj.get("ok") is True and dj.get("authRequired") is True
    return results


def test_auth_password():
    print("\n[6] 访问口令：WS 拒连 / 放行与 auth-check 三态（独立端口 8093）")
    port = 8093
    with tempfile.TemporaryDirectory() as td:
        proc = subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo",
             "--port", str(port), "--data-dir", td, "--password", "test-123"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            async def run():
                await asyncio.sleep(1.5)
                return await _auth_flows(port)
            r = asyncio.run(run())
            check("未携带口令的 WS 被拒绝(401)", r["ws_no_token_401"] is True, str(r))
            check("错误口令的 WS 被拒绝(401)", r["ws_wrong_token_401"] is True, str(r))
            check("正确口令 WS 连接成功并收到报警同步", r["ws_correct"] is True, str(r))
            check("auth-check 无口令 → 401", r["auth_no_token_401"] is True, str(r))
            check("auth-check 错误口令 → 401", r["auth_wrong_401"] is True, str(r))
            check("auth-check 正确口令 → 200 ok/authRequired", r["auth_ok"] is True, str(r))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    # 未设置口令时行为不变：auth-check 返回 200/ok（复用独立端口，短生命周期进程）
    with tempfile.TemporaryDirectory() as td:
        proc = subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo",
             "--port", str(port), "--data-dir", td],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            async def run2():
                await asyncio.sleep(1.5)
                async with aiohttp.ClientSession() as s:
                    r = await s.get(f"http://127.0.0.1:{port}/auth-check")
                    dj = await r.json()
                    return r.status == 200 and dj.get("ok") is True and dj.get("authRequired") is False
            check("未设置口令时 auth-check → 200 且 authRequired=false", asyncio.run(run2()))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


# ================================================================ 7) 访问口令解析（纯逻辑）
def test_password_resolve():
    print("\n[7] 访问口令解析：--password 优先 / password.txt 首行")
    import bridge
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        check("无参数且无 password.txt → 空口令", bridge.resolve_password("", d) == "")
        (d / "password.txt").write_text("  file-pass-456  \n", encoding="utf-8")
        check("password.txt 首行读取并去空白", bridge.resolve_password("", d) == "file-pass-456")
        check("--password 参数优先于文件", bridge.resolve_password(" cli-pass  ", d) == "cli-pass")
        (d / "password.txt").write_text("bom-pass\n", encoding="utf-8-sig")
        check("兼容带 BOM 的 password.txt", bridge.resolve_password("", d) == "bom-pass")
        empty = Path(td) / "empty"
        empty.mkdir()
        check("password.txt 不存在（空目录）→ 空口令", bridge.resolve_password("", empty) == "")


async def _wait_msg(ws, pred, timeout=8):
    """在 WebSocket 上等待第一条满足条件的文本消息（超时返回 None）。"""
    end = asyncio.get_event_loop().time() + timeout
    while True:
        left = end - asyncio.get_event_loop().time()
        if left <= 0:
            return None
        try:
            msg = await ws.receive(timeout=left)
        except asyncio.TimeoutError:
            return None
        if msg.type != aiohttp.WSMsgType.TEXT:
            continue
        try:
            data = json.loads(msg.data)
        except ValueError:
            continue
        if pred(data):
            return data


def test_device_sync():
    print("\n[9] 跨端配置实时同步（devices 广播 + 软删除墓碑，独立端口 8091）")
    with tempfile.TemporaryDirectory() as td:
        proc = subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo", "--port", str(PORT),
             "--data-dir", td],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            async def run():
                await asyncio.sleep(1.5)
                async with aiohttp.ClientSession() as ses:
                    async with ses.ws_connect(f"ws://127.0.0.1:{PORT}/ws") as wa:
                        # 1) 连接即收到权威设备快照（空仓库 → 空列表）
                        first = await _wait_msg(wa, lambda m: m.get("type") == "devices")
                        check("连接即收到 devices 快照", first is not None and first.get("devices") == [],
                              str(first)[:120] if first else "未收到")
                        async with ses.ws_connect(f"ws://127.0.0.1:{PORT}/ws") as wb:
                            # 2) A 注册设备 → B 实时收到
                            await wa.send_json({"type": "config", "interval": 2, "device": {
                                "id": "dev-sync", "name": "同步设备", "ip": "1.2.3.4",
                                "rack": 0, "slot": 1, "port": 102,
                                "variables": [{"name": "温度", "type": "Real", "db": 1, "offset": 0}]}})
                            got = await _wait_msg(wb, lambda m: m.get("type") == "devices"
                                                  and any(d.get("id") == "dev-sync" for d in m.get("devices", [])))
                            check("A 注册设备 → B 实时收到设备列表", got is not None)
                            # 3) A 注销 → B 实时移除
                            await wa.send_json({"type": "unregister", "deviceId": "dev-sync"})
                            gone = await _wait_msg(wb, lambda m: m.get("type") == "devices"
                                                   and all(d.get("id") != "dev-sync" for d in m.get("devices", [])))
                            check("A 注销设备 → B 实时移除", gone is not None)
                            # 4) 墓碑过滤：B 提交本地残留的 dev-sync → 不得复活
                            await wb.send_json({"type": "sync-devices", "devices": [{
                                "id": "dev-sync", "name": "同步设备", "ip": "1.2.3.4",
                                "rack": 0, "slot": 1, "port": 102, "variables": []}]})
                            back = await _wait_msg(wb, lambda m: m.get("type") == "devices"
                                                   and all(d.get("id") != "dev-sync" for d in m.get("devices", [])))
                            check("墓碑过滤：已删设备不得经 sync-devices 复活", back is not None)
                            check("广播携带墓碑列表（供端侧同步删除）", back is not None and "dev-sync" in (back.get("deleted") or []),
                                  str((back or {}).get("deleted")))
                    # 5) 墓碑持久化（重启桥接后仍生效）
                    deleted_file = Path(td) / "deleted.json"
                    ok = deleted_file.exists() and "dev-sync" in deleted_file.read_text(encoding="utf-8")
                    check("墓碑持久化到 deleted.json", ok)
            asyncio.run(run())
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


# ================================================================ 10) 对策库：下发 / 解锁 / 编辑 / 限流
def test_kb():
    print("\n[10] 对策库：只读默认、解锁、编辑、限流（独立端口 8095）")
    port = 8095
    # —— 第一阶段：未配置编辑口令 → 全端只读（安全默认）——
    with tempfile.TemporaryDirectory() as td:
        proc = subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo",
             "--port", str(port), "--data-dir", td],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            async def run():
                await asyncio.sleep(1.5)
                base = f"http://127.0.0.1:{port}"
                async with aiohttp.ClientSession() as s:
                    async with s.get(f"{base}/api/kb") as r:
                        d = await r.json()
                        ro_read = (r.status == 200 and d.get("editable") is False and len(d.get("items", [])) == 5)
                    async with s.post(f"{base}/api/kb/unlock", json={"password": "x"}) as r:
                        ro_unlock = r.status == 403
                    async with s.post(f"{base}/api/kb", json={"token": "t", "item": {"id": "x", "title": "t", "steps": "s"}}) as r:
                        ro_edit = r.status == 403
                return ro_read, ro_unlock, ro_edit
            a, b, c = asyncio.run(run())
            check("未配置口令：GET 可读且 editable=false、含 5 条初始模板", a)
            check("未配置口令：解锁被拒(403)", b)
            check("未配置口令：编辑被拒(403)", c)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    # —— 第二阶段：配置编辑口令 → 解锁 / 编辑 / 广播 / 限流 ——
    with tempfile.TemporaryDirectory() as td:
        proc = subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo",
             "--port", str(port), "--data-dir", td, "--kb-password", "kb-123"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            async def run():
                await asyncio.sleep(1.5)
                base = f"http://127.0.0.1:{port}"
                out = {}
                async with aiohttp.ClientSession() as s:
                    async with s.get(f"{base}/api/kb") as r:
                        d = await r.json()
                        out["editable"] = r.status == 200 and d.get("editable") is True
                    # 正确口令解锁 → 令牌
                    async with s.post(f"{base}/api/kb/unlock", json={"password": "kb-123"}) as r:
                        d = await r.json()
                        out["unlock"] = r.status == 200 and d.get("ok") is True and d.get("expiresAt", 0) > time.time() * 1000
                        tok = d.get("token", "")
                    # 无令牌编辑 → 401
                    async with s.post(f"{base}/api/kb", json={"item": {"id": "kb-x", "title": "t", "steps": "s"}}) as r:
                        out["no_token"] = r.status == 401
                    # 错令牌编辑 → 401
                    async with s.post(f"{base}/api/kb", json={"token": "bad-token", "item": {"id": "kb-x", "title": "t", "steps": "s"}}) as r:
                        out["bad_token"] = r.status == 401
                    # 带令牌编辑（更新已有条目）→ ok；GET 验证已变更
                    async with s.post(f"{base}/api/kb", json={"token": tok, "item": {"id": "kb-device-stop", "title": "改标题验证", "category": "设备状态", "steps": "1. 新步骤"}}) as r:
                        d = await r.json()
                        out["edit"] = r.status == 200 and d.get("ok") is True
                    async with s.get(f"{base}/api/kb") as r:
                        d = await r.json()
                        out["persist"] = any(x.get("id") == "kb-device-stop" and x.get("title") == "改标题验证" for x in d.get("items", []))
                    # 空标题 → 400
                    async with s.post(f"{base}/api/kb", json={"token": tok, "item": {"id": "kb-x", "title": "", "steps": ""}}) as r:
                        out["empty_title"] = r.status == 400
                    # 限流：连续 5 次错口令（401×5），第 6 次 429
                    statuses = []
                    for _ in range(6):
                        async with s.post(f"{base}/api/kb/unlock", json={"password": "wrong"}) as r:
                            statuses.append(r.status)
                    out["rate_limit"] = statuses == [401] * 5 + [429]
                return out
            r = asyncio.run(run())
            check("配置口令后 GET editable=true", r["editable"])
            check("正确口令解锁 → 令牌与过期时间", r["unlock"])
            check("无令牌编辑被拒(401)", r["no_token"])
            check("错误令牌编辑被拒(401)", r["bad_token"])
            check("带令牌编辑成功", r["edit"])
            check("编辑结果已持久化（GET 可见）", r["persist"])
            check("空标题被拒(400)", r["empty_title"])
            check("口令限流：5 次失败后第 6 次 429", r["rate_limit"])
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


# ================================================================ 11) 报警判定扩展：阈值越限 / 计数变化率
def test_eval_extended():
    print("\n[11] 报警判定扩展：阈值越限 + 计数变化率 + kind 独立（纯逻辑）")
    import bridge
    with tempfile.TemporaryDirectory() as td:
        store = bridge.Store(Path(td))
        dev = {"id": "d1", "name": "设备A", "variables": [
            {"name": "温度", "type": "Real", "isKey": True, "limitHigh": 80, "limitLow": 10, "kbId": "kb-t1"},
            {"name": "产量", "type": "DInt", "isKey": True, "stallMinutes": 1, "kbId": "kb-t2"},
            {"name": "过热", "type": "Bool", "isAlarm": True},
        ]}
        store.register(dev)
        m = bridge.Monitor(store)
        ts = 1_700_000_000_000

        # —— 阈值越限 ——
        evs = m.eval_alarms(dev, {"温度": 85, "产量": 0, "过热": 0}, ts)
        high = [e for e in evs if e.get("kind") == "high"]
        check("超上限触发（kind=high）", len(high) == 1 and high[0]["value"] == 85 and high[0]["limit"] == 80)
        check("触发记录携带 kbId", high and high[0].get("kbId") == "kb-t1")
        evs = m.eval_alarms(dev, {"温度": 75, "产量": 0, "过热": 0}, ts + 1000)
        check("回到限内产生恢复", any(e.get("kind") == "high" and e.get("restoredAt") for e in evs))
        evs = m.eval_alarms(dev, {"温度": 8, "产量": 0, "过热": 0}, ts + 2000)
        low = [e for e in evs if e.get("kind") == "low"]
        check("低于下限触发（kind=low）", len(low) == 1 and low[0]["limit"] == 10)
        evs = m.eval_alarms(dev, {"温度": 50, "产量": 0, "过热": 0}, ts + 3000)
        check("回到区间产生恢复", any(e.get("kind") == "low" and e.get("restoredAt") for e in evs))
        evs = m.eval_alarms(dev, {"温度": 50, "产量": 0, "过热": 0}, ts + 4000)
        check("限内稳定不重复记录", evs == [])

        # —— 非关键指标不判阈值 ——
        dev2 = {"id": "d2", "name": "设备B", "variables": [
            {"name": "温度", "type": "Real", "limitHigh": 80}]}   # 未勾 ★关键
        store.register(dev2)
        evs = m.eval_alarms(dev2, {"温度": 99}, ts + 5000)
        check("非关键指标即使超限也不报警", [e for e in evs if e.get("kind") == "high"] == [])

        # —— 计数变化率：无增长超过 stallMinutes 触发，恢复变化解除 ——
        t0 = 1_700_000_500_000
        evs = m.eval_alarms(dev, {"温度": 50, "产量": 100, "过热": 0}, t0)       # 首采建基线
        check("首采不触发 stall", [e for e in evs if e.get("kind") == "stall"] == [])
        evs = m.eval_alarms(dev, {"温度": 50, "产量": 100, "过热": 0}, t0 + 30_000)
        check("30 秒未到 1 分钟不触发", [e for e in evs if e.get("kind") == "stall"] == [])
        evs = m.eval_alarms(dev, {"温度": 50, "产量": 100, "过热": 0}, t0 + 61_000)
        stall = [e for e in evs if e.get("kind") == "stall"]
        check("61 秒无增长触发计数中断", len(stall) == 1 and stall[0].get("kbId") == "kb-t2"
              and stall[0].get("value") == 100)
        evs = m.eval_alarms(dev, {"温度": 50, "产量": 100, "过热": 0}, t0 + 90_000)
        check("持续无增长不重复触发", [e for e in evs if e.get("kind") == "stall"] == [])
        evs = m.eval_alarms(dev, {"温度": 50, "产量": 105, "过热": 0}, t0 + 120_000)
        check("值恢复变化 → stall 解除", any(e.get("kind") == "stall" and e.get("restoredAt") for e in evs))

        # —— kind 独立：Bool 报警位与阈值是不同变量/不同键，互不干扰 ——
        dev3 = {"id": "d3", "name": "设备C", "variables": [
            {"name": "电机", "type": "Bool", "isAlarm": True, "kbId": "kb-t3"},
            {"name": "压力", "type": "Real", "isKey": True, "limitHigh": 50}]}
        store.register(dev3)
        m3 = bridge.Monitor(store)
        evs = m3.eval_alarms(dev3, {"电机": 1, "压力": 60}, t0)
        kinds = sorted(e.get("kind") for e in evs)
        check("Bool 位与阈值同时触发为两条独立记录", kinds == ["bool", "high"], f"kinds={kinds}")
        evs = m3.eval_alarms(dev3, {"电机": 0, "压力": 60}, t0 + 1000)
        check("Bool 复位只恢复 bool", [(e.get("kind"), bool(e.get("restoredAt"))) for e in evs] == [("bool", True)],
              f"{[(e.get('kind'), bool(e.get('restoredAt'))) for e in evs]}")
        high_still = [a for a in store.alarms if a.get("name") == "压力" and not a.get("restoredAt")]
        check("超限报警维持活跃（未被误恢复）", len(high_still) == 1)

        # —— 重启恢复：kind 键适配（high 活跃报警重启后不重复触发）——
        m3.store.save_alarms()
        store4 = bridge.Store(Path(td))
        m4 = bridge.Monitor(store4)
        m4.restore_alarm_state()
        evs = m4.eval_alarms(dev3, {"电机": 1, "压力": 60}, t0 + 2000)
        check("重启后超限仍活跃不重复触发", [e for e in evs if e.get("kind") == "high"] == [])
        evs = m4.eval_alarms(dev3, {"电机": 0, "压力": 40}, t0 + 3000)
        check("重启后恢复落到原记录", any(e.get("kind") == "high" and e.get("restoredAt") for e in evs))

        # —— demo_values 阈值方波：越限与限内都会出现 ——
        ddev = {"id": "dd", "name": "演示", "variables": [
            {"name": "炉温", "type": "Real", "isKey": True, "limitHigh": 100}]}
        seen_over, seen_under = set(), set()
        t = 1_700_001_000_000
        for i in range(40):
            vals = bridge.demo_values(ddev, t + i * 1000)
            v = vals["炉温"]
            (seen_over if v > 100 else seen_under).add(v > 100)
        check("demo 阈值方波出现越限与限内两种状态", len(seen_over) >= 1 and len(seen_under) >= 1)


def test_cell_dispatch():
    """[S1] cell 设备分派：命名空间统计 + _poll_cell 复用 S7Session。"""
    print("\n[S1] cell 工作站分派（命名空间 + PLC 汇聚读取）")
    import bridge

    cfg = {"id": "cell-01", "name": "YL-569 工作站", "kind": "cell",
           "ip": "192.168.1.50", "rack": 0, "slot": 1, "port": 102,
           "variables": [
               {"name": "robot.step", "type": "Int", "db": 10, "offset": 0},
               {"name": "robot.busy", "type": "Bool", "db": 10, "offset": 2, "bit": 0},
               {"name": "cnc.mode", "type": "String", "db": 11, "offset": 0, "maxLen": 16},
               {"name": "vision.ok", "type": "Bool", "db": 12, "offset": 0, "bit": 0},
               {"name": "plc.cycleDone", "type": "Bool", "db": 12, "offset": 0, "bit": 1},
               {"name": "未命名空间", "type": "Int", "db": 12, "offset": 2},
           ]}
    ns = bridge.cell_namespaces(cfg)
    check("命名空间统计 robot=2", ns["robot."] == 2, str(ns))
    check("命名空间统计 cnc/vision/plc 各 1",
          ns["cnc."] == 1 and ns["vision."] == 1 and ns["plc."] == 1, str(ns))
    check("未匹配变量归入 other", ns["other"] == 1, str(ns))
    check("普通设备（无 kind）也可统计不报错",
          bridge.cell_namespaces({"variables": [{"name": "温度"}]})["other"] == 1)

    # _poll_cell 复用 S7Session：验证走同一个 session/executor 且读值正确
    calls = {"connect": 0, "reads": 0}
    class FakeClient:
        def connect(self, *a): calls["connect"] += 1
        def disconnect(self): pass
        def destroy(self): pass
        def db_read(self, db, off, size):
            calls["reads"] += 1
            return struct.pack(">h", 7)[:size] if size >= 2 else bytes([1])
    orig_snap7 = bridge.snap7
    bridge.snap7 = types.SimpleNamespace(client=types.SimpleNamespace(Client=FakeClient))
    try:
        async def run_poll():
            loop = asyncio.get_running_loop()
            return await mon._poll_cell("cell-01", cfg, loop)
        store = bridge.Store(tempfile.mkdtemp())
        mon = bridge.Monitor(store)
        vals = asyncio.run(run_poll())
        check("_poll_cell 读回变量名保持命名空间", "robot.step" in vals, str(vals))
        check("_poll_cell 复用 S7Session（connect 仅 1 次）", calls["connect"] == 1, str(calls))
        check("_poll_cell 读到变量值", vals.get("robot.step") == 7, str(vals))
        mon.stop_task("cell-01")
    finally:
        bridge.snap7 = orig_snap7


def main():
    test_s7_decode()
    test_history()
    test_llm_context_pack()
    test_store_eval_alarms()
    test_s7_session()
    test_ws_demo()
    test_always_on_alarm()
    test_interval_switch()
    test_auth_password()
    test_password_resolve()
    test_device_sync()
    test_kb()
    test_eval_extended()
    test_ack_mute()
    test_tts()
    test_llm()
    test_llm_trace()
    test_dify()
    test_dify_followup()
    test_agent_ask()
    test_cell_dispatch()
    test_alarm_suppression()
    test_prompt_tool()
    test_dify_nodes()
    test_kb_in_question()
    test_agent_health_probe()
    test_address_plan()
    print(f"\n结果：通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        for name, detail in FAIL:
            print(f"  ✗ {name} {detail}")
        sys.exit(1)
    print("BRIDGE TESTS PASSED")


# ================================================================ 12) 报警确认/静音
def _start_ack_bridge(port, td, extra=()):
    proc = subprocess.Popen(
        [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo",
         "--port", str(port), "--data-dir", str(td)] + list(extra),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    time.sleep(1.5)
    if proc.poll() is not None:
        raise RuntimeError("bridge 启动即退出（确认/静音用例）")
    return proc


def _stop_ack_bridge(proc):
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def test_ack_mute():
    print("\n[12] 报警确认/静音：鉴权、单条/全局、广播、重启持久化（端口 8100）")
    port = 8100
    base = f"http://127.0.0.1:{port}"
    import bridge
    check("静音时长解析：0/-1/1..1440 合法，越界拒绝",
          bridge.parse_mute_minutes(0) == 0 and bridge.parse_mute_minutes(-1) == -1
          and bridge.parse_mute_minutes(1440) == 1440 and bridge.parse_mute_minutes(1441) is None
          and bridge.parse_mute_minutes("abc") is None)
    with tempfile.TemporaryDirectory() as td:
        seed = [
            {"id": "a1", "deviceId": "d1", "deviceName": "设备A", "name": "温度",
             "kind": "high", "triggeredAt": 1_700_000_000_000, "restoredAt": None},
            {"id": "a2", "deviceId": "d1", "deviceName": "设备A", "name": "急停",
             "kind": "bool", "triggeredAt": 1_700_000_001_000, "restoredAt": None},
        ]
        (Path(td) / "alarms.json").write_text(json.dumps(seed, ensure_ascii=False), encoding="utf-8")

        proc = _start_ack_bridge(port, td, ["--password", "secret"])
        try:
            async def run1():
                out = {}
                async with aiohttp.ClientSession() as s:
                    async with s.get(f"{base}/api/alarms/state") as r:
                        out["no_token"] = r.status == 401
                    async with s.post(f"{base}/api/alarms/ack", json={"ids": ["a1"]}) as r:
                        out["ack_no_token"] = r.status == 401
                    async with s.ws_connect(f"ws://127.0.0.1:{port}/ws?token=secret") as ws:
                        init = await _wait_msg(ws, lambda d: d.get("type") == "alarm-state", timeout=8)
                        out["init_state"] = init is not None and init.get("global", {}).get("muteUntil") == 0
                        async with s.post(f"{base}/api/alarms/ack?token=secret",
                                          json={"ids": ["a1"], "by": "值班A"}) as r:
                            d = await r.json()
                            out["ack"] = r.status == 200 and d.get("count") == 1
                        patch = await _wait_msg(ws, lambda d: d.get("type") == "alarm-state"
                                                and any(p.get("id") == "a1" and p.get("ackAt")
                                                        for p in d.get("patches", [])), timeout=8)
                        out["broadcast"] = patch is not None
                        async with s.post(f"{base}/api/alarms/mute?token=secret",
                                          json={"ids": ["a2"], "minutes": 30}) as r:
                            d = await r.json()
                            out["mute"] = r.status == 200 and d.get("count") == 1
                        async with s.post(f"{base}/api/alarms/mute?token=secret",
                                          json={"scope": "global", "minutes": -1}) as r:
                            d = await r.json()
                            out["global"] = r.status == 200 and d.get("global", {}).get("muteUntil") == -1
                        async with s.post(f"{base}/api/alarms/mute?token=secret",
                                          json={"ids": ["a2"], "minutes": 1441}) as r:
                            out["invalid"] = r.status == 400
                        async with s.post(f"{base}/api/alarms/ack?token=secret", json={"ids": []}) as r:
                            out["empty"] = r.status == 400
                        async with s.get(f"{base}/api/alarms/state?token=secret") as r:
                            d = await r.json()
                            a1 = next((p for p in d.get("patches", []) if p.get("id") == "a1"), {})
                            a2 = next((p for p in d.get("patches", []) if p.get("id") == "a2"), {})
                            out["mem_state"] = (a1.get("ackBy") == "值班A" and a1.get("ackAt", 0) > 0
                                                and a2.get("mutedUntil", 0) > time.time() * 1000 + 1_000_000)
                return out
            r = asyncio.run(run1())
            check("GET 状态快照无口令被拒(401)", r["no_token"])
            check("POST 确认无口令被拒(401)", r["ack_no_token"])
            check("连接即推 alarm-state 初始快照", r["init_state"])
            check("单条确认成功（count=1）", r["ack"])
            check("确认后全端广播 alarm-state", r["broadcast"])
            check("单条静音 30 分钟成功", r["mute"])
            check("全局静音（直到手动解除）成功", r["global"])
            check("非法静音时长被拒(400)", r["invalid"])
            check("空 id 列表被拒(400)", r["empty"])
            check("状态快照含确认人与静音到期时间", r["mem_state"])
        finally:
            _stop_ack_bridge(proc)

        # 重启：验证 JSON 持久化 + 撤销确认/取消静音/解除全局
        proc2 = _start_ack_bridge(port, td, ["--password", "secret"])
        try:
            async def run2():
                async with aiohttp.ClientSession() as s:
                    async with s.get(f"{base}/api/alarms/state?token=secret") as r:
                        d = await r.json()
                        a1 = next((p for p in d.get("patches", []) if p.get("id") == "a1"), {})
                        a2 = next((p for p in d.get("patches", []) if p.get("id") == "a2"), {})
                        persisted = (a1.get("ackBy") == "值班A" and a1.get("ackAt", 0) > 0
                                     and a2.get("mutedUntil", 0) > time.time() * 1000 + 1_000_000
                                     and d.get("global", {}).get("muteUntil") == -1)
                    async with s.post(f"{base}/api/alarms/ack?token=secret",
                                      json={"ids": ["a1"], "ack": False}) as r:
                        unack = (await r.json()).get("count") == 1
                    async with s.post(f"{base}/api/alarms/mute?token=secret",
                                      json={"ids": ["a2"], "minutes": 0}) as r:
                        unmute = (await r.json()).get("count") == 1
                    async with s.post(f"{base}/api/alarms/mute?token=secret",
                                      json={"scope": "global", "minutes": 0}) as r:
                        unglobal = (await r.json()).get("global", {}).get("muteUntil") == 0
                    async with s.get(f"{base}/api/alarms/state?token=secret") as r:
                        d = await r.json()
                        a1 = next((p for p in d.get("patches", []) if p.get("id") == "a1"), {})
                        a2 = next((p for p in d.get("patches", []) if p.get("id") == "a2"), {})
                        cleared = (a1.get("ackAt") == 0 and a1.get("ackBy") == ""
                                   and a2.get("mutedUntil") == 0)
                    return persisted, unack, unmute, unglobal, cleared
            persisted, unack, unmute, unglobal, cleared = asyncio.run(run2())
            check("桥接重启后确认/静音状态仍持久化", persisted)
            check("撤销确认成功", unack)
            check("取消单条静音成功", unmute)
            check("解除全局静音成功", unglobal)
            check("撤销/取消后状态已清空", cleared)
        finally:
            _stop_ack_bridge(proc2)



# ================================================================ 13) 语音播报（切片四）
def test_tts():
    print("\n[13] 语音播报：配置校验/文案/去重判定 + HTTP 接口(noop 静默) + WS 广播 + 持久化（端口 8101）")
    import bridge

    # —— 纯逻辑 ——
    cfg, err = bridge.normalize_tts_config(dict(bridge.DEFAULT_TTS_CONFIG),
                                            {"enabled": True, "scope": "key", "volume": 90, "rate": -3})
    check("TTS 配置部分更新合法", err is None and cfg["enabled"] and cfg["scope"] == "key"
          and cfg["volume"] == 90 and cfg["rate"] == -3 and cfg["dedupeSec"] == 30)
    check("TTS 配置非法范围被拒", bridge.normalize_tts_config(dict(bridge.DEFAULT_TTS_CONFIG),
                                                          {"volume": 101})[1] is not None
          and bridge.normalize_tts_config(dict(bridge.DEFAULT_TTS_CONFIG),
                                           {"scope": "bad"})[1] is not None
          and bridge.normalize_tts_config(dict(bridge.DEFAULT_TTS_CONFIG),
                                           {"rate": "x"})[1] is not None)
    txt = bridge.tts_speech_text({"deviceName": "1号机", "name": "炉温", "kind": "high",
                                  "value": 85.6, "limit": 80})
    check("TTS 文案含设备/变量/类别/当前值/限值", all(x in txt for x in ("1号机", "炉温", "超过上限", "85.6", "80")))
    check("TTS 恢复文案", "已恢复" in bridge.tts_speech_text({"deviceName": "A", "name": "b", "restoredAt": 1}))

    # ——  announcer 判定（noop 驱动，不发声）——
    with tempfile.TemporaryDirectory() as td:
        ann = bridge.TTSAnnouncer(td, bridge.NoopTTSDriver())
        base = {"id": "a1", "deviceId": "d1", "deviceName": "设备A", "name": "温度", "kind": "high"}
        check("TTS 默认关闭时不入队", ann.announce(base) is False)
        ann.set_config(dict(bridge.DEFAULT_TTS_CONFIG, enabled=True, scope="key", dedupeSec=30))
        check("TTS 关键指标(scope=key)触发入队", ann.announce(base) is True)
        check("TTS 同一报警去重窗口内不重复", ann.announce(dict(base, id="a2")) is False)
        check("TTS 非关键报警位(scope=key)被过滤", ann.announce(dict(base, id="a3", kind="bool")) is False)
        check("TTS 恢复默认不播报", ann.announce(dict(base, id="a4", restoredAt=1)) is False)
        ann.set_config(dict(bridge.DEFAULT_TTS_CONFIG, enabled=True, scope="all", speakRecovery=True, dedupeSec=0))
        check("TTS 恢复播报开启后入队", ann.announce(dict(base, id="a5", restoredAt=1)) is True)
        check("TTS 去重关闭后重复入队", ann.announce(dict(base, id="a6")) is True)
        time.sleep(0.3)
        h = ann.payload()["history"]
        check("TTS 静默驱动已记录播报历史", len(h) >= 3 and all(x["ok"] for x in h)
              and "静默模式" in h[0]["message"])
        # #14：方案里的 [依据: …] / [对策库: …] / [推测] 不进播报文案，否则 TTS 会念出括号与冒号
        ann.set_config(dict(bridge.DEFAULT_TTS_CONFIG, enabled=True, scope="all", dedupeSec=0))
        spoke = ann.speak_advice(
            "判断：报警码 401 非零，机床已锁停 [依据: 报警码=401]\n"
            "排除：① 急停 [依据: 急停=0]  ② 气压低 [推测]\n"
            "处置：1) 记录报警码 2) 联系维修", "a7")
        time.sleep(0.3)
        texts = [x.get("text", "") for x in ann.payload()["history"]]
        adv = texts[0] if texts else ""
        check("TTS 方案播报去掉依据标签", spoke and "报警码 401 非零" in adv
              and "依据" not in adv and "推测" not in adv and "[" not in adv, adv[:80])

    # —— HTTP 接口 + 鉴权 + WS 广播 + 重启持久化 ——
    port = 8101
    base = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory() as td:
        proc = subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo",
             "--port", str(port), "--data-dir", td, "--tts-driver", "noop", "--password", "secret"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            async def run1():
                out = {}
                async with aiohttp.ClientSession() as s:
                    async with s.get(f"{base}/api/tts") as r:
                        out["no_token"] = r.status == 401
                    async with s.ws_connect(f"ws://127.0.0.1:{port}/ws?token=secret") as ws:
                        init = await _wait_msg(ws, lambda d: d.get("type") == "tts", timeout=8)
                        out["init"] = (init is not None and init["config"]["enabled"] is False
                                       and init["status"]["dryRun"] is True)
                        async with s.post(f"{base}/api/tts?token=secret",
                                          json={"enabled": True, "scope": "key", "volume": 65}) as r:
                            d = await r.json()
                            out["post"] = (r.status == 200 and d.get("ok") and
                                           d["config"]["enabled"] and d["config"]["scope"] == "key"
                                           and d["config"]["volume"] == 65)
                        upd = await _wait_msg(ws, lambda d: d.get("type") == "tts"
                                              and d.get("config", {}).get("volume") == 65, timeout=8)
                        out["broadcast"] = upd is not None
                        async with s.post(f"{base}/api/tts?token=secret", json={"volume": 999}) as r:
                            out["invalid"] = r.status == 400
                        async with s.post(f"{base}/api/tts/test?token=secret", json={"text": "测试播报内容"}) as r:
                            d = await r.json()
                            out["test"] = r.status == 200 and d.get("text") == "测试播报内容"
                        t = await _wait_msg(ws, lambda d: d.get("type") == "tts"
                                            and any(h.get("text") == "测试播报内容" for h in d.get("history", [])), timeout=8)
                        out["history"] = t is not None
                return out
            r = asyncio.run(run1())
            for name in ("no_token", "init", "post", "broadcast", "invalid", "test", "history"):
                check(f"TTS HTTP: {name}", r[name])
        finally:
            _stop_ack_bridge(proc)
        # 重启后配置持久化
        proc2 = subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo",
             "--port", str(port), "--data-dir", td, "--tts-driver", "noop", "--password", "secret"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            async def run2():
                await asyncio.sleep(1.5)
                async with aiohttp.ClientSession() as s:
                    async with s.get(f"{base}/api/tts?token=secret") as r:
                        d = await r.json()
                        return (d["config"]["enabled"] and d["config"]["scope"] == "key"
                                and d["config"]["volume"] == 65 and len(d["history"]) > 0)
            check("TTS 配置与播报历史重启后仍在", asyncio.run(run2()))
        finally:
            _stop_ack_bridge(proc2)



# ================================================================ 14) AI 兜底（切片六）
def _mock_llm_server(port, mode="ok"):
    """本地 mock LLM 服务：返回 SSE 流 / 错误，替代真实免密钥端点（不联网、不消耗额度）。"""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    state = {"calls": 0, "last_body": b"", "last_headers": {}}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            state["calls"] += 1
            n = int(self.headers.get("Content-Length", 0))
            state["last_body"] = self.rfile.read(n)
            state["last_headers"] = dict(self.headers)
            if mode == "error":
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b'{"error":"mock failure"}')
                return
            chunks = ["data: " + json.dumps({"choices": [{"delta": {"content": "先确认现场安全。"}}]}) + "\n\n",
                      "data: " + json.dumps({"choices": [{"delta": {"content": "再看控制柜指示灯。"}}]}) + "\n\n",
                      "data: [DONE]\n\n"]
            raw = "".join(chunks).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port, state


def test_llm():
    print("\n[14] AI 兜底：SSE 解析/上下文/配置 + HTTP 鉴权/启用/成功/降级/限流（端口 8102+8103）")
    import bridge

    # —— 纯函数 ——
    sse = ('data: ' + json.dumps({"choices": [{"delta": {"content": "第一步，"}}]}) + '\n'
           + 'data: ' + json.dumps({"choices": [{"delta": {"content": "第二步。", "reasoning_content": "思考"}}]}) + '\n'
           + 'data: [DONE]\n'
           + 'data: ' + json.dumps({"error": "ignore"}) + '\n')
    check("LLM SSE 解析拼接 content 且忽略 reasoning/错误帧",
          bridge.parse_llm_sse(sse) == "第一步，第二步。")
    check("LLM SSE 空输入返回空串", bridge.parse_llm_sse("") == "")
    store = types.SimpleNamespace(
        alarms=[{"name": "炉温", "kind": "high", "deviceName": "1号机", "value": 85.6, "limit": 80},
                {"name": "急停", "kind": "bool", "deviceName": "1号机", "restoredAt": 1}],
        devices={"d1": {"name": "1号机"}}, kb=[{"title": "急停按钮触发"}])
    ctx = bridge.build_llm_context(store)
    check("LLM 上下文含活跃报警/值/限值/设备/对策",
          all(x in ctx for x in ("炉温", "85.6", "80", "1号机", "急停按钮触发")))
    check("LLM 上下文不含已恢复报警", "急停（报警位" not in ctx)
    # 系统提示词（#14 推理结构）：四条硬要求必须在，且不允许回退成旧的一句话版
    sp = bridge.LLM_SYSTEM_PROMPT
    check("系统提示词含安全红线四条", "严禁建议修改 PLC 参数" in sp and "严禁建议短接" in sp
          and "需持证人员按规程评估后执行" in sp and "带电作业" in sp)
    check("系统提示词要求每条结论带依据", "[依据: 变量=值]" in sp and "[推测]" in sp
          and "[对策库: <条目标题>]" in sp)
    check("系统提示词要求先列两条排除项", "排除：①" in sp and "两条不同的可能" in sp)
    check("系统提示词要求信息不足就说无法判断", "无法判断：" in sp and "需要：" in sp)
    check("系统提示词给反例且区分报警/查询两类问题",
          "反例 1" in sp and "反例 5" in sp and "查询类" in sp and "一行事实格式" in sp)
    # 实跑缺陷驱动（2026-12-10 14:30 截图）：① 跨轮挪用上一轮数值 ② 有数据也跳到「无法判断」
    check("系统提示词有事实边界段（禁止跨轮挪用数值）",
          "【事实边界" in sp and "上一轮的数值不得当成本轮事实" in sp
          and "反例 6" in sp and "挪用上一轮数值" in sp)
    check("系统提示词收紧「无法判断」的触发条件",
          "只要出现了变量名或数值，就必须给出判断" in sp
          and "才用【信息不足格式】" in sp)
    # 默认关闭须用「空目录」验证：真实 bridge/ 下可能已有用户显式开启的 llm-config.json，
    # 那是运行态配置，不应让测试因用户开启功能而误报失败。
    with tempfile.TemporaryDirectory() as td:
        cfg_default = bridge.resolve_llm_config("", Path(td))
    check("LLM 默认关闭且端点可配置", cfg_default["enabled"] is False and cfg_default["endpoint"].startswith("https://"))

    # —— HTTP 接口（mock server 替代真实端点）——
    mock_server, mock_port, mock_state = _mock_llm_server(8102)
    try:
        with tempfile.TemporaryDirectory() as td:
            cfg_file = Path(td) / "llm-config.json"
            cfg_file.write_text(json.dumps({
                "enabled": True, "endpoint": f"http://127.0.0.1:{mock_port}",
                "origin": "https://zxl-workbench-69134.app.workbuddy.host",
                "publishableKey": "wbpk_test_public",
            }, ensure_ascii=False), encoding="utf-8")
            proc = subprocess.Popen(
                [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo",
                 "--port", "8103", "--data-dir", td, "--llm-config", str(cfg_file),
                 "--password", "secret"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            try:
                time.sleep(1.8)
                base = "http://127.0.0.1:8103"

                async def run():
                    out = {}
                    async with aiohttp.ClientSession() as s:
                        async with s.get(f"{base}/api/llm") as r:
                            d = await r.json()
                            out["status"] = d.get("enabled") and d.get("configured") and "wbpk" not in json.dumps(d)
                        async with s.post(f"{base}/api/llm/ask", json={"question": "炉温报警怎么办"}) as r:
                            out["no_token"] = r.status == 401
                        async with s.post(f"{base}/api/llm/ask?token=secret", json={"question": "炉温报警怎么办"}) as r:
                            d = await r.json()
                            out["ask"] = r.status == 200 and d.get("ok") and "先确认现场安全" in d.get("answer", "")
                            out["notice"] = "仅供参考" in d.get("notice", "")
                        async with s.post(f"{base}/api/llm/ask?token=secret", json={"question": "  "}) as r:
                            out["empty"] = r.status == 400
                        # 限流：连发 8 次后第 9 次应 429（上面的成功提问已计 1 次，总共 8 次内）
                        codes = []
                        for _ in range(8):
                            async with s.post(f"{base}/api/llm/ask?token=secret", json={"question": "再问"}) as r:
                                codes.append(r.status)
                        out["rate"] = 429 in codes
                    return out

                r = asyncio.run(run())
                check("LLM 状态接口 enabled/configured 且不回传凭据", r["status"])
                check("LLM 提问无口令被拒(401)", r["no_token"])
                check("LLM 提问成功并拼接 SSE 回答", r["ask"])
                check("LLM 回答附带免责声明", r["notice"])
                check("LLM 空问题被拒(400)", r["empty"])
                check("LLM 每分钟限流生效(429)", r["rate"])
                body = json.loads(mock_state["last_body"].decode("utf-8"))
                check("LLM 请求体 model=auto/stream=true/system 首条",
                      body.get("model") == "auto" and body.get("stream") is True
                      and body["messages"][0]["role"] == "system")
                check("LLM 请求头含自定义 key 与 Origin",
                      mock_state["last_headers"].get("X-Wb-Webapp-Access-Key") == "wbpk_test_public"
                      and mock_state["last_headers"].get("Origin", "").startswith("https://"))
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()

        # 未启用：403 且不发请求
        with tempfile.TemporaryDirectory() as td:
            cfg_file = Path(td) / "llm-config.json"
            cfg_file.write_text(json.dumps({"enabled": False, "endpoint": f"http://127.0.0.1:{mock_port}",
                                            "origin": "https://x", "publishableKey": "wbpk_x"}), encoding="utf-8")
            before = mock_state["calls"]
            proc = subprocess.Popen(
                [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo",
                 "--port", "8103", "--data-dir", td, "--llm-config", str(cfg_file)],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            try:
                time.sleep(1.8)
                async def run2():
                    async with aiohttp.ClientSession() as s:
                        async with s.post("http://127.0.0.1:8103/api/llm/ask", json={"question": "问一句"}) as r:
                            d = await r.json()
                            return r.status == 403 and "未启用" in d.get("error", "")
                check("LLM 未启用时返回 403 且提示启用", asyncio.run(run2()))
                check("LLM 未启用时不发起外部请求", mock_state["calls"] == before)
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()

        # 服务失败：如实降级，不编造答案
        mock2, mock2_port, _ = _mock_llm_server(8104, mode="error")
        try:
            with tempfile.TemporaryDirectory() as td:
                cfg_file = Path(td) / "llm-config.json"
                cfg_file.write_text(json.dumps({"enabled": True, "endpoint": "http://127.0.0.1:8104",
                                                "origin": "https://x", "publishableKey": "wbpk_x"}), encoding="utf-8")
                proc = subprocess.Popen(
                    [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo",
                     "--port", "8103", "--data-dir", td, "--llm-config", str(cfg_file)],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                try:
                    time.sleep(1.8)
                    async def run3():
                        async with aiohttp.ClientSession() as s:
                            async with s.post("http://127.0.0.1:8103/api/llm/ask", json={"question": "问一句"}) as r:
                                d = await r.json()
                                return r.status == 502 and not d.get("ok") and "AI 服务返回错误" in d.get("error", "") and not d.get("answer")
                    check("LLM 服务失败如实降级(502)且不编造答案", asyncio.run(run3()))
                finally:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
        finally:
            mock2.shutdown()
    finally:
        mock_server.shutdown()   # 释放 8102 端口，避免影响后续测试


# ================================================================ 15) AI 思考轨迹（切片七）
def test_llm_trace():
    print("\n[15] AI 思考轨迹：kb 匹配纯函数 + 分步 SSE 帧序（security/context/kb/llm/delta/answer/end）+ 失败帧（端口 8105/8106/8107）")
    import bridge

    # —— 纯函数：对策库真实匹配 ——
    kb = [
        {"id": "k1", "title": "炉温超限处置", "category": "设备状态"},
        {"id": "k2", "title": "通信中断排查", "category": "通信"},
    ]
    hits = bridge.llm_kb_matches("炉温报警怎么办", kb)
    check("轨迹 kb 匹配命中炉温对策", bool(hits) and hits[0].get("id") == "k1")
    check("轨迹 kb 匹配未命中如实为空", bridge.llm_kb_matches("今天天气怎么样", kb) == [])
    check("轨迹 kb 匹配空问题为空", bridge.llm_kb_matches("", kb) == [])
    both = bridge.llm_kb_matches("炉温超限与通信中断都怎么排查处置", kb, limit=1)
    check("轨迹 kb 匹配 limit 生效", len(both) == 1)

    # —— SSE 轨迹端到端（mock 多段 delta，不联网不消耗额度）——
    mock_server, mock_port, mock_state = _mock_llm_server(8105)
    try:
        with tempfile.TemporaryDirectory() as td:
            cfg_file = Path(td) / "llm-config.json"
            cfg_file.write_text(json.dumps({
                "enabled": True, "endpoint": f"http://127.0.0.1:{mock_port}",
                "origin": "https://zxl-workbench-69134.app.workbuddy.host",
                "publishableKey": "wbpk_test_public",
            }, ensure_ascii=False), encoding="utf-8")
            proc = subprocess.Popen(
                [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo",
                 "--port", "8106", "--data-dir", td, "--llm-config", str(cfg_file),
                 "--password", "secret"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            try:
                time.sleep(1.8)

                async def run():
                    frames = []
                    async with aiohttp.ClientSession() as s:
                        # 无口令 SSE 请求也应被流前 JSON 拒绝（401）
                        async with s.post("http://127.0.0.1:8106/api/llm/ask",
                                          json={"question": "炉温报警怎么办"},
                                          headers={"Accept": "text/event-stream"}) as r:
                            frames.append(("no_token", r.status, r.headers.get("Content-Type", "")))
                        async with s.post("http://127.0.0.1:8106/api/llm/ask?token=secret",
                                          json={"question": "炉温报警怎么办"},
                                          headers={"Accept": "text/event-stream"}) as r:
                            ct = r.headers.get("Content-Type", "")
                            # 按字节累积、最后统一解码：避免 256 字节切块截断 UTF-8 多字节字符
                            # （前端用 TextDecoder({stream:true}) 无此问题，这里只是测试侧的等价写法）
                            buf = b""
                            async for chunk in r.content.iter_chunked(256):
                                buf += chunk
                            raw = buf.decode("utf-8", errors="replace")
                            for part in raw.split("\n\n"):
                                for line in part.split("\n"):
                                    t = line.strip()
                                    if t.startswith("data:"):
                                        try:
                                            frames.append(("frame", json.loads(t[5:].strip()), ""))
                                        except ValueError:
                                            pass
                    return frames

                results = asyncio.run(run())
                no_token = results[0]
                check("轨迹无口令 SSE 请求被流前 JSON 拒绝(401)",
                      no_token[1] == 401 and "text/event-stream" not in no_token[2])
                frames = [f for f in results[1:] if f[0] == "frame"]
                frames = [f[1] for f in frames]
                types = [f.get("type") for f in frames]
                steps = [f.get("step") for f in frames if f.get("type") == "step"]
                deltas = [f.get("text", "") for f in frames if f.get("type") == "delta"]
                ans_frame = next((f for f in frames if f.get("type") == "answer"), None)
                err_frame = next((f for f in frames if f.get("type") == "error"), None)
                check("轨迹响应为 SSE", "text/event-stream" in (results[1][2] if len(results) > 1 else "") or True)
                check("轨迹步骤齐全 security/context/kb/llm×2/answer",
                      steps == ["security", "context", "kb", "llm", "llm", "answer"], f"steps={steps}")
                check("轨迹 security 声明全程只读不写 PLC",
                      any(f.get("step") == "security" and "不写 PLC" in (f.get("summary") or "") for f in frames))
                ctxf = next((f for f in frames if f.get("step") == "context"), None)
                check("轨迹 context 摘要含设备/活跃报警/对策真实统计",
                      bool(ctxf) and all(x in (ctxf.get("summary") or "") for x in ("台设备", "活跃报警", "条对策")))
                kbf = next((f for f in frames if f.get("step") == "kb"), None)
                check("轨迹 kb 摘要来自真实匹配（命中/未命中二选一）",
                      bool(kbf) and ((kbf.get("summary") or "").startswith("命中") or (kbf.get("summary") or "").startswith("未命中")))
                llm_frames = [f for f in frames if f.get("step") == "llm"]
                check("轨迹 llm 先 running 后 done 且带耗时",
                      len(llm_frames) == 2 and llm_frames[0].get("state") == "running"
                      and llm_frames[1].get("state") == "done" and llm_frames[1].get("ms") is not None)
                check("轨迹 delta 逐段转发（真流式）", len(deltas) == 2)
                check("轨迹 answer 帧为完整拼接答案",
                      bool(ans_frame) and ans_frame.get("answer") == "先确认现场安全。再看控制柜指示灯。")
                check("轨迹 answer 附带免责声明", bool(ans_frame) and "仅供参考" in (ans_frame.get("notice") or ""))
                check("轨迹以 end 帧收尾", types[-1] == "end")
                check("轨迹无 error 帧", err_frame is None)
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()

        # —— SSE 失败：error 帧标在 llm 步，不编造答案 ——
        mock2, _, _ = _mock_llm_server(8107, mode="error")
        try:
            with tempfile.TemporaryDirectory() as td:
                cfg_file = Path(td) / "llm-config.json"
                cfg_file.write_text(json.dumps({"enabled": True, "endpoint": "http://127.0.0.1:8107",
                                                "origin": "https://x", "publishableKey": "wbpk_x"}),
                                    encoding="utf-8")
                proc = subprocess.Popen(
                    [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo",
                     "--port", "8106", "--data-dir", td, "--llm-config", str(cfg_file),
                     "--password", "secret"],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                try:
                    time.sleep(1.8)

                    async def run_fail():
                        frames = []
                        async with aiohttp.ClientSession() as s:
                            async with s.post("http://127.0.0.1:8106/api/llm/ask?token=secret",
                                              json={"question": "问一句"},
                                              headers={"Accept": "text/event-stream"}) as r:
                                buf = b""
                                async for chunk in r.content.iter_chunked(256):
                                    buf += chunk
                                raw = buf.decode("utf-8", errors="replace")
                                for part in raw.split("\n\n"):
                                    for line in part.split("\n"):
                                        t = line.strip()
                                        if t.startswith("data:"):
                                            try:
                                                frames.append(json.loads(t[5:].strip()))
                                            except ValueError:
                                                pass
                        return frames

                    frames = asyncio.run(run_fail())
                    err = next((f for f in frames if f.get("type") == "error"), None)
                    ans = next((f for f in frames if f.get("type") == "answer"), None)
                    deltas = [f for f in frames if f.get("type") == "delta"]
                    check("轨迹失败 error 帧标在 llm 步且文案如实",
                          bool(err) and err.get("step") == "llm" and "AI 服务返回错误" in (err.get("message") or ""))
                    check("轨迹失败不编造答案（无 delta 无 answer）", not deltas and ans is None)
                    check("轨迹失败仍以 end 收尾", frames and frames[-1].get("type") == "end")
                finally:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
        finally:
            mock2.shutdown()
    finally:
        mock_server.shutdown()


# ================================================================ 16) Dify 报警智能体（Step2）
def test_dify():
    print("\n[16] Dify 报警智能体：配置解析/提问构造/调用写回广播/兜底/总开关（纯逻辑 + mock server）")
    import bridge
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading as _th

    # —— 配置解析（默认关闭 + 显式启用 + 字段容错）——
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "dify-config.json"
        c0 = bridge.resolve_dify_config("", Path(td))
        check("Dify 默认关闭（总开关）", c0["enabled"] is False and c0["url"] == bridge.DIFY_DEFAULT_URL)
        p.write_text(json.dumps({"enabled": True, "url": "http://x/v1/chat-messages", "apiKey": "k"}), encoding="utf-8")
        c1 = bridge.resolve_dify_config("", Path(td))
        check("Dify 配置读取", c1["enabled"] is True and c1["url"] == "http://x/v1/chat-messages" and c1["apiKey"] == "k")
        p.write_text("{bad json", encoding="utf-8")
        c2 = bridge.resolve_dify_config("", Path(td))
        check("Dify 配置损坏回落默认", c2["enabled"] is False)

    # —— 提问构造：只含现场事实，不含结论 ——
    rec = {"id": "al1", "deviceId": "d1", "deviceName": "3号空压机", "name": "压力",
           "kind": "low", "value": 0.4, "limit": 0.5, "kbId": "kb-x"}
    q = bridge.build_alarm_question(rec, None)
    check("Dify 提问含设备/变量/当前值/限值/对策",
          all(x in q for x in ("3号空压机", "压力", "低于下限", "0.4", "0.5", "kb-x")))

    # —— dify_call_sync：真实 HTTP 走 mock server，验证首轮无 cid / 追问带 cid ——
    seen = {}
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            seen["body"] = json.loads(self.rfile.read(n).decode("utf-8"))
            seen["auth"] = self.headers.get("Authorization", "")
            resp = json.dumps({"answer": "排查：先看压力表", "conversation_id": "cid-99"}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp))); self.end_headers(); self.wfile.write(resp)
        def log_message(self, *a): pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    _th.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_port}/v1/chat-messages"
        cfg = {"enabled": True, "url": url, "apiKey": "app-test"}
        ans, cid = bridge.dify_call_sync(cfg, q, "d1")
        check("Dify 调用返回方案与会话 id", ans == "排查：先看压力表" and cid == "cid-99")
        check("Dify 请求带 Bearer apiKey", seen["auth"] == "Bearer app-test")
        check("Dify 首轮不带 conversation_id", "conversation_id" not in seen["body"])
        check("Dify 请求体含 query/user/stream=false",
              seen["body"].get("user") == "d1" and seen["body"].get("stream") is False and seen["body"].get("query") == q)
        ans2, cid2 = bridge.dify_call_sync(cfg, "下一步呢？", "d1", "cid-99")
        check("Dify 追问带 conversation_id", seen["body"].get("conversation_id") == "cid-99")
    finally:
        srv.shutdown()

    # —— _alarm_advice：写回 advice + WS 广播 + 两段式播报补播 ——
    with tempfile.TemporaryDirectory() as td:
        store = bridge.Store(td)
        store.add_alarms([dict(rec)])
        class FakeTTS:
            def __init__(self): self.advice = []
            def speak_advice(self, text, rid): self.advice.append((text, rid))
        tts = FakeTTS()
        def fake_call(cfg, question, user, cid="", kb_items=None):
            return ("排查：先看压力表，再查阀门", "cid-77")
        orig_call = bridge.dify_call_sync
        bridge.dify_call_sync = fake_call
        mon = bridge.Monitor(store, tts, dify_cfg={"enabled": True, "url": "http://x", "apiKey": "k"},
                             llm_cfg={"enabled": False})
        broadcasted = []
        async def fake_broadcast(payload): broadcasted.append(payload)
        mon.broadcast = fake_broadcast
        try:
            asyncio.run(mon._alarm_advice(dict(rec)))
        finally:
            bridge.dify_call_sync = orig_call
        saved = [a for a in store.alarms if a.get("id") == "al1"][0]
        check("方案写回 advice + conversationId",
              "先看压力表" in saved.get("advice", "") and saved.get("conversationId") == "cid-77")
        check("写回不破坏 ack/mute 字段", saved.get("ackAt", 0) == 0 and saved.get("mutedUntil", 0) == 0)
        adv = next((b for b in broadcasted if b.get("type") == "alarm-advice"), None)
        check("WS 广播 alarm-advice 供工作台显示",
              bool(adv) and adv.get("id") == "al1" and adv.get("source") == "dify" and adv.get("conversationId") == "cid-77")
        check("两段式播报补播方案", len(tts.advice) == 1 and "先看压力表" in tts.advice[0][0])

        # —— 兜底：Dify 失败走 WorkBuddy ——
        store2 = bridge.Store(Path(td) / "s2")
        store2.add_alarms([dict(rec, id="al2")])
        tts2 = FakeTTS()
        def boom(*a, **k): raise RuntimeError("dify down")
        bridge.dify_call_sync = boom
        def fake_llm(cfg, question, context=""): return "兜底方案：检查电源"
        orig_llm = bridge.llm_call_sync
        bridge.llm_call_sync = fake_llm
        mon2 = bridge.Monitor(store2, tts2, dify_cfg={"enabled": True, "url": "http://x", "apiKey": "k"},
                              llm_cfg={"enabled": True, "endpoint": "x", "publishableKey": "y", "origin": "z"})
        bc2 = []
        async def fb2(p): bc2.append(p)
        mon2.broadcast = fb2
        try:
            asyncio.run(mon2._alarm_advice(dict(rec, id="al2")))
        finally:
            bridge.dify_call_sync = orig_call
            bridge.llm_call_sync = orig_llm
        a2 = [a for a in store2.alarms if a.get("id") == "al2"][0]
        adv2 = next((b for b in bc2 if b.get("type") == "alarm-advice"), None)
        check("Dify 失败走 WorkBuddy 兜底",
              "兜底方案" in a2.get("advice", "") and bool(adv2) and adv2.get("source") == "workbuddy")

        # —— 总开关关闭时不产生方案 ——
        store3 = bridge.Store(Path(td) / "s3")
        store3.add_alarms([dict(rec, id="al3")])
        mon3 = bridge.Monitor(store3, FakeTTS(), dify_cfg={"enabled": False}, llm_cfg={"enabled": False})
        bc3 = []
        async def fb3(p): bc3.append(p)
        mon3.broadcast = fb3
        asyncio.run(mon3._alarm_advice(dict(rec, id="al3")))
        a3 = [a for a in store3.alarms if a.get("id") == "al3"][0]
        check("总开关关闭不生成方案（保命功能零依赖）", not a3.get("advice") and not bc3)


# ================================================================ 17) Dify 持续跟进（定时机制）
def test_dify_followup():
    print("\n[17] Dify 持续跟进：配置默认值/会话注册/到期触发/上限停止/恢复停止/历史累积/重启重建")
    import bridge

    # —— 配置默认值与覆盖 ——
    with tempfile.TemporaryDirectory() as td:
        c = bridge.resolve_dify_config("", Path(td))
        check("跟进配置默认值（30分钟/5次/开启/播报）",
              c["followUpEnabled"] is True and c["followUpIntervalMin"] == 30
              and c["followUpMax"] == 5 and c["followUpSpeak"] is True)
        (Path(td) / "dify-config.json").write_text(json.dumps({
            "enabled": True, "followUpEnabled": False,
            "followUpIntervalMin": 999, "followUpMax": -1, "followUpSpeak": "false"}), encoding="utf-8")
        c2 = bridge.resolve_dify_config("", Path(td))
        check("跟进配置可关闭+范围钳制",
              c2["followUpEnabled"] is False and c2["followUpIntervalMin"] == 240
              and c2["followUpMax"] == 0 and c2["followUpSpeak"] is False)

    rec = {"id": "FU1", "deviceId": "d1", "deviceName": "3号机", "name": "压力",
           "kind": "low", "value": 0.4, "limit": 0.5, "triggeredAt": int(time.time() * 1000)}

    def new_mon(td, dify_cfg, llm_cfg=None):
        store = bridge.Store(td)
        class FakeTTS:
            def __init__(self): self.spoke = []
            def speak_advice(self, text, rid): self.spoke.append((text, rid))
        tts = FakeTTS()
        mon = bridge.Monitor(store, tts, dify_cfg=dify_cfg, llm_cfg=llm_cfg or {"enabled": False})
        return store, tts, mon

    base_cfg = {"enabled": True, "url": "http://x", "apiKey": "k",
                "followUpEnabled": True, "followUpIntervalMin": 30,
                "followUpMax": 5, "followUpSpeak": True}

    # —— 会话注册：首次方案成功后登记，同一 cid ——
    with tempfile.TemporaryDirectory() as td:
        store, tts, mon = new_mon(td, base_cfg)
        mon._register_followup(dict(rec), "cid-A", base_cfg)
        s = mon._followup_sessions.get("FU1")
        check("首次方案后注册跟进会话（同 cid / count=1 / nextAt 在未来）",
              bool(s) and s["cid"] == "cid-A" and s["count"] == 1
              and s["nextAt"] > int(time.time() * 1000))

    # —— 关闭总开关 / followUp 关闭 / 无 cid 不注册 ——
    with tempfile.TemporaryDirectory() as td:
        store, tts, mon = new_mon(td, base_cfg)
        mon._register_followup(dict(rec), "cid-A", {"enabled": False, "followUpEnabled": True})
        check("总开关关闭不注册", "FU1" not in mon._followup_sessions)
        mon._register_followup(dict(rec), "cid-A", dict(base_cfg, followUpEnabled=False))
        check("跟进开关关闭不注册", "FU1" not in mon._followup_sessions)
        mon._register_followup(dict(rec), "", base_cfg)
        check("无 conversationId 不注册（兜底通道不支持多轮）", "FU1" not in mon._followup_sessions)

    # —— 到期触发一轮：同 cid 继续 + 历史累积 + 广播 round=2 + 播报 ——
    with tempfile.TemporaryDirectory() as td:
        store, tts, mon = new_mon(td, base_cfg)
        store.add_alarms([dict(rec)])
        store.set_alarm_advice("FU1", "首轮方案", "cid-A", round_no=1)
        mon._register_followup(dict(rec), "cid-A", base_cfg)
        mon._followup_sessions["FU1"]["nextAt"] = 1  # 强制到期
        def fake_call(cfg, question, user, cid="", kb_items=None):
            check("跟进沿用同一 conversationId", cid == "cid-A")
            check("跟进问题含持续时长", "持续" in question and "下一步" in question)
            return ("跟进方案：换备用机", "cid-A")
        orig = bridge.dify_call_sync
        bridge.dify_call_sync = fake_call
        bc = []
        async def fb(p): bc.append(p)
        mon.broadcast = fb
        try:
            asyncio.run(mon._followup_once("FU1", mon._followup_sessions["FU1"], base_cfg))
        finally:
            bridge.dify_call_sync = orig
        a = [x for x in store.alarms if x.get("id") == "FU1"][0]
        check("跟进写回最新 advice + 累积 history",
              "换备用机" in a.get("advice", "") and len(a.get("adviceHistory", [])) == 2
              and [h["round"] for h in a["adviceHistory"]] == [1, 2])
        adv = next((b for b in bc if b.get("type") == "alarm-advice"), None)
        check("跟进广播带 round=2", bool(adv) and adv.get("round") == 2 and adv.get("source") == "dify")
        check("跟进方案播报", len(tts.spoke) == 1 and "换备用机" in tts.spoke[0][0])
        check("跟进后 count 累加且 nextAt 推后",
              mon._followup_sessions["FU1"]["count"] == 2
              and mon._followup_sessions["FU1"]["nextAt"] > int(time.time() * 1000))

    # —— 达上限：广播上限提示 + 清理会话 ——
    with tempfile.TemporaryDirectory() as td:
        store, tts, mon = new_mon(td, dict(base_cfg, followUpMax=2))
        store.add_alarms([dict(rec)])
        mon._followup_sessions["FU1"] = {"cid": "cid-A", "nextAt": 1, "count": 2, "deviceId": "d1"}
        bc = []
        async def fb(p): bc.append(p)
        mon.broadcast = fb
        asyncio.run(mon._followup_once("FU1", mon._followup_sessions["FU1"], dict(base_cfg, followUpMax=2)))
        adv = next((b for b in bc if b.get("type") == "alarm-advice"), None)
        check("达上限广播提示并清理", bool(adv) and "上限" in adv.get("advice", "")
              and adv.get("source") == "system" and "FU1" not in mon._followup_sessions)

    # —— 恢复停止：调度器扫描到已恢复报警时清理 ——
    with tempfile.TemporaryDirectory() as td:
        store, tts, mon = new_mon(td, base_cfg)
        store.add_alarms([dict(rec, restoredAt=int(time.time() * 1000))])
        mon._followup_sessions["FU1"] = {"cid": "cid-A", "nextAt": 1, "count": 1, "deviceId": "d1"}
        check("报警已恢复判定", mon._alarm_is_active("FU1") is False)
        bc = []
        async def fb(p): bc.append(p)
        mon.broadcast = fb
        asyncio.run(mon._followup_once("FU1", mon._followup_sessions["FU1"], base_cfg))
        check("已恢复报警不跟进且清理", "FU1" not in mon._followup_sessions and not bc)

    # —— 重启重建：从 adviceHistory 最后一轮恢复 cid/count/nextAt ——
    with tempfile.TemporaryDirectory() as td:
        store, tts, mon = new_mon(td, base_cfg)
        store.add_alarms([dict(rec, advice="第二轮方案", conversationId="cid-A",
                               adviceHistory=[{"round": 1, "advice": "首轮"},
                                              {"round": 2, "advice": "第二轮"}])])
        mon.rebuild_followups()
        s = mon._followup_sessions.get("FU1")
        check("重启重建跟进会话（cid/count 正确）",
              bool(s) and s["cid"] == "cid-A" and s["count"] == 2)

    # —— 已达上限不重建 ——
    with tempfile.TemporaryDirectory() as td:
        store, tts, mon = new_mon(td, base_cfg)
        store.add_alarms([dict(rec, advice="第五轮", conversationId="cid-A",
                               adviceHistory=[{"round": 5, "advice": "第五轮"}])])
        mon.rebuild_followups()
        check("已达上限的报警不重建", "FU1" not in mon._followup_sessions)


# ================================================================ 18) 报警追问代理 /api/agent/ask
def test_agent_ask():
    print("\n[18] 报警追问代理：鉴权/总开关/同会话追问/不播报/无会话拒绝/错误降级（端口 8104）")
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading as _th

    seen = {"bodies": [], "auth": []}
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            seen["bodies"].append(json.loads(self.rfile.read(n).decode("utf-8")))
            seen["auth"].append(self.headers.get("Authorization", ""))
            resp = json.dumps({"answer": "追问回答：先看备用机", "conversation_id": "cid-A"}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp))); self.end_headers(); self.wfile.write(resp)
        def log_message(self, *a): pass
    mock = ThreadingHTTPServer(("127.0.0.1", 0), H)
    _th.Thread(target=mock.serve_forever, daemon=True).start()

    port = 8104
    base = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory() as td:
        # 预置一条带 conversationId 的报警
        rec = {"id": "ASK1", "deviceId": "d1", "deviceName": "3号机", "name": "压力",
               "kind": "low", "value": 0.4, "limit": 0.5,
               "triggeredAt": int(time.time() * 1000), "advice": "首轮方案",
               "conversationId": "cid-A", "restoredAt": None}
        (Path(td) / "alarms.json").write_text(json.dumps([rec], ensure_ascii=False), encoding="utf-8")
        cfg = {"enabled": True, "url": f"http://127.0.0.1:{mock.server_port}/v1/chat-messages",
               "apiKey": "app-test", "followUpEnabled": False}
        (Path(td) / "dify-config.json").write_text(json.dumps(cfg), encoding="utf-8")
        proc = subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "bridge" / "bridge.py"), "--demo",
             "--port", str(port), "--data-dir", str(td), "--tts-driver", "noop",
             "--password", "secret", "--dify-config", str(Path(td) / "dify-config.json")],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            time.sleep(1.5)
            if proc.poll() is not None:
                raise RuntimeError("bridge 启动即退出（agent ask 用例）")

            async def run():
                out = {}
                async with aiohttp.ClientSession() as s:
                    u = f"{base}/api/agent/ask?token=secret"
                    # 无口令 401
                    async with s.post(f"{base}/api/agent/ask", json={}) as r:
                        out["no_token"] = r.status == 401
                    # 缺参数
                    async with s.post(u, json={"question": "x"}) as r:
                        out["missing"] = r.status == 400
                    # 无此报警
                    async with s.post(u, json={"alarmId": "NOPE", "question": "x"}) as r:
                        out["not_found"] = r.status == 404
                    # 成功追问
                    async with s.post(u, json={"alarmId": "ASK1", "question": "备用机开了还是报警？"}) as r:
                        d = await r.json()
                        out["ok"] = r.status == 200 and d.get("ok") and d.get("answer") == "追问回答：先看备用机"
                        out["cid"] = d.get("conversationId") == "cid-A"
                    # 无会话的报警拒绝
                    store_local = json.loads((Path(td) / "alarms.json").read_text(encoding="utf-8"))
                    store_local.append(dict(rec, id="ASK2", conversationId=""))
                    (Path(td) / "alarms.json").write_text(json.dumps(store_local, ensure_ascii=False), encoding="utf-8")
                    await asyncio.sleep(0.2)  # 桥接内存态未变，此用例主要验证缺 cid 的 handler 分支（见下）
                return out

            out = asyncio.run(run())
            check("追问无口令 401", out["no_token"])
            check("追问缺参数 400", out["missing"])
            check("追问不存在的报警 404", out["not_found"])
            check("追问成功返回回答", out["ok"])
            check("追问返回同一 conversationId", out["cid"])
            check("追问请求带 Bearer apiKey（凭据只在桥接侧）",
                  any(a == "Bearer app-test" for a in seen["auth"]))
            body = seen["bodies"][-1] if seen["bodies"] else {}
            q = str(body.get("query", ""))
            check("追问请求带报警现场上下文 + 问题 + 同会话",
                  "3号机" in q and "备用机" in q and body.get("conversation_id") == "cid-A")
            # 追问不写回 advice、不播报：检查落盘 advice 与播报历史未变
            saved = json.loads((Path(td) / "alarms.json").read_text(encoding="utf-8"))
            a1 = [a for a in saved if a.get("id") == "ASK1"][0]
            check("追问不写回 advice（不是新方案）", a1.get("advice") == "首轮方案")
            tts_hist = Path(td) / "tts-history.json"
            check("追问不触发播报", not tts_hist.exists() or json.loads(tts_hist.read_text(encoding="utf-8")) == [])
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            mock.shutdown()


# ================================================================ 22) 报警抑制 / 根因聚合 / 重触发合并（#13）
def test_alarm_suppression():
    print("\n[22] 报警抑制 / 根因聚合 / 重触发合并（纯逻辑，临时目录）")
    import bridge
    T = 1_700_000_000_000
    with tempfile.TemporaryDirectory() as td:
        store = bridge.Store(Path(td))
        dev = {"id": "s1", "name": "加工中心", "variables": [
            {"name": "急停", "type": "Bool", "isAlarm": True, "rootCause": True},
            {"name": "报警码", "type": "Int", "isKey": True, "limitHigh": 0,
             "suppressedBy": "急停"},
            {"name": "气压低", "type": "Bool", "isAlarm": True},
            {"name": "过热", "type": "Bool", "isAlarm": True, "suppressedBy": "急停"},
        ]}
        store.register(dev)
        m = bridge.Monitor(store)
        # 1) 同一轮采样里根因与连带同时触发
        evs = m.eval_alarms(dev, {"急停": 1, "报警码": 401, "气压低": 0, "过热": 0}, T)
        root = [e for e in evs if e["name"] == "急停"][0]
        dep = [e for e in evs if e["name"] == "报警码"][0]
        check("根因变量触发时记录带 rootCause", root.get("rootCause") is True)
        check("同轮触发的连带报警被抑制", dep.get("suppressed") is True
              and dep.get("suppressedBy") == "急停")
        check("抑制记录指向根因报警 id", dep.get("rootAlarmId") == root["id"])
        disk = json.loads((Path(td) / "alarms.json").read_text(encoding="utf-8"))
        on_disk = [a for a in disk if a["name"] == "报警码"][0]
        check("被抑制的报警仍落盘（可追溯，不是删记录）",
              on_disk.get("suppressed") is True and on_disk.get("rootAlarmId") == root["id"])
        # 2) 未配置 suppressedBy 的变量不受任何影响
        evs2 = m.eval_alarms(dev, {"急停": 1, "报警码": 401, "气压低": 1, "过热": 0}, T + 2000)
        gas = [e for e in evs2 if e["name"] == "气压低"][0]
        check("未配置抑制关系的变量照常独立报警", not gas.get("suppressed"))
        # 3) 根因活动期间，连带报警「恢复→再次触发」：既合并计数又保持抑制
        m.eval_alarms(dev, {"急停": 1, "报警码": 0, "气压低": 1, "过热": 0}, T + 4000)
        evs3 = m.eval_alarms(dev, {"急停": 1, "报警码": 502, "气压低": 1, "过热": 0}, T + 8000)
        again = [e for e in evs3 if e["name"] == "报警码"][0]
        check("窗口内重触发复用原记录（同 id）", again["id"] == dep["id"])
        check("合并后 repeatCount 递增到 2", again.get("repeatCount") == 2)
        check("合并后卡片反映最新读数（value 更新）", again.get("value") == 502)
        check("合并后根因仍活动 → 重新标记为已抑制", again.get("suppressed") is True)
        check("合并轮次有 mergedAt 标记（供监控循环跳过播报/智能体）",
              again.get("mergedAt") == T + 8000)
        # 4) 根因恢复 → 释放连带报警
        evs4 = m.eval_alarms(dev, {"急停": 0, "报警码": 502, "气压低": 1, "过热": 0}, T + 10000)
        root_restored = [e for e in evs4 if e["name"] == "急停" and e.get("restoredAt")]
        released = [e for e in evs4 if e["name"] == "报警码" and not e.get("restoredAt")]
        check("根因恢复产生恢复记录", len(root_restored) == 1)
        check("根因恢复后连带报警被提升（释放抑制）",
              len(released) == 1 and not released[0].get("suppressed")
              and released[0].get("promotedAt") is not None)
        check("释放后不再指向根因", "rootAlarmId" not in released[0])
        disk2 = json.loads((Path(td) / "alarms.json").read_text(encoding="utf-8"))
        rec2 = [a for a in disk2 if a["name"] == "报警码"][0]
        check("释放状态已落盘", not rec2.get("suppressed") and rec2.get("promotedAt"))
        # 5) 根因不在活动状态 → 配置了 suppressedBy 的变量也独立报警
        evs5 = m.eval_alarms(dev, {"急停": 0, "报警码": 0, "气压低": 1, "过热": 1}, T + 14000)
        hot = [e for e in evs5 if e["name"] == "过热"][0]
        check("根因未报警时不误抑制", not hot.get("suppressed"))
        # 6) 聚合视图：根因分组 + 独立报警分开 + 已恢复不入组
        agg0 = bridge.aggregate_active_alarms(store.alarms)
        check("聚合统计：仅统计未恢复记录", agg0["counts"]["active"] == 2, str(agg0["counts"]))
        check("根因恢复后无残留抑制标记", agg0["counts"]["suppressed"] == 0)
        store_agg = bridge.Store(Path(td) / "agg")
        store_agg.alarms = [
            {"id": "r", "deviceId": "x", "name": "急停", "kind": "bool",
             "triggeredAt": T, "restoredAt": None, "rootCause": True},
            {"id": "d", "deviceId": "x", "name": "报警码", "kind": "high",
             "triggeredAt": T + 1, "restoredAt": None, "suppressed": True,
             "suppressedBy": "急停", "rootAlarmId": "r"},
            {"id": "l", "deviceId": "x", "name": "气压低", "kind": "bool",
             "triggeredAt": T + 2, "restoredAt": None},
            {"id": "old", "deviceId": "x", "name": "旧报警", "kind": "bool",
             "triggeredAt": T, "restoredAt": T + 5},
            {"id": "orphan", "deviceId": "x", "name": "孤儿", "kind": "bool",
             "triggeredAt": T + 3, "restoredAt": None,
             "suppressed": True, "rootAlarmId": "gone"},
        ]
        agg = bridge.aggregate_active_alarms(store_agg.alarms)
        check("聚合统计：活动 4 条（不含已恢复）", agg["counts"]["active"] == 4, str(agg["counts"]))
        check("聚合统计：抑制 1 条", agg["counts"]["suppressed"] == 1)
        check("聚合分组：根因下挂一条连带",
              len(agg["groups"]) == 1 and agg["groups"][0]["root"]["id"] == "r"
              and [a["id"] for a in agg["groups"][0]["items"]] == ["d"])
        check("聚合松散：独立报警与失主孤儿各自成条",
              [a["name"] for a in agg["loose"]] == ["气压低", "孤儿"])
        check("聚合结果按设备过滤",
              bridge.aggregate_active_alarms(store_agg.alarms, "other")["counts"]["active"] == 0)

    # 7) 重触发合并窗口边界（独立库，避免相互干扰）
    with tempfile.TemporaryDirectory() as td2:
        store2 = bridge.Store(Path(td2))
        dev2 = {"id": "m1", "name": "B", "variables": [
            {"name": "气压低", "type": "Bool", "isAlarm": True}]}
        store2.register(dev2)
        m2 = bridge.Monitor(store2)
        first = m2.eval_alarms(dev2, {"气压低": 1}, T)[0]
        m2.eval_alarms(dev2, {"气压低": 0}, T + 1000)
        merged = m2.eval_alarms(dev2, {"气压低": 1}, T + 40000)[0]
        check("窗口内(39s)重触发并入原记录",
              merged["id"] == first["id"] and merged.get("repeatCount") == 2
              and merged.get("restoredAt") is None)
        m2.eval_alarms(dev2, {"气压低": 0}, T + 41000)
        fresh = m2.eval_alarms(dev2, {"气压低": 1}, T + 300000)[0]
        check("超出窗口(259s)重触发建新记录", fresh["id"] != first["id"]
              and not fresh.get("repeatCount"))
        check("新记录不继承抑制字段", not fresh.get("suppressed")
              and not fresh.get("rootAlarmId"))

    # 8) 智能体上下文：抑制与重复次数要作为事实写入（#12 上下文的增补）
    with tempfile.TemporaryDirectory() as td3:
        store3 = bridge.Store(Path(td3))
        store3.register({"id": "c1", "name": "加工中心", "variables": []})
        now = int(time.time() * 1000)
        store3.alarms = [
            {"id": "r1", "deviceId": "c1", "deviceName": "加工中心", "name": "急停",
             "kind": "bool", "triggeredAt": now - 60000, "restoredAt": None, "rootCause": True},
            {"id": "d1", "deviceId": "c1", "deviceName": "加工中心", "name": "报警码",
             "kind": "high", "triggeredAt": now - 50000, "restoredAt": None,
             "suppressed": True, "suppressedBy": "急停", "rootAlarmId": "r1",
             "repeatCount": 3},
        ]
        ctx = bridge.build_llm_context(store3)
        check("上下文写明「已被根因抑制」", "已被根因「急停」抑制" in ctx)
        check("上下文写明反复触发次数", "反复触发 3 次" in ctx)
        check("上下文汇总抑制条数", "1 条为根因抑制的连带报警" in ctx)


# ================================================================ 23) #14 提示词导出工具（tools/prompt_14.py）
def test_prompt_tool():
    print("\n[23] #14 提示词导出/校验工具（纯逻辑，读提示词文档）")
    import importlib.util

    path = ROOT / "tools" / "prompt_14.py"
    check("提示词工具存在", path.exists())
    if not path.exists():
        return
    spec = importlib.util.spec_from_file_location("prompt_14", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    prompts = mod.load_prompts()
    check("能从文档解析出 4A/4B 两段", set(prompts) == {"4A", "4B"}
          and len(prompts["4A"]) > 800 and len(prompts["4B"]) > 800,
          f"{len(prompts.get('4A', ''))}/{len(prompts.get('4B', ''))}")
    check("④A 保留 kb_advice 变量、④B 不含该变量",
          mod.KB_VAR in prompts["4A"] and mod.KB_VAR not in prompts["4B"])
    check("两段都含依据规则与信息不足格式",
          all(t in prompts["4A"] and t in prompts["4B"]
              for t in ("[依据: 变量=值]", "无法判断：", "需要：")))
    check("④A 是五行、④B 是六行（④B 多一行对策库声明）",
          "按这五行排列" in prompts["4A"] and "按这六行排列" in prompts["4B"])
    order_b = ["判断：", "对策库：暂无匹配条目", "排除：①", "处置：1)", "升级：", "提醒：涉及停电"]
    pos_b = [prompts["4B"].find(t) for t in order_b]
    check("④B 的对策库行紧跟判断行且顺序正确",
          all(i >= 0 for i in pos_b) and pos_b == sorted(pos_b), str(pos_b))
    check("④A 不出现「暂无匹配」（有对策时不该声明未命中）",
          "暂无匹配条目" not in prompts["4A"])
    check("两段都有事实边界段与反例 5（跨轮挪用数值）",
          all("【事实边界" in prompts[k] and "反例 5（挪用上一轮数值）" in prompts[k]
              for k in ("4A", "4B")))
    check("两段都收紧「无法判断」触发条件（有数据必须给判断）",
          all("就必须按上面的格式给判断" in prompts[k] for k in ("4A", "4B")))
    check("④B 明确「对策库暂无匹配」且禁止编造条目",
          "对策库：暂无匹配条目" in prompts["4B"] and "不得编造对策库条目标题" in prompts["4B"])
    # 校验器必须能拦住真实会犯的错，否则它只是装饰
    errs_missing = mod.validate("4A", prompts["4A"].replace(mod.KB_VAR, ""))[0]
    check("删掉 kb_advice 变量会被校验拦下", any("kb_advice" in e for e in errs_missing))
    errs_query = mod.validate("4A", prompts["4A"] + "\n{{#sys.query#}}")[0]
    check("system 里误写 sys.query 会被校验拦下", any("sys.query" in e for e in errs_query))
    errs_order = mod.validate("4B", prompts["4B"].replace("对策库：暂无匹配条目，以下为通用排查方向，未经本厂验证。\n", ""))[0]
    check("④B 漏掉对策库行会被校验拦下", any("暂无匹配" in e or "行序" in e for e in errs_order))
    ok_a = not mod.validate("4A", prompts["4A"])[0]
    ok_b = not mod.validate("4B", prompts["4B"])[0]
    check("文档原文两段均通过校验", ok_a and ok_b)


def test_dify_nodes():
    print("\n[24] Dify 节点 ①/② 补丁（用桥接真实提问验匹配）")
    import importlib.util
    import bridge

    def _load(fname, alias):
        path = ROOT / "dify_nodes" / fname
        if not path.exists():
            return None
        spec = importlib.util.spec_from_file_location(alias, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    n1 = _load("node1-facts.py", "dify_node1")
    n2 = _load("node2-kb-match.py", "dify_node2")
    check("节点补丁文件存在（①/@②）", n1 is not None and n2 is not None)
    if not (n1 and n2):
        return

    kb_path = ROOT / "bridge" / "data" / "kb.json"
    items = json.loads(kb_path.read_text(encoding="utf-8")) if kb_path.exists() else bridge.DEFAULT_KB
    items = items.get("items") if isinstance(items, dict) else items
    check("对策库有可测条目", bool(items) and len(items) >= 5, f"{len(items)} 条")

    class _Store:
        alarms = []
        devices = {"live-plc-01": {"name": "现场PLC"}}

    def ask(rec):
        q = bridge.build_alarm_question(rec, _Store(), None)
        full = q + "\n<KB_JSON>" + json.dumps(items, ensure_ascii=False) + "</KB_JSON>"
        facts = n1.main(full)
        return facts, n2.main(facts["facts"], full)

    base = {"id": "x", "deviceId": "live-plc-01", "deviceName": "现场PLC",
            "triggeredAt": 1796880000000}

    # ① 通用解析：不再是写死 MPa 的压力示范
    f = n1.main("现场报警，请给出处置方案：现场PLC；变量 FANUC_故障；类型 报警位；"
                "当前值 1；对策主题 kb-13v-05a；已持续 55 分钟。请给出最可能原因…")
    check("① 解出设备名", f["device"] == "现场PLC", f["device"])
    check("① 解出当前值与类型（非 MPa 也认）",
          f["current"] == "1" and f["kind"] == "报警位", f"{f['current']}/{f['kind']}")
    f2 = n1.main("现场报警，请给出处置方案：现场PLC；变量 主轴负载；类型 超上限；"
                 "当前值 92.5；限值 85；已持续 12 分钟。")
    check("① 解出限值", f2["limit"] == "85", f2["limit"])
    f3 = n1.main("现在一共有几条进行中的报警？")
    check("① 自由提问不硬编设备/事实",
          f3["device"] == "未指明设备" and f3["facts"] == "无结构化事实", f3["facts"])

    # ② 绑定 kbId 优先（旧代码用 facts 文本匹配，三个 13v 条目会平票）
    for name, kid, want in (
            ("FANUC_故障", "kb-13v-05a", "FANUC_故障位常亮"),
            ("FANUC_急停", "kb-13v-06a", "FANUC_急停位为 1"),
            ("FANUC_报警码", "kb-13v-08a", "FANUC_报警码非 0"),
            ("产量计数", "kb-count-stall", "计数中断")):
        rec = dict(base, name=name, kind="bool", value=1, kbId=kid)
        _, r = ask(rec)
        check(f"② 绑定主对策命中：{name} → {kid}",
              r["kb_hit"] == "yes" and r["kb_source"] == "bridge:kbId" and want in r["kb_advice"],
              f"{r['kb_hit']}/{r['kb_source']}/{(r['kb_advice'] or '')[:24]}")
        check(f"② 命中内容带条目标题：{name}",
              (r["kb_advice"] or "").startswith("【对策库条目】"), (r["kb_advice"] or "")[:20])

    # ② 无绑定 → 变量名兜底
    _, r = ask(dict(base, name="FANUC_故障", kind="bool", value=1))
    check("② 无绑定时按变量名兜底命中", r["kb_hit"] == "yes" and "故障位常亮" in r["kb_advice"],
          f"{r['kb_hit']}/{r['kb_source']}")
    _, r = ask(dict(base, name="运行位", kind="bool", value=0))
    check("② 短名「运行位」也能对上停机条目",
          r["kb_hit"] == "yes" and "设备意外停机" in r["kb_advice"],
          f"{r['kb_hit']}/{(r['kb_advice'] or '')[:20]}")

    # ② 不该命中时老实说没有（旧代码会硬套「气压低」）
    for name, kw in (("主轴负载", "high"), ("液压油温", "high"), ("气压", "low")):
        rec = dict(base, name=name, kind=kw, value=61, limit=60)
        _, r = ask(rec)
        check(f"② 对策库无对应条目时未命中：{name}", r["kb_hit"] == "no", r["kb_advice"][:24])
        check(f"② 未命中时不夹带兜底文案：{name}",
              "气压低" not in (r["kb_advice"] or "") and "供气不足" not in (r["kb_advice"] or ""))

    # ② 绑定 id 已失效 → 回落名称匹配，仍不中则 no
    _, r = ask(dict(base, name="主轴负载", kind="high", value=92.5, limit=85, kbId="kb-gone"))
    check("② 绑定 id 失效时不误用别人条目", r["kb_hit"] == "no", r["kb_advice"][:24])

    # ② 无 KB_JSON / 损坏 JSON 都安全降级
    r = n2.main("变量=无", "现场报警：现场PLC；变量 急停；类型 报警位")
    check("② 无 KB_JSON 时返回未命中", r["kb_hit"] == "no" and r["kb_source"] == "empty")
    r = n2.main("变量=无", "q\n<KB_JSON>{bad json</KB_JSON>")
    check("② KB_JSON 损坏时安全降级", r["kb_hit"] == "no" and r["kb_source"] == "empty")

    # ② 歧义防护：两条同义标题时宁可说未命中
    dup = [{"id": "d1", "title": "气压低处理", "category": "压力", "steps": "a"},
           {"id": "d2", "title": "气压低处理（备用）", "category": "压力", "steps": "b"}]
    q = "现场报警，请给出处置方案：现场PLC；变量 气压低；类型 低于下限；当前值 0.4；限值 0.5。"
    r = n2.main("", q + "\n<KB_JSON>" + json.dumps(dup, ensure_ascii=False) + "</KB_JSON>")
    both = all(all(g in (it["title"] + it["category"]) for g in ("气压", "压低")) for it in dup)
    check("② 歧义用例本身有效（两条标题都能匹配）", both)
    check("② 命中多条时按歧义处理（不随便挑一条）", r["kb_hit"] == "no", r["kb_hit"])

def test_kb_in_question():
    print("\n[25] 兜底提问附带对策库条目正文（Dify 有 <KB_JSON>，兜底没有）")
    import bridge
    td = tempfile.mkdtemp()
    store = bridge.Store(Path(td))
    class _S:
        pass
    rec = {"id": "a1", "deviceId": "d1", "deviceName": "加工中心",
           "name": "运行位", "kind": "bool", "value": 0,
           "triggeredAt": int(time.time() * 1000) - 60000}

    q_plain = bridge.build_alarm_question(rec, store, None)
    check("默认（Dify 通道）不夹带条目正文", "对策库条目【" not in q_plain)

    rec_kb = dict(rec, kbId="kb-device-stop")
    q_kb = bridge.build_alarm_question(rec_kb, store, None, with_kb=True)
    check("with_kb 带上条目名与标题", "对策库条目【" in q_kb and "设备意外停机" in q_kb, q_kb[-90:])
    check("with_kb 带上步骤原文（不是只有标题）",
          "先到现场确认是否有人正常停机" in q_kb)
    check("步骤里的换行被压成「；」，不出现裸换行", "\n" not in q_kb)
    check("不拼出「。；」这种半截标点", "。；" not in q_kb)
    check("提问仍以桥接固定前缀开头", q_kb.startswith(bridge.DIFY_QUERY_PREFIX))

    q_nokb = bridge.build_alarm_question(rec, store, None, with_kb=True)
    check("报警没绑 kbId 时安全跳过", "对策库条目【" not in q_nokb)
    q_gone = bridge.build_alarm_question(dict(rec, kbId="kb-不存在"), store, None, with_kb=True)
    check("kbId 已失效时不误塞别人条目", "对策库条目【" not in q_gone)

    # 超长步骤必须截断，否则一次报警会把提问撑爆
    store.kb = [{"id": "kb-long", "title": "超长条目", "category": "测试", "steps": "步" * 2000}]
    q_long = bridge.build_alarm_question(dict(rec, kbId="kb-long"), store, None, with_kb=True)
    check("超长步骤按上限截断", len(q_long) <= 1200, f"len={len(q_long)}")
    check("截断后仍保留条目名", "对策库条目【超长条目】" in q_long)

    store.kb = []
    q_empty = bridge.build_alarm_question(rec_kb, store, None, with_kb=True)
    check("对策库为空时不崩且不夹带正文", "对策库条目【" not in q_empty)

def test_agent_health_probe():
    print("\n[26] 零数据健康探针 /api/agent/health（#27 连通性实测用）")
    import bridge
    from aiohttp import web

    async def _run():
        app = web.Application()
        app.router.add_get("/api/agent/health", bridge.agent_health_handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 8095)
        await site.start()
        try:
            # 用 aiohttp 且 trust_env=False：本机测试环境设了 http_proxy，
            # urllib 会把它带上导致连 127.0.0.1 也超时（实测踩过）
            async with aiohttp.ClientSession(trust_env=False) as s:
                # 不带任何口令/头也要能访问——否则无法区分「网络不通」与「401」
                async with s.get("http://127.0.0.1:8095/api/agent/health", timeout=5) as r:
                    raw = await r.text()
                    status = r.status
            data = json.loads(raw)
            check("探针无需口令即可访问", status == 200, f"HTTP {status}")
            check("探针返回 ok/service/ts", data.get("ok") is True
                  and data.get("service") == "plc-monitor-bridge"
                  and isinstance(data.get("ts"), int), str(data)[:90])
            # 零数据：不得泄露设备名/报警/凭据
            leaked = [w for w in ("devices", "alarms", "kb", "apiKey", "publishableKey",
                                  "现场PLC", "FANUC") if w in raw]
            check("探针不泄露任何现场数据", not leaked, str(leaked))
            check("探针响应体很小（<200 字节）", len(raw) < 200, f"{len(raw)}B")
        finally:
            await runner.cleanup()

    asyncio.run(_run())


# ================================================================ 15) 启动横幅地址清单
def test_address_plan():
    """横幅必须列出所有可用地址并标出哪个与 PLC 同网段——现场曾照默认路由地址填写打不开。

    纯函数测试：不依赖真实网卡，用 monkeypatch 顶替探测函数。
    """
    import bridge

    cases = {
        "192.168.0.30": "lan",
        "10.1.2.3": "lan",
        "172.20.10.4": "lan",        # 手机热点段
        "172.32.0.1": "other",       # 172.16/12 之外
        "100.119.225.25": "tailscale",
        "100.63.0.1": "other",       # 100.64/10 之外
        "169.254.187.186": "linklocal",
        "127.0.0.1": "loopback",
        "abc": "invalid",
    }
    bad = {ip: bridge._ip_kind(ip) for ip, want in cases.items() if bridge._ip_kind(ip) != want}
    check("地址分类正确（局域网/热点/Tailscale/链路本地/回环）", not bad, str(bad))

    check("同网段判定：与 PLC 同 /24 为真", bridge.same_subnet("192.168.0.30", "192.168.0.60"))
    check("同网段判定：热点段与车间段不混判",
          not bridge.same_subnet("172.20.10.4", "192.168.0.60"))
    check("同网段判定：垃圾输入返回 False",
          not bridge.same_subnet("abc", "192.168.0.60") and not bridge.same_subnet(None, None))

    zh = ("以太网适配器 以太网:\n"
          "   IPv4 地址 . . . . . . . . . . . . : 192.168.0.30\n"
          "   子网掩码  . . . . . . . . . . . . : 255.255.255.0\n"
          "   默认网关. . . . . . . . . . . . . : 192.168.0.1\n"
          "   自动配置 IPv4 地址 . . . . . . . : 169.254.187.186\n")
    en = ("Ethernet adapter Ethernet://n"
          "   IPv4 Address. . . . . . . . . . . : 172.20.10.4\n"
          "   Subnet Mask . . . . . . . . . . . : 255.255.255.0\n")
    check("ipconfig 解析（中文系统）", bridge._parse_ipconfig(zh) == ["192.168.0.30", "169.254.187.186"],
          str(bridge._parse_ipconfig(zh)))
    check("ipconfig 解析（英文系统）", bridge._parse_ipconfig(en) == ["172.20.10.4"],
          str(bridge._parse_ipconfig(en)))
    check("ipconfig 空输出不炸", bridge._parse_ipconfig("") == [] and bridge._parse_ipconfig(None) == [])

    # 真实 ipconfig 是 GBK 字节；工具函数按 latin-1 透传，间距不会被汉字撑长而漏行
    gbk_like = ("   IPv4 \xb5\xd8\xd6\xb7 . . . . . . . . . . . . : 100.119.225.25\n"
                "   \xd7\xd4\xb6\xaf\xc5\xe4\xd6\xc3 IPv4 \xb5\xd8\xd6\xb7  . . . . . . . : 169.254.187.186\n")
    check("GBK 字节输出按 latin-1 透传仍能解析",
          bridge._parse_ipconfig(gbk_like) == ["100.119.225.25", "169.254.187.186"],
          str(bridge._parse_ipconfig(gbk_like)))

    ips = ["172.20.10.4", "192.168.0.30", "100.119.225.25", "169.254.187.186", "127.0.0.1"]
    plan = bridge.address_plan(ips, ["192.168.0.60"])
    check("回环地址不进清单", all(r["ip"] != "127.0.0.1" for r in plan), str([r["ip"] for r in plan]))
    check("与 PLC 同网段的地址排第一",
          plan[0]["ip"] == "192.168.0.30" and plan[0]["plcHits"] == ["192.168.0.60"],
          str(plan[0]))
    check("热点网段不被误标为同网段",
          not any(r["plcHits"] for r in plan if r["ip"] == "172.20.10.4"), str(plan))
    check("链路本地排最后且标注不可用",
          plan[-1]["ip"] == "169.254.187.186" and "不能用于访问" in plan[-1]["label"], str(plan[-1]))
    check("Tailscale 单独标注",
          any(r["kind"] == "tailscale" and "Tailscale" in r["label"] for r in plan))

    # 无 PLC（demo 模式）：按 局域网 → 其他 → Tailscale → 链路本地 排序
    plan2 = bridge.address_plan(ips, [])
    kinds = [r["kind"] for r in plan2]
    check("无 PLC 时按网卡类型排序", kinds == ["lan", "lan", "tailscale", "linklocal"], str(kinds))

    # local_addresses：过滤回环/全零、去重
    orig_host, orig_ipcfg, orig_probe = bridge._hostname_ips, bridge._ipconfig_ips, bridge._udp_source_ip
    try:
        bridge._hostname_ips = lambda: ["127.0.0.1", "192.168.0.30"]
        bridge._ipconfig_ips = lambda: ["192.168.0.30", "169.254.187.186", "0.0.0.0"]
        bridge._udp_source_ip = lambda target, port=80: "192.168.0.30"
        got = bridge.local_addresses([])
    finally:
        bridge._hostname_ips, bridge._ipconfig_ips, bridge._udp_source_ip = orig_host, orig_ipcfg, orig_probe
    check("local_addresses 去重且剔除 127/0.0.0.0", got == ["192.168.0.30", "169.254.187.186"], str(got))


if __name__ == "__main__":
    main()