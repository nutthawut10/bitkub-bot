/* Stupid Bot Service Worker — Instant Repeat Loads & Android Status-Bar Notifications */
'use strict';

const CACHE_NAME = 'stupidbot-static-v11';

self.addEventListener('install', (event) => {
    event.waitUntil(self.skipWaiting());
});

self.addEventListener('activate', (event) => {
    event.waitUntil(
        caches.keys().then((keys) =>
            Promise.all(
                keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))
            )
        ).then(() => self.clients.claim())
    );
});

self.addEventListener('fetch', (event) => {
    const req = event.request;
    if (req.method !== 'GET') return;

    const url = new URL(req.url);
    if (url.origin !== self.location.origin) return;

    // NEVER cache dynamic/private API or auth endpoints
    if (
        url.pathname.startsWith('/api/') ||
        url.pathname.startsWith('/admin') ||
        url.pathname.startsWith('/login') ||
        url.pathname.startsWith('/logout') ||
        url.pathname === '/sw.js'
    ) {
        return;
    }

    // Cache-First for versioned static assets (0 ms repeat load)
    if (url.pathname.startsWith('/static/') && !url.pathname.startsWith('/static/uploads/')) {
        event.respondWith(
            caches.open(CACHE_NAME).then((cache) =>
                cache.match(req).then((cached) => {
                    if (cached) return cached;
                    return fetch(req).then((resp) => {
                        if (resp && resp.status === 200 && resp.type === 'basic') {
                            cache.put(req, resp.clone()).catch(() => {});
                        }
                        return resp;
                    }).catch(() => cached || Response.error());
                })
            )
        );
    }
});

// Tapping a top-bar Android / Desktop OS notification opens the exact target route & clears unread state
self.addEventListener('notificationclick', (event) => {
    event.notification.close();
    const rawUrl = (event.notification.data && event.notification.data.url) || '/dashboard';
    const notifId = Number((event.notification.data && event.notification.data.notifId) || 0);
    let targetUrl = rawUrl;
    if (notifId > 0) {
        try {
            const parsed = new URL(rawUrl, self.location.origin);
            if (parsed.origin === self.location.origin) {
                parsed.searchParams.set('notif_read', String(notifId));
                targetUrl = parsed.pathname + parsed.search + parsed.hash;
            }
        } catch (e) {}
    }
    event.waitUntil(
        self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clients) => {
            for (const client of clients) {
                try {
                    const cUrl = new URL(client.url);
                    if (cUrl.origin === self.location.origin && 'focus' in client) {
                        client.navigate(targetUrl).catch(() => {});
                        return client.focus();
                    }
                } catch (e) {}
            }
            if (self.clients.openWindow) {
                return self.clients.openWindow(targetUrl);
            }
        })
    );
});
