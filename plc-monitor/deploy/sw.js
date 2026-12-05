/* plc功能监控 — Service Worker：缓存应用外壳，保证离线可打开 */
const CACHE = 'plc-monitor-v25';
const SHELL = [
  '/', '/index.html', '/css/style.css', '/js/app.js', '/js/lib.js',
  '/js/motion-init.js',
  '/js/vendor/motion.js', '/js/vendor/lenis.min.js',
  '/js/vendor/number-flow.mjs', '/js/vendor/lite-D-JHjRWt.mjs', '/js/vendor/plugins.mjs',
  '/js/vendor/esm-env.mjs', '/js/vendor/esm-env-browser.mjs', '/js/vendor/esm-env-dev.mjs', '/js/vendor/esm-env-node.mjs',
  '/js/vendor/paper/shader-mount.js', '/js/vendor/paper/vertex-shader.js',
  '/js/vendor/paper/shader-sizing.js', '/js/vendor/paper/shader-utils.js',
  '/js/vendor/paper/shaders/mesh-gradient.js',
  '/manifest.webmanifest', '/icons/icon-192.png?v=9', '/icons/icon-512.png?v=9',
  '/icons/icon-192-maskable.png?v=9', '/icons/icon-512-maskable.png?v=9',
  '/icons/logo.png?v=1',
];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  /* /ws 与 /auth-check 不缓存：前者是 WebSocket，后者需实时返回 200/401 鉴权结果 */
  if (e.request.method !== 'GET' || url.pathname === '/ws' || url.pathname === '/auth-check' || url.protocol === 'ws:' || url.protocol === 'wss:') return;
  e.respondWith(
    caches.match(e.request, { ignoreSearch: true }).then(hit =>
      hit || fetch(e.request).then(resp => {
        const copy = resp.clone();
        caches.open(CACHE).then(c => c.put(e.request, copy)).catch(() => {});
        return resp;
      }).catch(() => caches.match('/index.html'))
    )
  );
});
