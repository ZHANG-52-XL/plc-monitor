/* plc功能监控 — 主逻辑
 * 架构：PWA(本文件) ⇄ WebSocket ⇄ bridge.py ⇄ S7-1200
 * 本地持久化：IndexedDB（设备配置 / 报警历史 / 最后快照 / 设置）
 */
'use strict';

/* ================= IndexedDB 封装 ================= */
const DB_NAME = 'plc-monitor', DB_VER = 1;
const STORES = { devices: 'devices', alarms: 'alarms', kv: 'kv' };
let _db = null;

function idbOpen() {
  if (_db) return Promise.resolve(_db);
  return new Promise((res, rej) => {
    const req = indexedDB.open(DB_NAME, DB_VER);
    req.onupgradeneeded = e => {
      const db = e.target.result;
      if (!db.objectStoreNames.contains('devices')) db.createObjectStore('devices', { keyPath: 'id' });
      if (!db.objectStoreNames.contains('alarms')) db.createObjectStore('alarms', { keyPath: 'id' });
      if (!db.objectStoreNames.contains('kv')) db.createObjectStore('kv');
    };
    req.onsuccess = () => { _db = req.result; res(_db); };
    req.onerror = () => rej(req.error);
  });
}
async function idbTx(store, mode, fn) {
  const db = await idbOpen();
  return new Promise((res, rej) => {
    const tx = db.transaction(store, mode);
    const os = tx.objectStore(store);
    const out = fn(os);
    tx.oncomplete = () => {
      /* fn 返回 IDBRequest 时取其 result；否则原样返回 */
      res(out && typeof out === 'object' && 'result' in out ? out.result : out);
    };
    tx.onerror = () => rej(tx.error);
  });
}
const dbAll = s => idbTx(s, 'readonly', os => os.getAll());
const dbPut = (s, v) => idbTx(s, 'readwrite', os => os.put(v));
const dbDel = (s, k) => idbTx(s, 'readwrite', os => os.delete(k));
const dbClear = s => idbTx(s, 'readwrite', os => os.clear());
const dbGetKv = k => idbTx('kv', 'readonly', os => os.get(k));
const dbSetKv = (k, v) => idbTx('kv', 'readwrite', os => os.put(v, k));

/* ================= 全局状态 ================= */
const state = {
  devices: [],
  currentDeviceId: null,
  refreshSec: 2,
  bridgeBase: '',            // 自定义桥接地址（空 = 同源）
  bridgeToken: '',           // 桥接访问口令（桥接侧 --password / password.txt）
  connected: false,
  wsStatus: 'idle',          // idle | connecting | online | offline | error
  wsError: '',               // 口令类错误文案（auth-check 鉴别）
  authDenied: false,         // auth-check 401 → 口令错误
  netState: 'unknown',       // unknown | reachable | unreachable（auth-check 探测电脑侧可达性）
  deviceError: {},           // deviceId -> PLC 读取失败原因（WS 在线但 PLC 读不到 → PLC 异常）
  snapshot: {},              // devId -> { ts, values:{name:v} }
  activeAlarms: {},          // alarmKey(rec) -> alarm record（设备:变量:类别，bool/high/low/stall）
  alarms: [],
  trends: {},                // devId -> { varName: [{t,v}] }
  lastDataTs: 0,
  kbEditable: false,         // 桥接是否配置了编辑口令（未配置 = 对策库只读）
  kbItems: [],               // 对策条目（桥接为权威源，WS 广播同步）
  kbToken: '',               // 编辑令牌（解锁后 2 小时有效，sessionStorage）
  kbTokenExp: 0,             // 令牌过期时间戳（毫秒）
  alarmGlobal: { muteAt: 0, muteUntil: 0 },  // 全局静音（桥接权威，WS 同步）
  pendingAlarmPatches: {},   // 先收到状态补丁、后收到报警记录时的暂存（id -> patch）
  tts: null,                 // 语音播报配置/状态/最近记录（桥接权威，WS 同步）
  agentQuery: '',            // 智能体本地搜索关键词（切片五）
  agentQuick: '',            // 当前展开的快捷指令 kind（切片五）
  aiTrace: [],               // AI 思考轨迹（切片七：当前提问的分步真实执行，新提问时清空）
  llm: null,                 // AI 兜底状态（桥接权威：enabled/configured）
  aiBusy: false,             // AI 提问进行中
  aiHistory: [],             // 当前会话问答记录 [{q,a,notice,at,error}]
  aiAlarmId: '',             // 当前追问绑定的报警 id（空 = 普通提问，走 WorkBuddy）
  agentDify: null,           // Dify 报警智能体状态（桥接权威：enabled）
};
const TREND_MAX = 900;       // 30 分钟 @2s
const ALARM_MAX = 2000;
let ws = null, wsTimer = null, renderTimer = null;
let editingDeviceId = null;

const $ = id => document.getElementById(id);
const esc = Lib.esc;
const uid = Lib.uid;
const fmtTs = Lib.fmtTs;
const fmtHM = Lib.fmtHM;
const fmtDay = Lib.fmtDay;
const fmtNum = Lib.fmtNum;
const addrText = Lib.addrText;
const durText = Lib.durText;
const curDevice = () => state.devices.find(d => d.id === state.currentDeviceId) || null;
function toast(msg, ms = 2200) {
  const t = $('toast');
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(t._tm);
  t._tm = setTimeout(() => { t.hidden = true; }, ms);
}

/* ================= 初始化 ================= */
async function boot() {
  state.devices = await dbAll('devices');
  state.alarms = (await dbAll('alarms')).sort((a, b) => b.triggeredAt - a.triggeredAt);
  state.currentDeviceId = (await dbGetKv('currentDeviceId')) || (state.devices[0] ? state.devices[0].id : null);
  const set = (await dbGetKv('settings')) || {};
  if (set.refreshSec) state.refreshSec = set.refreshSec;
  if (set.bridgeBase) state.bridgeBase = set.bridgeBase;
  if (set.bridgeToken) state.bridgeToken = set.bridgeToken;
  const snaps = (await dbGetKv('lastSnapshot')) || {};
  state.snapshot = snaps;
  const gm = await dbGetKv('alarmGlobal');
  if (gm) state.alarmGlobal = { muteAt: Number(gm.muteAt || 0), muteUntil: Number(gm.muteUntil || 0) };

  // 恢复报警活动状态（按 设备:变量 维度，与桥接同步/实时判定共用同一键）
  state.alarms.forEach(a => { if (!a.restoredAt) state.activeAlarms[Lib.alarmKey(a)] = a; });
  // 本机残留的「设备已不存在」活跃报警（典型：旧模拟设备）启动即收口，避免离线打开也一直挂红
  await closeOrphanAlarms(new Set(state.devices.map(d => d.id)));

  $('bridge-url-input').value = state.bridgeBase;
  $('bridge-token-input').value = state.bridgeToken;
  setSegmented('interval-seg', String(state.refreshSec));

  bindEvents();
  switchTab('overview');
  renderAll();
  kbLoadToken();
  renderKB();
  fetchKB();
  fetchTTS();
  fetchLLM();
  // 静音倒计时/到期自动恢复视觉状态（30 秒粒度，无需重连）
  setInterval(() => renderAgentAlarms(), 30000);
  connectWS();

  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
}

/* ================= WebSocket 与桥接 ================= */
function saveSettings() {
  return dbSetKv('settings', { refreshSec: state.refreshSec, bridgeBase: state.bridgeBase, bridgeToken: state.bridgeToken });
}
function wsUrl() {
  const base = Lib.normalizeBridgeBase(state.bridgeBase, location.protocol === 'https:');
  let url;
  if (base) url = base;
  else {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    url = `${proto}://${location.host}/ws`;
  }
  return Lib.wsTokenUrl(url, state.bridgeToken);
}
function authCheckUrl() {
  return Lib.authUrlFromBase(state.bridgeBase, location.origin);
}
function kbApiUrl(path) {
  // 对策库 HTTP 接口：默认同源；自定义桥接地址时走 Lib.kbBase 归一（ws://→http://）
  const base = state.bridgeBase ? Lib.kbHttpBase(state.bridgeBase) : location.origin;
  return `${base}${path}${state.bridgeToken ? `?token=${encodeURIComponent(state.bridgeToken)}` : ''}`;
}
function connectWS() {
  clearTimeout(wsTimer);
  if (ws) { try { ws.onclose = null; ws.close(); } catch (e) {} ws = null; }
  state.wsStatus = 'connecting';
  state.wsError = '';
  state.authDenied = false;
  state.netState = 'unknown';
  renderStatus();
  try { ws = new WebSocket(wsUrl()); } catch (e) {
    state.wsStatus = 'error'; state.wsError = String(e.message || e); renderStatus();
    scheduleReconnect(); return;
  }
  ws.onopen = () => {
    state.wsStatus = 'online';
    state.connected = true;
    renderStatus();
    sendConfig();
    syncLocalDevices();   // 提交本地离线期间新增的设备（桥接墓碑过滤已删项）
  };
  ws.onmessage = ev => {
    let msg; try { msg = JSON.parse(ev.data); } catch (e) { return; }
    if (msg.type === 'data') onData(msg);
    else if (msg.type === 'alarms') (msg.records || []).forEach(mergeAlarmRecord);
    else if (msg.type === 'alarm') mergeAlarmRecord(msg.record);
    else if (msg.type === 'alarm-state') mergeAlarmState(msg);
    else if (msg.type === 'alarm-advice') mergeAlarmAdvice(msg);
    else if (msg.type === 'devices') mergeDevices(msg.devices || [], msg.deleted || []);
    else if (msg.type === 'kb') { state.kbItems = msg.items || []; renderKB(); }
    else if (msg.type === 'tts') applyTTS({ config: msg.config, status: msg.status, history: msg.history });
    else if (msg.type === 'error') {
      const dev = curDevice();
      const id = msg.deviceId || (dev ? dev.id : null);
      if (id) { state.deviceError[id] = msg.message || 'PLC 读取错误'; renderStatus(); }
    }
  };
  ws.onclose = () => {
    state.wsStatus = 'offline';
    state.connected = false;
    renderStatus();
    scheduleReconnect();
    checkAuthReason();
  };
  ws.onerror = () => { /* onclose 会跟随 */ };
}
/* 断线原因鉴别：用 auth-check 的结果区分「口令错误 / 桥接未响应 / 网络不通」 */
async function checkAuthReason() {
  try {
    const q = state.bridgeToken ? `?token=${encodeURIComponent(state.bridgeToken)}` : '';
    const r = await fetch(authCheckUrl() + q, { cache: 'no-store' });
    state.netState = 'reachable';
    if (r.status === 401) {
      state.authDenied = true;
      state.wsError = state.bridgeToken
        ? '桥接访问口令不正确，请在「设置 → 桥接访问口令」中核对'
        : '桥接服务已启用口令保护，请在「设置 → 桥接访问口令」中填写';
    } else {
      state.authDenied = false;
      state.wsError = '';
    }
  } catch (e) {
    state.netState = 'unreachable';   // fetch 失败：电脑侧不可达（配合浏览器联网状态细分）
    state.authDenied = false;
    state.wsError = '';
  }
  renderStatus();
}
function scheduleReconnect() {
  clearTimeout(wsTimer);
  wsTimer = setTimeout(connectWS, 5000);
}
function sendConfig() {
  const dev = curDevice();
  if (!ws || ws.readyState !== 1) return;
  ws.send(JSON.stringify({
    type: 'config',
    interval: state.refreshSec,
    device: dev ? { id: dev.id, name: dev.name, kind: dev.kind || 'plc', ip: dev.ip, rack: dev.rack, slot: dev.slot, port: dev.port, pollInterval: dev.pollInterval || state.refreshSec, variables: dev.variables } : null,
  }));
}
/* 设备已不存在的「进行中」报警不可能再收到恢复事件（多为旧模拟数据/已删设备残留）：
   本地收口为已恢复——保留历史，但不再计入活跃报警与智能体卡片。 */
async function closeOrphanAlarms(knownIds, reason) {
  const nowTs = Date.now();
  let changed = 0;
  for (const a of state.alarms) {
    if (a.restoredAt) continue;
    if (a.deviceId && knownIds.has(a.deviceId)) continue;   // 设备仍在 → 归桥接判定
    a.restoredAt = nowTs;
    a.restoredReason = reason || 'device-removed';
    delete state.activeAlarms[Lib.alarmKey(a)];
    await dbPut('alarms', a);
    changed++;
  }
  if (changed) scheduleRender();
  return changed;
}

