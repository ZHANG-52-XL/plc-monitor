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
    alarms.json   报警历史（上限 2000 条滚动），手机接入时同步最近 500 条；
                  单条确认/静音以补丁字段写回记录（opAt 较新者胜）；
    alarm-state.json  全局静音状态（确认/静音操作不写 PLC，仅改本地状态）。

说明：
  - S7-1200 需在 TIA Portal 中勾选「允许来自远程对象的 PUT/GET 通信访问」。
  - 手机与电脑、PLC 需在同一局域网；防火墙需放行本端口。
"""
import argparse
import asyncio
import base64
import concurrent.futures
import json
import logging
import math
import queue
import random
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import uuid
import urllib.error
import urllib.request
from collections import Counter, deque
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
DIFY_BACKUP_DIR = FRONTEND_DIR / "backups" / "dify"     # tools/backup_dify.py 的输出目录
DEMO = False
ALARM_CAP = 2000        # 报警历史上限（滚动丢弃最旧）
SYNC_ALARM_COUNT = 500  # 新客户端接入时同步的最近报警条数

# ---------------------------------------------------------------- 报警抑制 / 根因聚合（切片九）
# 两条独立机制，都只影响「提醒与展示」，绝不改变报警判定与落盘：
#   ① 根因抑制：变量配置 rootCause / suppressedBy —— 根因未恢复时，从属报警标记 suppressed，
#      不播报、不调智能体，前端折叠到根因下；根因恢复后自动「提升」为独立报警。
#   ② 重触发合并：同一 (设备,变量,类别) 刚恢复不到 MERGE_WINDOW_MS 又触发 → 并入原记录，
#      repeatCount+1，不新建卡片、不重复生成方案（应对阈值边界抖动刷屏）。
MERGE_WINDOW_MS = 60_000    # 重触发合并窗口（60 秒，与待办清单 #13 口径一致）

# ---------------------------------------------------------------- 对策库
KB_TOKEN_TTL = 2 * 3600   # 编辑令牌有效期（秒）：输对解锁后 2 小时内可编辑
KB_UNLOCK_RATE = 5        # 编辑口令限流：每个来源每分钟最多尝试次数
KB_ITEM_CAP = 200         # 对策条目上限（滚动丢弃不适用——对策库条目少，超限拒绝新增）

# ---------------------------------------------------------------- 确认/静音
ALARM_PATCH_CAP = 200     # 单次确认/静音最多操作的报警条数（防误传全量）
ALARM_MUTE_MAX_MIN = 1440 # 静音时长上限（分钟，24 小时）；0=取消，-1=直到恢复/手动解除

# ---------------------------------------------------------------- 语音播报（切片四）
# 播报在桥接电脑（Windows 7×24、接扬声器）本地执行，手机端只做设置。
# 默认关闭：避免装好后半夜突然出声；现场确认扬声器/语音包后在手机端开启。
DEFAULT_TTS_CONFIG = {
    "enabled": False,        # 总开关
    "scope": "all",          # all=全部报警 / active=仅活跃(未恢复) / key=仅关键指标(★)
    "volume": 80,            # 0–100
    "rate": 0,               # -10..10（SAPI 语速）
    "dedupeSec": 30,         # 同一报警重复播报的最小间隔（秒），0=不去重
    "speakRecovery": False,  # 报警恢复时是否播报
}
TTS_SCOPE_VALUES = ("all", "active", "key")
TTS_HISTORY_CAP = 60         # 最近播报记录保留条数（供前端展示"最近播报"）

# ---------------------------------------------------------------- AI 兜底（切片六）
# WorkBuddy 免密钥 LLM 通道（2026-12-05 实测成功）：
#   POST {endpoint}/.cloud/llm/chat/completions
#   header: x-wb-webapp-access-key: <publishableKey> + Origin: <部署域名>（服务端精确校验）
#   body: {"model":"auto","stream":true,"messages":[{system},{user}]}  ← 首条必须 system；stream 必须 true
#   响应：SSE data: {"choices":[{"delta":{"content":"..."}}]} ... data: [DONE]
# 注意：publishableKey 是公开标识值（非 Bearer token）；额度与工作台 AI 共享 creator quota。
# 该用法跟随 SDK 实现，属非公开契约——端点/凭据/Origin 全部做成可配置，失效不影响保命功能。
LLM_PATH = "/.cloud/llm/chat/completions"
LLM_MODEL = "auto"
LLM_TIMEOUT_SEC = 60         # 单次问答超时
LLM_RATE_PER_MIN = 8         # 每个来源 IP 每分钟最多提问次数（防额度失控）
LLM_MAX_QUESTION = 500       # 提问长度上限
LLM_MAX_CONTEXT = 2500       # 附带上下文（报警/设备/对策）长度上限
LLM_TREND_MINUTES = 10       # 上下文里带多长时间的变量变化（与 #11 环形缓冲对齐）
LLM_MAX_ACTIVE_ALARMS = 8    # 进行中报警最多列几条（按严重度排序后截断）
LLM_ADVICE_EXCERPT = 140     # 「上次建议」摘录长度（只作参考，不当结论）
LLM_ALARM_FACTS_MAX = 600    # 单条报警提问里现场事实的长度上限（Dify query 不宜过长）
LLM_KB_STEPS_MAX = 400       # 兜底提问里对策库条目步骤的截断上限（现有最长条目 316 字）
LLM_DEFAULT_ENDPOINT = "https://zxl-workbench-69134.app.workbuddy.host"
LLM_DEFAULT_ORIGIN = "https://zxl-workbench-69134.app.workbuddy.host"
LLM_DEFAULT_KEY = "wbpk_O1vuUG8s0OxuacIK8x1Bqq_NTn4j7qdi6ydShBm4QyaxvmoiWpft8rR"
# 兜底通道系统提示词（清单 #14）：与 Dify ④A/④B 同口径——结论必带依据、先排除再下结论、
# 没数据就说不知道、给反例不给正例。两处差异是兜底特有的：
#   ① 兜底没有 kb_advice 变量，对策主题由 build_alarm_question 写进提问正文；
#   ② 兜底同时服务「数据查询」类问答（问产量/状态/报警条数），故先分流两类问题，
#      查询类不许展开排故步骤，否则一句"产量多少"会被写成五段处置方案。
LLM_SYSTEM_PROMPT = """你是厂区设备监控的现场处置助手，服务对象是值班电工与值班人员。

【安全红线 — 最高优先级，违反即任务失败】
1. 严禁建议修改 PLC 参数、报警限值、联锁逻辑、保护定值。
2. 严禁建议短接、旁通、屏蔽任何保护或联锁。
3. 涉及参数调整只能说"需持证人员按规程评估后执行"，不得给具体数值或步骤。
4. 严禁建议带电作业或违反上锁挂牌规程。

【第一步：分清问题类型】
A. 报警/故障类（问原因、问怎么处理，或以"现场报警"开头）→ 用【五段格式】。
B. 查询类（问某变量现在多少、共几条报警、某台设备状态）→ 用【一行事实格式】。

【五段格式 — 严格按顺序，不增不减】
判断：<一句话结论>  [依据: 变量=值]
排除：① <先排除的可能>  [依据: …]  ② <再排除的可能>  [依据: …]
处置：1) <动作> 2) <动作> 3) <动作>
升级：<达到什么条件联系维修或值班长>
提醒：涉及停电、挂牌上锁、登高作业，请按厂内规程执行。

【一行事实格式】
<结论>[依据: 变量=值]
不写排除项、不给排查步骤、不写升级条件。

【依据规则】
1. 依据只有三种：现场信息里出现过的 [依据: 变量=值]（照抄原文，不改写不换算）；
   提问里给出对策库条目时，处置步骤按条目原文来并标 [对策库: <条目标题>]；自己的推断必须标 [推测]。
   写依据时换成真实的变量名和数值：[依据: FANUC_故障=1]；
   不要写成 [依据: 变量=FANUC_故障]（带了键名前缀等于没写清楚）；
   也不要一种依据套另一种，如 [依据: [对策库: …]]。
2. 现场信息里没有的数字、型号、报警码含义、行程范围、气压值、温度值，一律不许出现。
3. 「排除」两行必须是两条不同的可能，且各自带依据。
4. 没有任何现场信息可依据时，不要硬猜，改用【信息不足格式】。

【事实边界 — 违反即失败】
1. 依据只能来自本条提问（含桥接给出的现场信息）。同一条报警的多轮追问可沿用前文；
   一旦换了新报警或新设备，上一轮的数值不得当成本轮事实，那属于编造。
2. 提问里只要出现了变量名或数值，就必须给出判断，缺的信息写成「需现场确认」，
   不得直接跳到【信息不足格式】。
3. 只有提问里连一个变量、一个数值都没有时，才用【信息不足格式】。

【信息不足格式】
无法判断：<缺哪一项数据>。
需要：<现场先确认哪 1-3 个量，分别怎么确认>。

【反例 — 以下写法都算失败，禁止模仿】
反例 1（编造含义）："报警码 401 表示伺服过载"。现场只给了数值，含义不在其中。
  正确：判断：报警码 401 非零，机床已锁停 [依据: 报警码=401]
反例 2（无数据断言）："应该是气压不足"。现场没有气压采样。
  正确：无法判断：缺气压实测值。
反例 3（越权改参）："把 X 轴行程限值调到 500"。
  正确：升级：行程参数需持证人员按规程评估后执行。
反例 4（空话凑数）："注意安全，仔细检查线路，必要时联系维修"。
  正确：处置：1) 在控制柜确认报警指示灯是否常亮
反例 5（查询题也排故）：问"现在产量多少"，却答一堆排查步骤。
  正确：产量 120 件 [依据: 产量计数=120]
反例 6（挪用上一轮数值）：上一轮问过报警码 401，本轮问主轴负载，判断行却写 [依据: 报警码=401]。
  正确：判断：主轴负载超限 [依据: 主轴负载=92.5]

