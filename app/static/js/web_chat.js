/* ==========================================================================
   Stupid Bot — Floating Agentic AI Chatbot Widget (web_chat.js)
   Persistent per-user memory + live tool action receipts + deep links
   ========================================================================== */
(function () {
    'use strict';

    let historyLoaded = false;
    let isSending = false;

    function getCsrf() {
        if (window.IOSUI && typeof window.IOSUI.getCsrfToken === 'function') {
            return window.IOSUI.getCsrfToken();
        }
        const meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.content : '';
    }

    function safeUrl(url) {
        const u = String(url || '').trim();
        if ((u.startsWith('/') && !u.startsWith('//')) || u.startsWith('https://')) return u;
        return '/dashboard';
    }

    function scrollToBottom(container) {
        if (!container) return;
        container.scrollTop = container.scrollHeight;
    }

    function isMobileChatUi() {
        try {
            if (window.matchMedia && window.matchMedia('(max-width: 991.98px), (pointer: coarse)').matches) {
                return true;
            }
        } catch (_) {}
        return (window.innerWidth || 0) < 992;
    }

    function blurChatFocus(input) {
        if (input && typeof input.blur === 'function') input.blur();
        const active = document.activeElement;
        if (active && active !== document.body && typeof active.blur === 'function') {
            active.blur();
        }
    }

    function createEmptyWelcome() {
        const wrap = document.createElement('div');
        wrap.className = 'web-chat-welcome';

        const title = document.createElement('div');
        title.className = 'fw-semibold mb-1';
        title.style.fontSize = '0.88rem';
        title.textContent = 'สวัสดีครับ ผมคือผู้ช่วย AI ของ Stupid Bot';

        const desc = document.createElement('div');
        desc.className = 'text-secondary';
        desc.style.fontSize = '0.78rem';
        desc.textContent = 'ถามเรื่องพอร์ต วิเคราะห์เหรียญสด สร้างบอทจำลอง ตั้งเตือนราคา หรือเปิด SmartTrade ได้ทันทีจากแชทนี้';

        wrap.appendChild(title);
        wrap.appendChild(desc);
        return wrap;
    }

    function renderBubble(msg) {
        const role = msg.role === 'user' ? 'user' : 'assistant';
        const row = document.createElement('div');
        row.className = 'web-chat-row ' + (role === 'user' ? 'is-user' : 'is-assistant');

        const bubble = document.createElement('div');
        bubble.className = 'web-chat-bubble ' + (role === 'user' ? 'is-user' : 'is-assistant');

        const textEl = document.createElement('div');
        textEl.className = 'web-chat-text';
        textEl.textContent = msg.content || msg.reply || '';
        bubble.appendChild(textEl);

        // Executed agentic action receipts
        const actions = Array.isArray(msg.actions) ? msg.actions : [];
        if (actions.length) {
            const actWrap = document.createElement('div');
            actWrap.className = 'web-chat-actions';
            actions.forEach((act) => {
                const pill = document.createElement('span');
                pill.className = 'web-chat-action-pill';
                const label = typeof act === 'string'
                    ? act
                    : (act.summary || act.detail || act.message || act.name || 'ดำเนินการแล้ว');
                pill.textContent = label;
                actWrap.appendChild(pill);
            });
            bubble.appendChild(actWrap);
        }

        // Suggested deep-link chips
        const links = Array.isArray(msg.links) ? msg.links : [];
        if (links.length) {
            const linkWrap = document.createElement('div');
            linkWrap.className = 'web-chat-links';
            links.forEach((lk) => {
                if (!lk || !lk.url) return;
                const a = document.createElement('a');
                a.className = 'web-chat-link-chip';
                a.href = safeUrl(lk.url);
                a.textContent = lk.label || lk.url;
                linkWrap.appendChild(a);
            });
            bubble.appendChild(linkWrap);
        }

        if (msg.created_at) {
            const meta = document.createElement('div');
            meta.className = 'web-chat-time';
            meta.textContent = msg.created_at + (msg.channel === 'line' ? ' · LINE' : '');
            row.appendChild(bubble);
            row.appendChild(meta);
        } else {
            row.appendChild(bubble);
        }
        return row;
    }

    function createTypingRow() {
        const row = document.createElement('div');
        row.className = 'web-chat-row is-assistant';
        row.id = 'webChatTypingRow';
        const bubble = document.createElement('div');
        bubble.className = 'web-chat-bubble is-assistant web-chat-typing';
        bubble.setAttribute('aria-label', 'AI is typing');
        bubble.innerHTML = '<span></span><span></span><span></span>';
        row.appendChild(bubble);
        return row;
    }

    document.addEventListener('DOMContentLoaded', function () {
        const launcher = document.getElementById('webChatLauncher');
        const launcherMob = document.getElementById('webChatLauncherMob');
        const panel = document.getElementById('webAgentChatPanel');
        const closeBtn = document.getElementById('webChatCloseBtn');
        const clearBtn = document.getElementById('webChatClearBtn');
        const messagesEl = document.getElementById('webChatMessages');
        const form = document.getElementById('webChatForm');
        const input = document.getElementById('webChatInput');
        const sendBtn = document.getElementById('webChatSendBtn');
        const promptsEl = document.getElementById('webChatPrompts');

        if (!launcher || !panel || !messagesEl) return;

        async function loadHistory() {
            if (historyLoaded) return;
            historyLoaded = true;
            messagesEl.innerHTML = '<div class="p-3"><div class="ios-skeleton-line mb-2"></div><div class="ios-skeleton-line" style="width:72%;"></div></div>';
            try {
                const res = await fetch('/api/chat/history', { credentials: 'same-origin' });
                if (!res.ok) {
                    historyLoaded = false;
                    messagesEl.innerHTML = '';
                    messagesEl.appendChild(createEmptyWelcome());
                    return;
                }
                const data = await res.json().catch(() => ({}));
                const list = (data && Array.isArray(data.messages)) ? data.messages : [];
                messagesEl.innerHTML = '';
                if (!list.length) {
                    messagesEl.appendChild(createEmptyWelcome());
                } else {
                    list.forEach((m) => messagesEl.appendChild(renderBubble(m)));
                }
                scrollToBottom(messagesEl);
            } catch (e) {
                historyLoaded = false;
                messagesEl.innerHTML = '';
                messagesEl.appendChild(createEmptyWelcome());
            }
        }

        function openPanel() {
            panel.classList.add('open');
            panel.setAttribute('aria-hidden', 'false');
            launcher.setAttribute('aria-expanded', 'true');
            if (launcherMob) launcherMob.setAttribute('aria-expanded', 'true');
            loadHistory();
            // On phones, opening chat must not pop the keyboard. Users tap the field when they want to type.
            if (isMobileChatUi()) {
                if (typeof window.__resetChatInputFocusLock === 'function') window.__resetChatInputFocusLock();
                if (input) input.setAttribute('readonly', 'readonly');
                blurChatFocus(input);
                requestAnimationFrame(() => blurChatFocus(input));
                setTimeout(() => blurChatFocus(input), 80);
                return;
            }
            if (input) input.removeAttribute('readonly');
            setTimeout(() => { if (input) input.focus(); }, 120);
        }

        function closePanel() {
            panel.classList.remove('open');
            panel.setAttribute('aria-hidden', 'true');
            launcher.setAttribute('aria-expanded', 'false');
            if (launcherMob) launcherMob.setAttribute('aria-expanded', 'false');
            blurChatFocus(input);
        }

        launcher.addEventListener('click', function () {
            if (panel.classList.contains('open')) closePanel();
            else openPanel();
        });
        if (launcherMob) {
            launcherMob.addEventListener('click', function () {
                if (panel.classList.contains('open')) closePanel();
                else openPanel();
            });
        }

        if (closeBtn) closeBtn.addEventListener('click', closePanel);

        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && panel.classList.contains('open')) {
                closePanel();
            }
        });

        async function sendMessage(text) {
            const clean = String(text || '').trim();
            if (!clean || isSending) return;
            isSending = true;
            if (sendBtn) sendBtn.disabled = true;
            if (input) {
                input.value = '';
                input.disabled = true;
            }

            const welcome = messagesEl.querySelector('.web-chat-welcome');
            if (welcome) welcome.remove();

            messagesEl.appendChild(renderBubble({ role: 'user', content: clean }));
            const typing = createTypingRow();
            messagesEl.appendChild(typing);
            scrollToBottom(messagesEl);

            try {
                const res = await fetch('/api/chat/send', {
                    method: 'POST',
                    credentials: 'same-origin',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': getCsrf()
                    },
                    body: JSON.stringify({ message: clean })
                });
                const data = await res.json().catch(() => ({}));
                typing.remove();

                if (res.ok && data && data.ok) {
                    messagesEl.appendChild(renderBubble({
                        role: 'assistant',
                        content: data.reply || 'เรียบร้อยครับ',
                        actions: data.actions || [],
                        links: data.links || [],
                        created_at: data.created_at || ''
                    }));
                } else {
                    const errText = (data && data.error) || 'ไม่สามารถส่งข้อความได้ กรุณาลองใหม่อีกครั้ง';
                    messagesEl.appendChild(renderBubble({
                        role: 'assistant',
                        content: errText
                    }));
                }
            } catch (err) {
                typing.remove();
                messagesEl.appendChild(renderBubble({
                    role: 'assistant',
                    content: 'การเชื่อมต่อขัดข้อง กรุณาลองใหม่อีกครั้ง'
                }));
            } finally {
                isSending = false;
                if (sendBtn) sendBtn.disabled = false;
                if (input) {
                    input.disabled = false;
                    if (!isMobileChatUi()) input.focus();
                }
                scrollToBottom(messagesEl);
            }
        }

        if (form) {
            form.addEventListener('submit', function (e) {
                e.preventDefault();
                sendMessage(input ? input.value : '');
            });
        }

        if (input) {
            let allowChatInputFocus = false;
            window.__resetChatInputFocusLock = function () { allowChatInputFocus = false; };
            const unlockChatInput = function () {
                allowChatInputFocus = true;
                input.removeAttribute('readonly');
            };
            input.addEventListener('pointerdown', unlockChatInput);
            input.addEventListener('touchstart', unlockChatInput, { passive: true });
            input.addEventListener('click', function () {
                unlockChatInput();
                input.focus();
            });
            input.addEventListener('focus', function () {
                if (isMobileChatUi() && !allowChatInputFocus) {
                    input.setAttribute('readonly', 'readonly');
                    input.blur();
                }
            });
            input.addEventListener('keydown', function (e) {
                if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    sendMessage(input.value);
                }
            });
        }

        if (promptsEl) {
            promptsEl.addEventListener('click', function (e) {
                const btn = e.target.closest('[data-chat-prompt]');
                if (!btn) return;
                const promptText = btn.getAttribute('data-chat-prompt');
                if (promptText) sendMessage(promptText);
            });
        }

        if (clearBtn) {
            clearBtn.addEventListener('click', function () {
                const doClear = async () => {
                    try {
                        const res = await fetch('/api/chat/history', {
                            method: 'DELETE',
                            credentials: 'same-origin',
                            headers: { 'X-CSRFToken': getCsrf() }
                        });
                        if (res.ok) {
                            messagesEl.innerHTML = '';
                            messagesEl.appendChild(createEmptyWelcome());
                            if (window.IOSUI && window.IOSUI.toast) {
                                window.IOSUI.toast('ล้างประวัติการสนทนาแล้ว', 'info');
                            }
                        } else if (window.IOSUI && window.IOSUI.toast) {
                            window.IOSUI.toast('ไม่สามารถล้างประวัติแชทได้ กรุณาลองใหม่', 'danger');
                        }
                    } catch (_) {
                        if (window.IOSUI && window.IOSUI.toast) {
                            window.IOSUI.toast('การเชื่อมต่อขัดข้อง กรุณาลองใหม่', 'danger');
                        }
                    }
                };
                if (window.IOSUI && typeof window.IOSUI.confirm === 'function') {
                    window.IOSUI.confirm(
                        'ล้างประวัติแชท AI',
                        'ต้องการลบประวัติการสนทนาทั้งหมดของคุณใช่หรือไม่?',
                        doClear,
                        { danger: true, confirmText: 'ล้างประวัติ', cancelText: 'ยกเลิก' }
                    );
                } else if (window.confirm('ต้องการลบประวัติการสนทนาทั้งหมดของคุณใช่หรือไม่?')) {
                    doClear();
                }
            });
        }
    });
})();
