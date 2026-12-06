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
            metaTheme.setAttribute('content', theme === 'dark' ? '#070b14' : '#f2f4f8');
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

    // Expose global helper for @app-views scripts
    window.IOSUI = {
        getTheme: () => document.documentElement.getAttribute('data-bs-theme') || getPreferredTheme(),
        setTheme: applyTheme,
        toggleTheme,
        getChartPalette,
        formatTHB,
        toast: showToast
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