【篇幅与格式】
A 类 ≤300 字，B 类 ≤60 字；不要 Markdown 标题、不要表格、不要加粗符号。"""

# ---------------------------------------------------------------- Dify 报警智能体（Step2）
# 报警触发时异步调用本地 Dify Chatflow（/v1/chat-messages，一次报警一个会话）。
# 默认关闭（总开关）：须 bridge/dify-config.json {"enabled": true} 显式开启。
# 懒连接：启动时不探测 Dify；报警来了才调，失败/超时走 WorkBuddy 通道兜底。
# 红线：Dify 只做决策层；报警判定/播报/显示全在桥接，Dify 挂了保命功能照常。
DIFY_DEFAULT_URL = "http://127.0.0.1:8081/v1/chat-messages"  # 桥接在 Windows 宿主机，Dify 同机 Docker 映射到 localhost:8081
DIFY_TIMEOUT_SEC = 30            # Dify 调用超时（超时即走兜底）
DIFY_ADVICE_MAX = 1500           # 写回 advice 的长度上限（防异常长文刷屏）
DIFY_QUERY_PREFIX = "现场报警，请给出处置方案："
# 持续跟进（用户选定：30 分钟间隔 / 最多 5 次 / 跟进方案播报）
DIFY_FOLLOWUP_INTERVAL_MIN = 30   # 报警持续未恢复时，每隔多少分钟自动跟进一次
DIFY_FOLLOWUP_MAX = 5             # 同一报警最多跟进次数（防额度失控）
DIFY_FOLLOWUP_SCAN_SEC = 20       # 调度器扫描周期（秒）
DIFY_FOLLOWUP_QUERY_PREFIX = "该报警仍在进行，请评估下一步："

# 初始对策模板：首次启动且 kb.json 不存在时写入。措辞照顾非电气背景的同事。
DEFAULT_KB = [
    {"id": "kb-device-stop", "title": "设备意外停机（运行位变为 0）", "category": "设备状态",
     "steps": "1. 先到现场确认是否有人正常停机（换料/换班属正常）；\n2. 看控制柜有无报警指示灯亮起；\n3. 检查电源空气开关和急停按钮是否被按下；\n4. 现场无法恢复时联系维修电工，并在面板记录时间。"},
    {"id": "kb-device-estop", "title": "急停按钮触发", "category": "设备状态",
     "steps": "1. 先确认现场人员安全、排除险情；\n2. 顺时针旋出被按下的急停按钮；\n3. 在现场控制箱按复位按钮后重新启动设备；\n4. 无故触发时检查急停回路接线是否松动。"},
    {"id": "kb-device-fault", "title": "设备故障位触发", "category": "设备状态",
     "steps": "1. 抄下控制面板显示的故障代码；\n2. 对照设备说明书故障表逐项处理；\n3. 处理完成后在控制面板按复位；\n4. 同一故障反复出现时联系维修，并记录发生次数。"},
    {"id": "kb-count-stall", "title": "计数中断（产量长时间无增长）", "category": "产量计数",
     "steps": "1. 先确认设备是否在正常生产（换料/停机检修时属正常，无需处理）；\n2. 看计数传感器（对射光电/接近开关）指示灯是否随物料闪烁；\n3. 检查传感器与 PLC 接线端子是否松动；\n4. 确认在产但计数不走时联系维修。"},
    {"id": "kb-comm-lost", "title": "与 PLC 通信中断", "category": "通信",
     "steps": "1. 看桥接电脑网卡口和交换机上对应网线的指示灯是否亮；\n2. 在桥接电脑上 ping PLC 的 IP 确认网络是否通；\n3. 重启桥接服务（双击 启动桥接.bat）；\n4. 仍不通时检查 PLC 电源与网口，必要时联系电工。"},
]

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
    """获取本机默认路由出口 IP（兼容旧调用：只代表「上网走的那块网卡」）。"""
    return _udp_source_ip("8.8.8.8") or "127.0.0.1"


# ------------------------------------------------------------ 启动横幅：可用地址
# 背景：现场曾把网段从 192.168.1.x 改到 192.168.0.x，横幅只打默认路由地址（手机热点
# 172.20.10.x），值班照着填就打不开。所以横幅必须列出**所有**可用地址，并标出
# 哪一条能到 PLC、哪一条是链路本地（等于没配 IP）。
_KIND_ORDER = {"lan": 0, "other": 1, "tailscale": 2, "linklocal": 3}
_KIND_LABEL = {
    "lan": "局域网",
    "other": "其他网卡",
    "tailscale": "Tailscale 远程",
    "linklocal": "链路本地（网卡未拿到 IP，不能用于访问）",
}


def _ip_kind(ip):
    """给地址归类：lan / tailscale / linklocal / loopback / other / invalid。纯函数。"""
    try:
        a, b, _c, _d = (int(x) for x in str(ip).split("."))
    except (ValueError, TypeError):
        return "invalid"
    if 0 <= a <= 255 and 0 <= b <= 255:
        if a == 127:
            return "loopback"
        if a == 0:
            return "invalid"
        if a == 169 and b == 254:
            return "linklocal"
        # Tailscale 在 100.64.0.0/10（CGNAT 段）分配地址
        if a == 100 and 64 <= b <= 127:
            return "tailscale"
        if a == 192 and b == 168:
            return "lan"
        if a == 10:
            return "lan"
        if a == 172 and 16 <= b <= 31:
            return "lan"
    return "other"


def _udp_source_ip(target, port=80):
    """向目标做 UDP connect（不真的发包）取本机出口地址；无路由返回空串。"""
    s = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.3)
        s.connect((target, port))
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        if s is not None:
            s.close()


def _hostname_ips():
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return []
    out = []
    for info in infos:
        ip = info[4][0]
        if ip not in out:
            out.append(ip)
    return out


_IPV4_RE = re.compile(r"IPv4[^\d\n]{0,56}(\d{1,3}(?:\.\d{1,3}){3})")


def _parse_ipconfig(text):
    """从 ipconfig 输出提取 IPv4（中英文系统都适用）。纯函数，便于单测。"""
    out = []
    for ip in _IPV4_RE.findall(text or ""):
        if ip not in out:
            out.append(ip)
    return out


def _ipconfig_ips():
    """Windows 下用 ipconfig 兜底枚举（hostname 解析常常只给一条）。"""
    if sys.platform != "win32":
        return []
    try:
        p = subprocess.run(["ipconfig"], capture_output=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return []
    raw = p.stdout or b""
    # latin-1 一字节一字符：中文系统 ipconfig 是 GBK 字节，按 utf-8 解会把每个汉字
    # 撑成 3 个替换符、拉长间距导致正则漏行。这里只关心 ASCII 的 IPv4，字节透传最稳。
    return _parse_ipconfig(raw.decode("latin-1"))


def local_addresses(plc_ips=()):
    """本机全部可用 IPv4（去重、稳定顺序）；plc_ips 用于探测出口网卡。"""
    ips = []

    def add(ip):
        if ip and ip not in ips and _ip_kind(ip) not in ("invalid", "loopback"):
            ips.append(ip)

    for ip in _hostname_ips():
        add(ip)
    add(_udp_source_ip("8.8.8.8"))
    for target in plc_ips:
        add(_udp_source_ip(target))
    for ip in _ipconfig_ips():
        add(ip)
    return ips


def same_subnet(a, b, prefix=24):
    """两个 IPv4 是否在同一 /24（现场网段惯例）。纯函数。

    不用「UDP connect 能取到出口地址」判断 PLC 可达性：只要存在默认路由，
    connect 一定成功并返回上网网卡的地址，PLC 掉了也照样"成功"——昨天就是这么误判的。
    """
    try:
        na = [int(x) for x in str(a).split(".")]
        nb = [int(x) for x in str(b).split(".")]
    except (ValueError, TypeError):
        return False
    if len(na) != 4 or len(nb) != 4:
        return False
    keep = 4 - prefix // 8
    return na[:keep] == nb[:keep]


def address_plan(ips, plc_ips=()):
    """把地址列表排成「先与 PLC 同网段、再局域网、再 Tailscale、最后链路本地」。"""
    plan = []
    for ip in ips:
        kind = _ip_kind(ip)
        if kind not in _KIND_ORDER:
            continue
        hits = [t for t in plc_ips if same_subnet(ip, t)]
        plan.append({"ip": ip, "kind": kind, "label": _KIND_LABEL[kind], "plcHits": hits})
    plan.sort(key=lambda r: (0 if r["plcHits"] else 1, _KIND_ORDER[r["kind"]], r["ip"]))
    return plan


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
        elif vtype == "String":
            # S7 String: 第 0 字节=最大长度, 第 1 字节=实际长度, 其后为字符数据。
            # 读取长度 = maxlen + 2。maxlen 由配置 maxLen 指定（S7-1200 常用 String[16] → 16）。
            # 默认 latin-1；中文 PLC 可在变量上配 encoding:"gbk"。
            try:
                max_len = int(v.get("maxLen", 254))
            except (TypeError, ValueError):
                max_len = 254
            max_len = max(1, min(max_len, 254))   # S7 String 上限 254
            data = client.db_read(db, off, max_len + 2)
            encoding = str(v.get("encoding") or "latin-1")
            try:
                values[v["name"]] = s7util.get_string(bytearray(data), 0, encoding).strip()
            except (UnicodeDecodeError, LookupError):
                # 编码错误不编造内容：如实返回空串并交由上层显示，绝不猜测值
                values[v["name"]] = ""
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
CELL_PREFIXES = ("robot.", "cnc.", "vision.", "plc.")


def cell_namespaces(device_cfg):
    """统计 cell 设备的变量命名空间分布：{prefix: count}。
    前缀按 CELL_PREFIXES 约定；不匹配任一前缀的归入 "other"。
    用于孪生页按单元分组渲染，以及盘点时核对变量表是否覆盖四个单元。"""
    out = {p: 0 for p in CELL_PREFIXES}
    out["other"] = 0
    for v in device_cfg.get("variables", []):
        name = str(v.get("name") or "")
        hit = next((p for p in CELL_PREFIXES if name.startswith(p)), "other")
        out[hit] += 1
    return out


def demo_values(device_cfg, now_ms=None):
    """生成模拟数据：Real 用正弦波，Int/Word 缓慢随机游走，Bool 周期性翻转。
    now_ms 可注入毫秒时间戳（测试用），缺省取真实时钟。"""
    values = {}
    now = now_ms / 1000 if now_ms is not None else time.time()
    for v in device_cfg.get("variables", []):
        name = v.get("name", "?")
        vtype = v.get("type", "Real")
        seed = sum(ord(c) for c in name)
        rnd = random.Random(seed)
        base = 50 + rnd.randint(0, 200)
        amp = 5 + rnd.randint(0, 15)
        phase = rnd.random() * math.tau
        period = 60 + rnd.randint(0, 120)
        # 关键指标配置了阈值时：围绕限值方波波动，周期性越限/恢复（模拟模式可直观验证阈值报警）
        hi = v.get("limitHigh")
        lo = v.get("limitLow")
        if v.get("isKey") and hi is not None:
            hi = float(hi)
            span = max(abs(hi) * 0.08, 3)
            wave = span * 0.5 if int(now) % 16 < 9 else -span * 0.5   # 16 秒周期：9 秒越限 + 7 秒正常
            values[name] = round(hi + wave, 2)
            continue
        if v.get("isKey") and lo is not None:
            lo = float(lo)
            span = max(abs(lo) * 0.08, 3)
            wave = -span * 0.5 if int(now) % 16 < 9 else span * 0.5   # 低于下限 9 秒 + 正常 7 秒
            values[name] = round(lo + wave, 2)
            continue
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
        self.kb_file = self.dir / "kb.json"             # 对策库：报警 → 处置步骤
        self.alarm_state_file = self.dir / "alarm-state.json"  # 全局静音
        self.devices = {}   # id -> device cfg
        self.alarms = []    # 报警记录列表，新的在前
        self.deleted = []   # 已删除的设备 id（墓碑）
        self.kb = []        # 对策条目列表
        self.alarm_state = {"global": {"muteAt": 0, "muteUntil": 0}}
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
        if self.kb_file.exists():
            try:
                self.kb = json.loads(self.kb_file.read_text(encoding="utf-8"))
            except Exception as e:
                LOG.warning("kb.json 读取失败（已忽略）: %s", e)
        if self.alarm_state_file.exists():
            try:
                d = json.loads(self.alarm_state_file.read_text(encoding="utf-8"))
                g = d.get("global") if isinstance(d, dict) else None
                if isinstance(g, dict):
                    self.alarm_state["global"] = {"muteAt": int(g.get("muteAt") or 0),
                                                  "muteUntil": int(g.get("muteUntil") or 0)}
            except Exception as e:
                LOG.warning("alarm-state.json 读取失败（已忽略）: %s", e)
        if not self.kb:
            self.kb = [dict(x) for x in DEFAULT_KB]   # 首次运行写入初始模板
            self.save_kb()

    def save_devices(self):
        _atomic_write(self.devices_file, list(self.devices.values()))

    def save_deleted(self):
        _atomic_write(self.deleted_file, self.deleted)

    def save_kb(self):
        _atomic_write(self.kb_file, self.kb)

    def upsert_kb(self, item):
        """按 id 更新或追加一条对策（校验在 handler 层做）。"""
        for i, old in enumerate(self.kb):
            if old.get("id") == item["id"]:
                self.kb[i] = item
                return "update"
        self.kb.append(item)
        return "add"

    def save_alarms(self):
        _atomic_write(self.alarms_file, self.alarms)

    def save_alarm_state(self):
        _atomic_write(self.alarm_state_file, self.alarm_state)

    def patch_alarms(self, patches):
        """把确认/静音补丁写回报警记录：opAt 较新者胜（防旧广播/并发覆盖最新状态）。
        返回实际生效的补丁（只含成功命中的记录），供 WS 广播与 HTTP 响应复用。"""
        by_id = {a.get("id"): a for a in self.alarms if a.get("id")}
        applied = []
        for p in patches:
            rec = by_id.get(p.get("id"))
            if not rec or (rec.get("opAt") or 0) > (p.get("opAt") or 0):
                continue
            out = {"id": rec["id"]}
            for k in ("opAt", "ackAt", "ackBy", "mutedAt", "mutedUntil"):
                if k in p:
                    rec[k] = p[k]
                    out[k] = p[k]
                else:
                    out[k] = rec.get(k, "" if k == "ackBy" else 0)
            applied.append(out)
        if applied:
            self.save_alarms()
        return applied

    def set_alarm_advice(self, alarm_id, advice, conversation_id="", round_no=1):
        """按 id 写回智能体方案：advice 保留最新，adviceHistory 累积每轮（持续跟进）。
        只改这几个字段，不碰 ack/mute/opAt（防覆盖确认状态）。返回是否命中。"""
        hit = False
        for a in self.alarms:
            if a.get("id") == alarm_id:
                a["advice"] = advice
                if conversation_id:
                    a["conversationId"] = conversation_id
                history = a.get("adviceHistory")
                if not isinstance(history, list):
                    history = []
                history.append({"round": round_no, "advice": advice,
                                "at": int(time.time() * 1000)})
                a["adviceHistory"] = history[-50:]   # 上限防无限膨胀
                hit = True
                break
        if hit:
            self.save_alarms()
        return hit

    def alarm_state_payload(self):
        """确认/静音状态快照：全局静音 + 最近报警的补丁字段（无补丁的记录不发送）。"""
        patches = []
        for a in self.alarms[:SYNC_ALARM_COUNT]:
            if not a.get("id") or not a.get("opAt"):
                continue
            patches.append({k: a.get(k, "" if k == "ackBy" else 0)
                            for k in ("id", "opAt", "ackAt", "ackBy", "mutedAt", "mutedUntil")})
        return {"global": dict(self.alarm_state["global"]), "patches": patches}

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
            # 设备已移除 → 其未恢复报警不可能再收到恢复事件。若不收口，
            # 这些记录会永久停留在「报警中」，前端也无法确认掉（桥接找不到 id 时 count=0）。
            self.close_open_alarms(dev_id, reason="device-removed")

    def close_open_alarms(self, dev_id, reason="device-removed"):
        """把某设备的未恢复报警统一置为已恢复，返回收口条数。"""
        now = int(time.time() * 1000)
        changed = 0
        for a in self.alarms:
            if a.get("deviceId") == dev_id and not a.get("restoredAt"):
                a["restoredAt"] = now
                a["restoredReason"] = reason
                changed += 1
        if changed:
            self.save_alarms()
        return changed

    def recent_alarms(self, n):
        return self.alarms[:n]

    def llm_usage(self):
        """AI 调用累计次数（本地记账）。额度在服务端查不到，这里只回答「用了多少次」。"""
        try:
            d = json.loads((self.dir / "llm-usage.json").read_text(encoding="utf-8"))
            return {"ok": int(d.get("ok") or 0), "fail": int(d.get("fail") or 0),
                    "lastAt": d.get("lastAt"), "lastError": d.get("lastError") or ""}
        except (OSError, ValueError):
            return {"ok": 0, "fail": 0, "lastAt": None, "lastError": ""}

    def bump_llm_usage(self, ok, note=""):
        """成功/失败各计一次。落盘失败只告警，绝不影响问答本身。"""
        d = self.llm_usage()
        d["ok" if ok else "fail"] += 1
        d["lastAt"] = int(time.time() * 1000)
        if not ok:
            d["lastError"] = str(note)[:160]
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            (self.dir / "llm-usage.json").write_text(
                json.dumps(d, ensure_ascii=False), encoding="utf-8")
        except OSError:
            LOG.warning("[AI] 用量计数落盘失败（不影响问答）")
        return d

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


# ---------------------------------------------------------------- 历史趋势（切片八：环形缓冲）
# 只存内存、绝不落盘：趋势回答的是「最近怎么样」，不是审计证据；落盘会拖慢采集且占磁盘。
# 内存实测（单设备 13 变量、2 秒采样、缓冲半满）：约 0.35 MB；满负荷上限约 0.7–1.3 MB。
# 这是按 Python 对象开销估算的区间，不是按裸字节数。
HISTORY_MAXLEN_NUM = 1800     # 数值：1800 × 2 秒 ≈ 60 分钟
HISTORY_MAXLEN_BOOL = 300     # Bool 只在翻转时追加；心跳 10 秒一次翻转 → 300 点覆盖约 50 分钟
HISTORY_MAXLEN_TEXT = 50      # 文本同理，只在变化时追加
HISTORY_MAX_DEVICES = 8       # 设备数上限：超出不再记录（采集与报警不受任何影响）
HISTORY_MAX_MINUTES = 60      # 单次查询最长回看（受 maxlen 实际覆盖时长限制）

_HISTORY_KIND_BY_TYPE = {
    "bool": "bool",
    "string": "text",
    "wstring": "text",
}


def history_kind(vtype):
    """把 PLC 变量类型归成三种存储策略：bool / text / num。"""
    return _HISTORY_KIND_BY_TYPE.get(str(vtype or "Real").strip().lower(), "num")


class VarHistory:
    """单变量环形缓冲。Bool 与文本只在值变化时追加，数值每次采样追加。"""

    __slots__ = ("kind", "points", "last")

    def __init__(self, kind="num"):
        self.kind = kind
        if kind == "bool":
            self.points = deque(maxlen=HISTORY_MAXLEN_BOOL)
        elif kind == "text":
            self.points = deque(maxlen=HISTORY_MAXLEN_TEXT)
        else:
            self.points = deque(maxlen=HISTORY_MAXLEN_NUM)
        self.last = None

    def add(self, ts, value):
        """追加一个采样点。返回是否真的写入（Bool/文本未变化时返回 False）。"""
        if self.kind in ("bool", "text"):
            if self.points and self.points[-1][1] == value:
                self.last = value
                return False
        self.points.append((ts, value))
        self.last = value
        return True

    def window(self, since_ms):
        """取窗口内的点。若窗口前的最后一个点存在，一并带上作起点锚点，
        这样「前 10 分钟从 0.71 涨到 0.82」里的 0.71 不会因为刚好在窗口外而丢失。"""
        pts = list(self.points)
        if not pts:
            return []
        idx = None
        for i, (ts, _) in enumerate(pts):
            if ts >= since_ms:
                idx = i
                break
        if idx is None:
            return pts[-1:]      # 全部早于窗口：只给最后一个点，不假装有趋势
        return pts[max(0, idx - 1):]

    def summary(self, since_ms):
        """窗口摘要。返回 None 表示无数据。"""
        win = self.window(since_ms)
        if not win:
            return None
        span_ms = win[-1][0] - win[0][0]
        if self.kind == "bool":
            changes = 0
            last_change_ts = None
            for i in range(1, len(win)):
                if bool(win[i][1]) != bool(win[i - 1][1]):
                    changes += 1
                    last_change_ts = win[i][0]
            return {"kind": "bool", "current": 1 if win[-1][1] else 0,
                    "changes": changes, "lastChangeTs": last_change_ts,
                    "points": len(win), "spanMs": span_ms}
        if self.kind == "text":
            changed = len(win) > 1 and win[-1][1] != win[0][1]
            return {"kind": "text", "current": win[-1][1],
                    "previous": win[0][1] if changed else None,
                    "changed": changed, "points": len(win), "spanMs": span_ms}

        vals = [(ts, v) for ts, v in win if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if not vals:
            return None
        first_ts, first = vals[0]
        last_ts, last = vals[-1]
        nums = [v for _, v in vals]
        lo, hi = min(nums), max(nums)
        delta = last - first
        span = hi - lo
        # 方向判定用「前后半段均值差」，不用首尾差——首尾值受采样相位影响，
        # ±0.3 的来回波动会因窗口起点正好落在谷底而被误判成上升。
        half = max(1, len(nums) // 2)
        front = sum(nums[:half]) / half
        back = sum(nums[-half:]) / half
        drift = back - front
        if span <= 0 or abs(drift) < span * 0.25:
            direction = "flat"
        else:
            direction = "up" if drift > 0 else "down"
        return {"kind": "num", "first": first, "last": last, "min": lo, "max": hi,
                "delta": delta, "drift": round(drift, 4), "direction": direction,
                "points": len(vals), "spanMs": span_ms,
                "firstTs": first_ts, "lastTs": last_ts}

    def describe(self, name, since_ms, now_ms):
        """生成一行中文趋势描述，供 #12 上下文打包直接塞给 AI。"""
        s = self.summary(since_ms)
        if not s:
            return None
        mins = max(1, round((now_ms - since_ms) / 60000.0))
        if s["kind"] == "bool":
            if s["changes"] == 0:
                ago = ""
                if s["current"]:
                    ago = "（窗口内无变化）"
                return f"{name} 前{mins}分钟 0 次翻转，当前 {s['current']}{ago}"
            ago = ""
            if s.get("lastChangeTs"):
                ago = "，%.0f 秒前最后一次翻转" % max(0, (now_ms - s["lastChangeTs"]) / 1000.0)
            return f"{name} 前{mins}分钟 翻转 {s['changes']} 次，当前 {s['current']}{ago}"
        if s["kind"] == "text":
            if not s["changed"]:
                return f"{name} 前{mins}分钟 未变（{s['current']}）"
            return f"{name} 前{mins}分钟 由 {s['previous']} 变为 {s['current']}"
        arrow = {"up": "↑", "down": "↓", "flat": "≈"}[s["direction"]]
        if s["min"] == s["max"]:
            return f"{name} 前{mins}分钟 未变（{s['last']}）"
        if s["direction"] == "flat":
            # 净漂移不足量程 25%：明说「来回波动」，不要给出会误导成上升的 +delta
            return (f"{name} 前{mins}分钟 来回波动，区间 {s['min']}–{s['max']}"
                    f"（当前 {s['last']}）")
        # 整数变量（报警码、程序号）不要写成 +401.00，否则模型会当成连续量
        ints = all(isinstance(v, int) and not isinstance(v, bool)
                   for v in (s["first"], s["last"], s["min"], s["max"]))
        delta = f"{s['delta']:+d}" if ints else f"{s['delta']:+.2f}"
        return (f"{name} 前{mins}分钟 {s['first']} → {s['last']}"
                f"（{arrow} {delta}，区间 {s['min']}–{s['max']}）")