/* ---------- 跨端配置同步（桥接权威 + 软删除墓碑） ----------
 * 桥接广播 = 权威列表 + 删除墓碑。合并规则：
 * 1) 墓碑内的设备 → 本地删除（其他端删的会传播过来）；
 * 2) 桥接列表内的 → 权威覆盖本地同 id；
 * 3) 本地独有（本端离线期间新增、桥接还不知道）→ 保留并回传桥接，
 *    桥接纳入后下一轮广播收敛（不会循环）。
 * 广播由「用户动作」触发（本端新增/修改/删除），不会形成消息风暴。 */
async function mergeDevices(list, deletedIds) {
  const incoming = (list || []).filter(d => d && d.id).map(d => ({ ...d, variables: d.variables || [] }));
  const tombs = new Set(deletedIds || []);
  const removed = state.devices.filter(d => tombs.has(d.id));   // 其他端删除 → 本地同步移除
  const byId = new Map(incoming.map(d => [d.id, d]));
  const localOnly = [];
  for (const d of state.devices) {
    if (tombs.has(d.id) || byId.has(d.id)) continue;
    localOnly.push(d);   // 本端离线新增，桥接还没有
  }
  const merged = [...incoming, ...localOnly];
  const ids = new Set(merged.map(d => d.id));
  state.devices = merged;
  await dbClear('devices');
  for (const d of merged) await dbPut('devices', d);
  await closeOrphanAlarms(ids, 'device-removed');
  if (state.currentDeviceId && !ids.has(state.currentDeviceId)) {
    // 当前设备在其他端被删除 → 取消选择
    state.currentDeviceId = null;
    await dbSetKv('currentDeviceId', null);
    state.snapshot = {}; state.trends = {}; state.deviceError = {};
  } else if (!state.currentDeviceId && merged.length) {
    // 本地尚未选择设备（如电脑端首次收到同步）→ 自动选中第一台
    state.currentDeviceId = merged[0].id;
    await dbSetKv('currentDeviceId', state.currentDeviceId);
    sendConfig();
  }
  renderAll();
  if (removed.length) toast(`已同步：${removed.length} 台设备在其他端被删除`);
  if (localOnly.length) syncLocalDevices();   // 把离线新增提交给桥接
}
function syncLocalDevices() {
  if (!ws || ws.readyState !== 1 || !state.devices.length) return;
  ws.send(JSON.stringify({
    type: 'sync-devices',
    devices: state.devices.map(d => ({ id: d.id, name: d.name, kind: d.kind || 'plc', ip: d.ip, rack: d.rack, slot: d.slot, port: d.port, pollInterval: d.pollInterval || state.refreshSec, variables: d.variables })),
  }));
}
/* 向桥接注册/更新一台指定设备（保存后立即让其他端看到，不必等它被选中） */
function sendDeviceConfig(dev) {
  if (!ws || ws.readyState !== 1 || !dev) return;
  ws.send(JSON.stringify({
    type: 'config',
    interval: dev.pollInterval || state.refreshSec,
    device: { id: dev.id, name: dev.name, kind: dev.kind || 'plc', ip: dev.ip, rack: dev.rack, slot: dev.slot, port: dev.port, pollInterval: dev.pollInterval || state.refreshSec, variables: dev.variables },
  }));
}
function onData(msg) {
  const dev = curDevice();
  if (!dev || !msg.deviceId || msg.deviceId !== dev.id) return;
  state.lastDataTs = msg.ts || Date.now();
  state.snapshot[dev.id] = { ts: state.lastDataTs, values: msg.values };
  delete state.deviceError[dev.id];   // 数据恢复到达 → 清除 PLC 异常态

  // 趋势缓冲
  const tr = (state.trends[dev.id] = state.trends[dev.id] || {});
  for (const v of dev.variables) {
    if (!(v.name in msg.values)) continue;
    const arr = (tr[v.name] = tr[v.name] || []);
    arr.push({ t: state.lastDataTs, v: msg.values[v.name] });
    if (arr.length > TREND_MAX) arr.splice(0, arr.length - TREND_MAX);
  }
  dbSetKv('lastSnapshot', state.snapshot);
  scheduleRender();
}

/* ================= 报警合并（数据源：桥接服务 7×24 判定） ================= */
/* 状态补丁可能先于报警记录到达（如刚连上时跨端操作广播先到）：先按 id 暂存，记录到达时再合并。 */
function applyPendingPatch(rec) {
  let out = rec;
  const p = state.pendingAlarmPatches[rec.id];
  if (p) {
    out = Lib.applyAlarmPatch(out, p);
    delete state.pendingAlarmPatches[rec.id];
  }
  return out;
}
function mergeAlarmState(msg) {
  const g = msg.global || {};
  state.alarmGlobal = { muteAt: Number(g.muteAt || 0), muteUntil: Number(g.muteUntil || 0) };
  dbSetKv('alarmGlobal', state.alarmGlobal);
  for (const p of (msg.patches || [])) {
    const idx = state.alarms.findIndex(a => a.id === p.id);
    if (idx < 0) {
      const old = state.pendingAlarmPatches[p.id];
      if (!old || (p.opAt || 0) >= (old.opAt || 0)) state.pendingAlarmPatches[p.id] = p;
      continue;
    }
    const next = Lib.applyAlarmPatch(state.alarms[idx], p);
    if (next !== state.alarms[idx]) {
      state.alarms[idx] = next;
      if (!next.restoredAt) state.activeAlarms[Lib.alarmKey(next)] = next;
      dbPut('alarms', next);
    }
  }
  scheduleRender();   // 全局静音倒计时/解除也要刷新
}
function mergeAlarmRecord(rec) {
  if (!rec || !rec.deviceId || !rec.name || !rec.triggeredAt) return;
  // 去重键：设备 + 变量 + 触发时间（2 秒桶，兼容桥接与本地时钟的微小偏差）
  const bucket = Math.round(rec.triggeredAt / 2000);
  let found = null;
  for (const a of state.alarms) {
    if (a.deviceId === rec.deviceId && a.name === rec.name && (a.kind || 'bool') === (rec.kind || 'bool')
        && Math.round((a.triggeredAt || 0) / 2000) === bucket) { found = a; break; }
  }
  if (found) {
    // 报警历史快照也可能带确认/静音字段（跨端操作后重连）——较新者胜
    let next = found;
    if (rec.opAt) {
      next = Lib.applyAlarmPatch(next, { id: rec.id, opAt: rec.opAt, ackAt: rec.ackAt,
                                         ackBy: rec.ackBy, mutedAt: rec.mutedAt, mutedUntil: rec.mutedUntil });
    }
    next = applyPendingPatch(next);
    if (next !== found) { found = next; dbPut('alarms', found); }
    // 桥接记录优先：补全恢复时间
    if (rec.restoredAt && !found.restoredAt) {
      found.restoredAt = rec.restoredAt;
      delete state.activeAlarms[Lib.alarmKey(found)];
      dbPut('alarms', found);
      scheduleRender();
      return;
    }
    // #13 重触发合并：桥接会复用原记录把它重新激活（restoredAt 清空、repeatCount 递增）。
    // 本地不跟着复活的话，卡片会永远停在「已恢复」，值班就漏掉了这次重复报警。
    if (!rec.restoredAt && found.restoredAt) {
      found.restoredAt = null;
      delete found.restoredReason;
      found.repeatCount = rec.repeatCount || found.repeatCount;
      found.lastTriggeredAt = rec.lastTriggeredAt || found.lastTriggeredAt;
      found.mergedAt = rec.mergedAt;
      if (rec.value !== undefined) found.value = rec.value;
      state.activeAlarms[Lib.alarmKey(found)] = found;
      dbPut('alarms', found);
      scheduleRender();
    }
    // 抑制状态由桥接判定（根因恢复会清掉 suppressed）：同一记录上就地同步，
    // 避免前端一直显示「已抑制 · 根因 X」而实际早已释放。
    const SYNC_FLAGS = ['suppressed', 'suppressedBy', 'rootAlarmId', 'promotedAt', 'rootCause'];
    let changed = false;
    for (const k of SYNC_FLAGS) {
      if (rec[k] !== found[k]) {
        if (rec[k] === undefined) delete found[k]; else found[k] = rec[k];
        changed = true;
      }
    }
    if (changed) { dbPut('alarms', found); scheduleRender(); }
    return;
  }
  const next = applyPendingPatch(rec);
  state.alarms.unshift(next);
  dbPut('alarms', next);
  if (!next.restoredAt) state.activeAlarms[Lib.alarmKey(next)] = next;
  trimAlarms();
  scheduleRender();
}

/* 智能体方案回推：WS alarm-advice（首轮/持续跟进轮）只带 id + 方案，按 id 合并到报警记录。
   桥接为权威源；本地 IndexedDB 同步更新，刷新后方案仍在。 */
function mergeAlarmAdvice(msg) {
  const id = msg && msg.id;
  if (!id || !msg.advice) return;
  const rec = state.alarms.find(a => a.id === id) || Object.values(state.activeAlarms).find(a => a.id === id);
  if (!rec) return;   // 尚未收到报警记录：忽略，桥接重连时会推完整历史
  rec.advice = msg.advice;
  if (msg.conversationId) rec.conversationId = msg.conversationId;
  if (msg.source) rec.adviceSource = msg.source;
  if (msg.round) rec.adviceRound = msg.round;
  if (!Array.isArray(rec.adviceHistory)) rec.adviceHistory = [];
  if (!rec.adviceHistory.some(h => h.round === msg.round)) {
    rec.adviceHistory.push({ round: msg.round || 1, advice: msg.advice, at: msg.at || Date.now() });
    rec.adviceHistory.sort((x, y) => (x.round || 0) - (y.round || 0));
  }
  dbPut('alarms', rec);
  scheduleRender();
}

