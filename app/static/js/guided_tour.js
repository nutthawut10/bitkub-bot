/* ==========================================================================
   Stupid Bot — Interactive Animated Guided Product Tour (guided_tour.js)
   Pure vanilla JS + SVG spotlight mask with smooth rAF cutout morphing.
   ========================================================================== */
(function () {
    'use strict';

    const WELCOME_KEY = 'stupidbot_tour_welcome_v1';

    function isEN() {
        return (document.documentElement.getAttribute('lang') || 'th') === 'en';
    }

    const TOURS = {
        '/dashboard': [
            {
                sel: '#walletViewSeg',
                th: { title: 'สลับดูพอร์ตจริง & พอร์ตจำลอง', body: 'กดตรงนี้เพื่อสลับระหว่างยอดเงินจริงบน Bitkub กับพอร์ตจำลอง ฿100,000 ได้ทันที โดยไม่กระทบข้อมูลจริงของคุณ' },
                en: { title: 'Switch Live & Paper Wallet', body: 'Toggle cleanly between your real Bitkub balance and the ฿100,000 Paper Simulation wallet anytime.' }
            },
            {
                sel: '#allocationDonutChart',
                th: { title: 'สัดส่วนสินทรัพย์แบบอินเทอร์แอคทีฟ', body: 'แตะหรือชี้ที่ชิ้นกราฟหรือปุ่มเหรียญด้านล่าง เพื่อดูมูลค่าและเปอร์เซ็นต์ตรงกลางวงแบบไม่ซ้อนทับกัน' },
                en: { title: 'Interactive Allocation Donut', body: 'Hover or tap any slice or legend pill below to inspect exact THB value and share right in the center.' }
            },
            {
                sel: '#liveTradeChart',
                th: { title: 'กราฟราคาสด Bitkub + EMA20/50', body: 'เลือกช่วงเวลา 7D ถึง 5Y ได้ พร้อมปุ่ม Live 60s สำหรับอัปเดตอัตโนมัติ และจุดสีแสดงประวัติซื้อ-ขายของคุณ' },
                en: { title: 'Live Bitkub Price & EMA Chart', body: 'Switch between 7D–5Y timeframes, pause/resume Live 60s auto-refresh, and view your BUY/SELL markers.' }
            },
            {
                sel: '#quick-trade',
                th: { title: 'ซื้อ-ขายด่วนในคลิกเดียว', body: 'เลือกโหมดจริงหรือจำลอง เลือกเหรียญ กดปุ่มลัด ฿100 / 25% / MAX แล้วกดยืนยันคำสั่งซื้อ-ขายได้ทันที' },
                en: { title: 'Quick Manual Trade', body: 'Choose Live or Paper mode, pick a coin, tap quick preset pills (฿100 / 25% / MAX), and submit instantly.' }
            },
            {
                sel: '#activity-section',
                th: { title: 'ประวัติรายการ & ส่งออก CSV', body: 'ตรวจสอบประวัติซื้อ-ขายและฝาก/ถอนย้อนหลังเป็นเวลาไทย (BKK) พร้อมปุ่ม CSV สำหรับดาวน์โหลดไปเปิดใน Excel' },
                en: { title: 'Activity History & CSV Export', body: 'Review trades and transfers in Bangkok time (UTC+7), and click CSV to download a clean Excel-ready report.' }
            },
            {
                sel: '[data-open-cmdk]',
                th: { title: 'ค้นหาเมนู & คำสั่งด่วน (Ctrl+K)', body: 'กด Ctrl+K (หรือ Cmd+K) เมื่อไหร่ก็ได้ เพื่อกระโดดไปยังหน้าอื่น เปิดคู่มือ สลับธีม หรือดาวน์โหลด CSV อย่างรวดเร็ว' },
                en: { title: 'Quick Command Palette (Ctrl+K)', body: 'Press Ctrl+K (or Cmd+K) anytime to jump across pages, start tours, toggle theme, or export CSV fast.' }
            }
        ],
        '/bot': [
            {
                sel: '#botWorkspaceTabs',
                th: { title: 'ศูนย์ควบคุมบอทเทรดอัตโนมัติ', body: 'สลับดูบอทที่กำลังทำงาน สร้างบอทใหม่ หรือให้ Groq AI ช่วยวิเคราะห์เหรียญและแนะนำกลยุทธ์จากตรงนี้' },
                en: { title: 'Automated Bot Workspace', body: 'Switch between active bots, creating new strategies, and live Groq AI coin analysis.' }
            },
            {
                sel: '#riskFilterBar',
                th: { title: 'กรองตามระดับความเสี่ยง', body: 'เลือกดูเฉพาะกลยุทธ์เสี่ยงต่ำ กลาง หรือสูง เพื่อจัดการพอร์ตให้เหมาะกับสไตล์การลงทุนของคุณ' },
                en: { title: 'Filter by Risk Level', body: 'Filter strategies by Low, Medium, or High risk to match your portfolio comfort zone.' }
            },
            {
                sel: '#createStrategyCard',
                th: { title: 'ตั้งค่าบอทได้หลายกลยุทธ์', body: 'รองรับ DCA, Rebalance, Grid, RSI, EMA, Momentum และ Groq AI พร้อมกำหนด Stop-Loss / Take-Profit และโหมดจำลอง' },
                en: { title: 'Multi-Strategy Bot Builder', body: 'Configure DCA, Rebalance, Grid, RSI, EMA, Momentum, or Groq AI with Stop-Loss / Take-Profit and Paper mode.' }
            }
        ],
        '/smart-trade': [
            {
                sel: '#stPriceChart',
                th: { title: 'กราฟวางแผนจุดเข้า + TP/SL', body: 'กราฟจะแสดงเส้น Entry, TP1–TP3 และ Stop-Loss ให้เห็นชัดเจนบนราคาจริงของ Bitkub ก่อนกดส่งออเดอร์' },
                en: { title: 'Visual Entry + TP/SL Chart', body: 'Preview your exact Entry, TP1–TP3, and Stop-Loss price lines over live Bitkub prices before executing.' }
            },
            {
                sel: '#stModeSeg',
                th: { title: 'สลับเทรดจริง / ทดลองจำลอง', body: 'ทดสอบตั้งคำสั่ง SmartTrade แบบ Split Take-Profit ด้วยเงินจำลองก่อนใช้เงินจริงได้ตลอดเวลา' },
                en: { title: 'Live vs Paper Mode', body: 'Test Split Take-Profit SmartTrade setups risk-free in Paper mode before switching to Live.' }
            }
        ],
        '/simulation': [
            {
                sel: '#simStudioRoot .ios-card',
                th: { title: 'ยอดรวมพอร์ตจำลองแบบเรียลไทม์', body: 'ติดตามกำไร/ขาดทุนแบบอัปเดตสดทุก 10 วินาที เติมเงินปลอม โอนข้ามพอร์ต หรือรีเซ็ตทุนเริ่มต้นได้ไม่จำกัด' },
                en: { title: 'Live Paper Portfolio Summary', body: 'Track real-time P&L updated every 10s, deposit virtual THB, transfer between vaults, or reset capital anytime.' }
            },
            {
                sel: '#simVaultGrid',
                th: { title: 'แบ่งพอร์ตย่อย (Sub-Portfolios)', body: 'แยกเงินจำลองเป็นพอร์ตเทรด พอร์ตออมระยะยาว และล็อกไม่ให้เผลอใช้เงินได้เหมือนกระเป๋าจริง' },
                en: { title: 'Sub-Portfolio Vaults', body: 'Separate virtual funds into trading/saving vaults and lock vaults to keep capital disciplined.' }
            },
            {
                sel: '#simOrderTypeSeg',
                th: { title: 'ส่งคำสั่ง Market & Limit', body: 'ทดลองเทรดด้วยราคาจริงจาก Bitkub รองรับทั้งซื้อ/ขายทันที (Market) และตั้งรอราคาเป้าหมาย (Limit)' },
                en: { title: 'Market & Limit Order Terminal', body: 'Place simulated Market or Limit orders against live Bitkub prices with realistic 0.25% fees.' }
            },
            {
                sel: '#simBottomTabs',
                th: { title: 'ดูถือครอง Limit ประวัติ และกราฟพอร์ต', body: 'สลับแท็บเพื่อเช็กกำไรรายเหรียญ ยกเลิก Limit หรือดูกราฟโดนัทและเส้น Equity Curve ของพอร์ตจำลอง' },
                en: { title: 'Holdings, Orders, History & Charts', body: 'Switch tabs to inspect coin P&L, cancel open Limit orders, or explore your interactive donut & equity curve.' }
            }
        ],
        '/community': [
            {
                sel: '.social-filter-bar',
                th: { title: 'กรองโพสต์และมุมมองตลาด', body: 'ค้นหาไอเดียเทรดตามเหรียญ มุมมอง Bullish/Bearish หรือโพสต์ที่มีการแชร์บอทจากนักเทรดคนอื่น' },
                en: { title: 'Filter Posts & Sentiment', body: 'Discover trade ideas by coin, Bullish/Bearish sentiment, or posts with cloneable bot strategies.' }
            },
            {
                sel: '#social-feed-list',
                th: { title: 'ฟีดชุมชน & โคลนบอท', body: 'กดไลก์ คอมเมนต์ ติดตามสมาชิก และกดนำบอทที่เพื่อนแชร์ไปลองรันในพอร์ตจำลองของคุณได้ทันที' },
                en: { title: 'Community Feed & Bot Cloning', body: 'Like, comment, follow traders, and clone shared bot strategies straight into your Paper wallet.' }
            }
        ],
        '/settings': [
            {
                sel: '#settingsTabBar',
                th: { title: 'จัดการ API, แจ้งเตือน & บัญชี', body: 'สลับแท็บเพื่อตั้งค่า Bitkub API Key, เชื่อม LINE / Telegram / Discord, Webhook และความปลอดภัยบัญชี' },
                en: { title: 'API, Alerts & Account Settings', body: 'Switch tabs to manage Bitkub API keys, LINE/Telegram/Discord alerts, TradingView webhook, and security.' }
            }
        ]
    };

    const FALLBACK_TOUR = [
        {
            sel: '.ios-sidebar-link, .ios-tab-bar',
            th: { title: 'เมนูนำทางหลัก', body: 'สลับไปยังแดชบอร์ด บอท SmartTrade พอร์ตจำลอง กระเป๋าเงิน ชุมชน และตั้งค่าได้สะดวกจากแถบนี้' },
            en: { title: 'Main Navigation', body: 'Jump cleanly between Dashboard, Bots, SmartTrade, Simulation, Wallets, Community, and Settings.' }
        },
        {
            sel: '#webChatLauncher',
            th: { title: 'ผู้ช่วย AI Stupid Bot', body: 'กดปุ่มแชทมุมขวาล่างเพื่อถามคำถาม สรุปพอร์ต วิเคราะห์เหรียญสด หรือตั้งแจ้งเตือนราคาได้ตลอดเวลา' },
            en: { title: 'Stupid Bot AI Assistant', body: 'Tap the chat button to summarize your portfolio, analyze live coins, or set price alerts.' }
        }
    ];

    function normalizePath(pathname) {
        const p = (pathname || window.location.pathname || '/').replace(/\/+$/, '') || '/';
        if (TOURS[p]) return p;
        for (const k of Object.keys(TOURS)) {
            if (p.startsWith(k + '/')) return k;
        }
        return p;
    }

    function isVisible(el) {
        if (!el) return false;
        const style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
        const r = el.getBoundingClientRect();
        return r.width > 4 && r.height > 4;
    }

    function resolveSteps(path) {
        const raw = TOURS[normalizePath(path)] || FALLBACK_TOUR;
        const steps = [];
        raw.forEach((item) => {
            const parts = String(item.sel || '').split(',');
            let el = null;
            for (const p of parts) {
                const candidate = document.querySelector(p.trim());
                if (isVisible(candidate)) { el = candidate; break; }
            }
            if (el) steps.push({ el, th: item.th, en: item.en });
        });
        return steps;
    }

    let state = {
        active: false,
        steps: [],
        idx: 0,
        root: null,
        rectEl: null,
        ringEl: null,
        popoverEl: null,
        rafId: 0,
        curBox: { x: 0, y: 0, w: 0, h: 0 },
        keyHandler: null,
        resizeHandler: null,
        scrollHandler: null,
        scrollRaf: 0
    };

    function createOverlay() {
        const root = document.createElement('div');
        root.className = 'sb-tour-root';
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-modal', 'true');
        root.setAttribute('aria-label', isEN() ? 'Guided Product Tour' : 'คู่มือแนะนำการใช้งาน');

        const maskId = 'sb-tour-mask-' + Math.floor(Math.random() * 1e6);
        root.innerHTML = `
            <svg class="sb-tour-svg" width="100%" height="100%" preserveAspectRatio="none">
                <defs>
                    <mask id="${maskId}">
                        <rect x="0" y="0" width="100%" height="100%" fill="#ffffff"></rect>
                        <rect class="js-tour-hole" x="0" y="0" width="0" height="0" rx="14" ry="14" fill="#000000"></rect>
                    </mask>
                </defs>
                <rect x="0" y="0" width="100%" height="100%" fill="rgba(7, 14, 26, 0.62)" mask="url(#${maskId})"></rect>
            </svg>
            <div class="sb-tour-ring" aria-hidden="true"></div>
            <div class="sb-tour-popover" role="document"></div>
        `;
        document.body.appendChild(root);
        state.root = root;
        state.rectEl = root.querySelector('.js-tour-hole');
        state.ringEl = root.querySelector('.sb-tour-ring');
        state.popoverEl = root.querySelector('.sb-tour-popover');

        root.querySelector('.sb-tour-svg').addEventListener('click', (e) => {
            if (e.target === e.currentTarget || e.target.tagName === 'rect') stopTour(true);
        });

        requestAnimationFrame(() => root.classList.add('is-open'));
    }

    function applyBox(b) {
        if (!state.rectEl || !state.ringEl) return;
        const x = Math.max(0, b.x);
        const y = Math.max(0, b.y);
        const w = Math.max(0, b.w);
        const h = Math.max(0, b.h);
        state.rectEl.setAttribute('x', x.toFixed(1));
        state.rectEl.setAttribute('y', y.toFixed(1));
        state.rectEl.setAttribute('width', w.toFixed(1));
        state.rectEl.setAttribute('height', h.toFixed(1));
        state.ringEl.style.left = x.toFixed(1) + 'px';
        state.ringEl.style.top = y.toFixed(1) + 'px';
        state.ringEl.style.width = w.toFixed(1) + 'px';
        state.ringEl.style.height = h.toFixed(1) + 'px';
    }

    function animateBoxTo(targetBox) {
        if (state.rafId) cancelAnimationFrame(state.rafId);
        const start = { ...state.curBox };
        const t0 = performance.now();
        const dur = (start.w === 0 && start.h === 0) ? 1 : 340;
        function tick(now) {
            const p = Math.min(1, (now - t0) / dur);
            const ease = 1 - Math.pow(1 - p, 3);
            state.curBox = {
                x: start.x + (targetBox.x - start.x) * ease,
                y: start.y + (targetBox.y - start.y) * ease,
                w: start.w + (targetBox.w - start.w) * ease,
                h: start.h + (targetBox.h - start.h) * ease
            };
            applyBox(state.curBox);
            if (p < 1) state.rafId = requestAnimationFrame(tick);
        }
        state.rafId = requestAnimationFrame(tick);
    }

    function clamp(val, min, max) {
        return Math.max(min, Math.min(max, val));
    }

    function positionPopover(box) {
        const pop = state.popoverEl;
        if (!pop) return;
        const vw = window.innerWidth;
        const vh = window.innerHeight;
        const pad = 12;
        const gap = 14;
        const popW = Math.min(350, vw - pad * 2);
        pop.style.width = popW + 'px';
        const popH = pop.offsetHeight || 190;

        let top = box.y + box.h + gap;
        if (top + popH > vh - pad) {
            // Try above
            const above = box.y - popH - gap;
            if (above >= pad) {
                top = above;
            } else {
                // Anchor near bottom safe viewport area for tall sections on mobile
                top = vh - popH - pad;
            }
        }
        let left = box.x + (box.w / 2) - (popW / 2);
        left = clamp(left, pad, vw - popW - pad);
        top = clamp(top, pad, vh - popH - pad);

        pop.style.left = left.toFixed(0) + 'px';
        pop.style.top = top.toFixed(0) + 'px';
    }

    function targetBoxOf(el) {
        const r = el.getBoundingClientRect();
        const pad = 6;
        const vw = window.innerWidth;
        const vh = window.innerHeight;
        const x = clamp(r.left - pad, 4, vw - 16);
        const y = clamp(r.top - pad, 4, vh - 16);
        const w = clamp(r.width + pad * 2, 24, vw - x - 4);
        const h = clamp(r.height + pad * 2, 24, Math.min(vh - y - 4, vh * 0.72));
        return { x, y, w, h };
    }

    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function renderStep(animateScroll) {
        if (!state.active || !state.steps.length) return;
        const step = state.steps[state.idx];
        const total = state.steps.length;
        const en = isEN();
        const copy = en ? step.en : step.th;
        const pct = Math.round(((state.idx + 1) / total) * 100);
        const isFirst = state.idx === 0;
        const isLast = state.idx === total - 1;

        const dots = state.steps.map((_, i) => `<span class="sb-tour-dot ${i === state.idx ? 'active' : ''}"></span>`).join('');
        state.popoverEl.innerHTML = `
            <div class="sb-tour-header">
                <span class="sb-tour-step-pill">${en ? 'Step' : 'ขั้นที่'} ${state.idx + 1} / ${total}</span>
                <button type="button" class="sb-tour-close" data-tour-action="close" aria-label="${en ? 'Close' : 'ปิด'}">&times;</button>
            </div>
            <h6 class="sb-tour-title">${esc(copy.title)}</h6>
            <p class="sb-tour-body">${esc(copy.body)}</p>
            <div class="sb-tour-progress"><div class="sb-tour-progress-bar" style="width:${pct}%"></div></div>
            <div class="sb-tour-footer">
                <div class="sb-tour-dots" aria-hidden="true">${dots}</div>
                <div class="sb-tour-btn-row">
                    ${isFirst
                        ? `<button type="button" class="ios-btn-secondary ios-btn-sm px-2" data-tour-action="close">${en ? 'Skip' : 'ข้าม'}</button>`
                        : `<button type="button" class="ios-btn-secondary ios-btn-sm px-2" data-tour-action="prev">${en ? 'Back' : 'ย้อนกลับ'}</button>`}
                    <button type="button" class="ios-btn-primary ios-btn-sm px-3 fw-semibold" data-tour-action="${isLast ? 'done' : 'next'}">
                        ${isLast ? (en ? 'Done' : 'เสร็จสิ้น') : (en ? 'Next' : 'ถัดไป')}
                    </button>
                </div>
            </div>
            <div class="sb-tour-hint d-none d-md-flex">
                <span>← → ${en ? 'Navigate' : 'เลื่อนขั้น'}</span>
                <span>Esc ${en ? 'Close' : 'ปิด'}</span>
            </div>
        `;

        state.popoverEl.querySelectorAll('[data-tour-action]').forEach((btn) => {
            btn.addEventListener('click', () => {
                const act = btn.getAttribute('data-tour-action');
                if (act === 'next') goTo(state.idx + 1);
                else if (act === 'prev') goTo(state.idx - 1);
                else stopTour(true);
            });
        });

        if (animateScroll) {
            try { step.el.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' }); } catch (e) {}
        }

        const place = () => {
            if (!state.active) return;
            const box = targetBoxOf(step.el);
            animateBoxTo(box);
            positionPopover(box);
        };
        if (animateScroll) {
            place();
            setTimeout(place, 320);
        } else {
            place();
        }
    }

    function goTo(newIdx) {
        if (newIdx < 0 || newIdx >= state.steps.length) return;
        state.idx = newIdx;
        renderStep(true);
    }

    function stopTour(markSeen) {
        if (!state.active) return;
        state.active = false;
        if (state.rafId) cancelAnimationFrame(state.rafId);
        if (state.scrollRaf) cancelAnimationFrame(state.scrollRaf);
        if (state.keyHandler) document.removeEventListener('keydown', state.keyHandler);
        if (state.resizeHandler) window.removeEventListener('resize', state.resizeHandler);
        if (state.scrollHandler) window.removeEventListener('scroll', state.scrollHandler);
        if (state.root) {
            const el = state.root;
            el.classList.remove('is-open');
            setTimeout(() => el.remove(), 220);
        }
        state.root = null;
        state.steps = [];
        state.curBox = { x: 0, y: 0, w: 0, h: 0 };
        if (markSeen) {
            try { localStorage.setItem(WELCOME_KEY, '1'); } catch (e) {}
        }
    }

    function startTour(path) {
        // Close mobile More Sheet if open
        const sheetClose = document.querySelector('#iosMoreSheet [data-close-more-sheet]');
        if (document.getElementById('iosMoreSheet')?.classList.contains('open') && sheetClose) {
            sheetClose.click();
        }
        // Remove welcome banner if shown
        const banner = document.getElementById('sbTourWelcomeBanner');
        if (banner) banner.remove();

        const steps = resolveSteps(path);
        if (!steps.length) {
            if (window.IOSUI && window.IOSUI.toast) {
                window.IOSUI.toast(isEN() ? 'No tour items on this page.' : 'หน้านี้ยังไม่มีจุดแนะนำเพิ่มเติม', 'info');
            }
            return;
        }
        if (state.active) stopTour(false);
        state.active = true;
        state.steps = steps;
        state.idx = 0;
        state.curBox = { x: 0, y: 0, w: 0, h: 0 };
        createOverlay();

        state.keyHandler = (e) => {
            if (!state.active) return;
            if (e.key === 'Escape') { e.preventDefault(); stopTour(true); }
            else if (e.key === 'ArrowRight') {
                if (state.idx < state.steps.length - 1) goTo(state.idx + 1);
                else stopTour(true);
            } else if (e.key === 'Enter') {
                if (e.target && e.target.closest && e.target.closest('button, a, input, select, textarea')) return;
                if (state.idx < state.steps.length - 1) goTo(state.idx + 1);
                else stopTour(true);
            } else if (e.key === 'ArrowLeft') {
                if (state.idx > 0) goTo(state.idx - 1);
            }
        };
        const syncSpot = () => {
            if (!state.active) return;
            const step = state.steps[state.idx];
            if (!step) return;
            const box = targetBoxOf(step.el);
            state.curBox = box;
            applyBox(box);
            positionPopover(box);
        };
        state.resizeHandler = syncSpot;
        state.scrollHandler = () => {
            if (state.scrollRaf) return;
            state.scrollRaf = requestAnimationFrame(() => {
                state.scrollRaf = 0;
                syncSpot();
            });
        };
        document.addEventListener('keydown', state.keyHandler);
        window.addEventListener('resize', state.resizeHandler, { passive: true });
        window.addEventListener('scroll', state.scrollHandler, { passive: true });
        renderStep(true);
    }

    function maybeShowWelcomeBanner() {
        if (window.location.pathname !== '/dashboard') return;
        try {
            if (localStorage.getItem(WELCOME_KEY) === '1') return;
        } catch (e) { return; }
        if (document.getElementById('sbTourWelcomeBanner')) return;
        const steps = resolveSteps('/dashboard');
        if (!steps.length) return;

        const en = isEN();
        const banner = document.createElement('div');
        banner.id = 'sbTourWelcomeBanner';
        banner.className = 'sb-tour-welcome-banner';
        banner.innerHTML = `
            <div class="d-flex align-items-start justify-content-between gap-2 mb-1">
                <div class="fw-bold small">${en ? 'New to Stupid Bot?' : 'เพิ่งเข้ามาใช้งานใช่ไหม?'}</div>
                <button type="button" class="sb-tour-close" style="width:22px;height:22px;" aria-label="Close">&times;</button>
            </div>
            <div class="text-secondary" style="font-size:0.78rem;line-height:1.45;">
                ${en ? 'Take a quick animated tour of every key feature on this page.' : 'ลองดูทัวร์แอนิเมชันสั้น ๆ พาไปรู้จักทุกจุดสำคัญบนหน้าแดชบอร์ด'}
            </div>
            <div class="d-flex gap-2 mt-2">
                <button type="button" class="ios-btn-primary ios-btn-sm px-3 fw-semibold" id="sbTourStartNow">${en ? 'Start Tour' : 'เริ่มแนะนำเลย'}</button>
                <button type="button" class="ios-btn-secondary ios-btn-sm px-2" id="sbTourDismiss">${en ? 'Later' : 'ไว้ทีหลัง'}</button>
            </div>
        `;
        document.body.appendChild(banner);
        const dismiss = () => {
            try { localStorage.setItem(WELCOME_KEY, '1'); } catch (e) {}
            banner.remove();
        };
        banner.querySelector('.sb-tour-close').addEventListener('click', dismiss);
        banner.querySelector('#sbTourDismiss').addEventListener('click', dismiss);
        banner.querySelector('#sbTourStartNow').addEventListener('click', () => startTour('/dashboard'));
    }

    document.addEventListener('DOMContentLoaded', () => {
        document.querySelectorAll('[data-start-tour]').forEach((btn) => {
            btn.addEventListener('click', (e) => {
                e.preventDefault();
                startTour();
            });
        });
        setTimeout(maybeShowWelcomeBanner, 1800);
    });

    window.StupidBotTour = { start: startTour, stop: () => stopTour(true) };
})();