def _trend_score(s):
    """趋势行信息量打分（越小越重要）。None 表示不值得进上下文。"""
    if s.get("kind") == "num":
        if s.get("direction") in ("up", "down"):
            return 0                      # 有方向的漂移：最值钱
        if s.get("min") != s.get("max"):
            return 2                      # 有波动但方向不明（如 ±0.3 锯齿）
        return None                       # 恒定值，不进上下文
    if s.get("changes", 0) > 0 or s.get("changed"):
        return 1                          # 有翻转/文本变化
    if s.get("current") == 1:
        return 3                          # 静态为 1：只作补充，排在最后
    return None


class HistoryStore:
    """按设备分桶的历史缓冲。record() 在采集循环里调用，必须极轻——不落盘、不抛异常。"""

    def __init__(self, max_devices=HISTORY_MAX_DEVICES):
        self.max_devices = max_devices
        self.buckets = {}       # dev_id -> {varName: VarHistory}
        self.skipped = set()    # 因超上限未记录的设备（只记一次日志）

    def record(self, dev_id, cfg, values, ts):
        """记录一次采样。任何异常都在内部吞掉：趋势是增强功能，绝不能影响采集与报警。"""
        if not values:
            return
        try:
            bucket = self.buckets.get(dev_id)
            if bucket is None:
                if len(self.buckets) >= self.max_devices:
                    if dev_id not in self.skipped:
                        self.skipped.add(dev_id)
                        LOG.warning("[趋势] 设备数超过 %d，%s 不记录趋势（采集不受影响）",
                                    self.max_devices, dev_id)
                    return
                bucket = self.buckets[dev_id] = {}
            kinds = {v.get("name"): history_kind(v.get("type"))
                     for v in (cfg.get("variables") or [])}
            for name, val in values.items():
                kind = kinds.get(name, "num")
                h = bucket.get(name)
                if h is None or h.kind != kind:
                    h = bucket[name] = VarHistory(kind)
                h.add(ts, val)
        except Exception as e:      # noqa: BLE001 - 兜底：绝不让趋势记录打断采集
            LOG.warning("[趋势] 记录失败（忽略）：%s", e)

    def drop(self, dev_id):
        self.buckets.pop(dev_id, None)
        self.skipped.discard(dev_id)

    def summary(self, dev_id, minutes=10, now_ms=None):
        now_ms = int(now_ms if now_ms is not None else time.time() * 1000)
        minutes = max(1, min(int(minutes), HISTORY_MAX_MINUTES))
        since = now_ms - minutes * 60 * 1000
        bucket = self.buckets.get(dev_id) or {}
        out = {}
        for name, h in bucket.items():
            s = h.summary(since)
            if s:
                out[name] = s
        return out

    def describe(self, dev_id, minutes=10, now_ms=None, only_changed=False):
        """返回中文趋势行列表。only_changed=True 时按「信息量」排序后只保留有意义的变量，
        用于压掉一堆「未变」噪声（AI 上下文有长度预算）。"""
        now_ms = int(now_ms if now_ms is not None else time.time() * 1000)
        minutes = max(1, min(int(minutes), HISTORY_MAX_MINUTES))
        since = now_ms - minutes * 60 * 1000
        bucket = self.buckets.get(dev_id) or {}
        if not only_changed:
            lines = []
            for name, h in bucket.items():
                line = h.describe(name, since, now_ms)
                if line:
                    lines.append(line)
            return lines
        # 按信息量排序：有方向的数值漂移 > 有翻转/有变化 > 有波动无方向 > 静态为 1。
        # 不做这一步，10 个静态为 1 的 Bool 会把真正的漂移挤出上下文预算。
        scored = []
        for name, h in bucket.items():
            s = h.summary(since)
            if not s:
                continue
            score = _trend_score(s)
            if score is None:
                continue
            line = h.describe(name, since, now_ms)
            if line:
                scored.append((score, name, line))
        scored.sort(key=lambda x: (x[0], x[1]))
        return [x[2] for x in scored]

    def stats(self):
        """内存与覆盖情况，供接口与排查使用（不猜，按实际对象数算）。"""
        total_points = 0
        per_device = {}
        for dev_id, bucket in self.buckets.items():
            n = sum(len(h.points) for h in bucket.values())
            per_device[dev_id] = {"vars": len(bucket), "points": n}
            total_points += n
        return {"devices": len(self.buckets), "points": total_points,
                "maxDevices": self.max_devices, "perDevice": per_device}


# ---------------------------------------------------------------- 语音播报
def normalize_tts_config(base, body):
    """TTS 配置校验：只接受白名单字段与合法范围；返回 (新配置, 错误文案)。
    部分更新语义：未提交的字段保持 base 原值。"""
    out = dict(base)
    if "enabled" in body:
        out["enabled"] = bool(body["enabled"])
    if "scope" in body:
        s = str(body["scope"])
        if s not in TTS_SCOPE_VALUES:
            return base, "播报范围须为 all / active / key"
        out["scope"] = s
    for key, lo, hi in (("volume", 0, 100), ("rate", -10, 10), ("dedupeSec", 0, 3600)):
        if key in body:
            try:
                n = int(body[key])
            except (TypeError, ValueError):
                return base, f"{key} 须为整数"
            if n < lo or n > hi:
                return base, f"{key} 须在 {lo}–{hi} 之间"
            out[key] = n
    if "speakRecovery" in body:
        out["speakRecovery"] = bool(body["speakRecovery"])
    return out, None


def tts_speech_text(rec):
    """把一条报警记录转成自然中文播报文案（标点让 TTS 有停顿）。"""
    kind = rec.get("kind", "bool")
    kind_text = {"bool": "报警位触发", "high": "超过上限",
                 "low": "低于下限", "stall": "计数中断"}.get(kind, "报警")
    dev = rec.get("deviceName") or rec.get("deviceId") or "设备"
    name = rec.get("name") or "变量"
    if rec.get("restoredAt"):
        return f"{dev}，{name}，已恢复。正常。"
    parts = [f"报警，{dev}，{name}，{kind_text}"]
    value = rec.get("value")
    if value is not None and isinstance(value, (int, float)):
        parts.append(f"当前值 {value:g}")
    limit = rec.get("limit")
    if limit is not None:
        parts.append(f"限值 {limit:g}")
    return "，".join(parts) + "。请到智能体页面查看处置步骤。"


class TTSDriver:
    """语音驱动抽象：speak(text, volume, rate) -> (ok, message)。"""
    name = "none"
    available = False
    dry_run = False

    def speak(self, text, volume, rate):
        return False, "未配置语音驱动"

    def voices(self):
        return []

    def close(self):
        pass


class NoopTTSDriver(TTSDriver):
    """非 Windows / 测试用：只把播报内容写入历史，不真正发声。
    这样整条链路（判定→去重→广播→前端展示）都能在任意平台测试。"""
    name = "noop"
    available = True   # 视为"可用"以免 UI 显示故障；状态里会标注为静音模式
    dry_run = True

    def speak(self, text, volume, rate):
        return True, "静默模式（未发声）"


class WindowsSapiDriver(TTSDriver):
    """Windows 系统自带 SAPI（System.Speech）：无需 pip 安装；
    通过 PowerShell -EncodedCommand 传 UTF-16LE 脚本，规避中文引号/编码问题。"""
    name = "windows-sapi"

    def __init__(self):
        self.available = sys.platform == "win32"
        self._voices = None
        if not self.available:
            LOG.info("[语音] 当前非 Windows 系统，自动切换为静默模式")

    def _run_ps(self, script, timeout=12):
        encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
        try:
            p = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return False, "语音引擎超时"
        except FileNotFoundError:
            return False, "未找到 PowerShell"
        if p.returncode != 0:
            msg = p.stderr.decode("utf-8", "replace").strip().splitlines()
            return False, (msg[-1] if msg else "语音引擎调用失败")[:200]
        return True, p.stdout.decode("utf-8", "replace").strip()

    def voices(self):
        if self._voices is not None:
            return self._voices
        if not self.available:
            self._voices = []
            return []
        script = ("Add-Type -AssemblyName System.Speech; "
                  "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                  "$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }; "
                  "$s.Dispose()")
        ok, out = self._run_ps(script)
        self._voices = [v.strip() for v in out.splitlines() if v.strip()] if ok else []
        return self._voices

    def speak(self, text, volume, rate):
        if not self.available:
            return False, "非 Windows 系统"
        # PowerShell 单引号字符串：文本内单引号需成对转义
        safe = text.replace("'", "''")
        names = self.voices()
        # 优先中文语音（Huihui/Yaoyao/Kangkang）；没有则用系统默认
        zh = next((n for n in names if "Huihui" in n or "Yaoyao" in n
                   or "Kangkang" in n or "中文" in n or "Chinese" in n), "")
        voice_cmd = (f"$s.SelectVoice('{zh.replace(chr(39), chr(39)*2)}'); "
                     if zh else "")
        script = ("Add-Type -AssemblyName System.Speech; "
                  "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                  f"$s.Volume={int(volume)}; $s.Rate={int(rate)}; "
                  f"{voice_cmd}$s.Speak('{safe}'); $s.Dispose()")
        ok, msg = self._run_ps(script)
        return (ok, "已播报" if ok else msg)


class TTSAnnouncer:
    """语音播报器：配置持久化 + 判定/去重 + 单线程队列串行播报（不阻塞 PLC 轮询）。
    报警由 Monitor 在边沿触发时送入 announce()；播报在独立线程执行。"""
    def __init__(self, data_dir, driver=None):
        self.file = Path(data_dir) / "tts-config.json"
        self.history_file = Path(data_dir) / "tts-history.json"
        self.config = dict(DEFAULT_TTS_CONFIG)
        if self.file.exists():
            try:
                d = json.loads(self.file.read_text(encoding="utf-8"))
                # 容错读取：只认可字段，非法值回落默认
                self.config, _ = normalize_tts_config(self.config, d)
            except Exception as e:
                LOG.warning("tts-config.json 读取失败（已忽略）: %s", e)
        if driver is None:
            driver = WindowsSapiDriver()
        self.driver = driver
        self.history = []          # 最近播报记录（新的在前）
        if self.history_file.exists():
            try:
                self.history = json.loads(self.history_file.read_text(encoding="utf-8"))[:TTS_HISTORY_CAP]
            except Exception as e:
                LOG.warning("tts-history.json 读取失败（已忽略）: %s", e)
        self._last_spoke = {}      # (dev,name,kind,触发/恢复) -> 上次播报时间戳(ms)
        self._q = queue.Queue()
        self._loop = None          # 由 main 绑定，播报完成后跨线程广播最新历史
        self._thread = threading.Thread(target=self._work, daemon=True,
                                        name="tts-announcer")
        self._thread.start()

    def bind_loop(self, loop, monitor):
        """绑定事件循环：播报线程完成后把最新历史广播给所有端（含测试播报）。"""
        self._loop = loop
        self._monitor = monitor

    def _notify(self):
        loop = self._loop
        if not loop:
            return
        try:
            asyncio.run_coroutine_threadsafe(
                self._monitor.broadcast({"type": "tts", **self.payload()}), loop)
        except Exception as e:
            LOG.warning("[语音] 历史广播失败（已忽略）: %s", e)

    def set_config(self, cfg):
        self.config = cfg
        _atomic_write(self.file, cfg)
        LOG.info("[语音] 配置已更新: %s", json.dumps(cfg, ensure_ascii=False))

    def payload(self):
        return {"config": dict(self.config),
                "status": {"driver": self.driver.name,
                           "dryRun": bool(getattr(self.driver, "dry_run", False)),
                           "available": self.driver.available,
                           "voices": self.driver.voices()},
                "history": self.history[:TTS_HISTORY_CAP]}

    def announce(self, rec):
        """报警事件入口（由监控循环调用）。返回是否入队；失败只记日志，绝不影响监控。"""
        try:
            cfg = self.config
            if not cfg.get("enabled"):
                return False
            restored = bool(rec.get("restoredAt"))
            if restored and not cfg.get("speakRecovery"):
                return False
            scope = cfg.get("scope", "all")
            kind = rec.get("kind", "bool")
            if scope == "active" and restored:
                return False
            if scope == "key" and kind == "bool":
                return False
            now = int(time.time() * 1000)
            # 恢复播报与触发播报用不同去重键，避免刚触发就恢复时被误判为重复
            key = (rec.get("deviceId"), rec.get("name"), kind, "r" if restored else "t")
            dedupe = int(cfg.get("dedupeSec", 30))
            if dedupe > 0 and now - self._last_spoke.get(key, 0) < dedupe * 1000:
                return False
            self._last_spoke[key] = now
            text = tts_speech_text(rec)
            self._q.put((text, int(cfg.get("volume", 80)), int(cfg.get("rate", 0)),
                         rec.get("id", ""), now))
            return True
        except Exception as e:
            LOG.warning("[语音] 入队失败（已忽略）: %s", e)
            return False

    def speak_advice(self, advice, alarm_id=""):
        """两段式播报第二段：方案回来后补播处置要点。
        受 enabled 总开关约束；用独立去重键（advice-{id}），不与报警摘要互撞。
        文本截断到适合播报的长度，去掉 Markdown 符号与依据标签。失败只记日志。"""
        try:
            if not self.config.get("enabled"):
                return False
            text = str(advice or "").replace("*", "").replace("#", "").strip()
            # #14 起方案里带 [依据: 变量=值] / [对策库: 主题] / [推测]：
            # 播报时去掉这些方括号标签，否则 TTS 会把括号和冒号一起念出来。
            text = re.sub(r"\[(?:依据|对策库|推测)[^\]]{0,80}\]", "", text)
            text = re.sub(r"\s+", " ", text)[:220]
            if not text:
                return False
            key = ("advice", alarm_id)
            now = int(time.time() * 1000)
            dedupe = int(self.config.get("dedupeSec", 30))
            if dedupe > 0 and now - self._last_spoke.get(key, 0) < dedupe * 1000:
                return False
            self._last_spoke[key] = now
            cfg = self.config
            self._q.put((text, int(cfg.get("volume", 80)), int(cfg.get("rate", 0)),
                         alarm_id, now))
            return True
        except Exception as e:
            LOG.warning("[语音] 方案补播入队失败（已忽略）: %s", e)
            return False

    def test_speak(self, text):
        """手动测试播报：绕过 enabled/去重，直接入队（前端"测试播报"按钮）。"""
        text = str(text or "语音播报测试，设备监控正常")[:120]
        cfg = self.config
        self._q.put((text, int(cfg.get("volume", 80)), int(cfg.get("rate", 0)),
                     "test", int(time.time() * 1000)))
        return text

    def _work(self):
        while True:
            text, volume, rate, rid, ts = self._q.get()
            ok, msg = self.driver.speak(text, volume, rate)
            self.history.insert(0, {"id": rid, "text": text, "at": ts,
                                    "ok": ok, "message": msg})
            if len(self.history) > TTS_HISTORY_CAP:
                del self.history[TTS_HISTORY_CAP:]
            try:
                _atomic_write(self.history_file, self.history)
            except Exception as e:
                LOG.warning("[语音] 播报历史落盘失败（已忽略）: %s", e)
            LOG.info("[语音] %s: %s（%s）", "成功" if ok else "失败", text, msg)
            self._notify()


