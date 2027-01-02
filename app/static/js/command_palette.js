/* ==========================================================================
   Stupid Bot — Global Command Palette (Ctrl+K / Cmd+K)
   Pure vanilla JS instant search across navigation & quick actions.
   ========================================================================== */
(function () {
    'use strict';

    let backdrop = null;
    let inputEl = null;
    let listEl = null;
    let activeIdx = 0;
    let visibleItems = [];

    function isEN() {
        return (document.documentElement.getAttribute('lang') || 'th') === 'en';
    }

    function buildCommands() {
        const en = isEN();
        const isAdmin = document.body && document.body.dataset.isAdmin === '1';
        const cmds = [
            // Navigation
            { group: en ? 'Pages' : 'ไปที่หน้า', icon: 'fa-gauge-high', label: en ? 'Dashboard' : 'แดชบอร์ด', meta: '/dashboard', kw: 'home dash portfolio พอร์ต หน้าหลัก', run: () => { location.href = '/dashboard'; } },
            { group: en ? 'Pages' : 'ไปที่หน้า', icon: 'fa-robot', label: en ? 'Bots & Strategies' : 'บอท & กลยุทธ์', meta: '/bot', kw: 'dca grid rsi ai บอท กลยุทธ์', run: () => { location.href = '/bot'; } },
            { group: en ? 'Pages' : 'ไปที่หน้า', icon: 'fa-bullseye', label: 'SmartTrade', meta: '/smart-trade', kw: 'tp sl limit smart เทรด', run: () => { location.href = '/smart-trade'; } },
            { group: en ? 'Pages' : 'ไปที่หน้า', icon: 'fa-flask', label: en ? 'Paper Simulation Studio' : 'พอร์ตจำลอง', meta: '/simulation', kw: 'paper sim demo จำลอง ทดลอง', run: () => { location.href = '/simulation'; } },
            { group: en ? 'Pages' : 'ไปที่หน้า', icon: 'fa-wallet', label: en ? 'Wallets & Vaults' : 'กระเป๋าเงิน', meta: '/wallets', kw: 'vault balance กระเป๋า เงิน', run: () => { location.href = '/wallets'; } },
            { group: en ? 'Pages' : 'ไปที่หน้า', icon: 'fa-users', label: en ? 'Community' : 'ชุมชนเทรด', meta: '/community', kw: 'social feed post ชุมชน โพสต์', run: () => { location.href = '/community'; } },
            { group: en ? 'Pages' : 'ไปที่หน้า', icon: 'fa-user', label: en ? 'My Profile' : 'โปรไฟล์ของฉัน', meta: '/profile', kw: 'account avatar โปรไฟล์', run: () => { location.href = '/profile'; } },
            { group: en ? 'Pages' : 'ไปที่หน้า', icon: 'fa-gear', label: en ? 'Settings & API Keys' : 'ตั้งค่า API & แจ้งเตือน', meta: '/settings', kw: 'api key line telegram webhook ตั้งค่า', run: () => { location.href = '/settings'; } },
            { group: en ? 'Pages' : 'ไปที่หน้า', icon: 'fa-mobile-screen', label: en ? 'Android App (Google Play)' : 'ดาวน์โหลดแอป Android', meta: '/download', kw: 'android apk playstore แอพ', run: () => { location.href = '/download'; } },
            { group: en ? 'Pages' : 'ไปที่หน้า', icon: 'fa-comment-dots', label: en ? 'Contact Support' : 'ติดต่อเรา', meta: '/contact', kw: 'support help ติดต่อ', run: () => { location.href = '/contact'; } },
            // Quick Actions
            { group: en ? 'Quick Actions' : 'คำสั่งด่วน', icon: 'fa-circle-play', label: en ? 'Start Interactive Tour' : 'เริ่มคู่มือแนะนำหน้านี้ (Tour)', meta: en ? 'Guide' : 'แอนิเมชัน', kw: 'tour guide help tutorial คู่มือ สอน วิธีใช้', run: () => { if (window.StupidBotTour) window.StupidBotTour.start(); } },
            { group: en ? 'Quick Actions' : 'คำสั่งด่วน', icon: 'fa-file-arrow-down', label: en ? 'Export Trade History CSV' : 'ดาวน์โหลดประวัติเทรด (CSV)', meta: 'Excel', kw: 'csv export download excel ประวัติ ส่งออก', run: () => { location.href = '/api/trades/export.csv'; } },
            { group: en ? 'Quick Actions' : 'คำสั่งด่วน', icon: 'fa-circle-half-stroke', label: en ? 'Toggle Light / Dark Theme' : 'สลับโหมดสว่าง / มืด', meta: 'Theme', kw: 'dark light theme ธีม มืด สว่าง', run: () => { const t = document.querySelector('[data-theme-toggle]'); if (t) t.click(); } },
            { group: en ? 'Quick Actions' : 'คำสั่งด่วน', icon: 'fa-language', label: en ? 'Switch Language (TH / EN)' : 'สลับภาษา (ไทย / อังกฤษ)', meta: en ? 'TH' : 'EN', kw: 'lang language thai english ภาษา', run: () => { const target = isEN() ? 'th' : 'en'; const b = document.querySelector('[data-lang-switch="' + target + '"]'); if (b) b.click(); } },
            { group: en ? 'Quick Actions' : 'คำสั่งด่วน', icon: 'fa-wand-magic-sparkles', label: en ? 'Open AI Assistant' : 'เปิดผู้ช่วย AI Stupid Bot', meta: 'Chat', kw: 'ai chat assistant groq ผู้ช่วย แชท', run: () => { const btn = document.getElementById('webChatLauncher'); if (btn) btn.click(); } }
        ];
        if (isAdmin) {
            cmds.push({ group: en ? 'Pages' : 'ไปที่หน้า', icon: 'fa-shield-halved', label: en ? 'Admin Console' : 'หน้าจัดการแอดมิน', meta: '/admin/', kw: 'admin users testers แอดมิน', run: () => { location.href = '/admin/'; } });
        }
        return cmds;
    }

    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function ensureDom() {
        if (backdrop) return;
        backdrop = document.createElement('div');
        backdrop.id = 'sbCmdPalette';
        backdrop.className = 'sb-cmdk-backdrop';
        backdrop.setAttribute('role', 'dialog');
        backdrop.setAttribute('aria-modal', 'true');
        backdrop.setAttribute('aria-label', 'Command Palette');
        backdrop.innerHTML = `
            <div class="sb-cmdk-dialog">
                <div class="sb-cmdk-input-row">
                    <i class="fas fa-magnifying-glass text-secondary" aria-hidden="true"></i>
                    <input type="text" class="sb-cmdk-input" id="sbCmdkInput" autocomplete="off" spellcheck="false" placeholder="ค้นหาหน้าหรือคำสั่งด่วน...">
                    <span class="sb-cmdk-kbd">Esc</span>
                </div>
                <div class="sb-cmdk-list" id="sbCmdkList" role="listbox"></div>
                <div class="sb-cmdk-footer">
                    <span>↑↓ เลือก · Enter เปิด</span>
                    <span>Stupid Bot</span>
                </div>
            </div>
        `;
        document.body.appendChild(backdrop);
        inputEl = backdrop.querySelector('#sbCmdkInput');
        listEl = backdrop.querySelector('#sbCmdkList');

        backdrop.addEventListener('click', (e) => {
            if (e.target === backdrop) close();
        });
        inputEl.addEventListener('input', () => {
            activeIdx = 0;
            render(inputEl.value);
        });
        inputEl.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') { e.preventDefault(); close(); }
            else if (e.key === 'ArrowDown') {
                e.preventDefault();
                if (visibleItems.length) { activeIdx = (activeIdx + 1) % visibleItems.length; highlightActive(); }
            } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                if (visibleItems.length) { activeIdx = (activeIdx - 1 + visibleItems.length) % visibleItems.length; highlightActive(); }
            } else if (e.key === 'Enter') {
                e.preventDefault();
                if (visibleItems[activeIdx]) runItem(visibleItems[activeIdx]);
            }
        });
    }

    function runItem(item) {
        close();
        try { item.run(); } catch (e) {}
    }

    function highlightActive() {
        if (!listEl) return;
        listEl.querySelectorAll('.sb-cmdk-item').forEach((el, idx) => {
            el.classList.toggle('is-active', idx === activeIdx);
            if (idx === activeIdx) el.scrollIntoView({ block: 'nearest' });
        });
    }

    function render(query) {
        const q = String(query || '').trim().toLowerCase();
        const all = buildCommands();
        visibleItems = q
            ? all.filter((c) => (c.label + ' ' + c.meta + ' ' + c.kw).toLowerCase().includes(q))
            : all;

        if (!visibleItems.length) {
            listEl.innerHTML = `<div class="text-center text-secondary small py-4">${isEN() ? 'No matching commands' : 'ไม่พบเมนูหรือคำสั่งที่ค้นหา'}</div>`;
            return;
        }

        let html = '';
        let lastGroup = '';
        visibleItems.forEach((item, idx) => {
            if (item.group !== lastGroup) {
                lastGroup = item.group;
                html += `<div class="sb-cmdk-group">${esc(lastGroup)}</div>`;
            }
            html += `<button type="button" class="sb-cmdk-item ${idx === activeIdx ? 'is-active' : ''}" data-cmd-idx="${idx}" role="option">
                <span class="sb-cmdk-icon"><i class="fas ${esc(item.icon)}"></i></span>
                <span class="fw-semibold small text-truncate">${esc(item.label)}</span>
                <span class="sb-cmdk-meta">${esc(item.meta)}</span>
            </button>`;
        });
        listEl.innerHTML = html;
        listEl.querySelectorAll('.sb-cmdk-item').forEach((btn) => {
            const idx = Number(btn.dataset.cmdIdx);
            btn.addEventListener('mouseenter', () => { activeIdx = idx; highlightActive(); });
            btn.addEventListener('click', () => runItem(visibleItems[idx]));
        });
    }

    function open() {
        ensureDom();
        // Close mobile More Sheet if open
        const sheetClose = document.querySelector('#iosMoreSheet [data-close-more-sheet]');
        if (document.getElementById('iosMoreSheet')?.classList.contains('open') && sheetClose) {
            sheetClose.click();
        }
        inputEl.placeholder = isEN() ? 'Search pages or quick actions...' : 'ค้นหาหน้าหรือคำสั่งด่วน...';
        inputEl.value = '';
        activeIdx = 0;
        render('');
        backdrop.classList.add('is-open');
        setTimeout(() => {
            if (backdrop && backdrop.classList.contains('is-open') && inputEl) inputEl.focus();
        }, 20);
    }

    function close() {
        if (!backdrop) return;
        backdrop.classList.remove('is-open');
    }

    document.addEventListener('keydown', (e) => {
        if ((e.ctrlKey || e.metaKey) && e.key && e.key.toLowerCase() === 'k') {
            e.preventDefault();
            if (backdrop && backdrop.classList.contains('is-open')) close();
            else open();
        }
    });

    document.addEventListener('DOMContentLoaded', () => {
        document.querySelectorAll('[data-open-cmdk]').forEach((btn) => {
            btn.addEventListener('click', (e) => {
                e.preventDefault();
                open();
            });
        });
    });

    window.StupidBotCmdK = { open, close };
})();
