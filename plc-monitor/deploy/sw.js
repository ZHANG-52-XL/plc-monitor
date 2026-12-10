/* plc功能监控 — Service Worker：联网优先拿最新应用外壳，断网用缓存兜底 */
const CACHE = 'plc-monitor-v37';
const SHELL = [
  '/', '/index.html', '/css/style.css', '/js/app.js', '/js/lib.js',
  '/js/twin.js', '/js/vendor/three-bundle.js', '/models/cell.glb',
  '/manifest.webmanifest', '/icons/icon-192.png?v=9', '/icons/icon-512.png?v=9',
  '/icons/icon-192-maskable.png?v=9', '/icons/icon-512-maskable.png?v=9',
  '/icons/logo.png?v=1',
];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
      /* 新 SW 接管后让已打开页面重载一次：iPad 之前缓存旧 app.js（无智能体事件绑定），
         页面虽显示新版却点不动。自动重载一次即可拿 network-first 的最新 JS，无需用户手动刷两次。 */
      .then(() => self.clients.matchAll({ type: 'window', includeUncontrolled: true }))
      .then(clients => clients.forEach(c => { if (typeof c.reload === 'function') c.reload(); }))
  );
});
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  /* /ws、/auth-check、/api/* 不缓存：WS 是长连接；鉴权与确认/静音/AI 必须实时 */
  if (e.request.method !== 'GET' || url.pathname === '/ws' || url.pathname === '/auth-check'
      || url.pathname.startsWith('/api/') || url.protocol === 'ws:' || url.protocol === 'wss:') return;
  /* 静态资源网络优先： iPad/手机每次打开都取最新 index/app.js/lib.js，
     彻底避免「界面是新版、JS 是旧版导致点击无反应」。断网时回退缓存，离线仍可打开。 */
  e.respondWith(
    fetch(e.request).then(resp => {
      if (resp && resp.ok) {
        const copy = resp.clone();
        caches.open(CACHE).then(c => c.put(e.request, copy)).catch(() => {});
      }
      return resp;
    }).catch(() => caches.match(e.request, { ignoreSearch: true })
      .then(hit => hit || caches.match('/index.html')))
  );
});
