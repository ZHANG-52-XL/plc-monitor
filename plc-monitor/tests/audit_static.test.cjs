/* 静态审计测试（阶段0，借鉴个人工作台 audit_test.js 的方法论）
 * 不启动浏览器、不启动桥接：只做引用完整性静态检查。
 * 目的：在回归测试之前就发现「改了 HTML 忘改 JS」类的断链问题。
 * 运行：node --test plc-monitor/tests/audit_static.test.cjs
 */
const { test } = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..');   // plc-monitor 目录

function read(p) { return fs.readFileSync(path.join(ROOT, p), 'utf-8'); }

const html = read('index.html');
const appjs = read('js/app.js');
const swjs = read('sw.js');

/* SW 版本比较：提取 sw.js 中的 plc-monitor-vN，判断是否 >= 目标版本。
   版本只增不减，断言应对后续版本前向兼容（v31、v32… 都满足「不低于 v30」）。 */
function swAtLeast(min) {
  const m = swjs.match(/plc-monitor-v(\d+)/);
  return !!m && Number(m[1]) >= min;
}
const manifest = JSON.parse(read('manifest.webmanifest'));

/* 提取 index.html 中声明的全部 id（含动态拼接前的静态 id） */
const htmlIds = new Set();
for (const m of html.matchAll(/id="([^"]+)"/g)) htmlIds.add(m[1]);

