# -*- coding: utf-8 -*-
"""
plc功能监控 — 桥接服务（单文件）
职责：
  1. 7×24 轮询 PLC（即使没有手机连接），判定报警边沿并落盘（报警时间以电脑时钟为准）；
  2. 通过 WebSocket 把实时数据 / 报警事件 / 报警历史推送给手机 PWA；
  3. 托管 PWA 静态页面（手机直接访问 http://电脑IP:8080）。

用法：
    pip install aiohttp python-snap7
    python bridge.py            # 正式模式，连接真实 PLC
    python bridge.py --demo     # 模拟模式（无 PLC 也能调试整个 App）
    python bridge.py --port 8080 --data-dir ./data

访问口令（可选，局域网安全加固）：
    python bridge.py --password 你的口令
    或在 bridge 目录创建 password.txt（第一行写口令）。
    启用后 WebSocket 连接需携带 ?token=口令，页面静态外壳不受影响；
    手机端在「设置 → 桥接访问口令」填写相同口令即可。

数据目录：
    默认 bridge/data（正式模式）/ bridge/data-demo（模拟模式），可用 --data-dir 覆盖。
    devices.json  保存全部已注册设备配置（手机连上后会自动注册/更新）；
    alarms.json   报警历史（上限 2000 条滚动），手机接入时同步最近 500 条。

说明：
  - S7-1200 需在 TIA Portal 中勾选「允许来自远程对象的 PUT/GET 通信访问」。
  - 手机与电脑、PLC 需在同一局域网；防火墙需放行本端口。
"""
import argparse
import asyncio
import json
import math
import random
import socket
import time
import uuid
from pathlib import Path

from aiohttp import WSMsgType, web

try:
    import snap7
    from snap7 import util as s7util
    HAS_S7 = True
except ImportError:
    HAS_S7 = False

FRONTEND_DIR = Path(__file__).resolve().parent.parent   # plc-monitor 目录
DEMO = False
ALARM_CAP = 2000        # 报警历史上限（滚动丢弃最旧）
SYNC_ALARM_COUNT = 500  # 新客户端接入时同步的最近报警条数