/* ---------- 确认/静音操作（桥接为权威源，成功后广播回推所有端） ---------- */
async function alarmApi(path, body) {
  const r = await fetch(kbApiUrl(path), {   // 复用桥接 HTTP 基址与访问口令
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok || !d.ok) throw new Error(d.error || '操作失败，请检查桥接连接');
  return d;
}
async function ackAlarms(ids, ack = true) {
  if (!ids.length) return;
  try {
    const d = await alarmApi('/api/alarms/ack', { ids, ack, by: '值班' });
    mergeAlarmState({ global: state.alarmGlobal, patches: d.patches || [] });
    if (ack && !d.count) {
      // 桥接侧找不到该 id：记录多半来自已删设备/旧模拟数据，桥接永远不会再判它。
      // 逐条本地收口（保留历史，不再显示「报警中」），避免用户反复点确认却毫无变化。
      const known = new Set(state.devices.map(x => x.id));
      const orphans = state.alarms.filter(a => ids.includes(a.id) && !a.restoredAt
        && (!a.deviceId || !known.has(a.deviceId)));
      if (orphans.length) {
        const nowTs = Date.now();
        for (const a of orphans) {
          a.restoredAt = nowTs;
          a.restoredReason = 'device-removed';
          delete state.activeAlarms[Lib.alarmKey(a)];
          await dbPut('alarms', a);
        }
        renderAlarms(); renderOverview(); renderAgentAlarms();
        toast(`桥接侧无此记录（设备已删除），已本地收口 ${orphans.length} 条`);
        return;
      }
      toast('桥接侧无此报警记录，无法确认');
      return;
    }
    toast(ack ? `已确认 ${d.count} 条报警` : `已撤销 ${d.count} 条确认`);
  } catch (e) { toast(e.message || '确认失败'); }
}
async function muteAlarms(ids, minutes) {
  if (!ids.length) return;
  const n = Lib.normalizeMuteMinutes(minutes);
  if (n === null) { toast('静音时长无效'); return; }
  try {
    const d = await alarmApi('/api/alarms/mute', { ids, minutes: n });
    mergeAlarmState({ global: state.alarmGlobal, patches: d.patches || [] });
    toast(n === 0 ? `已取消 ${d.count} 条静音` : `已静音 ${d.count} 条报警`);
  } catch (e) { toast(e.message || '静音失败'); }
}
async function muteGlobal(minutes) {
  const n = Lib.normalizeMuteMinutes(minutes);
  if (n === null) { toast('静音时长无效'); return; }
  try {
    const d = await alarmApi('/api/alarms/mute', { scope: 'global', minutes: n });
    mergeAlarmState({ global: d.global, patches: d.patches || [] });
    toast(n === 0 ? '已解除全局静音' : (n === -1 ? '全局静音已开启（直到手动解除）' : `全局静音 ${n} 分钟`));
  } catch (e) { toast(e.message || '全局静音失败'); }
}

async function trimAlarms() {
  if (state.alarms.length > ALARM_MAX) {
    const over = state.alarms.splice(ALARM_MAX);
    for (const a of over) await dbDel('alarms', a.id);
  }
}

/* ================= 渲染调度 ================= */
function scheduleRender() {
  if (renderTimer) return;
  renderTimer = setTimeout(() => { renderTimer = null; renderAll(); }, 250);
}
function renderAll() {
  renderStatus();
  renderOverview();
  renderData();
  renderAlarms();
  renderAgentSearch();
  renderAgentQuick();
  renderAgentAlarms();
  renderSettingsMeta();
  renderDeviceList();
  renderSheetList();
  // 孪生页激活时随新数据刷新状态色（Twin.show 内部去重，不重复初始化）
  if (document.getElementById('view-twin') && document.getElementById('view-twin').classList.contains('active')) {
    renderTwin();
  }
}

/* ---------- 状态 ---------- */
function renderStatus() {
  const dot = $('status-dot'), txt = $('status-text'), meta = $('status-meta'), sub = $('status-sub'), btn = $('btn-reconnect');
  const dev = curDevice();
  const snap = dev ? state.snapshot[dev.id] : null;
  const stale = snap && (Date.now() - snap.ts > 15000);
  const plcErr = dev ? state.deviceError[dev.id] : null;
  const v = Lib.statusView({
    ws: state.wsStatus,
    authDenied: state.authDenied,
    unreachable: state.netState === 'unreachable',
    browserOffline: navigator.onLine === false,
    plcError: !!plcErr,
  });
  dot.className = `status-dot ${v.cls}`;
  txt.textContent = v.label;
  // 状态卡左侧语义条随状态变色（B+C 混合设计语言）
  const card = $('status-card');
  if (card) card.classList.forEach(c => { if (c.startsWith('state-')) card.classList.remove(c); });
  if (card) card.classList.add('state-' + v.cls);
  btn.hidden = state.wsStatus === 'online' || state.wsStatus === 'connecting';
  meta.textContent = snap ? `最后更新 ${fmtTs(snap.ts)}` : '';
  if (plcErr) {
    sub.innerHTML = `<b>${esc(dev.name)}</b> ${esc(plcErr)}——请检查 PLC 电源/网线，或是否需要到场处理`;
  } else if (state.wsError) {
    sub.innerHTML = `<b>${esc(dev ? dev.name : '设备')}</b> 通信异常：${esc(state.wsError)}`;
  } else if (!dev) {
    sub.textContent = '请先在「设置 → 设备管理」添加并选择设备';
  } else if (snap && stale) {
    sub.innerHTML = `<b>${esc(dev.name)}</b> · IP ${esc(dev.ip)} · 显示离线快照，正在等待新数据…`;
  } else if (snap) {
    sub.innerHTML = `<b>${esc(dev.name)}</b> · IP ${esc(dev.ip)} · 机架 ${dev.rack} 插槽 ${dev.slot}`;
  } else {
    sub.innerHTML = `<b>${esc(dev.name)}</b> · IP ${esc(dev.ip)} · 等待首次数据…`;
  }
}

/* ---------- 总览 ---------- */
function renderOverview() {
  const dev = curDevice();
  $('quick-device-name').textContent = dev ? dev.name : '未选择设备';
  $('data-device-name').textContent = dev ? dev.name : '未选择设备';

  const grid = $('key-cards');
  const snap = dev ? state.snapshot[dev.id] : null;
  if (!dev) { grid.innerHTML = '<div class="empty-hint">请先添加设备</div>'; }
  else {
    const keys = dev.variables.filter(v => v.isKey);
    if (!keys.length) {
      grid.innerHTML = '<div class="empty-hint">在「实时数据」页点击变量右侧 ★，可将其设为关键指标显示在这里。</div>';
    } else {
      grid.innerHTML = keys.map(v => {
        const val = snap && snap.values[v.name];
        const alarmOn = v.isAlarm && !!val;
        const shown = (val === undefined || val === null) ? '--' : fmtNum(val);
        return `<div class="key-card${alarmOn ? ' alarm-on' : ''}">
          <div class="k-name"><span>${esc(v.name)}</span>${v.isKey ? '<span class="k-star">★</span>' : ''}</div>
          <div class="k-value">${esc(shown)}${v.unit ? `<span class="k-unit">${esc(v.unit)}</span>` : ''}</div>
        </div>`;
      }).join('');
    }
  }

  const activeCnt = state.alarms.filter(a => !a.restoredAt && (!dev || a.deviceId === dev.id)).length;
  const histCnt = state.alarms.filter(a => a.restoredAt && (!dev || a.deviceId === dev.id)).length;
  $('alarm-active-count').textContent = `${activeCnt} 条进行中`;
  $('alarm-history-count').textContent = `${histCnt} 条已恢复`;
  const badge = $('alarm-tab-badge');
  badge.hidden = activeCnt === 0;
  badge.textContent = activeCnt;
}

/* ---------- 实时数据 ---------- */
function renderData() {
  const dev = curDevice();
  const list = $('var-list');
  const snap = dev ? state.snapshot[dev.id] : null;
  $('btn-add-var').style.display = dev ? 'block' : 'none';
  if (!dev) {
    list.innerHTML = '';
    $('var-empty').hidden = false;
    $('var-empty').textContent = '请先在「设置 → 设备管理」添加设备。';
    $('btn-add-var').style.display = 'none';
    return;
  }
  $('var-empty').hidden = dev.variables.length > 0;
  if (!dev.variables.length) $('var-empty').textContent = '当前设备还没有配置变量。请到「设置 → 设备管理」添加变量。';

  list.innerHTML = dev.variables.map(v => {
    const has = snap && (v.name in snap.values);
    const val = has ? snap.values[v.name] : undefined;
    const alarmOn = v.isAlarm && !!val;
    const stale = !has || (Date.now() - snap.ts > 15000);
    const shown = (val === undefined || val === null) ? '--' : fmtNum(val);
    return `<li class="var-row" data-var="${esc(v.name)}">
      ${v.isAlarm ? `<span class="var-alarm-dot" style="visibility:${alarmOn ? 'visible' : 'hidden'}"></span>` : '<span style="width:7px;flex:none"></span>'}
      <div class="var-info">
        <div class="var-name">${esc(v.name)}</div>
        <div class="var-addr">${addrText(v)} · ${esc(v.type)}</div>
      </div>
      <div class="var-value${alarmOn ? ' alarm-on' : ''}${stale ? ' stale' : ''}">${esc(shown)}${v.unit ? `<span class="v-unit">${esc(v.unit)}</span>` : ''}</div>
      <button class="var-star${v.isKey ? ' on' : ''}" data-star="${esc(v.name)}" title="设为关键指标">${v.isKey ? '★' : '☆'}</button>
    </li>`;
  }).join('');

  const lt = $('last-update-time');
  lt.textContent = snap ? `${fmtHM(snap.ts)}` : '';
}

/* ---------- 趋势图 ---------- */
function openTrend(dev, varName) {
  const v = dev.variables.find(x => x.name === varName);
  if (!v) return;
  const panel = $('trend-panel');
  if (panel.dataset.var === varName && !panel.hidden) { panel.hidden = true; panel.dataset.var = ''; return; }
  panel.dataset.var = varName;
  panel.hidden = false;
  $('trend-name').textContent = varName + (v.unit ? ` (${v.unit})` : '');
  drawTrend(dev.id, varName);
  panel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}
function drawTrend(devId, varName) {
  const cv = $('trend-canvas');
  const arr = (state.trends[devId] || {})[varName] || [];
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth, h = 150;
  cv.width = w * dpr; cv.height = h * dpr;
  const ctx = cv.getContext('2d');
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, w, h);
  if (arr.length < 2) {
    ctx.fillStyle = '#AEAEB2'; ctx.font = '13px sans-serif'; ctx.textAlign = 'center';
    ctx.fillText('正在积累数据…', w / 2, h / 2);
    return;
  }
  const now = Date.now(), span = 30 * 60 * 1000;
  const vals = arr.map(p => p.v).filter(x => typeof x === 'number');
  let min = Math.min(...vals), max = Math.max(...vals);
  if (min === max) { min -= 1; max += 1; }
  const pad = (max - min) * 0.15; min -= pad; max += pad;
  const X = t => (1 - (now - t) / span) * (w - 12) + 6;
  const Y = v => h - 14 - ((v - min) / (max - min)) * (h - 30);
  // 网格
  ctx.strokeStyle = 'rgba(60,60,67,0.1)'; ctx.lineWidth = 0.5;
  for (let i = 1; i <= 3; i++) { const y = 14 + (h - 44) * i / 4; ctx.beginPath(); ctx.moveTo(6, y); ctx.lineTo(w - 6, y); ctx.stroke(); }
  // 填充
  ctx.beginPath();
  arr.forEach((p, i) => { const x = X(p.t), y = Y(p.v); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
  const last = arr[arr.length - 1];
  ctx.lineTo(X(last.t), h - 14); ctx.lineTo(X(arr[0].t), h - 14); ctx.closePath();
  ctx.fillStyle = 'rgba(0, 116, 197, 0.10)'; ctx.fill();
  // 线
  ctx.beginPath();
  arr.forEach((p, i) => { const x = X(p.t), y = Y(p.v); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
  ctx.strokeStyle = '#0074c5'; ctx.lineWidth = 2; ctx.lineJoin = 'round'; ctx.stroke();
  // 最新点
  ctx.beginPath(); ctx.arc(X(last.t), Y(last.v), 3.5, 0, Math.PI * 2);
  ctx.fillStyle = '#0074c5'; ctx.fill();
  $('trend-value').textContent = fmtNum(last.v);
}
window.addEventListener('resize', () => {
  const panel = $('trend-panel');
  if (!panel.hidden && panel.dataset.var && curDevice()) drawTrend(curDevice().id, panel.dataset.var);
});

/* ---------- 报警页 ---------- */
let alarmTab = 'current';
function renderAlarms() {
  const dev = curDevice();
  const scoped = dev ? state.alarms.filter(a => a.deviceId === dev.id) : state.alarms;
  const cur = scoped.filter(a => !a.restoredAt);
  const hist = scoped.filter(a => a.restoredAt);

  const renderOne = a => {
    const gone = a.restoredReason === 'device-removed';
    const dur = a.restoredAt ? durText(a.restoredAt - a.triggeredAt) : '进行中';
    const reps = Number(a.repeatCount || 1);
    const flags = `${a.ackAt ? '<span class="a-flag ack">已确认</span>' : ''}`
      + `${gone ? '<span class="a-flag">设备已移除</span>' : ''}`
      + `${a.suppressed ? `<span class="a-flag sup">已抑制 · 根因 ${esc(a.suppressedBy || '—')}</span>` : ''}`
      + `${reps > 1 ? `<span class="a-flag">反复 ${reps} 次</span>` : ''}`
      + `${!a.restoredAt && Lib.alarmMuted(a, Date.now(), state.alarmGlobal.muteUntil) ? '<span class="a-flag mute">静音中</span>' : ''}`;
    const cls = `alarm-item ${a.restoredAt ? 'done' : 'active'}${a.suppressed ? ' suppressed' : ''}`;
    return `<div class="${cls}">
      <span class="a-dot"></span>
      <div class="a-body">
        <div class="a-name">${esc(a.name)}${a.rootCause && !a.restoredAt ? '<span class="a-root">根因</span>' : ''}</div>
        <div class="a-time">触发 ${fmtTs(a.triggeredAt)}${a.restoredAt ? ` → ${gone ? '设备移除' : '恢复'} ${fmtTs(a.restoredAt)}` : ''}</div>
        <div class="a-device">${esc(a.deviceName || '')}${dur !== '进行中' && !gone ? ' · 持续 ' + dur : ''}${flags}</div>
      </div>
      <span class="a-state ${a.restoredAt ? 'off' : 'on'}">${a.restoredAt ? (gone ? '已归档' : '已恢复') : (a.suppressed ? '已抑制' : '报警中')}</span>
    </div>`;
  };

  /* 进行中：根因在前、连带折叠在其下（#13）。历史保持时间倒序原样展示。 */
  const agg = Lib.aggregateAlarms(cur);
  const supTotal = agg.groups.reduce((n, g) => n + g.items.length, 0);
  const curParts = [];
  for (const g of agg.groups) {
    curParts.push(renderOne(g.root));
    if (g.items.length) {
      curParts.push(`<div class="alarm-sup-note">连带 ${g.items.length} 条已抑制（根因：${esc(g.root.name)}）</div>`);
      curParts.push(...g.items.map(a => renderOne(a)));
    }
  }
  curParts.push(...agg.loose.map(a => renderOne(a)));

  $('alarm-current').innerHTML = cur.length
    ? `<div class="alarm-date-head">进行中${supTotal ? ` · ${supTotal} 条由根因抑制` : ''}</div>` + curParts.join('')
    : '<div class="empty-hint">当前没有报警，一切正常 ✓</div>';

  if (!hist.length) {
    $('alarm-history').innerHTML = '<div class="empty-hint">暂无历史记录</div>';
  } else {
    $('alarm-history').innerHTML = Lib.groupAlarmsByDay(hist).map(g =>
      `<div class="alarm-date-head">${esc(g.day)}</div>` + g.items.map(renderOne).join('')
    ).join('');
  }
  $('clear-history-wrap').hidden = alarmTab !== 'history' || !hist.length;
}

/* ---------- 设置 ---------- */
const BACKUP_REMIND_DAYS = 30;
function renderSettingsMeta() {
  const dc = $('setting-device-count');
  if (dc) dc.textContent = `${state.devices.length} 台设备`;
  let bytes = 0;
  try { bytes = JSON.stringify({ d: state.devices, a: state.alarms, s: state.snapshot, t: state.trends }).length; } catch (e) {}
  const el = $('storage-size');
  if (el) el.textContent = bytes > 1024 ? `${(bytes / 1024).toFixed(1)} KB` : `${bytes} B`;
  const ex = $('export-last');
  if (ex) ex.textContent = localStorage.getItem('lastExportAt') ? `上次导出：${localStorage.getItem('lastExportAt')}` : '尚未导出过';
  // 备份提醒（v1.1-③）：有设备数据且（从未导出或距上次导出超 30 天）时，入口显示角标
  const lastTs = parseInt(localStorage.getItem('lastExportAtTs') || '0', 10);
  const due = Lib.backupDue(lastTs, Date.now(), state.devices.length > 0, BACKUP_REMIND_DAYS);
  const badge = $('backup-badge');
  if (badge) badge.hidden = !due;
  const hint = $('backup-due-hint');
  if (hint) hint.hidden = !due;
  // Dify 配置备份状态（桥接侧只读；启动桥接时会自动备份，此处只做展示与超期提示）
  (async () => {
    const el = $('dify-backup-hint');
    if (!el) return;
    try {
      const r = await fetch(kbApiUrl('/api/dify-backup'), { cache: 'no-store' });
      if (!r.ok) throw new Error('http');
      const d = await r.json();
      if (!d.count) {
        el.textContent = 'Dify 配置备份：尚未备份（下次启动桥接会自动备份）';
        el.hidden = false;
        el.classList.add('due');
        return;
      }
      const days = d.days || 0;
      el.textContent = `Dify 配置备份：${days === 0 ? '今天' : days + ' 天前'} · 共 ${d.count} 份`;
      el.hidden = false;
      el.classList.toggle('due', days > 30);
    } catch (e) { el.hidden = true; }
  })();
}

/* ---------- 设备列表 / 切换 ---------- */
function renderDeviceList() {
  const wrap = $('device-list');
  if (!state.devices.length) { wrap.innerHTML = ''; $('device-empty').style.display = 'block'; return; }
  $('device-empty').style.display = 'none';
  wrap.innerHTML = state.devices.map(d => {
    const snap = state.snapshot[d.id];
    const online = snap && Date.now() - snap.ts < 15000 && state.wsStatus === 'online' && d.id === state.currentDeviceId;
    return `<div class="device-row" data-dev="${d.id}">
      <span class="dev-dot ${d.id === state.currentDeviceId ? 'current' : 'idle'}"></span>
      <div class="dev-body">
        <div class="dev-name">${esc(d.name)}${d.id === state.currentDeviceId ? '<span class="dev-cur-badge">当前</span>' : ''}</div>
        <div class="dev-ip">${esc(d.ip)} · 变量 ${d.variables.length} 个${snap ? ' · 更新 ' + fmtTs(snap.ts) : ''}</div>
      </div>
      ${online ? '<span class="badge badge-green">在线</span>' : ''}
      <button class="dev-edit" data-edit="${d.id}">编辑</button>
    </div>`;
  }).join('');
}
function renderSheetList() {
  const wrap = $('sheet-device-list');
  wrap.innerHTML = state.devices.length ? state.devices.map(d => `
    <button class="sheet-device-item" data-pick="${d.id}" type="button">
      <span class="dev-dot ${d.id === state.currentDeviceId ? 'current' : 'idle'}"></span>
      <div class="dev-body"><div class="dev-name">${esc(d.name)}</div><div class="dev-ip">${esc(d.ip)}</div></div>
      ${d.id === state.currentDeviceId ? '<span class="chev" style="color:#0E8345">✓</span>' : ''}
    </button>`).join('')
    : '<div class="empty-hint">还没有设备，请先到「设置 → 设备管理」添加。</div>';
}
async function switchDevice(id) {
  state.currentDeviceId = id;
  await dbSetKv('currentDeviceId', id);
  sendConfig();
  renderAll();
}

/* ---------- 设备编辑器 ---------- */
const TYPES = ['Bool', 'Int', 'Real', 'DInt', 'Word', 'String'];
function varRowHTML(v = {}) {
  const kbOpts = state.kbItems.map(k =>
    `<option value="${esc(k.id)}"${k.id === (v.kbId || '') ? ' selected' : ''}>${esc(k.title)}</option>`).join('');
  return `<div class="var-editor-item" data-vid="${v._tid || uid()}">
    <div class="ve-row">
      <input class="ve-name" placeholder="变量名" value="${esc(v.name || '')}">
      <select class="ve-type">${TYPES.map(t => `<option${t === (v.type || 'Real') ? ' selected' : ''}>${t}</option>`).join('')}</select>
    </div>
    <div class="ve-row">
      <input class="ve-db" type="number" placeholder="DB号" value="${v.db ?? 1}">
      <input class="ve-off" type="number" placeholder="字节偏移" value="${v.offset ?? 0}">
      <input class="ve-bit" type="number" placeholder="位(Bool)" value="${v.bit ?? 0}" min="0" max="7">
      <input class="ve-unit" placeholder="单位" value="${esc(v.unit || '')}">
    </div>
    <div class="ve-flags">
      <label class="ve-flag"><input type="checkbox" class="ve-key"${v.isKey ? ' checked' : ''}>★ 关键</label>
      <label class="ve-flag"><input type="checkbox" class="ve-alarm"${v.isAlarm ? ' checked' : ''}>⚠ 报警位</label>
      <button class="ve-del" type="button">删除</button>
    </div>
    <div class="ve-row ve-supp"${(v.isAlarm || v.isKey) ? '' : ' hidden'}>
      <label class="ve-flag"><input type="checkbox" class="ve-root"${v.rootCause ? ' checked' : ''}>根因</label>
      <select class="ve-sup" data-cur="${esc(v.suppressedBy || '')}"><option value="">不抑制（独立报警）</option></select>
    </div>
    <div class="ve-row ve-ext"${v.isKey ? '' : ' hidden'}>
      <input class="ve-limit-hi" type="number" placeholder="上限" value="${v.limitHigh ?? ''}" step="any">
      <input class="ve-limit-lo" type="number" placeholder="下限" value="${v.limitLow ?? ''}" step="any">
      <input class="ve-stall" type="number" placeholder="中断(分)" value="${v.stallMinutes ?? ''}" step="0.1" min="0">
      <select class="ve-kb"><option value="">关联对策(可选)</option>${kbOpts}</select>
    </div>
    <div class="ve-row ve-string-row"${v.type === 'String' ? '' : ' hidden'}>
      <input class="ve-maxlen" type="number" placeholder="String 最大长度(默认16)" value="${v.maxLen ?? 16}" min="1" max="254">
      <input class="ve-encoding" placeholder="编码(默认latin-1,中文填gbk)" value="${esc(v.encoding || '')}">
    </div>
  </div>`;
}
/* 抑制下拉选项：取同级变量名（排除自己），保留已配置值 */
function refreshSupOptions() {
  const items = [...$('var-editor-list').querySelectorAll('.var-editor-item')];
  const names = items.map(it => it.querySelector('.ve-name').value.trim()).filter(Boolean);
  for (const it of items) {
    const sel = it.querySelector('.ve-sup');
    if (!sel) continue;
    const self = it.querySelector('.ve-name').value.trim();
    const cur = (sel.value || sel.dataset.cur || '').trim();
    sel.innerHTML = '<option value="">不抑制（独立报警）</option>'
      + names.filter(n => n !== self)
        .map(n => `<option value="${esc(n)}"${n === cur ? ' selected' : ''}>${esc(n)}</option>`).join('');
    sel.dataset.cur = '';
    if (!names.includes(cur) || cur === self) sel.value = '';
  }
}
function openEditor(deviceId) {
  editingDeviceId = deviceId || null;
  const dev = deviceId ? state.devices.find(d => d.id === deviceId) : null;
  $('editor-title').textContent = dev ? '编辑设备' : '添加设备';
  $('f-name').value = dev ? dev.name : '';
  if ($('f-kind')) $('f-kind').value = (dev && dev.kind) || 'plc';
  $('f-ip').value = dev ? dev.ip : '';
  $('f-rack').value = dev ? dev.rack : 0;
  $('f-slot').value = dev ? dev.slot : 1;
  $('f-port').value = dev ? (dev.port || 102) : 102;
  $('f-interval').value = dev ? (dev.pollInterval || 2) : 2;
  $('var-editor-list').innerHTML = (dev ? dev.variables : []).map(v => varRowHTML({ ...v, _tid: uid() })).join('')
    || varRowHTML({ name: '', type: 'Real', db: 1, offset: 0, bit: 0, unit: '', _tid: uid() });
  refreshSupOptions();
  $('editor-delete').hidden = !dev;
  $('editor-modal').hidden = false;
}
async function saveEditor() {
  const errDev = Lib.validateDevice({
    name: $('f-name').value.trim(),
    ip: $('f-ip').value.trim(),
    rack: parseInt($('f-rack').value) || 0,
    slot: parseInt($('f-slot').value) || 1,
    port: parseInt($('f-port').value) || 102,
    interval: parseInt($('f-interval').value) || 2,
  });
  if (errDev) { toast(errDev); return; }

  const variables = [];
  const seen = new Set();
  for (const item of $('var-editor-list').querySelectorAll('.var-editor-item')) {
    const v = {
      name: item.querySelector('.ve-name').value.trim(),
      type: item.querySelector('.ve-type').value,
      db: parseInt(item.querySelector('.ve-db').value) || 0,
      offset: parseInt(item.querySelector('.ve-off').value) || 0,
      bit: parseInt(item.querySelector('.ve-bit').value) || 0,
      unit: item.querySelector('.ve-unit').value.trim(),
      isKey: item.querySelector('.ve-key').checked,
      isAlarm: item.querySelector('.ve-alarm').checked,
    };
    /* 报警抑制（#13）：根因标记 + 被谁抑制（指向同设备另一变量名） */
    const rootEl = item.querySelector('.ve-root');
    if (rootEl && rootEl.checked) v.rootCause = true;
    const supEl = item.querySelector('.ve-sup');
    const sup = supEl ? supEl.value.trim() : '';
    if (sup && sup !== v.name) v.suppressedBy = sup;
    /* String 专属：最大长度与编码（空值走桥接默认值） */
    if (v.type === 'String') {
      const ml = item.querySelector('.ve-maxlen').value.trim();
      const enc = item.querySelector('.ve-encoding').value.trim();
      if (ml !== '') {
        const num = parseInt(ml, 10);
        if (Number.isNaN(num) || num < 1 || num > 254) { toast(`变量「${v.name}」的 String 长度须为 1~254`); return; }
        v.maxLen = num;
      }
      if (enc) v.encoding = enc;
    }
    /* 关键指标专属：阈值越限 / 计数中断 / 关联对策（空值不入库） */
    if (v.isKey) {
      const hi = item.querySelector('.ve-limit-hi').value.trim();
      const lo = item.querySelector('.ve-limit-lo').value.trim();
      const stall = item.querySelector('.ve-stall').value.trim();
      const kbId = item.querySelector('.ve-kb').value;
      if (hi !== '') {
        const num = parseFloat(hi);
        if (Number.isNaN(num)) { toast(`变量「${v.name}」的上限不是有效数字`); return; }
        v.limitHigh = num;
      }
      if (lo !== '') {
        const num = parseFloat(lo);
        if (Number.isNaN(num)) { toast(`变量「${v.name}」的下限不是有效数字`); return; }
        v.limitLow = num;
      }
      if (v.limitHigh !== undefined && v.limitLow !== undefined && v.limitLow >= v.limitHigh) {
        toast(`变量「${v.name}」的下限必须小于上限`); return;
      }
      if (stall !== '') {
        const num = parseFloat(stall);
        if (Number.isNaN(num) || num <= 0) { toast(`变量「${v.name}」的中断分钟须为正数`); return; }
        v.stallMinutes = num;
      }
      if (kbId) v.kbId = kbId;
    }
    if (!v.name) continue; /* 空名行视为未填写，跳过 */
    const errVar = Lib.validateVariable(v, seen);
    if (errVar) { toast(errVar); return; }
    seen.add(v.name);
    variables.push(v);
  }

  const dev = {
    id: editingDeviceId || uid(),
    name: $('f-name').value.trim(),
    kind: $('f-kind') ? $('f-kind').value : 'plc',
    ip: $('f-ip').value.trim(),
    rack: parseInt($('f-rack').value) || 0,
    slot: parseInt($('f-slot').value) || 1,
    port: parseInt($('f-port').value) || 102,
    pollInterval: parseInt($('f-interval').value) || 2,
    variables,
  };
  const isNew = !editingDeviceId;
  const idx = state.devices.findIndex(d => d.id === dev.id);
  if (idx >= 0) state.devices[idx] = dev; else state.devices.push(dev);
  await dbPut('devices', dev);
  if (isNew && !state.currentDeviceId) await switchDevice(dev.id);
  $('editor-modal').hidden = true;
  toast('已保存');
  sendDeviceConfig(dev);   // 立即注册到桥接 → 广播给其他端（不等被选中）
  renderAll();
}
async function deleteEditing() {
  const dev = state.devices.find(d => d.id === editingDeviceId);
  if (!dev) return;
  if (!confirm(`确定删除设备「${dev.name}」及其变量配置？（报警历史将保留）`)) return;
  // 通知桥接服务停止该设备的 7×24 监控
  if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: 'unregister', deviceId: dev.id }));
  state.devices = state.devices.filter(d => d.id !== dev.id);
  await dbDel('devices', dev.id);
  delete state.snapshot[dev.id];
  delete state.trends[dev.id];
  if (state.currentDeviceId === dev.id) {
    state.currentDeviceId = state.devices[0] ? state.devices[0].id : null;
    await dbSetKv('currentDeviceId', state.currentDeviceId);
    sendConfig();
  }
  $('editor-modal').hidden = true;
  toast('已删除');
  renderAll();
}

/* ---------- 备份导出/导入 ---------- */
async function exportBackup() {
  const payload = {
    app: 'plc-monitor', version: 1,
    exportedAt: new Date().toISOString(),
    devices: state.devices,
    alarms: state.alarms,
    currentDeviceId: state.currentDeviceId,
    lastSnapshot: state.snapshot,
    settings: { refreshSec: state.refreshSec, bridgeBase: state.bridgeBase, bridgeToken: state.bridgeToken },
  };
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  const d = new Date();
  const p = n => String(n).padStart(2, '0');
  a.href = URL.createObjectURL(blob);
  a.download = `plc-monitor-备份-${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}.json`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 3000);
  localStorage.setItem('lastExportAt', `${fmtTs(Date.now())}`);
  localStorage.setItem('lastExportAtTs', String(Date.now()));
  toast('备份文件已生成');
  renderSettingsMeta();
}
async function importBackup(file) {
  let data;
  try { data = JSON.parse(await file.text()); } catch (e) { toast('文件格式不正确'); return; }
  if (data.app !== 'plc-monitor' || !Array.isArray(data.devices)) { toast('不是有效的备份文件'); return; }
  if (!confirm('导入将覆盖当前全部数据（设备、报警历史、快照），是否继续？')) return;
  await dbClear('devices'); await dbClear('alarms'); await dbClear('kv');
  state.devices = data.devices; state.alarms = data.alarms || [];
  state.currentDeviceId = data.currentDeviceId || (state.devices[0] && state.devices[0].id) || null;
  state.snapshot = data.lastSnapshot || {};
  const set = data.settings || {};
  state.refreshSec = set.refreshSec || 2;
  state.bridgeBase = set.bridgeBase || '';
  state.bridgeToken = set.bridgeToken || '';
  state.trends = {}; state.activeAlarms = {};
  state.alarms.forEach(a => { if (!a.restoredAt) state.activeAlarms[Lib.alarmKey(a)] = a; });
  for (const d of state.devices) await dbPut('devices', d);
  for (const a of state.alarms) await dbPut('alarms', a);
  await dbSetKv('currentDeviceId', state.currentDeviceId);
  await saveSettings();
  await dbSetKv('lastSnapshot', state.snapshot);
  $('bridge-url-input').value = state.bridgeBase;
  $('bridge-token-input').value = state.bridgeToken;
  setSegmented('interval-seg', String(state.refreshSec));
  sendConfig();
  syncLocalDevices();   // 导入的设备也推给桥接 → 其他端实时看到
  renderAll();
  toast('导入完成');
}