# ---------------------------------------------------------------- 监控管理器
class Monitor:
    """7×24 设备监控：轮询 + 报警边沿判定 + 向所有在线客户端广播。"""

    def __init__(self, store: Store, tts=None, dify_cfg=None, llm_cfg=None):
        self.store = store
        self.tts = tts               # 语音播报器（可选；测试纯逻辑时可不传）
        self.dify_cfg = dify_cfg     # Dify 报警智能体配置（含 enabled 总开关）
        self.llm_cfg = llm_cfg       # WorkBuddy 兜底配置（Dify 失败时用）
        self._advice_tasks = set()   # 在途的方案生成任务（防 GC）
        # 持续跟进会话：alarm_id -> {"cid": str, "nextAt": ms, "count": int, "deviceId": str}
        self._followup_sessions = {}
        self.clients = set()        # 已连接的 WebSocket
        self.tasks = {}             # device_id -> asyncio.Task
        self.prev_alarm = {}        # (device_id, varName, kind) -> 0/1
        self.stall_state = {}       # (device_id, varName) -> [last_value, last_change_ms]（计数变化率窗口）
        self.last_err = {}          # device_id -> (msg, ts) 上次打印的错误与时间（60 秒节流）
        self._had_err = set()       # 出现过错误、尚未打印「已恢复」的设备
        self.sessions = {}          # device_id -> S7Session（真实模式长连接）
        self.pools = {}             # device_id -> 单线程执行器（snap7 阻塞调用移出事件循环）
        self.history = HistoryStore()  # 内存环形缓冲（#11）：趋势数据来源，不落盘

    def _executor(self, dev_id):
        """每设备一个单线程执行器：会话被固定在同一线程使用，且不会并发。"""
        ex = self.pools.get(dev_id)
        if ex is None:
            ex = concurrent.futures.ThreadPoolExecutor(
                max_workers=1, thread_name_prefix=f"s7-{str(dev_id)[:6]}")
            self.pools[dev_id] = ex
        return ex

    def restore_alarm_state(self):
        """重启后从落盘的活动报警恢复报警状态：报警仍活跃时不重复记录。"""
        for a in self.store.alarms:
            if not a.get("restoredAt"):
                self.prev_alarm[(a["deviceId"], a["name"], a.get("kind", "bool"))] = 1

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
        self.history.drop(dev_id)   # 设备注销即释放其趋势缓冲，避免内存泄漏

    async def _poll_cell(self, dev_id, cfg, loop):
        """cell 设备采集（S1）：PLC 作为汇聚点，复用 S7Session 长连接读取。

        命名空间（robot./cnc./vision./plc.）由变量表 name 字段表达，读取逻辑
        与普通设备一致——这样 snap7/报警/广播全部复用，无需新协议。
        S4 的外部适配器（cnc/robot/vision）将在此处并行合并，当前不启用。"""
        key = (cfg["ip"], int(cfg.get("rack", 0)),
               int(cfg.get("slot", 1)), int(cfg.get("port", 102)))
        sess = self.sessions.setdefault(dev_id, S7Session())
        return await loop.run_in_executor(
            self._executor(dev_id), sess.read, key, cfg.get("variables", []))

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

    async def _alarm_advice(self, rec):
        """报警异步生成处置方案（不阻塞轮询/广播/播报）。
        流程：Dify Chatflow（一次报警一会话）→ 失败走 WorkBuddy 兜底 → 写回 advice
        → WS 广播 alarm-advice（工作台显示）→ 两段式播报（补播方案要点）。
        全程吞掉异常只记日志：智能体挂掉绝不影响保命功能。"""
        loop = asyncio.get_running_loop()
        answer, cid, source = "", "", "dify"
        try:
            cfg = self.dify_cfg or {}
            # 总开关：关闭时不做任何方案生成（即使被误调用），保命功能零依赖
            if not cfg.get("enabled") and not (self.llm_cfg or {}).get("enabled"):
                return
            question = build_alarm_question(rec, self.store, self.history)
            if cfg.get("enabled"):
                try:
                    answer, cid = await loop.run_in_executor(
                        None, dify_call_sync, cfg, question, rec.get("deviceId") or "bridge", "",
                        self.store.kb)
                except Exception as e:
                    LOG.warning("[智能体] Dify 调用失败，尝试兜底：%s", e)
            if not answer and (self.llm_cfg or {}).get("enabled"):
                source = "workbuddy"
                context = build_llm_context(self.store, self.history)
                try:
                    # 兜底没有 <KB_JSON> 通道，把命中的对策条目正文直接写进提问，
                    # 否则模型只能凭通用知识编步骤（看起来对、但没有厂内依据）
                    kb_q = build_alarm_question(rec, self.store, self.history, with_kb=True)
                    answer = await loop.run_in_executor(
                        None, llm_call_sync, self.llm_cfg, kb_q, context)
                except Exception as e:
                    LOG.warning("[智能体] WorkBuddy 兜底也失败：%s", e)
            if not answer:
                LOG.info("[智能体] 未生成方案（Dify/兜底均未启用或失败），跳过")
                return
            hit = self.store.set_alarm_advice(rec.get("id"), answer, cid, round_no=1)
            if not hit:
                LOG.info("[智能体] 报警 %s 已不在历史中，跳过写回", rec.get("id"))
                return
            await self.broadcast({"type": "alarm-advice", "id": rec.get("id"),
                                  "advice": answer, "conversationId": cid,
                                  "source": source, "round": 1,
                                  "at": int(time.time() * 1000)})
            # 两段式播报：报警触发时已播摘要（_monitor），这里补播方案要点
            if self.tts:
                self.tts.speak_advice(answer, rec.get("id"))
            # 注册持续跟进会话（同一 conversationId 继续，非新对话）
            self._register_followup(rec, cid, cfg)
        except Exception as e:
            LOG.warning("[智能体] 方案生成异常（已忽略）: %s", e)

    # ---------------------------------------------------------------- 持续跟进
    def _register_followup(self, rec, cid, cfg):
        """首次方案成功后注册跟进会话：同一 cid 继续，按间隔定下次时间。"""
        if not cfg.get("enabled") or not cfg.get("followUpEnabled"):
            return
        if cfg.get("followUpMax", 0) <= 0:
            return
        if not cid:
            LOG.info("[智能体] 无 conversationId，跳过跟进注册（兜底通道不支持多轮）")
            return
        interval_ms = int(cfg.get("followUpIntervalMin", DIFY_FOLLOWUP_INTERVAL_MIN)) * 60000
        self._followup_sessions[rec.get("id")] = {
            "cid": cid, "nextAt": int(time.time() * 1000) + interval_ms,
            "count": 1,   # 已完成轮数（首轮方案算第 1 轮；跟进从第 2 轮起）
            "deviceId": rec.get("deviceId") or "bridge",
        }
        LOG.info("[智能体] 报警 %s 已注册跟进：每 %s 分钟，最多 %s 次",
                 rec.get("id"), cfg.get("followUpIntervalMin"), cfg.get("followUpMax"))

    def _clear_followup(self, alarm_id, reason=""):
        """报警恢复/达上限/关闭时清理会话。"""
        removed = self._followup_sessions.pop(alarm_id, None)
        if removed:
            LOG.info("[智能体] 报警 %s 跟进结束（%s）", alarm_id, reason or "已恢复")
        return removed

    def _alarm_is_active(self, alarm_id):
        """报警是否仍活动：在历史中且未恢复。"""
        for a in self.store.alarms:
            if a.get("id") == alarm_id:
                return not a.get("restoredAt")
        return False

    def rebuild_followups(self):
        """重启后从活动报警重建跟进会话（adviceHistory 最后一轮的 cid + 轮次）。
        按 triggeredAt + 间隔计算 nextAt；已过期的立即到期（下轮扫描处理）。"""
        cfg = self.dify_cfg or {}
        if not cfg.get("enabled") or not cfg.get("followUpEnabled"):
            return
        max_n = int(cfg.get("followUpMax", 0))
        if max_n <= 0:
            return
        interval_ms = int(cfg.get("followUpIntervalMin", DIFY_FOLLOWUP_INTERVAL_MIN)) * 60000
        for a in self.store.alarms:
            if a.get("restoredAt") or not a.get("advice"):
                continue
            cid = a.get("conversationId") or ""
            if not cid:
                continue
            hist = a.get("adviceHistory") or []
            count = max([int(h.get("round") or 0) for h in hist if isinstance(h, dict)] or [1])
            if count >= max_n:
                continue
            base = int(a.get("triggeredAt") or 0)
            self._followup_sessions[a["id"]] = {
                "cid": cid,
                "nextAt": base + (count + 1) * interval_ms,
                "count": count,
                "deviceId": a.get("deviceId") or "bridge",
            }
        if self._followup_sessions:
            LOG.info("[智能体] 重启后重建 %d 个跟进会话", len(self._followup_sessions))

    async def _followup_once(self, alarm_id, session, cfg):
        """对一条持续报警执行一次跟进（同一 conversationId 继续会话）。"""
        loop = asyncio.get_running_loop()
        try:
            if not self._alarm_is_active(alarm_id):
                self._clear_followup(alarm_id, "报警已恢复")
                return
            rec = next((a for a in self.store.alarms if a.get("id") == alarm_id), None)
            if not rec:
                self._clear_followup(alarm_id, "记录已不存在")
                return
            round_no = int(session.get("count", 0)) + 1
            max_n = int(cfg.get("followUpMax", DIFY_FOLLOWUP_MAX))
            if round_no > max_n:
                await self.broadcast({"type": "alarm-advice", "id": alarm_id,
                                      "advice": "已达跟进上限（%s 次），请人工处理。" % max_n,
                                      "conversationId": session.get("cid", ""),
                                      "source": "system", "round": round_no,
                                      "at": int(time.time() * 1000)})
                self._clear_followup(alarm_id, "达上限 %s 次" % max_n)
                return
            base = build_alarm_question(rec, self.store, self.history)
            minutes = max(1, int((time.time() * 1000 - int(rec.get("triggeredAt") or time.time() * 1000)) / 60000))
            question = f"{DIFY_FOLLOWUP_QUERY_PREFIX}报警已持续约 {minutes} 分钟，仍在处理中。现场事实：{base[ len(DIFY_QUERY_PREFIX): ]}请给出下一步评估，避免重复之前的建议。"
            answer, cid, source = "", "", "dify"
            try:
                answer, cid = await loop.run_in_executor(
                    None, dify_call_sync, cfg, question,
                    session.get("deviceId") or "bridge", session.get("cid", ""), self.store.kb)
            except Exception as e:
                LOG.warning("[智能体] 跟进 %s 第 %s 轮 Dify 失败，尝试兜底：%s", alarm_id, round_no, e)
            if not answer and (self.llm_cfg or {}).get("enabled"):
                source = "workbuddy"
                try:
                    answer = await loop.run_in_executor(
                        None, llm_call_sync, self.llm_cfg, question,
                        build_llm_context(self.store, self.history))
                except Exception as e:
                    LOG.warning("[智能体] 跟进兜底失败：%s", e)
            if not answer:
                LOG.info("[智能体] 跟进 %s 第 %s 轮未生成方案，跳过", alarm_id, round_no)
                session["nextAt"] = int(time.time() * 1000) + int(cfg.get("followUpIntervalMin", 30)) * 60000
                return
            hit = self.store.set_alarm_advice(alarm_id, answer, cid or session.get("cid", ""), round_no=round_no)
            if not hit:
                self._clear_followup(alarm_id, "记录已消失")
                return
            await self.broadcast({"type": "alarm-advice", "id": alarm_id,
                                  "advice": answer, "conversationId": cid or session.get("cid", ""),
                                  "source": source, "round": round_no,
                                  "at": int(time.time() * 1000)})
            if cfg.get("followUpSpeak") and self.tts:
                self.tts.speak_advice(answer, alarm_id)
            session["count"] = round_no
            session["cid"] = cid or session.get("cid", "")
            session["nextAt"] = int(time.time() * 1000) + int(cfg.get("followUpIntervalMin", 30)) * 60000
            LOG.info("[智能体] 报警 %s 跟进第 %s/%s 轮完成", alarm_id, round_no, max_n)
        except Exception as e:
            LOG.warning("[智能体] 跟进 %s 异常（已忽略）: %s", alarm_id, e)
            # 异常时推迟到下一轮，不丢会话
            session["nextAt"] = int(time.time() * 1000) + int(cfg.get("followUpIntervalMin", 30)) * 60000

    async def _followup_loop(self):
        """后台调度器：每 20 秒扫描到期的跟进会话。异常全吞，不影响保命功能。"""
        cfg = self.dify_cfg or {}
        while True:
            try:
                await asyncio.sleep(DIFY_FOLLOWUP_SCAN_SEC)
                if not cfg.get("enabled") or not cfg.get("followUpEnabled"):
                    continue
                now = int(time.time() * 1000)
                due = [(aid, s) for aid, s in list(self._followup_sessions.items())
                       if s.get("nextAt", 0) <= now]
                for aid, session in due:
                    if not self._alarm_is_active(aid):
                        self._clear_followup(aid, "报警已恢复")
                        continue
                    task = asyncio.create_task(self._followup_once(aid, session, cfg))
                    self._advice_tasks.add(task)
                    task.add_done_callback(self._advice_tasks.discard)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                LOG.warning("[智能体] 跟进调度异常（已忽略）: %s", e)

    # ---------------------------------------------------------------- 报警抑制 / 根因聚合
    def _merge_recent(self, dev_id, name, kind, ts):
        """重触发合并：同键记录恢复未超过 MERGE_WINDOW_MS 又触发 → 复用原记录。
        返回被复活的记录；不适合合并返回 None（走新建）。alarms 按时间倒序，
        命中第一条同键记录即可判定（更早的记录已被它遮蔽）。"""
        for a in self.store.alarms:
            if (a.get("deviceId") != dev_id or a.get("name") != name
                    or a.get("kind", "bool") != kind):
                continue
            restored = a.get("restoredAt")
            if not restored:
                return None        # 已有活动记录（重启后边沿态未恢复）→ 不重复建
            if ts - int(restored) > MERGE_WINDOW_MS:
                return None        # 隔得太久，按新报警处理
            a["restoredAt"] = None
            a.pop("restoredReason", None)
            # 抑制标记一律清掉：复活后由 annotate_suppression 按当前根因状态重新判定，
            # 否则根因已恢复而这条仍挂着「已抑制」会永远不被提醒。
            for k in ("suppressed", "suppressedBy", "rootAlarmId"):
                a.pop(k, None)
            a["repeatCount"] = int(a.get("repeatCount") or 1) + 1
            a["lastTriggeredAt"] = ts
            a["mergedAt"] = ts     # 本轮回合标记：_monitor 据此跳过播报与智能体
            LOG.info("[报警] %s/%s 在 %.0f 秒内重触发，并入原记录（第 %s 次）",
                     dev_id, name, (ts - int(restored)) / 1000, a["repeatCount"])
            return a
        return None

    def active_roots(self, dev_id):
        """该设备当前处于活动状态的根因报警：{变量名: 报警记录}。"""
        return {a.get("name"): a for a in self.store.alarms
                if (a.get("deviceId") == dev_id and not a.get("restoredAt")
                    and a.get("rootCause"))}

    def annotate_suppression(self, cfg, events):
        """根因未恢复时，把从属变量的新触发标记为「已抑制」。
        必须在本轮记录入内存之后调用——同一次采样里根因与连带可能同时触发。"""
        roots = self.active_roots(cfg["id"])
        if not roots:
            return events
        by_name = {v.get("name"): v for v in cfg.get("variables", [])}
        marked = 0
        for rec in events:
            if rec.get("restoredAt") or rec.get("suppressed"):
                continue
            var = by_name.get(rec.get("name")) or {}
            parent = str(var.get("suppressedBy") or "").strip()
            if not parent or parent == rec.get("name"):
                continue
            root = roots.get(parent)
            if not root:
                continue        # 配置指向的根因当前没有报警 → 不抑制，正常提醒
            rec["suppressed"] = True
            rec["suppressedBy"] = parent
            rec["rootAlarmId"] = root.get("id", "")
            rec["suppressedAt"] = rec.get("lastTriggeredAt") or rec.get("triggeredAt")
            marked += 1
        if marked:
            self.store.save_alarms()
            LOG.info("[报警] 根因 %s 活动中，抑制连带报警 %s 条",
                     "/".join(roots), marked)
        return events

    def release_suppressed(self, cfg, events):
        """根因恢复 → 释放它抑制的、仍在活动的连带报警，返回需重新广播的记录。
        提升后方可正常播报与生成方案：此时它们才具备独立价值。"""
        released = [r.get("name") for r in events
                    if r.get("restoredAt") and r.get("rootCause")]
        if not released:
            return []
        now = int(time.time() * 1000)
        out = []
        for a in self.store.alarms:
            if (a.get("deviceId") == cfg["id"] and not a.get("restoredAt")
                    and a.get("suppressed") and a.get("suppressedBy") in released):
                a.pop("suppressed", None)
                a.pop("suppressedBy", None)
                a.pop("rootAlarmId", None)
                a["promotedAt"] = now
                out.append(a)
        if out:
            self.store.save_alarms()
            LOG.info("[报警] 根因 %s 已恢复，释放连带报警 %s 条", "/".join(released), len(out))
        return out

    def _edge(self, dev_id, cfg, name, kind, active, ts, kb_id, value=None, extra=None):
        """通用报警边沿判定：0→1 触发，1→0 恢复。键 (dev, name, kind)——
        同一变量的 Bool 位 / 超上限 / 低于下限 / 计数中断是相互独立的报警。
        触发时先尝试并入「刚刚恢复」的同键记录（重触发合并），避免抖动刷屏。"""
        key = (dev_id, name, kind)
        prev = self.prev_alarm.get(key, 0)
        if active == prev:
            return []
        self.prev_alarm[key] = active
        if active:
            merged = self._merge_recent(dev_id, name, kind, ts)
            if merged is not None:
                # 合并后的卡片必须反映最新现场值，否则值班看到的是过期读数
                if value is not None:
                    merged["value"] = value
                if extra:
                    merged.update(extra)
                return [merged]
            rec = {"id": uuid.uuid4().hex[:12], "deviceId": dev_id,
                   "deviceName": cfg.get("name", ""), "name": name, "kind": kind,
                   "triggeredAt": ts, "restoredAt": None}
            if kb_id:
                rec["kbId"] = kb_id
            if value is not None:
                rec["value"] = value
            if extra:
                rec.update(extra)
            return [rec]
        for a in self.store.alarms:
            if (a.get("deviceId") == dev_id and a.get("name") == name
                    and a.get("kind", "bool") == kind and not a.get("restoredAt")):
                a["restoredAt"] = ts
                if kb_id and not a.get("kbId"):
                    a["kbId"] = kb_id
                return [a]
        return []

    def eval_alarms(self, cfg, values, ts):
        """报警判定（7×24）：① Bool 报警位 ② 数值阈值越限（超上限/低于下限，仅关键指标）
        ③ 计数变化率（stallMinutes 内无增长 → 计数中断）。返回新增/更新的记录列表。"""
        events = []
        dev_id = cfg["id"]
        for v in cfg.get("variables", []):
            name = v.get("name", "?")
            kb_id = v.get("kbId") or None
            raw = values.get(name)
            root_extra = {"rootCause": True} if v.get("rootCause") else None
            # ① Bool 报警位（原有行为）
            if v.get("isAlarm"):
                events += self._edge(dev_id, cfg, name, "bool",
                                     1 if values.get(name) else 0, ts, kb_id,
                                     None, root_extra)
            if not (v.get("isKey") and isinstance(raw, (int, float))):
                continue
            # ② 阈值越限：limitHigh（>上限报警）/ limitLow（<下限报警）
            for field, kind, over in (("limitHigh", "high", True), ("limitLow", "low", False)):
                limit = v.get(field)
                if limit is None or limit == "":
                    continue
                try:
                    limit = float(limit)
                except (TypeError, ValueError):
                    continue
                extra = {"limit": limit}
                if root_extra:
                    extra.update(root_extra)
                if over:
                    events += self._edge(dev_id, cfg, name, kind, 1 if raw > limit else 0,
                                         ts, kb_id, raw, extra)
                else:
                    events += self._edge(dev_id, cfg, name, kind, 1 if raw < limit else 0,
                                         ts, kb_id, raw, extra)
            # ③ 计数变化率：stallMinutes 分钟内值无增长 → 计数中断；值恢复变化 → 解除
            sm = v.get("stallMinutes")
            if sm not in (None, "", 0):
                try:
                    sm = float(sm)
                except (TypeError, ValueError):
                    sm = 0
                if sm > 0:
                    st = self.stall_state.get((dev_id, name))
                    if st is None:
                        self.stall_state[(dev_id, name)] = [raw, ts]   # 首采建立基线
                    elif abs(raw - st[0]) > 1e-9:
                        st[0], st[1] = raw, ts
                        events += self._edge(dev_id, cfg, name, "stall", 0, ts, kb_id, raw)
                    elif ts - st[1] >= sm * 60000:
                        events += self._edge(dev_id, cfg, name, "stall", 1, ts, kb_id, raw)
        if events:
            self.store.add_alarms(events)
            # 抑制判定必须在入内存之后：同一次采样里根因与连带可能同时触发
            events = self.annotate_suppression(cfg, events)
            # 根因恢复 → 释放连带报警，让它们以独立报警身份重新广播/播报
            events = events + self.release_suppressed(cfg, events)
        return events

    async def _monitor(self, dev_id):
        loop = asyncio.get_running_loop()
        while dev_id in self.store.devices:
            cfg = self.store.devices[dev_id]
            interval = max(1.0, float(cfg.get("pollInterval") or 2))
            try:
                if DEMO:
                    values = demo_values(cfg)
                elif cfg.get("kind") == "cell":
                    # 工作站：PLC 汇聚点，复用同一套 snap7/报警/广播链路
                    values = await self._poll_cell(dev_id, cfg, loop)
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
                # 先记趋势再广播：趋势是 #12 的数据来源，记录本身不抛异常、不落盘
                self.history.record(dev_id, cfg, values, ts)
                await self.broadcast({"type": "data", "deviceId": dev_id,
                                      "ts": ts, "values": values})
                for rec in self.eval_alarms(cfg, values, ts):
                    await self.broadcast({"type": "alarm", "record": rec})
                    if rec.get("mergedAt") == ts:
                        # 重触发合并：卡片已在，只刷新次数——不播报、不重复生成方案（省额度）
                        continue
                    if rec.get("suppressed"):
                        # 根因未恢复的连带报警：照常落盘可追溯，但不打扰值班
                        continue
                    # 语音播报第一段：摘要（判定/去重在专用线程，绝不阻塞 PLC 轮询与 WS 广播）
                    if self.tts:
                        self.tts.announce(rec)
                    if rec.get("restoredAt"):
                        # 报警恢复：停止该报警的持续跟进
                        self._clear_followup(rec.get("id"), "报警已恢复")
                    elif (self.dify_cfg or {}).get("enabled"):
                        # 智能体方案：仅新触发（非恢复）才生成；异步任务，失败不影响保命功能
                        task = asyncio.create_task(self._alarm_advice(rec))
                        self._advice_tasks.add(task)
                        task.add_done_callback(self._advice_tasks.discard)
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


