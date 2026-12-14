const CACHE = 'tadakhul-v22';
const SHELL = ['./', 'index.html', 'manifest.json', 'icon-192.png', 'icon-512.png', 'ddinter.json'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  // طلبات DailyMed/openFDA وغيرها من خارج التطبيق تمرّ مباشرة بدون تخزين
  if (e.request.method !== 'GET' || u.origin !== self.location.origin) return;
  // ملفات البيانات: نجلب الأحدث من الشبكة أولاً (حتى تظهر التحديثات فوراً)، وبدون إنترنت نستعمل المخزَّن
  if (u.pathname.endsWith('.json') && !u.pathname.endsWith('manifest.json')) {
    e.respondWith(fetch(e.request, { cache: 'no-cache' }).then(r => {
      if (r.ok) { const copy = r.clone(); caches.open(CACHE).then(c => c.put(e.request, copy)); }
      return r;
    }).catch(() => caches.match(e.request, { ignoreSearch: true })));
    return;
  }
  e.respondWith(
    caches.match(e.request, { ignoreSearch: true }).then(hit => hit || fetch(e.request).then(r => {
      const copy = r.clone();
      caches.open(CACHE).then(c => c.put(e.request, copy));
      return r;
    }).catch(() => caches.match('index.html')))
  );
});
