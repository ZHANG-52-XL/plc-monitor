/* 纯逻辑单元测试（阶段1） — Node 内置 test runner
 * 运行：node --test plc-monitor/tests/
 * 独立运行，不触碰任何浏览器存储。
 */
const { test } = require('node:test');
const assert = require('node:assert');
const Lib = require('../js/lib.js');

/* ---------- 数值显示规则 ---------- */
test('fmtNum: 整数直接显示', () => {
  assert.equal(Lib.fmtNum(128), '128');
  assert.equal(Lib.fmtNum(0), '0');
  assert.equal(Lib.fmtNum(-5), '-5');
});
test('fmtNum: 小数保留 2 位去无效 0', () => {
  assert.equal(Lib.fmtNum(35.567), '35.57');
  assert.equal(Lib.fmtNum(35.500), '35.5');
  assert.equal(Lib.fmtNum(35.0), '35');
});
test('fmtNum: 绝对值 ≥1000 不显示小数', () => {
  assert.equal(Lib.fmtNum(1450.67), '1451');
  assert.equal(Lib.fmtNum(1234.12), '1234');
  assert.equal(Lib.fmtNum(-2000.5), '-2001');
});
test('fmtNum: 非数字与非法值', () => {
  assert.equal(Lib.fmtNum(undefined), 'undefined');
  assert.equal(Lib.fmtNum(null), 'null');
  assert.equal(Lib.fmtNum(NaN), '--');
  assert.equal(Lib.fmtNum(Infinity), '--');
});

/* ---------- 地址与单位 ---------- */
test('addrText: Bool 带位号', () => {
  assert.equal(Lib.addrText({ db: 10, offset: 2, type: 'Bool', bit: 7 }), 'DB10.DBB2.7');
});
test('addrText: 非 Bool 不带位号', () => {
  assert.equal(Lib.addrText({ db: 10, offset: 0, type: 'Real' }), 'DB10.DBB0');
});

/* ---------- 报警时长 ---------- */
test('durText: 分段显示', () => {
  assert.equal(Lib.durText(45 * 1000), '45 秒');
  assert.equal(Lib.durText(90 * 1000), '1 分 30 秒');
  assert.equal(Lib.durText((2 * 3600 + 15 * 60) * 1000), '2 时 15 分');
});

/* ---------- 历史分组（日期倒序） ---------- */
test('groupAlarmsByDay: 按日分组并倒序', () => {
  const groups = Lib.groupAlarmsByDay([
    { triggeredAt: new Date('2026-11-27T10:00:00').getTime(), name: 'a' },
    { triggeredAt: new Date('2026-11-26T09:00:00').getTime(), name: 'b' },
    { triggeredAt: new Date('2026-11-27T11:00:00').getTime(), name: 'c' },
  ]);
  assert.equal(groups.length, 2);
  assert.ok(groups[0].day.startsWith('2026年11月27日'));
  assert.equal(groups[0].items.length, 2);
  assert.equal(groups[1].items[0].name, 'b');
});

/* ---------- IP 校验 ---------- */
test('isValidIPv4: 合法地址', () => {
  assert.equal(Lib.isValidIPv4('192.168.0.1'), true);
  assert.equal(Lib.isValidIPv4('10.255.254.253'), true);
  assert.equal(Lib.isValidIPv4('0.0.0.0'), true);
});
test('isValidIPv4: 非法地址', () => {
  assert.equal(Lib.isValidIPv4('256.1.1.1'), false);
  assert.equal(Lib.isValidIPv4('192.168.0'), false);
  assert.equal(Lib.isValidIPv4('abc'), false);
  assert.equal(Lib.isValidIPv4('192.168.0.1.5'), false);
  assert.equal(Lib.isValidIPv4('192.168.01.1'), false); /* 前导 0 */
  assert.equal(Lib.isValidIPv4(''), false);
});

