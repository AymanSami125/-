const CACHE = 'tadakhul-v28';
const FONTS = 'tadakhul-fonts';
const SHELL = ['./', 'index.html', 'manifest.json', 'icon-192.png', 'icon-512.png', 'ddinter.json'];
const OPTIONAL = ['labels.json', 'pregnancy.json', 'lactmed.json', 'tadakhul_dailymed.json'];
const FONT_HOSTS = ['fonts.googleapis.com', 'fonts.gstatic.com'];

self.addEventListener('install', e => {
  // ملفات البيانات الاختيارية تُخزَّن عند التثبيت أيضاً (إن وُجدت) حتى يعمل التطبيق بدون إنترنت من أول مرة
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL).then(() => Promise.all(OPTIONAL.map(f => c.add(f).catch(() => {}))))).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE && k !== FONTS).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET') return;
  // الخطوط: من الكاش فوراً ثم تُحدَّث في الخلفية، فتعمل بدون إنترنت بعد أول تحميل
  if (FONT_HOSTS.includes(u.hostname)) {
    e.respondWith(caches.open(FONTS).then(c => c.match(e.request).then(hit => {
      const net = fetch(e.request).then(r => { if (r.ok || r.type === 'opaque') c.put(e.request, r.clone()); return r; }).catch(() => hit);
      return hit || net;
    })));
    return;
  }
  // طلبات DailyMed/openFDA وغيرها من خارج التطبيق تمرّ مباشرة بدون تخزين
  if (u.origin !== self.location.origin) return;
  // ملفات البيانات: نجلب الأحدث من الشبكة أولاً (حتى تظهر التحديثات فوراً)، وبدون إنترنت نستعمل المخزَّن
  if (u.pathname.endsWith('.json') && !u.pathname.endsWith('manifest.json')) {
    e.respondWith(fetch(e.request, { cache: 'no-cache' }).then(r => {
      if (r.ok) { const copy = r.clone(); caches.open(CACHE).then(c => c.put(e.request, copy)); }
      return r;
    }).catch(() => caches.match(e.request, { ignoreSearch: true })));
    return;
  }
  // صفحة التطبيق نفسها: الأحدث من الشبكة أولاً (حتى تصل كل تعديلات الشكل فوراً)، وبدون إنترنت تُفتح من الكاش
  if (e.request.mode === 'navigate' || u.pathname.endsWith('/') || u.pathname.endsWith('index.html')) {
    e.respondWith(fetch(e.request, { cache: 'no-cache' }).then(r => {
      if (r.ok) { const a = r.clone(), b = r.clone(); caches.open(CACHE).then(c => { c.put('index.html', a); c.put(e.request, b); }); }
      return r;
    }).catch(() => caches.match('index.html', { ignoreSearch: true }).then(h => h || caches.match('./'))));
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
