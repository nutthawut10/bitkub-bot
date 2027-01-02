/* ==========================================================================
   Stupid Bot — Modern iOS Liquid Glass Coin Picker (coin_picker.js)
   Auto-upgrades any <select data-coin-picker> into a searchable visual picker
   ========================================================================== */

(function () {
    'use strict';

    const COIN_META = {
        BTC:   { name: 'Bitcoin',        color: '#F7931A', grad: 'linear-gradient(135deg,#F7931A,#E67E00)' },
        ETH:   { name: 'Ethereum',       color: '#627EEA', grad: 'linear-gradient(135deg,#627EEA,#4B65D1)' },
        SOL:   { name: 'Solana',         color: '#9945FF', grad: 'linear-gradient(135deg,#9945FF,#14F195)' },
        USDT:  { name: 'Tether USD',     color: '#26A17B', grad: 'linear-gradient(135deg,#26A17B,#1B8060)' },
        USDC:  { name: 'USD Coin',       color: '#2775CA', grad: 'linear-gradient(135deg,#2775CA,#1D5EA8)' },
        XRP:   { name: 'XRP',            color: '#23292F', grad: 'linear-gradient(135deg,#334155,#0F172A)' },
        ADA:   { name: 'Cardano',        color: '#0033AD', grad: 'linear-gradient(135deg,#0052CC,#0033AD)' },
        DOGE:  { name: 'Dogecoin',       color: '#C2A633', grad: 'linear-gradient(135deg,#D4B845,#A88D22)' },
        BNB:   { name: 'BNB',            color: '#F3BA2F', grad: 'linear-gradient(135deg,#F3BA2F,#D99E12)' },
        KUB:   { name: 'Bitkub Coin',    color: '#00D084', grad: 'linear-gradient(135deg,#00D084,#009E63)' },
        IOST:  { name: 'IOST',           color: '#1E293B', grad: 'linear-gradient(135deg,#334155,#111827)' },
        DOT:   { name: 'Polkadot',       color: '#E6007A', grad: 'linear-gradient(135deg,#E6007A,#B80062)' },
        AVAX:  { name: 'Avalanche',      color: '#E84142', grad: 'linear-gradient(135deg,#E84142,#C42829)' },
        LINK:  { name: 'Chainlink',      color: '#2A5ADA', grad: 'linear-gradient(135deg,#375BD2,#1E40AF)' },
        MATIC: { name: 'Polygon',        color: '#8247E5', grad: 'linear-gradient(135deg,#8247E5,#642EC9)' },
        POL:   { name: 'Polygon',        color: '#8247E5', grad: 'linear-gradient(135deg,#8247E5,#642EC9)' },
        LTC:   { name: 'Litecoin',       color: '#345D9D', grad: 'linear-gradient(135deg,#4A78BD,#2B4D82)' },
        SHIB:  { name: 'Shiba Inu',      color: '#FFA409', grad: 'linear-gradient(135deg,#FF7A00,#E11D48)' },
        UNI:   { name: 'Uniswap',        color: '#FF007A', grad: 'linear-gradient(135deg,#FF007A,#D60066)' },
        NEAR:  { name: 'NEAR Protocol',  color: '#00C08B', grad: 'linear-gradient(135deg,#00C08B,#00996E)' },
        SUI:   { name: 'Sui',            color: '#4DA2FF', grad: 'linear-gradient(135deg,#4DA2FF,#1F5FA8)' },
        OP:    { name: 'Optimism',       color: '#FF0420', grad: 'linear-gradient(135deg,#FF0420,#CC031A)' },
        ARB:   { name: 'Arbitrum',       color: '#28A0F0', grad: 'linear-gradient(135deg,#28A0F0,#1D4ED8)' },
        TRX:   { name: 'TRON',           color: '#EB0029', grad: 'linear-gradient(135deg,#EB0029,#B80020)' },
        TON:   { name: 'Toncoin',        color: '#0098EA', grad: 'linear-gradient(135deg,#0098EA,#0077B6)' },
        XLM:   { name: 'Stellar',        color: '#14B6E7', grad: 'linear-gradient(135deg,#14B6E7,#0284C7)' },
        ATOM:  { name: 'Cosmos',         color: '#4F46E5', grad: 'linear-gradient(135deg,#6366F1,#312E81)' },
        BCH:   { name: 'Bitcoin Cash',   color: '#0AC18E', grad: 'linear-gradient(135deg,#0AC18E,#059669)' },
        AAVE:  { name: 'Aave',           color: '#B6509E', grad: 'linear-gradient(135deg,#B6509E,#2EBAC6)' },
        THB:   { name: 'Thai Baht (Cash)', color: '#1F5FA8', grad: 'linear-gradient(135deg,#163A66,#1F5FA8)' }
    };

    const FALLBACK_GRADS = [
        'linear-gradient(135deg,#163A66,#1F5FA8)',
        'linear-gradient(135deg,#30D158,#0D9488)',
        'linear-gradient(135deg,#FF9F0A,#EA580C)',
        'linear-gradient(135deg,#BF5AF2,#7C3AED)',
        'linear-gradient(135deg,#FF375F,#E11D48)',
        'linear-gradient(135deg,#0EA5E9,#2563EB)'
    ];

    function parseSymbol(raw) {
        const s = String(raw || '').trim().toUpperCase();
        if (!s) return { base: '', quote: 'THB', display: '' };
        if (s === 'THB') return { base: 'THB', quote: '', display: 'THB' };
        if (s.startsWith('THB_')) {
            const base = s.slice(4);
            return { base, quote: 'THB', display: base + '/THB' };
        }
        if (s.endsWith('_THB')) {
            const base = s.slice(0, -4);
            return { base, quote: 'THB', display: base + '/THB' };
        }
        if (s.includes('_')) {
            const parts = s.split('_');
            return { base: parts[0], quote: parts[1], display: parts[0] + '/' + parts[1] };
        }
        return { base: s, quote: 'THB', display: s + '/THB' };
    }

    function getCoinMeta(raw) {
        const parsed = parseSymbol(raw);
        const base = parsed.base || '?';
        if (COIN_META[base]) {
            return {
                base,
                display: parsed.display,
                name: COIN_META[base].name,
                grad: COIN_META[base].grad,
                mono: base === 'THB' ? '฿' : base.slice(0, 3)
            };
        }
        let hash = 0;
        for (let i = 0; i < base.length; i++) hash = (hash * 31 + base.charCodeAt(i)) | 0;
        const grad = FALLBACK_GRADS[Math.abs(hash) % FALLBACK_GRADS.length];
        return {
            base,
            display: parsed.display,
            name: base + ' Token',
            grad,
            mono: base.slice(0, 3)
        };
    }

    function lookupPrice(optEl, rawVal) {
        if (optEl && optEl.dataset && optEl.dataset.price) {
            const p = parseFloat(optEl.dataset.price);
            if (!isNaN(p) && p > 0) return p;
        }
        const prices = window.SYMBOL_PRICES || {};
        const parsed = parseSymbol(rawVal);
        if (parsed.base === 'THB') return 1;
        const candidates = [
            rawVal,
            parsed.base + '_THB',
            'THB_' + parsed.base,
            parsed.base
        ];
        for (let i = 0; i < candidates.length; i++) {
            const v = prices[candidates[i]];
            if (v !== undefined && v !== null && !isNaN(parseFloat(v)) && parseFloat(v) > 0) {
                return parseFloat(v);
            }
        }
        return null;
    }

    function formatPrice(p) {
        if (p === null || p === undefined || isNaN(p)) return '';
        if (p >= 1000) return '฿' + p.toLocaleString('en-US', { maximumFractionDigits: 0 });
        if (p >= 1) return '฿' + p.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
        return '฿' + p.toLocaleString('en-US', { minimumFractionDigits: 4, maximumFractionDigits: 6 });
    }

    function isMobilePicker() {
        try {
            return window.matchMedia('(max-width: 991.98px)').matches;
        } catch (_) {
            return (window.innerWidth || 0) < 992;
        }
    }

    function escHtml(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    let lastMobileMode = isMobilePicker();

    function closeAllPickers(exceptWrapper) {
        document.querySelectorAll('.coin-picker.open').forEach((el) => {
            if (el !== exceptWrapper) {
                el.classList.remove('open');
                const trig = el.querySelector('.coin-picker-trigger');
                if (trig) trig.setAttribute('aria-expanded', 'false');
                if (typeof el._coinUnmount === 'function') el._coinUnmount();
            }
        });
    }

    function init(selectEl) {
        if (!selectEl || selectEl.dataset.coinPickerInit === '1' || !selectEl.parentNode) return;

        // Destroy Select2 if previously attached
        if (window.jQuery && window.jQuery(selectEl).data('select2')) {
            try { window.jQuery(selectEl).select2('destroy'); } catch (e) {}
        }

        selectEl.dataset.coinPickerInit = '1';
        selectEl.classList.add('coin-picker-native');

        const wrapper = document.createElement('div');
        wrapper.className = 'coin-picker';

        const trigger = document.createElement('button');
        trigger.type = 'button';
        trigger.className = 'coin-picker-trigger';
        trigger.setAttribute('aria-haspopup', 'listbox');
        trigger.setAttribute('aria-expanded', 'false');

        const dropdown = document.createElement('div');
        dropdown.className = 'coin-picker-dropdown';

        const searchWrap = document.createElement('div');
        searchWrap.className = 'coin-picker-search-wrap';
        const searchInput = document.createElement('input');
        searchInput.type = 'text';
        searchInput.className = 'coin-picker-search';
        searchInput.placeholder = window.I18N ? window.I18N.t('picker.search_ph', 'ค้นหาเหรียญ...') : 'ค้นหาเหรียญ...';
        searchWrap.appendChild(searchInput);

        const list = document.createElement('div');
        list.className = 'coin-picker-list';
        list.setAttribute('role', 'listbox');

        dropdown.appendChild(searchWrap);
        dropdown.appendChild(list);

        selectEl.parentNode.insertBefore(wrapper, selectEl);
        wrapper.appendChild(selectEl);
        wrapper.appendChild(trigger);
        wrapper.appendChild(dropdown);

        function buildItems() {
            const opts = Array.from(selectEl.options).filter((o) => o.value !== '');
            return opts.map((o) => {
                const meta = getCoinMeta(o.value);
                const price = lookupPrice(o, o.value);
                return {
                    value: o.value,
                    label: o.textContent.trim(),
                    meta,
                    price
                };
            });
        }

        function renderTrigger() {
            const val = selectEl.value;
            const opt = selectEl.options[selectEl.selectedIndex];
            if (!val) {
                const ph = window.I18N ? window.I18N.t('picker.select_coin', 'เลือกเหรียญ...') : 'เลือกเหรียญ...';
                trigger.innerHTML =
                    '<span class="coin-picker-placeholder">' + escHtml(ph) + '</span>' +
                    '<svg class="coin-picker-chevron" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"></polyline></svg>';
                return;
            }
            const meta = getCoinMeta(val);
            const price = lookupPrice(opt, val);
            const priceHtml = price ? '<span class="coin-picker-price tabular-nums">' + escHtml(formatPrice(price)) + '</span>' : '';
            trigger.innerHTML =
                '<span class="coin-picker-selected">' +
                    '<span class="coin-badge" style="background:' + escHtml(meta.grad) + ';">' + escHtml(meta.mono) + '</span>' +
                    '<span class="coin-picker-text">' +
                        '<span class="coin-symbol">' + escHtml(meta.display) + '</span>' +
                        '<span class="coin-name">' + escHtml(meta.name) + '</span>' +
                    '</span>' +
                '</span>' +
                '<span class="d-flex align-items-center gap-2">' +
                    priceHtml +
                    '<svg class="coin-picker-chevron" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"></polyline></svg>' +
                '</span>';
        }

        function renderList(filterText) {
            const q = (filterText || '').trim().toLowerCase();
            const items = buildItems().filter((it) => {
                if (!q) return true;
                return (
                    it.value.toLowerCase().includes(q) ||
                    it.meta.base.toLowerCase().includes(q) ||
                    it.meta.name.toLowerCase().includes(q) ||
                    it.label.toLowerCase().includes(q)
                );
            });

            list.innerHTML = '';
            if (items.length === 0) {
                const empty = document.createElement('div');
                empty.className = 'coin-picker-empty';
                empty.textContent = window.I18N ? window.I18N.t('picker.no_results', 'ไม่พบเหรียญที่ค้นหา') : 'ไม่พบเหรียญที่ค้นหา';
                list.appendChild(empty);
                return;
            }

            const currentVal = selectEl.value;
            items.slice(0, 120).forEach((it) => {
                const row = document.createElement('button');
                row.type = 'button';
                row.className = 'coin-picker-option' + (it.value === currentVal ? ' active' : '');
                row.setAttribute('role', 'option');
                row.setAttribute('aria-selected', String(it.value === currentVal));
                row.dataset.value = it.value;

                const priceHtml = it.price
                    ? '<span class="coin-picker-price tabular-nums">' + escHtml(formatPrice(it.price)) + '</span>'
                    : '';

                row.innerHTML =
                    '<span class="coin-picker-selected">' +
                        '<span class="coin-badge" style="background:' + escHtml(it.meta.grad) + ';">' + escHtml(it.meta.mono) + '</span>' +
                        '<span class="coin-picker-text">' +
                            '<span class="coin-symbol">' + escHtml(it.meta.display) + '</span>' +
                            '<span class="coin-name">' + escHtml(it.meta.name) + '</span>' +
                        '</span>' +
                    '</span>' +
                    priceHtml;

                row.addEventListener('click', function () {
                    selectEl.value = it.value;
                    selectEl.dispatchEvent(new Event('change', { bubbles: true }));
                    renderTrigger();
                    wrapper.classList.remove('open');
                    trigger.setAttribute('aria-expanded', 'false');
                    unmountSheet();
                });

                list.appendChild(row);
            });
        }

        let sheetBackdrop = null;
        function unmountSheet() {
            dropdown.classList.remove('is-sheet');
            if (dropdown.parentElement === document.body) wrapper.appendChild(dropdown);
            if (sheetBackdrop && sheetBackdrop.parentElement) sheetBackdrop.remove();
            document.body.classList.remove('picker-sheet-lock');
        }
        wrapper._coinUnmount = unmountSheet;

        trigger.addEventListener('click', function (e) {
            e.preventDefault();
            const willOpen = !wrapper.classList.contains('open');
            closeAllPickers(wrapper);
            wrapper.classList.toggle('open', willOpen);
            trigger.setAttribute('aria-expanded', String(willOpen));
            if (!willOpen) {
                unmountSheet();
                return;
            }
            searchInput.value = '';
            searchInput.placeholder = window.I18N ? window.I18N.t('picker.search_ph', 'ค้นหาเหรียญ...') : 'ค้นหาเหรียญ...';
            renderList('');
            if (isMobilePicker()) {
                if (!sheetBackdrop) {
                    sheetBackdrop = document.createElement('div');
                    sheetBackdrop.className = 'coin-sheet-backdrop';
                    sheetBackdrop.addEventListener('click', function () {
                        wrapper.classList.remove('open');
                        trigger.setAttribute('aria-expanded', 'false');
                        unmountSheet();
                    });
                }
                document.body.appendChild(sheetBackdrop);
                document.body.appendChild(dropdown);
                dropdown.classList.add('is-sheet');
                document.body.classList.add('picker-sheet-lock');
            } else {
                setTimeout(() => searchInput.focus(), 30);
            }
        });

        searchInput.addEventListener('input', function () {
            renderList(this.value);
        });

        searchInput.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') {
                wrapper.classList.remove('open');
                trigger.setAttribute('aria-expanded', 'false');
                unmountSheet();
                trigger.focus();
            } else if (e.key === 'Enter') {
                const firstOpt = list.querySelector('.coin-picker-option');
                if (firstOpt) {
                    e.preventDefault();
                    firstOpt.click();
                }
            }
        });

        // Keep trigger synced when underlying select changes programmatically (e.g. preset click)
        selectEl.addEventListener('change', renderTrigger);
        window.addEventListener('langchange', () => {
            searchInput.placeholder = window.I18N ? window.I18N.t('picker.search_ph', 'ค้นหาเหรียญ...') : 'ค้นหาเหรียญ...';
            renderTrigger();
        });

        selectEl._coinPickerRefresh = renderTrigger;
        renderTrigger();
    }

    function initAll(root) {
        const scope = root || document;
        scope.querySelectorAll('select[data-coin-picker]').forEach(init);
    }

    function refresh(selectEl) {
        if (selectEl && typeof selectEl._coinPickerRefresh === 'function') {
            selectEl._coinPickerRefresh();
        }
    }

    document.addEventListener('click', function (e) {
        if (!e.target.closest('.coin-picker') && !e.target.closest('.coin-picker-dropdown') && !e.target.closest('.coin-sheet-backdrop')) {
            closeAllPickers(null);
        }
    });

    window.addEventListener('resize', function () {
        const nowMobile = isMobilePicker();
        if (nowMobile !== lastMobileMode) {
            lastMobileMode = nowMobile;
            closeAllPickers(null);
        }
    }, { passive: true });

    window.CoinPicker = {
        init,
        initAll,
        refresh,
        getCoinMeta,
        parseSymbol
    };

    document.addEventListener('DOMContentLoaded', function () {
        initAll(document);
    });
})();