/* ---------- 设备校验 ---------- */
const goodDev = { name: '1号线', ip: '192.168.0.10', rack: 0, slot: 1, port: 102, interval: 2 };
test('validateDevice: 合法设备通过', () => {
  assert.equal(Lib.validateDevice(goodDev), null);
});
test('validateDevice: 各字段拦截', () => {
  assert.match(Lib.validateDevice({ ...goodDev, name: '  ' }) || '', /设备名称/);
  assert.match(Lib.validateDevice({ ...goodDev, ip: '999.1.1.1' }) || '', /IP/);
  assert.match(Lib.validateDevice({ ...goodDev, rack: -1 }) || '', /机架/);
  assert.match(Lib.validateDevice({ ...goodDev, port: 70000 }) || '', /端口/);
  assert.match(Lib.validateDevice({ ...goodDev, interval: 0 }) || '', /轮询间隔/);
  assert.match(Lib.validateDevice({ ...goodDev, interval: 61 }) || '', /轮询间隔/);
});

/* ---------- 变量校验 ---------- */
const goodVar = { name: '温度', type: 'Real', db: 1, offset: 0, bit: 0, unit: '℃' };
test('validateVariable: 合法变量通过', () => {
  assert.equal(Lib.validateVariable(goodVar, new Set()), null);
  assert.equal(Lib.validateVariable({ ...goodVar, type: 'Bool', bit: 7 }, new Set()), null);
  assert.equal(Lib.validateVariable({ ...goodVar, type: 'String', maxLen: 16 }, new Set()), null);
});
test('validateVariable: 空名/重名/位号超界/非法类型/单位超长', () => {
  assert.match(Lib.validateVariable({ ...goodVar, name: '' }, new Set()) || '', /变量名/);
  assert.match(Lib.validateVariable(goodVar, new Set(['温度'])) || '', /重复/);
  assert.match(Lib.validateVariable({ ...goodVar, type: 'Bool', bit: 8 }, new Set()) || '', /位号/);
  assert.match(Lib.validateVariable({ ...goodVar, type: 'Float' }, new Set()) || '', /类型/);
  assert.match(Lib.validateVariable({ ...goodVar, unit: '123456789' }, new Set()) || '', /单位/);
});

