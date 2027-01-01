/* ==========================================================================
   Stupid Bot — iOS Liquid Glass UI Runtime (app.js)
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
            metaTheme.setAttribute('content', theme === 'dark' ? '#0A1220' : '#F3F7FC');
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

    const CHART_FONT = "'Prompt', -apple-system, BlinkMacSystemFont, sans-serif";

    function isDarkTheme() {
        return (document.documentElement.getAttribute('data-bs-theme') || 'light') === 'dark';
    }

    function chartIsTH() {
        return !window.I18N || window.I18N.getLang() !== 'en';
    }

    function getChartPalette() {
        const isDark = isDarkTheme();
        return {
            isDark,
            font: CHART_FONT,
            text: isDark ? '#E8F0FA' : '#10243F',
            muted: isDark ? '#9BB0C8' : '#4A6280',
            grid: isDark ? 'rgba(107, 168, 224, 0.14)' : 'rgba(31, 95, 168, 0.10)',
            tooltipBg: isDark ? 'rgba(14, 23, 40, 0.96)' : 'rgba(255, 255, 255, 0.97)',
            tooltipBorder: isDark ? 'rgba(107, 168, 224, 0.24)' : 'rgba(31, 95, 168, 0.16)',
            surface: isDark ? '#121C2E' : '#FFFFFF',
            blue: isDark ? '#6BA8E0' : '#1F5FA8',
            navy: isDark ? '#8BBBE8' : '#163A66',
            green: isDark ? '#7DAB90' : '#2F6B4F',
            red: isDark ? '#F87171' : '#B91C1C',
            orange: isDark ? '#F59E0B' : '#B45309',
            colors: [
                '#2563EB', '#10B981', '#F59E0B', '#8B5CF6', '#EC4899',
                '#06B6D4', '#F97316', '#14B8A6', '#6366F1', '#64748B'
            ]
        };
    }

    function formatCompactTHB(value) {
        const n = Number(value || 0);
        if (Math.abs(n) >= 1000000) return '฿' + (n / 1000000).toFixed(2) + 'M';
        if (Math.abs(n) >= 1000) return '฿' + (n / 1000).toFixed(1) + 'k';
        return '฿' + n.toLocaleString('en-US', { maximumFractionDigits: 0 });
    }

    function chartPlugins() {
        return (typeof ChartDataLabels !== 'undefined') ? [ChartDataLabels] : [];
    }

    function chartTooltip(pal, callbacks) {
        return {
            backgroundColor: pal.tooltipBg,
            titleColor: pal.text,
            bodyColor: pal.text,
            borderColor: pal.tooltipBorder,
            borderWidth: 1,
            padding: 12,
            boxPadding: 6,
            cornerRadius: 12,
            displayColors: true,
            usePointStyle: true,
            caretSize: 6,
            titleFont: { family: pal.font, size: 12, weight: '700' },
            bodyFont: { family: pal.font, size: 12, weight: '500' },
            callbacks: callbacks || {}
        };
    }

    function chartLegend(pal, display) {
        return {
            display: display !== false,
            position: 'top',
            align: 'start',
            labels: {
                color: pal.text,
                boxWidth: 10,
                boxHeight: 10,
                padding: 12,
                usePointStyle: true,
                pointStyle: 'circle',
                font: { family: pal.font, size: 11, weight: '600' }
            }
        };
    }

    function chartScales(pal, opts) {
        opts = opts || {};
        const yTick = opts.yTick || function (v) {
            return '฿' + Number(v).toLocaleString('en-US', { maximumFractionDigits: 0 });
        };
        return {
            x: {
                grid: { display: false },
                border: { display: false },
                ticks: {
                    color: pal.muted,
                    maxTicksLimit: opts.maxXTicks || 6,
                    maxRotation: 0,
                    autoSkip: true,
                    font: { size: 10, family: pal.font }
                },
                title: opts.xTitle ? {
                    display: true,
                    text: opts.xTitle,
                    color: pal.muted,
                    font: { size: 11, weight: '600', family: pal.font },
                    padding: { top: 6 }
                } : { display: false }
            },
            y: {
                grid: { color: pal.grid, drawTicks: false },
                border: { display: false },
                ticks: {
                    color: pal.muted,
                    font: { size: 10, family: pal.font },
                    callback: yTick,
                    padding: 6
                },
                title: opts.yTitle ? {
                    display: true,
                    text: opts.yTitle,
                    color: pal.muted,
                    font: { size: 11, weight: '600', family: pal.font }
                } : { display: false }
            }
        };
    }

    function lastIndexWithValue(data) {
        for (let i = (data || []).length - 1; i >= 0; i--) {
            if (data[i] != null && data[i] !== '') return i;
        }
        return -1;
    }

    function lastValueLabel(pal, formatter, color) {
        return {
            display: function (ctx) {
                return ctx.dataIndex === lastIndexWithValue(ctx.dataset.data);
            },
            align: 'top',
            anchor: 'end',
            offset: 4,
            clamp: true,
            clip: false,
            backgroundColor: color || pal.blue,
            color: '#FFFFFF',
            borderRadius: 6,
            padding: { top: 3, bottom: 3, left: 6, right: 6 },
            font: { family: pal.font, weight: '700', size: 10 },
            formatter: formatter
        };
    }

    function sparseValueLabels(pal, formatter, step) {
        return {
            align: 'top',
            offset: 6,
            clamp: true,
            color: pal.text,
            font: { family: pal.font, weight: '600', size: 10 },
            display: function (ctx) {
                const len = (ctx.dataset.data || []).length;
                const stride = step || Math.max(1, Math.ceil(len / 6));
                return ctx.dataIndex === 0 || ctx.dataIndex === len - 1 || (ctx.dataIndex % stride === 0);
            },
            formatter: formatter
        };
    }

    function markerLabels(kind, pal) {
        const th = chartIsTH();
        const text = kind === 'BUY' ? (th ? 'ซื้อ' : 'BUY') : (th ? 'ขาย' : 'SELL');
        return {
            display: function (ctx) {
                if (window.innerWidth < 576) return false;
                const data = ctx.dataset.data || [];
                if (data[ctx.dataIndex] == null) return false;
                const idxs = [];
                data.forEach(function (v, i) { if (v != null) idxs.push(i); });
                const maxLabels = window.innerWidth < 992 ? 3 : 6;
                if (idxs.length <= maxLabels) return true;
                const pos = idxs.indexOf(ctx.dataIndex);
                const stride = Math.ceil(idxs.length / maxLabels);
                return pos === 0 || pos === idxs.length - 1 || (pos % stride === 0);
            },
            align: kind === 'BUY' ? 'bottom' : 'top',
            offset: 4,
            clamp: true,
            color: kind === 'BUY' ? pal.green : pal.red,
            font: { family: pal.font, weight: '700', size: 9 },
            formatter: function () { return text; }
        };
    }

    function donutLabels() {
        // Always hidden on slices to prevent overlapping labels on small slices & center callouts.
        return { display: false };
    }

    function donutOptions(pal, sumData, onActiveChange, labelFmt) {
        return {
            responsive: true,
            maintainAspectRatio: false,
            cutout: '72%',
            layout: { padding: 10 },
            animation: { duration: 420, easing: 'easeOutQuart' },
            plugins: {
                legend: { display: false },
                datalabels: { display: false },
                tooltip: chartTooltip(pal, {
                    label: labelFmt || function (ctx) {
                        const val = Number(ctx.parsed || 0);
                        const pct = sumData > 0 ? ((val / sumData) * 100).toFixed(1) : '0.0';
                        return ' ' + ctx.label + ': ' + formatTHB(val) + ' (' + pct + '%)';
                    }
                })
            },
            onHover: function (evt, elements) {
                if (evt && evt.native && evt.native.target) {
                    evt.native.target.style.cursor = (elements && elements.length) ? 'pointer' : 'default';
                }
                if (typeof onActiveChange === 'function') {
                    onActiveChange((elements && elements.length) ? elements[0].index : -1, 'hover');
                }
            },
            onClick: function (_evt, elements) {
                if (typeof onActiveChange === 'function') {
                    onActiveChange((elements && elements.length) ? elements[0].index : -1, 'click');
                }
            }
        };
    }

    const _resizeCallbacks = [];
    let _resizeTimer = null;
    function onDebouncedResize(cb) {
        if (typeof cb !== 'function') return;
        _resizeCallbacks.push(cb);
    }
    window.addEventListener('resize', function () {
        if (_resizeTimer) clearTimeout(_resizeTimer);
        _resizeTimer = setTimeout(function () {
            _resizeCallbacks.forEach(function (fn) {
                try { fn(); } catch (e) {}
            });
        }, 180);
    }, { passive: true });

    function makeAreaGradient(ctx, height, rgb, alphaTop) {
        const g = ctx.createLinearGradient(0, 0, 0, height || 280);
        g.addColorStop(0, 'rgba(' + rgb + ', ' + (alphaTop || 0.28) + ')');
        g.addColorStop(1, 'rgba(' + rgb + ', 0)');
        return g;
    }

    const chartKit = {
        font: CHART_FONT,
        isDark: isDarkTheme,
        isTH: chartIsTH,
        plugins: chartPlugins,
        tooltip: chartTooltip,
        legend: chartLegend,
        scales: chartScales,
        lastLabel: lastValueLabel,
        sparseLabels: sparseValueLabels,
        markerLabel: markerLabels,
        donutLabel: donutLabels,
        donutOptions: donutOptions,
        onResize: onDebouncedResize,
        gradient: makeAreaGradient,
        compactTHB: formatCompactTHB
    };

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
        chart: chartKit,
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
        const resizeCharts = () => {
            if (!window.Chart) return;
            const registry = window.Chart.instances;
            if (!registry) return;
            const charts = typeof registry.forEach === 'function'
                ? (() => { const list = []; registry.forEach((chart) => list.push(chart)); return list; })()
                : Object.values(registry);
            charts.forEach((chart) => {
                try { if (chart && typeof chart.resize === 'function') chart.resize(); } catch (err) {}
            });
        };
        window.addEventListener('resize', resizeCharts);
        window.addEventListener('orientationchange', () => setTimeout(resizeCharts, 180));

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
                if (!data || data.ok === false || !Array.isArray(data.notifications)) {
                    listEls.forEach((listEl) => {
                        listEl.innerHTML = '<div class="p-3 text-center text-secondary small">โหลดการแจ้งเตือนไม่สำเร็จ</div>';
                    });
                    return;
                }
                const items = data.notifications;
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

        // iOS-style pull to refresh with light haptic feedback
        const ptr = document.getElementById('ptrIndicator');
        let ptrStartY = 0;
        let ptrDelta = 0;
        let ptrArmed = false;
        const ptrHaptic = () => {
            try { if (navigator.vibrate) navigator.vibrate(12); } catch (err) {}
        };
        document.addEventListener('touchstart', (e) => {
            if (!e.touches || e.touches.length !== 1) return;
            if (window.scrollY > 2) return;
            if (e.target.closest('input, textarea, select, .modal, .web-chat-panel, .ios-more-sheet, .modern-select-sheet')) return;
            ptrStartY = e.touches[0].clientY;
            ptrDelta = 0;
            ptrArmed = true;
        }, { passive: true });
        document.addEventListener('touchmove', (e) => {
            if (!ptrArmed || !e.touches) return;
            ptrDelta = e.touches[0].clientY - ptrStartY;
            if (ptr && ptrDelta > 12 && window.scrollY <= 2) {
                const shown = Math.min(ptrDelta, 92);
                ptr.classList.add('is-visible');
                ptr.style.transform = 'translate(-50%, ' + Math.max(8, shown - 28) + 'px)';
                ptr.classList.toggle('is-ready', shown >= 72);
            }
        }, { passive: true });
        document.addEventListener('touchend', () => {
            if (!ptrArmed) return;
            ptrArmed = false;
            const ready = ptrDelta >= 72 && window.scrollY <= 2;
            if (ptr) {
                ptr.classList.remove('is-visible', 'is-ready');
                ptr.style.transform = '';
            }
            if (ready) {
                ptrHaptic();
                window.location.reload();
            }
            ptrDelta = 0;
        }, { passive: true });
    });

    function bindComposer(textarea) {
        if (!textarea || textarea.dataset.composerReady === '1') return;
        textarea.dataset.composerReady = '1';
        const form = textarea.closest('form');
        const counter = form ? form.querySelector('[data-composer-count]') : null;
        const max = parseInt(textarea.getAttribute('maxlength') || '2000', 10);

        function sync() {
            textarea.style.height = 'auto';
            textarea.style.height = Math.min(textarea.scrollHeight, 220) + 'px';
            if (counter) counter.textContent = String(textarea.value.length) + '/' + String(max);
        }

        textarea.addEventListener('input', sync);
        if (form) {
            form.addEventListener('submit', function () {
                setTimeout(sync, 0);
            });
        }
        sync();
    }

    document.querySelectorAll('.social-composer-modern .social-composer-input').forEach(bindComposer);
})();