/* ---------- 标签/分段控件 ---------- */
function switchTab(name) {
  document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
  $('view-' + name).classList.add('active');
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.toggle('active', b.dataset.tab === name));
  if (name === 'data' && curDevice()) { const p = $('trend-panel'); if (!p.hidden && p.dataset.var) drawTrend(curDevice().id, p.dataset.var); }
  if (name === 'twin') {
    renderTwin();
  } else if (typeof Twin !== 'undefined' && Twin.stop) {
    Twin.stop();
  }
}

/* 孪生视图：仅对 cell 设备渲染；普通 PLC 设备给出如实提示 */
function renderTwin() {
  if (typeof Twin === 'undefined') return;
  const dev = curDevice();
  const nameEl = $('twin-device-name');
  if (!dev) {
    if (nameEl) nameEl.textContent = '未选择设备';
    Twin.show({});
    return;
  }
  if (nameEl) nameEl.textContent = dev.name || dev.id;
  if (dev.kind !== 'cell') {
    const m = $('twin-msg');
    if (m) { m.textContent = '当前设备不是工作站（kind=cell），无 3D 模型可显示。'; m.hidden = false; m.className = 'twin-msg'; }
    return;
  }
  // cell 设备：Twin.show 自身会写入"模型已加载/加载失败"等真实状态，清除旧提示
  const m = $('twin-msg');
  if (m) { m.hidden = true; m.textContent = ''; }
  const snap = state.snapshot[dev.id];
  Twin.show(snap ? snap.values : {});
}
function setSegmented(segId, val) {
  document.querySelectorAll(`#${segId} button`).forEach(b => b.classList.toggle('active', b.dataset.sec === val || b.dataset.tab === val));
}