/* ---------- 桥接地址校验 ---------- */
test('validateBridgeUrl: 空=自动，非空须 ws://', () => {
  assert.equal(Lib.validateBridgeUrl(''), null);
  assert.equal(Lib.validateBridgeUrl('ws://192.168.0.5:8080/ws'), null);
  assert.equal(Lib.validateBridgeUrl('wss://example.com/ws'), null);
  assert.match(Lib.validateBridgeUrl('http://x') || '', /ws:\/\//);
  assert.match(Lib.validateBridgeUrl('192.168.0.5') || '', /ws:\/\//);
});

/* ---------- 桥接访问口令 ---------- */
test('wsTokenUrl: 空口令原样返回', () => {
  assert.equal(Lib.wsTokenUrl('ws://192.168.0.5:8080/ws', ''), 'ws://192.168.0.5:8080/ws');
  assert.equal(Lib.wsTokenUrl('ws://192.168.0.5:8080/ws', null), 'ws://192.168.0.5:8080/ws');
});
test('wsTokenUrl: 追加 token 并做 URL 编码', () => {
  assert.equal(Lib.wsTokenUrl('ws://h/ws', 'abc123'), 'ws://h/ws?token=abc123');
  assert.equal(Lib.wsTokenUrl('ws://h/ws?a=1', 'abc123'), 'ws://h/ws?a=1&token=abc123');
  assert.equal(Lib.wsTokenUrl('ws://h/ws', 'a b&c'), 'ws://h/ws?token=a%20b%26c');
});
test('authUrlFromBase: 由 WS 地址推导 HTTP auth-check 地址', () => {
  assert.equal(Lib.authUrlFromBase('ws://192.168.0.5:8080/ws', 'http://else'), 'http://192.168.0.5:8080/auth-check');
  assert.equal(Lib.authUrlFromBase('wss://example.com', 'http://else'), 'https://example.com/auth-check');
});
test('authUrlFromBase: 空地址与非法地址回退同源', () => {
  assert.equal(Lib.authUrlFromBase('', 'http://192.168.0.8:8080'), 'http://192.168.0.8:8080/auth-check');
  assert.equal(Lib.authUrlFromBase('not a url', 'http://192.168.0.8:8080'), 'http://192.168.0.8:8080/auth-check');
});

/* ---------- 桥接地址规范化（Tailscale 远程） ---------- */
test('normalizeBridgeBase: 空输入返回空串（同源连接）', () => {
  assert.equal(Lib.normalizeBridgeBase('', true), '');
  assert.equal(Lib.normalizeBridgeBase(null, false), '');
  assert.equal(Lib.normalizeBridgeBase('   ', true), '');
});
test('normalizeBridgeBase: ws/wss 原样保留（去尾斜杠）', () => {
  assert.equal(Lib.normalizeBridgeBase('ws://192.168.0.5:8080', false), 'ws://192.168.0.5:8080');
  assert.equal(Lib.normalizeBridgeBase('wss://pc.tail123.ts.net/', true), 'wss://pc.tail123.ts.net');
  assert.equal(Lib.normalizeBridgeBase('WS://H:8080///', false), 'WS://H:8080');
});
test('normalizeBridgeBase: http(s) 自动转 ws(s)（Tailscale serve 打印 https 地址可直接粘贴）', () => {
  assert.equal(Lib.normalizeBridgeBase('https://pc.tail123.ts.net', true), 'wss://pc.tail123.ts.net');
  assert.equal(Lib.normalizeBridgeBase('http://192.168.0.5:8080', false), 'ws://192.168.0.5:8080');
});
test('kbHttpBase: ws/wss/http(s) 统一转 http 基址（对策库接口用）', () => {
  assert.equal(Lib.kbHttpBase('ws://192.168.0.5:8080/ws', 'http://o'), 'http://192.168.0.5:8080');
  assert.equal(Lib.kbHttpBase('wss://pc.tail123.ts.net', 'http://o'), 'https://pc.tail123.ts.net');
  assert.equal(Lib.kbHttpBase('https://pc.tail123.ts.net', 'http://o'), 'https://pc.tail123.ts.net');
  assert.equal(Lib.kbHttpBase('', 'http://192.168.0.8:8080'), 'http://192.168.0.8:8080');
  assert.equal(Lib.kbHttpBase('not a url', 'http://o'), 'http://o');
});
test('kbRemaining: 编辑令牌剩余时间文案', () => {
  const now = Date.now();
  assert.equal(Lib.kbRemaining(now - 1, now), '');
  assert.equal(Lib.kbRemaining(now, now), '');
  assert.equal(Lib.kbRemaining(now + 30 * 60000, now), '30 分钟');
  assert.equal(Lib.kbRemaining(now + 90 * 60000, now), '1 小时 30 分');
  assert.equal(Lib.kbRemaining(now + 120 * 60000, now), '2 小时');
});
test('alarmKey: 活跃报警键带 kind，缺省 bool', () => {
  assert.equal(Lib.alarmKey({ deviceId: 'd1', name: '温度', kind: 'high' }), 'd1:温度:high');
  assert.equal(Lib.alarmKey({ deviceId: 'd1', name: '温度' }), 'd1:温度:bool');
  assert.equal(Lib.alarmKey({ deviceId: 'd1', name: '温度', kind: 'stall' }), 'd1:温度:stall');
});
test('alarmKindText: 类别文案', () => {
  assert.equal(Lib.alarmKindText('bool'), '报警位');
  assert.equal(Lib.alarmKindText('high'), '超上限');
  assert.equal(Lib.alarmKindText('low'), '低于下限');
  assert.equal(Lib.alarmKindText('stall'), '计数中断');
  assert.equal(Lib.alarmKindText(undefined), '报警位');
  assert.equal(Lib.alarmKindText('unknown-x'), '报警');
});
test('normalizeBridgeBase: 纯主机/IP 按页面协议补全 scheme', () => {
  assert.equal(Lib.normalizeBridgeBase('192.168.0.5:8080', false), 'ws://192.168.0.5:8080');
  assert.equal(Lib.normalizeBridgeBase('192.168.0.5:8080', true), 'wss://192.168.0.5:8080');
  assert.equal(Lib.normalizeBridgeBase('pc.tail123.ts.net', true), 'wss://pc.tail123.ts.net');
});
test('normalizeBridgeBase: 保存值与 wsUrl 幂等（二次规范化不变形）', () => {
  const once = Lib.normalizeBridgeBase('https://pc.tail123.ts.net/', true);
  assert.equal(Lib.normalizeBridgeBase(once, true), once);
  const once2 = Lib.normalizeBridgeBase('192.168.0.5:8080', false);
  assert.equal(Lib.normalizeBridgeBase(once2, false), once2);
});

/* ---------- 在线状态细分 ---------- */
test('statusView: WS 在线 → 在线 / PLC 异常', () => {
  assert.deepEqual(Lib.statusView({ ws: 'online', authDenied: false, unreachable: false, browserOffline: false, plcError: false }),
    { label: '在线', cls: 'online' });
  assert.deepEqual(Lib.statusView({ ws: 'online', authDenied: false, unreachable: false, browserOffline: false, plcError: true }),
    { label: 'PLC 异常', cls: 'warn' });
});
test('statusView: 重连中与连接失败', () => {
  assert.deepEqual(Lib.statusView({ ws: 'connecting', authDenied: false, unreachable: false, browserOffline: false, plcError: false }),
    { label: '重连中', cls: 'connecting' });
  assert.deepEqual(Lib.statusView({ ws: 'error', authDenied: false, unreachable: false, browserOffline: false, plcError: false }),
    { label: '连接失败', cls: 'error' });
});
test('statusView: WS 断开 + 口令被拒 → 口令错误优先于网络判定', () => {
  assert.deepEqual(Lib.statusView({ ws: 'offline', authDenied: true, unreachable: false, browserOffline: false, plcError: false }),
    { label: '口令错误', cls: 'error' });
});
test('statusView: WS 断开 + 电脑不可达 → 按浏览器联网状态细分', () => {
  assert.deepEqual(Lib.statusView({ ws: 'offline', authDenied: false, unreachable: true, browserOffline: false, plcError: false }),
    { label: '桥接未响应', cls: 'error' });
  assert.deepEqual(Lib.statusView({ ws: 'offline', authDenied: false, unreachable: true, browserOffline: true, plcError: false }),
    { label: '网络不通', cls: 'error' });
});
test('statusView: WS 断开 + 可达/未知 → 未连接', () => {
  assert.deepEqual(Lib.statusView({ ws: 'offline', authDenied: false, unreachable: false, browserOffline: false, plcError: false }),
    { label: '未连接', cls: 'offline' });
  assert.deepEqual(Lib.statusView({ ws: 'idle', authDenied: false, unreachable: false, browserOffline: false, plcError: false }),
    { label: '未连接', cls: 'offline' });
});

/* ---------- 备份提醒 ---------- */
test('backupDue: 无数据不提醒（即使从未导出）', () => {
  assert.equal(Lib.backupDue(0, Date.now(), false), false);
});
test('backupDue: 有数据 + 从未导出 → 提醒', () => {
  assert.equal(Lib.backupDue(0, Date.now(), true), true);
});
test('backupDue: 30 天阈值边界（29 天不提醒 / 31 天提醒）', () => {
  const now = 1_800_000_000_000;
  assert.equal(Lib.backupDue(now - 29 * 86400000, now, true), false);
  assert.equal(Lib.backupDue(now - 31 * 86400000, now, true), true);
  assert.equal(Lib.backupDue(now - 30 * 86400000 - 1000, now, true), true);
});

/* ---------- 报警确认 / 静音（切片三） ---------- */
test('alarmMuted: 单条限时静音 / 直到恢复 / 全局静音', () => {
  const now = 1_800_000_000_000;
  assert.equal(Lib.alarmMuted({ mutedUntil: 0 }, now, 0), false);
  assert.equal(Lib.alarmMuted({ mutedUntil: now + 60000 }, now, 0), true);
  assert.equal(Lib.alarmMuted({ mutedUntil: now - 1 }, now, 0), false);
  assert.equal(Lib.alarmMuted({ mutedUntil: -1 }, now, 0), true);
  assert.equal(Lib.alarmMuted({ mutedUntil: 0 }, now, -1), true);
  assert.equal(Lib.alarmMuted({ mutedUntil: 0 }, now, now + 60000), true);
  assert.equal(Lib.alarmMuted({ mutedUntil: 0 }, now, now - 1), false);
});
test('muteRemainText: 直到恢复/手动解除、剩余分钟与到期', () => {
  const now = 1_800_000_000_000;
  assert.equal(Lib.muteRemainText(-1, now, false), '直到恢复');
  assert.equal(Lib.muteRemainText(-1, now, true), '直到手动解除');
  assert.equal(Lib.muteRemainText(now + 30 * 60000, now), '剩余 30 分钟');
  assert.equal(Lib.muteRemainText(now + 1000, now), '即将结束');
  assert.equal(Lib.muteRemainText(now - 1, now), '');
});
test('normalizeMuteMinutes: 0/-1/1..1440 合法，越界与非整数拒绝', () => {
  assert.equal(Lib.normalizeMuteMinutes(0), 0);
  assert.equal(Lib.normalizeMuteMinutes('-1'), -1);
  assert.equal(Lib.normalizeMuteMinutes(30), 30);
  assert.equal(Lib.normalizeMuteMinutes(1440), 1440);
  assert.equal(Lib.normalizeMuteMinutes(1441), null);
  assert.equal(Lib.normalizeMuteMinutes(0.5), null);
  assert.equal(Lib.normalizeMuteMinutes('abc'), null);
});
test('applyAlarmPatch: 较新补丁覆盖，旧补丁不回退，缺省字段保留', () => {
  const rec = { id: 'a1', opAt: 100, ackAt: 100, ackBy: '值班', mutedUntil: 0 };
  const newer = Lib.applyAlarmPatch(rec, { id: 'a1', opAt: 200, ackAt: 0, ackBy: '', mutedUntil: -1 });
  assert.equal(newer.ackAt, 0);
  assert.equal(newer.ackBy, '');
  assert.equal(newer.mutedUntil, -1);
  assert.equal(rec.ackAt, 100, '原记录不被就地修改（避免脏数据）');
  const older = Lib.applyAlarmPatch(newer, { id: 'a1', opAt: 150, ackAt: 150, ackBy: '旧' });
  assert.equal(older, newer, '旧补丁整包忽略');
  const partial = Lib.applyAlarmPatch(newer, { id: 'a1', opAt: 300, mutedUntil: 0 });
  assert.equal(partial.ackAt, 0, '补丁未携带的字段保持原值');
  assert.equal(partial.mutedUntil, 0);
});

/* ---------- 本地搜索 / 快捷指令（切片五） ---------- */
test('agentSearch: 四类结果分组、关键词大小写不敏感、空词返回空', () => {
  const data = {
    kbItems: [{ id: 'k1', title: '急停按钮触发', category: '设备状态', steps: '1. 顺时针旋出急停' }],
    alarms: [{ id: 'a1', name: '炉温', deviceName: '1号机', kind: 'high', triggeredAt: 1, restoredAt: 0 }],
    devices: [{ id: 'd1', name: '1号机', ip: '192.168.0.1', rack: 0, variables: [{ name: '产量计数', type: 'Int', db: 1, offset: 0, unit: '' }] }],
    snapshot: { d1: { values: { '产量计数': 128 } } },
  };
  assert.deepEqual(Lib.agentSearch('', data), []);
  assert.deepEqual(Lib.agentSearch('  ', data), []);
  const r = Lib.agentSearch('急停', data);
  assert.equal(r.length, 1); assert.equal(r[0].type, 'kb'); assert.equal(r[0].id, 'k1');
  const upper = Lib.agentSearch('炉温', data);
  assert.ok(upper.some(x => x.type === 'alarm'));
  const lower = Lib.agentSearch('炉温'.toLowerCase(), data);
  assert.equal(lower.length, upper.length);
  const dev = Lib.agentSearch('192.168', data);
  assert.ok(dev.some(x => x.type === 'device'));
  const v = Lib.agentSearch('产量', data);
  assert.ok(v.some(x => x.type === 'variable' && x.hint.includes('128')));
  // 结果按类型排序：kb→alarm→device→variable
  const all = Lib.agentSearch('机', { ...data, kbItems: [{ id: 'k2', title: '2号机停机', steps: '' }] });
  const order = { kb: 0, alarm: 1, device: 2, variable: 3 };
  for (let i = 1; i < all.length; i++) assert.ok(order[all[i - 1].type] <= order[all[i].type]);
});

test('agentSearch: 每组限流不超上限', () => {
  const kbItems = Array.from({ length: 25 }, (_, i) => ({ id: 'k' + i, title: '温度' + i, steps: '' }));
  const r = Lib.agentSearch('温度', { kbItems }, 5);
  assert.equal(r.length, 5);
});

test('agentQuick: 今日报警按自然日统计且按类别聚合', () => {
  const now = new Date(2026, 11, 5, 14, 0, 0).getTime();
  const dayStart = new Date(2026, 11, 5, 0, 0, 0).getTime();
  const yesterday = dayStart - 1000;
  const d = { alarms: [
    { id: '1', name: 'a', kind: 'bool', triggeredAt: dayStart + 1000 },
    { id: '2', name: 'b', kind: 'bool', triggeredAt: dayStart + 2000, restoredAt: dayStart + 3000 },
    { id: '3', name: 'c', kind: 'stall', triggeredAt: yesterday },
  ] };
  const r = Lib.agentQuick('todayAlarms', d, now);
  assert.ok(r.summary.includes('今日共 2 条'));
  assert.ok(r.summary.includes('当前 1 条进行中'));
  assert.deepEqual(r.items.map(x => x.label), ['报警位', '计数中断'].filter(k => r.items.some(x => x.label === k)));
  assert.equal(r.action.tab, 'alarms');
});

test('agentQuick: 今日产量筛选计数类变量并读实时值', () => {
  const d = {
    devices: [{ id: 'd1', name: '1号机', variables: [
      { name: '产量计数', type: 'Int', db: 1, offset: 0, unit: '件' },
      { name: '炉温', type: 'Real', db: 1, offset: 4, unit: '℃' },
    ] }],
    currentDeviceId: 'd1',
    snapshot: { d1: { values: { '产量计数': 256, '炉温': 83.4 } } },
  };
  const r = Lib.agentQuick('todayOutput', d, 1000);
  assert.equal(r.items.length, 1);
  assert.equal(r.items[0].label, '产量计数');
  assert.equal(r.items[0].value, '256');
  assert.equal(r.action.tab, 'data');
  const none = Lib.agentQuick('todayOutput', { devices: [], currentDeviceId: null }, 1000);
  assert.equal(none.items.length, 0);
});

test('agentQuick: 当前报警状态聚合确认/静音/全局静音', () => {
  const now = 1_800_000_000_000;
  const d = {
    alarms: [
      { id: '1', name: 'a', kind: 'high', triggeredAt: now - 10000, ackAt: now - 5000 },
      { id: '2', name: 'b', kind: 'bool', triggeredAt: now - 9000, mutedUntil: now + 60000 },
      { id: '3', name: 'c', kind: 'bool', triggeredAt: now - 8000, restoredAt: now - 1000 },
    ],
    alarmGlobal: { muteUntil: 0 },
  };
  const r = Lib.agentQuick('activeAlarms', d, now);
  assert.ok(r.summary.includes('2 条进行中'));
  assert.ok(r.summary.includes('1 条已确认'));
  assert.ok(r.summary.includes('1 条静音中'));
  assert.ok(!r.summary.includes('全局静音'));
  const g = Lib.agentQuick('activeAlarms', { ...d, alarmGlobal: { muteUntil: -1 } }, now);
  assert.ok(g.summary.includes('全局静音'));
});

test('agentQuick: AI 入口打开问答面板且说明需联网启用', () => {
  const r = Lib.agentQuick('aiSearch', {}, 1000);
  assert.equal(r.action.tab, 'ai');
  assert.equal(r.action.label, '打开 AI 助手');
  assert.ok(r.summary.includes('联网并启用'));
  assert.equal(Lib.agentQuick('unknown', {}, 1000), null);
});

/* ---------- 报警聚合 #13（根因 → 连带） ---------- */
test('aggregateAlarms: 无根因时全部为独立报警', () => {
  const r = Lib.aggregateAlarms([
    { id: 'a', name: '气压低', triggeredAt: 1 },
    { id: 'b', name: '过热', triggeredAt: 2 },
  ]);
  assert.equal(r.groups.length, 0);
  assert.equal(r.loose.length, 2);
});
test('aggregateAlarms: 根因下挂连带，连带不再重复出现在独立列表', () => {
  const r = Lib.aggregateAlarms([
    { id: 'r', name: '急停', rootCause: true, triggeredAt: 3 },
    { id: 'd', name: '报警码', suppressed: true, rootAlarmId: 'r', triggeredAt: 2 },
    { id: 'l', name: '气压低', triggeredAt: 1 },
  ]);
  assert.equal(r.groups.length, 1);
  assert.equal(r.groups[0].root.id, 'r');
  assert.deepEqual(r.groups[0].items.map(a => a.id), ['d']);
  assert.deepEqual(r.loose.map(a => a.id), ['l']);
});
test('aggregateAlarms: 已恢复记录不参与聚合', () => {
  const r = Lib.aggregateAlarms([
    { id: 'r', name: '急停', rootCause: true, triggeredAt: 3 },
    { id: 'd', name: '报警码', suppressed: true, rootAlarmId: 'r', triggeredAt: 2, restoredAt: 9 },
  ]);
  assert.equal(r.groups.length, 1);
  assert.equal(r.groups[0].items.length, 0);
});
test('aggregateAlarms: 根因已不在活跃列表时孤儿降级为独立报警', () => {
  const r = Lib.aggregateAlarms([
    { id: 'd', name: '报警码', suppressed: true, rootAlarmId: 'gone', triggeredAt: 2 },
  ]);
  assert.equal(r.groups.length, 0);
  assert.deepEqual(r.loose.map(a => a.id), ['d']);
});
test('aggregateAlarms: 非法入参安全返回空结构', () => {
  for (const bad of [null, undefined, 'x', 3, {}]) {
    const r = Lib.aggregateAlarms(bad);
    assert.deepEqual(r, { groups: [], loose: [] });
  }
});
test('aggregateAlarms: 纯函数，不改入参', () => {
  const list = [
    { id: 'r', name: '急停', rootCause: true, triggeredAt: 3 },
    { id: 'd', name: '报警码', suppressed: true, rootAlarmId: 'r', triggeredAt: 2 },
  ];
  const snap = JSON.stringify(list);
  Lib.aggregateAlarms(list);
  assert.equal(JSON.stringify(list), snap);
});