def local_ip():
    """获取本机局域网 IP，用于启动提示。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


# ---------------------------------------------------------------- S7 读取
def read_variables(ip, rack, slot, port, variables):
    """逐个读取变量，返回 {name: value}。任一变量失败都会抛异常。"""
    client = snap7.client.Client()
    try:
        client.connect(ip, rack, slot, port)
        values = {}
        for v in variables:
            vtype = v.get("type", "Real")
            db = int(v.get("db", 1))
            off = int(v.get("offset", 0))
            if vtype == "Bool":
                data = client.db_read(db, off, 1)
                bit = int(v.get("bit", 0))
                values[v["name"]] = 1 if (data[0] >> bit) & 1 else 0
            elif vtype == "Int":
                data = client.db_read(db, off, 2)
                values[v["name"]] = s7util.get_int(bytearray(data), 0)
            elif vtype == "Word":
                data = client.db_read(db, off, 2)
                values[v["name"]] = s7util.get_word(bytearray(data), 0)
            elif vtype == "DInt":
                data = client.db_read(db, off, 4)
                values[v["name"]] = s7util.get_dint(bytearray(data), 0)
            elif vtype == "Real":
                data = client.db_read(db, off, 4)
                values[v["name"]] = round(s7util.get_real(bytearray(data), 0), 3)
            else:
                values[v["name"]] = None
        return values
    finally:
        try:
            client.disconnect()
            client.destroy()
        except Exception:
            pass


# ---------------------------------------------------------------- 模拟模式
def demo_values(device_cfg):
    """生成模拟数据：Real 用正弦波，Int/Word 缓慢随机游走，Bool 周期性翻转。"""
    values = {}
    now = time.time()
    for v in device_cfg.get("variables", []):
        name = v.get("name", "?")
        vtype = v.get("type", "Real")
        seed = sum(ord(c) for c in name)
        rnd = random.Random(seed)
        base = 50 + rnd.randint(0, 200)
        amp = 5 + rnd.randint(0, 15)
        phase = rnd.random() * math.tau
        period = 60 + rnd.randint(0, 120)
        if vtype in ("Real",):
            values[name] = round(base + amp * math.sin(now / period * math.tau + phase), 2)
        elif vtype in ("Int", "Word"):
            drift = int(3 * math.sin(now / 90 * math.tau + phase))
            values[name] = base * 10 + drift + rnd.randint(-2, 2)
        elif vtype == "DInt":
            values[name] = base * 100 + int(30 * math.sin(now / 120 * math.tau + phase))
        else:  # Bool —— 模拟报警：翻转节奏较快，便于验证报警流程
            cycle = 12 + seed % 6          # 12–17 秒一个周期
            values[name] = 1 if int(now) % cycle < 5 else 0
    return values


# ---------------------------------------------------------------- 数据仓库
def _atomic_write(path: Path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


class Store:
    """设备配置 + 报警历史的持久化仓库（JSON 文件）。"""

    def __init__(self, data_dir):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.devices_file = self.dir / "devices.json"
        self.alarms_file = self.dir / "alarms.json"
        self.devices = {}   # id -> device cfg
        self.alarms = []    # 报警记录列表，新的在前
        self._load()

    def _load(self):
        if self.devices_file.exists():
            try:
                arr = json.loads(self.devices_file.read_text(encoding="utf-8"))
                self.devices = {d["id"]: d for d in arr if d.get("id")}
            except Exception as e:
                print(f"[警告] devices.json 读取失败（已忽略）: {e}")
        if self.alarms_file.exists():
            try:
                self.alarms = json.loads(self.alarms_file.read_text(encoding="utf-8"))
            except Exception as e:
                print(f"[警告] alarms.json 读取失败（已忽略）: {e}")

    def save_devices(self):
        _atomic_write(self.devices_file, list(self.devices.values()))

    def save_alarms(self):
        _atomic_write(self.alarms_file, self.alarms)

    def register(self, dev):
        self.devices[dev["id"]] = dev
        self.save_devices()

    def unregister(self, dev_id):
        if dev_id in self.devices:
            del self.devices[dev_id]
            self.save_devices()

    def recent_alarms(self, n):
        return self.alarms[:n]

    def add_alarms(self, events):
        """把报警事件并入历史（新的在前），落盘并滚动裁剪。"""
        for rec in events:
            if rec in self.alarms:
                continue
            if rec.get("restoredAt") is None:
                self.alarms.insert(0, rec)
            else:
                # 已恢复的记录：优先插入到合适位置（按时间倒序简单处理即可）
                self.alarms.insert(0, rec)
        if len(self.alarms) > ALARM_CAP:
            del self.alarms[ALARM_CAP:]
        self.save_alarms()


# ---------------------------------------------------------------- 监控管理器
class Monitor:
    """7×24 设备监控：轮询 + 报警边沿判定 + 向所有在线客户端广播。"""

    def __init__(self, store: Store):
        self.store = store
        self.clients = set()        # 已连接的 WebSocket
        self.tasks = {}             # device_id -> asyncio.Task
        self.prev_alarm = {}        # (device_id, varName) -> 0/1
        self.last_err = {}          # device_id -> 上次打印过的错误（避免刷屏）

    def restore_alarm_state(self):
        """重启后从落盘的活动报警恢复报警位状态：报警位仍为 1 时不重复记录。"""
        for a in self.store.alarms:
            if not a.get("restoredAt"):
                self.prev_alarm[(a["deviceId"], a["name"])] = 1

    async def start_all(self):
        self.restore_alarm_state()
        for dev_id in list(self.store.devices):
            self.ensure_task(dev_id)
        if self.store.devices:
            print(f"[监控] 恢复 {len(self.store.devices)} 台设备的 7×24 监控")

    def ensure_task(self, dev_id):
        if dev_id not in self.tasks or self.tasks[dev_id].done():
            self.tasks[dev_id] = asyncio.create_task(self._monitor(dev_id))

    def stop_task(self, dev_id):
        t = self.tasks.pop(dev_id, None)
        if t:
            t.cancel()

    async def broadcast(self, payload):
        dead = []
        for ws in self.clients:
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

    def eval_alarms(self, cfg, values, ts):
        """报警位边沿判定（0→1 触发，1→0 恢复），返回新增/更新的记录列表。"""
        events = []
        dev_id = cfg["id"]
        for v in cfg.get("variables", []):
            if not v.get("isAlarm"):
                continue
            name = v.get("name", "?")
            key = (dev_id, name)
            active = 1 if values.get(name) else 0
            prev = self.prev_alarm.get(key, 0)
            if active == prev:
                continue
            self.prev_alarm[key] = active
            if active:  # 触发
                events.append({"id": uuid.uuid4().hex[:12], "deviceId": dev_id,
                               "deviceName": cfg.get("name", ""), "name": name,
                               "triggeredAt": ts, "restoredAt": None})
            else:       # 恢复：找到该变量最近一条未恢复记录
                for a in self.store.alarms:
                    if (a.get("deviceId") == dev_id and a.get("name") == name
                            and not a.get("restoredAt")):
                        a["restoredAt"] = ts
                        events.append(a)
                        break
        if events:
            self.store.add_alarms(events)
        return events

    async def _monitor(self, dev_id):
        while dev_id in self.store.devices:
            cfg = self.store.devices[dev_id]
            interval = max(1.0, float(cfg.get("pollInterval") or 2))
            try:
                if DEMO:
                    values = demo_values(cfg)
                else:
                    values = read_variables(cfg["ip"], int(cfg.get("rack", 0)),
                                            int(cfg.get("slot", 1)),
                                            int(cfg.get("port", 102)),
                                            cfg.get("variables", []))
                ts = int(time.time() * 1000)
                await self.broadcast({"type": "data", "deviceId": dev_id,
                                      "ts": ts, "values": values})
                for rec in self.eval_alarms(cfg, values, ts):
                    await self.broadcast({"type": "alarm", "record": rec})
                self.last_err.pop(dev_id, None)
            except Exception as e:
                if self.last_err.get(dev_id) != str(e):
                    self.last_err[dev_id] = str(e)
                    print(f"[警告] 设备 {cfg.get('name', dev_id)} 读取失败: {e}")
                await self.broadcast({"type": "error", "deviceId": dev_id,
                                      "message": f"PLC 读取失败：{e}"})
            await asyncio.sleep(interval)


# ---------------------------------------------------------------- 访问口令
def resolve_password(cli_value, bridge_dir: Path):
    """访问口令解析：--password 参数优先；否则读 bridge/password.txt 首行（去空白）。"""
    if cli_value:
        return cli_value.strip()
    f = bridge_dir / "password.txt"
    if not f.exists():
        return ""
    try:
        lines = f.read_text(encoding="utf-8-sig").splitlines()
        return lines[0].strip() if lines else ""
    except Exception as e:
        print(f"[警告] password.txt 读取失败（本次启动未启用口令）: {e}")
        return ""


def token_ok(request) -> bool:
    """校验访问口令；未设置口令时恒通过。"""
    pwd = request.app.get("password", "")
    if not pwd:
        return True
    return request.query.get("token", "") == pwd


# ---------------------------------------------------------------- WebSocket
async def auth_check_handler(request):
    """口令自检端点：前端用 200/401 区分「口令错误」与「桥接断开/网络不通」。"""
    pwd = request.app.get("password", "")
    if not pwd:
        return web.json_response({"ok": True, "authRequired": False})
    if request.query.get("token", "") == pwd:
        return web.json_response({"ok": True, "authRequired": True})
    print(f"[安全] 口令校验失败（auth-check，来源 {request.remote or '?'})")
    return web.json_response({"ok": False}, status=401)


async def ws_handler(request):
    if not token_ok(request):
        print(f"[安全] 口令校验失败，已拒绝 WebSocket 连接（来源 {request.remote or '?'})")
        return web.json_response({"ok": False, "error": "invalid token"}, status=401)
    ws = web.WebSocketResponse(heartbeat=25)
    await ws.prepare(request)
    monitor: Monitor = request.app["monitor"]
    monitor.clients.add(ws)
    print("[连接] 新的客户端接入")
    try:
        # 连接建立即同步报警历史（与是否已注册设备无关，保证新手机也能拿到全部历史）
        await ws.send_json({"type": "alarms",
                            "records": monitor.store.recent_alarms(SYNC_ALARM_COUNT)})
    except Exception:
        pass
    try:
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                try:
                    data = json.loads(msg.data)
                except ValueError:
                    continue
                mtype = data.get("type")
                if mtype == "config":
                    dev = data.get("device")
                    if dev and dev.get("id"):
                        dev["variables"] = dev.get("variables", []) or []
                        # 页面刷新档位（PRD A3：切换后 ≤2 个周期生效）权威覆盖设备轮询间隔
                        try:
                            interval = float(data.get("interval") or 0)
                        except (TypeError, ValueError):
                            interval = 0
                        if 0.5 <= interval <= 60:
                            dev["pollInterval"] = interval
                        dev.setdefault("pollInterval", 2)
                        monitor.store.register(dev)
                        monitor.ensure_task(dev["id"])
                        print(f"[配置] 设备 {dev.get('name', '?')} 已注册"
                              f"（{len(dev['variables'])} 个变量，7×24 监控中）")
                        await ws.send_json({"type": "ack", "deviceId": dev["id"]})
                    else:
                        await ws.send_json({"type": "ack", "deviceId": ""})
                elif mtype == "unregister":
                    dev_id = data.get("deviceId")
                    if dev_id in monitor.store.devices:
                        monitor.store.unregister(dev_id)
                        monitor.stop_task(dev_id)
                        print(f"[配置] 设备 {dev_id} 已停止监控")
            elif msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE, WSMsgType.CLOSING):
                break
    finally:
        monitor.clients.discard(ws)
        print("[断开] 客户端离开")
    return ws


# ---------------------------------------------------------------- 启动
def main():
    global DEMO
    ap = argparse.ArgumentParser(description="plc功能监控 桥接服务")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--demo", action="store_true", help="模拟模式（不连接真实 PLC）")
    ap.add_argument("--password", default="",
                    help="访问口令（设置后 WS 连接需携带 ?token=口令；也可用 bridge/password.txt 文件）")
    ap.add_argument("--data-dir", default=None,
                    help="数据目录（默认 bridge/data；模拟模式 bridge/data-demo）")
    args = ap.parse_args()
    DEMO = args.demo

    if not DEMO and not HAS_S7:
        print("[错误] 未安装 python-snap7，无法连接真实 PLC。")
        print("       执行: pip install python-snap7  或先用 --demo 模式调试。")
        raise SystemExit(1)

    data_dir = (Path(args.data_dir) if args.data_dir
                else FRONTEND_DIR / "bridge" / ("data-demo" if DEMO else "data"))
    store = Store(data_dir)
    monitor = Monitor(store)
    password = resolve_password(args.password, Path(__file__).resolve().parent)

    app = web.Application()
    app["monitor"] = monitor
    app["password"] = password

    async def on_start(app_):
        await monitor.start_all()

    app.on_startup.append(on_start)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/auth-check", auth_check_handler)
    app.router.add_get("/", lambda r: web.FileResponse(FRONTEND_DIR / "index.html"))
    app.router.add_static("/", FRONTEND_DIR, show_index=True)

    ip = local_ip()
    print("=" * 52)
    print("  plc功能监控 — 桥接服务已启动" + ("（模拟模式）" if DEMO else ""))
    print(f"  数据目录: {data_dir}")
    print(f"  手机浏览器打开:  http://{ip}:{args.port}")
    print(f"  访问口令: {'已启用（连接需携带口令）' if password else '未启用（局域网内任何人可查看数据）'}")
    print(f"  按 Ctrl+C 停止")
    print("=" * 52)
    web.run_app(app, host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
