/* plc功能监控 — Service Worker：缓存应用外壳，保证离线可打开 */
const CACHE = 'plc-monitor-v27';
const SHELL = [
  '/', '/index.html', '/css/style.css', '/js/app.js', '/js/lib.js',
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
  /* /ws、/auth-check、/api/* 不缓存：WS 是长连接；鉴权与确认/静音状态必须实时 */
  if (e.request.method !== 'GET' || url.pathname === '/ws' || url.pathname === '/auth-check'
      || url.pathname.startsWith('/api/') || url.protocol === 'ws:' || url.protocol === 'wss:') return;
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