# ---------------------------------------------------------------- 对策库接口
def resolve_kb_password(cli_value, bridge_dir: Path):
    """对策库编辑口令：--kb-password 参数优先；否则读 bridge/kb-password.txt 首行。
    未配置 = 全端只读（安全默认：要用编辑功能必须先设口令）。"""
    if cli_value:
        return cli_value.strip()
    f = bridge_dir / "kb-password.txt"
    if not f.exists():
        return ""
    try:
        lines = f.read_text(encoding="utf-8-sig").splitlines()
        return lines[0].strip() if lines else ""
    except Exception as e:
        LOG.warning("kb-password.txt 读取失败（对策库为只读）: %s", e)
        return ""


def kb_readonly_guard(request):
    """只读守卫：未配置编辑口令时拒绝解锁/编辑。返回 None 表示放行，否则为错误响应。"""
    if not request.app.get("kb_password"):
        return web.json_response({"ok": False, "error": "未配置编辑口令，对策库为只读"}, status=403)
    return None


async def kb_get_handler(request):
    """下发对策库全量条目。editable=是否已配置编辑口令（前端据此决定能否解锁）。"""
    if not token_ok(request):
        return web.json_response({"ok": False, "error": "invalid token"}, status=401)
    store: Store = request.app["monitor"].store
    return web.json_response({"editable": bool(request.app.get("kb_password")), "items": store.kb})


async def kb_unlock_handler(request):
    """编辑口令验证：通过则签发 2 小时编辑令牌。限流防爆破。"""
    if not token_ok(request):
        return web.json_response({"ok": False, "error": "invalid token"}, status=401)
    ro = kb_readonly_guard(request)
    if ro:
        return ro
    app = request.app
    ip = request.remote or "?"
    now = time.time()
    log = app["kb_unlock_log"].setdefault(ip, [])
    app["kb_unlock_log"][ip] = [t for t in log if now - t < 60]
    if len(app["kb_unlock_log"][ip]) >= KB_UNLOCK_RATE:
        LOG.warning("[安全] 对策库口令尝试过于频繁（来源 %s）", ip)
        return web.json_response({"ok": False, "error": "尝试过于频繁，请一分钟后再试"}, status=429)
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "请求格式错误"}, status=400)
    if str(body.get("password", "")) != app["kb_password"]:
        app["kb_unlock_log"][ip].append(now)
        LOG.warning("[安全] 对策库编辑口令校验失败（来源 %s）", ip)
        return web.json_response({"ok": False, "error": "编辑口令不正确"}, status=401)
    token = secrets.token_hex(16)
    exp = (now + KB_TOKEN_TTL) * 1000   # 毫秒（与前端 Date.now() 同单位）
    app["kb_tokens"][token] = exp
    LOG.info("[对策库] 编辑令牌已签发（来源 %s，2 小时有效）", ip)
    return web.json_response({"ok": True, "token": token, "expiresAt": exp})


async def kb_post_handler(request):
    """编辑提交：编辑令牌 + 桥接侧强制校验（前端隐藏按钮只是 UI 门面）。
    写入成功后全端广播 kb 消息。"""
    if not token_ok(request):
        return web.json_response({"ok": False, "error": "invalid token"}, status=401)
    ro = kb_readonly_guard(request)
    if ro:
        return ro
    app = request.app
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "请求格式错误"}, status=400)
    token = str(body.get("token", ""))
    exp = app["kb_tokens"].get(token)
    if not exp or exp < time.time() * 1000:
        app["kb_tokens"].pop(token, None)
        return web.json_response({"ok": False, "error": "编辑令牌无效或已过期，请重新解锁"}, status=401)
    item = body.get("item")
    if not isinstance(item, dict):
        return web.json_response({"ok": False, "error": "对策条目无效"}, status=400)
    item["id"] = str(item.get("id", "")).strip()
    item["title"] = str(item.get("title", "")).strip()
    item["category"] = str(item.get("category", "")).strip() or "通用"
    item["steps"] = str(item.get("steps", "")).strip()
    if not item["id"] or not item["title"]:
        return web.json_response({"ok": False, "error": "标题不能为空"}, status=400)
    if len(item["steps"]) > 2000:
        return web.json_response({"ok": False, "error": "对策内容过长（上限 2000 字）"}, status=400)
    store: Store = app["monitor"].store
    if item["id"] not in [x.get("id") for x in store.kb] and len(store.kb) >= KB_ITEM_CAP:
        return web.json_response({"ok": False, "error": "对策条目已达上限"}, status=400)
    action = store.upsert_kb(item)
    store.save_kb()
    LOG.info("[对策库] 条目 %s 已%s（现 %d 条）", item["id"], "更新" if action == "update" else "新增", len(store.kb))
    await app["monitor"].broadcast({"type": "kb", "items": store.kb})
    return web.json_response({"ok": True, "items": store.kb})


# ---------------------------------------------------------------- 报警确认 / 静音
def parse_mute_minutes(value):
    """静音时长解析：0=取消、-1=直到恢复/手动解除、1..1440 分钟；非法返回 None。"""
    if value in (0, "0", -1, "-1"):
        return int(value)
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if 1 <= n <= ALARM_MUTE_MAX_MIN else None


def mute_until(minutes, now_ms):
    return -1 if minutes == -1 else (now_ms + minutes * 60000 if minutes else 0)


def patch_ids(body):
    """从请求体取 id 列表：支持单条字符串或数组，去重并限量。"""
    raw = body.get("ids", body.get("id"))
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out = []
    for x in raw:
        s = str(x or "").strip()
        if s and s not in out:
            out.append(s)
        if len(out) >= ALARM_PATCH_CAP:
            break
    return out


async def alarms_state_handler(request):
    """确认/静音状态快照（HTTP 兜底：WS 未连或页面刷新时可直接拉取）。"""
    if not token_ok(request):
        return web.json_response({"ok": False, "error": "invalid token"}, status=401)
    store: Store = request.app["monitor"].store
    return web.json_response({"ok": True, **store.alarm_state_payload()})


async def alarms_aggregate_handler(request):
    """活跃报警按根因聚合（切片九）：一条根因 + 它抑制的连带报警。
    与前端 Lib.aggregateAlarms 同一口径，供脚本/外部核对，不写任何状态。"""
    if not token_ok(request):
        return web.json_response({"ok": False, "error": "invalid token"}, status=401)
    store: Store = request.app["monitor"].store
    dev_id = request.query.get("deviceId") or None
    return web.json_response({"ok": True, "deviceId": dev_id,
                              **aggregate_active_alarms(store.alarms, dev_id)})


async def alarms_ack_handler(request):
    """单条/批量确认（ack=false 撤销确认）。不写 PLC，只改桥接本地报警记录。
    桥接设置了访问口令时须携带 ?token=（与 /api/kb 一致）。"""
    if not token_ok(request):
        return web.json_response({"ok": False, "error": "invalid token"}, status=401)
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "请求格式错误"}, status=400)
    ids = patch_ids(body)
    if not ids:
        return web.json_response({"ok": False, "error": "请指定报警记录"}, status=400)
    now = int(time.time() * 1000)
    by = str(body.get("by") or "值班")[:32]
    ack = body.get("ack", True) not in (False, 0, "0", "false", "False")
    store: Store = request.app["monitor"].store
    by_id = {a.get("id"): a for a in store.alarms if a.get("id")}
    patches = []
    for aid in ids:
        rec = by_id.get(aid)
        if not rec:
            continue
        patches.append({"id": aid, "opAt": now,
                        "ackAt": now if ack else 0, "ackBy": by if ack else "",
                        "mutedAt": rec.get("mutedAt", 0), "mutedUntil": rec.get("mutedUntil", 0)})
    applied = store.patch_alarms(patches)
    await request.app["monitor"].broadcast({"type": "alarm-state", **store.alarm_state_payload()})
    LOG.info("[报警] %s %d 条报警（来源 %s）", "确认" if ack else "撤销确认", len(applied), request.remote or "?")
    return web.json_response({"ok": True, "count": len(applied), "patches": applied})


async def alarms_mute_handler(request):
    """静音：scope=global 全局（minutes=0/-1/1..1440）；否则按 ids 单条/批量。
    -1 表示「直到恢复」（单条）或「直到手动解除」（全局）；不写 PLC。"""
    if not token_ok(request):
        return web.json_response({"ok": False, "error": "invalid token"}, status=401)
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "请求格式错误"}, status=400)
    minutes = parse_mute_minutes(body.get("minutes"))
    if minutes is None:
        return web.json_response({"ok": False, "error": f"静音时长须为 0、-1 或 1–{ALARM_MUTE_MAX_MIN} 分钟"}, status=400)
    now = int(time.time() * 1000)
    until = mute_until(minutes, now)
    store: Store = request.app["monitor"].store
    if body.get("scope") == "global":
        store.alarm_state["global"] = {"muteAt": now, "muteUntil": until}
        store.save_alarm_state()
        payload = store.alarm_state_payload()
        await request.app["monitor"].broadcast({"type": "alarm-state", **payload})
        LOG.info("[报警] 全局静音 %s（来源 %s）", "解除" if minutes == 0 else ("直到手动解除" if minutes == -1 else f"{minutes} 分钟"), request.remote or "?")
        return web.json_response({"ok": True, "count": 0, **payload})
    ids = patch_ids(body)
    if not ids:
        return web.json_response({"ok": False, "error": "请指定报警记录或 scope=global"}, status=400)
    by_id = {a.get("id"): a for a in store.alarms if a.get("id")}
    patches = []
    for aid in ids:
        rec = by_id.get(aid)
        if not rec:
            continue
        patches.append({"id": aid, "opAt": now,
                        "ackAt": rec.get("ackAt", 0), "ackBy": rec.get("ackBy", ""),
                        "mutedAt": now, "mutedUntil": until})
    applied = store.patch_alarms(patches)
    await request.app["monitor"].broadcast({"type": "alarm-state", **store.alarm_state_payload()})
    LOG.info("[报警] 单条静音 %d 条（来源 %s）", len(applied), request.remote or "?")
    return web.json_response({"ok": True, "count": len(applied), "patches": applied})