/* ---------- 对策库（智能体板块） ---------- */
const KB_TOKEN_KEY = 'kbEditToken';
let kbTimer = null;

function renderAgentAlarms() {
  const box = $('agent-alarms');
  if (!box) return;
  const now = Date.now();
  const dev0 = curDevice();
  const actives = Object.values(state.activeAlarms)
    .filter(a => !a.restoredAt)
    .filter(a => !dev0 || a.deviceId === dev0.id)   // 与报警页一致：只看当前设备
    .sort((x, y) => (y.triggeredAt || 0) - (x.triggeredAt || 0));
  const globalUntil = Number(state.alarmGlobal.muteUntil || 0);
  const globalOn = globalUntil === -1 || globalUntil > now;
  const globalText = globalOn ? Lib.muteRemainText(globalUntil, now, true) : '';
  const globalBar = globalOn
    ? `<div class="aa-global-bar">全局静音中 · ${esc(globalText)}
         <button class="mini-btn" data-aa="global-cancel" type="button">解除全局静音</button></div>`
    : '';
  if (!actives.length) {
    // 安静态也保留全局静音入口：夜班可提前静音，避免下一轮报警突然响铃
    box.innerHTML = `<div class="card agent-quiet"><span class="agent-quiet-dot"></span>当前没有活跃报警，设备运行正常
      ${globalOn ? '' : '<button class="mini-btn quiet-mute-btn" data-aa="mute-global" data-min="60" type="button">全局静音 1 小时</button>'}
    </div>` + globalBar;
    return;
  }
  box.innerHTML = `<div class="agent-alarms-head">
      <span class="aa-head-title">当前活跃报警（${actives.length}）</span>
      <span class="aa-tools">
        <button class="mini-btn" data-aa="ack-all" type="button">全部确认</button>
        <button class="mini-btn" data-aa="mute-global" data-min="60" type="button">全局静音 1 小时</button>
        <button class="mini-btn" data-aa="mute-global" data-min="-1" type="button">直到解除</button>
      </span>
    </div>` + globalBar + actives.map(a => {
    const dev = state.devices.find(d => d.id === a.deviceId);
    const snap = state.snapshot[a.deviceId];
    const val = snap && snap.values ? snap.values[a.name] : undefined;
    const shown = (val === undefined || val === null) ? '--' : (typeof val === 'number' ? fmtNum(val) : esc(String(val)));
    const kb = a.kbId ? state.kbItems.find(k => k.id === a.kbId) : null;
    const kind = Lib.alarmKindText(a.kind);
    const limit = (a.kind === 'high' || a.kind === 'low') && a.limit !== undefined
      ? `（限值 ${fmtNum(a.limit)}）` : '';
    const ownUntil = Number(a.mutedUntil || 0);
    const ownMuted = ownUntil === -1 || ownUntil > now;
    const muted = Lib.alarmMuted(a, now, globalUntil);
    const ackText = a.ackAt ? `已确认 ${fmtHM(a.ackAt)}` : '';
    const muteText = ownMuted ? `静音中 · ${Lib.muteRemainText(ownUntil, now)}`
      : (globalOn ? `静音中 · 全局${globalText}` : '');
    const aid = esc(a.id || '');
    return `<div class="card agent-alarm-card${a.ackAt ? ' acked' : ''}${muted ? ' muted' : ''}">
      <div class="aa-head">
        <span class="aa-kind"${a.kind === 'stall' ? ' data-kind="stall"' : ''}>${esc(kind)}</span>
        <span class="aa-name">${esc(dev ? dev.name : (a.deviceName || a.deviceId))} · ${esc(a.name)}${limit}</span>
        <span class="aa-val">${shown}</span>
      </div>
      <div class="aa-meta">触发于 ${fmtHM(a.triggeredAt)}${ackText ? ` · ${esc(ackText)}` : ''}${muteText ? ` · ${esc(muteText)}` : ''}</div>
      ${kb ? `<div class="aa-kb"><div class="aa-kb-title">处置步骤：${esc(kb.title)}</div><pre class="kb-item-steps">${esc(kb.steps)}</pre></div>`
           : `<div class="aa-kb aa-kb-none">暂无关联对策——可在「设备」编辑该变量时选择关联，或到下方对策库查找</div>`}
      ${a.advice ? `<div class="aa-advice">
        <div class="aa-advice-head">智能体处置方案${a.adviceRound ? ` · 第 ${esc(String(a.adviceRound))} 轮` : ''}${a.adviceSource === 'workbuddy' ? '（兜底通道）' : ''}</div>
        <div class="aa-advice-body">${esc(a.advice)}</div>
      </div>` : ''}
      <div class="aa-actions">
        ${a.conversationId ? `<button class="mini-btn aa-ask" data-aa="ask" data-id="${aid}" type="button"${aid ? '' : ' disabled'}>追问智能体</button>` : ''}
        <button class="mini-btn" data-aa="${a.ackAt ? 'unack' : 'ack'}" data-id="${aid}" type="button"${aid ? '' : ' disabled'}>${a.ackAt ? '撤销确认' : '确认'}</button>
        ${ownMuted
          ? `<button class="mini-btn" data-aa="unmute" data-id="${aid}" type="button"${aid ? '' : ' disabled'}>取消静音</button>`
          : `<button class="mini-btn" data-aa="mute" data-id="${aid}" data-min="30" type="button"${aid ? '' : ' disabled'}>静音30分</button>
             <button class="mini-btn" data-aa="mute" data-id="${aid}" data-min="60" type="button"${aid ? '' : ' disabled'}>1小时</button>
             <button class="mini-btn" data-aa="mute" data-id="${aid}" data-min="-1" type="button"${aid ? '' : ' disabled'}>直到恢复</button>`}
      </div>
    </div>`;
  }).join('');
}

