/* plc功能监控 — 纯逻辑函数库
 * 供 app.js（浏览器）与 tests/test_lib.test.cjs（Node）共用。
 * 只放无副作用、不依赖 DOM / IndexedDB 的函数。
 */
'use strict';

const Lib = {

  /* ---------- 基础工具 ---------- */
  uid() {
    return Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
  },
  esc(s) {
    return String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  },

  /* ---------- 时间格式化 ---------- */
  fmtTs(ts) {
    const d = new Date(ts);
    const p = n => String(n).padStart(2, '0');
    return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  },
  fmtHM(ts) {
    const d = new Date(ts);
    const p = n => String(n).padStart(2, '0');
    return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  },
  fmtDay(ts) {
    const d = new Date(ts);
    return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日`;
  },

  /* ---------- 数值与地址 ---------- */
  /* 数值显示规则：整数直接显示；小数保留 2 位去无效 0；绝对值 ≥ 1000 不显示小数 */
  fmtNum(v) {
    if (typeof v === 'number') {
      if (!Number.isFinite(v)) return '--';
      if (Number.isInteger(v)) return String(v);
      if (Math.abs(v) >= 1000) return v.toFixed(0);
      return v.toFixed(2).replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '');
    }
    return String(v);
  },
  addrText(v) {
    const base = `DB${v.db}.DBB${v.offset}`;
    if (v.type === 'Bool') return `${base}.${v.bit}`;
    return base;
  },

  /* ---------- 报警时长 ---------- */
  /* 持续时长 = 恢复时间 − 触发时间；<1分钟 秒；<1小时 分秒；否则 时分 */
  durText(ms) {
    const s = Math.floor(ms / 1000);
    if (s < 60) return `${s} 秒`;
    const m = Math.floor(s / 60);
    if (m < 60) return `${m} 分 ${s % 60} 秒`;
    const h = Math.floor(m / 60);
    return `${h} 时 ${m % 60} 分`;
  },
  /* 历史报警按触发日期分组，返回 [{day, items}]，日期倒序 */
  groupAlarmsByDay(alarms) {
    const groups = {};
    for (const a of alarms) {
      const d = Lib.fmtDay(a.triggeredAt);
      (groups[d] = groups[d] || []).push(a);
    }
    return Object.keys(groups)
      .sort()
      .reverse()
      .map(d => ({ day: d, items: groups[d] }));
  },

  /* ---------- 输入校验（PRD 4.1） ---------- */
  /* 返回 null 表示通过，否则返回错误提示文案 */
  isValidIPv4(ip) {
    if (typeof ip !== 'string') return false;
    const m = ip.match(/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/);
    if (!m) return false;
    return m.slice(1).every(x => {
      if (x.length > 1 && x[0] === '0') return false; /* 不允许前导 0 */
      return parseInt(x, 10) <= 255;
    });
  },
  validateDevice({ name, ip, rack, slot, port, interval }) {
    if (!name || !String(name).trim()) return '请填写设备名称';
    if (!Lib.isValidIPv4(ip)) return 'IP 地址格式不正确';
    if (!Number.isInteger(rack) || rack < 0) return '机架必须是不小于 0 的整数';
    if (!Number.isInteger(slot) || slot < 0) return '插槽必须是不小于 0 的整数';
    if (!Number.isInteger(port) || port < 1 || port > 65535) return '端口必须在 1–65535 之间';
    if (!Number.isInteger(interval) || interval < 1 || interval > 60) return '轮询间隔必须在 1–60 秒之间';
    return null;
  },
  validateVariable(v, existingNames) {
    if (!v.name || !String(v.name).trim()) return '变量名不能为空';
    if (existingNames && existingNames.has(v.name.trim())) return `变量名重复：${v.name}`;
    if (!Number.isInteger(v.db) || v.db < 0) return 'DB 号必须是不小于 0 的整数';
    if (!Number.isInteger(v.offset) || v.offset < 0) return '字节偏移必须是不小于 0 的整数';
    if (v.type === 'Bool' && (!Number.isInteger(v.bit) || v.bit < 0 || v.bit > 7)) return '位号必须在 0–7 之间';
    if (!['Bool', 'Int', 'Real', 'DInt', 'Word', 'String'].includes(v.type)) return '变量类型不正确';
    if (v.unit && String(v.unit).length > 8) return '单位最长 8 个字符';
    return null;
  },
  validateBridgeUrl(url) {
    if (!url) return null;
    if (!/^wss?:\/\/.+/.test(url)) return '桥接地址需以 ws:// 或 wss:// 开头';
    return null;
  },

  /* ---------- 桥接地址规范化（局域网 / Tailscale 远程通用） ---------- */
  /* 把用户输入的桥接地址统一为 ws:// 或 wss:// 完整地址，无法识别返回 null。
   * 支持：
   *   ''                      → ''（留空 = 同源连接）
   *   ws://…  wss://…         → 原样（去尾斜杠）
   *   http://… https://…      → ws://… wss://…（Tailscale serve 打印的是 https 地址，可直接粘贴）
   *   主机[:端口][/路径]      → 按页面协议补全：https 页面 → wss（避免混合内容被浏览器拦截） */
  normalizeBridgeBase(input, pageHttps) {
    let v = String(input == null ? '' : input).trim().replace(/\/+$/, '');
    if (!v) return '';
    if (/^wss?:\/\//i.test(v)) return v;
    if (/^https:\/\//i.test(v)) return 'wss://' + v.slice(8);
    if (/^http:\/\//i.test(v)) return 'ws://' + v.slice(7);
    v = v.replace(/^\/+/, '');
    if (!v) return '';
    return (pageHttps ? 'wss://' : 'ws://') + v;
  },

  /* ---------- 桥接访问口令 ---------- */
  /* 给 WS 地址追加 token 参数（口令为空时原样返回） */
  wsTokenUrl(url, token) {
    if (!token) return url;
    return url + (url.includes('?') ? '&' : '?') + 'token=' + encodeURIComponent(token);
  },
  /* 由桥接 WS 地址推导 auth-check 的 HTTP 地址；base 为空或非法时回退页面同源 */
  authUrlFromBase(base, origin) {
    if (base) {
      try {
        const u = new URL(base.replace(/^ws/i, 'http'));
        return `${u.protocol}//${u.host}/auth-check`;
      } catch (e) { /* 回退同源 */ }
    }
    return `${origin}/auth-check`;
  },

  /* ---------- 对策库（智能体板块） ---------- */
  /* 桥接地址 → HTTP 基址（ws://→http://，wss://→https://，http(s) 原样）。非法输入回退同源。 */
  kbHttpBase(base, origin) {
    if (base) {
      try {
        const u = new URL(base.replace(/^ws/i, 'http'));
        return `${u.protocol}//${u.host}`;
      } catch (e) { /* 回退同源 */ }
    }
    return origin || '';
  },

  /* 编辑令牌剩余时间文案：>0 返回"X 小时 Y 分"/"Y 分钟"，已过期返回空串（usedAt 毫秒） */
  kbRemaining(expMs, nowMs) {
    const left = Math.floor((expMs - nowMs) / 60000);
    if (left <= 0) return '';
    if (left < 60) return `${left} 分钟`;
    const h = Math.floor(left / 60), m = left % 60;
    return m ? `${h} 小时 ${m} 分` : `${h} 小时`;
  },

  /* ---------- 报警监听（智能体板块） ---------- */
  /* 活跃报警键：设备+变量+类别（bool/high/low/stall）——同一变量的多类报警相互独立 */
  alarmKey(rec) {
    return `${rec.deviceId}:${rec.name}:${rec.kind || 'bool'}`;
  },
  /* 报警类别文案 */
  alarmKindText(kind) {
    return { bool: '报警位', high: '超上限', low: '低于下限', stall: '计数中断' }[kind || 'bool'] || '报警';
  },
  /* 报警聚合（#13）：把活跃报警按根因归组，与桥接 aggregate_active_alarms 同口径。
   * 返回 { groups: [{ root, items }], loose: [] }：items 为被该根因抑制的连带报警。
   * 只读纯函数——不改入参、不依赖 DOM。 */
  aggregateAlarms(alarms) {
    const list = (Array.isArray(alarms) ? alarms : []).filter(a => a && !a.restoredAt);
    const byId = new Map();
    for (const a of list) { if (a.id) byId.set(a.id, a); }
    const items = new Map();
    const dependent = new Set();
    for (const a of list) {
      if (a.suppressed && a.rootAlarmId && byId.has(a.rootAlarmId)) {
        if (!items.has(a.rootAlarmId)) items.set(a.rootAlarmId, []);
        items.get(a.rootAlarmId).push(a);
        dependent.add(a.id);
      }
    }
    const groups = [], loose = [];
    for (const a of list) {
      if (dependent.has(a.id)) continue;
      const kids = items.get(a.id) || [];
      if (kids.length || a.rootCause) groups.push({ root: a, items: kids });
      else loose.push(a);
    }
    return { groups, loose };
  },

  /* ---------- 报警确认 / 静音 ---------- */
  /* 静音判定：单条 mutedUntil=-1 表示直到恢复（记录恢复后不再展示）；
   * 全局 muteUntil=-1 表示直到手动解除。只影响提醒，不影响报警判定/落盘。 */
  alarmMuted(rec, now, globalUntil) {
    if (!rec) return false;
    const one = Number(rec.mutedUntil || 0);
    if (one === -1 || one > now) return true;
    const all = Number(globalUntil || 0);
    return all === -1 || all > now;
  },
  /* 静音剩余文案：-1 单条=直到恢复 / 全局=直到手动解除；正数=剩余分钟；到期=空串 */
  muteRemainText(until, now, global) {
    const u = Number(until || 0);
    if (u === -1) return global ? '直到手动解除' : '直到恢复';
    if (u <= now) return '';
    if (u - now < 60000) return '即将结束';
    return `剩余 ${Math.ceil((u - now) / 60000)} 分钟`;
  },
  /* 静音时长归一化：0=取消、-1=不限时、1..1440 分钟；非法返回 null（与桥接一致） */
  normalizeMuteMinutes(v) {
    if (v === 0 || v === '0' || v === -1 || v === '-1') return Number(v);
    const n = Number(v);
    if (!Number.isInteger(n) || n < 1 || n > 1440) return null;
    return n;
  },
  /* 合并确认/静音补丁：opAt 较新者胜，避免旧广播覆盖最新状态 */
  applyAlarmPatch(rec, patch) {
    if (!rec || !patch || !patch.id) return rec;
    if ((rec.opAt || 0) > (patch.opAt || 0)) return rec;
    const out = { ...rec };
    for (const k of ['opAt', 'ackAt', 'ackBy', 'mutedAt', 'mutedUntil']) {
      if (patch[k] !== undefined) out[k] = patch[k];
    }
    return out;
  },

  /* ---------- 语音播报（智能体切片四） ---------- */
  /* 播报范围文案：配置存桥接电脑，手机端只展示/修改 */
  ttsScopeText(scope) {
    return { all: '全部报警', active: '仅未恢复', key: '仅关键指标' }[scope || 'all'] || '全部报警';
  },

  /* ---------- 本地搜索 / 快捷指令（智能体切片五） ---------- */
  /* 本地搜索：在已同步到前端的数据中检索。零外网依赖——断网也能用。
   * 参数 data: { kbItems, alarms, devices, snapshot, currentDeviceId }
   * 返回 [{ type, id, deviceId, title, sub, hint }]，type: kb|alarm|device|variable
   * 结果按类型排序（对策→报警→设备→变量），每组最多 limit 条。 */
  agentSearch(query, data, limit = 20) {
    const q = String(query == null ? '' : query).trim().toLowerCase();
    if (!q) return [];
    const has = (...xs) => xs.some(x => x != null && String(x).toLowerCase().includes(q));
    const out = [];
    // 1) 对策库：标题/分类/步骤
    for (const k of (data.kbItems || [])) {
      const body = k.steps || '';
      if (has(k.title, k.category, body)) {
        out.push({ type: 'kb', id: k.id, title: k.title,
          sub: k.category || '处置对策',
          hint: has(body) && !has(k.title, k.category) ? '步骤中含关键词' : '' });
      }
    }
    // 2) 报警：变量名/设备名/类别
    for (const a of (data.alarms || [])) {
      if (has(a.name, a.deviceName, Lib.alarmKindText(a.kind))) {
        out.push({ type: 'alarm', id: a.id, deviceId: a.deviceId,
          title: a.name, sub: `${a.deviceName || ''} · ${Lib.alarmKindText(a.kind)}`.trim(),
          hint: a.restoredAt ? '已恢复' : '进行中' });
      }
    }
    // 3) 设备：名称/IP/机架
    for (const d of (data.devices || [])) {
      if (has(d.name, d.ip, d.rack)) {
        out.push({ type: 'device', id: d.id, deviceId: d.id,
          title: d.name, sub: d.ip || '', hint: `${(d.variables || []).length} 个变量` });
      }
    }
    // 4) 变量：变量名/单位/地址（附当前值从 snapshot 取）
    for (const d of (data.devices || [])) {
      const snap = (data.snapshot || {})[d.id];
      for (const v of (d.variables || [])) {
        if (has(v.name, v.unit, Lib.addrText(v))) {
          const val = snap && snap.values ? snap.values[v.name] : undefined;
          out.push({ type: 'variable', id: v.name, deviceId: d.id,
            title: v.name, sub: `${d.name} · ${Lib.addrText(v)}`,
            hint: (val === undefined || val === null) ? '' : `当前 ${Lib.fmtNum(val)}${v.unit || ''}` });
        }
      }
    }
    // 分组按类型顺序，每组限流
    const order = { kb: 0, alarm: 1, device: 2, variable: 3 };
    out.sort((a, b) => order[a.type] - order[b.type]);
    const counts = {};
    return out.filter(r => { counts[r.type] = (counts[r.type] || 0) + 1; return counts[r.type] <= limit; });
  },

  /* 快捷指令（本地计算，零外网依赖）。kind: todayAlarms|todayOutput|activeAlarms|aiSearch
   * 返回 { title, summary, items:[{label,value,sub}], action: {label, tab, id} | null }
   * now 可注入以便测试；"今日"按本地时区自然日（当天 00:00 起）。 */
  agentQuick(kind, data, now = Date.now()) {
    const d = new Date(now);
    const dayStart = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
    const alarms = data.alarms || [];
    const today = alarms.filter(a => (a.triggeredAt || 0) >= dayStart);
    const active = alarms.filter(a => !a.restoredAt);
    if (kind === 'todayAlarms') {
      const byKind = {};
      today.forEach(a => { const k = Lib.alarmKindText(a.kind); byKind[k] = (byKind[k] || 0) + 1; });
      const todayActive = today.filter(a => !a.restoredAt).length;
      return { title: '今日报警',
        summary: today.length ? `今日共 ${today.length} 条，当前 ${todayActive} 条进行中` : '今日还没有报警，设备运行平稳',
        items: Object.keys(byKind).sort((a, b) => byKind[b] - byKind[a])
          .slice(0, 5).map(k => ({ label: k, value: String(byKind[k]), sub: '条' })),
        action: { label: '查看报警记录', tab: 'alarms', id: '' } };
    }
    if (kind === 'todayOutput') {
      const dev = (data.devices || []).find(x => x.id === data.currentDeviceId)
        || (data.devices || [])[0] || null;
      if (!dev) return { title: '今日产量', summary: '还没有设备，请先在「设备」页添加',
        items: [], action: { label: '去添加设备', tab: 'devices', id: '' } };
      const snap = (data.snapshot || {})[dev.id];
      const vars = (dev.variables || []).filter(v => /产量|计数|总数|累计|output|count|total/i.test(v.name));
      const items = vars.slice(0, 5).map(v => {
        const val = snap && snap.values ? snap.values[v.name] : undefined;
        return { label: v.name, value: val === undefined || val === null ? '--' : Lib.fmtNum(val), sub: v.unit || '' };
      });
      return { title: '今日产量',
        summary: items.length ? `${dev.name} · 相关计数变量（实时值）` : `${dev.name} · 未找到产量/计数类变量`,
        items, action: { label: '查看实时数据', tab: 'data', id: dev.id } };
    }
    if (kind === 'activeAlarms') {
      const globalUntil = Number((data.alarmGlobal || {}).muteUntil || 0);
      const muted = active.filter(a => Lib.alarmMuted(a, now, globalUntil)).length;
      const acked = active.filter(a => a.ackAt).length;
      const globalOn = globalUntil === -1 || globalUntil > now;
      return { title: '当前报警状态',
        summary: active.length ? `${active.length} 条进行中 · ${acked} 条已确认 · ${muted} 条静音中${globalOn ? ' · 全局静音' : ''}`
          : '当前没有进行中的报警，一切正常',
        items: active.slice(0, 5).map(a => ({ label: a.name, value: Lib.alarmKindText(a.kind),
          sub: a.deviceName || '' })),
        action: { label: '去处理', tab: 'agent', id: '' } };
    }
    if (kind === 'aiSearch') {
      // 切片六：AI 对话兜底入口。是否可用由桥接 llm 状态决定，前端不编造能力。
      return { title: '问 AI 找方案',
        summary: '本地搜索没有答案时，可把现象交给 AI 分析（需桥接电脑联网并启用 AI 兜底）',
        items: [], action: { label: '打开 AI 助手', tab: 'ai', id: '' } };
    }
    return null;
  },

  /* ---------- 在线状态细分（v1.1-④） ---------- */
  /* 输入手机侧可观测的全部事实，输出状态卡展示（label + 圆点色）。
   * 细分目标：区分 PLC 异常 / 桥接未响应 / 网络不通 / 口令错误，远程时判断是否需要到场。
   * s: { ws, authDenied, unreachable, browserOffline, plcError }
   *   ws: idle | connecting | online | offline | error
   *   authDenied: auth-check 返回 401（口令问题）
   *   unreachable: auth-check fetch 失败（电脑侧不可达）
   *   browserOffline: navigator.onLine === false（手机无网）
   *   plcError: 当前设备存在桥接广播的读取错误（WS 在线但 PLC 读不到） */
  statusView(s) {
    if (s.ws === 'online') {
      return s.plcError ? { label: 'PLC 异常', cls: 'warn' } : { label: '在线', cls: 'online' };
    }
    if (s.ws === 'connecting') return { label: '重连中', cls: 'connecting' };
    if (s.ws === 'error') return { label: '连接失败', cls: 'error' };
    if (s.authDenied) return { label: '口令错误', cls: 'error' };
    if (s.unreachable) {
      return s.browserOffline ? { label: '网络不通', cls: 'error' } : { label: '桥接未响应', cls: 'error' };
    }
    return { label: '未连接', cls: 'offline' };
  },

  /* ---------- 备份提醒（v1.1-③） ---------- */
  /* 距上次导出超过 days 天（或从未导出）且有设备数据时提醒。
   * 无设备 = 无可备份内容，不提醒。lastExportTs 为 0/undefined 视为从未导出。 */
  backupDue(lastExportTs, now, hasData, days = 30) {
    if (!hasData) return false;
    if (!lastExportTs) return true;
    return (now - lastExportTs) > days * 86400000;
  },
};

if (typeof module !== 'undefined' && module.exports) module.exports = Lib;
if (typeof window !== 'undefined') window.Lib = Lib;