# ---------------------------------------------------------------- 语音播报接口
def _tts(request):
    return request.app["tts"]


async def tts_get_handler(request):
    """语音播报配置 + 引擎状态 + 最近播报记录（HTTP 兜底/首屏拉取）。"""
    if not token_ok(request):
        return web.json_response({"ok": False, "error": "invalid token"}, status=401)
    return web.json_response({"ok": True, **_tts(request).payload()})


async def tts_post_handler(request):
    """更新播报配置（部分字段）：范围/音量/语速/去重/恢复播报/总开关。
    配置是桥接电脑的全局设置，改动后 WS 广播到所有端。"""
    if not token_ok(request):
        return web.json_response({"ok": False, "error": "invalid token"}, status=401)
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "请求格式错误"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "error": "请求格式错误"}, status=400)
    tts = _tts(request)
    cfg, err = normalize_tts_config(tts.config, body)
    if err:
        return web.json_response({"ok": False, "error": err}, status=400)
    tts.set_config(cfg)
    await request.app["monitor"].broadcast({"type": "tts", **tts.payload()})
    LOG.info("[语音] 配置已更新（来源 %s）", request.remote or "?")
    return web.json_response({"ok": True, **tts.payload()})


async def tts_test_handler(request):
    """测试播报：不写配置、不受总开关影响，直接念一句（或指定文本）。"""
    if not token_ok(request):
        return web.json_response({"ok": False, "error": "invalid token"}, status=401)
    try:
        body = await request.json()
    except (ValueError, TypeError):
        body = {}
    text = _tts(request).test_speak(body.get("text", "") if isinstance(body, dict) else "")
    LOG.info("[语音] 测试播报已入队（来源 %s）", request.remote or "?")
    return web.json_response({"ok": True, "text": text})


# ---------------------------------------------------------------- AI 兜底接口（切片六）
def resolve_llm_config(cli_value, bridge_dir: Path):
    """读取 LLM 配置：CLI 覆盖 > bridge/llm-config.json > 内置默认值。
    配置结构：{"enabled": bool, "endpoint": str, "origin": str, "publishableKey": str}
    默认 enabled=false——须用户显式开启，避免无意间消耗工作台 AI 额度。"""
    cfg = {"enabled": False, "endpoint": LLM_DEFAULT_ENDPOINT,
           "origin": LLM_DEFAULT_ORIGIN, "publishableKey": LLM_DEFAULT_KEY}
    path = Path(cli_value) if cli_value else (bridge_dir / "llm-config.json")
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k in ("enabled", "endpoint", "origin", "publishableKey"):
                    if k in data:
                        cfg[k] = data[k]
        except (OSError, ValueError) as e:
            LOG.warning("[AI] llm-config.json 读取失败，使用默认值：%s", e)
    cfg["enabled"] = cfg["enabled"] is True or cfg["enabled"] == "true"
    cfg["endpoint"] = str(cfg.get("endpoint") or "").strip().rstrip("/")
    cfg["origin"] = str(cfg.get("origin") or "").strip().rstrip("/")
    cfg["publishableKey"] = str(cfg.get("publishableKey") or "").strip()
    return cfg


def resolve_dify_config(cli_value, bridge_dir: Path):
    """读取 Dify 报警智能体配置：CLI 覆盖 > bridge/dify-config.json > 默认值。
    结构：{"enabled": bool, "url": str, "apiKey": str,
          "followUpEnabled": bool, "followUpIntervalMin": int, "followUpMax": int, "followUpSpeak": bool}
    默认 enabled=false（总开关）——须显式开启；url 指向本地 Dify Service API。
    持续跟进默认开启：30 分钟间隔 / 最多 5 次 / 播报（用户 2026-12-07 选定）。"""
    cfg = {"enabled": False, "url": DIFY_DEFAULT_URL, "apiKey": "",
           "followUpEnabled": True, "followUpIntervalMin": DIFY_FOLLOWUP_INTERVAL_MIN,
           "followUpMax": DIFY_FOLLOWUP_MAX, "followUpSpeak": True}
    path = Path(cli_value) if cli_value else (bridge_dir / "dify-config.json")
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k in ("enabled", "url", "apiKey", "followUpEnabled",
                          "followUpIntervalMin", "followUpMax", "followUpSpeak"):
                    if k in data:
                        cfg[k] = data[k]
        except (OSError, ValueError) as e:
            LOG.warning("[Dify] dify-config.json 读取失败，使用默认值：%s", e)
    cfg["enabled"] = cfg["enabled"] is True or cfg["enabled"] == "true"
    cfg["url"] = str(cfg.get("url") or "").strip().rstrip("/")
    cfg["apiKey"] = str(cfg.get("apiKey") or "").strip()
    cfg["followUpEnabled"] = cfg["followUpEnabled"] is not False and cfg["followUpEnabled"] != "false"
    cfg["followUpSpeak"] = cfg["followUpSpeak"] is not False and cfg["followUpSpeak"] != "false"
    try:
        cfg["followUpIntervalMin"] = max(1, min(240, int(cfg["followUpIntervalMin"])))
    except (TypeError, ValueError):
        cfg["followUpIntervalMin"] = DIFY_FOLLOWUP_INTERVAL_MIN
    try:
        cfg["followUpMax"] = max(0, min(50, int(cfg["followUpMax"])))
    except (TypeError, ValueError):
        cfg["followUpMax"] = DIFY_FOLLOWUP_MAX
    return cfg


def dify_call_sync(cfg, question, user, conversation_id="", kb_items=None):
    """同步调用 Dify Chatflow，返回 (answer, conversation_id)。异常向上抛，由调用方走兜底。
    kb_items（对策库条目）拼进 query 的 <KB_JSON> 段传给 Dify——桥接单源推送，避免 Dify 沙箱穿透内网
    （沙箱 HTTP 被 SSRF 代理拦截，无法反向访问宿主桥接）。
    使用标准库 urllib（与 llm_call_sync 同口径），调用放在 executor 中避免阻塞事件循环。"""
    url = cfg.get("url") or DIFY_DEFAULT_URL
    if not url or not cfg.get("apiKey"):
        raise ValueError("Dify 配置不完整：缺少 url 或 apiKey")
    if kb_items:
        kb_block = json.dumps(kb_items, ensure_ascii=False)[:LLM_MAX_CONTEXT]
        question = f"{question}\n<KB_JSON>{kb_block}</KB_JSON>"
    body = {"query": question, "inputs": {}, "user": user, "stream": False}
    if conversation_id:
        body["conversation_id"] = conversation_id
    req = urllib.request.Request(
        url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + cfg["apiKey"]})
    with urllib.request.urlopen(req, timeout=DIFY_TIMEOUT_SEC) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    answer = str(data.get("answer") or "").strip()
    cid = str(data.get("conversation_id") or "")
    if not answer:
        raise RuntimeError("Dify 返回了空回答")
    return answer[:DIFY_ADVICE_MAX], cid


ALARM_KIND_LABEL = {"bool": "报警位", "high": "超上限", "low": "低于下限", "stall": "计数中断"}
_ALARM_KIND_RANK = {"bool": 0, "high": 1, "low": 2, "stall": 3}


def _fmt_span(ms):
    """毫秒 → 中文时长，用于「已持续 12 分钟」「恢复耗时 6 分钟」这类事实描述。"""
    try:
        sec = max(0, int(ms)) // 1000
    except (TypeError, ValueError):
        return "未知"
    if sec < 60:
        return f"{sec} 秒"
    mins = sec // 60
    if mins < 60:
        return f"{mins} 分钟"
    hours, rem = divmod(mins, 60)
    if hours < 24:
        return f"{hours} 小时 {rem} 分钟" if rem else f"{hours} 小时"
    days, rem_h = divmod(hours, 24)
    return f"{days} 天 {rem_h} 小时" if rem_h else f"{days} 天"


def _fmt_clock(ms):
    try:
        return time.strftime("%H:%M", time.localtime(int(ms) / 1000))
    except (TypeError, ValueError, OSError):
        return "?"


def _alarm_severity(rec):
    """呈现顺序：急停/安全类最前，其次报警位、超上限、低于下限、计数中断。
    只决定「先说哪条」，不改任何报警判定逻辑。"""
    name = str(rec.get("name") or "")
    safety = 0 if ("急停" in name or "安全" in name) else 1
    return (safety, _ALARM_KIND_RANK.get(rec.get("kind") or "bool", 9))


def _alarm_line(rec, now, with_state=True):
    """一条报警的事实描述：值、限值、持续时长、确认/静音状态。不写原因。"""
    bits = [ALARM_KIND_LABEL.get(rec.get("kind"), "报警")]
    if rec.get("value") is not None:
        bits.append(f"当前值 {rec['value']}")
    if rec.get("limit") is not None:
        bits.append(f"限值 {rec['limit']}")
    if rec.get("triggeredAt"):
        bits.append(f"已持续 {_fmt_span(now - int(rec['triggeredAt']))}")
    if rec.get("suppressed"):
        bits.append(f"已被根因「{rec.get('suppressedBy') or '?'}」抑制")
    if int(rec.get("repeatCount") or 1) > 1:
        bits.append(f"反复触发 {rec['repeatCount']} 次")
    if with_state:
        bits.append("已确认" if rec.get("ackAt") else "未确认")
        muted = rec.get("mutedUntil")
        if muted and int(muted) > now:
            bits.append(f"已静音至 {_fmt_clock(muted)}")
    dev = rec.get("deviceName") or rec.get("deviceId") or "设备"
    return f"- {dev} 的 {rec.get('name')}（{'，'.join(bits)}）"


def aggregate_active_alarms(alarms, device_id=None):
    """把活跃报警按根因归组（与前端 Lib.aggregateAlarms 同一口径）。

    返回 {"counts": {...}, "groups": [{"root": rec, "items": [连带]}], "loose": [独立]}。
    只读：不改任何记录，不写盘。"""
    active = [a for a in (alarms or [])
              if not a.get("restoredAt")
              and (device_id is None or a.get("deviceId") == device_id)]
    by_id = {a.get("id"): a for a in active if a.get("id")}
    items = {}
    dependent = set()
    for a in active:
        root_id = a.get("rootAlarmId")
        if a.get("suppressed") and root_id in by_id:
            items.setdefault(root_id, []).append(a)
            dependent.add(a.get("id"))
    groups, loose = [], []
    for a in active:
        if a.get("id") in dependent:
            continue
        kids = items.get(a.get("id"))
        if kids or a.get("rootCause"):
            groups.append({"root": a, "items": kids or []})
        else:
            loose.append(a)
    return {"counts": {"active": len(active), "suppressed": len(dependent),
                       "roots": len(groups)},
            "groups": groups, "loose": loose}



def _device_facts(dev_id, cfg, history, now, minutes, trend_limit=6):
    """同设备「全部变量当前值 + 前 N 分钟变化」事实行。
    无采样数据时返回一句如实的说明，绝不用空值或默认值填充。"""
    if history is None:
        return []
    summ = history.summary(dev_id, minutes, now)
    if not summ:
        return [f"该设备近 {minutes} 分钟无采样数据（PLC 未连接或尚未采到），各变量当前值未知"]
    order = [v.get("name") for v in ((cfg or {}).get("variables") or []) if v.get("name")]
    if not order:
        order = list(summ.keys())
    vals = []
    for n in order:
        s = summ.get(n)
        if not s:
            continue
        cur = s.get("current", s.get("last"))   # Bool/文本有 current，数值只有 last
        vals.append(f"{n}={cur}")
    lines = []
    if vals:
        lines.append(f"同设备当前值（{len(vals)}/{len(order)} 个变量有采样）：" + "，".join(vals))
    trend = history.describe(dev_id, minutes, now, only_changed=True)[:trend_limit]
    if trend:
        lines.append(f"前 {minutes} 分钟变化：" + "；".join(trend))
    return lines


def _kb_item_by_id(store, kb_id):
    """按 kbId 取对策库条目。兜底通道靠它拿到步骤正文——Dify 通道走 <KB_JSON> 自带，不需要。"""
    if not kb_id:
        return None
    for it in (getattr(store, "kb", None) or []):
        if str(it.get("id") or "") == str(kb_id):
            return it
    return None


def build_alarm_question(rec, store, history=None, with_kb=False):
    """把一条报警记录转成给 Dify 的提问文本：只用现场事实，不写结论（防幻觉）。
    history 有值时附带同设备全部变量快照与前 N 分钟趋势（清单 #12）。
    with_kb=True 时追加变量绑定的对策库条目正文——兜底通道没有 <KB_JSON>，不给就等于让它凭空编步骤。"""
    parts = [f"{rec.get('deviceName') or rec.get('deviceId') or '设备'}",
             f"变量 {rec.get('name')}",
             f"类型 {ALARM_KIND_LABEL.get(rec.get('kind'), '报警')}"]
    if rec.get("value") is not None:
        parts.append(f"当前值 {rec['value']}")
    if rec.get("limit") is not None:
        parts.append(f"限值 {rec['limit']}")
    if rec.get("kbId"):
        parts.append(f"对策主题 {rec['kbId']}")
    now = int(time.time() * 1000)
    if rec.get("triggeredAt"):
        parts.append(f"已持续 {_fmt_span(now - int(rec['triggeredAt']))}")
    # 近 24 小时同变量报警次数：帮助区分「偶发」与「反复出现」，一个短句不占预算
    dev_id = rec.get("deviceId")
    day = now - 24 * 3600 * 1000
    recent = [a for a in (getattr(store, "alarms", []) or [])
              if int(a.get("triggeredAt") or 0) >= day]
    same = [a for a in recent if a.get("deviceId") == dev_id]
    if same:
        same_var = [a for a in same if a.get("name") == rec.get("name")]
        parts.append(f"近 24 小时该设备报警 {len(same)} 次（本变量 {len(same_var)} 次）")
    facts = "；".join(parts)
    if history is not None:
        cfg = (getattr(store, "devices", {}) or {}).get(dev_id) or {}
        extra = _device_facts(dev_id, cfg, history, now, LLM_TREND_MINUTES)
        if extra:
            facts += "。" + "。".join(extra)
    facts = facts[:LLM_ALARM_FACTS_MAX]
    kb_block = ""
    if with_kb:
        item = _kb_item_by_id(store, rec.get("kbId"))
        if item:
            # 逐行去掉句末句号再用「；」连——否则会拼出「。；」这种半截标点，
            # 模型容易把它读成两段不同来源的步骤
            lines = [ln.strip().rstrip("。") for ln in str(item.get("steps") or "").splitlines()]
            steps = "；".join(ln for ln in lines if ln)[:LLM_KB_STEPS_MAX]
            steps = re.sub(r"\s{2,}", " ", steps).strip("；")
            kb_block = f"对策库条目【{item.get('title')}】：{steps}。"
    return (DIFY_QUERY_PREFIX + facts + "。" + kb_block
            + "请给出最可能原因、2-4 步排查动作、何时联系维修。")