function kbLoadToken() {
  try {
    const raw = sessionStorage.getItem(KB_TOKEN_KEY);
    if (!raw) return;
    const t = JSON.parse(raw);
    if (t && t.token && t.exp > Date.now()) { state.kbToken = t.token; state.kbTokenExp = t.exp; }
    else sessionStorage.removeItem(KB_TOKEN_KEY);
  } catch (e) { /* 无 sessionStorage（隐私模式）则不记忆解锁 */ }
}
function kbSaveToken(token, exp) {
  if (exp && exp < 1e12) exp *= 1000;   // 防御：秒级时间戳自动转毫秒
  state.kbToken = token; state.kbTokenExp = exp;
  try { sessionStorage.setItem(KB_TOKEN_KEY, JSON.stringify({ token, exp })); } catch (e) {}
}
function kbClearToken() {
  state.kbToken = ''; state.kbTokenExp = 0;
  try { sessionStorage.removeItem(KB_TOKEN_KEY); } catch (e) {}
}
function kbUnlocked() {
  return !!state.kbToken && state.kbTokenExp > Date.now();
}

async function fetchKB() {
  try {
    const r = await fetch(kbApiUrl('/api/kb'), { cache: 'no-store' });
    if (!r.ok) return;
    const d = await r.json();
    state.kbEditable = !!d.editable;
    state.kbItems = d.items || [];
    renderKB();
  } catch (e) { /* 桥接不可达：面板显示空态，WS 连上后会再推 */ }
}

function renderKB() {
  const list = $('kb-list');
  const items = state.kbItems;
  const byCat = {};
  items.forEach(it => { (byCat[it.category || '通用'] = byCat[it.category || '通用'] || []).push(it); });
  const cats = Object.keys(byCat).sort((a, b) => (a === '通用' ? 1 : 0) - (b === '通用' ? 1 : 0));
  list.innerHTML = cats.map(cat => `
    <div class="card kb-cat-card">
      <div class="kb-cat-name">${esc(cat)}</div>
      ${byCat[cat].map(it => `
        <div class="kb-item" data-kb="${esc(it.id)}">
          <div class="kb-item-head">
            <span class="kb-item-title">${esc(it.title)}</span>
            <button class="mini-btn kb-edit-one" data-kbedit="${esc(it.id)}" type="button" ${kbUnlocked() && state.kbEditable ? '' : 'disabled'}>编辑</button>
          </div>
          <pre class="kb-item-steps">${esc(it.steps)}</pre>
        </div>`).join('')}
    </div>`).join('') || '<div class="empty-hint">对策库为空，解锁后点击「＋ 新增对策」添加。</div>';
  renderKBLockbar();
}

function renderKBLockbar() {
  const bar = $('kb-lockbar');
  if (!state.kbEditable) {
    $('kb-lock-state').textContent = '只读（桥接未配置编辑口令）';
    $('kb-lock-state').className = 'kb-lock-state readonly';
    $('kb-lock-timer').hidden = true;
    $('kb-unlock-btn').hidden = true;
    $('kb-add-btn').disabled = true;
    bar.classList.add('locked');
    return;
  }
  if (kbUnlocked()) {
    const remain = Lib.kbRemaining(state.kbTokenExp, Date.now());
    $('kb-lock-state').textContent = '编辑已解锁';
    $('kb-lock-state').className = 'kb-lock-state unlocked';
    $('kb-lock-timer').textContent = remain ? `${remain}后锁定` : '即将过期';
    $('kb-lock-timer').hidden = !remain;
    $('kb-unlock-btn').hidden = true;
    $('kb-add-btn').disabled = false;
    bar.classList.remove('locked');
  } else {
    $('kb-lock-state').textContent = '只读 · 输入口令可编辑';
    $('kb-lock-state').className = 'kb-lock-state readonly';
    $('kb-lock-timer').hidden = true;
    $('kb-unlock-btn').hidden = false;
    $('kb-unlock-btn').textContent = '解锁编辑';
    $('kb-add-btn').disabled = true;
    bar.classList.add('locked');
  }
  // 同步每条卡片上的编辑按钮可用性（避免全量重渲染打断阅读）
  document.querySelectorAll('.kb-edit-one').forEach(b => { b.disabled = !(kbUnlocked() && state.kbEditable); });
}

/* ---------- 本地搜索 / 快捷指令（智能体切片五）：纯前端，零外网依赖 ---------- */
const SEARCH_TYPE_META = {
  kb: { label: '对策', cls: 'sk-kb' },
  alarm: { label: '报警', cls: 'sk-alarm' },
  device: { label: '设备', cls: 'sk-device' },
  variable: { label: '变量', cls: 'sk-variable' },
};
function searchData() {
  return { kbItems: state.kbItems, alarms: state.alarms, devices: state.devices,
    snapshot: state.snapshot, currentDeviceId: state.currentDeviceId };
}
function renderAgentSearch() {
  const input = $('agent-search'), box = $('agent-search-result'), clear = $('agent-search-clear');
  if (!input || !box) return;
  if (input.value !== state.agentQuery) input.value = state.agentQuery;
  clear.hidden = !state.agentQuery;
  const q = state.agentQuery.trim();
  if (!q) { box.hidden = true; box.innerHTML = ''; return; }
  const results = Lib.agentSearch(q, searchData());
  box.hidden = false;
  if (!results.length) {
    box.innerHTML = `<div class="as-empty">没有找到与「${esc(q)}」相关的记录。
      <span>可换个关键词，或稍后用 AI 提问找方案。</span></div>`;
    return;
  }
  const groups = {};
  results.forEach(r => { (groups[r.type] = groups[r.type] || []).push(r); });
  box.innerHTML = `<div class="as-count">找到 ${results.length} 条结果</div>` +
    Object.keys(groups).map(type => {
      const m = SEARCH_TYPE_META[type] || { label: type, cls: '' };
      return `<div class="as-group"><div class="as-group-label">${m.label} · ${groups[type].length}</div>` +
        groups[type].map(r => {
          const jump = r.type === 'kb' ? 'kb' : (r.type === 'alarm' ? 'alarm'
            : (r.type === 'device' ? 'device' : 'variable'));
          return `<button class="as-row ${m.cls}" data-search-jump="${jump}" data-id="${esc(r.id || '')}"
              data-device="${esc(r.deviceId || '')}" type="button">
            <span class="as-row-title">${esc(r.title)}</span>
            <span class="as-row-sub">${esc(r.sub)}${r.hint ? ' · ' + esc(r.hint) : ''}</span>
          </button>`;
        }).join('') + '</div>';
    }).join('');
}

function renderAgentQuick() {
  const box = $('agent-quick-result');
  if (!box) return;
  document.querySelectorAll('.quick-chip').forEach(b =>
    b.classList.toggle('active', b.dataset.quick === state.agentQuick));
  if (!state.agentQuick) { box.hidden = true; box.innerHTML = ''; return; }
  const r = Lib.agentQuick(state.agentQuick, searchData());
  if (!r) { box.hidden = true; return; }
  box.hidden = false;
  box.innerHTML = `<div class="card aq-card">
    <div class="aq-title">${esc(r.title)}
      <button class="aq-close" data-quick="close" type="button" aria-label="收起">×</button></div>
    <div class="aq-summary">${esc(r.summary)}</div>
    ${r.items.length ? `<div class="aq-items">${r.items.map(it =>
      `<div class="aq-item"><span class="aq-item-label">${esc(it.label)}</span>
        <span class="aq-item-value">${esc(it.value)}</span>
        <span class="aq-item-sub">${esc(it.sub)}</span></div>`).join('')}</div>` : ''}
    ${r.action ? `<button class="mini-btn aq-action" data-quick-tab="${esc(r.action.tab)}"
      data-quick-device="${esc(r.action.id)}" type="button">${esc(r.action.label)}</button>` : ''}
  </div>`;
}

/* ---------- AI 兜底问答（智能体切片六）：仅联网提问，报警/对策/本地搜索不受影响 ---------- */
async function fetchLLM() {
  try {
    const r = await fetch(kbApiUrl('/api/llm'), { cache: 'no-store' });
    if (!r.ok) return;
    const d = await r.json();
    if (d.ok) { state.llm = { enabled: d.enabled, configured: d.configured, model: d.model, usage: d.usage || null }; renderAIStatus(); syncAICompose(); }
  } catch (e) { /* 桥接未连接：状态行给出提示，不编造 */ }
}
function renderAIStatus() {
  const el = $('ai-status');
  if (!el) return;
  if (state.aiAlarmId) {
    if (state.agentDify && state.agentDify.enabled) {
      el.textContent = '报警追问已就绪（同一会话继续）· 追问不播报、不写入方案';
      el.className = 'ai-status on';
    } else {
      el.textContent = '报警智能体未启用：需在桥接 dify-config.json 设置 enabled 为 true';
      el.className = 'ai-status off';
    }
    return;
  }
  const l = state.llm;
  if (!l) { el.textContent = '未连接桥接——AI 问答需桥接电脑在线'; el.className = 'ai-status off'; return; }
  if (!l.configured) { el.textContent = 'AI 未配置：请在桥接电脑设置 llm-config.json'; el.className = 'ai-status off'; return; }
  if (!l.enabled) { el.textContent = 'AI 兜底未启用：需在桥接的 llm-config.json 中把 enabled 设为 true'; el.className = 'ai-status off'; return; }
  let used = '';
  if (l.usage) {
    const total = (l.usage.ok || 0) + (l.usage.fail || 0);
    used = ` · 本机已调用 ${total} 次`;
    if (l.usage.fail) used += `（失败 ${l.usage.fail} 次）`;
  }
  el.textContent = `AI 已就绪（${esc(l.model || 'auto')}）· 现场信息由桥接自动附带${used}`;
  el.className = 'ai-status on';
}
function renderAIThread() {
  const box = $('ai-thread');
  if (!box) return;
  if (!state.aiHistory.length) {
    box.innerHTML = '<div class="ai-empty">还没有提问。试试描述一个报警现象，或把本地搜索没找到的问题交给 AI。</div>';
    return;
  }
  box.innerHTML = state.aiHistory.map((h, i) => {
    const ans = h.pending && !h.a ? '正在分析…' : h.a;
    const foot = h.pending ? '' : `<div class="ai-disclaimer">${esc(h.notice || 'AI 生成仅供参考，以现场实际情况和规程为准')}</div>`;
    return `
    <div class="ai-turn">
      <div class="ai-q">我：${esc(h.q)}</div>
      ${h.error
        ? `<div class="ai-a ai-error">${esc(h.a)}<span class="ai-fallback">本地报警与对策不受影响，可继续用本地搜索。</span></div>`
        : `<div class="ai-a">${esc(ans)}${foot}</div>`}
    </div>`;
  }).join('');
}

/* ---------- AI 思考轨迹（切片七）：桥接分步 SSE，每帧都是真实执行结果 ---------- */
function renderAITrace() {
  const box = $('ai-trace');
  if (!box) return;
  if (!state.aiTrace.length) { box.hidden = true; box.innerHTML = ''; return; }
  box.hidden = false;
  const ico = { security: '🛡️', context: '📋', kb: '📚', llm: '🧠', answer: '💬' };
  box.innerHTML = state.aiTrace.map(s => {
    const st = s.state === 'error' ? 'error' : (s.state === 'done' ? 'done' : 'run');
    const ms = (s.ms !== null && s.ms !== undefined)
      ? (s.ms >= 1000 ? (s.ms / 1000).toFixed(1) + 's' : s.ms + 'ms') : '';
    return `<div class="ai-trace-step ${st}">
      <span class="ai-tr-ico">${ico[s.step] || '•'}</span>
      <span class="ai-tr-label">${esc(s.label)}</span>
      <span class="ai-tr-summary">${esc(s.summary || '')}</span>
      <span class="ai-tr-ms">${esc(ms)}</span>
      <span class="ai-tr-mark">${st === 'done' ? '✓' : (st === 'error' ? '✕' : '')}</span>
    </div>`;
  }).join('');
}

