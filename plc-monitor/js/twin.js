/* plc功能监控 — 数字孪生 3D 视图（S2b）
 * 职责：加载 Blender 导出的 cell.glb，按节点名映射实时状态色。
 * 约束：只读渲染，不写设备；模型/数据缺失时如实提示，不伪造姿态。
 */
'use strict';

const Twin = (() => {
  let THREE = null;
  let GLTFLoader = null;
  let renderer = null;
  let scene = null;
  let camera = null;
  let model = null;
  let raf = 0;
  let ready = false;
  let loading = false;
  let lastValuesKey = '';
  let nodes = {};

  const MODEL_URL = '/models/cell.glb';
  const BUNDLE_URL = '/js/vendor/three-bundle.js';

  // 节点名 → 状态变量（与 TWIN_DESIGN_V1.md §4.2 契约一致）
  const STATUS_MAP = {
    'Robot_TCP': 'robot.step',
    'CNC_Door': 'cnc.running',
    'CNC_Spindle': 'cnc.running',
    'Rack_C1': 'vision.ok', 'Rack_C2': 'vision.ok',
    'Rack_C3': 'vision.ok', 'Rack_C4': 'vision.ok',
    'Rack_B1': 'vision.ok', 'Rack_B2': 'vision.ok',
    'Rack_B3': 'vision.ok', 'Rack_B4': 'vision.ok',
  };
  const COLOR_OK = 0x2e9e5b;
  const COLOR_WARN = 0xe08b2c;
  const COLOR_BAD = 0xd94838;
  const COLOR_IDLE = 0x8fa3b5;

  function msg(text, isError) {
    const el = document.getElementById('twin-msg');
    if (!el) return;
    el.textContent = text || '';
    el.hidden = !text;
    el.className = 'twin-msg' + (isError ? ' err' : '');
  }

  async function ensureThree() {
    if (THREE) return true;
    const m = await import(/* @vite-ignore */ BUNDLE_URL);
    THREE = m;
    GLTFLoader = m.GLTFLoader;
    return true;
  }

  function initScene(canvas) {
    if (renderer) return;
    renderer = new THREE.WebGLRenderer({ canvas, antialias: false, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0xf9fcfe, 1);
    scene = new THREE.Scene();
    camera = new THREE.PerspectiveCamera(45, 1, 0.1, 100);
    camera.position.set(2.6, 2.2, 3.4);
    camera.lookAt(0, 0.7, 0);
    scene.add(new THREE.AmbientLight(0xffffff, 2.0));
    const dir = new THREE.DirectionalLight(0xffffff, 1.2);
    dir.position.set(3, 5, 4);
    scene.add(dir);
    resize(canvas);
  }

  function resize(canvas) {
    if (!renderer || !canvas) return;
    const w = canvas.clientWidth || 640;
    const h = canvas.clientHeight || 360;
    if (canvas.width !== w || canvas.height !== h) {
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    }
  }

  async function loadModel() {
    if (model || loading) return !!model;
    loading = true;
    try {
      const loader = new GLTFLoader();
      const gltf = await new Promise((resolve, reject) => {
        loader.load(MODEL_URL, resolve, undefined, reject);
      });
      model = gltf.scene;
      scene.add(model);
      model.traverse(o => { if (o.name) nodes[o.name] = o; });
      const names = ['Robot_Root', 'Robot_TCP', 'CNC_Door', 'CNC_Spindle', 'Rack_C1', 'Fence_Left'];
      const missing = names.filter(n => !nodes[n]);
      if (missing.length) msg('模型缺少节点：' + missing.join(', ') + '（状态映射不可用）', true);
      else msg('模型已加载，等待实时数据');
      ready = true;
      return true;
    } catch (e) {
      msg('模型加载失败：' + (e && e.message ? e.message : String(e)) + '（状态面板仍可用）', true);
      ready = false;
      return false;
    } finally {
      loading = false;
    }
  }

  function setColor(name, hex) {
    const obj = nodes[name];
    if (!obj) return;
    obj.traverse(o => {
      if (!o.isMesh || !o.material) return;
      const mats = Array.isArray(o.material) ? o.material : [o.material];
      mats.forEach(m => { if (m.color) m.color.setHex(hex); });
    });
  }

  function apply(values) {
    if (!ready) return;
    const step = values['robot.step'];
    const busy = values['robot.busy'];
    const running = values['cnc.running'];
    const ok = values['vision.ok'];

    // 机器人：按忙/闲着色；步号变化时高亮 TCP（不伪造关节姿态）
    setColor('Robot_TCP', busy === 1 ? COLOR_OK : COLOR_IDLE);
    if (typeof step === 'number') {
      setColor('Robot_Root', (step % 2 === 0) ? COLOR_OK : COLOR_WARN);
    }

    // CNC：运行/停止
    setColor('CNC_Spindle', running === 1 ? COLOR_OK : COLOR_IDLE);
    setColor('CNC_Door', running === 1 ? COLOR_IDLE : COLOR_WARN);

    // 料架：视觉 OK/NG
    const rackColor = ok === 1 ? COLOR_OK : (ok === 0 ? COLOR_BAD : COLOR_IDLE);
    for (let i = 1; i <= 4; i++) {
      setColor('Rack_C' + i, rackColor);
      setColor('Rack_B' + i, rackColor);
    }

    const panel = document.getElementById('twin-values');
    if (panel) {
      const lines = [];
      if (typeof step === 'number') lines.push('当前步号：' + step);
      if (busy !== undefined) lines.push('机器人：' + (busy === 1 ? '运行中' : '空闲'));
      if (running !== undefined) lines.push('机床：' + (running === 1 ? '加工中' : '停止'));
      if (ok !== undefined) lines.push('视觉：' + (ok === 1 ? 'OK' : 'NG'));
      if (!lines.length) lines.push('等待数据（未匹配到 robot.*/cnc.*/vision.* 变量）');
      panel.textContent = lines.join('\n');
    }
  }

  function loop(canvas) {
    cancelAnimationFrame(raf);
    const tick = () => {
      if (!document.getElementById('view-twin') || !document.getElementById('view-twin').classList.contains('active')) return;
      resize(canvas);
      renderer.render(scene, camera);
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
  }

  async function show(values) {
    const canvas = document.getElementById('twin-canvas');
    if (!canvas) return;
    try {
      if (!renderer) {
        await ensureThree();
        initScene(canvas);
        await loadModel();
        loop(canvas);
      }
      const data = values || {};
      const meaningful = Object.keys(data).some(k =>
        k.startsWith('robot.') || k.startsWith('cnc.') || k.startsWith('vision.'));
      // 无命名空间数据时保留上一次状态色（避免非 cell 设备的空快照覆盖已渲染状态）
      if (meaningful) {
        const key = JSON.stringify(data);
        if (key !== lastValuesKey) {
          lastValuesKey = key;
          apply(data);
        }
      } else if (!lastValuesKey) {
        apply({});
      }
    } catch (e) {
      msg('3D 初始化失败：' + (e && e.message ? e.message : String(e)), true);
    }
  }

  function stop() {
    cancelAnimationFrame(raf);
    raf = 0;
  }

  return { show, stop, STATUS_MAP };
})();