def build_llm_context(store, history=None, limit=LLM_MAX_CONTEXT):
    """组装给模型的现场上下文：只写事实，不写结论（防编造）。

    分节按重要度排列，预算不足时整节丢弃而不是截断句子——半句事实比没有更危险。
    history 为 HistoryStore（None 表示不带趋势，测试或旧调用）。
    """
    now = int(time.time() * 1000)
    alarms = list(getattr(store, "alarms", []) or [])
    devices = getattr(store, "devices", {}) or {}
    active = [a for a in alarms if not a.get("restoredAt")]
    active.sort(key=lambda a: (_alarm_severity(a), -int(a.get("triggeredAt") or 0)))
    sections = []

    # 1) 总览：台数与条数必须写死数字——「0 条」和「没给数据」对模型是两回事
    acked = len([a for a in active if a.get("ackAt")])
    suppressed = len([a for a in active if a.get("suppressed")])
    extra = []
    if acked:
        extra.append(f"{acked} 条已确认")
    if suppressed:
        extra.append(f"{suppressed} 条为根因抑制的连带报警")
    overview = (f"【现场状态】在监控设备 {len(devices)} 台；当前进行中报警 {len(active)} 条"
                + (f"（其中 {'、'.join(extra)}）" if extra else "")
                + f"。以下为桥接在 {_fmt_clock(now)} 采集到的事实。")
    sections.append((overview, None))

    # 2) 进行中报警（安全类在前）
    if active:
        rows = [_alarm_line(a, now) for a in active[:LLM_MAX_ACTIVE_ALARMS]]
        if len(active) > LLM_MAX_ACTIVE_ALARMS:
            rows.append(f"- 另有 {len(active) - LLM_MAX_ACTIVE_ALARMS} 条未列出（按严重度排序后截断）")
        roots = sorted({str(a.get("suppressedBy") or "") for a in active if a.get("suppressed")})
        roots = [r for r in roots if r]
        if roots:
            rows.append(f"- 上述连带报警的根因变量：{'、'.join(roots)}")
        sections.append(("【当前进行中报警】", rows))
    else:
        sections.append(("【当前进行中报警】", ["无。"]))

    # 3) 前 N 分钟变化（#11 环形缓冲）——验收要求「建议里出现 0.71→0.82 这类事实」
    if history is not None and devices:
        rows = []
        for dev_id, cfg in list(devices.items())[:12]:
            name = (cfg or {}).get("name") or dev_id
            facts = _device_facts(dev_id, cfg, history, now, LLM_TREND_MINUTES)
            if not facts:
                continue
            if len(facts) == 1 and "无采样数据" in facts[0]:
                rows.append(f"- {name}：{facts[0]}")
                continue
            rows.append(f"- {name}：")
            rows.extend("  " + x for x in facts)
        if rows:
            sections.append((f"【前 {LLM_TREND_MINUTES} 分钟变化】", rows))

    # 4) 近 24 小时统计：偶发还是反复，决定要不要停机检查
    day = now - 24 * 3600 * 1000
    recent = [a for a in alarms if int(a.get("triggeredAt") or 0) >= day]
    if recent:
        restored = [a for a in recent if a.get("restoredAt")]
        rows = [f"- 近 24 小时报警 {len(recent)} 条：已恢复 {len(restored)} 条，"
                f"未恢复 {len(recent) - len(restored)} 条。"]
        counter = Counter(str(a.get("name")) for a in recent)
        rows.append("- 出现最多：" + "、".join(f"{k} {v} 次" for k, v in counter.most_common(3)) + "。")
        spans = []
        for a in restored:
            t0, t1 = int(a.get("triggeredAt") or 0), int(a.get("restoredAt") or 0)
            if t0 and t1 >= t0:
                spans.append(t1 - t0)
        if spans:
            rows.append(f"- 恢复耗时：平均 {_fmt_span(sum(spans) // len(spans))}，"
                        f"最长 {_fmt_span(max(spans))}。")
        sections.append(("【近 24 小时报警统计】", rows))

    # 5) 上次建议：明确标注「供参考、不代表本次原因」，防止模型照抄旧结论
    advised = [a for a in alarms if a.get("advice")]
    if advised:
        advised.sort(key=lambda a: -int(a.get("triggeredAt") or 0))
        a = advised[0]
        text = " ".join(str(a["advice"]).split())[:LLM_ADVICE_EXCERPT]
        tail = ""
        if a.get("restoredAt") and a.get("triggeredAt"):
            tail = f"，该报警已恢复（持续 {_fmt_span(int(a['restoredAt']) - int(a['triggeredAt']))}）"
        ago = _fmt_span(now - int(a.get("triggeredAt") or now))
        sections.append(("【上次处置建议（仅供参考，不代表本次原因）】",
                         [f"- {a.get('name')}（{a.get('deviceName') or a.get('deviceId') or '设备'}，"
                          f"{ago}前触发{tail}）：{text}"]))

    # 6) 对策主题放最后：预算不足时它最先被丢弃（趋势比标题更值钱）
    titles = [k.get("title") for k in (getattr(store, "kb", []) or [])[:10] if k.get("title")]
    if titles:
        sections.append(("【本机已有对策主题】", ["、".join(titles)]))

    out, used = [], 0
    for head, rows in sections:
        block = head if rows is None else head + "\n" + "\n".join(rows)
        if used + len(block) + 1 > limit:
            continue
        out.append(block)
        used += len(block) + 1
    return "\n".join(out)[:limit]


def parse_llm_sse(raw):
    """解析 SSE 文本，拼接 choices[0].delta.content；忽略 reasoning_content 与 [DONE]。
    返回拼接后的回答字符串。测试可注入原始 SSE 文本，不依赖真实网络。"""
    chunks = []
    for line in (raw or "").replace("\r\n", "\n").split("\n"):
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            obj = json.loads(payload)
        except ValueError:
            continue
        if not isinstance(obj, dict) or obj.get("error"):
            continue
        for ch in (obj.get("choices") or []):
            delta = ch.get("delta") if isinstance(ch, dict) else None
            if isinstance(delta, dict) and delta.get("content"):
                chunks.append(str(delta["content"]))
    return "".join(chunks)


def llm_kb_matches(question, kb_items, limit=2):
    """思考轨迹②：问题与对策标题/分类做 2-gram 重叠匹配，返回真实命中的对策。
    纯函数、零网络；匹配不到就如实返回空（不硬凑、不编造）。"""
    q = (question or "").strip()
    if not q:
        return []
    grams = {q[i:i + 2] for i in range(len(q) - 1) if len(q[i:i + 2].strip()) == 2}
    if not grams:
        return []
    scored = []
    for k in (kb_items or []):
        hay = " ".join([str(k.get("title") or ""), str(k.get("category") or "")]).strip()
        if not hay:
            continue
        score = sum(1 for g in grams if g in hay)
        if score > 0:
            scored.append((score, k))
    scored.sort(key=lambda x: (-x[0], str(x[1].get("id") or "")))
    return [k for _, k in scored[:limit]]


def llm_call_sync(cfg, question, context=""):
    """同步发起一次 LLM 问答，返回回答文本。异常向上抛，由 handler 如实转述。
    使用标准库 urllib，不引入 pip 依赖；调用放在 executor 中避免阻塞事件循环。"""
    endpoint = cfg["endpoint"].rstrip("/")
    if not endpoint or not cfg["publishableKey"]:
        raise ValueError("AI 配置不完整：缺少 endpoint 或 publishableKey")
    messages = [{"role": "system", "content": LLM_SYSTEM_PROMPT}]
    if context:
        messages.append({"role": "system", "content": "现场信息（仅作参考，未提及的不要猜测）：\n" + context})
    messages.append({"role": "user", "content": question})
    body = json.dumps({"model": LLM_MODEL, "stream": True, "messages": messages}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint + LLM_PATH, data=body, method="POST",
        headers={"Content-Type": "application/json", "Accept": "text/event-stream",
                 "Origin": cfg["origin"] or endpoint,
                 "x-wb-webapp-access-key": cfg["publishableKey"]})
    with urllib.request.urlopen(req, timeout=LLM_TIMEOUT_SEC) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    text = parse_llm_sse(raw)
    if not text:
        raise RuntimeError("AI 服务返回了空回答（可能是通道失效或额度不足）")
    return text


def llm_call_stream(cfg, question, context=""):
    """真流式版本：逐段 yield 模型 delta 文本（与 llm_call_sync 相同的错误语义）。
    HTTPError 在连接阶段抛出；读流阶段的中断/超时同样向上抛。
    按 SSE 事件帧（\\n\\n 分隔）复用 parse_llm_sse 解析，半帧留在缓冲。"""
    endpoint = cfg["endpoint"].rstrip("/")
    if not endpoint or not cfg["publishableKey"]:
        raise ValueError("AI 配置不完整：缺少 endpoint 或 publishableKey")
    messages = [{"role": "system", "content": LLM_SYSTEM_PROMPT}]
    if context:
        messages.append({"role": "system", "content": "现场信息（仅作参考，未提及的不要猜测）：\n" + context})
    messages.append({"role": "user", "content": question})
    body = json.dumps({"model": LLM_MODEL, "stream": True, "messages": messages}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint + LLM_PATH, data=body, method="POST",
        headers={"Content-Type": "application/json", "Accept": "text/event-stream",
                 "Origin": cfg["origin"] or endpoint,
                 "x-wb-webapp-access-key": cfg["publishableKey"]})
    with urllib.request.urlopen(req, timeout=LLM_TIMEOUT_SEC) as resp:
        buf = b""
        while True:
            chunk = resp.read(512)
            if not chunk:
                break
            buf += chunk
            while b"\n\n" in buf:
                frame, buf = buf.split(b"\n\n", 1)
                text = parse_llm_sse(frame.decode("utf-8", errors="replace"))
                if text:
                    yield text
        if buf:
            text = parse_llm_sse(buf.decode("utf-8", errors="replace"))
            if text:
                yield text


async def llm_get_handler(request):
    """AI 兜底状态：是否启用 + 配置是否完整（不回传 publishableKey 明文）+ 本地调用计数。
    注意：额度在服务端，桥接只能统计「本机调用过多少次」，查不到「还剩多少次」。"""
    cfg = request.app["llm"]
    configured = bool(cfg["endpoint"] and cfg["publishableKey"] and cfg["origin"])
    dify = request.app.get("dify") or {}
    usage = request.app["monitor"].store.llm_usage()
    return web.json_response({"ok": True, "enabled": cfg["enabled"],
                              "configured": configured, "model": LLM_MODEL,
                              "difyEnabled": bool(dify.get("enabled")),
                              "usage": usage})