/* 消费分步 SSE 流：step 更新轨迹 / delta 逐段追加回答 / answer 校准 / error 如实标红 */
async function readAITrace(r) {
  const reader = r.body.getReader();
  const dec = new TextDecoder();
  let buf = '';
  const cur = state.aiHistory[0];
  const setStep = (o) => {
    let s = state.aiTrace.find(x => x.step === o.step);
    if (!s) {
      s = { step: o.step, label: o.label || o.step, state: 'running', summary: '', ms: null };
      state.aiTrace.push(s);
    }
    s.label = o.label || s.label;
    s.state = o.state || s.state;
    s.summary = o.summary || s.summary;
    if (o.ms !== undefined && o.ms !== null) s.ms = o.ms;
    renderAITrace();
  };
  const handleFrame = (d) => {
    if (d.type === 'step') setStep(d);
    else if (d.type === 'delta') {
      cur.a = (cur.a || '') + (d.text || '');
      renderAIThread();
    } else if (d.type === 'answer') {
      cur.a = d.answer; cur.notice = d.notice; cur.error = false; cur.pending = false;
      renderAIThread();
    } else if (d.type === 'error') {
      cur.a = d.message; cur.error = true; cur.pending = false;
      const s = state.aiTrace.find(x => x.step === (d.step || 'llm'));
      if (s) { s.state = 'error'; s.summary = d.message; }
      renderAIThread(); renderAITrace();
    }
  };
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf('\n\n')) >= 0) {
      const frame = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      for (const line of frame.split('\n')) {
        const t = line.trim();
        if (!t.startsWith('data:')) continue;
        let d; try { d = JSON.parse(t.slice(5).trim()); } catch (e) { continue; }
        handleFrame(d);
      }
    }
  }
}
function openAISheet(alarmId = '') {
  // 报警卡「追问智能体」进入时绑定该报警会话；普通入口清空绑定
  state.aiAlarmId = alarmId && state.alarms.some(a => a.id === alarmId && a.conversationId) ? alarmId : '';
  $('ai-sheet').hidden = false;
  renderAIStatus();
  renderAIContext();
  renderAIThread();
  fetchLLM(); fetchAgentDify();
  setTimeout(() => { if (!$('ai-question').disabled) $('ai-question').focus(); }, 50);
}
function closeAISheet() {
  $('ai-sheet').hidden = true;
  state.aiAlarmId = '';   // 关闭面板即解绑，避免下次普通提问误走追问通道
}
function renderAIContext() {
  const el = $('ai-context');
  if (!el) return;
  const rec = state.aiAlarmId && state.alarms.find(a => a.id === state.aiAlarmId);
  if (!rec) { el.hidden = true; el.innerHTML = ''; return; }
  el.hidden = false;
  const dev = state.devices.find(d => d.id === rec.deviceId);
  const name = dev ? dev.name : (rec.deviceName || rec.deviceId);
  $('ai-context-text').textContent = `正在追问：${name} · ${rec.name}（${Lib.alarmKindText(rec.kind)}）`;
  const clear = $('ai-context-clear');
  if (clear) clear.onclick = () => {
    state.aiAlarmId = '';
    renderAIContext(); renderAIStatus(); syncAICompose();
    toast('已切回普通提问');
  };
}
async function fetchAgentDify() {
  try {
    const r = await fetch(kbApiUrl('/api/llm'), { cache: 'no-store' }); // 复用状态端点，另加 dify 字段
    if (!r.ok) return;
    const d = await r.json();
    if (d && typeof d.difyEnabled === 'boolean') state.agentDify = { enabled: d.difyEnabled };
  } catch (e) { /* 桥接不可达：状态行给出提示 */ }
}
function aiReady() {
  if (state.aiBusy) return false;
  if (state.aiAlarmId) return !!(state.agentDify && state.agentDify.enabled);  // 追问走 Dify
  const l = state.llm;
  return !!(l && l.enabled && l.configured);
}
function syncAICompose() {
  const send = $('ai-send'), input = $('ai-question');
  if (!send || !input) return;
  send.disabled = !aiReady() || !input.value.trim();
  input.disabled = !!(state.llm && !state.llm.enabled);
}
async function sendQuestion() {
  const input = $('ai-question');
  const q = (input ? input.value : '').trim();
  if (!q || state.aiBusy) return;
  state.aiBusy = true;
  state.aiTrace = [];                      // 新提问：轨迹只保留当前这次
  state.aiHistory.unshift({ q, a: '', at: Date.now(), pending: true });
  renderAIThread(); renderAITrace();
  syncAICompose();
  const cur = state.aiHistory[0];
  try {
    if (state.aiAlarmId) {
      // 报警追问：同一 conversationId 继续，JSON 返回；不播报、不写回方案
      const r = await fetch(kbApiUrl('/api/agent/ask'), {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ alarmId: state.aiAlarmId, question: q }),
      });
      const d = await r.json();
      if (r.ok && d.ok && d.answer) {
        cur.a = d.answer; cur.notice = '追问在同一报警会话内继续，不写入方案、不触发播报。'; cur.error = false;
      } else {
        cur.a = d.error || '追问失败，请稍后重试。'; cur.error = true;
      }
      cur.pending = false;
    } else {
      const r = await fetch(kbApiUrl('/api/llm/ask'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Accept': 'text/event-stream' },
        body: JSON.stringify({ question: q }),
      });
      const ctype = r.headers.get('Content-Type') || '';
      if (r.ok && ctype.includes('text/event-stream')) {
        await readAITrace(r);              // 分步轨迹 + 逐段回答
      } else {
        const d = await r.json();          // 旧版桥接 / 错误状态
        if (d.ok && d.answer) {
          cur.a = d.answer; cur.notice = d.notice; cur.error = false;
        } else {
          cur.a = d.error || 'AI 问答失败，请稍后重试。'; cur.error = true;
        }
        cur.pending = false;
      }
    }
  } catch (e) {
    cur.a = state.aiAlarmId
      ? '连接桥接失败——报警追问需桥接电脑在线。'
      : '连接桥接失败——AI 问答需桥接电脑在线。';
    cur.error = true; cur.pending = false;
  } finally {
    state.aiBusy = false;
    renderAIThread(); renderAITrace();
    syncAICompose();
    if (input) { input.value = ''; input.focus(); }
  }
}

/* ---------- 语音播报（智能体切片四）：配置在桥接电脑，手机端设置/查看 ---------- */
const TTS_DEFAULT = { enabled: false, scope: 'all', volume: 80, rate: 0, dedupeSec: 30, speakRecovery: false };
async function fetchTTS() {
  try {
    const r = await fetch(kbApiUrl('/api/tts'), { cache: 'no-store' });
    if (!r.ok) return;
    const d = await r.json();
    if (d.ok) applyTTS(d);
  } catch (e) { /* 桥接不可达：WS 连上后会推 */ }
}
function applyTTS(d) {
  state.tts = {
    config: { ...TTS_DEFAULT, ...(d.config || {}) },
    status: d.status || { driver: '?', available: false, dryRun: false, voices: [] },
    history: d.history || [],
  };
  renderTTS();
}
function renderTTS() {
  const card = $('tts-card');
  if (!card) return;
  const t = state.tts;
  if (!t) {
    $('tts-status-text').textContent = '连接桥接后读取设置…';
    $('tts-enabled').disabled = true;
    return;
  }
  const c = t.config, s = t.status;
  const on = !!c.enabled;
  $('tts-enabled').disabled = false;
  $('tts-enabled').checked = on;
  card.classList.toggle('is-on', on);
  // 静默模式（测试/非 Windows）明确标注，避免用户以为喇叭坏了
  const engine = s.dryRun ? '静默模式（不发声，仅记录）'
    : (s.available ? `系统语音${s.voices && s.voices.length ? ` · ${s.voices.length} 种语音` : ''}` : '语音引擎不可用');
  $('tts-status-text').textContent = engine;
  $('tts-status-text').className = 'tts-status' + (s.dryRun || !s.available ? ' muted' : '');
  $('tts-detail').hidden = !on;
  document.querySelectorAll('#tts-scope button').forEach(b => b.classList.toggle('active', b.dataset.scope === c.scope));
  $('tts-volume').value = c.volume;
  $('tts-volume-label').textContent = c.volume;
  $('tts-rate').value = c.rate;
  $('tts-rate-label').textContent = (c.rate > 0 ? '+' : '') + c.rate;
  $('tts-recovery').checked = !!c.speakRecovery;
  $('tts-dedupe').value = c.dedupeSec;
  const hist = $('tts-history');
  hist.innerHTML = (t.history || []).slice(0, 5).map(h => `
    <div class="tts-hist-row${h.ok ? '' : ' failed'}">
      <span class="tts-hist-time">${fmtHM(h.at)}</span>
      <span class="tts-hist-text">${esc(h.text)}</span>
    </div>`).join('') || '<div class="tts-hist-empty">还没有播报记录——开启后可点「测试播报」试听</div>';
}
async function saveTTS(patch) {
  try {
    const r = await fetch(kbApiUrl('/api/tts'), {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(patch),
    });
    const d = await r.json().catch(() => ({}));
    if (r.ok && d.ok) { applyTTS(d); return true; }
    toast(d.error || '语音设置保存失败');
  } catch (e) { toast('桥接不可达，设置未保存'); }
  return false;
}
async function testTTS() {
  const btn = $('tts-test-btn');
  btn.disabled = true;
  try {
    const r = await fetch(kbApiUrl('/api/tts/test'), {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
    });
    const d = await r.json().catch(() => ({}));
    toast(r.ok && d.ok ? (state.tts && state.tts.status.dryRun ? '测试已记录（静默模式，不发声）' : '测试播报已发送') : '测试播报失败');
  } catch (e) { toast('桥接不可达，测试失败'); }
  btn.disabled = false;
}

function kbStartTimer() {
  clearInterval(kbTimer);
  kbTimer = setInterval(() => {
    if (!state.kbTokenExp) { clearInterval(kbTimer); return; }
    if (state.kbTokenExp <= Date.now()) {
      kbClearToken();
      renderKBLockbar();
      toast('编辑令牌已过期，对策库回到只读');
      clearInterval(kbTimer);
      return;
    }
    renderKBLockbar();
  }, 30000);
}

function openKBEdit(id) {
  const item = state.kbItems.find(x => x.id === id) || { id: '', title: '', category: '', steps: '' };
  $('kb-edit-title').textContent = id ? '编辑对策' : '新增对策';
  $('kb-f-title').value = item.title;
  $('kb-f-category').value = item.category;
  $('kb-f-steps').value = item.steps;
  $('kb-edit-sheet').dataset.kbid = id;
  $('kb-edit-sheet').hidden = false;
}

