/* ==========================================================================
   Stupid Bot — In-App Notification Center + Android Top-Bar Alert Bridge
   Supports:
   1. Native Capacitor Android LocalNotifications (status bar heads-up banner)
   2. Web / Android Chrome PWA ServiceWorker showNotification()
   3. Slide-in In-App Glass Toast Banner (always works inside webview/browser)
   ========================================================================== */
(function () {
    'use strict';

    const POLL_INTERVAL_MS = 20000;
    const BG_POLL_INTERVAL_MS = 45000;
    const LAST_SEEN_KEY = 'sb_notif_last_seen_id_v1';
    const SOUND_KEY = 'sb_notif_os_enabled_v1';
    const MUTE_KEY = 'sb_notif_muted_v1';
    const PROMPT_DISMISS_KEY = 'sb_notif_prompt_dismissed_v1';
    const ANDROID_CHANNEL_ID = 'stupidbot_alerts';
    const BASE_DOC_TITLE = document.title;

    let currentCategory = 'all';
    let lastKnownId = 0;
    let currentUnreadCount = 0;
    let initialLoaded = false;
    let pollTimer = null;
    let lastBgPollTs = 0;
    let swRegistration = null;
    let nativeChannelReady = false;
    let navigatingFromItem = false;
    let justSentTest = false;
    let openedWithUnread = false;
    let pollingInFlight = false;

    function safeUrl(url, fallback) {
        const u = String(url || '').trim();
        if ((u.startsWith('/') && !u.startsWith('//')) || u.startsWith('https://')) return u;
        return fallback || '/dashboard';
    }

    function isMuted() {
        try { return localStorage.getItem(MUTE_KEY) === '1'; } catch (e) { return false; }
    }

    function playChime() {
        if (isMuted()) return;
        try {
            const Ctx = window.AudioContext || window.webkitAudioContext;
            if (!Ctx) return;
            const ctx = new Ctx();
            const now = ctx.currentTime;
            [660, 880].forEach((freq, idx) => {
                const osc = ctx.createOscillator();
                const gain = ctx.createGain();
                osc.type = 'sine';
                osc.frequency.value = freq;
                gain.gain.setValueAtTime(0.0001, now + idx * 0.11);
                gain.gain.exponentialRampToValueAtTime(0.06, now + idx * 0.11 + 0.02);
                gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.11 + 0.22);
                osc.connect(gain);
                gain.connect(ctx.destination);
                osc.start(now + idx * 0.11);
                osc.stop(now + idx * 0.11 + 0.24);
            });
            setTimeout(() => { try { ctx.close(); } catch (e) {} }, 600);
        } catch (e) {}
    }

    function syncSoundButtons() {
        const muted = isMuted();
        document.querySelectorAll('[data-notif-sound-btn]').forEach((btn) => {
            btn.innerHTML = muted
                ? '<i class="fas fa-volume-xmark"></i>'
                : '<i class="fas fa-volume-high"></i>';
            btn.classList.toggle('is-muted', muted);
            btn.title = muted ? 'เปิดเสียงแจ้งเตือน' : 'ปิดเสียงแจ้งเตือน';
        });
    }

    function toggleMute() {
        const next = !isMuted();
        try { localStorage.setItem(MUTE_KEY, next ? '1' : '0'); } catch (e) {}
        syncSoundButtons();
        if (!next) playChime();
    }

    function syncPromptBanners() {
        const state = osPermissionState();
        let dismissed = false;
        try { dismissed = localStorage.getItem(PROMPT_DISMISS_KEY) === '1'; } catch (e) {}
        document.querySelectorAll('[data-notif-prompt-banner]').forEach((el) => {
            const shouldShow = (state === 'default') && !dismissed;
            el.classList.toggle('d-none', !shouldShow);
        });
    }

    try {
        lastKnownId = Number(localStorage.getItem(LAST_SEEN_KEY) || 0) || 0;
    } catch (e) {
        lastKnownId = 0;
    }

    function getCsrfToken() {
        const meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.getAttribute('content') || '' : '';
    }

    function isNativeAndroid() {
        try {
            return !!(
                window.Capacitor &&
                window.Capacitor.isNativePlatform &&
                window.Capacitor.isNativePlatform() &&
                window.Capacitor.Plugins &&
                window.Capacitor.Plugins.LocalNotifications
            );
        } catch (e) {
            return false;
        }
    }

    function getLocalNotifPlugin() {
        return isNativeAndroid() ? window.Capacitor.Plugins.LocalNotifications : null;
    }

    function notifIconMeta(type) {
        const t = String(type || 'SYSTEM').toUpperCase();
        if (t === 'NEW_USER') return { icon: 'fa-user-plus', cls: 'is-admin', title: 'สมาชิกใหม่รออนุมัติ' };
        if (t === 'CONTACT_MSG') return { icon: 'fa-envelope', cls: 'is-admin', title: 'ข้อความติดต่อใหม่' };
        if (t === 'NEW_TESTER') return { icon: 'fab fa-android', cls: 'is-ok', title: 'ผู้สมัครทดสอบแอป' };
        if (t === 'REPORT') return { icon: 'fa-flag', cls: 'is-danger', title: 'รายงานเนื้อหาใหม่' };
        if (t === 'BOT_TRADE') return { icon: 'fa-robot', cls: 'is-bot', title: 'คำสั่งเทรดบอท' };
        if (t === 'BOT_EVENT') return { icon: 'fa-bell', cls: 'is-warn', title: 'แจ้งเตือนบอท' };
        if (t === 'APPROVAL') return { icon: 'fa-circle-check', cls: 'is-ok', title: 'อนุมัติบัญชี' };
        if (t === 'BOT_CLONE') return { icon: 'fa-clone', cls: 'is-bot', title: 'แชร์บอท' };
        if (t === 'COMMENT') return { icon: 'fa-comment', cls: 'is-social', title: 'ความคิดเห็นใหม่' };
        if (t === 'REACT') return { icon: 'fa-heart', cls: 'is-social', title: 'ถูกใจโพสต์' };
        if (t === 'FOLLOW') return { icon: 'fa-user-plus', cls: 'is-social', title: 'ผู้ติดตามใหม่' };
        return { icon: 'fa-circle-info', cls: 'is-info', title: 'Stupid Bot' };
    }

    function updateBadges(count) {
        const n = Math.max(0, Number(count || 0));
        currentUnreadCount = n;
        document.title = n > 0 ? `(${n > 99 ? '99+' : n}) ${BASE_DOC_TITLE}` : BASE_DOC_TITLE;
        document.querySelectorAll('[data-social-notif-badge]').forEach((el) => {
            el.textContent = n > 99 ? '99+' : String(n);
            el.classList.toggle('d-none', n <= 0);
            if (n > 0) {
                el.classList.remove('sb-badge-pop');
                void el.offsetWidth;
                el.classList.add('sb-badge-pop');
            }
        });
    }

    async function ensureServiceWorker() {
        if (!('serviceWorker' in navigator)) return null;
        if (swRegistration) return swRegistration;
        try {
            swRegistration = await navigator.serviceWorker.register('/sw.js', { scope: '/' });
            return swRegistration;
        } catch (e) {
            return null;
        }
    }

    async function ensureNativeChannel() {
        const plugin = getLocalNotifPlugin();
        if (!plugin || nativeChannelReady) return;
        try {
            if (plugin.createChannel) {
                await plugin.createChannel({
                    id: ANDROID_CHANNEL_ID,
                    name: 'Stupid Bot Alerts',
                    description: 'แจ้งเตือนบอทเทรด สถานะบัญชี และกิจกรรมสำคัญบนแถบบน',
                    importance: 5, // IMPORTANCE_HIGH -> heads-up banner in top bar
                    visibility: 1,
                    sound: 'default',
                    vibration: true,
                    lights: true,
                    lightColor: '#1F5FA8'
                });
            }
            if (plugin.addListener) {
                plugin.addListener('localNotificationActionPerformed', (ev) => {
                    const extra = ev && ev.notification && ev.notification.extra;
                    const nid = extra && extra.notifId;
                    const url = extra && extra.url;
                    if (nid) markOneRead(nid);
                    if (url) window.location.href = safeUrl(url, '/dashboard');
                });
            }
            nativeChannelReady = true;
        } catch (e) {}
    }

    function osPermissionState() {
        if (isNativeAndroid()) {
            try { return localStorage.getItem(SOUND_KEY) === '1' ? 'granted' : 'default'; } catch (e) { return 'default'; }
        }
        if (typeof Notification === 'undefined') return 'unsupported';
        return Notification.permission;
    }

    function syncEnableButtons() {
        const state = osPermissionState();
        document.querySelectorAll('[data-notif-enable-btn]').forEach((btn) => {
            if (state === 'granted') {
                btn.innerHTML = '<i class="fas fa-check-circle me-1"></i>แจ้งเตือนเบราว์เซอร์เปิดอยู่';
                btn.classList.add('is-enabled');
            } else if (state === 'denied') {
                btn.innerHTML = '<i class="fas fa-bell-slash me-1"></i>ถูกปิดในตั้งค่า';
                btn.classList.remove('is-enabled');
            } else if (state === 'unsupported') {
                btn.classList.add('d-none');
            } else {
                btn.innerHTML = '<i class="fas fa-bell me-1"></i>เปิดแจ้งเตือนเบราว์เซอร์';
                btn.classList.remove('is-enabled');
            }
        });
        syncPromptBanners();
    }

    async function requestTopBarPermission() {
        const plugin = getLocalNotifPlugin();
        if (plugin) {
            try {
                const res = await plugin.requestPermissions();
                const granted = res && (res.display === 'granted' || res.granted === true);
                if (granted) {
                    try { localStorage.setItem(SOUND_KEY, '1'); } catch (e) {}
                    await ensureNativeChannel();
                    syncEnableButtons();
                    showTopBarNotification({
                        id: Date.now(),
                        notif_type: 'SYSTEM',
                        message: 'เปิดแจ้งเตือนแถบบน Android สำเร็จแล้ว!',
                        url: '/dashboard'
                    });
                } else if (window.IOSUI && window.IOSUI.toast) {
                    window.IOSUI.toast('กรุณาอนุญาตการแจ้งเตือนในตั้งค่ามือถือ', 'warning');
                }
            } catch (e) {}
            return;
        }

        if (typeof Notification === 'undefined') {
            if (window.IOSUI && window.IOSUI.toast) {
                window.IOSUI.toast('เบราว์เซอร์นี้ไม่รองรับการแจ้งเตือนแถบบน', 'warning');
            }
            return;
        }
        try {
            const perm = await Notification.requestPermission();
            syncEnableButtons();
            if (perm === 'granted') {
                try { localStorage.setItem(SOUND_KEY, '1'); } catch (e) {}
                await ensureServiceWorker();
                await showTopBarNotification({
                    id: Date.now(),
                    notif_type: 'SYSTEM',
                    message: 'เปิดแจ้งเตือนแถบบนมือถือ/เบราว์เซอร์เรียบร้อย!',
                    url: '/dashboard'
                });
            } else if (perm === 'denied' && window.IOSUI && window.IOSUI.toast) {
                window.IOSUI.toast('กรุณาเปิดสิทธิ์แจ้งเตือนในการตั้งค่าเว็บไซต์ของเบราว์เซอร์', 'warning');
            }
        } catch (e) {}
    }

    async function showTopBarNotification(n) {
        const meta = notifIconMeta(n.notif_type);
        const title = `Stupid Bot · ${meta.title}`;
        const body = n.message || 'มีอัปเดตใหม่ใน Stupid Bot';
        const url = safeUrl(n.url, '/dashboard');

        // 1. Always try native Capacitor Android status-bar notification first
        const plugin = getLocalNotifPlugin();
        if (plugin) {
            try {
                await ensureNativeChannel();
                const perm = plugin.checkPermissions ? await plugin.checkPermissions() : { display: 'granted' };
                if (perm && perm.display === 'granted') {
                    await plugin.schedule({
                        notifications: [{
                            id: Math.abs(Number(n.id || Date.now())) % 2000000000,
                            title: title,
                            body: body,
                            channelId: ANDROID_CHANNEL_ID,
                            smallIcon: 'ic_stat_icon_config_sample',
                            sound: 'default',
                            schedule: { at: new Date(Date.now() + 250) },
                            extra: { url: url, notifId: Number(n.id || 0) || 0 }
                        }]
                    });
                }
            } catch (e) {}
        } else if (typeof Notification !== 'undefined' && Notification.permission === 'granted') {
            // 2. Real OS / Android Chrome Top Status Bar Notification via Service Worker
            try {
                const reg = await ensureServiceWorker();
                const opts = {
                    body: body,
                    icon: '/static/img/icon-192.png',
                    badge: '/static/img/favicon-32.png',
                    tag: 'stupidbot-' + (n.id || Date.now()),
                    renotify: true,
                    vibrate: [140, 60, 140],
                    data: { url: url, notifId: Number(n.id || 0) || 0 }
                };
                if (reg && reg.showNotification) {
                    await reg.showNotification(title, opts);
                } else {
                    const osNotif = new Notification(title, opts);
                    osNotif.onclick = () => {
                        if (n.id) markOneRead(n.id);
                        window.focus();
                        window.location.href = url;
                        osNotif.close();
                    };
                }
            } catch (e) {}
        }

        // 3. Always show sleek in-app heads-up toast banner & gentle optional chime
        playChime();
        showInAppToast(meta, body, url, n.id);
    }

    function sleep(ms) {
        return new Promise((resolve) => setTimeout(resolve, ms));
    }

    async function markOneRead(notifId, rowEl) {
        const idNum = Number(notifId || 0);
        if (!Number.isFinite(idNum) || idNum <= 0) return;
        if (rowEl) {
            rowEl.classList.remove('is-unread');
            const dot = rowEl.querySelector('.notif-unread-dot');
            if (dot) dot.remove();
        }
        document.querySelectorAll(`.notif-item-row[data-notif-id="${idNum}"]`).forEach((el) => {
            el.classList.remove('is-unread');
            const dot = el.querySelector('.notif-unread-dot');
            if (dot) dot.remove();
        });
        updateBadges(Math.max(0, currentUnreadCount - 1));
        try {
            const resp = await fetch(`/api/social/notifications/${idNum}/read`, {
                method: 'POST',
                credentials: 'same-origin',
                keepalive: true,
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
                body: '{}'
            });
            if (resp.ok) {
                const data = await resp.json().catch(() => null);
                if (data && typeof data.unread_count === 'number') {
                    updateBadges(data.unread_count);
                }
            }
        } catch (e) {}
    }

    function navigateWithReadMark(e, targetUrl, notifId, isUnread, rowEl) {
        const idNum = Number(notifId || 0);
        if (!isUnread || !Number.isFinite(idNum) || idNum <= 0) {
            return;
        }
        navigatingFromItem = true;
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) {
            markOneRead(idNum, rowEl);
            return;
        }
        e.preventDefault();
        Promise.race([markOneRead(idNum, rowEl), sleep(350)]).finally(() => {
            window.location.href = safeUrl(targetUrl, '/dashboard');
        });
    }

    function showInAppToast(meta, message, url, notifId) {
        let wrap = document.getElementById('sbLiveNotifStack');
        if (!wrap) {
            wrap = document.createElement('div');
            wrap.id = 'sbLiveNotifStack';
            wrap.className = 'sb-live-notif-stack';
            document.body.appendChild(wrap);
        }
        const card = document.createElement('a');
        card.href = safeUrl(url, '/dashboard');
        card.className = 'sb-live-notif-toast';
        if (notifId) {
            card.addEventListener('click', (e) => {
                navigateWithReadMark(e, card.href, notifId, true, null);
            });
        }
        const iconSpan = document.createElement('span');
        iconSpan.className = 'notif-type-icon ' + meta.cls;
        iconSpan.innerHTML = `<i class="fas ${meta.icon}" aria-hidden="true"></i>`;
        const textWrap = document.createElement('div');
        textWrap.className = 'min-w-0 flex-grow-1';
        const titleEl = document.createElement('div');
        titleEl.className = 'fw-bold small';
        titleEl.textContent = meta.title;
        const msgEl = document.createElement('div');
        msgEl.className = 'text-secondary sb-toast-msg';
        msgEl.textContent = message;
        textWrap.appendChild(titleEl);
        textWrap.appendChild(msgEl);
        const closeBtn = document.createElement('button');
        closeBtn.type = 'button';
        closeBtn.className = 'sb-live-notif-close';
        closeBtn.setAttribute('aria-label', 'Close');
        closeBtn.innerHTML = '&times;';
        closeBtn.addEventListener('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            card.remove();
        });
        card.appendChild(iconSpan);
        card.appendChild(textWrap);
        card.appendChild(closeBtn);
        wrap.appendChild(card);
        requestAnimationFrame(() => card.classList.add('is-shown'));
        try { if (navigator.vibrate) navigator.vibrate(40); } catch (e) {}
        setTimeout(() => {
            card.classList.remove('is-shown');
            setTimeout(() => card.remove(), 260);
        }, 5500);
    }

    function renderNotificationItems(items) {
        const listEls = document.querySelectorAll('[data-social-notif-list]');
        const emptyTxt = window.I18N ? window.I18N.t('notif.empty', 'ยังไม่มีการแจ้งเตือน') : 'ยังไม่มีการแจ้งเตือน';
        listEls.forEach((listEl) => {
            if (!items || !items.length) {
                listEl.innerHTML = '';
                const empty = document.createElement('div');
                empty.className = 'p-4 text-center text-secondary small';
                const icon = document.createElement('i');
                icon.className = 'fas fa-bell-slash d-block mb-2 opacity-50';
                empty.appendChild(icon);
                empty.appendChild(document.createTextNode(emptyTxt));
                listEl.appendChild(empty);
                return;
            }
            listEl.innerHTML = '';
            items.forEach((n) => {
                const meta = notifIconMeta(n.notif_type);
                const a = document.createElement('a');
                a.href = safeUrl(n.url, '/community');
                a.className = 'notif-item-row' + (n.is_read ? '' : ' is-unread');
                if (n.id) {
                    a.setAttribute('data-notif-id', String(n.id));
                    a.addEventListener('click', (e) => {
                        navigateWithReadMark(e, a.href, n.id, !n.is_read, a);
                    });
                }

                const iconEl = document.createElement('span');
                iconEl.className = 'notif-type-icon ' + meta.cls;
                iconEl.innerHTML = `<i class="fas ${meta.icon}" aria-hidden="true"></i>`;

                const body = document.createElement('div');
                body.className = 'min-w-0 flex-grow-1';
                const msgDiv = document.createElement('div');
                msgDiv.className = 'notif-item-msg';
                msgDiv.textContent = n.message || 'มีกิจกรรมใหม่';
                const timeDiv = document.createElement('div');
                timeDiv.className = 'notif-item-time';
                timeDiv.textContent = n.created_at || n.created_at_bkk || '';
                body.appendChild(msgDiv);
                body.appendChild(timeDiv);

                a.appendChild(iconEl);
                a.appendChild(body);
                if (!n.is_read) {
                    const dot = document.createElement('span');
                    dot.className = 'notif-unread-dot';
                    a.appendChild(dot);
                }
                listEl.appendChild(a);
            });
        });
    }

    async function loadDropdown(markRead) {
        try {
            const url = `/api/social/notifications?limit=20&category=${encodeURIComponent(currentCategory)}`;
            const resp = await fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
            if (!resp.ok) return;
            const data = await resp.json();
            if (!data || !data.ok) return;
            renderNotificationItems(data.notifications || []);
            if (data.latest_id && data.latest_id > lastKnownId) {
                lastKnownId = data.latest_id;
                try { localStorage.setItem(LAST_SEEN_KEY, String(lastKnownId)); } catch (e) {}
            }
            if (markRead && (data.unread_count || 0) > 0) {
                await markAllRead();
            } else {
                updateBadges(data.unread_count || 0);
                if ((data.unread_count || 0) > 0) openedWithUnread = true;
            }
        } catch (e) {}
    }

    async function markAllRead() {
        try {
            const resp = await fetch('/api/social/notifications/read', {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
                body: '{}'
            });
            if (!resp.ok) return;
            updateBadges(0);
            document.querySelectorAll('.notif-item-row.is-unread').forEach((el) => {
                el.classList.remove('is-unread');
                const dot = el.querySelector('.notif-unread-dot');
                if (dot) dot.remove();
            });
        } catch (e) {}
    }

    async function sendTestNotification(btn) {
        if (btn) btn.disabled = true;
        try {
            const perm = osPermissionState();
            if (perm === 'default') {
                await requestTopBarPermission();
            }
            const resp = await fetch('/api/notifications/test', {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
                body: '{}'
            });
            const data = await resp.json().catch(() => ({}));
            if (resp.ok && data.ok && data.notification) {
                justSentTest = true;
                lastKnownId = Math.max(lastKnownId, Number(data.notification.id || 0));
                try { localStorage.setItem(LAST_SEEN_KEY, String(lastKnownId)); } catch (e) {}
                updateBadges(data.unread_count || 1);
                await showTopBarNotification(data.notification);
                loadDropdown(false);
            } else if (window.IOSUI && window.IOSUI.toast) {
                window.IOSUI.toast((data && data.error) || 'ไม่สามารถส่งแจ้งเตือนทดสอบได้', 'warning');
            }
        } catch (e) {
            if (window.IOSUI && window.IOSUI.toast) {
                window.IOSUI.toast('การเชื่อมต่อขัดข้อง กรุณาลองใหม่', 'danger');
            }
        } finally {
            if (btn) btn.disabled = false;
        }
    }

    async function pollUnread() {
        if (pollingInFlight) return;
        // Keep polling even in background tabs (throttled to 45s) so Desktop Browser Notifications fire!
        if (document.hidden) {
            const now = Date.now();
            if (now - lastBgPollTs < BG_POLL_INTERVAL_MS) return;
            lastBgPollTs = now;
        }
        pollingInFlight = true;
        try {
            const qs = initialLoaded && lastKnownId > 0 ? `?since_id=${lastKnownId}` : '';
            const resp = await fetch('/api/notifications/unread' + qs, {
                credentials: 'same-origin',
                headers: { Accept: 'application/json' }
            });
            if (!resp.ok) return;
            const data = await resp.json();
            if (!data || !data.ok) return;
            updateBadges(data.unread_count || 0);
            const newestId = Number(data.latest_id || 0);
            if (!initialLoaded) {
                initialLoaded = true;
                if (newestId > lastKnownId) {
                    lastKnownId = newestId;
                    try { localStorage.setItem(LAST_SEEN_KEY, String(lastKnownId)); } catch (e) {}
                }
                return;
            }
            if (newestId > lastKnownId) {
                lastKnownId = newestId;
                try { localStorage.setItem(LAST_SEEN_KEY, String(lastKnownId)); } catch (e) {}
                if (data.latest) {
                    await showTopBarNotification(data.latest);
                }
            }
        } catch (e) {
        } finally {
            pollingInFlight = false;
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        ensureServiceWorker();
        if (isNativeAndroid()) ensureNativeChannel();
        syncEnableButtons();
        syncSoundButtons();

        document.querySelectorAll('[data-notif-sound-btn]').forEach((btn) => {
            btn.addEventListener('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                toggleMute();
            });
        });

        document.querySelectorAll('[data-notif-prompt-dismiss]').forEach((btn) => {
            btn.addEventListener('click', () => {
                try { localStorage.setItem(PROMPT_DISMISS_KEY, '1'); } catch (e) {}
                syncPromptBanners();
            });
        });

        // Sync initial badge count rendered by server Jinja
        const firstBadge = document.querySelector('[data-social-notif-badge]:not(.d-none)');
        if (firstBadge) {
            currentUnreadCount = Math.max(0, parseInt(firstBadge.textContent || '0', 10) || 0);
        }

        // Handle cold-open from Android / Chrome top-bar OS notification (?notif_read=<id>)
        try {
            const sp = new URLSearchParams(window.location.search);
            const readId = sp.get('notif_read');
            if (readId && /^\d+$/.test(readId)) {
                markOneRead(Number(readId), null);
                sp.delete('notif_read');
                const cleanQs = sp.toString();
                const cleanUrl = window.location.pathname + (cleanQs ? '?' + cleanQs : '') + window.location.hash;
                window.history.replaceState({}, '', cleanUrl);
            }
        } catch (e) {}

        const mobHeader = document.querySelector('.ios-mobile-header');
        document.querySelectorAll('[data-social-notif-trigger]').forEach((btn) => {
            btn.addEventListener('shown.bs.dropdown', () => {
                navigatingFromItem = false;
                justSentTest = false;
                openedWithUnread = currentUnreadCount > 0;
                if (mobHeader) mobHeader.classList.add('is-notif-open');
                loadDropdown(false);
            });
            btn.addEventListener('hidden.bs.dropdown', () => {
                if (mobHeader) mobHeader.classList.remove('is-notif-open');
                if (openedWithUnread && !navigatingFromItem && !justSentTest && currentCategory === 'all') {
                    openedWithUnread = false;
                    markAllRead();
                }
            });
        });

        document.querySelectorAll('[data-notif-cat]').forEach((btn) => {
            btn.addEventListener('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                currentCategory = btn.getAttribute('data-notif-cat') || 'all';
                document.querySelectorAll('[data-notif-cat]').forEach((b) => {
                    b.classList.toggle('active', b.getAttribute('data-notif-cat') === currentCategory);
                });
                loadDropdown(false);
            });
        });

        document.querySelectorAll('[data-notif-read-all]').forEach((btn) => {
            btn.addEventListener('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                markAllRead();
            });
        });

        document.querySelectorAll('[data-notif-enable-btn]').forEach((btn) => {
            btn.addEventListener('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                requestTopBarPermission();
            });
        });

        document.querySelectorAll('[data-notif-test-btn]').forEach((btn) => {
            btn.addEventListener('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                sendTestNotification(btn);
            });
        });

        setTimeout(pollUnread, 1500);
        pollTimer = setInterval(pollUnread, POLL_INTERVAL_MS);
        document.addEventListener('visibilitychange', () => {
            if (!document.hidden) pollUnread();
        });
    });

    window.StupidBotNotify = {
        poll: pollUnread,
        enable: requestTopBarPermission,
        test: sendTestNotification,
        show: showTopBarNotification,
        markRead: markOneRead,
        toggleMute: toggleMute
    };
})();
