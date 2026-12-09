/* Dify 桌面包装 PWA 的 Service Worker
 * 只缓存"壳"（index.html/manifest/图标），让断网时能打开并看到明确的离线提示。
 * Dify 的 /chat/* 是动态内容，绝不缓存、不伪造回答。 */
const CACHE = 'dify-desktop-v1';
const SHELL = ['./index.html', './manifest.webmanifest', 'icons/icon-192.png', 'icons/icon-512.png'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
      .then(() => self.clients.matchAll({ type: 'window' }))
      .then(cls => cls.forEach(c => c.navigate(c.url)))
  );
});

self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  // Dify 动态内容：直连，不缓存
  if (url.port === '8081' || url.pathname.includes('/chat/')) return;
  if (e.request.mode === 'navigate') {
    e.respondWith(fetch(e.request).then(r => {
      const copy = r.clone(); caches.open(CACHE).then(c => c.put('./index.html', copy)); return r;
    }).catch(() => caches.match('./index.html')));
    return;
  }
  e.respondWith(caches.match(e.request).then(hit => hit || fetch(e.request)));
});