/* ---------- 事件绑定 ---------- */
function bindEvents() {
  document.querySelectorAll('.tab-btn').forEach(b => b.addEventListener('click', () => switchTab(b.dataset.tab)));

  /* 智能体：本地搜索（切片五）——输入即时过滤，结果纯前端计算 */
  const searchInput = $('agent-search');
  if (searchInput) {
    searchInput.addEventListener('input', () => {
      state.agentQuery = searchInput.value;
      renderAgentSearch();
    });
    searchInput.addEventListener('keydown', e => {
      if (e.key === 'Escape') { state.agentQuery = ''; renderAgentSearch(); searchInput.blur(); }
    });
  }
  $('agent-search-clear').onclick = () => {
    state.agentQuery = ''; renderAgentSearch(); if (searchInput) searchInput.focus();
  };

  /* 智能体：AI 兜底问答（切片六） */
  $('ai-sheet-close').onclick = closeAISheet;
  $('ai-sheet').addEventListener('click', e => { if (e.target === $('ai-sheet')) closeAISheet(); });
  $('ai-send').onclick = sendQuestion;
  $('ai-question').addEventListener('input', syncAICompose);
  $('ai-question').addEventListener('keydown', e => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); sendQuestion(); }
  });
  document.addEventListener('click', e => {
    // 快捷指令切换/收起
    const chip = e.target.closest('[data-quick]');
    if (chip) {
      const kind = chip.dataset.quick;
      state.agentQuick = (kind === 'close' || state.agentQuick === kind) ? '' : kind;
      renderAgentQuick();
      return;
    }
    // 快捷指令的跳转按钮
    const go = e.target.closest('[data-quick-tab]');
    if (go) {
      const tab = go.dataset.quickTab, dev = go.dataset.quickDevice;
      if (tab === 'ai') { openAISheet(); state.agentQuick = ''; renderAgentQuick(); return; }
      if (dev && state.devices.find(d => d.id === dev)) switchDevice(dev);
      switchTab(tab);
      return;
    }
    // 搜索结果跳转
    const row = e.target.closest('[data-search-jump]');
    if (row) {
      const kind = row.dataset.searchJump, id = row.dataset.id, dev = row.dataset.device;
      if (kind === 'kb') {
        switchTab('agent');
        setTimeout(() => {
          const el = document.querySelector(`[data-kb="${CSS.escape(id || '')}"]`);
          if (el) { el.scrollIntoView({ behavior: 'smooth', block: 'center' }); el.classList.add('kb-flash'); setTimeout(() => el.classList.remove('kb-flash'), 1600); }
          else toast('对策库由桥接电脑管理，未同步到本机');
        }, 60);
      } else if (kind === 'alarm') {
        switchTab('alarms'); setSegmented('alarm-seg', 'history');
        alarmTab = 'history'; $('alarm-current').hidden = true; $('alarm-history').hidden = false;
      } else if (kind === 'device') {
        if (dev && state.devices.find(d => d.id === dev)) { switchDevice(dev); switchTab('overview'); toast('已切换到该设备'); }
      } else if (kind === 'variable') {
        if (dev && state.devices.find(d => d.id === dev)) switchDevice(dev);
        switchTab('data');
      }
      return;
    }
  });

  /* 智能体：报警确认 / 静音（事件委托，卡片重渲染后仍有效） */
  document.addEventListener('click', async e => {
    const btn = e.target.closest('[data-aa]');
    if (!btn || btn.disabled) return;
    const act = btn.dataset.aa, id = btn.dataset.id;
    if (act === 'ask') { openAISheet(id); return; }
    if (act === 'ack') await ackAlarms([id], true);
    else if (act === 'unack') await ackAlarms([id], false);
    else if (act === 'unmute') await muteAlarms([id], 0);
    else if (act === 'mute') await muteAlarms([id], Number(btn.dataset.min));
    else if (act === 'mute-global') await muteGlobal(Number(btn.dataset.min));
    else if (act === 'global-cancel') await muteGlobal(0);
    else if (act === 'ack-all') {
      const dev = curDevice();
      const ids = Object.values(state.activeAlarms)
        .filter(a => !a.restoredAt && a.id && !a.ackAt && (!dev || a.deviceId === dev.id)).map(a => a.id);
      if (!ids.length) { toast('当前没有待确认的报警'); return; }
      await ackAlarms(ids, true);
    }
  });

  $('quick-device-btn').onclick = () => { $('device-sheet').hidden = false; renderSheetList(); };
  $('data-device-btn').onclick = () => { $('device-sheet').hidden = false; renderSheetList(); };
  if ($('twin-device-btn')) $('twin-device-btn').onclick = () => { $('device-sheet').hidden = false; renderSheetList(); };
  $('sheet-close').onclick = () => { $('device-sheet').hidden = true; };
  $('device-sheet').addEventListener('click', e => {
    if (e.target === $('device-sheet')) { $('device-sheet').hidden = true; return; }
    const pick = e.target.closest('[data-pick]');
    if (pick) { switchDevice(pick.dataset.pick); $('device-sheet').hidden = true; toast('已切换设备'); }
  });

  $('alarm-summary-active').onclick = () => { switchTab('alarms'); setSegmented('alarm-seg', 'current'); alarmTab = 'current'; $('alarm-current').hidden = false; $('alarm-history').hidden = true; };
  $('alarm-summary-history').onclick = () => { switchTab('alarms'); setSegmented('alarm-seg', 'history'); alarmTab = 'history'; $('alarm-current').hidden = true; $('alarm-history').hidden = false; };

  /* 对策库：解锁 / 编辑 / 新增 */
  $('kb-unlock-btn').onclick = () => { $('kb-unlock-pwd').value = ''; $('kb-unlock-hint').textContent = '口令在桥接电脑 bridge/kb-password.txt 中设置；解锁后 2 小时内可编辑。'; $('kb-unlock-sheet').hidden = false; setTimeout(() => $('kb-unlock-pwd').focus(), 50); };
  $('kb-unlock-cancel').onclick = () => { $('kb-unlock-sheet').hidden = true; };
  $('kb-unlock-sheet').addEventListener('click', e => { if (e.target === $('kb-unlock-sheet')) $('kb-unlock-sheet').hidden = true; });
  $('kb-unlock-submit').onclick = async () => {
    const pwd = $('kb-unlock-pwd').value;
    if (!pwd) { $('kb-unlock-hint').textContent = '请输入编辑口令。'; return; }
    $('kb-unlock-submit').disabled = true;
    try {
      const r = await fetch(kbApiUrl('/api/kb/unlock'), {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password: pwd }),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok && d.ok) {
        kbSaveToken(d.token, d.expiresAt);
        $('kb-unlock-sheet').hidden = true;
        renderKB(); kbStartTimer();
        toast('已解锁，2 小时内可编辑对策');
      } else {
        $('kb-unlock-hint').textContent = d.error || '解锁失败，请重试。';
      }
    } catch (e) {
      $('kb-unlock-hint').textContent = '桥接不可达，请检查连接。';
    }
    $('kb-unlock-submit').disabled = false;
  };
  $('kb-unlock-pwd').addEventListener('keydown', e => { if (e.key === 'Enter') $('kb-unlock-submit').click(); });

  $('kb-add-btn').onclick = () => { if (kbUnlocked() && state.kbEditable) openKBEdit(''); };
  $('kb-edit-cancel').onclick = () => { $('kb-edit-sheet').hidden = true; };
  $('kb-edit-sheet').addEventListener('click', e => { if (e.target === $('kb-edit-sheet')) $('kb-edit-sheet').hidden = true; });
  $('kb-list').addEventListener('click', e => {
    const btn = e.target.closest('[data-kbedit]');
    if (btn && kbUnlocked() && state.kbEditable) openKBEdit(btn.dataset.kbedit);
  });
  $('kb-edit-submit').onclick = async () => {
    const id = $('kb-edit-sheet').dataset.kbid || '';
    const item = {
      id: id || `kb-${Date.now().toString(36)}`,
      title: $('kb-f-title').value.trim(),
      category: $('kb-f-category').value.trim() || '通用',
      steps: $('kb-f-steps').value.trim(),
    };
    if (!item.title) { toast('标题不能为空'); return; }
    $('kb-edit-submit').disabled = true;
    try {
      const r = await fetch(kbApiUrl('/api/kb'), {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token: state.kbToken, item }),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok && d.ok) {
        state.kbItems = d.items || state.kbItems;
        $('kb-edit-sheet').hidden = true;
        renderKB();
        toast(id ? '对策已更新' : '对策已新增');
      } else {
        if (r.status === 401) kbClearToken();
        renderKBLockbar();
        toast(d.error || '保存失败，请重试');
      }
    } catch (e) {
      toast('桥接不可达，保存失败');
    }
    $('kb-edit-submit').disabled = false;
  };

  /* 语音播报设置（桥接电脑全局生效） */
  $('tts-enabled').onchange = e => saveTTS({ enabled: e.target.checked });
  $('tts-scope').addEventListener('click', e => {
    const b = e.target.closest('button[data-scope]'); if (!b) return;
    saveTTS({ scope: b.dataset.scope });
  });
  $('tts-volume').oninput = e => { $('tts-volume-label').textContent = e.target.value; };
  $('tts-volume').onchange = e => saveTTS({ volume: parseInt(e.target.value, 10) });
  $('tts-rate').oninput = e => { const v = parseInt(e.target.value, 10); $('tts-rate-label').textContent = (v > 0 ? '+' : '') + v; };
  $('tts-rate').onchange = e => saveTTS({ rate: parseInt(e.target.value, 10) });
  $('tts-recovery').onchange = e => saveTTS({ speakRecovery: e.target.checked });
  $('tts-dedupe').onchange = e => saveTTS({ dedupeSec: parseInt(e.target.value, 10) });
  $('tts-test-btn').onclick = testTTS;

  $('alarm-seg').addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    alarmTab = b.dataset.tab;
    setSegmented('alarm-seg', alarmTab);
    $('alarm-current').hidden = alarmTab !== 'current';
    $('alarm-history').hidden = alarmTab !== 'history';
    renderAlarms();
  });

  $('btn-clear-history').onclick = async () => {
    if (!confirm('确定清空全部报警历史记录？')) return;
    const done = state.alarms.filter(a => a.restoredAt);
    for (const a of done) await dbDel('alarms', a.id);
    state.alarms = state.alarms.filter(a => !a.restoredAt);
    renderAlarms(); renderOverview(); toast('已清空');
  };

  $('interval-seg').addEventListener('click', async e => {
    const b = e.target.closest('button'); if (!b) return;
    state.refreshSec = parseInt(b.dataset.sec);
    setSegmented('interval-seg', b.dataset.sec);
    await saveSettings();
    sendConfig();
  });

  $('var-list').addEventListener('click', e => {
    const star = e.target.closest('[data-star]');
    if (star) {
      toggleKey(star.dataset.star);
      return;
    }
    const row = e.target.closest('[data-var]');
    if (row && curDevice()) openTrend(curDevice(), row.dataset.var);
  });

  $('btn-add-var').onclick = () => openEditor(state.currentDeviceId);
  $('btn-add-device').onclick = () => openEditor(null);
  /* 勾选/取消 ★关键 → 展开或收起阈值/变化率/对策关联行 */
  $('var-editor-list').addEventListener('change', e => {
    const item = e.target.closest('.var-editor-item');
    if (!item) return;
    if (e.target.closest('.ve-key')) {
      const ext = item.querySelector('.ve-ext');
      if (ext) ext.hidden = !e.target.checked;
    }
    if (e.target.closest('.ve-key') || e.target.closest('.ve-alarm')) {
      const sup = item.querySelector('.ve-supp');
      if (sup) sup.hidden = !(item.querySelector('.ve-key').checked
        || item.querySelector('.ve-alarm').checked);
    }
    if (e.target.closest('.ve-type')) {
      const sr = item.querySelector('.ve-string-row');
      if (sr) sr.hidden = e.target.value !== 'String';
    }
    if (e.target.closest('.ve-name')) refreshSupOptions();
  });
  $('device-list').addEventListener('click', e => {
    const edit = e.target.closest('[data-edit]');
    if (edit) { openEditor(edit.dataset.edit); return; }
    const row = e.target.closest('[data-dev]');
    if (row) switchDevice(row.dataset.dev);
  });

  document.querySelectorAll('[data-open]').forEach(b => b.onclick = () => { $(b.dataset.open).classList.add('open'); if (b.dataset.open === 'sub-backup') renderSettingsMeta(); });
  document.querySelectorAll('[data-close]').forEach(b => b.onclick = () => {
    $(b.dataset.close).classList.remove('open');
    // 独立子页（设备管理/连接指引）关闭后回总览：它们是顶层界面，不隶属设置板块
    if (b.dataset.return) switchTab(b.dataset.return);
  });

  $('btn-editor-add-var').onclick = () => {
    $('var-editor-list').insertAdjacentHTML('beforeend', varRowHTML({ name: '', type: 'Real', db: 1, offset: 0, bit: 0, unit: '', _tid: uid() }));
    refreshSupOptions();
  };
  $('var-editor-list').addEventListener('click', e => {
    const del = e.target.closest('.ve-del');
    if (del) del.closest('.var-editor-item').remove();
  });
  $('editor-close').onclick = () => { $('editor-modal').hidden = true; };
  $('editor-save').onclick = saveEditor;
  $('editor-delete').onclick = deleteEditing;
  $('editor-modal').addEventListener('click', e => { if (e.target === $('editor-modal')) $('editor-modal').hidden = true; });

  $('btn-reconnect').onclick = connectWS;
  $('btn-save-bridge').onclick = async () => {
    const v = $('bridge-url-input').value.trim();
    const norm = Lib.normalizeBridgeBase(v, location.protocol === 'https:');
    if (v && !norm) { toast('地址无法识别，示例：ws://192.168.0.50:8080 或 wss://pc.tailnet123.ts.net'); return; }
    state.bridgeBase = norm;
    $('bridge-url-input').value = norm;   // 回显归一化结果，所见即所连
    await saveSettings();
    toast('已保存，正在重连…');
    connectWS();
  };
  $('btn-save-token').onclick = async () => {
    state.bridgeToken = $('bridge-token-input').value.trim();
    await saveSettings();
    toast('已保存，正在重连…');
    connectWS();
  };

  $('btn-export').onclick = exportBackup;
  $('btn-import').onclick = () => $('import-file').click();
  $('import-file').onchange = e => { if (e.target.files[0]) importBackup(e.target.files[0]); e.target.value = ''; };
}
async function toggleKey(varName) {
  const dev = curDevice(); if (!dev) return;
  const v = dev.variables.find(x => x.name === varName); if (!v) return;
  v.isKey = !v.isKey;
  await dbPut('devices', dev);
  renderAll();
}

/* ================= 启动 ================= */
boot().catch(err => {
  console.error(err);
  document.body.insertAdjacentHTML('beforeend', `<div style="position:fixed;inset:auto 12px 12px;background:#FCEBEB;color:#A32D2D;padding:12px;border-radius:12px;font-size:13px;z-index:999">本地存储初始化失败：${esc(err.message || err)}</div>`);
});
