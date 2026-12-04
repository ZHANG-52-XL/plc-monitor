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
import concurrent.futures
import json
import logging
import math
import random
import socket
import sys
import time
import uuid
from logging.handlers import RotatingFileHandler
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

LOG = logging.getLogger("bridge")


class _NoConnResetFilter(logging.Filter):
    """ConnectionResetError（客户端强断）是局域网常态，不落盘不刷屏。"""
    def filter(self, record):
        exc = record.exc_info[1] if record.exc_info else None
        return not isinstance(exc, ConnectionResetError)


def setup_logging(data_dir: Path):
    """桥接全程写 data 目录下 bridge.log（滚动 512KB×2）：
    控制台窗口被误关/进程崩溃后，崩溃前的错误现场仍可追溯。"""
    file_h = RotatingFileHandler(data_dir / "bridge.log",
                                 maxBytes=512 * 1024, backupCount=2, encoding="utf-8")
    file_h.addFilter(_NoConnResetFilter())
    file_h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    console_h = logging.StreamHandler(sys.stdout)
    console_h.setFormatter(logging.Formatter("%(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(file_h)
    root.addHandler(console_h)
    # snap7 库自身每轮询周期刷 "Disconnected from ..."/"S7Client initialized"，
    # PLC 未接线时观感如同崩溃循环——压到 WARNING 级
    logging.getLogger("snap7").setLevel(logging.WARNING)


def _loop_exception_handler(loop, context):
    """asyncio 异常兜底：客户端强断（ConnectionResetError）静默；其余异常落盘。"""
    exc = context.get("exception")
    if isinstance(exc, ConnectionResetError):
        return
    LOG.error("asyncio 事件循环异常: %s", context.get("message"),
              exc_info=exc if exc is not None else None)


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
def _decode_values(client, variables):
    """用已连接的 snap7 客户端逐个读变量，返回 {name: value}。任一变量失败都会抛异常。"""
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


def read_variables(ip, rack, slot, port, variables):
    """一次性读取（兼容接口，测试用）：新建客户端→读→销毁。
    生产轮询路径请用 S7Session（长连接），避免高频建拆原生客户端。"""
    client = snap7.client.Client()
    try:
        client.connect(ip, rack, slot, port)
        return _decode_values(client, variables)
    finally:
        try:
            client.disconnect()
            client.destroy()
        except Exception:
            pass


class S7Session:
    """设备长连接会话：复用 TCP 连接 + 连续失败达阈值后重建原生客户端。

    背景：旧实现每个轮询周期新建/销毁 snap7 原生客户端（每设备每分钟约 30 次
    TCP 建连+拆连），是 python-snap7 原生崩溃（无 traceback 闪退）的高危模式；
    长连接既消除该风险，也大幅减少对 S7-1200 连接资源的占用。"""
    MAX_FAILS_BEFORE_REBUILD = 5

    def __init__(self):
        self.client = None
        self.key = None      # (ip, rack, slot, port)
        self.fails = 0

    def close(self):
        """释放原生客户端（幂等）。"""
        if self.client is not None:
            try:
                self.client.disconnect()
            except Exception:
                pass
            try:
                self.client.destroy()
            except Exception:
                pass
            self.client = None

    def read(self, key, variables):
        """读取一轮变量。失败时断开会话并计数；连续失败达阈值则销毁重建
        （重置原生库状态，防劣化），下个周期自动重连。"""
        if self.key != key:
            self.close()
            self.key = key
        try:
            if self.client is None:
                ip, rack, slot, port = key
                self.client = snap7.client.Client()
                self.client.connect(ip, rack, slot, port)
            values = _decode_values(self.client, variables)
            self.fails = 0
            return values
        except Exception:
            self.fails += 1
            if self.client is not None:
                try:
                    self.client.disconnect()
                except Exception:
                    pass
                if self.fails >= self.MAX_FAILS_BEFORE_REBUILD:
                    self.close()
                    self.fails = 0
            raise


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
        self.deleted_file = self.dir / "deleted.json"   # 软删除墓碑：防止离线端重连时复活已删设备
        self.devices = {}   # id -> device cfg
        self.alarms = []    # 报警记录列表，新的在前
        self.deleted = []   # 已删除的设备 id（墓碑）
        self._load()

    def _load(self):
        if self.devices_file.exists():
            try:
                arr = json.loads(self.devices_file.read_text(encoding="utf-8"))
                self.devices = {d["id"]: d for d in arr if d.get("id")}
            except Exception as e:
                LOG.warning("devices.json 读取失败（已忽略）: %s", e)
        if self.alarms_file.exists():
            try:
                self.alarms = json.loads(self.alarms_file.read_text(encoding="utf-8"))
            except Exception as e:
                LOG.warning("alarms.json 读取失败（已忽略）: %s", e)
        if self.deleted_file.exists():
            try:
                self.deleted = json.loads(self.deleted_file.read_text(encoding="utf-8"))
            except Exception as e:
                LOG.warning("deleted.json 读取失败（已忽略）: %s", e)

    def save_devices(self):
        _atomic_write(self.devices_file, list(self.devices.values()))

    def save_deleted(self):
        _atomic_write(self.deleted_file, self.deleted)

    def save_alarms(self):
        _atomic_write(self.alarms_file, self.alarms)

    def register(self, dev):
        if dev["id"] in self.deleted:
            self.deleted.remove(dev["id"])   # 删除后重新添加 → 撤销墓碑
            self.save_deleted()
        self.devices[dev["id"]] = dev
        self.save_devices()

    def unregister(self, dev_id):
        if dev_id in self.devices:
            del self.devices[dev_id]
            self.save_devices()
            if dev_id not in self.deleted:
                self.deleted.append(dev_id)   # 立墓碑：其他离线端重连提交该设备时将被过滤
                self.save_deleted()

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
        self.last_err = {}          # device_id -> (msg, ts) 上次打印的错误与时间（60 秒节流）
        self._had_err = set()       # 出现过错误、尚未打印「已恢复」的设备
        self.sessions = {}          # device_id -> S7Session（真实模式长连接）
        self.pools = {}             # device_id -> 单线程执行器（snap7 阻塞调用移出事件循环）

    def _executor(self, dev_id):
        """每设备一个单线程执行器：会话被固定在同一线程使用，且不会并发。"""
        ex = self.pools.get(dev_id)
        if ex is None:
            ex = concurrent.futures.ThreadPoolExecutor(
                max_workers=1, thread_name_prefix=f"s7-{str(dev_id)[:6]}")
            self.pools[dev_id] = ex
        return ex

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
            LOG.info("[监控] 恢复 %d 台设备的 7×24 监控", len(self.store.devices))

    def ensure_task(self, dev_id):
        if dev_id not in self.tasks or self.tasks[dev_id].done():
            self.tasks[dev_id] = asyncio.create_task(self._monitor(dev_id))

    def stop_task(self, dev_id):
        t = self.tasks.pop(dev_id, None)
        if t:
            t.cancel()
        sess = self.sessions.pop(dev_id, None)
        if sess:
            sess.close()
        ex = self.pools.pop(dev_id, None)
        if ex:
            ex.shutdown(wait=False)

    async def broadcast_devices(self):
        """把权威设备列表 + 删除墓碑广播给所有在线客户端（跨端配置实时同步）。"""
        await self.broadcast({"type": "devices", "devices": list(self.store.devices.values()),
                              "deleted": list(self.store.deleted)})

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
        loop = asyncio.get_running_loop()
        while dev_id in self.store.devices:
            cfg = self.store.devices[dev_id]
            interval = max(1.0, float(cfg.get("pollInterval") or 2))
            try:
                if DEMO:
                    values = demo_values(cfg)
                else:
                    key = (cfg["ip"], int(cfg.get("rack", 0)),
                           int(cfg.get("slot", 1)), int(cfg.get("port", 102)))
                    sess = self.sessions.setdefault(dev_id, S7Session())
                    # snap7 为阻塞原生调用（PLC 不可达时 connect 可能秒级超时），
                    # 移入独立线程执行：事件循环不被拖住，WS 心跳与页面始终流畅
                    values = await loop.run_in_executor(
                        self._executor(dev_id), sess.read, key,
                        cfg.get("variables", []))
                ts = int(time.time() * 1000)
                await self.broadcast({"type": "data", "deviceId": dev_id,
                                      "ts": ts, "values": values})
                for rec in self.eval_alarms(cfg, values, ts):
                    await self.broadcast({"type": "alarm", "record": rec})
                self.last_err.pop(dev_id, None)
                if dev_id in self._had_err:
                    self._had_err.discard(dev_id)
                    LOG.info("设备 %s 读取已恢复", cfg.get("name", dev_id))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                # 同一设备 60 秒内最多打印一条（PLC 未接线时避免刷屏观感如同崩溃循环）；
                # 广播给前端不受影响（状态卡实时显示「PLC 异常」）
                now = time.time()
                prev = self.last_err.get(dev_id)
                if prev is None or now - prev[1] >= 60:
                    self.last_err[dev_id] = (str(e), now)
                    self._had_err.add(dev_id)
                    LOG.warning("设备 %s 读取失败: %s", cfg.get("name", dev_id), e)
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
        LOG.warning("password.txt 读取失败（本次启动未启用口令）: %s", e)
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
    LOG.warning("[安全] 口令校验失败（auth-check，来源 %s）", request.remote or "?")
    return web.json_response({"ok": False}, status=401)


async def ws_handler(request):
    if not token_ok(request):
        LOG.warning("[安全] 口令校验失败，已拒绝 WebSocket 连接（来源 %s）", request.remote or "?")
        return web.json_response({"ok": False, "error": "invalid token"}, status=401)
    ws = web.WebSocketResponse(heartbeat=25)
    await ws.prepare(request)
    monitor: Monitor = request.app["monitor"]
    monitor.clients.add(ws)
    LOG.info("[连接] 新的客户端接入")
    try:
        # 连接建立即同步报警历史（与是否已注册设备无关，保证新手机也能拿到全部历史）
        await ws.send_json({"type": "alarms",
                            "records": monitor.store.recent_alarms(SYNC_ALARM_COUNT)})
        # 并推送权威设备列表与墓碑：新端连上即可看到其他端添加的设备（跨端同步）
        await ws.send_json({"type": "devices", "devices": list(monitor.store.devices.values()),
                            "deleted": list(monitor.store.deleted)})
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
                        LOG.info("[配置] 设备 %s 已注册（%d 个变量，7×24 监控中）",
                                 dev.get("name", "?"), len(dev["variables"]))
                        await ws.send_json({"type": "ack", "deviceId": dev["id"]})
                        await monitor.broadcast_devices()   # 跨端同步：其他在线客户端即时收到
                    else:
                        await ws.send_json({"type": "ack", "deviceId": ""})
                elif mtype == "unregister":
                    dev_id = data.get("deviceId")
                    if dev_id in monitor.store.devices:
                        monitor.store.unregister(dev_id)
                        monitor.stop_task(dev_id)
                        LOG.info("[配置] 设备 %s 已停止监控", dev_id)
                        await monitor.broadcast_devices()   # 跨端同步：其他在线客户端即时移除
                elif mtype == "sync-devices":
                    # 客户端连上后提交本地设备（离线期间新增的）；已立墓碑的过滤，防止复活
                    added = 0
                    for dev in (data.get("devices") or []):
                        if not dev.get("id") or dev["id"] in monitor.store.deleted:
                            continue
                        dev["variables"] = dev.get("variables", []) or []
                        dev.setdefault("pollInterval", 2)
                        monitor.store.register(dev)
                        monitor.ensure_task(dev["id"])
                        added += 1
                    if added:
                        LOG.info("[同步] 客户端提交 %d 台设备已并入监控", added)
                    await monitor.broadcast_devices()
            elif msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE, WSMsgType.CLOSING):
                break
    finally:
        monitor.clients.discard(ws)
        LOG.info("[断开] 客户端离开")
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
        LOG.error("未安装 python-snap7，无法连接真实 PLC。")
        LOG.error("       执行: pip install python-snap7  或先用 --demo 模式调试。")
        raise SystemExit(1)

    data_dir = (Path(args.data_dir) if args.data_dir
                else FRONTEND_DIR / "bridge" / ("data-demo" if DEMO else "data"))
    setup_logging(data_dir)
    store = Store(data_dir)
    monitor = Monitor(store)
    password = resolve_password(args.password, Path(__file__).resolve().parent)

    app = web.Application()
    app["monitor"] = monitor
    app["password"] = password

    async def on_start(app_):
        asyncio.get_running_loop().set_exception_handler(_loop_exception_handler)
        await monitor.start_all()

    app.on_startup.append(on_start)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/auth-check", auth_check_handler)
    app.router.add_get("/", lambda r: web.FileResponse(FRONTEND_DIR / "index.html"))
    app.router.add_static("/", FRONTEND_DIR, show_index=True)

    ip = local_ip()
    LOG.info("=" * 52)
    LOG.info("  plc功能监控 — 桥接服务已启动" + ("（模拟模式）" if DEMO else ""))
    LOG.info("  数据目录: %s", data_dir)
    LOG.info("  手机浏览器打开:  http://%s:%s", ip, args.port)
    LOG.info("  访问口令: %s", "已启用（连接需携带口令）" if password else "未启用（局域网内任何人可查看数据）")
    LOG.info("  日志文件: %s（崩溃后可从此追溯现场）", data_dir / "bridge.log")
    LOG.info("  按 Ctrl+C 停止")
    LOG.info("=" * 52)
    try:
        web.run_app(app, host=args.host, port=args.port, print=None)
    except BaseException as e:
        # EADDRINUSE：Windows WSAEADDRINUSE=10048（注意：异常对象的 winerror 为 None，
        # 端口号在 errno 里）；POSIX: EADDRINUSE=48/98, EADDRNOTAVAIL=99
        if isinstance(e, OSError) and getattr(e, "errno", None) in (48, 98, 99, 10048):
            LOG.error("端口 %s 已被占用——可能已有一个桥接在运行（或被其他程序占用）。", args.port)
            LOG.error("       处理：先关闭已在运行的桥接窗口；或用 --port 换端口启动。")
            for ex in monitor.pools.values():
                ex.shutdown(wait=False, cancel_futures=True)   # 加速退出（不等卡住的 PLC 连接）
            raise SystemExit(3)
        raise


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except SystemExit:
        raise
    except BaseException:
        LOG.exception("桥接进程异常退出（详见上方堆栈）")
        raise
