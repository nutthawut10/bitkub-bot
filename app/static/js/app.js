/* ==========================================================================
   Bitkub Bot — iOS Liquid Glass UI Runtime (app.js)
   Theme management, Chart palette helper, Toasts, Mobile UX
   ========================================================================== */

(function () {
    'use strict';

    const THEME_KEY = 'theme';

    function getPreferredTheme() {
        const saved = localStorage.getItem(THEME_KEY);
        if (saved === 'dark' || saved === 'light') return saved;
        if (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) {
            return 'dark';
        }
        return 'light';
    }

    function applyTheme(theme) {
        const html = document.documentElement;
        html.setAttribute('data-bs-theme', theme);
        localStorage.setItem(THEME_KEY, theme);

        // Update theme-color meta tag for iOS status bar
        const metaTheme = document.querySelector('meta[name="theme-color"]');
        if (metaTheme) {
            metaTheme.setAttribute('content', theme === 'dark' ? '#0B0D12' : '#F5F6F8');
        }

        // Update all theme toggle buttons (desktop + mobile)
        document.querySelectorAll('[data-theme-toggle]').forEach((btn) => {
            const sunIcon = btn.querySelector('.icon-sun');
            const moonIcon = btn.querySelector('.icon-moon');
            if (sunIcon && moonIcon) {
                sunIcon.style.display = theme === 'dark' ? 'block' : 'none';
                moonIcon.style.display = theme === 'dark' ? 'none' : 'block';
            }
            btn.setAttribute('aria-label', theme === 'dark' ? 'Switch to Light Mode' : 'Switch to Dark Mode');
        });

        window.dispatchEvent(new CustomEvent('themechange', { detail: { theme } }));
    }

    function toggleTheme() {
        const current = document.documentElement.getAttribute('data-bs-theme') || getPreferredTheme();
        applyTheme(current === 'dark' ? 'light' : 'dark');
    }

    function getChartPalette() {
        const isDark = (document.documentElement.getAttribute('data-bs-theme') || 'light') === 'dark';
        return {
            isDark,
            text: isDark ? '#e2e8f0' : '#1e293b',
            muted: isDark ? '#94a3b8' : '#64748b',
            grid: isDark ? 'rgba(255, 255, 255, 0.08)' : 'rgba(15, 23, 42, 0.07)',
            tooltipBg: isDark ? 'rgba(15, 23, 42, 0.92)' : 'rgba(255, 255, 255, 0.95)',
            tooltipBorder: isDark ? 'rgba(255, 255, 255, 0.14)' : 'rgba(15, 23, 42, 0.1)',
            colors: [
                '#007AFF', // iOS Blue
                '#30D158', // iOS Green
                '#5E5CE6', // iOS Indigo
                '#FF9F0A', // iOS Orange
                '#BF5AF2', // iOS Purple
                '#64D2FF', // iOS Teal
                '#FF375F', // iOS Pink
                '#FFD60A', // iOS Yellow
                '#32ADE6', // iOS Cyan
                '#AC8E68'  // iOS Warm Gray
            ]
        };
    }

    function formatTHB(value, decimals = 2) {
        const num = Number(value) || 0;
        return '฿' + num.toLocaleString('en-US', {
            minimumFractionDigits: decimals,
            maximumFractionDigits: decimals
        });
    }

    function showToast(message, type = 'info', duration = 3500) {
        let container = document.getElementById('ios-toast-container');
        if (!container) {
            container = document.createElement('div');
            container.id = 'ios-toast-container';
            document.body.appendChild(container);
        }

        const colorMap = {
            success: 'var(--ios-green)',
            danger: 'var(--ios-red)',
            warning: 'var(--ios-orange)',
            info: 'var(--ios-blue)'
        };

        const toast = document.createElement('div');
        toast.className = 'ios-toast';
        toast.innerHTML =
            '<span style="width:9px;height:9px;border-radius:50%;flex-shrink:0;background:' +
            (colorMap[type] || colorMap.info) +
            ';"></span>' +
            '<span style="flex:1;"></span>';
        toast.lastChild.textContent = message;

        container.appendChild(toast);
        setTimeout(() => {
            toast.style.transition = 'opacity 0.22s ease, transform 0.22s ease';
            toast.style.opacity = '0';
            toast.style.transform = 'translateY(-6px)';
            setTimeout(() => toast.remove(), 240);
        }, duration);
    }

    // Reusable iOS Confirm Modal (supports callback AND Promise)
    function confirmModal(title, message, onConfirm, opts) {
        opts = opts || {};
        const isDanger = Boolean(opts.danger);
        const confirmText = opts.confirmText || (window.I18N ? window.I18N.t(isDanger ? 'common.delete' : 'common.confirm') : 'ยืนยัน');
        const cancelText = opts.cancelText || (window.I18N ? window.I18N.t('common.cancel') : 'ยกเลิก');

        return new Promise((resolve) => {
            const modalEl = document.getElementById('iosConfirmModal');
            if (!modalEl || !window.bootstrap || !window.bootstrap.Modal) {
                const ok = window.confirm(message || title);
                if (ok && typeof onConfirm === 'function') onConfirm();
                resolve(ok);
                return;
            }

            const titleEl = modalEl.querySelector('#iosConfirmTitle');
            const bodyEl = modalEl.querySelector('#iosConfirmBody');
            const okBtn = modalEl.querySelector('#iosConfirmOkBtn');
            const cancelBtn = modalEl.querySelector('#iosConfirmCancelBtn');

            if (titleEl) titleEl.textContent = title || 'ยืนยันการทำรายการ';
            if (bodyEl) bodyEl.textContent = message || '';
            if (okBtn) {
                okBtn.textContent = confirmText;
                okBtn.className = isDanger ? 'ios-btn-danger ios-btn-sm px-3' : 'ios-btn-primary ios-btn-sm px-3';
            }
            if (cancelBtn) cancelBtn.textContent = cancelText;

            const instance = window.bootstrap.Modal.getOrCreateInstance(modalEl);
            let settled = false;

            const cleanup = () => {
                if (okBtn) okBtn.removeEventListener('click', handleOk);
                modalEl.removeEventListener('hidden.bs.modal', handleHide);
            };

            const handleOk = () => {
                if (settled) return;
                settled = true;
                cleanup();
                instance.hide();
                if (typeof onConfirm === 'function') onConfirm();
                resolve(true);
            };

            const handleHide = () => {
                if (settled) return;
                settled = true;
                cleanup();
                resolve(false);
            };

            if (okBtn) okBtn.addEventListener('click', handleOk);
            modalEl.addEventListener('hidden.bs.modal', handleHide);
            instance.show();
        });
    }

    // Mobile iOS More Bottom Sheet Drawer (#iosMoreSheet)
    function openMoreSheet() {
        const sheet = document.getElementById('iosMoreSheet');
        const backdrop = document.getElementById('iosMoreBackdrop');
        if (!sheet || !backdrop) return;
        backdrop.classList.add('open');
        sheet.classList.add('open');
        sheet.setAttribute('aria-hidden', 'false');
        document.body.style.overflow = 'hidden';
        const tabBtn = document.querySelector('[data-tab="more"]');
        if (tabBtn) tabBtn.setAttribute('aria-expanded', 'true');
    }

    function closeMoreSheet() {
        const sheet = document.getElementById('iosMoreSheet');
        const backdrop = document.getElementById('iosMoreBackdrop');
        if (!sheet || !backdrop) return;
        backdrop.classList.remove('open');
        sheet.classList.remove('open');
        sheet.setAttribute('aria-hidden', 'true');
        document.body.style.overflow = '';
        const tabBtn = document.querySelector('[data-tab="more"]');
        if (tabBtn) tabBtn.setAttribute('aria-expanded', 'false');
    }

    // Centralized CSRF-aware fetch helper with r.ok, JSON parse, 401/429 & error toast
    function getCsrfToken() {
        const meta = document.querySelector('meta[name="csrf-token"]');
        if (meta && meta.content) return meta.content;
        const inp = document.querySelector('input[name="csrf_token"]');
        return inp ? inp.value : '';
    }

    async function apiFetch(url, opts) {
        opts = opts || {};
        const method = (opts.method || 'GET').toUpperCase();
        const headers = Object.assign({}, opts.headers || {});
        if (method !== 'GET' && method !== 'HEAD') {
            if (!headers['X-CSRFToken']) {
                const tok = getCsrfToken();
                if (tok) headers['X-CSRFToken'] = tok;
            }
            if (opts.body && typeof opts.body === 'object' && !(opts.body instanceof FormData)) {
                if (!headers['Content-Type']) headers['Content-Type'] = 'application/json';
                opts = Object.assign({}, opts, { body: JSON.stringify(opts.body) });
            }
        }
        try {
            const res = await fetch(url, Object.assign({}, opts, { method, headers }));
            const ct = res.headers.get('content-type') || '';
            let data = null;
            if (ct.includes('application/json')) {
                try { data = await res.json(); } catch (_) { data = null; }
            }
            if (!res.ok) {
                let errMsg = (data && (data.error || data.message)) || '';
                if (!errMsg) {
                    if (res.status === 401) errMsg = 'เซสชันหมดอายุ กรุณาเข้าสู่ระบบใหม่';
                    else if (res.status === 429) errMsg = 'คำขอถี่เกินไป กรุณารอสักครู่แล้วลองใหม่';
                    else errMsg = 'เกิดข้อผิดพลาด (' + res.status + ')';
                }
                if (!opts.silent) showToast(errMsg, 'danger');
                return Object.assign({ ok: false, status: res.status, error: errMsg }, data || {});
            }
            return data !== null ? data : { ok: true, status: res.status };
        } catch (err) {
            const msg = 'ไม่สามารถเชื่อมต่อเซิร์ฟเวอร์ได้';
            if (!opts.silent) showToast(msg, 'danger');
            return { ok: false, status: 0, error: msg };
        }
    }

    // Expose global helper for templates & modules
    window.IOSUI = {
        getTheme: () => document.documentElement.getAttribute('data-bs-theme') || getPreferredTheme(),
        setTheme: applyTheme,
        toggleTheme,
        getChartPalette,
        formatTHB,
        toast: showToast,
        confirm: confirmModal,
        openMoreSheet,
        closeMoreSheet,
        getCsrfToken,
        apiFetch
    };

    document.addEventListener('DOMContentLoaded', function () {
        // Set Prompt as global Chart.js font
        if (window.Chart && window.Chart.defaults && window.Chart.defaults.font) {
            window.Chart.defaults.font.family = "'Prompt', -apple-system, BlinkMacSystemFont, sans-serif";
        }

        // Sync toggle icons with current theme
        applyTheme(document.documentElement.getAttribute('data-bs-theme') || getPreferredTheme());

        // Bind all theme toggle buttons
        document.querySelectorAll('[data-theme-toggle]').forEach((btn) => {
            btn.addEventListener('click', toggleTheme);
        });

        // Password visibility toggles
        document.querySelectorAll('[data-toggle-password]').forEach((btn) => {
            btn.addEventListener('click', function () {
                const targetId = this.getAttribute('data-toggle-password');
                const input = document.getElementById(targetId);
                if (!input) return;
                const isPassword = input.type === 'password';
                input.type = isPassword ? 'text' : 'password';
                this.setAttribute('aria-pressed', String(isPassword));
                const icon = this.querySelector('i');
                if (icon) {
                    icon.classList.toggle('fa-eye', !isPassword);
                    icon.classList.toggle('fa-eye-slash', isPassword);
                }
            });
        });

        // Smooth scroll to top button
        const backToTopBtn = document.getElementById('btn-back-to-top');
        if (backToTopBtn) {
            const onScroll = () => {
                if (window.scrollY > 260) {
                    backToTopBtn.classList.remove('d-none');
                    backToTopBtn.classList.add('d-flex');
                } else {
                    backToTopBtn.classList.remove('d-flex');
                    backToTopBtn.classList.add('d-none');
                }
            };
            window.addEventListener('scroll', onScroll, { passive: true });
            backToTopBtn.addEventListener('click', () => {
                window.scrollTo({ top: 0, behavior: 'smooth' });
            });
        }

        // Mobile Tab Bar Quick Trade smooth scroll when already on dashboard
        const quickTradeTab = document.querySelector('[data-tab="quick-trade"]');
        if (quickTradeTab && window.location.pathname === '/dashboard') {
            quickTradeTab.addEventListener('click', function (e) {
                const target = document.getElementById('quick-trade') || document.getElementById('manual-trade');
                if (target) {
                    e.preventDefault();
                    target.scrollIntoView({ behavior: 'smooth', block: 'start' });
                    document.querySelectorAll('.ios-tab-item').forEach((el) => el.classList.remove('active'));
                    this.classList.add('active');
                }
            });
        }
        // Bind Social Notification Bell dropdowns (desktop + mobile synced)
        const notifTriggers = document.querySelectorAll('[data-social-notif-trigger]');
        if (notifTriggers.length) {
            const loadNotifs = async () => {
                const listEls = document.querySelectorAll('[data-social-notif-list]');
                const badgeEls = document.querySelectorAll('[data-social-notif-badge]');
                const data = await apiFetch('/api/social/notifications', { silent: true });
                const items = (data && (data.notifications || data.items)) || [];
                const emptyTxt = window.I18N ? window.I18N.t('notif.empty', 'ยังไม่มีการแจ้งเตือน') : 'ยังไม่มีการแจ้งเตือน';
                listEls.forEach((listEl) => {
                    if (!items.length) {
                        listEl.innerHTML = '<div class="p-3 text-center text-secondary small">' + emptyTxt + '</div>';
                    } else {
                        listEl.innerHTML = '';
                        items.slice(0, 12).forEach((n) => {
                            const a = document.createElement('a');
                            a.href = n.url || '/community';
                            a.className = 'd-block px-3 py-2 text-decoration-none border-bottom';
                            a.style.cssText = 'border-color:var(--ios-separator) !important;color:var(--ios-text);font-size:0.8rem;' + (n.is_read ? '' : 'background:rgba(var(--bs-primary-rgb),0.06);');
                            const msgDiv = document.createElement('div');
                            msgDiv.textContent = n.message || n.text || 'กิจกรรมใหม่ในชุมชน';
                            const timeDiv = document.createElement('div');
                            timeDiv.style.cssText = 'font-size:0.68rem;color:var(--ios-text-tertiary);margin-top:2px;';
                            timeDiv.textContent = n.created_at || '';
                            a.appendChild(msgDiv);
                            a.appendChild(timeDiv);
                            listEl.appendChild(a);
                        });
                    }
                });
                badgeEls.forEach((badgeEl) => {
                    badgeEl.textContent = '0';
                    badgeEl.classList.add('d-none');
                });
                apiFetch('/api/social/notifications/read', { method: 'POST', body: {}, silent: true });
            };
            notifTriggers.forEach((btn) => {
                btn.addEventListener('shown.bs.dropdown', loadNotifs);
            });
        }

        // Bind Mobile More Bottom Sheet Drawer triggers
        document.querySelectorAll('[data-open-more-sheet]').forEach((btn) => {
            btn.addEventListener('click', (e) => {
                e.preventDefault();
                const sheet = document.getElementById('iosMoreSheet');
                if (sheet && sheet.classList.contains('open')) {
                    closeMoreSheet();
                } else {
                    openMoreSheet();
                }
            });
        });
        document.querySelectorAll('[data-close-more-sheet]').forEach((btn) => {
            btn.addEventListener('click', closeMoreSheet);
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') closeMoreSheet();
        });

        // Native App Zoom Lock (prevent pinch-to-zoom, Ctrl+wheel zoom, and double-tap zoom)
        document.addEventListener('gesturestart', function (e) { e.preventDefault(); }, { passive: false });
        document.addEventListener('gesturechange', function (e) { e.preventDefault(); }, { passive: false });
        document.addEventListener('gestureend', function (e) { e.preventDefault(); }, { passive: false });
        document.addEventListener('touchmove', function (e) {
            if (e.touches && e.touches.length > 1) {
                e.preventDefault();
            }
        }, { passive: false });
        document.addEventListener('wheel', function (e) {
            if (e.ctrlKey) {
                e.preventDefault();
            }
        }, { passive: false });
        let lastTouchEnd = 0;
        document.addEventListener('touchend', function (e) {
            const now = Date.now();
            if (now - lastTouchEnd <= 300) {
                if (!e.target.closest('button, a, input, select, textarea, label')) {
                    e.preventDefault();
                }
            }
            lastTouchEnd = now;
        }, { passive: false });
    });
})();
