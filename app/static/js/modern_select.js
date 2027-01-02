/* ==========================================================================
   Modern select menus — replaces the phone's native dropdown.
   The original <select> stays in the form so submits and change events work.
   ========================================================================== */
(function () {
    'use strict';

    const SHEET_SEARCH_MIN = 7;
    let sheet = null;
    let backdrop = null;
    let active = null;

    function isSheetMode() {
        try {
            return window.matchMedia('(max-width: 991.98px)').matches;
        } catch (_) {
            return (window.innerWidth || 0) < 992;
        }
    }

    function haptic() {
        try {
            if (navigator.vibrate) navigator.vibrate(8);
        } catch (_) {}
    }

    function cleanLabel(text) {
        return String(text || '').replace(/\s+/g, ' ').trim();
    }

    function fieldLabel(select) {
        if (select.id) {
            try {
                const lab = document.querySelector('label[for="' + CSS.escape(select.id) + '"]');
                if (lab && cleanLabel(lab.textContent)) return cleanLabel(lab.textContent);
            } catch (_) {}
        }
        const aria = cleanLabel(select.getAttribute('aria-label'));
        if (aria) return aria;

        const field = select.closest('.ms-field') || select;
        let sib = field.previousElementSibling;
        while (sib) {
            if (sib.tagName === 'LABEL' && cleanLabel(sib.textContent)) return cleanLabel(sib.textContent);
            sib = sib.previousElementSibling;
        }

        let node = field.parentElement;
        while (node && node !== document.body) {
            const kids = node.children || [];
            for (let i = 0; i < kids.length; i++) {
                if (kids[i].tagName === 'LABEL' && cleanLabel(kids[i].textContent)) {
                    return cleanLabel(kids[i].textContent);
                }
            }
            node = node.parentElement;
        }
        return 'เลือก';
    }

    function ensureChrome() {
        if (sheet) return;
        backdrop = document.createElement('div');
        backdrop.className = 'ms-backdrop';
        backdrop.hidden = true;
        backdrop.addEventListener('click', closeMenu);

        sheet = document.createElement('div');
        sheet.className = 'ms-menu';
        sheet.hidden = true;
        sheet.setAttribute('role', 'dialog');
        sheet.innerHTML =
            '<div class="ms-menu-handle" aria-hidden="true"></div>' +
            '<div class="ms-menu-head">' +
                '<div class="ms-menu-title"></div>' +
                '<button type="button" class="ms-menu-close" aria-label="ปิด">ปิด</button>' +
            '</div>' +
            '<input type="search" class="ms-menu-search" placeholder="ค้นหา..." autocomplete="off" enterkeyhint="search">' +
            '<div class="ms-menu-list" role="listbox"></div>';
        sheet.querySelector('.ms-menu-close').addEventListener('click', closeMenu);
        sheet.querySelector('.ms-menu-search').addEventListener('input', function () {
            if (active) renderOptions(active.select, this.value);
        });
        document.body.appendChild(backdrop);
        document.body.appendChild(sheet);
    }

    function closeMenu() {
        if (!sheet) return;
        sheet.hidden = true;
        backdrop.hidden = true;
        sheet.classList.remove('is-sheet', 'is-popover');
        document.body.classList.remove('ms-lock');
        if (active && active.trigger) {
            active.trigger.setAttribute('aria-expanded', 'false');
            active.trigger.classList.remove('is-open');
        }
        active = null;
    }

    function renderOptions(select, query) {
        const list = sheet.querySelector('.ms-menu-list');
        const q = String(query || '').trim().toLowerCase();
        list.innerHTML = '';
        let shown = 0;

        function addOption(opt) {
            const text = (opt.textContent || '').trim();
            if (q && text.toLowerCase().indexOf(q) === -1 && String(opt.value).toLowerCase().indexOf(q) === -1) {
                return;
            }
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'ms-option' + (opt.selected ? ' is-selected' : '');
            btn.setAttribute('role', 'option');
            btn.setAttribute('aria-selected', opt.selected ? 'true' : 'false');
            btn.disabled = !!opt.disabled;
            const label = document.createElement('span');
            label.textContent = text || '—';
            btn.appendChild(label);
            if (opt.selected) {
                const mark = document.createElement('span');
                mark.className = 'ms-check';
                mark.setAttribute('aria-hidden', 'true');
                mark.textContent = '✓';
                btn.appendChild(mark);
            }
            btn.addEventListener('click', function () {
                if (opt.disabled) return;
                select.value = opt.value;
                select.dispatchEvent(new Event('change', { bubbles: true }));
                syncTrigger(select);
                haptic();
                closeMenu();
            });
            list.appendChild(btn);
            shown += 1;
        }

        Array.from(select.children).forEach(function (node) {
            if (node.tagName === 'OPTGROUP') {
                const kids = Array.from(node.children).filter(function (opt) {
                    const text = (opt.textContent || '').trim().toLowerCase();
                    return !q || text.indexOf(q) !== -1 || String(opt.value).toLowerCase().indexOf(q) !== -1;
                });
                if (!kids.length) return;
                const head = document.createElement('div');
                head.className = 'ms-group';
                head.textContent = node.label || '';
                list.appendChild(head);
                kids.forEach(addOption);
            } else if (node.tagName === 'OPTION') {
                addOption(node);
            }
        });

        if (!shown) {
            const empty = document.createElement('div');
            empty.className = 'ms-empty';
            empty.textContent = 'ไม่พบรายการ';
            list.appendChild(empty);
        }
    }

    function positionPopover(trigger) {
        const rect = trigger.getBoundingClientRect();
        const width = Math.max(rect.width, 220);
        let left = rect.left;
        if (left + width > window.innerWidth - 12) left = Math.max(12, window.innerWidth - width - 12);
        const spaceBelow = window.innerHeight - rect.bottom;
        sheet.style.width = width + 'px';
        sheet.style.left = left + 'px';
        sheet.style.right = 'auto';
        if (spaceBelow < 240 && rect.top > spaceBelow) {
            sheet.style.top = 'auto';
            sheet.style.bottom = (window.innerHeight - rect.top + 6) + 'px';
        } else {
            sheet.style.bottom = 'auto';
            sheet.style.top = (rect.bottom + 6) + 'px';
        }
    }

    function openMenu(record) {
        ensureChrome();
        if (active && active.select !== record.select) closeMenu();
        active = record;
        record.label = fieldLabel(record.select);
        const title = sheet.querySelector('.ms-menu-title');
        const search = sheet.querySelector('.ms-menu-search');
        title.textContent = record.label;
        record.trigger.setAttribute('aria-label', record.label);
        search.value = '';
        const count = record.select.options.length;
        search.hidden = count < SHEET_SEARCH_MIN;
        renderOptions(record.select, '');
        const sheetMode = isSheetMode();
        sheet.classList.toggle('is-sheet', sheetMode);
        sheet.classList.toggle('is-popover', !sheetMode);
        backdrop.classList.toggle('is-dim', sheetMode);
        if (sheetMode) {
            sheet.style.left = '';
            sheet.style.right = '';
            sheet.style.top = '';
            sheet.style.bottom = '';
            sheet.style.width = '';
            document.body.classList.add('ms-lock');
        } else {
            positionPopover(record.trigger);
        }
        backdrop.hidden = false;
        sheet.hidden = false;
        record.trigger.setAttribute('aria-expanded', 'true');
        record.trigger.classList.add('is-open');
        // Do not focus the search field on phones — that pops the keyboard.
        if (!sheetMode && !search.hidden) {
            setTimeout(function () { search.focus(); }, 30);
        }
    }

    function syncTrigger(select) {
        const record = select._msRecord;
        if (!record) return;
        const opt = select.options[select.selectedIndex];
        const text = opt ? (opt.textContent || '').trim() : 'เลือก';
        record.text.textContent = text || 'เลือก';
        const empty = !select.value;
        record.trigger.classList.toggle('is-placeholder', empty);
        if (!empty) record.trigger.classList.remove('is-invalid');
        record.trigger.disabled = !!select.disabled;
        record.trigger.setAttribute('aria-disabled', select.disabled ? 'true' : 'false');
    }

    function hookValue(select) {
        const valueDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value');
        const indexDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'selectedIndex');
        if (valueDesc && valueDesc.get && valueDesc.set) {
            Object.defineProperty(select, 'value', {
                configurable: true,
                get: function () { return valueDesc.get.call(this); },
                set: function (v) {
                    valueDesc.set.call(this, v);
                    syncTrigger(this);
                }
            });
        }
        if (indexDesc && indexDesc.get && indexDesc.set) {
            Object.defineProperty(select, 'selectedIndex', {
                configurable: true,
                get: function () { return indexDesc.get.call(this); },
                set: function (v) {
                    indexDesc.set.call(this, v);
                    syncTrigger(this);
                }
            });
        }
    }

    function shouldSkip(select) {
        if (!select || select.tagName !== 'SELECT') return true;
        if (select.dataset.msReady === '1') return true;
        if (select.multiple) return true;
        if (select.size && select.size > 1) return true;
        if (select.hasAttribute('data-coin-picker')) return true;
        if (select.hasAttribute('data-ms-skip')) return true;
        if (select.classList.contains('coin-picker-native')) return true;
        return false;
    }

    function enhance(select) {
        if (shouldSkip(select) || !select.parentNode) return;
        select.dataset.msReady = '1';
        select.classList.add('ms-native');
        select.tabIndex = -1;

        const field = document.createElement('div');
        field.className = 'ms-field';
        if (select.classList.contains('social-select-compact')) field.classList.add('is-compact');
        if (select.classList.contains('form-select-sm')) field.classList.add('is-sm');
        select.parentNode.insertBefore(field, select);
        field.appendChild(select);

        const trigger = document.createElement('button');
        trigger.type = 'button';
        trigger.className = 'ms-trigger';
        trigger.setAttribute('aria-haspopup', 'listbox');
        trigger.setAttribute('aria-expanded', 'false');
        const text = document.createElement('span');
        text.className = 'ms-trigger-text';
        const chev = document.createElement('span');
        chev.className = 'ms-chevron';
        chev.setAttribute('aria-hidden', 'true');
        trigger.appendChild(text);
        trigger.appendChild(chev);
        field.appendChild(trigger);

        const record = { select: select, trigger: trigger, text: text, label: fieldLabel(select) };
        select._msRecord = record;
        trigger.setAttribute('aria-label', record.label);
        hookValue(select);
        syncTrigger(select);

        trigger.addEventListener('click', function (e) {
            e.preventDefault();
            e.stopPropagation();
            if (select.disabled) return;
            if (active && active.select === select && !sheet.hidden) {
                closeMenu();
                return;
            }
            openMenu(record);
        });

        select.addEventListener('change', function () { syncTrigger(select); });
        if (select.form) {
            select.form.addEventListener('reset', function () {
                setTimeout(function () { syncTrigger(select); }, 0);
            });
        }

        const obs = new MutationObserver(function () {
            syncTrigger(select);
            record.label = fieldLabel(select);
            if (active && active.select === select && sheet && !sheet.hidden) {
                renderOptions(select, sheet.querySelector('.ms-menu-search').value);
            }
        });
        obs.observe(select, { childList: true, subtree: true, attributes: true, attributeFilter: ['disabled', 'class'] });
    }

    function scan(root) {
        const scope = root && root.querySelectorAll ? root : document;
        if (scope.matches && scope.matches('select')) enhance(scope);
        scope.querySelectorAll('select').forEach(enhance);
    }

    document.addEventListener('click', function (e) {
        if (!active || !sheet || sheet.hidden) return;
        if (e.target.closest('.ms-menu') || e.target.closest('.ms-trigger')) return;
        closeMenu();
    });

    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') closeMenu();
    });

    window.addEventListener('resize', function () {
        if (!active || !sheet || sheet.hidden) return;
        const sheetMode = isSheetMode();
        if (sheetMode !== sheet.classList.contains('is-sheet')) {
            closeMenu();
            return;
        }
        if (!sheetMode) positionPopover(active.trigger);
    });

    document.addEventListener('invalid', function (e) {
        const select = e.target;
        if (!select || !select._msRecord) return;
        e.preventDefault();
        select._msRecord.trigger.classList.add('is-invalid');
        openMenu(select._msRecord);
    }, true);

    window.ModernSelect = { scan: scan, close: closeMenu, refresh: syncTrigger };

    document.addEventListener('DOMContentLoaded', function () {
        scan(document);
        const mo = new MutationObserver(function (mutations) {
            mutations.forEach(function (m) {
                m.addedNodes.forEach(function (node) {
                    if (!node || node.nodeType !== 1) return;
                    if (node.matches && node.matches('select')) enhance(node);
                    if (node.querySelectorAll) node.querySelectorAll('select').forEach(enhance);
                });
            });
        });
        mo.observe(document.body, { childList: true, subtree: true });
    });
})();