async def dify_backup_handler(request):
    """Dify 配置备份状态（只读）：最新一份的时间与份数，供设置页提示。"""
    latest_name = None
    days = None
    count = 0
    try:
        if DIFY_BACKUP_DIR.is_dir():
            dirs = [d for d in DIFY_BACKUP_DIR.iterdir() if d.is_dir()]
            count = len(dirs)
            if dirs:
                latest = max(dirs, key=lambda d: d.stat().st_mtime)
                latest_name = latest.name
                days = int((time.time() - latest.stat().st_mtime) // 86400)
    except OSError:
        pass
    return web.json_response({"ok": True, "count": count,
                              "latest": latest_name, "days": days})


async def history_handler(request):
    """设备历史趋势（只读，内存数据，不落盘）。
    GET /api/history/{deviceId}?minutes=10
    返回结构化摘要 + 中文描述行（与 #12 塞给 AI 的内容完全一致，便于核对）。"""
    dev_id = request.match_info.get("device_id") or ""
    try:
        minutes = int(request.query.get("minutes") or 10)
    except (TypeError, ValueError):
        minutes = 10
    minutes = max(1, min(minutes, HISTORY_MAX_MINUTES))
    mon = request.app["monitor"]
    if dev_id not in mon.store.devices:
        return web.json_response({"ok": False, "error": "设备不存在"}, status=404)
    return web.json_response({
        "ok": True, "deviceId": dev_id, "minutes": minutes,
        "summary": mon.history.summary(dev_id, minutes),
        "lines": mon.history.describe(dev_id, minutes),
        "stats": mon.history.stats(),
    })


async def llm_ask_handler(request):
    """AI 问答兜底：问题 + 桥接侧现场上下文 → WorkBuddy 免密钥 LLM。
    失败一律如实返回错误文案，前端展示跳转入口，绝不编造答案。"""
    if not token_ok(request):
        return web.json_response({"ok": False, "error": "invalid token"}, status=401)
    cfg = request.app["llm"]
    if not cfg["enabled"]:
        return web.json_response({"ok": False,
                                  "error": "AI 兜底未启用：请在桥接电脑 bridge/llm-config.json 中设置 enabled 为 true"},
                                 status=403)
    try:
        body = await request.json()
    except (ValueError, TypeError):
        return web.json_response({"ok": False, "error": "请求格式错误"}, status=400)
    question = str((body or {}).get("question", "")).strip()[:LLM_MAX_QUESTION]
    if not question:
        return web.json_response({"ok": False, "error": "请先输入要问的问题"}, status=400)
    # 限流：每来源 IP 每分钟最多 N 次（AI 额度与工作台共享）
    app = request.app
    ip = request.remote or "?"
    now = time.time()
    log = app["llm_log"].setdefault(ip, [])
    app["llm_log"][ip] = [t for t in log if now - t < 60]
    if len(app["llm_log"][ip]) >= LLM_RATE_PER_MIN:
        return web.json_response({"ok": False, "error": "提问太频繁，请稍后再试（每分钟最多 8 次）"}, status=429)
    app["llm_log"][ip].append(now)

    # 思考轨迹（切片七）：Accept 带 text/event-stream 走分步 SSE；否则保持旧 JSON（兼容未升级前端）
    if "text/event-stream" in (request.headers.get("Accept") or ""):
        return await _llm_ask_sse(request, cfg, question)
    return await _llm_ask_json(request, cfg, question, ip)


async def _llm_ask_json(request, cfg, question, ip):
    """旧版单步 JSON 行为（逻辑原样保留）。"""
    store = request.app["monitor"].store
    context = build_llm_context(store, request.app["monitor"].history)
    loop = asyncio.get_running_loop()
    try:
        answer = await loop.run_in_executor(None, llm_call_sync, cfg, question, context)
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass
        LOG.warning("[AI] 服务返回 HTTP %s：%s", e.code, detail)
        store.bump_llm_usage(False, "HTTP %s" % e.code)
        return web.json_response({"ok": False,
                                  "error": f"AI 服务返回错误（HTTP {e.code}）。可到工作台「AI」入口重试；本地报警与对策不受影响。"},
                                 status=502)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        LOG.warning("[AI] 网络/超时失败：%s", e)
        store.bump_llm_usage(False, "网络/超时")
        return web.json_response({"ok": False,
                                  "error": "连接 AI 服务失败（网络不通或超时）。请检查桥接电脑联网；本地报警与对策不受影响。"},
                                 status=502)
    except (ValueError, RuntimeError) as e:
        LOG.warning("[AI] 配置/响应异常：%s", e)
        store.bump_llm_usage(False, str(e)[:80])
        return web.json_response({"ok": False, "error": str(e)}, status=502)
    except Exception as e:
        LOG.exception("[AI] 未预期的问答失败")
        store.bump_llm_usage(False, "未预期异常")
        return web.json_response({"ok": False,
                                  "error": "AI 问答暂时不可用：" + str(e)[:120]}, status=502)
    LOG.info("[AI] 问答成功（来源 %s，问题 %d 字，回答 %d 字）", ip, len(question), len(answer))
    store.bump_llm_usage(True)
    return web.json_response({"ok": True, "answer": answer, "model": LLM_MODEL,
                              "notice": "AI 生成仅供参考，请以现场实际情况和规程为准"})


async def _llm_ask_sse(request, cfg, question):
    """思考轨迹版：分步真实执行并逐帧上报（security→context→kb→llm→answer|error→end）。
    每帧 summary 都来自真实执行结果（真实统计/真实命中/真实耗时），失败在哪一步就在哪一步如实上报。
    鉴权/限流/未启用在进入本函数前已按 JSON 返回。"""
    resp = web.StreamResponse()
    resp.headers["Content-Type"] = "text/event-stream; charset=utf-8"
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Accel-Buffering"] = "no"
    await resp.prepare(request)

    async def send(obj):
        await resp.write(("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8"))

    ip = request.remote or "?"
    loop = asyncio.get_running_loop()
    store = request.app["monitor"].store
    t0 = time.time()
    try:
        await send({"type": "step", "step": "security", "label": "安全边界", "state": "done",
                    "summary": "全程只读 · 不写 PLC"})
        history = request.app["monitor"].history
        context = build_llm_context(store, history)
        n_active = len([a for a in (getattr(store, "alarms", []) or []) if not a.get("restoredAt")])
        n_dev = len(getattr(store, "devices", {}) or {})
        n_kb = len(getattr(store, "kb", []) or [])
        n_pts = (history.stats() or {}).get("points", 0) if history is not None else 0
        t1 = time.time()
        await send({"type": "step", "step": "context", "label": "收集现场上下文", "state": "done",
                    "summary": f"{n_dev} 台设备 · {n_active} 条活跃报警 · {n_kb} 条对策"
                               + (f" · 趋势 {n_pts} 点" if n_pts else " · 暂无趋势采样"),
                    "ms": max(1, int((t1 - t0) * 1000))})

        matches = llm_kb_matches(question, getattr(store, "kb", []) or [], limit=2)
        titles = [m.get("title") for m in matches if m.get("title")]
        kb_sum = "命中 " + "、".join(titles) if titles else "未命中对策，仅凭现场上下文回答"
        t2 = time.time()
        await send({"type": "step", "step": "kb", "label": "检索对策库", "state": "done",
                    "summary": kb_sum, "ms": max(1, int((t2 - t1) * 1000))})

        await send({"type": "step", "step": "llm", "label": "调用模型思考", "state": "running",
                    "summary": f"模型 {LLM_MODEL} · 超时 {LLM_TIMEOUT_SEC}s"})
        # 真流式：后台线程逐段产出模型 delta，事件循环逐段转发（不阻塞轮询）
        q_out = queue.Queue()

        def _produce():
            try:
                for text in llm_call_stream(cfg, question, context):
                    q_out.put(("delta", text))
                q_out.put(("done", None))
            except Exception as e:   # noqa: BLE001 —— 统一交由下方 except 链如实分类转述
                q_out.put(("error", e))

        threading.Thread(target=_produce, daemon=True).start()
        collected = []
        try:
            while True:
                kind, payload = await loop.run_in_executor(None, q_out.get)
                if kind == "delta":
                    collected.append(payload)
                    await send({"type": "delta", "text": payload})
                elif kind == "done":
                    break
                else:
                    raise payload
            answer = "".join(collected)
            if not answer:
                raise RuntimeError("AI 服务返回了空回答（可能是通道失效或额度不足）")
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", errors="replace")[:200]
            except Exception:
                pass
            LOG.warning("[AI] 服务返回 HTTP %s：%s", e.code, detail)
            store.bump_llm_usage(False, "HTTP %s" % e.code)
            await send({"type": "error", "step": "llm",
                        "message": f"AI 服务返回错误（HTTP {e.code}）。可到工作台「AI」入口重试；本地报警与对策不受影响。"})
            await send({"type": "end"})
            await resp.write_eof()
            return resp
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            LOG.warning("[AI] 网络/超时失败：%s", e)
            store.bump_llm_usage(False, "网络/超时")
            await send({"type": "error", "step": "llm",
                        "message": "连接 AI 服务失败（网络不通或超时）。请检查桥接电脑联网；本地报警与对策不受影响。"})
            await send({"type": "end"})
            await resp.write_eof()
            return resp
        except (ValueError, RuntimeError) as e:
            LOG.warning("[AI] 配置/响应异常：%s", e)
            store.bump_llm_usage(False, str(e)[:80])
            await send({"type": "error", "step": "llm", "message": str(e)})
            await send({"type": "end"})
            await resp.write_eof()
            return resp
        except Exception as e:
            LOG.exception("[AI] 未预期的问答失败")
            store.bump_llm_usage(False, "未预期异常")
            await send({"type": "error", "step": "llm", "message": "AI 问答暂时不可用：" + str(e)[:120]})
            await send({"type": "end"})
            await resp.write_eof()
            return resp
        t3 = time.time()
        await send({"type": "step", "step": "llm", "label": "调用模型思考", "state": "done",
                    "summary": f"模型 {LLM_MODEL} · {len(answer)} 字", "ms": max(1, int((t3 - t2) * 1000))})
        total = round(time.time() - t0, 1)
        await send({"type": "step", "step": "answer", "label": "生成回答", "state": "done",
                    "summary": f"共 {len(answer)} 字 · 总耗时 {total}s"})
        LOG.info("[AI] 问答成功（SSE 轨迹，来源 %s，问题 %d 字，回答 %d 字，总耗时 %.1fs）",
                 ip, len(question), len(answer), total)
        store.bump_llm_usage(True)
        await send({"type": "answer", "answer": answer, "model": LLM_MODEL,
                    "notice": "AI 生成仅供参考，请以现场实际情况和规程为准"})
        await send({"type": "end"})
        await resp.write_eof()
        return resp
    except (ConnectionResetError, asyncio.CancelledError):
        try:
            await resp.write_eof()
        except Exception:
            pass
        return resp


# ---------------------------------------------------------------- WebSocket
async def agent_health_handler(request):
    """零数据健康探针（清单 #27）：只回服务身份与时间戳，不含设备/报警/凭据。
    用途：从 Dify 容器或插件侧访问它，判断「能不能出站到桥接」——
    Dify 代码节点走 ssrf_proxy 时私有地址常被拦，这是先验的实测点。
    刻意不要求口令：探针一旦加了鉴权就无法用来判断「网络通不通 vs 被 401」。"""
    return web.json_response({"ok": True, "service": "plc-monitor-bridge",
                              "ts": int(time.time() * 1000)})


async def agent_ask_handler(request):
    """报警追问代理（Step2 前端多轮）：前端只传 alarmId + question，Dify 凭据与会话 id 全留桥接侧。
    在报警对应的同一 conversationId 里追问，带现场事实上下文；不写回 advice、不播报
    （追问属临时问答，不是新方案）。失败如实返回，不编造。"""
    if not token_ok(request):
        return web.json_response({"ok": False, "error": "invalid token"}, status=401)
    cfg = request.app["dify"]
    if not cfg.get("enabled"):
        return web.json_response({"ok": False,
                                  "error": "报警智能体未启用：请在桥接电脑 bridge/dify-config.json 中设置 enabled 为 true"},
                                 status=403)
    try:
        body = await request.json()
    except (ValueError, TypeError):
        return web.json_response({"ok": False, "error": "请求格式错误"}, status=400)
    alarm_id = str((body or {}).get("alarmId", "")).strip()
    question = str((body or {}).get("question", "")).strip()[:LLM_MAX_QUESTION]
    if not alarm_id or not question:
        return web.json_response({"ok": False, "error": "缺少 alarmId 或问题"}, status=400)
    monitor = request.app["monitor"]
    rec = next((a for a in monitor.store.alarms if a.get("id") == alarm_id), None)
    if not rec:
        return web.json_response({"ok": False, "error": "该报警已不在历史中，无法追问"}, status=404)
    cid = rec.get("conversationId") or ""
    if not cid:
        return web.json_response({"ok": False,
                                  "error": "该报警没有智能体会话（可能由兜底通道生成），无法多轮追问"}, status=409)
    # 限流：与 AI 问答独立计数，防额度失控
    app = request.app
    ip = request.remote or "?"
    now = time.time()
    log = app["agent_log"].setdefault(ip, [])
    app["agent_log"][ip] = [t for t in log if now - t < 60]
    if len(app["agent_log"][ip]) >= LLM_RATE_PER_MIN:
        return web.json_response({"ok": False, "error": "追问太频繁，请稍后再试（每分钟最多 8 次）"}, status=429)
    app["agent_log"][ip].append(now)

    loop = asyncio.get_running_loop()
    context = build_alarm_question(rec, monitor.store, monitor.history)
    full_q = f"{context}。值班人员追问：{question}"
    try:
        answer, returned_cid = await loop.run_in_executor(
            None, dify_call_sync, cfg, full_q, rec.get("deviceId") or "bridge", cid,
            monitor.store.kb)
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace")[:160]
        except Exception:
            pass
        LOG.warning("[智能体] 追问 HTTP 失败 %s: %s", e.code, detail)
        return web.json_response({"ok": False, "error": f"智能体服务返回错误（{e.code}）"}, status=502)
    except Exception as e:
        LOG.warning("[智能体] 追问失败: %s", e)
        return web.json_response({"ok": False, "error": "智能体追问失败，请稍后重试"}, status=502)
    return web.json_response({"ok": True, "answer": answer,
                              "conversationId": returned_cid or cid,
                              "alarmId": alarm_id, "source": "dify"})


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
        # 确认/静音状态快照：新端连上即可看到其他端的操作（全局静音 + 单条补丁）
        await ws.send_json({"type": "alarm-state", **monitor.store.alarm_state_payload()})
        # 并推送权威设备列表与墓碑：新端连上即可看到其他端添加的设备（跨端同步）
        await ws.send_json({"type": "devices", "devices": list(monitor.store.devices.values()),
                            "deleted": list(monitor.store.deleted)})
        # 推送对策库快照（智能体面板首屏直接渲染）
        await ws.send_json({"type": "kb", "items": monitor.store.kb})
        # 推送语音播报配置/状态/最近记录（桥接电脑的全局设置，跨端同步）
        if monitor.tts:
            await ws.send_json({"type": "tts", **monitor.tts.payload()})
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
                        # 该设备的未恢复报警已收口为「已恢复」→ 推全量快照，在线各端立即落到历史
                        await monitor.broadcast({"type": "alarms",
                                                 "records": monitor.store.recent_alarms(SYNC_ALARM_COUNT)})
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
    ap.add_argument("--kb-password", default="",
                    help="对策库编辑口令（也可用 bridge/kb-password.txt 文件；未设置 = 全端只读）")
    ap.add_argument("--data-dir", default=None,
                    help="数据目录（默认 bridge/data；模拟模式 bridge/data-demo）")
    ap.add_argument("--tts-driver", choices=("auto", "sapi", "noop"), default="auto",
                    help="语音驱动：auto=Windows 用系统 SAPI 否则静默；noop=只记录不发声（测试/无扬声器）；sapi=强制系统语音")
    ap.add_argument("--llm-config", default="",
                    help="AI 兜底配置文件路径（默认 bridge/llm-config.json；未启用时前端 AI 入口给出提示）")
    ap.add_argument("--dify-config", default="",
                    help="Dify 报警智能体配置路径（默认 bridge/dify-config.json；enabled=true 才启用）")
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
    driver = (NoopTTSDriver() if args.tts_driver == "noop" or
              (args.tts_driver == "auto" and sys.platform != "win32")
              else WindowsSapiDriver())
    tts = TTSAnnouncer(data_dir, driver)
    password = resolve_password(args.password, Path(__file__).resolve().parent)
    kb_password = resolve_kb_password(args.kb_password, Path(__file__).resolve().parent)
    llm_cfg = resolve_llm_config(args.llm_config, Path(__file__).resolve().parent)
    dify_cfg = resolve_dify_config(args.dify_config, Path(__file__).resolve().parent)
    monitor = Monitor(store, tts, dify_cfg=dify_cfg, llm_cfg=llm_cfg)

    app = web.Application()
    app["monitor"] = monitor
    app["password"] = password
    app["kb_password"] = kb_password
    app["kb_tokens"] = {}        # 编辑令牌 -> 过期时间戳
    app["kb_unlock_log"] = {}    # 来源 IP -> 最近失败尝试时间戳（限流）
    app["tts"] = tts
    app["llm"] = llm_cfg         # AI 兜底配置（凭据仅存桥接侧，不下发前端）
    app["llm_log"] = {}          # 来源 IP -> 最近提问时间戳（限流）
    app["agent_log"] = {}        # 报警追问独立限流（与 AI 问答分开计数）
    app["dify"] = dify_cfg       # Dify 报警智能体配置（apiKey 仅存桥接侧）

    async def on_start(app_):
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(_loop_exception_handler)
        tts.bind_loop(loop, monitor)
        await monitor.start_all()
        # 持续跟进：重建活动报警会话 + 启动后台调度器（总开关关闭时内部不做事）
        monitor.rebuild_followups()
        followup_task = asyncio.create_task(monitor._followup_loop())

        async def on_cleanup(app_):
            followup_task.cancel()

        app.on_cleanup.append(on_cleanup)

    app.on_startup.append(on_start)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/auth-check", auth_check_handler)
    app.router.add_get("/api/kb", kb_get_handler)
    app.router.add_get("/api/history/{device_id}", history_handler)
    app.router.add_post("/api/kb/unlock", kb_unlock_handler)
    app.router.add_post("/api/kb", kb_post_handler)
    app.router.add_get("/api/alarms/state", alarms_state_handler)
    app.router.add_get("/api/alarms/aggregate", alarms_aggregate_handler)
    app.router.add_post("/api/alarms/ack", alarms_ack_handler)
    app.router.add_post("/api/alarms/mute", alarms_mute_handler)
    app.router.add_get("/api/tts", tts_get_handler)
    app.router.add_post("/api/tts", tts_post_handler)
    app.router.add_post("/api/tts/test", tts_test_handler)
    app.router.add_get("/api/llm", llm_get_handler)
    app.router.add_get("/api/dify-backup", dify_backup_handler)
    app.router.add_post("/api/llm/ask", llm_ask_handler)
    app.router.add_post("/api/agent/ask", agent_ask_handler)
    app.router.add_get("/api/agent/health", agent_health_handler)
    app.router.add_get("/", lambda r: web.FileResponse(FRONTEND_DIR / "index.html"))
    app.router.add_static("/", FRONTEND_DIR, show_index=True)

    plc_ips = [d.get("ip") for d in store.devices.values() if d.get("ip")]
    plan = address_plan(local_addresses(plc_ips), plc_ips)
    default_ip = local_ip()
    LOG.info("=" * 52)
    LOG.info("  plc功能监控 — 桥接服务已启动" + ("（模拟模式）" if DEMO else ""))
    LOG.info("  数据目录: %s", data_dir)
    if plan:
        best = plan[0]
        best_note = (" · 与 PLC 同网段 %s" % "、".join(best["plcHits"])) if best["plcHits"] else ""
        if plc_ips and not best["plcHits"]:
            best_note = " · 与 PLC 不同网段，只能本网段设备打开"
        LOG.info("  手机浏览器打开:  http://%s:%s（%s%s）", best["ip"], args.port, best["label"], best_note)
        if len(plan) > 1:
            LOG.info("  其他可用地址（连同一服务；手机用与自己同网段的那条）:")
            for row in plan[1:]:
                note = ("  · 与 PLC 同网段 %s" % "、".join(row["plcHits"])) if row["plcHits"] else ""
                if row["kind"] == "tailscale":
                    note += "  （远程请用 https://<机器名>.ts.net）"
                LOG.info("    http://%s:%s  [%s]%s", row["ip"], args.port, row["label"], note)
        if plc_ips and not best["plcHits"]:
            LOG.warning("  注意: 没有一块已配 IP 的网卡与 PLC（%s）同网段 —— 查网线插在哪个口、"
                        "该网口是否配了同网段地址", "、".join(plc_ips))
        elif best["plcHits"] and not same_subnet(default_ip, best["ip"]):
            LOG.info("  提示: 默认上网地址 %s 与 PLC 不同网段，手机请用 %s:%s",
                     default_ip, best["ip"], args.port)
    else:
        LOG.info("  手机浏览器打开:  http://%s:%s", default_ip, args.port)
    LOG.info("  访问口令: %s", "已启用（连接需携带口令）" if password else "未启用（局域网内任何人可查看数据）")
    LOG.info("  对策库: %d 条初始模板；编辑权限 %s", len(store.kb),
             "已启用（需编辑口令解锁）" if kb_password else "只读（未配置 kb-password.txt）")
    LOG.info("  报警确认/静音: 已启用（桥接本地状态，不写 PLC；跨端实时同步）")
    LOG.info("  语音播报: 引擎 %s / %s；总开关 %s（在手机端「智能体」开启）",
             tts.driver.name, "静默记录" if tts.driver.dry_run else "系统语音",
             "开" if tts.config.get("enabled") else "关")
    LOG.info("  AI 兜底: %s（配置 %s；端点可被 llm-config.json 覆盖）",
             "已启用" if llm_cfg["enabled"] else "未启用",
             "完整" if (llm_cfg["endpoint"] and llm_cfg["publishableKey"] and llm_cfg["origin"]) else "不完整")
    LOG.info("  报警智能体(Dify): %s（懒连接：报警时才调；失败走兜底；%s）",
             "已启用" if dify_cfg["enabled"] else "未启用（总开关关）", dify_cfg["url"])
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