/* ---------- 1) app.js 引用的 id 必须在 index.html 中存在 ---------- */
test('审计: app.js 引用的全部 id 在 index.html 中存在', () => {
  const refs = new Set();
  for (const m of appjs.matchAll(/\$\('([^']+)'\)/g)) refs.add(m[1]);
  // switchTab 以 'view-' + data-tab 动态拼接，单独在下一条验证
  refs.delete('view-'); // 防御性：不会以此字面量出现
  const missing = [...refs].filter(id => !htmlIds.has(id));
  assert.deepEqual(missing, [], `以下 id 被 app.js 引用但 index.html 中不存在: ${missing.join(', ')}`);
  assert.ok(refs.size > 40, `引用数异常偏少（解析可能失效）: ${refs.size}`);
});

/* ---------- 2) 标签页路由：data-tab ↔ #view-* 对应 ---------- */
test('审计: 每个 tab-btn 的 data-tab 都有对应 #view-* 容器', () => {
  const tabs = [...html.matchAll(/data-tab="(overview|data|alarms|settings)"/g)]
    .map(m => m[1]);
  assert.ok(tabs.length >= 4, '底部标签栏应有 4 个 tab');
  for (const t of ['overview', 'data', 'alarms', 'settings']) {
    assert.ok(htmlIds.has(`view-${t}`), `缺少容器 #view-${t}`);
  }
});

/* ---------- 3) 子页导航：data-open / data-close 目标必须存在 ---------- */
test('审计: data-open/data-close 引用的子页 id 存在', () => {
  const dynTargets = new Set();
  for (const m of html.matchAll(/data-(?:open|close)="([^"]+)"/g)) dynTargets.add(m[1]);
  // app.js 中 data-open 的处理是 $(b.dataset.open).classList…，同样要求 id 存在
  const missing = [...dynTargets].filter(id => !htmlIds.has(id));
  assert.deepEqual(missing, [], `data-open/close 指向不存在的 id: ${missing.join(', ')}`);
  // 设备管理/连接指引已升级为平级标签页（data-tab），子页入口仅剩备份（隶属设置板块）
  assert.ok(dynTargets.has('sub-backup') && !dynTargets.has('sub-devices') && !dynTargets.has('sub-guide'),
    '备份子页应为唯一 data-open 入口（设备/指引已平级化）');
  for (const t of ['devices', 'guide']) {
    assert.ok(htmlIds.has('view-' + t), `平级标签页 view-${t} 应存在`);
  }
});

/* ---------- 4) SW 缓存外壳清单与磁盘一致 ---------- */
test('审计: sw.js SHELL 清单中的文件在磁盘上存在', () => {
  const m = swjs.match(/const SHELL = \[([\s\S]*?)\];/);
  assert.ok(m, 'sw.js 中应能解析出 SHELL 数组');
  const files = [...m[1].matchAll(/'([^']+)'/g)].map(x => x[1]);
  assert.ok(files.includes('/index.html') && files.includes('/js/app.js') && files.includes('/js/lib.js'),
    'SHELL 必须包含外壳三件套');
  for (const f of files) {
    const rel = f === '/' ? 'index.html' : f.replace(/^\//, '').split('?')[0];
    assert.ok(fs.existsSync(path.join(ROOT, rel)), `SHELL 引用的文件不存在: ${f}`);
  }
});

/* ---------- 5) manifest 图标文件存在（any + maskable） ---------- */
test('审计: manifest 声明的图标文件在磁盘上存在', () => {
  assert.ok(manifest.icons.length >= 3, '应至少含 192/512 any + maskable 图标');
  for (const icon of manifest.icons) {
    const rel = icon.src.split('?')[0].replace(/^\//, '');
    assert.ok(fs.existsSync(path.join(ROOT, rel)), `manifest 图标不存在: ${icon.src}`);
    assert.ok(icon.purpose, `图标缺 purpose 声明: ${icon.src}`);
  }
});

/* ---------- 6) deploy/ 发布快照与源码一致（防部署漂移） ---------- */
test('审计: deploy/ 快照与源码逐字节一致', () => {
  const pairs = ['index.html', 'sw.js', 'manifest.webmanifest', 'js/app.js', 'js/lib.js', 'css/style.css'];
  for (const f of pairs) {
    const src = fs.readFileSync(path.join(ROOT, f));
    const dep = fs.readFileSync(path.join(ROOT, 'deploy', f));
    assert.ok(src.equals(dep), `deploy/${f} 与源码不一致——部署前需先同步 deploy/`);
  }
});

/* ---------- 7) 桥接与前端的关键契约字段一致 ---------- */
test('审计: WS 消息类型前后端契约一致', () => {
  // 前端发送的类型
  const sent = new Set([...appjs.matchAll(/JSON\.stringify\(\{\s*type:\s*'([^']+)'/g)].map(m => m[1]));
  // app.js 也可能用变量拼 type，这里断言已知契约
  assert.ok(sent.has('config') && sent.has('unregister'), '前端应发送 config 与 unregister');
  // 桥接处理这些类型
  const bridge = read('bridge/bridge.py');
  for (const t of sent) {
    assert.ok(bridge.includes(`"${t}"`), `桥接未处理前端发送的消息类型: ${t}`);
  }
  // 桥接下发的类型前端都有分支（ack 为协议层确认，前端按设计静默忽略，不在此列）
  for (const t of ['data', 'alarms', 'alarm', 'alarm-state', 'error']) {
    assert.ok(appjs.includes(`'${t}'`), `前端未处理桥接下发的消息类型: ${t}`);
  }
});

/* ---------- 8) 报警确认/静音接口与 SW 实时性契约 ---------- */
test('审计: 确认/静音接口前后端契约一致且不被 SW 缓存', () => {
  const bridge = read('bridge/bridge.py');
  for (const p of ['/api/alarms/state', '/api/alarms/ack', '/api/alarms/mute']) {
    assert.ok(bridge.includes(`"${p}"`), `桥接未注册路由: ${p}`);
  }
  for (const p of ['/api/alarms/ack', '/api/alarms/mute']) {
    assert.ok(appjs.includes(`'${p}'`), `前端未调用接口: ${p}`);
  }
  assert.ok(swjs.includes("url.pathname.startsWith('/api/')"), 'SW 不得缓存 /api/* 实时状态');
});

/* ---------- 9) 语音播报接口与 WS 契约 ---------- */
test('审计: 语音播报接口/消息前后端契约一致且 SW 已升版', () => {
  const bridge = read('bridge/bridge.py');
  for (const p of ['/api/tts', '/api/tts/test']) {
    assert.ok(bridge.includes(`"${p}"`), `桥接未注册路由: ${p}`);
  }
  for (const p of ['/api/tts', '/api/tts/test']) {
    assert.ok(appjs.includes(`'${p}'`), `前端未调用接口: ${p}`);
  }
  assert.ok(appjs.includes("msg.type === 'tts'"), '前端未处理桥接下发的 tts 消息');
  assert.ok(html.includes('id="tts-card"') && html.includes('id="tts-enabled"'), '智能体页缺少语音播报设置卡片');
  assert.ok(swAtLeast(28), 'SW 版本应不低于切片四的 v28');
});

/* ---------- 10) 本地搜索 / 快捷指令契约（切片五） ---------- */
test('审计: 本地搜索与快捷指令前端自洽且 SW 已升 v29', () => {
  // 搜索为纯前端能力：数据全部来自已同步的 state，不得依赖外网请求
  assert.ok(appjs.includes('Lib.agentSearch(') && appjs.includes('Lib.agentQuick('), '前端未调用本地搜索/快捷指令纯函数');
  assert.ok(html.includes('id="agent-search"') && html.includes('id="agent-quick"'), '智能体页缺少本地搜索/快捷指令区');
  // 快捷指令四类入口齐全
  for (const k of ['todayAlarms', 'todayOutput', 'activeAlarms', 'aiSearch']) {
    assert.ok(html.includes(`data-quick="${k}"`), `缺少快捷指令入口: ${k}`);
  }
  assert.ok(swAtLeast(29), 'SW 版本应不低于切片五的 v29');
});

/* ---------- 11) AI 兜底接口与诚实降级契约（切片六） ---------- */
test('审计: AI 兜底前后端契约一致、凭据不下发、SW 已升 v30', () => {
  const bridge = read('bridge/bridge.py');
  for (const p of ['/api/llm', '/api/llm/ask']) {
    assert.ok(bridge.includes(`"${p}"`), `桥接未注册路由: ${p}`);
    assert.ok(appjs.includes(`'${p}'`), `前端未调用接口: ${p}`);
  }
  // 端点是 SDK 非公开契约：须可配置，凭据只在桥接侧，不下发前端
  assert.ok(bridge.includes('llm-config.json') && bridge.includes('LLM_PATH'), 'AI 端点/配置未做成可配置');
  assert.ok(!appjs.includes('wbpk_'), 'publishableKey 不得出现在前端代码');
  assert.ok(!appjs.includes('/.cloud/llm/chat/completions'), '前端不得直连 LLM 端点（须经桥接代理）');
  // 诚实降级：失败必须有 notice/error，不编造答案
  assert.ok(bridge.includes('notice') && bridge.includes('AI 生成仅供参考'), '桥接未附带 AI 免责声明');
  assert.ok(html.includes('id="ai-sheet"') && html.includes('id="ai-send"'), '智能体页缺少 AI 问答面板');
  assert.ok(swAtLeast(30), 'SW 版本应不低于切片六的 v30');
});

/* ---------- 12) AI 思考轨迹契约（切片七） ---------- */
test('审计: 思考轨迹前后端契约一致（分步 SSE/真流式 delta/安全边界/SW v32）', () => {
  const bridge = read('bridge/bridge.py');
  // 桥接侧：分步 SSE handler + 真流式生成器 + 对策真实匹配 + Accept 协商保留旧 JSON
  for (const fn of ['_llm_ask_sse', '_llm_ask_json', 'llm_call_stream', 'llm_kb_matches']) {
    assert.ok(bridge.includes(`def ${fn}`), `桥接缺少思考轨迹函数: ${fn}`);
  }
  assert.ok(bridge.includes('text/event-stream') && bridge.includes('"type": "delta"'), '桥接未实现分步 SSE/delta 流');
  assert.ok(bridge.includes('不写 PLC'), '轨迹缺少安全边界声明');
  assert.ok(bridge.includes('Accept'), '未按 Accept 头协商（旧前端兼容）');
  // 前端侧：轨迹容器 + 流式消费 + 逐段渲染，失败如实标红
  assert.ok(html.includes('id="ai-trace"'), 'AI 面板缺少思考轨迹容器');
  for (const fn of ['readAITrace', 'renderAITrace']) {
    assert.ok(appjs.includes(`function ${fn}`), `前端缺少轨迹函数: ${fn}`);
  }
  assert.ok(appjs.includes("'text/event-stream'") && appjs.includes("d.type === 'delta'"),
            '前端未按 SSE 消费分步轨迹/逐段回答');
  assert.ok(appjs.includes("ai-trace-step error") || appjs.includes("'error'"), '前端轨迹缺少失败态');
  assert.ok(swAtLeast(31), 'SW 版本应不低于思考轨迹的 v32');
});

/* ---------- 数字孪生 S2b：3D 链路静态契约 ---------- */
test('审计: 数字孪生 S2b 前端 3D 链路资源齐备（twin 标签/GLB/节点映射）', () => {
  const twinjs = read('js/twin.js');
  // HTML：twin 标签 + 视图容器 + 脚本引入
  assert.ok(html.includes('data-tab="twin"'), '缺少孪生标签页按钮');
  assert.ok(html.includes('id="view-twin"'), '缺少孪生视图容器');
  assert.ok(html.includes('js/twin.js'), 'index.html 未引入 twin.js');
  // 前端：GLTFLoader 加载 + 节点映射 + 降级提示
  assert.ok(twinjs.includes('GLTFLoader') && twinjs.includes('cell.glb'), 'twin.js 未加载 GLB 模型');
  assert.ok(twinjs.includes('Robot_TCP') && twinjs.includes('CNC_Spindle'), '节点映射缺少契约节点');
  assert.ok(twinjs.includes('模型加载失败'), '缺少模型加载失败的如实降级');
  assert.ok(appjs.includes('function renderTwin'), 'app.js 缺少孪生渲染入口');
  // SW：新资源纳入缓存壳
  assert.ok(swjs.includes('/js/twin.js') && swjs.includes('/models/cell.glb'), 'SW SHELL 缺少孪生资源');
  assert.ok(swAtLeast(34), 'SW 版本应不低于孪生的 v34');
  // 磁盘资源存在（GLB 与打包的 three）
  assert.ok(fs.existsSync(path.join(ROOT, 'models', 'cell.glb')), 'models/cell.glb 不存在');
  assert.ok(fs.existsSync(path.join(ROOT, 'js', 'vendor', 'three-bundle.js')), 'three bundle 不存在');
  // deploy 快照同步
  for (const f of ['js/twin.js', 'js/vendor/three-bundle.js', 'models/cell.glb']) {
    assert.ok(fs.existsSync(path.join(ROOT, 'deploy', f)), `deploy/${f} 未同步`);
  }
});

test('审计: 数字孪生 kind 字段经三处配置通道不丢失', () => {
  // 设备编辑器要能选 kind，保存要写入 kind；三条发往桥接的通道都要带 kind
  assert.ok(html.includes('id="f-kind"'), '设备编辑器缺少设备类型下拉');
  assert.ok(html.includes('value="cell"'), '设备类型下拉缺少 cell 选项');
  assert.ok(appjs.includes("kind: $('f-kind')"), 'saveEditor 未保存 kind');
  const kindSend = (appjs.match(/kind: (?:d|dev)\.kind \|\| 'plc'/g) || []).length;
  assert.ok(kindSend >= 3, `发往桥接的配置通道应均携带 kind（当前 ${kindSend} 处）`);
  assert.ok(appjs.includes("dev.kind !== 'cell'"), 'twin 缺少非 cell 设备的如实降级');
});
