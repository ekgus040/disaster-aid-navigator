// 재난지원 내비게이터 — 웹 푸시 알림(11.11.)·앱 설치(11.13.).
// 화면·판정은 캐시하지 않음(항상 최신 판정). 인터넷이 끊겼을 때 페이지 이동만 '연결 없음' 안내로 대신함.
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
const OFFLINE = `<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>재난지원 내비게이터</title><style>body{font-family:system-ui,sans-serif;background:#F2F4F6;color:#191F28;margin:0;padding:48px 24px;text-align:center}
img{border-radius:16px}h1{font-size:20px;margin:20px 0 8px}p{color:#6B7684;line-height:1.6;font-size:15px}button{margin-top:16px;padding:12px 20px;border:0;border-radius:12px;background:#1B64DA;color:#fff;font-size:16px;font-weight:700}</style></head>
<body><img src="/icon-192.png" width="72" height="72" alt=""><h1>인터넷에 연결되어 있지 않아요</h1>
<p>연결되면 다시 열어 주세요. 급한 피해 신고는 읍·면·동 행정복지센터나<br>국민재난안전포털(safekorea.go.kr)로 할 수 있어요.</p>
<button onclick="location.reload()">다시 시도</button></body></html>`;
self.addEventListener('install', e => { self.skipWaiting(); e.waitUntil(caches.open('nav-icon-v1').then(c => c.add('/icon-192.png')).catch(() => {})); });
self.addEventListener('fetch', e => {
  const r = e.request;
  if (r.method !== 'GET') return;
  if (r.mode === 'navigate') {
    e.respondWith(fetch(r).catch(() => new Response(OFFLINE, {headers: {'Content-Type': 'text/html; charset=utf-8'}})));
  } else if (new URL(r.url).pathname === '/icon-192.png') {
    e.respondWith(fetch(r).catch(() => caches.match('/icon-192.png')));
  }
});
self.addEventListener('push', e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch { d = {body: e.data ? e.data.text() : ''}; }
  e.waitUntil(self.registration.showNotification(d.title || '재난지원 내비게이터', {
    body: d.body || '내 조건에 해당하는 변화가 있어요.', icon: '/icon-192.png', badge: '/icon-192.png',
    data: {url: d.url || '/'}, lang: 'ko', tag: 'navigator', renotify: true}));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  const url = (e.notification.data && e.notification.data.url) || '/';
  e.waitUntil(self.clients.matchAll({type: 'window', includeUncontrolled: true}).then(ws => {
    for (const w of ws) if ('focus' in w) { w.navigate(url); return w.focus(); }
    return self.clients.openWindow(url);
  }));
});
