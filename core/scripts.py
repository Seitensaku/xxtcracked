"""Platform-independent JavaScript payloads for Chaoxing DOM extraction, login, and auto-fill.

Supports:
- Standalone homework / exam pages (.questionLi, .padBom50, etc.)
- Chapter quizzes / 章节测试 (3-level nested iframes: studentstudy -> knowledge/cards -> work/index.html -> frame_content/api/work)
- All Chaoxing question types: 单选题, 多选题, 判断题 (incl. classic .Zy_ulBottom .ri/.wr), 多空填空题, 主观计算/简答题

Works identically across:
- Windows Edge WebView2
- Android System WebView
- iOS WKWebView
"""

from __future__ import annotations

import json
from typing import Any

# Multi-strategy question container discovery + recursive same-origin nested iframe traversal
FIND_QUESTION_CONTEXT_JS = """
function findQuestionContextInWindow(win) {
    const doc = win.document;
    const root = doc.body || doc.documentElement;
    if (!root) return null;

    function isVisible(el) {
        if (!el) return false;
        const st = win.getComputedStyle(el);
        return st && st.display !== 'none' && st.visibility !== 'hidden';
    }

    function filterLeafContainers(list) {
        const arr = Array.from(list).filter(el => isVisible(el) && (el.innerText || '').trim().length > 0);
        return arr.filter(el => !arr.some(other => other !== el && el.contains(other)));
    }

    function looksLikeQuestion(el) {
        if (el.querySelector(".answerBg, .stem_answer, .Zy_ulTop, .Zy_ulBottom, .num_option, .num_option_dx, iframe[id^='ueditor_'], .edui-editor iframe, textarea, input[type='radio'], input[type='checkbox'], input[type='text']")) {
            return true;
        }
        const txt = (el.innerText || '').trim();
        return /^\\s*\\d+\\s*[\\.、．]/.test(txt) || /[（(【\\[]\\s*(单选题|多选题|判断题|填空题|简答题|计算题|名词解释|论述题|综合题|问答)/.test(txt);
    }

    const selectors = [
        '.questionLi',
        '.TiMu',
        'div[id^="sigleQuestionDiv_"], div[id^="singleQuestionDiv_"]',
        '.singleQuesId',
        'div[id^="question"][data], div[data-qid], div[questionid]',
        '.padBom50[data]',
        '.padBom50',
        '.mark_item',
        '.question_item, .questionBox, .ques_item'
    ];
    const broadSet = new Set(['.singleQuesId', '.padBom50', '.mark_item', '.TiMu']);

    for (const sel of selectors) {
        let raw;
        try {
            raw = doc.querySelectorAll(sel);
        } catch (e) {
            continue;
        }
        if (!raw || raw.length === 0) continue;
        const leaf = filterLeafContainers(raw);
        const matched = broadSet.has(sel) ? leaf.filter(looksLikeQuestion) : leaf;
        if (matched.length > 0) {
            return { doc: doc, win: win, nodes: matched, selector: sel, offsetX: 0, offsetY: 0, depth: 0 };
        }
    }

    const anchors = Array.from(doc.querySelectorAll('.stem_answer, .Zy_ulTop, .Zy_ulBottom, .edui-editor, .mark_name'));
    if (anchors.length > 0) {
        const parents = [];
        for (const a of anchors) {
            let cur = a.parentElement;
            for (let step = 0; step < 5 && cur && cur !== root; step++) {
                const txt = (cur.innerText || '').trim();
                const otherGroups = cur.querySelectorAll('.stem_answer, .Zy_ulTop, .Zy_ulBottom').length;
                if (otherGroups <= 1 && txt.length > 4 && (/\\d+\\s*[\\.、．]/.test(txt) || /[（(【\\[](单选|多选|判断|填空|简答|计算)/.test(txt))) {
                    if (!parents.includes(cur)) parents.push(cur);
                    break;
                }
                cur = cur.parentElement;
            }
        }
        const leaf = filterLeafContainers(parents);
        if (leaf.length > 0) {
            return { doc: doc, win: win, nodes: leaf, selector: 'fallback:anchors', offsetX: 0, offsetY: 0, depth: 0 };
        }
    }

    const headers = [];
    const headerRe = /^\\s*\\d+\\s*[\\.、．]?\\s*[（(【\\[]?(单选题|多选题|判断题|填空题|简答题|计算题|名词解释|论述题|综合题|问答题)/;
    const walker = doc.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    let node;
    while ((node = walker.nextNode())) {
        if (!isVisible(node) || node.children.length > 5) continue;
        const t = (node.innerText || '').trim();
        if (t.length >= 3 && t.length <= 240 && headerRe.test(t)) {
            headers.push(node);
        }
    }
    if (headers.length > 0) {
        const leafHeaders = filterLeafContainers(headers);
        const blocks = [];
        for (const h of leafHeaders) {
            let cur = h.parentElement;
            let best = null;
            while (cur && cur !== root) {
                const insideCount = leafHeaders.filter(other => cur.contains(other)).length;
                if (insideCount > 1) break;
                best = cur;
                if (leafHeaders.length === 1 && cur.querySelector(".answerBg, .stem_answer, .Zy_ulTop, .Zy_ulBottom, .num_option, textarea, iframe, input[type='radio'], input[type='checkbox'], input[type='text']")) {
                    break;
                }
                cur = cur.parentElement;
            }
            if (best && !blocks.includes(best)) blocks.push(best);
        }
        const leafBlocks = filterLeafContainers(blocks);
        if (leafBlocks.length > 0) {
            return { doc: doc, win: win, nodes: leafBlocks, selector: 'fallback:headers', offsetX: 0, offsetY: 0, depth: 0 };
        }
    }

    return null;
}

function isQuizDocReadOnly(doc) {
    if (!doc) return false;
    const hasEditable = !!doc.querySelector(
        "iframe[id^='ueditor_'], .edui-editor iframe, textarea, input[type='radio'], input[type='checkbox'], input[type='text'], .answerBg, .Zy_ulTop li, .Zy_ulBottom li"
    );
    if (hasEditable) return false;
    const hasReedit = !!doc.querySelector("a[onclick*='reediter'], .jb_btn_bg");
    if (hasReedit) {
        const btn = doc.querySelector("a[onclick*='reediter'], .jb_btn_bg");
        const t = btn ? (btn.innerText || '').trim() : '';
        if (!t || t.includes('修改答案') || t.includes('重做')) return true;
    }
    const bodyTxt = (doc.body ? doc.body.innerText : '') || '';
    return bodyTxt.includes('我的答案') && !doc.querySelector("a[onclick*='btnBlueSubmit'], .btnSubmit");
}

function findQuestionContext(rootWin, targetCardIndex) {
    // 1. 若指定了章节任务卡序号（如任务卡 #2），严格只在对应 .ans-attach-ct 卡片内部向下穿透！
    if (typeof targetCardIndex === 'number' && targetCardIndex >= 0) {
        const cardsQueue = [{ win: rootWin, offsetX: 0, offsetY: 0, depth: 0 }];
        const visitedCards = new Set([rootWin]);
        let cardsWin = null;
        let cardsOffX = 0, cardsOffY = 0;
        while (cardsQueue.length > 0) {
            const cur = cardsQueue.shift();
            if (cur.depth > 4) continue;
            try {
                const doc = cur.win.document;
                const href = (cur.win.location && cur.win.location.href) || '';
                if (href.includes('knowledge/cards') || doc.querySelector('.ans-attach-ct')) {
                    cardsWin = cur.win;
                    cardsOffX = cur.offsetX;
                    cardsOffY = cur.offsetY;
                    break;
                }
                for (const f of Array.from(doc.querySelectorAll('iframe, frame'))) {
                    try {
                        const cw = f.contentWindow;
                        if (!cw || visitedCards.has(cw)) continue;
                        void cw.document.documentElement;
                        visitedCards.add(cw);
                        const r = f.getBoundingClientRect();
                        cardsQueue.push({ win: cw, offsetX: cur.offsetX + (r.left || 0), offsetY: cur.offsetY + (r.top || 0), depth: cur.depth + 1 });
                    } catch (e) {}
                }
            } catch (e) {}
        }

        if (cardsWin) {
            let cards = Array.from(cardsWin.document.querySelectorAll('.ans-attach-ct'));
            if (cards.length === 0) {
                const ifrs = Array.from(cardsWin.document.querySelectorAll('iframe[module], iframe[src*="/ananas/modules/"]'));
                cards = ifrs.map(f => f.closest('.ans-attach-ct, p, div') || f.parentElement).filter(Boolean);
                cards = cards.filter((el, i, a) => a.indexOf(el) === i);
            }
            const cardEl = cards[targetCardIndex];
            if (cardEl) {
                const startIframe = cardEl.querySelector('iframe');
                if (startIframe && startIframe.contentWindow) {
                    try {
                        void startIframe.contentWindow.document.documentElement;
                        const sr = startIframe.getBoundingClientRect();
                        const sub = findQuestionContext(startIframe.contentWindow, -1);
                        if (sub && sub.nodes && sub.nodes.length > 0) {
                            sub.offsetX = cardsOffX + (sr.left || 0) + (sub.offsetX || 0);
                            sub.offsetY = cardsOffY + (sr.top || 0) + (sub.offsetY || 0);
                            sub.depth = (sub.depth || 0) + 2;
                            sub.selector = `${sub.selector} [任务卡#${targetCardIndex + 1}]`;
                            return sub;
                        }
                    } catch (e) {}
                }
            }
            return null;
        }
    }

    const direct = findQuestionContextInWindow(rootWin);
    if (direct && direct.nodes && direct.nodes.length > 0) {
        return direct;
    }

    // BFS 递归穿透同源多层嵌套 iframe；当存在多个章节测验卡片时，自动跳过已完成/只读的测验卡片！
    const queue = [{ win: rootWin, offsetX: 0, offsetY: 0, depth: 0, fromFinishedCard: false }];
    const visited = new Set([rootWin]);
    let fallbackReadOnly = null;

    while (queue.length > 0) {
        const cur = queue.shift();
        if (cur.depth >= 6) continue;
        let iframes = [];
        try {
            iframes = Array.from(cur.win.document.querySelectorAll('iframe, frame'));
        } catch (e) {
            continue;
        }
        for (const f of iframes) {
            try {
                const st = cur.win.getComputedStyle(f);
                if (st && (st.display === 'none' || st.visibility === 'hidden')) continue;
            } catch (e) {}
            const attachCard = f.closest ? f.closest('.ans-attach-ct') : null;
            const cardFinished = cur.fromFinishedCard || !!(attachCard && attachCard.classList.contains('ans-job-finished'));

            let cw = null;
            try {
                cw = f.contentWindow;
                if (!cw || visited.has(cw)) continue;
                void cw.document.documentElement;
            } catch (e) {
                continue;
            }
            visited.add(cw);
            let r = { left: 0, top: 0 };
            try {
                r = f.getBoundingClientRect();
            } catch (e) {}
            const nextOffX = cur.offsetX + (r.left || 0);
            const nextOffY = cur.offsetY + (r.top || 0);
            const found = findQuestionContextInWindow(cw);
            if (found && found.nodes && found.nodes.length > 0) {
                found.offsetX = nextOffX;
                found.offsetY = nextOffY;
                found.depth = cur.depth + 1;
                found.selector = `${found.selector} (嵌套第${cur.depth + 1}层)`;
                if (cardFinished || isQuizDocReadOnly(cw.document)) {
                    if (!fallbackReadOnly) fallbackReadOnly = found;
                    continue;
                }
                return found;
            }
            queue.push({ win: cw, offsetX: nextOffX, offsetY: nextOffY, depth: cur.depth + 1, fromFinishedCard: cardFinished });
        }
    }
    return fallbackReadOnly;
}
"""


def build_always_foreground_init_js() -> str:
    """Document-start script injected into main frame & ALL child iframes BEFORE any page script runs.

    Makes Chaoxing permanently believe the browser window and video frame are visible, focused,
    and active in the foreground, so switching windows, moving the mouse outside, or minimizing
    NEVER triggers a pause in the first place.
    """
    return r"""
    (function() {
        try {
            const host = (location && location.hostname || '').toLowerCase();
            if (host && !/(^|\.)(chaoxing\.com|xuexitong\.com|chaoxing\.cc|xueyinonline\.com|erya100\.com|chaoxing\.edu\.cn)$/.test(host)) {
                return;
            }
            if (window.__neoAlwaysForegroundInstalled) return;
            window.__neoAlwaysForegroundInstalled = true;

            // 1. 永久伪装 Page Visibility API 与 document.hasFocus()
            const forceGetter = (obj, prop, val) => {
                try {
                    Object.defineProperty(obj, prop, {
                        get: () => val,
                        set: () => {},
                        configurable: true
                    });
                } catch (e) {}
            };

            const docTargets = [Document.prototype, document];
            for (const target of docTargets) {
                forceGetter(target, 'hidden', false);
                forceGetter(target, 'webkitHidden', false);
                forceGetter(target, 'mozHidden', false);
                forceGetter(target, 'msHidden', false);
                forceGetter(target, 'visibilityState', 'visible');
                forceGetter(target, 'webkitVisibilityState', 'visible');
                forceGetter(target, 'mozVisibilityState', 'visible');
                forceGetter(target, 'msVisibilityState', 'visible');
                try {
                    Object.defineProperty(target, 'hasFocus', {
                        value: function() { return true; },
                        writable: true,
                        configurable: true
                    });
                } catch (e) {}
            }

            // 2. 跨 Frame 判定目标是否为窗口 / 文档 / 根容器（不影响普通表单控件与按钮交互）
            const isWindowOrDoc = (t) => {
                if (!t) return false;
                try {
                    if (t === window || t === document) return true;
                    if (t.window === t && t.document) return true; // 任意同源 Window（含 top/parent）
                    if (t.nodeType === 9) return true;             // 任意 Document
                } catch (e) {}
                return false;
            };
            const isDocRootOrWindow = (t) => {
                if (isWindowOrDoc(t)) return true;
                try {
                    if (t && t.nodeType === 1 && (t.tagName === 'HTML' || t.tagName === 'BODY')) {
                        return true;
                    }
                } catch (e) {}
                return false;
            };

            // 3. 在学习通 / ExtJS / jQuery 绑定事件前，底层拦截切窗与失焦监听器注册
            const ALWAYS_DROP_EVENTS = new Set([
                'visibilitychange',
                'webkitvisibilitychange',
                'mozvisibilitychange',
                'msvisibilitychange',
                'freeze'
            ]);
            const WIN_DOC_DROP_EVENTS = new Set(['blur', 'pagehide']);
            const LEAVE_WINDOW_EVENTS = new Set(['mouseout', 'mouseleave']);

            const origAdd = EventTarget.prototype.addEventListener;
            const origRemove = EventTarget.prototype.removeEventListener;
            const listenerWrapMap = new WeakMap();

            const getWrapped = (origListener, wrapperFactory) => {
                if (!origListener || (typeof origListener !== 'function' && typeof origListener !== 'object')) {
                    return origListener;
                }
                let byType = listenerWrapMap.get(origListener);
                if (!byType) {
                    byType = Object.create(null);
                    listenerWrapMap.set(origListener, byType);
                }
                const key = wrapperFactory.key;
                if (!byType[key]) {
                    byType[key] = wrapperFactory.create(origListener);
                }
                return byType[key];
            };

            const invokeOriginal = (listener, ctx, ev) => {
                if (typeof listener === 'function') return listener.call(ctx, ev);
                if (listener && typeof listener.handleEvent === 'function') return listener.handleEvent(ev);
            };

            EventTarget.prototype.addEventListener = function(type, listener, options) {
                const evType = typeof type === 'string' ? type.toLowerCase() : '';
                if (!listener) return origAdd.call(this, type, listener, options);

                // (a) 彻底屏蔽页面可见性/冻结事件
                if (ALWAYS_DROP_EVENTS.has(evType)) {
                    return;
                }
                // (b) 屏蔽绑定在 window/document 上的失焦与离页事件（保留输入框 blur 正常校验）
                if (WIN_DOC_DROP_EVENTS.has(evType) && isWindowOrDoc(this)) {
                    return;
                }
                // (c) 屏蔽 window/document 上的离开窗口 focusout（保留页面内焦点切换）
                if (evType === 'focusout' && isWindowOrDoc(this)) {
                    const wrapped = getWrapped(listener, {
                        key: 'focusout_win',
                        create: (fn) => function(e) {
                            if (!e || !e.relatedTarget) return;
                            return invokeOriginal(fn, this, e);
                        }
                    });
                    return origAdd.call(this, type, wrapped, options);
                }
                // (d) 精准屏蔽学习通 videojs-ext 的 Ext.fly(top/document).on('mouseout', ...) 切窗检测：
                //     仅当鼠标移出浏览器窗口（relatedTarget/toElement 为空）时拦截，页面内悬停交互完全不受影响！
                if (LEAVE_WINDOW_EVENTS.has(evType) && isDocRootOrWindow(this)) {
                    const wrapped = getWrapped(listener, {
                        key: 'leave_win',
                        create: (fn) => function(e) {
                            const rel = e && (e.relatedTarget || e.toElement);
                            if (!rel) return;
                            return invokeOriginal(fn, this, e);
                        }
                    });
                    return origAdd.call(this, type, wrapped, options);
                }

                return origAdd.call(this, type, listener, options);
            };

            EventTarget.prototype.removeEventListener = function(type, listener, options) {
                const evType = typeof type === 'string' ? type.toLowerCase() : '';
                let targetListener = listener;
                const byType = listener && listenerWrapMap.get(listener);
                if (byType) {
                    if (evType === 'focusout' && byType.focusout_win) targetListener = byType.focusout_win;
                    else if (LEAVE_WINDOW_EVENTS.has(evType) && byType.leave_win) targetListener = byType.leave_win;
                }
                return origRemove.call(this, type, targetListener, options);
            };

            // 4. 屏蔽传统 on* 属性赋值（window.onblur / document.onvisibilitychange / document.onmouseout 等）
            const muteHandlerProp = (obj, prop) => {
                try {
                    Object.defineProperty(obj, prop, {
                        get: () => null,
                        set: () => {},
                        configurable: true
                    });
                } catch (e) {}
            };
            ['onblur', 'onfocusout', 'onpagehide', 'onfreeze', 'onvisibilitychange', 'onwebkitvisibilitychange', 'onmouseout', 'onmouseleave'].forEach(p => {
                muteHandlerProp(window, p);
                muteHandlerProp(document, p);
            });

            // 5. 捕获阶段双保险：即使有其他路径触发切窗/离焦事件，也在到达目标前截断
            const stopAll = (e) => {
                try { e.stopImmediatePropagation(); } catch (err) {}
            };
            const stopWinBlur = (e) => {
                if (e && isWindowOrDoc(e.target)) {
                    try { e.stopImmediatePropagation(); } catch (err) {}
                }
            };
            const stopWinFocusOut = (e) => {
                if (e && !e.relatedTarget) {
                    try { e.stopImmediatePropagation(); } catch (err) {}
                }
            };
            const stopWindowExitMouse = (e) => {
                const rel = e && (e.relatedTarget || e.toElement);
                if (!rel) {
                    try { e.stopImmediatePropagation(); } catch (err) {}
                }
            };
            ['visibilitychange', 'webkitvisibilitychange', 'mozvisibilitychange', 'msvisibilitychange', 'pagehide', 'freeze'].forEach(ev => {
                origAdd.call(window, ev, stopAll, true);
                origAdd.call(document, ev, stopAll, true);
            });
            origAdd.call(window, 'blur', stopWinBlur, true);
            origAdd.call(document, 'blur', stopWinBlur, true);
            origAdd.call(window, 'focusout', stopWinFocusOut, true);
            origAdd.call(document, 'focusout', stopWinFocusOut, true);
            ['mouseout', 'mouseleave'].forEach(ev => {
                origAdd.call(window, ev, stopWindowExitMouse, true);
                origAdd.call(document, ev, stopWindowExitMouse, true);
            });

            // 6. 定时轻量保活（针对学习通 mouseMovementConfig 防挂机计时，仅在视频播放时触发，避免后台久无鼠标移动被判定挂机）
            setInterval(() => {
                try {
                    const media = document.querySelector && document.querySelector('video, audio');
                    if (media && !media.paused && !media.ended) {
                        document.dispatchEvent(new MouseEvent('mousemove', {
                            bubbles: true,
                            cancelable: false,
                            clientX: 120,
                            clientY: 120
                        }));
                    }
                } catch (e) {}
            }, 25000);

            // 7. 记录用户在学习通登录页手动输入的账号（写入跨子域 Cookie，便于自动识别当前登录账号与下次自动登录）
            if (host.includes('passport2.chaoxing.com')) {
                const recordLoginUser = () => {
                    try {
                        const inp = document.querySelector('#phone, input[name="uname"]');
                        const val = inp ? String(inp.value || '').trim() : '';
                        if (val) {
                            document.cookie = '__neo_cx_user=' + encodeURIComponent(val) + '; domain=.chaoxing.com; path=/; max-age=2592000';
                        }
                    } catch (e) {}
                };
                origAdd.call(document, 'click', (e) => {
                    const t = e && e.target;
                    if (t && t.closest && t.closest('#loginBtn, .btn-big-blue')) {
                        recordLoginUser();
                    }
                }, true);
                origAdd.call(document, 'submit', recordLoginUser, true);
            }
        } catch (e) {}
    })();
    """


def build_auto_login_js(username: str, password: str) -> str:
    return f"""
    (function() {{
        let phoneInput = document.querySelector('#phone, input[name="uname"]');
        let pwdInput = document.querySelector('#pwd, input[name="password"]');
        let loginBtn = document.querySelector('#loginBtn, .btn-big-blue');
        if (phoneInput && pwdInput && loginBtn) {{
            try {{
                document.cookie = '__neo_cx_user=' + encodeURIComponent({json.dumps(username)}) + '; domain=.chaoxing.com; path=/; max-age=2592000';
            }} catch (e) {{}}
            // 自动勾选超星「下次自动登录」（自定义 <div class="auto-lg-next"><span class="check-input">）及原生复选框
            try {{
                const autoSpan = document.querySelector('.auto-lg-next .check-input');
                if (autoSpan) {{
                    const isChecked = (el) => el.classList.contains('checked-input') || /(checked|active|selected)/i.test(el.className || '');
                    if (!isChecked(autoSpan)) {{
                        autoSpan.click();
                        if (!isChecked(autoSpan)) {{
                            const wrap = autoSpan.closest('.auto-lg-next');
                            if (wrap) wrap.click();
                        }}
                    }}
                }}
                document.querySelectorAll('input[type="checkbox"]').forEach((cb) => {{
                    if (cb.checked) return;
                    const txt = ((cb.closest('label, div, p, li') || cb.parentElement)?.innerText || '').trim();
                    const idName = ((cb.id || '') + ' ' + (cb.name || '')).toLowerCase();
                    if (/自动登录|记住|协议|隐私/.test(txt) || /auto|remember|agree|protocol/.test(idName)) {{
                        cb.click();
                        if (!cb.checked) {{
                            cb.checked = true;
                            cb.dispatchEvent(new Event('change', {{ bubbles: true }}));
                        }}
                    }}
                }});
            }} catch (e) {{}}
            phoneInput.focus();
            phoneInput.value = {json.dumps(username)};
            phoneInput.dispatchEvent(new Event('input', {{ bubbles: true }}));
            phoneInput.dispatchEvent(new Event('change', {{ bubbles: true }}));
            phoneInput.blur();
            pwdInput.focus();
            pwdInput.value = {json.dumps(password)};
            pwdInput.dispatchEvent(new Event('input', {{ bubbles: true }}));
            pwdInput.dispatchEvent(new Event('change', {{ bubbles: true }}));
            pwdInput.blur();
            setTimeout(() => loginBtn.click(), 180);
            return 'LOGIN_SUBMITTED';
        }}
        return 'NOT_LOGIN_PAGE';
    }})();
    """


def build_click_sidebar_course_js() -> str:
    """Click the left-sidebar '课程' tab on Chaoxing personal space (i.chaoxing.com/base)."""
    return r"""
    (function() {
        try {
            const href = (location && location.href) || '';
            if (!/i\.chaoxing\.com/i.test(href) || /passport2\.chaoxing\.com/i.test(href)) {
                return JSON.stringify({ status: 'NOT_HOME' });
            }
            const isVisible = (el) => {
                if (!el) return false;
                const st = window.getComputedStyle(el);
                if (!st || st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) return false;
                const r = el.getBoundingClientRect();
                return r.width > 12 && r.height > 12;
            };
            // Check if any content iframe is already showing course list
            const iframes = Array.from(document.querySelectorAll('iframe'));
            const frameSrc = iframes.map((f) => f.getAttribute('src') || f.src || '').join(' ');
            const alreadyCourseFrame = /visit\/interaction|courselist|mycourse|mooc2-ans\/visit|mooc1-api/i.test(frameSrc);

            // Locate left sidebar '课程' menu item
            let target = null;
            const preferred = document.querySelectorAll(
                'div[role="menuitem"][name="课程"], li[name="课程"], li[dataname="kc"], a[title="课程"], #zne_kc_icon, .funclist li, .navshow li, .leftSide li, .leftSide a, .menu li, .sidebar li'
            );
            for (const el of preferred) {
                if (!isVisible(el)) continue;
                const txt = (el.innerText || el.textContent || '').replace(/\s+/g, '').trim();
                const r = el.getBoundingClientRect();
                if (txt === '课程' && r.left < 320) {
                    target = el;
                    break;
                }
            }
            if (!target) {
                for (const el of document.querySelectorAll('div[role="menuitem"], li, a, div')) {
                    if (!isVisible(el)) continue;
                    const txt = (el.innerText || el.textContent || '').replace(/\s+/g, '').trim();
                    const r = el.getBoundingClientRect();
                    if (txt === '课程' && r.left < 320 && r.width < 260 && r.height < 80) {
                        target = el;
                        break;
                    }
                }
            }
            if (!target) {
                return JSON.stringify({ status: alreadyCourseFrame ? 'ALREADY_ON_COURSE' : 'NOT_FOUND', frameSrc: frameSrc.slice(0, 160) });
            }
            const liHost = target.closest('li') || target;
            const innerClickable = liHost.querySelector('div[role="menuitem"][onclick], [onclick], div[role="menuitem"], a');
            const clickEl = (innerClickable && isVisible(innerClickable)) ? innerClickable : target;
            const cls = ((target.className || '') + ' ' + (liHost.className || '') + ' ' + (clickEl.className || '')).toLowerCase();
            if (alreadyCourseFrame || /\b(currents?|active|selected|on|cur)\b/.test(cls)) {
                return JSON.stringify({ status: 'ALREADY_ON_COURSE', frameSrc: frameSrc.slice(0, 160) });
            }
            clickEl.click();
            return JSON.stringify({
                status: 'CLICKED_COURSE',
                frameSrc: frameSrc.slice(0, 160),
            });
        } catch (e) {
            return JSON.stringify({ status: 'ERROR', error: String(e) });
        }
    })();
    """


def build_try_new_version_js() -> str:
    """Inspect current frame for '体验新版' button (top-right of Chaoxing Course page) and click if not already on new version."""
    return r"""
    (function() {
        try {
            const href = (location && location.href) || '';
            const isVisible = (el) => {
                if (!el) return false;
                const st = window.getComputedStyle(el);
                if (!st || st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) return false;
                const r = el.getBoundingClientRect();
                return r.width > 12 && r.height > 10;
            };

            const candidates = Array.from(document.querySelectorAll('a, button, div, span'));
            // 1. Check if already on the new version (e.g. '返回旧版' / '回到旧版' / '切换旧版' is visible)
            for (const el of candidates) {
                if (!isVisible(el)) continue;
                const txt = (el.innerText || '').replace(/\s+/g, '').trim();
                if (txt.length > 0 && txt.length <= 14 && /(返回旧版|回到旧版|切换旧版|旧版)/.test(txt)) {
                    return JSON.stringify({ status: 'ALREADY_NEW', text: txt, href });
                }
            }

            // 2. Find top-right '体验新版' button (prefer innermost clickable element in upper-right area)
            let best = null;
            let bestScore = -1;
            const vw = window.innerWidth || document.documentElement.clientWidth || 1000;
            for (const el of candidates) {
                if (!isVisible(el)) continue;
                const txt = (el.innerText || '').replace(/\s+/g, '').trim();
                if (!txt || txt.length > 16 || !txt.includes('体验新版')) continue;
                // Skip outer wrapper if an inner child also matches
                const childMatch = Array.from(el.children || []).some(
                    (ch) => isVisible(ch) && ((ch.innerText || '').replace(/\s+/g, '').trim().includes('体验新版'))
                );
                if (childMatch) continue;
                const r = el.getBoundingClientRect();
                let score = 10;
                if (txt === '体验新版') score += 20;
                if (r.top >= 0 && r.top < 240) score += 15;
                if (r.right > vw * 0.45) score += 15;
                if (el.tagName === 'A' || el.tagName === 'BUTTON') score += 10;
                if (score > bestScore) {
                    bestScore = score;
                    best = el;
                }
            }
            if (best) {
                best.click();
                return JSON.stringify({
                    status: 'CLICKED_NEW_VERSION',
                    text: (best.innerText || '').trim(),
                    href,
                });
            }

            // 3. Report whether course list content has already loaded in this frame
            const bodyTxt = (document.body && document.body.innerText) || '';
            const hasCourseList = /我学的课|全部课程|添加课程|开课|结课/.test(bodyTxt)
                || !!document.querySelector('.course-list, .courseList, .course-item, #courseList');
            return JSON.stringify({ status: hasCourseList ? 'COURSE_READY_NO_BTN' : 'WAITING', href });
        } catch (e) {
            return JSON.stringify({ status: 'ERROR', error: String(e) });
        }
    })();
    """


def build_detect_logged_in_account_js() -> str:
    """Inspect current Chaoxing page to determine login state, tracked username cookie, and login error text."""
    return r"""
    (function() {
        try {
            const href = (location && location.href) || '';
            const host = (location && location.hostname) || '';
            const isLoginPage = host.includes('passport2.chaoxing.com') && (
                href.includes('/login')
                || href.includes('/mlogin')
                || !!document.querySelector('#phone, input[name="uname"], #loginBtn')
            );
            const cookies = (document.cookie || '').split(';').map(s => s.trim());
            const readCookie = (name) => {
                const prefix = name + '=';
                for (const c of cookies) {
                    if (c.startsWith(prefix)) {
                        try { return decodeURIComponent(c.slice(prefix.length)); } catch (e) { return c.slice(prefix.length); }
                    }
                }
                return '';
            };
            const trackedUser = readCookie('__neo_cx_user').trim();
            const uid = (readCookie('_uid') || readCookie('UID') || '').trim();
            const hasSession = !isLoginPage && (!!uid || /(chaoxing\.com|xuexitong\.com)/i.test(host));

            let loginError = '';
            if (isLoginPage) {
                const errEl = document.querySelector('#err-txt, .err-tip, .error-txt, .err-txt, .tip_error');
                if (errEl) {
                    const st = window.getComputedStyle(errEl);
                    if (st && st.display !== 'none' && st.visibility !== 'hidden') {
                        loginError = (errEl.innerText || '').trim().slice(0, 80);
                    }
                }
            }
            return JSON.stringify({
                ok: true,
                href: href,
                isLoginPage: isLoginPage,
                loggedIn: hasSession,
                uid: uid,
                trackedUser: trackedUser,
                loginError: loginError
            });
        } catch (e) {
            return JSON.stringify({ ok: false, error: String(e) });
        }
    })();
    """


def build_clear_tracked_account_cookie_js() -> str:
    return r"""
    (function() {
        try {
            document.cookie = '__neo_cx_user=; domain=.chaoxing.com; path=/; max-age=0';
            document.cookie = '__neo_cx_user=; path=/; max-age=0';
        } catch (e) {}
        return 'OK';
    })();
    """


def build_extract_questions_js(card_index: int | None = None) -> str:
    card_arg = str(int(card_index)) if card_index is not None else "null"
    return f"""
    (function() {{
        try {{
            {FIND_QUESTION_CONTEXT_JS}
            let ctx = findQuestionContext(window, {card_arg});
            if (ctx && ctx.nodes && ctx.nodes.length > 0) {{
                let results = [];
                ctx.nodes.forEach((el, idx) => {{
                    let rect = el.getBoundingClientRect();
                    const isNodeVis = (node) => {{
                        if (!node) return false;
                        try {{
                            const st = ctx.win.getComputedStyle(node);
                            if (!st || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return false;
                            const nr = node.getBoundingClientRect();
                            return nr.width > 4 && nr.height > 4;
                        }} catch (e) {{
                            return false;
                        }}
                    }};
                    let allUeFrames = Array.from(el.querySelectorAll("iframe[id^='ueditor_'], .edui-editor iframe"));
                    let visUeFrames = allUeFrames.filter(f => isNodeVis(f) || isNodeVis(f.closest('.edui-editor')));
                    let ueFrames = visUeFrames.length > 0 ? visUeFrames : allUeFrames;
                    let visTextareas = Array.from(el.querySelectorAll("textarea")).filter(ta => {{
                        if (ta.closest('.edui-editor') || ta.id === 'ueditor_textarea_editorValue' || ta.name === 'editorValue') return false;
                        return isNodeVis(ta);
                    }});
                    let visTextInputs = Array.from(el.querySelectorAll("input[type='text'], input:not([type])")).filter(inp => {{
                        if (inp.disabled || inp.readOnly) return false;
                        return isNodeVis(inp);
                    }});
                    let visContentEditables = Array.from(el.querySelectorAll("[contenteditable='true'], [contenteditable='']")).filter(ce => {{
                        if (ce.closest('.edui-editor')) return false;
                        return isNodeVis(ce);
                    }});
                    const answerTextFieldSel = 'textarea[id^="answer"], textarea[name^="answer"], input[type="text"][id^="answer"], input[type="text"][name^="answer"], input:not([type])[id^="answer"], input:not([type])[name^="answer"]';
                    let realAnswerFields = Array.from(el.querySelectorAll(answerTextFieldSel)).filter(f => f.id !== 'ueditor_textarea_editorValue' && f.name !== 'editorValue');
                    if (realAnswerFields.length === 0 && ctx.nodes.length === 1) {{
                        const formRoot = ctx.doc.querySelector('#submitTest') || ctx.doc;
                        realAnswerFields = Array.from(formRoot.querySelectorAll(answerTextFieldSel)).filter(f => f.id !== 'ueditor_textarea_editorValue' && f.name !== 'editorValue');
                    }}
                    let hasChoiceOptions = !!el.querySelector(".answerBg, .Zy_ulTop li, .Zy_ulBottom li, .stem_answer .clearfix, .stem_answer > div, .stem_answer > li, .num_option, .num_option_dx, [onclick*='addChoice'], [onclick*='Choice'], .answer_p, input[type='radio'], input[type='checkbox']");
                    let hasTrueFalseIcons = !!el.querySelector(".Zy_ulBottom, .ri, .wr, input[type='radio'][value='true' i], input[type='radio'][value='false' i]");

                    // 尽量保留 DOM 中可见的 LaTeX 源码与上下标，避免纯文本把 x² 拍平成 x2 或丢失公式
                    let rawText = (el.innerText || "").trim();
                    try {{
                        if (el.querySelector("sup, sub, script[type*='math/tex'], annotation[encoding='application/x-tex'], [data-latex]")) {{
                            const clone = el.cloneNode(true);
                            clone.querySelectorAll(".edui-editor, script:not([type*='math/tex']), style").forEach(n => n.remove());
                            clone.querySelectorAll("script[type*='math/tex']").forEach(sc => {{
                                const tex = (sc.textContent || "").trim();
                                const span = ctx.doc.createElement("span");
                                span.textContent = tex ? ` $${{tex}}$ ` : "";
                                sc.replaceWith(span);
                            }});
                            clone.querySelectorAll(".katex").forEach(kt => {{
                                const ann = kt.querySelector("annotation[encoding='application/x-tex']");
                                if (ann && ann.textContent) {{
                                    const span = ctx.doc.createElement("span");
                                    span.textContent = ` $${{ann.textContent.trim()}}$ `;
                                    kt.replaceWith(span);
                                }}
                            }});
                            clone.querySelectorAll("sup").forEach(sup => {{
                                const t = (sup.textContent || "").trim();
                                if (t) sup.textContent = `^(${{t}})`;
                            }});
                            clone.querySelectorAll("sub").forEach(sub => {{
                                const t = (sub.textContent || "").trim();
                                if (t) sub.textContent = `_(${{t}})`;
                            }});
                            const richTxt = (clone.textContent || "").replace(/[ \\t]+/g, " ").replace(/\\n{{3,}}/g, "\\n\\n").trim();
                            if (richTxt.length >= Math.min(8, rawText.length)) {{
                                rawText = richTxt;
                            }}
                        }}
                    }} catch (e) {{}}

                    let head = rawText.slice(0, 220);
                    let docTypeHint = "";
                    try {{
                        const th = ctx.doc.querySelector(".type_tit, .mark_title, .questionType, .titTxt, .typeName, .head_title, .topTitle");
                        if (th) docTypeHint = (th.innerText || "").trim().slice(0, 60);
                    }} catch (e) {{}}
                    let headWithDoc = head + " " + docTypeHint;
                    let isSubjHeader = /[（(【\\[]\\s*(计算题|简答题|论述题|证明题|解答题|综合题|问答题|名词解释)/.test(headWithDoc);
                    let isBlankHeader = /[（(【\\[]\\s*填空|填空题|第\\s*1\\s*空/.test(headWithDoc);
                    let isBlankType = !isSubjHeader && !hasChoiceOptions && (
                        isBlankHeader
                        || visTextInputs.length > 0
                        || visContentEditables.length > 0
                        || ueFrames.length > 1
                        || visTextareas.length > 1
                        || realAnswerFields.length > 1
                    );
                    let isSubj = !isBlankType && !hasChoiceOptions && (isSubjHeader || ueFrames.length > 0 || visTextareas.length > 0 || realAnswerFields.length > 0);
                    let isMultiType = !isSubj && !isBlankType && (/[（(【\\[]\\s*(多选题|不定项)/.test(headWithDoc) || !!el.querySelector("input[type='checkbox'], .num_option_dx"));
                    let isJudgeType = !isSubj && !isBlankType && !isMultiType && (/[（(【\\[]\\s*判断题/.test(headWithDoc) || (hasTrueFalseIcons && !el.querySelector(".Zy_ulTop li, .num_option, .num_option_dx")));

                    let qType = "单选题";
                    if (isBlankType) {{
                        let blankCnt = Math.max(visTextInputs.length, visContentEditables.length, visTextareas.length, ueFrames.length, realAnswerFields.length, 1);
                        qType = `填空题（共 ${{blankCnt}} 空，请按顺序返回 ${{blankCnt}} 个答案）`;
                    }} else if (isSubj) {{
                        qType = "主观计算/简答题";
                    }} else if (isMultiType) {{
                        qType = "多选题";
                    }} else if (isJudgeType) {{
                        qType = "判断题";
                        if (hasTrueFalseIcons && !/[对错√×]/.test(rawText.slice(-30))) {{
                            rawText += "\\n选项：对(√) / 错(×)";
                        }}
                    }}

                    // 全面检测视觉/公式元素（含懒加载 img、MathJax、KaTeX、SVG、MathML、Canvas、表格、上下标、空白公式选项等）
                    const imgEls = Array.from(el.querySelectorAll("img")).filter(img => {{
                        if (img.closest(".edui-editor, .markBtn, .signBtn, .collectBtn")) return false;
                        const w = img.naturalWidth || img.width || 0;
                        const h = img.naturalHeight || img.height || 0;
                        const hasLazySrc = !!(img.currentSrc || img.src || img.getAttribute("data-original") || img.getAttribute("data-src") || img.getAttribute("src"));
                        // 未加载完成的懒加载图片 (w===0) 必须保留，已加载的仅忽略极小装饰点
                        return hasLazySrc && (w === 0 || w >= 12 || h >= 12);
                    }});
                    let imgs = imgEls
                        .map(img => img.currentSrc || img.src || img.getAttribute("data-original") || img.getAttribute("data-src") || "")
                        .filter(Boolean);

                    const hasMathDom = !!el.querySelector(
                        "mjx-container, .MathJax, .MathJax_Display, .MathJax_SVG, .MathJax_CHTML, .MathJax_Preview, " +
                        ".katex, math, script[type*='math/tex'], [data-latex], [class*='formula'], [class*='katex'], " +
                        "canvas, table, sup, sub"
                    );
                    const hasContentSvg = Array.from(el.querySelectorAll("svg")).some(svg => {{
                        if (svg.closest(".edui-editor, .markBtn, .signBtn, .collectBtn, .flag, [class*='mark'], [class*='sign']")) return false;
                        const r = svg.getBoundingClientRect();
                        return r.width === 0 || r.width >= 18 || r.height >= 18 || svg.querySelectorAll("path, use, text").length >= 2;
                    }});
                    const hasBlankOption = Array.from(el.querySelectorAll(".answerBg, .Zy_ulTop li, .stem_answer > div")).some(optEl => {{
                        const t = (optEl.innerText || "").trim().replace(/^[A-H][\\.、．\\s]*/i, "").trim();
                        return t.length === 0;
                    }});
                    const hasMathChars = /[∫∑∏√∞≠≤≥≈∂∇∈∉⊂⊆∪∩∀∃→⇒⇔±×÷⋅αβγδεζηθικλμνξπρστυφχψωΔΣΩΛΘΦΨ]/.test(rawText);
                    let hasFontSecret = el.classList.contains("font-cxsecret")
                        || !!el.querySelector(".font-cxsecret, [class*='font-cxsecret']");
                    const needsVisual = imgEls.length > 0 || isSubj || hasFontSecret || hasMathDom || hasContentSvg || hasBlankOption || hasMathChars;

                    const qDomId = el.id || el.getAttribute("data") || el.getAttribute("questionid") || el.getAttribute("data-qid") || "";
                    const ansField = el.querySelector('textarea[id^="answer"], textarea[name^="answer"], input[name^="answer"], input[name^="questionId"]');
                    const ansKey = ansField ? (ansField.id || ansField.name || ansField.value || "") : "";
                    const formulaCnt = el.querySelectorAll("img, svg, mjx-container, .MathJax, .katex, math, canvas, table").length;
                    const qSig = `${{qDomId}}|${{ansKey}}|${{(el.innerHTML || "").length}}|${{formulaCnt}}|${{rawText.slice(0, 120)}}`;

                    results.push({{
                        id: String(idx + 1),
                        type: qType,
                        text: rawText,
                        sig: qSig,
                        hasImg: needsVisual,
                        hasFormula: hasMathDom || hasContentSvg || hasMathChars || hasBlankOption,
                        hasFontSecret: hasFontSecret,
                        imgUrls: imgs,
                        rect: {{
                            x: rect.x + (ctx.offsetX || 0),
                            y: rect.y + (ctx.offsetY || 0),
                            width: rect.width,
                            height: rect.height
                        }}
                    }});
                }});
                let ctxUrl = "";
                try {{ ctxUrl = ctx.win.location.href; }} catch (e) {{}}
                return JSON.stringify({{
                    ok: true,
                    selector: ctx.selector,
                    items: results,
                    url: ctxUrl || location.href,
                    nestedDepth: ctx.depth || 0
                }});
            }}

            const doc = document;
            const childFrames = Array.from(doc.querySelectorAll('iframe')).map(f => (f.src || f.id || f.name || '').slice(0, 70)).filter(Boolean);
            const probe = {{
                url: location.href.slice(0, 120),
                questionLi: doc.querySelectorAll('.questionLi').length,
                TiMu: doc.querySelectorAll('.TiMu').length,
                singleQuesId: doc.querySelectorAll('.singleQuesId').length,
                padBom50: doc.querySelectorAll('.padBom50').length,
                answerBg: doc.querySelectorAll('.answerBg').length,
                stem_answer: doc.querySelectorAll('.stem_answer').length,
                iframes: doc.querySelectorAll('iframe').length,
                childFrames: childFrames.slice(0, 4),
                sampleNode: ''
            }};
            const walker = doc.createTreeWalker(doc.body || doc.documentElement, NodeFilter.SHOW_ELEMENT);
            let n;
            while ((n = walker.nextNode())) {{
                if (n.children.length <= 3) {{
                    const t = (n.innerText || '').trim();
                    if (t.length > 2 && t.length < 80 && /(单选题|多选题|判断题|填空题|简答题)/.test(t)) {{
                        const p = n.parentElement;
                        const gp = p ? p.parentElement : null;
                        const desc = el => el ? `${{el.tagName.toLowerCase()}}${{el.id ? '#' + el.id : ''}}${{el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\\s+/).join('.') : ''}}` : '';
                        probe.sampleNode = `${{desc(gp)}} > ${{desc(p)}} > ${{desc(n)}} [${{t.slice(0, 24)}}]`;
                        break;
                    }}
                }}
            }}
            return JSON.stringify({{ ok: false, items: [], diag: probe }});
        }} catch (err) {{
            return JSON.stringify({{ ok: false, items: [], error: String(err) }});
        }}
    }})();
    """


def build_frame_offset_js(frame_url: str, frame_name: str) -> str:
    return f"""
    (function() {{
        const targetUrl = {json.dumps(frame_url or "")};
        const targetName = {json.dumps(frame_name or "")};
        function search(win, ox, oy, depth) {{
            if (depth > 5) return null;
            let list = [];
            try {{ list = Array.from(win.document.querySelectorAll('iframe')); }} catch (e) {{ return null; }}
            for (const f of list) {{
                const src = f.src || '';
                const name = f.name || f.id || '';
                const r = f.getBoundingClientRect();
                const nx = ox + r.left, ny = oy + r.top;
                if ((targetName && name === targetName) || (targetUrl && src && (src === targetUrl || targetUrl.includes(src) || src.includes(targetUrl)))) {{
                    return {{ x: nx, y: ny }};
                }}
                try {{
                    if (f.contentWindow && f.contentWindow.document) {{
                        const sub = search(f.contentWindow, nx, ny, depth + 1);
                        if (sub) return sub;
                    }}
                }} catch (e) {{}}
            }}
            return null;
        }}
        const found = search(window, 0, 0, 0);
        return JSON.stringify(found || {{ x: 0, y: 0 }});
    }})();
    """


def build_prepare_question_visual_js(index: int, card_index: int | None = None) -> str:
    """Trigger lazy images & temporarily fit wide formulas/tables/images into viewport width before screenshotting."""
    card_arg = str(int(card_index)) if card_index is not None else "null"
    return f"""
    (function() {{
        try {{
            {FIND_QUESTION_CONTEXT_JS}
            let ctx = findQuestionContext(window, {card_arg});
            if (!ctx || !ctx.nodes[{index}]) return JSON.stringify({{ ok: false, imgPending: 0 }});
            let el = ctx.nodes[{index}];
            const targetWin = ctx.win || window;
            const vv = window.visualViewport;
            const topVw = (vv && vv.width > 80) ? vv.width : (window.innerWidth || 1000);
            const elRect = el.getBoundingClientRect();
            const availW = Math.max(220, Math.min(topVw - 24, (elRect.width > 80 ? elRect.width : topVw - 24) - 8));

            const saveStyle = (node) => {{
                if (!node || node.getAttribute('data-neo-fit-orig') !== null) return;
                node.setAttribute('data-neo-fit-orig', node.getAttribute('style') || '');
            }};

            // 0. 窄屏桌面容器横向自适应：防止 900px/1100px 桌面版居中容器在手机 360px 视口中把题目挤出右边界（导致只截到左侧题号细条）
            try {{
                if (topVw < 760) {{
                    const initR = el.getBoundingClientRect();
                    if (initR.width > topVw - 8 || initR.left > topVw * 0.22) {{
                        let anc = el;
                        for (let depth = 0; depth < 12 && anc; depth++) {{
                            const ar = anc.getBoundingClientRect ? anc.getBoundingClientRect() : null;
                            if (anc === el || anc === (ctx.doc && ctx.doc.body) || (ar && (ar.width > topVw - 4 || ar.left > topVw * 0.18))) {{
                                saveStyle(anc);
                                anc.style.setProperty('width', '100%', 'important');
                                anc.style.setProperty('max-width', '100%', 'important');
                                anc.style.setProperty('min-width', '0', 'important');
                                anc.style.setProperty('margin-left', '0', 'important');
                                anc.style.setProperty('margin-right', '0', 'important');
                                anc.style.setProperty('box-sizing', 'border-box', 'important');
                                anc.style.setProperty('float', 'none', 'important');
                            }}
                            if (anc.scrollLeft && anc.scrollLeft > 0) anc.scrollLeft = 0;
                            if (ctx.doc && anc === ctx.doc.body) break;
                            anc = anc.parentElement;
                        }}
                        if (targetWin && typeof targetWin.scrollTo === 'function') {{
                            try {{ targetWin.scrollTo(0, targetWin.scrollY || 0); }} catch (e) {{}}
                        }}
                        const afterR = el.getBoundingClientRect();
                        const fullElW = Math.max(afterR.width || 0, el.scrollWidth || 0);
                        if (fullElW > topVw - 4) {{
                            const zRatio = Math.max(0.45, Math.min(0.98, (topVw - 14) / fullElW));
                            saveStyle(el);
                            el.setAttribute('data-neo-fit-scaled', '1');
                            el.style.setProperty('zoom', String(zRatio), 'important');
                        }}
                    }}
                }}
            }} catch (e) {{}}

            // 1. Trigger any lazy-loaded images inside the question
            let imgTotal = 0;
            let imgPending = 0;
            Array.from(el.querySelectorAll('img')).forEach(img => {{
                try {{
                    if (img.closest('.edui-editor, .markBtn, .signBtn, .collectBtn')) return;
                    const ds = img.getAttribute('data-original') || img.getAttribute('data-src') || img.getAttribute('data-lazy');
                    if (ds && (!img.getAttribute('src') || img.getAttribute('src').startsWith('data:image/gif'))) {{
                        img.setAttribute('src', ds);
                    }}
                    try {{ img.loading = 'eager'; }} catch (e) {{}}
                    const src = img.currentSrc || img.src || '';
                    if (!src) return;
                    imgTotal++;
                    if (!img.complete || img.naturalWidth === 0) imgPending++;
                    // Fit oversized question/option images cleanly inside narrow mobile width
                    const ir = img.getBoundingClientRect();
                    if (ir.width > availW + 4) {{
                        saveStyle(img);
                        img.style.setProperty('max-width', '100%', 'important');
                        img.style.setProperty('height', 'auto', 'important');
                    }}
                }} catch (e) {{}}
            }});

            // 2. Reset horizontal scrollLeft & fit wide formulas / tables / SVGs / pre blocks that overflow viewport width
            const wideSel = 'table, mjx-container, .MathJax, .MathJax_Display, .katex-display, .katex, svg, pre, [class*="formula"]';
            Array.from(el.querySelectorAll('*')).forEach(node => {{
                try {{
                    if (node.closest('.edui-editor')) return;
                    if (node.scrollLeft && node.scrollLeft > 0) {{
                        node.scrollLeft = 0;
                    }}
                    const st = targetWin.getComputedStyle(node);
                    if (st && (st.overflowX === 'auto' || st.overflowX === 'scroll') && node.scrollWidth > availW + 6) {{
                        saveStyle(node);
                        node.style.setProperty('overflow-x', 'visible', 'important');
                    }}
                }} catch (e) {{}}
            }});

            Array.from(el.querySelectorAll(wideSel)).forEach(node => {{
                try {{
                    if (node.closest('.edui-editor, .markBtn, .signBtn, .collectBtn')) return;
                    if (node.parentElement && node.parentElement.closest('[data-neo-fit-scaled="1"]')) return;
                    const nr = node.getBoundingClientRect();
                    const fullW = Math.max(nr.width || 0, node.scrollWidth || 0);
                    if (fullW > availW + 6) {{
                        const ratio = Math.max(0.45, Math.min(0.98, availW / fullW));
                        saveStyle(node);
                        node.setAttribute('data-neo-fit-scaled', '1');
                        node.style.setProperty('zoom', String(ratio), 'important');
                        node.style.setProperty('max-width', 'none', 'important');
                    }}
                }} catch (e) {{}}
            }});

            return JSON.stringify({{ ok: true, imgTotal: imgTotal, imgPending: imgPending }});
        }} catch (e) {{
            return JSON.stringify({{ ok: false, imgPending: 0, error: String(e) }});
        }}
    }})();
    """


def build_check_question_images_js(index: int, card_index: int | None = None) -> str:
    """Return whether all content images inside question[index] have finished loading."""
    card_arg = str(int(card_index)) if card_index is not None else "null"
    return f"""
    (function() {{
        try {{
            {FIND_QUESTION_CONTEXT_JS}
            let ctx = findQuestionContext(window, {card_arg});
            if (!ctx || !ctx.nodes[{index}]) return JSON.stringify({{ ready: true, pending: 0 }});
            let el = ctx.nodes[{index}];
            let pending = 0;
            for (const img of Array.from(el.querySelectorAll('img'))) {{
                try {{
                    if (img.closest('.edui-editor, .markBtn, .signBtn, .collectBtn')) continue;
                    const src = img.currentSrc || img.src || '';
                    if (!src || src.startsWith('data:')) continue;
                    if (!img.complete) {{
                        pending++;
                    }}
                }} catch (e) {{}}
            }}
            return JSON.stringify({{ ready: pending === 0, pending: pending }});
        }} catch (e) {{
            return JSON.stringify({{ ready: true, pending: 0 }});
        }}
    }})();
    """


def build_restore_question_visual_js(index: int, card_index: int | None = None) -> str:
    """Restore any temporary wide-formula / image styles and hidden fixed bars applied during question screenshotting."""
    card_arg = str(int(card_index)) if card_index is not None else "null"
    return f"""
    (function() {{
        try {{
            {FIND_QUESTION_CONTEXT_JS}
            let ctx = findQuestionContext(window, {card_arg});
            const docs = [document];
            if (ctx && ctx.doc && ctx.doc !== document) docs.push(ctx.doc);
            for (const rootDoc of docs) {{
                try {{
                    Array.from(rootDoc.querySelectorAll('[data-neo-fit-orig]')).forEach(node => {{
                        try {{
                            const orig = node.getAttribute('data-neo-fit-orig');
                            if (orig) node.setAttribute('style', orig);
                            else node.removeAttribute('style');
                            node.removeAttribute('data-neo-fit-orig');
                            node.removeAttribute('data-neo-fit-scaled');
                        }} catch (e) {{}}
                    }});
                    Array.from(rootDoc.querySelectorAll('[data-neo-occluder-hidden="1"]')).forEach(oc => {{
                        try {{
                            oc.style.removeProperty('display');
                            oc.removeAttribute('data-neo-occluder-hidden');
                        }} catch (e) {{}}
                    }});
                    Array.from(rootDoc.querySelectorAll('[data-neo-inner-scroll-saved]')).forEach(sc => {{
                        try {{
                            const topVal = Number(sc.getAttribute('data-neo-inner-scroll-saved') || '0');
                            sc.scrollTop = isFinite(topVal) ? topVal : 0;
                            sc.removeAttribute('data-neo-inner-scroll-saved');
                        }} catch (e) {{}}
                    }});
                }} catch (e) {{}}
            }}
            return 'OK';
        }} catch (e) {{
            return 'ERR';
        }}
    }})();
    """


def build_scroll_question_js(
    index: int,
    card_index: int | None = None,
    slice_offset_y: float = 0.0,
) -> str:
    card_arg = str(int(card_index)) if card_index is not None else "null"
    slice_off_arg = f"{max(0.0, float(slice_offset_y)):.2f}"
    return f"""
    (function() {{
        try {{
            {FIND_QUESTION_CONTEXT_JS}
            let ctx = findQuestionContext(window, {card_arg});
            if (!ctx || !ctx.nodes[{index}]) return "";
            let el = ctx.nodes[{index}];
            const sliceOffsetY = {slice_off_arg};

            // 触发可能存在的懒加载公式/题干图片立即加载
            try {{
                el.querySelectorAll('img[data-original], img[data-src]').forEach(img => {{
                    const ds = img.getAttribute('data-original') || img.getAttribute('data-src');
                    if (ds && !img.getAttribute('src')) img.setAttribute('src', ds);
                }});
            }} catch (e) {{}}

            const vv = window.visualViewport;
            const useVv = !!(vv && vv.width > 80 && vv.height > 80);
            const vvOffX = useVv ? (vv.offsetLeft || 0) : 0;
            const vvOffY = useVv ? (vv.offsetTop || 0) : 0;
            const vw = useVv ? vv.width : (window.innerWidth || 1000);
            const vh = useVv ? vv.height : (window.innerHeight || 800);

            // 收集从外到内的 iframe 链路（兼容章节测试多层嵌套 iframe）
            const frameChain = [];
            const winChain = [];
            try {{
                let w = ctx.win;
                for (let step = 0; step < 6 && w; step++) {{
                    winChain.push(w);
                    if (w === window) break;
                    if (w.frameElement) frameChain.unshift(w.frameElement);
                    w = w.parent;
                }}
            }} catch (e) {{}}
            if (winChain.length === 0) winChain.push(window);

            // 收集 el 所在文档中可纵向滚动的祖先容器（从内到外）
            const scrollAncestors = [];
            try {{
                let cur = el.parentElement;
                const dWin = ctx.win || window;
                for (let step = 0; step < 12 && cur && cur !== ctx.doc.body && cur !== ctx.doc.documentElement; step++) {{
                    const st = dWin.getComputedStyle(cur);
                    if (st && (st.overflowY === 'auto' || st.overflowY === 'scroll') && cur.scrollHeight > cur.clientHeight + 8) {{
                        scrollAncestors.push(cur);
                    }}
                    cur = cur.parentElement;
                }}
            }} catch (e) {{}}

            const measureRect = () => {{
                let rr = el.getBoundingClientRect();
                let x0 = 0, y0 = 0;
                let clipL = 0, clipT = 0, clipR = vw, clipB = vh;
                try {{
                    // 自外向内累加 iframe 偏移，同时计算每一层 iframe 的可见裁剪框（防止章节测试被父 iframe 边缘切掉）
                    let accX = 0, accY = 0;
                    for (const fe of frameChain) {{
                        const fr = fe.getBoundingClientRect();
                        const fLeft = accX + (fr.left || 0) - vvOffX;
                        const fTop = accY + (fr.top || 0) - vvOffY;
                        const fRight = fLeft + (fr.width || 0);
                        const fBottom = fTop + (fr.height || 0);
                        if (fr.width > 20 && fr.height > 20) {{
                            clipL = Math.max(clipL, fLeft);
                            clipT = Math.max(clipT, fTop);
                            clipR = Math.min(clipR, fRight);
                            clipB = Math.min(clipB, fBottom);
                        }}
                        accX += fr.left || 0;
                        accY += fr.top || 0;
                    }}
                    x0 = accX;
                    y0 = accY;
                }} catch (e) {{
                    x0 = ctx.offsetX || 0;
                    y0 = ctx.offsetY || 0;
                }}
                if (clipR <= clipL + 20) {{ clipL = 0; clipR = vw; }}
                if (clipB <= clipT + 20) {{ clipT = 0; clipB = vh; }}
                return {{ r: rr, ox: x0 - vvOffX, oy: y0 - vvOffY, clipL, clipT, clipR, clipB }};
            }};

            // 多层统一纵向滚动（优先内层滚动容器 -> 题目所在 iframe -> 外层 iframe -> 顶层 window）
            const scrollVerticalBy = (deltaY) => {{
                if (!deltaY || Math.abs(deltaY) < 2) return;
                let remaining = deltaY;
                for (const sc of scrollAncestors) {{
                    if (Math.abs(remaining) < 2) break;
                    const before = sc.scrollTop;
                    sc.scrollTop = before + remaining;
                    const moved = sc.scrollTop - before;
                    remaining -= moved;
                }}
                for (const w of winChain) {{
                    if (Math.abs(remaining) < 2) break;
                    try {{
                        const beforeY = w.scrollY || (w.document && w.document.documentElement ? w.document.documentElement.scrollTop : 0) || 0;
                        w.scrollBy({{ left: 0, top: remaining, behavior: 'instant' }});
                        const afterY = w.scrollY || (w.document && w.document.documentElement ? w.document.documentElement.scrollTop : 0) || 0;
                        remaining -= (afterY - beforeY);
                    }} catch (e) {{}}
                }}
            }};

            let m = measureRect();
            let r = m.r, ox = m.ox, oy = m.oy;
            const isTallQuestion = r.height > (Math.max(240, m.clipB - m.clipT) - 72);

            if (sliceOffsetY <= 1) {{
                // 第一段：将祖先 iframe 滚入视口；嵌套 iframe 或高题统一从顶部对齐（避免 block:'center' 把题干顶出 iframe 可见区！）
                for (const fe of frameChain) {{
                    try {{ fe.scrollIntoView({{ block: 'start', inline: 'start', behavior: 'instant' }}); }} catch (e) {{}}
                }}
                const alignStart = isTallQuestion || frameChain.length > 0;
                try {{
                    el.scrollIntoView({{ block: alignStart ? 'start' : 'center', inline: 'start', behavior: 'instant' }});
                }} catch (e) {{}}

                for (let settlePass = 0; settlePass < 2; settlePass++) {{
                    m = measureRect();
                    r = m.r; ox = m.ox; oy = m.oy;
                    const absTop = r.top + oy;
                    const absLeft = r.left + ox;
                    let dy = 0, dx = 0;
                    if (alignStart) {{
                        const desiredTop = Math.max(m.clipT + 12, 18);
                        if (absTop < m.clipT + 6 || absTop > m.clipB - 60 || Math.abs(absTop - desiredTop) > 16) {{
                            dy = absTop - desiredTop;
                        }}
                    }} else if (absTop < m.clipT + 10 || absTop + r.height > m.clipB - 12) {{
                        dy = absTop - Math.max(m.clipT + 20, 48);
                    }}
                    if (absLeft < 8) {{
                        dx = absLeft - 12;
                    }} else if (absLeft > 24 && absLeft + Math.min(r.width, vw * 0.85) > vw) {{
                        dx = absLeft - 12;
                    }} else if ((window.scrollX || 0) > 0 && absLeft + r.width > vw) {{
                        dx = Math.max(-(window.scrollX || 0), absLeft - 12);
                    }}
                    if (Math.abs(dy) < 3 && Math.abs(dx) < 3) break;
                    if (Math.abs(dy) >= 3) scrollVerticalBy(dy);
                    if (Math.abs(dx) >= 3) {{
                        let remX = dx;
                        for (const w of winChain) {{
                            if (Math.abs(remX) < 2) break;
                            try {{
                                const bx = w.scrollX || (w.document && w.document.documentElement ? w.document.documentElement.scrollLeft : 0) || 0;
                                w.scrollBy({{ left: remX, top: 0, behavior: 'instant' }});
                                const ax = w.scrollX || (w.document && w.document.documentElement ? w.document.documentElement.scrollLeft : 0) || 0;
                                remX -= (ax - bx);
                            }} catch (e) {{}}
                        }}
                    }}
                }}
                m = measureRect();
                r = m.r; ox = m.ox; oy = m.oy;
            }} else {{
                // 续接分段（第 2~5 段）：把题目内部 sliceOffsetY 精准滚到可见区域顶部附近
                const desiredElemTop = Math.max(m.clipT + 8, 12) - sliceOffsetY;
                const curElemTop = r.top + oy;
                const dy = curElemTop - desiredElemTop;
                scrollVerticalBy(dy);
                m = measureRect();
                r = m.r; ox = m.ox; oy = m.oy;
            }}

            // 3. 遮挡自检：先临时隐藏手机版/网页版顶部与底部的 position:fixed/sticky 悬浮操作栏（如「上一题 / 下一题」栏），
            //    哪怕该固定栏位于 el 内部也要临时隐藏（截完本题立即由 build_restore_question_visual_js 恢复！）
            let hiddenOccluders = 0;
            const hideFixedBar = (node) => {{
                if (!node || node === el || node === document.body || node === document.documentElement) return;
                if (node.getAttribute('data-neo-occluder-hidden') === '1') return;
                try {{
                    if (node.contains(el)) return;
                    if (node.querySelector && node.querySelector('.stem_answer, .answerBg, .TiMu, .questionLi, .mark_name, .Zy_ulTop, .Zy_ulBottom, iframe[id^="ueditor_"]')) {{
                        return;
                    }}
                    node.setAttribute('data-neo-occluder-hidden', '1');
                    node.style.setProperty('display', 'none', 'important');
                    hiddenOccluders++;
                }} catch (e) {{}}
            }};

            try {{
                const scanFixedBars = (targetDoc, targetWin) => {{
                    if (!targetDoc || !targetDoc.body) return;
                    const candidates = Array.from(targetDoc.querySelectorAll('div, footer, header, nav, section, ul'));
                    for (const node of candidates) {{
                        try {{
                            if (node === el || node.contains(el)) continue;
                            const st = targetWin.getComputedStyle(node);
                            if (!st || (st.position !== 'fixed' && st.position !== 'sticky')) continue;
                            if (st.display === 'none' || st.visibility === 'hidden') continue;
                            const nr = node.getBoundingClientRect();
                            if (nr.width < 40 || nr.height < 16 || nr.height > 150) continue;
                            const nearBottom = nr.bottom >= vh - 36 && nr.top >= vh * 0.65;
                            const nearTop = nr.top <= 24 && nr.bottom <= vh * 0.22;
                            const txt = (node.innerText || '').trim();
                            const isNavBar = /(上一题|下一题|答题卡|交卷|提交)/.test(txt);
                            if (nearBottom || (nearTop && isNavBar)) {{
                                hideFixedBar(node);
                            }}
                        }} catch (e) {{}}
                    }}
                }};
                scanFixedBars(document, window);
                if (ctx.doc && ctx.doc !== document) scanFixedBars(ctx.doc, ctx.win);
            }} catch (e) {{}}

            try {{
                const x1 = Math.max(4, Math.min(vw - 4, r.left + ox));
                const x2 = Math.max(x1 + 10, Math.min(vw - 4, r.left + ox + r.width));
                const y1 = Math.max(4, Math.min(vh - 4, Math.max(m.clipT, r.top + oy + sliceOffsetY)));
                const y2 = Math.max(y1 + 10, Math.min(vh - 4, Math.min(m.clipB, r.top + oy + r.height)));
                const xs = [
                    Math.min(vw - 4, x1 + 16),
                    Math.min(vw - 4, x1 + 90),
                    (x1 + x2) / 2,
                    Math.max(4, x2 - 16)
                ];
                const ys = [
                    Math.min(vh - 4, y1 + 18),
                    (y1 + y2) / 2,
                    Math.max(4, y2 - 18)
                ];

                const checkDocOcclusion = (targetDoc, targetWin, offX, offY) => {{
                    if (!targetDoc || typeof targetDoc.elementsFromPoint !== 'function') return;
                    for (const vxPt of xs) {{
                        for (const vyPt of ys) {{
                            const px = vxPt - offX;
                            const py = vyPt - offY;
                            if (px < 0 || py < 0) continue;
                            let hits = [];
                            try {{ hits = targetDoc.elementsFromPoint(px, py) || []; }} catch (e) {{ continue; }}
                            for (const h of hits) {{
                                if (!h || h === el || h === targetDoc.body || h === targetDoc.documentElement) continue;
                                try {{
                                    if (h.contains(el)) continue;
                                }} catch (e) {{}}
                                let cur = h;
                                let occluder = null;
                                for (let step = 0; step < 12 && cur && cur !== targetDoc.body && cur !== targetDoc.documentElement; step++) {{
                                    try {{
                                        if (cur === el || cur.contains(el)) {{ occluder = null; break; }}
                                        const st = targetWin.getComputedStyle(cur);
                                        if (st && (st.position === 'fixed' || st.position === 'sticky')) {{
                                            occluder = cur;
                                            break;
                                        }}
                                    }} catch (e) {{ break; }}
                                    cur = cur.parentElement;
                                }}
                                if (occluder) {{
                                    hideFixedBar(occluder);
                                }}
                            }}
                        }}
                    }}
                }};

                checkDocOcclusion(document, window, 0, 0);
                if (ctx.doc && ctx.doc !== document) {{
                    checkDocOcclusion(ctx.doc, ctx.win, ox, oy);
                }}
                if (hiddenOccluders > 0) {{
                    m = measureRect();
                    r = m.r; ox = m.ox; oy = m.oy;
                }}
            }} catch (e) {{}}

            // 4. 检测 el 自身或内部是否存在固定高度的纵向滚动容器（学习通手机版单题页常使用 height:100vh + overflow-y:auto，
            //    导致 el.getBoundingClientRect().height 恒等于视口高度，D 选项滚出底部却不触发长图拼接！）
            let innerScroller = null;
            try {{
                const dWin = ctx.win || window;
                const scCandidates = [el, ...Array.from(el.querySelectorAll('div, section, main, form'))];
                let bestArea = 0;
                for (const sc of scCandidates) {{
                    if (!sc || sc.closest('.edui-editor')) continue;
                    const st = dWin.getComputedStyle(sc);
                    if (!st || (st.overflowY !== 'auto' && st.overflowY !== 'scroll')) continue;
                    if (sc.scrollHeight > sc.clientHeight + 16 && sc.clientHeight >= 160 && sc.clientWidth >= 180) {{
                        const area = sc.clientWidth * sc.clientHeight;
                        if (area > bestArea) {{
                            bestArea = area;
                            innerScroller = sc;
                        }}
                    }}
                }}
            }} catch (e) {{}}

            const pad = 10;
            if (innerScroller) {{
                if (!innerScroller.hasAttribute('data-neo-inner-scroll-saved')) {{
                    innerScroller.setAttribute('data-neo-inner-scroll-saved', String(innerScroller.scrollTop || 0));
                }}
                innerScroller.scrollTop = sliceOffsetY <= 1 ? 0 : sliceOffsetY;
                m = measureRect();
                r = m.r; ox = m.ox; oy = m.oy;
                const scR = innerScroller.getBoundingClientRect();
                const scTop = scR.top + oy;
                const scBottom = Math.min(m.clipB, Math.min(vh, scTop + scR.height));
                const actualScroll = innerScroller.scrollTop || 0;
                const totalH = innerScroller.scrollHeight || scR.height;
                const vx = Math.max(m.clipL, Math.max(0, Math.min(r.left, scR.left) + ox - pad));
                const rawRight = Math.min(m.clipR, Math.min(vw, Math.max(r.right, scR.right) + ox + pad));
                const cw = Math.max(80, rawRight - vx);

                let vy, rawBottom;
                if (sliceOffsetY <= 1) {{
                    vy = Math.max(m.clipT, Math.max(0, Math.min(r.top + oy, scTop) - pad));
                    rawBottom = scBottom;
                }} else {{
                    const skipTop = Math.max(0, sliceOffsetY - actualScroll);
                    vy = Math.max(m.clipT, Math.max(0, scTop + skipTop));
                    rawBottom = scBottom;
                }}
                const ch = Math.max(0, rawBottom - vy);
                const visibleScH = Math.max(0, rawBottom - scTop);
                const coveredEnd = Math.min(totalH, actualScroll + visibleScH);
                const needMore = (coveredEnd < totalH - 14) && (ch >= 24) && ((actualScroll + innerScroller.clientHeight) < totalH - 8);
                return JSON.stringify({{
                    x: vx,
                    y: vy,
                    width: cw,
                    height: ch,
                    dpr: window.devicePixelRatio || 1,
                    vw: vw,
                    vh: vh,
                    elemHeight: totalH,
                    coveredStart: actualScroll,
                    coveredEnd: coveredEnd,
                    needMore: needMore,
                    hiddenOccluders: hiddenOccluders,
                    innerScrolled: true
                }});
            }}

            // 计算 el 内所有可见子元素的实际最大底边（防止子选项溢出 el 的固定 CSS 高度）
            let effHeight = r.height;
            try {{
                let maxBot = r.bottom;
                for (const chEl of Array.from(el.querySelectorAll('div, li, p, ul, section, table'))) {{
                    if (chEl.getAttribute('data-neo-occluder-hidden') === '1') continue;
                    const cr = chEl.getBoundingClientRect();
                    if (cr.width > 12 && cr.height > 8 && cr.bottom > maxBot) {{
                        maxBot = cr.bottom;
                    }}
                }}
                if (maxBot > r.bottom + 8) {{
                    effHeight = maxBot - r.top;
                }}
            }} catch (e) {{}}

            const elemTop = r.top + oy;
            const elemBottom = elemTop + effHeight;
            const vx = Math.max(m.clipL, Math.max(0, r.left + ox - pad));
            const rawRight = Math.min(m.clipR, Math.min(vw, r.left + ox + r.width + pad));
            const cw = Math.max(80, rawRight - vx);

            let vy, rawBottom;
            if (sliceOffsetY <= 1) {{
                vy = Math.max(m.clipT, Math.max(0, elemTop - pad));
                rawBottom = Math.min(m.clipB, Math.min(vh, elemBottom + pad));
            }} else {{
                // 严格从上一段截完的 elemTop + sliceOffsetY 处续接，零重复、零缺行
                vy = Math.max(m.clipT, Math.max(0, elemTop + sliceOffsetY));
                rawBottom = Math.min(m.clipB, Math.min(vh, elemBottom + pad));
            }}
            const ch = Math.max(0, rawBottom - vy);
            const coveredStart = Math.max(0, vy - elemTop);
            const coveredEnd = Math.min(effHeight, rawBottom - elemTop);
            const needMore = (coveredEnd < effHeight - 14) && (ch >= 24);

            return JSON.stringify({{
                x: vx,
                y: vy,
                width: cw,
                height: ch,
                dpr: window.devicePixelRatio || 1,
                vw: vw,
                vh: vh,
                elemHeight: effHeight,
                coveredStart: coveredStart,
                coveredEnd: coveredEnd,
                needMore: needMore,
                hiddenOccluders: hiddenOccluders
            }});
        }} catch (e) {{
            return "";
        }}
    }})();
    """


def build_fill_single_answer_js(q_id: str, opts_list: list[str], card_index: int | None = None) -> str:
    card_arg = str(int(card_index)) if card_index is not None else "null"
    return f"""
    (function() {{
        try {{
            {FIND_QUESTION_CONTEXT_JS}
            const qId = {json.dumps(str(q_id), ensure_ascii=False)};
            const opts = {json.dumps([str(o) for o in opts_list], ensure_ascii=False)};
            const escapeHtml = s => s
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;');

            let ctx = findQuestionContext(window, {card_arg});
            if (!ctx) return `第 ${{qId}} 题: 未找到题目容器`;

            let idx = parseInt(qId, 10) - 1;
            if (isNaN(idx) || idx < 0 || idx >= ctx.nodes.length) {{
                return `第 ${{qId}} 题: 题号超出范围`;
            }}
            let qEl = ctx.nodes[idx];
            qEl.scrollIntoView({{ block: 'center', behavior: 'instant' }});

            const isVis = (node) => {{
                if (!node) return false;
                try {{
                    const st = ctx.win.getComputedStyle(node);
                    if (!st || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return false;
                    const nr = node.getBoundingClientRect();
                    return nr.width > 4 && nr.height > 4;
                }} catch (e) {{
                    return false;
                }}
            }};

            const stripHtmlText = s => String(s || '').replace(/<[^>]+>/g, '').replace(/&nbsp;/gi, ' ').trim();

            const setNativeFieldValue = (field, val) => {{
                if (!field) return false;
                try {{
                    const strVal = String(val);
                    const proto = field.tagName === 'TEXTAREA'
                        ? ctx.win.HTMLTextAreaElement.prototype
                        : ctx.win.HTMLInputElement.prototype;
                    const desc = proto ? Object.getOwnPropertyDescriptor(proto, 'value') : null;
                    if (desc && typeof desc.set === 'function') {{
                        desc.set.call(field, strVal);
                    }} else {{
                        field.value = strVal;
                    }}
                    field.dispatchEvent(new Event('focus', {{ bubbles: true }}));
                    field.dispatchEvent(new Event('input', {{ bubbles: true }}));
                    field.dispatchEvent(new Event('keyup', {{ bubbles: true }}));
                    field.dispatchEvent(new Event('change', {{ bubbles: true }}));
                    field.dispatchEvent(new Event('blur', {{ bubbles: true }}));
                    try {{
                        const jq = ctx.win.jQuery || ctx.win.$;
                        if (typeof jq === 'function') {{
                            jq(field).trigger('input').trigger('change').trigger('blur');
                        }}
                    }} catch (e) {{}}
                    return stripHtmlText(field.value).length > 0;
                }} catch (e) {{
                    return false;
                }}
            }};

            const isRealQuestionAnswerField = f => {{
                if (!f) return false;
                const id = String(f.id || '').trim();
                const nm = String(f.name || '').trim();
                if (id === 'ueditor_textarea_editorValue' || nm === 'editorValue') return false;
                if (
                    /^(answerid|answertype|answerwq|answercount|answerstatus|answer_id|answerseq)/i.test(id)
                    || /^(answerid|answertype|answerwq|answercount|answerstatus|answer_id|answerseq)/i.test(nm)
                ) {{
                    return false;
                }}
                return /^answer\\d+/i.test(nm) || /^answer\\d+/i.test(id) || /^my-content\\d+/i.test(id);
            }};
            const answerFieldSel = 'textarea[id^="answer"], textarea[name^="answer"], textarea[id^="my-content"], input[id^="answer"]:not([type="radio"]):not([type="checkbox"]), input[name^="answer"]:not([type="radio"]):not([type="checkbox"])';
            let realAnswerFields = Array.from(qEl.querySelectorAll(answerFieldSel))
                .filter(isRealQuestionAnswerField);
            if (realAnswerFields.length === 0 && ctx.nodes.length === 1) {{
                const formRoot = ctx.doc.querySelector('#submitTest') || ctx.doc;
                realAnswerFields = Array.from(formRoot.querySelectorAll(answerFieldSel))
                    .filter(isRealQuestionAnswerField);
            }}

            const syncRealAnswerField = (field, textVal, preferHtml) => {{
                if (!field) return false;
                const isInput = field.tagName === 'INPUT';
                const htmlVal = String(textVal).split('\\n').map(l => `<p>${{escapeHtml(l)}}</p>`).join('');
                const payload = (!isInput && preferHtml) ? htmlVal : String(textVal);
                return setNativeFieldValue(field, payload);
            }};

            const fillOneUEditor = (ueFrame, textVal, frameIdx, forcedRealField) => {{
                const plainText = String(textVal);
                const htmlContent = plainText.split('\\n').map(l => `<p>${{escapeHtml(l)}}</p>`).join('');
                let ed = null;

                // 1. 优先通过 UE.instants 精确匹配对应 iframe 的真实编辑器实例（学习通父容器常无 id）
                try {{
                    if (ctx.win.UE && ctx.win.UE.instants) {{
                        const instList = Object.values(ctx.win.UE.instants);
                        ed = instList.find(inst => inst && (
                            inst.iframe === ueFrame
                            || (inst.iframe && ueFrame.id && inst.iframe.id === ueFrame.id)
                            || (inst.container && inst.container.contains(ueFrame))
                        )) || null;
                    }}
                }} catch (e) {{}}

                // 2. 同时定位 UEditor 内部 textarea 与学习通真实提交表单字段（绝不停留在 ueditor_textarea_editorValue！）
                const scopeEl = ueFrame.closest('li, .Zy_ulTk, .sub_answer, .answer_wrap, .blankItem, .fill_answer, .stem_answer') || qEl;
                let ueTA = (ed && ed.textarea) ? ed.textarea : null;
                let realTA = forcedRealField || null;
                if (!realTA) {{
                    const scopedReal = Array.from(scopeEl.querySelectorAll(answerFieldSel))
                        .filter(f => f.id !== 'ueditor_textarea_editorValue' && f.name !== 'editorValue');
                    if (scopedReal.length === 1) {{
                        realTA = scopedReal[0];
                    }} else if (scopedReal.length > frameIdx) {{
                        realTA = scopedReal[frameIdx];
                    }} else if (realAnswerFields.length === 1) {{
                        realTA = realAnswerFields[0];
                    }} else if (realAnswerFields.length > frameIdx) {{
                        realTA = realAnswerFields[frameIdx];
                    }}
                }}
                if (!ueTA) {{
                    const taCandidates = Array.from(scopeEl.querySelectorAll('textarea'));
                    if (taCandidates.length === 1) ueTA = taCandidates[0];
                    else if (taCandidates.length > frameIdx) ueTA = taCandidates[frameIdx];
                    else if (taCandidates.length > 0) ueTA = taCandidates[0];
                }}

                // 3. 若上面未匹配到实例，再尝试通过真实字段 id 或外层容器 id 获取 UE 实例
                if (!ed) {{
                    try {{
                        const editorWrap = ueFrame.closest('.edui-editor');
                        const parentId = editorWrap && editorWrap.parentElement ? editorWrap.parentElement.id : '';
                        const lookupIds = [
                            realTA ? realTA.id : '',
                            ueTA ? ueTA.id : '',
                            parentId
                        ].filter(Boolean);
                        for (const lid of lookupIds) {{
                            if (ctx.win.UE && ctx.win.UE.getEditor) {{
                                const cand = ctx.win.UE.getEditor(lid);
                                if (cand) {{ ed = cand; break; }}
                            }}
                        }}
                    }} catch (e) {{}}
                }}

                // 若在整卷预览中 realTA 尚未匹配到，根据 answerEditor<qid> 推导对应的隐藏提交域 answer<qid>（可能位于 #submitTest 顶层）
                if ((!realTA || realTA === ueTA) && ueTA) {{
                    try {{
                        const srcKey = String(ueTA.id || ueTA.name || '').trim();
                        if (/^answerEditor\\d+/i.test(srcKey)) {{
                            const derived = srcKey.replace(/^answerEditor/i, 'answer');
                            const candReal = ctx.doc.getElementById(derived)
                                || ctx.doc.querySelector(`[name="${{derived}}"]`);
                            if (candReal && candReal !== ueTA) {{
                                realTA = candReal;
                            }}
                        }}
                    }} catch (e) {{}}
                }}

                // 4. 完整模拟人工「聚焦 -> 写入 -> 同步 -> 输入事件 -> 真实失焦」触发学习通整卷预览的 AJAX 自动保存！
                const ueWin = ueFrame.contentWindow || ctx.win;
                const ueDoc = ueFrame.contentDocument || (ed && ed.document) || null;
                const ueBody = (ueDoc && ueDoc.body) || (ed && ed.body) || null;
                const dispatchInWin = (target, evName, kind) => {{
                    if (!target) return;
                    try {{
                        const W = (target.ownerDocument && target.ownerDocument.defaultView) || ueWin || ctx.win;
                        let ev = null;
                        if (kind === 'focus' && typeof W.FocusEvent === 'function') {{
                            ev = new W.FocusEvent(evName, {{ bubbles: evName === 'focusin' || evName === 'focusout', cancelable: false }});
                        }} else if (kind === 'key' && typeof W.KeyboardEvent === 'function') {{
                            ev = new W.KeyboardEvent(evName, {{ bubbles: true, cancelable: true, key: ' ' }});
                        }} else {{
                            ev = new W.Event(evName, {{ bubbles: evName !== 'blur' && evName !== 'focus', cancelable: true }});
                        }}
                        target.dispatchEvent(ev);
                    }} catch (e) {{
                        try {{ target.dispatchEvent(new Event(evName, {{ bubbles: true }})); }} catch (e2) {{}}
                    }}
                }};

                // 4a. 先让编辑器真实获得焦点（学习通 preview.js 常在 focus 时记录初始态，未 focus 直接 blur 会跳过保存）
                try {{
                    if (ed && typeof ed.focus === 'function') ed.focus(true);
                }} catch (e) {{}}
                try {{ if (ueWin && typeof ueWin.focus === 'function') ueWin.focus(); }} catch (e) {{}}
                try {{ if (ueBody && typeof ueBody.focus === 'function') ueBody.focus(); }} catch (e) {{}}
                dispatchInWin(ueBody, 'focus', 'focus');
                dispatchInWin(ueBody, 'focusin', 'focus');
                try {{ if (ed && typeof ed.fireEvent === 'function') ed.fireEvent('focus'); }} catch (e) {{}}

                // 4b. 写入 UEditor 内容并强制 sync() 同步
                let ueSetOk = false;
                if (ed) {{
                    try {{
                        if (typeof ed.setContent === 'function') {{
                            ed.setContent(htmlContent);
                            ueSetOk = true;
                        }}
                        if (typeof ed.getContent === 'function' && !stripHtmlText(ed.getContent())) {{
                            if (typeof ed.execCommand === 'function') {{
                                try {{ ed.execCommand('insertHtml', htmlContent); }} catch (e2) {{}}
                            }}
                        }}
                        if (typeof ed.sync === 'function') {{
                            ed.sync();
                        }}
                        if (!ueTA && ed.textarea) {{
                            ueTA = ed.textarea;
                        }}
                    }} catch (e) {{}}
                }}

                // 5. 若 iframe 视觉体仍为空或未包含目标文本，直接写入 iframe body，并在其自身 window 上下文派发输入事件
                if (ueBody) {{
                    try {{
                        if (!ueSetOk || !stripHtmlText(ueBody.innerText || ueBody.innerHTML)) {{
                            ueBody.innerHTML = htmlContent;
                        }}
                        dispatchInWin(ueBody, 'input', 'event');
                        dispatchInWin(ueBody, 'keyup', 'key');
                        dispatchInWin(ueBody, 'change', 'event');
                    }} catch (e) {{}}
                }}
                if (ed && typeof ed.fireEvent === 'function') {{
                    try {{
                        ed.fireEvent('contentchange');
                        ed.fireEvent('contentChange');
                        ed.fireEvent('selectionchange');
                        ed.fireEvent('keyup');
                    }} catch (e) {{}}
                }}

                // 6. 强制同步 UEditor 自身 textarea（过滤 <p><br></p> 空壳）与真实 answer* 表单字段
                let ueTaSynced = false;
                if (ueTA) {{
                    try {{
                        if (!stripHtmlText(ueTA.value)) {{
                            setNativeFieldValue(ueTA, htmlContent);
                        }} else {{
                            ueTA.dispatchEvent(new Event('input', {{ bubbles: true }}));
                            ueTA.dispatchEvent(new Event('change', {{ bubbles: true }}));
                            try {{
                                const jq = ctx.win.jQuery || ctx.win.$;
                                if (typeof jq === 'function') {{
                                    jq(ueTA).trigger('input').trigger('change');
                                }}
                            }} catch (e2) {{}}
                        }}
                        ueTaSynced = stripHtmlText(ueTA.value).length > 0;
                    }} catch (e) {{}}
                }}

                let realSynced = false;
                if (realTA && realTA !== ueTA) {{
                    // 手机版/新版考试的真实表单字段（如 my-content123456-1 / answer1234561）必须显式同步，否则翻页或交卷会丢答案
                    realSynced = syncRealAnswerField(realTA, plainText, realTA.tagName === 'TEXTAREA');
                }}
                // 若同一填空容器下还挂有其它独立的 answer* 隐藏提交域，一并同步
                try {{
                    const extraAns = Array.from(scopeEl.querySelectorAll(answerFieldSel))
                        .filter(f => f !== ueTA && f !== realTA && f.id !== 'ueditor_textarea_editorValue' && f.name !== 'editorValue');
                    if (extraAns.length === 1) {{
                        syncRealAnswerField(extraAns[0], plainText, extraAns[0].tagName === 'TEXTAREA');
                    }}
                }} catch (e) {{}}

                // 7. 将焦点真实移出 iframe 并触发完整 blur/focusout 链（触发学习通整卷预览的 AJAX 保存回调！）
                try {{ if (ed && typeof ed.sync === 'function') ed.sync(); }} catch (e) {{}}
                try {{ if (ed && typeof ed.blur === 'function') ed.blur(); }} catch (e) {{}}
                try {{ if (ueBody && typeof ueBody.blur === 'function') ueBody.blur(); }} catch (e) {{}}
                try {{ if (ueWin && typeof ueWin.blur === 'function') ueWin.blur(); }} catch (e) {{}}
                try {{
                    // 将焦点切到题目容器外层，强制浏览器产生真实的跨 iframe 失焦切换
                    if (qEl && typeof qEl.focus === 'function') {{
                        if (!qEl.hasAttribute('tabindex')) qEl.setAttribute('tabindex', '-1');
                        qEl.focus({{ preventScroll: true }});
                    }}
                }} catch (e) {{}}
                dispatchInWin(ueBody, 'focusout', 'focus');
                dispatchInWin(ueBody, 'blur', 'focus');
                dispatchInWin(ueFrame, 'blur', 'focus');
                try {{ if (ed && typeof ed.fireEvent === 'function') ed.fireEvent('blur'); }} catch (e) {{}}
                try {{
                    const jq = ctx.win.jQuery || ctx.win.$;
                    if (typeof jq === 'function') {{
                        if (ueBody) jq(ueBody).trigger('input').trigger('keyup').trigger('blur');
                        if (ueWin) jq(ueWin).trigger('blur');
                        if (ueTA) jq(ueTA).trigger('blur');
                    }}
                }} catch (e) {{}}
                // 若题目内部自带单题「保存 / 保存答案」按钮，顺带点击以确保落库
                try {{
                    const saveBtn = Array.from(qEl.querySelectorAll('a, button, span[onclick], input[type="button"]')).find(b => {{
                        if (!isVis(b)) return false;
                        const bt = (b.innerText || b.textContent || b.value || '').trim().replace(/\\s+/g, '');
                        return bt === '保存' || bt === '保存答案' || bt === '暂存';
                    }});
                    if (saveBtn) saveBtn.click();
                }} catch (e) {{}}

                const finalTA = (realTA && realSynced) ? realTA : (ueTA || realTA);
                const synced = realSynced || ueTaSynced || ueSetOk;
                const taLabel = (realTA && realTA !== ueTA)
                    ? `${{realTA.id || realTA.name}}+${{(ueTA && (ueTA.id || ueTA.name)) || 'UE'}}(UE=${{ed ? 1 : 0}})`
                    : (finalTA ? `${{finalTA.id || finalTA.name || ''}}(UE=${{ed ? 1 : 0}})` : `UE=${{ed ? 1 : 0}}`);
                return {{
                    synced: synced,
                    taId: taLabel,
                    taLen: finalTA ? stripHtmlText(finalTA.value).length : plainText.length,
                    ueMatched: !!ed
                }};
            }};

            // 收集所有可见输入控件（过滤隐藏的共享 UEditor 弹窗，防止其抢占真实可见填空框！）
            let allUeFrames = Array.from(qEl.querySelectorAll("iframe[id^='ueditor_'], .edui-editor iframe"))
                .filter(f => f.contentDocument && f.contentDocument.body);
            let visUeFrames = allUeFrames.filter(f => isVis(f) || isVis(f.closest('.edui-editor')));

            let visTextInputs = Array.from(qEl.querySelectorAll("input[type='text'], input:not([type])")).filter(inp => {{
                if (inp.disabled || inp.readOnly) return false;
                return isVis(inp);
            }});
            let visTextareas = Array.from(qEl.querySelectorAll("textarea")).filter(ta => {{
                if (ta.closest('.edui-editor') || ta.id === 'ueditor_textarea_editorValue' || ta.name === 'editorValue') return false;
                return isVis(ta);
            }});
            let visContentEditables = Array.from(qEl.querySelectorAll("[contenteditable='true'], [contenteditable='']")).filter(ce => {{
                if (ce.closest('.edui-editor')) return false;
                return isVis(ce);
            }});

            // 1. 优先：可见单行 input[type="text"] 填空题（移动端/章节测验常见）
            if (visTextInputs.length > 0) {{
                let filled = 0;
                visTextInputs.forEach((inp, i) => {{
                    const val = visTextInputs.length === 1 ? opts.join(' ') : (i < opts.length ? opts[i] : '');
                    if (!val) return;
                    setNativeFieldValue(inp, val);
                    if (realAnswerFields[i] && realAnswerFields[i] !== inp) {{
                        syncRealAnswerField(realAnswerFields[i], val, false);
                    }}
                    filled++;
                }});
                return `第 ${{qId}} 题: 已填入 ${{filled}} 个填空框答案`;
            }}

            // 2. 可见纯文本 textarea（不在 .edui-editor 内，且排除 ueditor_textarea_editorValue）
            if (visTextareas.length > 0) {{
                let filled = 0;
                visTextareas.forEach((ta, i) => {{
                    const val = visTextareas.length === 1 ? opts.join('\\n') : (i < opts.length ? opts[i] : '');
                    if (!val) return;
                    setNativeFieldValue(ta, val);
                    if (realAnswerFields[i] && realAnswerFields[i] !== ta) {{
                        syncRealAnswerField(realAnswerFields[i], val, false);
                    }}
                    filled++;
                }});
                return `第 ${{qId}} 题: 已填入 ${{filled}} 个文本框答案`;
            }}

            // 3. 可见 contenteditable 填空/作答区（学习通手机端部分填空题使用可编辑 div）
            if (visContentEditables.length > 0) {{
                let filled = 0;
                visContentEditables.forEach((ce, i) => {{
                    const val = visContentEditables.length === 1 ? opts.join('\\n') : (i < opts.length ? opts[i] : '');
                    if (!val) return;
                    ce.focus();
                    ce.innerText = val;
                    ce.dispatchEvent(new Event('input', {{ bubbles: true }}));
                    ce.dispatchEvent(new Event('keyup', {{ bubbles: true }}));
                    ce.dispatchEvent(new Event('change', {{ bubbles: true }}));
                    ce.dispatchEvent(new Event('blur', {{ bubbles: true }}));
                    if (realAnswerFields[i]) {{
                        syncRealAnswerField(realAnswerFields[i], val, realAnswerFields[i].tagName === 'TEXTAREA');
                    }}
                    filled++;
                }});
                return `第 ${{qId}} 题: 已填入 ${{filled}} 个可编辑区答案`;
            }}

            // 4. 可见富文本 UEditor（支持单空主观题、单空/多空填空题，并强制同步所有真实 answer* 表单字段）
            if (visUeFrames.length > 0) {{
                if (visUeFrames.length === 1 && realAnswerFields.length <= 1) {{
                    const r = fillOneUEditor(visUeFrames[0], opts.join('\\n'), 0, realAnswerFields[0] || null);
                    if (!r.synced) {{
                        return `第 ${{qId}} 题: [同步失败] 富文本答案未写入提交表单（UE=${{r.ueMatched}}, ta=${{r.taId || '无'}}）`;
                    }}
                    return `第 ${{qId}} 题: 已写入富文本答案并同步至表单（${{r.taId || 'UE'}}，${{r.taLen}} 字符）`;
                }}
                let filled = 0;
                let failed = 0;
                visUeFrames.forEach((f, i) => {{
                    const val = i < opts.length ? opts[i] : (visUeFrames.length === 1 ? opts.join('\\n') : '');
                    if (!val) return;
                    const r = fillOneUEditor(f, val, i, realAnswerFields[i] || null);
                    if (r.synced) filled++;
                    else failed++;
                }});
                // 若存在多个真实 answer* 隐藏域但只渲染了部分 UEditor（如手机端共享编辑器），补齐剩余空位
                if (realAnswerFields.length > visUeFrames.length) {{
                    for (let k = visUeFrames.length; k < realAnswerFields.length && k < opts.length; k++) {{
                        if (syncRealAnswerField(realAnswerFields[k], opts[k], realAnswerFields[k].tagName === 'TEXTAREA')) {{
                            filled++;
                        }}
                    }}
                }}
                if (failed > 0 && filled === 0) {{
                    return `第 ${{qId}} 题: [同步失败] 富文本填空有 ${{failed}} 空未写入提交表单`;
                }}
                return `第 ${{qId}} 题: 已写入 ${{filled}} 个富文本填空并同步至表单（ans=${{realAnswerFields.length}}）`;
            }}

            // 5. 客观选择题 / 判断题（全面重写：精准定位交互宿主 + 状态快照防二次点击反选 + 手机/PC 表单强同步校验）
            const findChoiceCandidates = () => {{
                const isValidChoiceNode = c => {{
                    if (!c || !isVis(c)) return false;
                    if (c.closest('.edui-editor')) return false;
                    if (c.querySelector('textarea, iframe[id^="ueditor_"]')) return false;
                    return true;
                }};
                const dedupeOptionNodes = nodes => {{
                    const uniq = nodes.filter((el, i, arr) => arr.indexOf(el) === i);
                    // 仅剔除“包裹了多个其他候选选项”的外层列表容器，保留单条选项的完整交互卡片（避免误删带 onclick 的父容器）
                    return uniq.filter(el => {{
                        const containedOthers = uniq.filter(o => o !== el && el.contains(o));
                        return containedOthers.length === 0 || (containedOthers.length === 1 && !!(
                            el.hasAttribute('onclick')
                            || el.classList.contains('answerBg')
                            || el.tagName === 'LI'
                            || el.tagName === 'LABEL'
                            || el.hasAttribute('data-option')
                            || el.hasAttribute('data')
                        ));
                    }}).filter((el, _, arr) => !arr.some(o => o !== el && o.contains(el)));
                }};

                const selList = [
                    ".answerBg",
                    "[onclick*='addChoice'], [onclick*='addMultipleChoice'], [onclick*='Choice'], [onclick*='selectOption'], [onclick*='choose']",
                    ".Zy_ulTop > li",
                    ".Zy_ulBottom > li",
                    ".stem_answer .clearfix",
                    ".stem_answer > div, .stem_answer > li",
                    ".answerItem, .optionItem, .choiceItem",
                    "[data-option]"
                ];
                for (const sel of selList) {{
                    try {{
                        const found = Array.from(qEl.querySelectorAll(sel)).filter(isValidChoiceNode);
                        const cleaned = dedupeOptionNodes(found);
                        if (cleaned.length >= 2) return cleaned;
                    }} catch (e) {{}}
                }}
                // 基于 radio/checkbox 向上找选项卡片
                try {{
                    const inputs = Array.from(qEl.querySelectorAll("input[type='radio'], input[type='checkbox']"))
                        .filter(inp => !inp.closest('.edui-editor'));
                    if (inputs.length >= 2) {{
                        const wrapped = inputs.map(inp => inp.closest("li, label, .answerBg, .clearfix, div") || inp)
                            .filter(isValidChoiceNode);
                        const cleaned = dedupeOptionNodes(wrapped);
                        if (cleaned.length >= 2) return cleaned;
                    }}
                }} catch (e) {{}}
                // 手机版万能兜底：查找包含 >= 2 个以 A/B/C/D 或 对/错 开头的同级可见选项卡片
                try {{
                    const optStartRe = /^\\s*([A-H](?:[\\s\\.、\\n]|$)|(对|错|正确|错误)(?:[\\s\\.、\\n]|$))/i;
                    const parents = [qEl, ...Array.from(qEl.querySelectorAll('ul, ol, div, section'))];
                    for (const p of parents) {{
                        if (!p || p.closest('.edui-editor')) continue;
                        const kids = Array.from(p.children).filter(c => {{
                            if (!isValidChoiceNode(c)) return false;
                            const t = (c.innerText || '').trim();
                            return t.length >= 1 && t.length <= 400 && optStartRe.test(t);
                        }});
                        if (kids.length >= 2 && kids.length <= 8) {{
                            return kids;
                        }}
                    }}
                }} catch (e) {{}}
                return [];
            }};

            const candidates = findChoiceCandidates();

            // 仅在不存在客观选项（单选/多选/判断）时，才允许走隐藏 answer* 表单域 / 隐藏共享 UEditor 兜底！
            if (candidates.length === 0 && (realAnswerFields.length > 0 || allUeFrames.length > 0)) {{
                let filled = 0;
                const syncedNames = [];
                if (realAnswerFields.length > 0) {{
                    realAnswerFields.forEach((f, i) => {{
                        const val = realAnswerFields.length === 1 ? opts.join('\\n') : (i < opts.length ? opts[i] : '');
                        if (!val) return;
                        if (syncRealAnswerField(f, val, f.tagName === 'TEXTAREA')) {{
                            filled++;
                            syncedNames.push(f.id || f.name || 'ans');
                        }}
                    }});
                }}
                if (allUeFrames.length > 0) {{
                    allUeFrames.forEach((f, i) => {{
                        const val = allUeFrames.length === 1 ? opts.join('\\n') : (i < opts.length ? opts[i] : '');
                        if (!val) return;
                        const r = fillOneUEditor(f, val, i, realAnswerFields[i] || null);
                        if (r.synced && filled === 0) {{
                            filled++;
                            syncedNames.push(r.taId || 'UE');
                        }}
                    }});
                }}
                if (filled > 0) {{
                    return `第 ${{qId}} 题: 已同步 ${{filled}} 个作答字段（${{syncedNames.slice(0, 3).join(',')}}）`;
                }}
            }}

            const resolveClickHost = cand => {{
                if (!cand) return cand;
                if (
                    cand.hasAttribute('onclick')
                    || cand.classList.contains('answerBg')
                    || cand.tagName === 'LI'
                    || cand.tagName === 'LABEL'
                ) return cand;
                const up = cand.closest("[onclick], .answerBg, li, label");
                if (up && qEl.contains(up)) {{
                    const otherCount = candidates.filter(o => o !== cand && up.contains(o)).length;
                    if (otherCount === 0) return up;
                }}
                return cand;
            }};

            const SELECTED_CLASS_RE = /(?:^|\\s)(cur|active|selected|checked|on|choose|chosen|select|check_answer|check_answer_dx|check_answer_blue|option_active|selected_bg|active_bg|choice_active|is_selected|is-selected|cur_li|answer_active|on_choose|bg_blue)(?:\\s|$)/i;
            const hasSelectedClass = el => !!(el && typeof el.className === 'string' && SELECTED_CLASS_RE.test(el.className));

            const isAlreadySelected = cand => {{
                const host = resolveClickHost(cand);
                const inp = host.querySelector("input[type='radio'], input[type='checkbox']");
                if (inp && inp.checked) return true;
                if (hasSelectedClass(cand) || hasSelectedClass(host)) return true;
                if (
                    cand.getAttribute('aria-checked') === 'true'
                    || host.getAttribute('aria-checked') === 'true'
                    || cand.getAttribute('data-selected') === 'true'
                    || host.getAttribute('data-selected') === 'true'
                ) return true;
                const innerChecked = host.querySelector(
                    '.cur, .active, .selected, .checked, .choose, .chosen, .check_answer, .check_answer_dx, .check_answer_blue, .option_active, .selected_bg, .active_bg, .choice_active, .num_option.check_answer, .num_option_dx.check_answer_dx'
                );
                return !!innerChecked;
            }};

            const getCandBadge = cand => {{
                const host = resolveClickHost(cand);
                return host.querySelector(".num_option, .num_option_dx, [data-option], .option_letter, .choice_letter");
            }};

            // 屏幕上实际显示的选项字母（用于与 AI 答案匹配；乱序考试时绝不能优先读隐藏的 data 属性！）
            const getCandVisibleLabel = cand => {{
                const host = resolveClickHost(cand);
                const badge = getCandBadge(cand);
                if (badge) {{
                    const vis = (badge.innerText || badge.textContent || '').trim().toUpperCase();
                    if (/^[A-H]$/.test(vis)) return vis;
                    const visLead = vis.match(/^([A-H])(?:[\\s\\.、．]|$)/);
                    if (visLead) return visLead[1];
                }}
                const hostTxt = (host.innerText || '').trim();
                const lead = hostTxt.match(/^([A-H])(?:[\\s\\.、．\\n]|$)/i);
                if (lead) return lead[1].toUpperCase();
                if (badge) {{
                    const d = (badge.getAttribute('data-option') || badge.getAttribute('data') || '').trim().toUpperCase();
                    if (/^[A-H]$/.test(d)) return d;
                    const t = (badge.innerText || '').trim().toUpperCase();
                    if (t) return t;
                }}
                const hostData = (host.getAttribute('data-option') || host.getAttribute('val') || '').trim().toUpperCase();
                if (/^[A-H]$/.test(hostData) || hostData === 'TRUE' || hostData === 'FALSE') return hostData;
                const inp = host.querySelector("input[type='radio'], input[type='checkbox']");
                if (inp && inp.value) return inp.value.trim().toUpperCase();
                return (hostTxt.split(/[\\s\\.、\\n]/)[0] || '').toUpperCase();
            }};

            // 学习通表单提交使用的底层选项值（乱序考试中 span.num_option 的 data 属性即原始提交值）
            const getCanonicalOptionToken = (cand, rawOpt) => {{
                const opt = String(rawOpt || '').trim();
                const upper = opt.toUpperCase();
                if (['对', '正确', '√', 'T', 'TRUE', 'RIGHT', 'YES'].includes(upper) || ['对', '正确', '√'].includes(opt)) return 'true';
                if (['错', '错误', '×', 'F', 'FALSE', 'WRONG', 'NO'].includes(upper) || ['错', '错误', '×'].includes(opt)) return 'false';
                const host = resolveClickHost(cand);
                const badge = getCandBadge(cand);
                if (badge) {{
                    const d = (badge.getAttribute('data') || badge.getAttribute('data-option') || '').trim().toUpperCase();
                    if (/^[A-H]$/.test(d)) return d;
                }}
                const hostData = (host.getAttribute('data-option') || host.getAttribute('val') || '').trim().toUpperCase();
                if (/^[A-H]$/.test(hostData)) return hostData;
                const inp = host.querySelector("input[type='radio'], input[type='checkbox']");
                if (inp && inp.value) {{
                    const iv = inp.value.trim().toUpperCase();
                    if (/^[A-H]$/.test(iv)) return iv;
                }}
                if (/^[A-H]$/.test(upper)) return upper;
                const lbl = getCandVisibleLabel(cand);
                if (/^[A-H]$/.test(lbl)) return lbl;
                return opt;
            }};

            const captureCandVisual = cand => {{
                const host = resolveClickHost(cand);
                const badge = getCandBadge(cand);
                const inp = host.querySelector("input[type='radio'], input[type='checkbox']");
                let badgeBg = '';
                try {{ if (badge) badgeBg = ctx.win.getComputedStyle(badge).backgroundColor || ''; }} catch (e) {{}}
                return {{
                    hostCls: String(host.className || ''),
                    candCls: String(cand.className || ''),
                    badgeCls: badge ? String(badge.className || '') : '',
                    aria: String(host.getAttribute('aria-checked') || cand.getAttribute('aria-checked') || ''),
                    badgeBg: badgeBg,
                    checked: !!(inp && inp.checked)
                }};
            }};

            const captureAnswerFieldValues = () => realAnswerFields.map(f => String(f.value || '').trim());

            const answerFieldsContainToken = token => {{
                const t = String(token || '').trim().toUpperCase();
                if (!t) return false;
                return realAnswerFields.some(f => {{
                    const v = String(f.value || '').trim().toUpperCase();
                    if (!v) return false;
                    if (v === t) return true;
                    if (/^[A-H]$/.test(t) && v.includes(t)) return true;
                    return false;
                }});
            }};

            const didSelectionStateChange = (before, after) => (
                before.hostCls !== after.hostCls
                || before.candCls !== after.candCls
                || before.badgeCls !== after.badgeCls
                || before.aria !== after.aria
                || before.badgeBg !== after.badgeBg
                || before.checked !== after.checked
            );

            const triggerTapAndMouse = el => {{
                if (!el) return;
                try {{
                    const r = el.getBoundingClientRect();
                    const cx = Math.round(r.left + r.width / 2);
                    const cy = Math.round(r.top + r.height / 2);
                    const mOpts = {{ bubbles: true, cancelable: true, view: ctx.win, clientX: cx, clientY: cy }};
                    try {{ el.dispatchEvent(new ctx.win.PointerEvent('pointerdown', Object.assign({{ pointerId: 1, pointerType: 'touch' }}, mOpts))); }} catch (e) {{}}
                    el.dispatchEvent(new ctx.win.MouseEvent('mousedown', mOpts));
                    try {{
                        if (typeof ctx.win.Touch === 'function' && typeof ctx.win.TouchEvent === 'function') {{
                            const touch = new ctx.win.Touch({{ identifier: Date.now() % 10000, target: el, clientX: cx, clientY: cy }});
                            el.dispatchEvent(new ctx.win.TouchEvent('touchstart', {{ bubbles: true, cancelable: true, touches: [touch], targetTouches: [touch], changedTouches: [touch] }}));
                            el.dispatchEvent(new ctx.win.TouchEvent('touchend', {{ bubbles: true, cancelable: true, touches: [], targetTouches: [], changedTouches: [touch] }}));
                        }}
                    }} catch (e) {{}}
                    try {{ el.dispatchEvent(new ctx.win.PointerEvent('pointerup', Object.assign({{ pointerId: 1, pointerType: 'touch' }}, mOpts))); }} catch (e) {{}}
                    el.dispatchEvent(new ctx.win.MouseEvent('mouseup', mOpts));
                    el.dispatchEvent(new ctx.win.MouseEvent('click', mOpts));
                }} catch (e) {{}}
            }};

            const selectOrToggleCandidate = (cand, wantSelected, canonicalToken) => {{
                const host = resolveClickHost(cand);
                const nativeInp = host.querySelector("input[type='radio'], input[type='checkbox']");
                try {{ host.scrollIntoView({{ block: 'center', behavior: 'instant' }}); }} catch (e) {{}}
                const beforeVis = captureCandVisual(cand);
                const beforeAns = captureAnswerFieldValues();

                const checkReached = () => {{
                    const nowVis = captureCandVisual(cand);
                    const nowAns = captureAnswerFieldValues();
                    const ansChanged = nowAns.some((v, i) => v !== beforeAns[i]);
                    const stateChanged = didSelectionStateChange(beforeVis, nowVis);
                    if (wantSelected) {{
                        if (nativeInp) {{
                            if (nativeInp.checked) return true;
                            if (canonicalToken && answerFieldsContainToken(canonicalToken) && isAlreadySelected(cand)) return true;
                            return false;
                        }}
                        if (isAlreadySelected(cand)) return true;
                        if (canonicalToken && answerFieldsContainToken(canonicalToken)) return true;
                        if (ansChanged || stateChanged) return true;
                        return false;
                    }} else {{
                        if (nativeInp && nativeInp.checked) return false;
                        if (!isAlreadySelected(cand) && (!canonicalToken || !realAnswerFields.length || !answerFieldsContainToken(canonicalToken))) return true;
                        if (ansChanged || stateChanged) return !isAlreadySelected(cand);
                        return false;
                    }}
                }};

                // 第 1 步：若存在可见原生 radio/checkbox 且外层无自定义 onclick，优先点击真实 input；否则点击规范交互宿主
                if (nativeInp && !host.hasAttribute('onclick') && !host.classList.contains('answerBg')) {{
                    try {{ nativeInp.click(); }} catch (e) {{}}
                    if (checkReached()) return {{ ok: true, method: 'input.click' }};
                }}

                try {{ host.click(); }} catch (e) {{}}
                if (checkReached()) return {{ ok: true, method: 'host.click' }};

                // 第 2 步：若宿主点击毫无反应，再尝试点击内层交互元素（优先 input / badge / a / [onclick]，最后才用 label 防冒泡反选）
                const inner = (cand !== host)
                    ? cand
                    : host.querySelector("input[type='radio'], input[type='checkbox'], .num_option, .num_option_dx, a, [onclick], label");
                if (inner && inner !== host) {{
                    try {{ inner.click(); }} catch (e) {{}}
                    if (checkReached()) return {{ ok: true, method: 'inner.click' }};
                }}

                // 第 3 步：尝试 jQuery / Zepto 事件（手机版页面常见 tap / click 委托）
                try {{
                    const jq = ctx.win.jQuery || ctx.win.$;
                    if (typeof jq === 'function') {{
                        jq(host).trigger('tap');
                        if (checkReached()) return {{ ok: true, method: 'jq.tap' }};
                        jq(host).trigger('click');
                        if (checkReached()) return {{ ok: true, method: 'jq.click' }};
                    }}
                }} catch (e) {{}}

                // 第 4 步：派发完整 Pointer + Touch + Mouse 事件链
                triggerTapAndMouse(host);
                if (checkReached()) return {{ ok: true, method: 'events' }};

                // 第 5 步：若有内联 onclick 属性，直接绑定 this 执行
                try {{
                    const oc = host.getAttribute('onclick') || cand.getAttribute('onclick') || '';
                    if (oc) {{
                        (new ctx.win.Function(oc)).call(host);
                        if (checkReached()) return {{ ok: true, method: 'onclick' }};
                    }}
                }} catch (e) {{}}

                // 第 6 步：直接驱动原生 radio/checkbox
                try {{
                    if (nativeInp) {{
                        nativeInp.checked = !!wantSelected;
                        nativeInp.dispatchEvent(new Event('input', {{ bubbles: true }}));
                        nativeInp.dispatchEvent(new Event('change', {{ bubbles: true }}));
                        if (checkReached()) return {{ ok: true, method: 'input.checked' }};
                    }}
                }} catch (e) {{}}

                return {{ ok: false, method: 'none', hostTag: host.tagName, hostCls: String(host.className || '').slice(0, 40) }};
            }};

            const trueAliases = ['对', '正确', '√', 'T', 'TRUE', 'RIGHT', 'YES'];
            const falseAliases = ['错', '错误', '×', 'F', 'FALSE', 'WRONG', 'NO'];

            let targetCands = [];
            let targetLabels = [];
            let targetTokens = [];
            for (let rawOpt of opts) {{
                let opt = rawOpt.trim();
                if (!opt) continue;
                let upper = opt.toUpperCase();
                let isSingleLetter = /^[A-Z]$/i.test(opt);
                let isTrue = trueAliases.includes(upper) || trueAliases.includes(opt);
                let isFalse = falseAliases.includes(upper) || falseAliases.includes(opt);
                let escaped = opt.replace(/[.*+?^${{}}()|[\\]\\\\]/g, '\\\\$&');
                let regex = new RegExp('^\\\\s*' + escaped + '(?:[\\\\.、\\\\s\\\\n]|$)', 'i');

                for (let cand of candidates) {{
                    let matched = false;
                    let badge = getCandBadge(cand);
                    let visibleBadgeText = badge ? (badge.innerText || badge.textContent || '').trim().toUpperCase() : '';
                    let visLeadMatch = visibleBadgeText.match(/^([A-H])(?:[\\s\\.、．]|$)/);
                    let visibleLetter = visLeadMatch ? visLeadMatch[1] : '';
                    let fallbackBadgeText = badge ? (badge.getAttribute('data-option') || badge.getAttribute('data') || '').trim().toUpperCase() : '';
                    let inp = cand.querySelector("input[type='radio'], input[type='checkbox']");
                    let inpVal = (inp && inp.value ? inp.value.trim().toUpperCase() : '');

                    if (isSingleLetter && visibleLetter) {{
                        // 优先按屏幕实际显示的字母匹配（彻底解决学习通开启「选项乱序」时 data 与显示字母不一致导致的错位）
                        matched = (visibleLetter === upper);
                    }} else if (isSingleLetter && badge && !visibleBadgeText && fallbackBadgeText) {{
                        matched = (fallbackBadgeText === upper);
                    }} else if (isTrue && (cand.querySelector('.ri, .icon-duigou') || inpVal === 'TRUE' || (cand.getAttribute('val') || '').toLowerCase() === 'true')) {{
                        matched = true;
                    }} else if (isFalse && (cand.querySelector('.wr, .icon-cuowu') || inpVal === 'FALSE' || (cand.getAttribute('val') || '').toLowerCase() === 'false')) {{
                        matched = true;
                    }} else {{
                        let txt = (cand.innerText || "").trim();
                        matched = regex.test(txt);
                        if (!matched && isTrue) {{
                            matched = /(?:^|[\\s\\.、])(对|正确|√)(?:$|[\\s\\.、])/.test(txt);
                        }} else if (!matched && isFalse) {{
                            matched = /(?:^|[\\s\\.、])(错|错误|×)(?:$|[\\s\\.、])/.test(txt);
                        }}
                        if (!matched && !visibleLetter && !fallbackBadgeText && inpVal && inpVal === upper) {{
                            matched = true;
                        }}
                    }}

                    if (matched) {{
                        if (!targetCands.includes(cand)) {{
                            targetCands.push(cand);
                            targetLabels.push(opt);
                            targetTokens.push(getCanonicalOptionToken(cand, opt));
                        }}
                        break;
                    }}
                }}
            }}

            if (targetCands.length === 0) {{
                return `第 ${{qId}} 题: 未匹配到选项 (${{opts.join(', ')}})`;
            }}

            const isMulti = (
                opts.length > 1
                || !!qEl.querySelector("input[type='checkbox'], .num_option_dx")
                || /[（(【\\[]\\s*(多选题|不定项)/.test((qEl.innerText || '').slice(0, 100))
            );

            let unchecked = [];
            if (isMulti) {{
                for (let cand of candidates) {{
                    if (!targetCands.includes(cand) && isAlreadySelected(cand)) {{
                        selectOrToggleCandidate(cand, false, getCanonicalOptionToken(cand, ''));
                        unchecked.push(getCandVisibleLabel(cand) || '?');
                    }}
                }}
            }}

            let newlyChecked = [];
            let kept = [];
            let failed = [];
            targetCands.forEach((cand, i) => {{
                const label = targetLabels[i];
                const token = targetTokens[i];
                if (isAlreadySelected(cand) && (!realAnswerFields.length || answerFieldsContainToken(token))) {{
                    kept.push(label);
                }} else {{
                    const res = selectOrToggleCandidate(cand, true, token);
                    if (res.ok) {{
                        newlyChecked.push(label);
                    }} else {{
                        failed.push(`${{label}}(${{res.hostTag || '?'}}.${{res.hostCls || ''}})`);
                    }}
                }}
            }});

            // 强表单兜底与最终同步确认：若学习通页面存在真实 answer<qid> 隐藏域但点击后仍为空，强制写入并同步原生 input 与选中态
            let formSyncedVal = '';
            if (realAnswerFields.length === 1) {{
                const ansField = realAnswerFields[0];
                const expectedVal = isMulti
                    ? targetTokens.filter(Boolean).sort().join('')
                    : (targetTokens[0] || '');
                const curVal = String(ansField.value || '').trim();
                if (expectedVal && (!curVal || (!isMulti && curVal.toUpperCase() !== expectedVal.toUpperCase()))) {{
                    if (syncRealAnswerField(ansField, expectedVal, false)) {{
                        // 补齐原生 radio/checkbox 状态与视觉选中态（兼容未触发原生 JS 的极端场景）
                        targetCands.forEach(c => {{
                            const h = resolveClickHost(c);
                            const b = getCandBadge(c);
                            const inp = h.querySelector("input[type='radio'], input[type='checkbox']");
                            if (inp && !inp.checked) {{
                                inp.checked = true;
                                try {{
                                    inp.dispatchEvent(new Event('input', {{ bubbles: true }}));
                                    inp.dispatchEvent(new Event('change', {{ bubbles: true }}));
                                }} catch (e) {{}}
                            }}
                            if (b && !b.classList.contains('check_answer') && !b.classList.contains('check_answer_dx')) {{
                                b.classList.add(isMulti ? 'check_answer_dx' : 'check_answer');
                            }}
                            if (!isAlreadySelected(c)) h.classList.add('cur');
                        }});
                        if (failed.length > 0) {{
                            newlyChecked = targetLabels.slice();
                            failed = [];
                        }}
                    }}
                }}
                formSyncedVal = String(ansField.value || '').trim();
            }}

            if (failed.length > 0 && newlyChecked.length === 0 && kept.length === 0) {{
                return `第 ${{qId}} 题: [同步失败] 选项点击未生效 (${{failed.join(', ')}})`;
            }}

            let parts = [];
            if (unchecked.length > 0) parts.push(`已取消 ${{unchecked.join(', ')}}`);
            if (newlyChecked.length > 0) parts.push(`已勾选 ${{newlyChecked.join(', ')}}`);
            if (kept.length > 0 && newlyChecked.length === 0 && unchecked.length === 0) {{
                parts.push(`保持已选 ${{kept.join(', ')}}`);
            }}
            const tail = formSyncedVal ? ` (ans=${{formSyncedVal}})` : '';
            return `第 ${{qId}} 题: ${{parts.join('，')}}${{tail}}`;
        }} catch (err) {{
            return `第 ${{qId}} 题: 回填 JS 异常 (${{String(err)}})`;
        }}
    }})();
    """


def parse_js_json(res: Any) -> Any:
    """Safely unwrap JSON strings returned from WebView2 / Android WebView / WKWebView."""
    if isinstance(res, (dict, list)):
        return res
    if isinstance(res, str):
        s = res.strip()
        if not s or s == "null" or s == "undefined":
            return None
        try:
            parsed = json.loads(s)
            if isinstance(parsed, str):
                inner = parsed.strip()
                if inner.startswith("{") or inner.startswith("["):
                    try:
                        return json.loads(inner)
                    except json.JSONDecodeError:
                        return parsed
            return parsed
        except json.JSONDecodeError:
            return None
    return None


# ================= 模式自动识别与章节全自动挂机脚本 =================

FIND_CARDS_WINDOW_JS = """
function findCardsWindow(rootWin) {
    const queue = [{ win: rootWin, depth: 0 }];
    const visited = new Set([rootWin]);
    while (queue.length > 0) {
        const { win, depth } = queue.shift();
        if (depth > 4) continue;
        try {
            const doc = win.document;
            const href = (win.location && win.location.href) || '';
            if (
                href.includes('knowledge/cards')
                || doc.querySelector('.ans-attach-ct, .ans-job-icon, iframe[module="video"], iframe[module="work"]')
            ) {
                return win;
            }
            const frames = Array.from(doc.querySelectorAll('iframe, frame'));
            for (const f of frames) {
                try {
                    const st = win.getComputedStyle(f);
                    if (st && (st.display === 'none' || st.visibility === 'hidden')) continue;
                    const cw = f.contentWindow;
                    if (cw && !visited.has(cw)) {
                        void cw.document.documentElement;
                        visited.add(cw);
                        queue.push({ win: cw, depth: depth + 1 });
                    }
                } catch (e) {}
            }
        } catch (e) {}
    }
    return null;
}

function getChapterTaskCards(cardsDoc) {
    let nodes = Array.from(cardsDoc.querySelectorAll('.ans-attach-ct'));
    if (nodes.length === 0) {
        // 兼容部分未包 .ans-attach-ct 的卡片：从带 module 或 ananas 的 iframe 向上找包裹块
        const iframes = Array.from(cardsDoc.querySelectorAll('iframe[module], iframe[src*="/ananas/modules/"]'));
        nodes = iframes.map(f => f.closest('.ans-attach-ct, p, div') || f.parentElement).filter(Boolean);
    }
    return nodes.filter((el, idx, arr) => arr.indexOf(el) === idx);
}

function isCardFinished(cardEl) {
    if (!cardEl) return false;
    if (cardEl.classList.contains('ans-job-finished')) return true;
    if (cardEl.querySelector('.ans-job-finished')) return true;
    const icon = cardEl.querySelector('.ans-job-icon');
    if (icon) {
        const aria = (icon.getAttribute('aria-label') || icon.getAttribute('title') || '').trim();
        if (aria.includes('已完成')) return true;
    }
    // 兜底：若为测验卡片且内部页面已处于“修改答案 / 无编辑控件”的已提交态，也视为已完成
    try {
        const ifr = cardEl.querySelector('iframe');
        if (ifr && ifr.contentWindow) {
            const src = ((ifr.getAttribute('src') || ifr.src || '')).toLowerCase();
            if (src.includes('/work/')) {
                const subIfr = ifr.contentWindow.document.querySelector('iframe');
                const subDoc = subIfr && subIfr.contentWindow ? subIfr.contentWindow.document : ifr.contentWindow.document;
                if (subDoc) {
                    const hasEditable = !!subDoc.querySelector(
                        "iframe[id^='ueditor_'], .edui-editor iframe, textarea, input[type='radio'], input[type='checkbox'], input[type='text'], .answerBg, .Zy_ulTop li, .Zy_ulBottom li"
                    );
                    if (!hasEditable && subDoc.querySelector("a[onclick*='reediter'], .jb_btn_bg")) {
                        return true;
                    }
                }
            }
        }
    } catch (e) {}
    return false;
}

function getCatalogUnfinishedCount(el) {
    if (!el) return 0;
    // 1. 优先读取超星隐藏 <input type="hidden" class="jobUnfinishCount" value="N"> 的 .value
    const inp = el.querySelector('input.jobUnfinishCount');
    if (inp) {
        const n = parseInt((inp.value || '').trim(), 10);
        if (!isNaN(n) && n > 0) return n;
    }
    // 2. 再读取可见橙色角标文本（严格 > 0，排除 <span class="orangeNew">0</span>）
    const spans = Array.from(el.querySelectorAll('.orangeNew, .roundpointStudent.orange01, em.orange'));
    for (const sp of spans) {
        const n = parseInt((sp.innerText || '').trim(), 10);
        if (!isNaN(n) && n > 0) return n;
    }
    return 0;
}

function isCatalogItemCompleted(el) {
    if (!el) return false;
    if (getCatalogUnfinishedCount(el) > 0) return false;
    if (el.querySelector('.icon_Completed, .roundpointStudent.green, em.green, .jobFinishText, .catalog_jindu .icon_Completed')) {
        return true;
    }
    const hints = Array.from(el.querySelectorAll('span, em, i, a'));
    for (const h of hints) {
        const t = ((h.getAttribute('title') || '') + ' ' + (h.getAttribute('aria-label') || '')).trim();
        if (t.includes('已完成')) return true;
    }
    return false;
}

function getActiveCatalogKey() {
    const activeEl = document.querySelector(
        '.posCatalog_select.posCatalog_active, .posCatalog_active, #coursetree .currents, .cells .currents, li[id^="cur"].currents'
    );
    if (!activeEl) return '';
    const host = activeEl.closest('.posCatalog_select, .ncells, li[id^="cur"]') || activeEl;
    const id = host.id || host.getAttribute('data-chapterid') || '';
    const nameEl = host.querySelector('.posCatalog_name, .chapterText, a');
    const txt = (nameEl ? nameEl.innerText : host.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 50);
    return id ? `${id}:${txt}` : txt;
}

function isCardJobPoint(cardEl, iframe) {
    if (cardEl.querySelector('.ans-job-icon') || cardEl.classList.contains('ans-job-finished')) return true;
    if (iframe) {
        const dataAttr = iframe.getAttribute('data') || '';
        if (dataAttr.includes('jobid') || iframe.hasAttribute('jobid')) return true;
    }
    return false;
}

function detectAntiSpider9010(rootWin) {
    const queue = [{ win: rootWin, depth: 0 }];
    const visited = new Set([rootWin]);
    while (queue.length > 0) {
        const cur = queue.shift();
        if (cur.depth > 4) continue;
        try {
            const href = ((cur.win.location && cur.win.location.href) || '').toLowerCase();
            if (href.includes('antispidershowverify') || href.includes('processverify.ac')) {
                return true;
            }
            const doc = cur.win.document;
            if (doc && doc.body) {
                const txt = (doc.body.innerText || '').slice(0, 1200);
                if (
                    txt.includes('【9010】')
                    || txt.includes('操作异常，请输入图片中的验证码')
                    || (txt.includes('请输入图片中的验证码') && !!doc.querySelector('input[name="ucode"], #ucode, img[src*="verify"], img[src*="captcha"]'))
                ) {
                    return true;
                }
            }
            const frames = Array.from((doc && doc.querySelectorAll('iframe, frame')) || []);
            for (const f of frames) {
                try {
                    const fSrc = ((f.getAttribute('src') || f.src || '')).toLowerCase();
                    if (fSrc.includes('antispidershowverify') || fSrc.includes('processverify.ac')) {
                        return true;
                    }
                    const cw = f.contentWindow;
                    if (cw && !visited.has(cw)) {
                        void cw.document.documentElement;
                        visited.add(cw);
                        queue.push({ win: cw, depth: cur.depth + 1 });
                    }
                } catch (e) {}
            }
        } catch (e) {}
    }
    return false;
}
"""


def build_detect_page_mode_js() -> str:
    """Detect current Chaoxing page mode: chapter | exam | homework | other."""
    return f"""
    (function() {{
        try {{
            {FIND_QUESTION_CONTEXT_JS}
            {FIND_CARDS_WINDOW_JS}
            const href = (location.href || '').toLowerCase();
            const title = (document.title || '').trim();

            // 1. 章节模式（studentstudy / 课程章节学习页）
            const isChapterUrl = href.includes('/mycourse/studentstudy') || href.includes('/knowledge/cards');
            const hasChapterDom = !!document.querySelector('#coursetree, .posCatalog_level, #prev_tab, .tabtags, .ans-attach-ct');
            if (isChapterUrl || hasChapterDom) {{
                const activeTitleEl = document.querySelector('.posCatalog_active .posCatalog_name, .currents .chapterText, #mainid h1, .prev_title');
                const chapterTitle = activeTitleEl ? (activeTitleEl.innerText || '').trim().slice(0, 40) : '';
                const cardsWin = findCardsWindow(window);
                let unfinished = 0, totalJobs = 0;
                if (cardsWin) {{
                    const cards = getChapterTaskCards(cardsWin.document);
                    for (const c of cards) {{
                        const ifr = c.querySelector('iframe');
                        if (isCardJobPoint(c, ifr)) {{
                            totalJobs++;
                            if (!isCardFinished(c)) unfinished++;
                        }}
                    }}
                }}
                return JSON.stringify({{
                    mode: 'chapter',
                    label: '章节模式',
                    detail: chapterTitle
                        ? `${{chapterTitle}}（本页未完成任务点: ${{unfinished}}/${{totalJobs}}）`
                        : `本页未完成任务点: ${{unfinished}}/${{totalJobs}}`,
                    unfinished: unfinished,
                    totalJobs: totalJobs
                }});
            }}

            // 2. 考试模式（整卷/单题考试页）
            const isExamUrl = (
                href.includes('/exam-ans/')
                || href.includes('/exam/test')
                || href.includes('testreversion')
                || href.includes('reversionstarttest')
                || href.includes('/mooc2/exam/')
            );
            const examHeading = (document.querySelector('.mark_title, .exam_title, h2, h3')?.innerText || '').trim();
            if (isExamUrl || (title.includes('考试') && !href.includes('examlist')) || examHeading.includes('考试')) {{
                const ctx = findQuestionContext(window);
                const qCount = ctx && ctx.nodes ? ctx.nodes.length : 0;
                return JSON.stringify({{
                    mode: 'exam',
                    label: '考试模式',
                    detail: qCount > 0 ? `检测到 ${{qCount}} 道考试题（作答不自动提交）` : '已进入考试页面（作答不自动提交）',
                    qCount: qCount
                }});
            }}

            // 3. 作业模式（独立作业页面）
            const isWorkUrl = (
                href.includes('dohomework')
                || href.includes('/mooc2/work/')
                || href.includes('/work/dowork')
                || href.includes('/mooc-ans/mooc2/work')
                || href.includes('/api/work')
            );
            const ctx = findQuestionContext(window);
            const qCount = ctx && ctx.nodes ? ctx.nodes.length : 0;
            if (isWorkUrl || qCount > 0) {{
                return JSON.stringify({{
                    mode: 'homework',
                    label: '作业模式',
                    detail: qCount > 0 ? `检测到 ${{qCount}} 道作业题（作答不自动提交）` : '已进入作业页面（作答不自动提交）',
                    qCount: qCount
                }});
            }}

            return JSON.stringify({{
                mode: 'other',
                label: '浏览模式',
                detail: '请进入学习通章节、作业或考试页面'
            }});
        }} catch (e) {{
            return JSON.stringify({{ mode: 'other', label: '浏览模式', detail: String(e) }});
        }}
    }})();
    """


def build_chapter_inspect_js() -> str:
    """Inspect current chapter page: task cards, tabs, and unfinished chapters in catalog."""
    return f"""
    (function() {{
        try {{
            {FIND_CARDS_WINDOW_JS}
            const cardsWin = findCardsWindow(window);
            const tasks = [];
            if (cardsWin) {{
                const cards = getChapterTaskCards(cardsWin.document);
                cards.forEach((c, idx) => {{
                    const ifr = c.querySelector('iframe');
                    const mod = ((ifr && (ifr.getAttribute('module') || '')) || '').toLowerCase();
                    const src = ((ifr && (ifr.getAttribute('src') || ifr.src || '')) || '').toLowerCase();
                    let ttype = 'other';
                    if (mod.includes('video') || src.includes('/video/')) ttype = 'video';
                    else if (mod.includes('audio') || src.includes('/audio/')) ttype = 'audio';
                    else if (mod.includes('work') || src.includes('/work/')) ttype = 'work';
                    else if (
                        mod.includes('pdf') || mod.includes('doc') || mod.includes('ppt') || mod.includes('book')
                        || src.includes('/pdf/') || src.includes('/doc/') || src.includes('/ppt/') || src.includes('/book/')
                        || src.includes('insertdoc') || src.includes('pan-yz')
                    ) ttype = 'document';

                    const isJob = isCardJobPoint(c, ifr);
                    const finished = isCardFinished(c);
                    tasks.push({{
                        index: idx,
                        type: ttype,
                        isJob: isJob,
                        finished: finished,
                        module: mod,
                        src: src.slice(0, 90)
                    }});
                }});
            }}

            // 顶部卡片标签（如 视频 / 课件 / 章节测验）
            let tabEls = Array.from(document.querySelectorAll('#prev_tab .prev_ul li, .tabtags span[id^="dct"], .prev_title_pos li'));
            tabEls = tabEls.filter(el => {{
                const st = window.getComputedStyle(el);
                return st && st.display !== 'none' && st.visibility !== 'hidden';
            }});
            const tabs = tabEls.map((el, i) => ({{
                index: i,
                text: (el.innerText || '').trim().slice(0, 30),
                active: el.classList.contains('active') || el.classList.contains('currents') || el.classList.contains('blue')
            }}));

            // 统计目录中真正有待完成任务点（>0）的章节数，以及当前所在章节自身的未完成任务点数
            const catItems = Array.from(document.querySelectorAll('.posCatalog_select:not(.firstLayer), #coursetree .ncells, .cells .ncells, li[id^="cur"]'));
            const unfinCount = catItems.filter(el => getCatalogUnfinishedCount(el) > 0).length;
            const activeElNow = document.querySelector(
                '.posCatalog_select.posCatalog_active, .posCatalog_active, #coursetree .currents, .cells .currents, li[id^="cur"].currents'
            );
            const activeHostNow = activeElNow ? (activeElNow.closest('.posCatalog_select, .ncells, li[id^="cur"]') || activeElNow) : null;
            const activeChapterUnfinished = activeHostNow ? getCatalogUnfinishedCount(activeHostNow) : -1;

            return JSON.stringify({{
                ok: true,
                captchaBlocked: detectAntiSpider9010(window),
                hasCardsWin: !!cardsWin,
                tasks: tasks,
                tabs: tabs,
                unfinishedCatalogCount: unfinCount,
                activeChapterUnfinished: activeChapterUnfinished,
                activeChapter: getActiveCatalogKey(),
                url: location.href
            }});
        }} catch (e) {{
            return JSON.stringify({{ ok: false, error: String(e), tasks: [], tabs: [] }});
        }}
    }})();
    """


def build_video_tick_js(card_index: int, force_recover: bool = False) -> str:
    """Keep video playing (even in background), install anti-pause guard, and detect in-video quiz popups."""
    recover_flag = "true" if force_recover else "false"
    return f"""
    (function() {{
        try {{
            {FIND_CARDS_WINDOW_JS}
            const FORCE_RECOVER = {recover_flag};
            // 兜底：若页面在未注入 document_start 钩子的环境中加载，补充各层窗口防后台暂停保护
            const ensureFallbackBgGuard = (w) => {{
                if (!w || w.__neoAlwaysForegroundInstalled || w.__neoFallbackBgGuard) return;
                w.__neoFallbackBgGuard = true;
                try {{
                    const d = w.document;
                    Object.defineProperty(d, 'hidden', {{ get: () => false, configurable: true }});
                    Object.defineProperty(d, 'visibilityState', {{ get: () => 'visible', configurable: true }});
                    try {{ d.hasFocus = () => true; }} catch (e) {{}}
                    ['visibilitychange', 'webkitvisibilitychange', 'pagehide', 'freeze'].forEach(ev => {{
                        w.addEventListener(ev, e => e.stopImmediatePropagation(), true);
                        d.addEventListener(ev, e => e.stopImmediatePropagation(), true);
                    }});
                    ['mouseout', 'mouseleave'].forEach(ev => {{
                        const stopExit = e => {{ if (!(e && (e.relatedTarget || e.toElement))) e.stopImmediatePropagation(); }};
                        w.addEventListener(ev, stopExit, true);
                        d.addEventListener(ev, stopExit, true);
                    }});
                }} catch (e) {{}}
            }};
            ensureFallbackBgGuard(window);

            if (detectAntiSpider9010(window)) {{
                return JSON.stringify({{ ok: false, captchaBlocked: true, reason: 'captcha_9010' }});
            }}

            const cardsWin = findCardsWindow(window);
            if (!cardsWin) return JSON.stringify({{ ok: false, reason: 'no_cards_win' }});
            ensureFallbackBgGuard(cardsWin);
            const cards = getChapterTaskCards(cardsWin.document);
            const card = cards[{card_index}];
            if (!card) return JSON.stringify({{ ok: false, reason: 'card_missing' }});

            const finished = isCardFinished(card);
            const ifr = card.querySelector('iframe');
            if (!ifr || !ifr.contentWindow) {{
                return JSON.stringify({{ ok: true, finished: finished, waiting: true, reason: 'iframe_loading' }});
            }}
            const mod = (ifr.getAttribute('module') || '').toLowerCase();
            const src = (ifr.getAttribute('src') || ifr.src || '').toLowerCase();
            if (
                mod.includes('doc') || mod.includes('pdf') || mod.includes('ppt') || mod.includes('book') || mod.includes('work')
                || src.includes('/pdf/') || src.includes('/doc/') || src.includes('/ppt/') || src.includes('/work/') || src.includes('pan-yz')
            ) {{
                return JSON.stringify({{ ok: false, finished: finished, reason: 'not_media_card' }});
            }}

            const vWin = ifr.contentWindow;
            const vDoc = vWin.document;
            ensureFallbackBgGuard(vWin);

            // 1. 检测视频中弹出的随堂题目（.ans-videoquiz / .tkTopic）
            let quiz = null;
            const quizEl = vDoc.querySelector('.ans-videoquiz, .tkTopic');
            if (quizEl) {{
                const st = vWin.getComputedStyle(quizEl);
                const visible = st && st.display !== 'none' && st.visibility !== 'hidden' && quizEl.offsetHeight > 10;
                if (visible) {{
                    const stemEl = quizEl.querySelector('.ans-videoquiz-title, .tkTopic_title, .ans-videoquiz-question');
                    const stem = stemEl ? (stemEl.innerText || '').trim() : (quizEl.innerText || '').trim().slice(0, 300);
                    const optNodes = Array.from(quizEl.querySelectorAll('.ans-videoquiz-opts li, .tkItem li, label'));
                    const seenInputs = new Set();
                    const options = [];
                    optNodes.forEach((node, idx) => {{
                        const inp = node.querySelector('input[type="radio"], input[type="checkbox"]');
                        if (inp) {{
                            if (seenInputs.has(inp)) return;
                            seenInputs.add(inp);
                        }}
                        const txt = (node.innerText || '').trim();
                        if (txt) {{
                            options.push({{
                                index: options.length,
                                value: inp ? (inp.value || '') : '',
                                text: txt,
                                isCheckbox: !!(inp && inp.type === 'checkbox')
                            }});
                        }}
                    }});
                    if (options.length > 0) {{
                        const isMulti = options.some(o => o.isCheckbox) || stem.includes('多选');
                        quiz = {{
                            stem: stem,
                            isMulti: isMulti,
                            options: options
                        }};
                    }}
                }}
            }}

            // 2. 控制 HTML5 video / audio 自动播放（无弹窗题且未结束时）
            const media = vDoc.querySelector('video, audio');
            if (!media) {{
                // 尝试点击大播放按钮唤起播放器
                const bigBtn = vDoc.querySelector('.vjs-big-play-button, .play-btn');
                if (bigBtn) try {{ bigBtn.click(); }} catch (e) {{}}
                return JSON.stringify({{ ok: true, finished: finished, waiting: true, quiz: quiz }});
            }}

            const ended = !!media.ended;
            const currentTime = Number(media.currentTime || 0);
            const duration = Number(media.duration || 0);
            const playbackRate = Number(media.playbackRate || 1) || 1;
            const readyState = Number(media.readyState || 0);
            let recovered = false;

            const safePlay = () => {{
                try {{
                    const p = media.play();
                    if (p && typeof p.catch === 'function') {{
                        p.catch(() => {{
                            media.muted = true;
                            try {{ media.play(); }} catch (e2) {{}}
                        }});
                    }}
                }} catch (e) {{
                    media.muted = true;
                    try {{ media.play(); }} catch (e2) {{}}
                }}
            }};

            if (!finished && !ended && !quiz) {{
                if (media.paused) {{
                    try {{
                        const bigBtn = vDoc.querySelector('.vjs-big-play-button');
                        if (bigBtn && vWin.getComputedStyle(bigBtn).display !== 'none') {{
                            bigBtn.click();
                        }}
                    }} catch (e) {{}}
                    safePlay();
                }} else if (FORCE_RECOVER) {{
                    // 静默卡死恢复：Chromium 后台解码器挂起时 paused 仍为 false 但 currentTime 不动，
                    // 通过轻触发 pause -> play 重新拉起解码管线（不改动进度条位置）。
                    recovered = true;
                    try {{ media.pause(); }} catch (e) {{}}
                    safePlay();
                }}
            }}

            return JSON.stringify({{
                ok: true,
                finished: finished,
                ended: ended,
                paused: !!media.paused,
                muted: !!media.muted,
                currentTime: currentTime,
                duration: duration,
                playbackRate: playbackRate,
                readyState: readyState,
                recovered: recovered,
                quiz: quiz
            }});
        }} catch (e) {{
            return JSON.stringify({{ ok: false, error: String(e) }});
        }}
    }})();
    """


def build_video_quiz_submit_js(card_index: int, answers: list[str]) -> str:
    """Select AI-computed option(s) inside a video popup quiz and submit + resume video."""
    return f"""
    (function() {{
        try {{
            {FIND_CARDS_WINDOW_JS}
            const ansList = {json.dumps([str(a) for a in answers], ensure_ascii=False)};
            const cardsWin = findCardsWindow(window);
            if (!cardsWin) return JSON.stringify({{ ok: false, message: '未找到任务卡片窗口' }});
            const cards = getChapterTaskCards(cardsWin.document);
            const card = cards[{card_index}];
            const ifr = card ? card.querySelector('iframe') : null;
            if (!ifr || !ifr.contentWindow) return JSON.stringify({{ ok: false, message: '未找到视频窗口' }});

            const vDoc = ifr.contentWindow.document;
            const quizEl = vDoc.querySelector('.ans-videoquiz, .tkTopic');
            if (!quizEl) return JSON.stringify({{ ok: false, message: '视频弹窗题已消失' }});

            const optNodes = Array.from(quizEl.querySelectorAll('.ans-videoquiz-opts li, .tkItem li'));
            const trueAliases = ['对', '正确', '√', 'T', 'TRUE', 'RIGHT', 'YES'];
            const falseAliases = ['错', '错误', '×', 'F', 'FALSE', 'WRONG', 'NO'];

            let matchedCount = 0;
            const picked = [];
            const pickedSet = new Set();

            for (let raw of ansList) {{
                const opt = raw.trim();
                if (!opt) continue;
                const upper = opt.toUpperCase();
                const isSingle = /^[A-Z]$/i.test(opt);
                const isTrue = trueAliases.includes(upper) || trueAliases.includes(opt);
                const isFalse = falseAliases.includes(upper) || falseAliases.includes(opt);

                for (let i = 0; i < optNodes.length; i++) {{
                    const li = optNodes[i];
                    const txt = (li.innerText || '').trim();
                    const inp = li.querySelector('input[type="radio"], input[type="checkbox"]');
                    const inpVal = inp ? (inp.value || '').trim().toUpperCase() : '';
                    let ok = false;
                    if (isSingle) {{
                        const letter = String.fromCharCode(65 + i);
                        ok = new RegExp('^\\\\s*' + upper + '(?:[\\\\.、\\\\s]|$)').test(txt) || inpVal === upper || letter === upper;
                    }} else if (isTrue) {{
                        ok = /(对|正确|√|true)/i.test(txt) || inpVal === 'TRUE';
                    }} else if (isFalse) {{
                        ok = /(错|错误|×|false)/i.test(txt) || inpVal === 'FALSE';
                    }} else {{
                        ok = txt.includes(opt);
                    }}
                    if (ok) {{
                        pickedSet.add(li);
                        picked.push(opt);
                        matchedCount++;
                        break;
                    }}
                }}
            }}

            if (matchedCount === 0 && optNodes.length > 0) {{
                pickedSet.add(optNodes[0]);
                picked.push('首项兜底');
            }}

            // 勾选目标项，取消多选无关项
            for (const li of optNodes) {{
                const inp = li.querySelector('input[type="radio"], input[type="checkbox"]');
                const shouldCheck = pickedSet.has(li);
                if (inp) {{
                    if (shouldCheck && !inp.checked) {{
                        inp.click();
                    }} else if (!shouldCheck && inp.type === 'checkbox' && inp.checked) {{
                        inp.click();
                    }}
                }} else if (shouldCheck) {{
                    li.click();
                }}
            }}

            const submitBtn = quizEl.querySelector('.ans-videoquiz-submit, button, a.Btn_blue_1');
            if (submitBtn) {{
                submitBtn.click();
            }}

            // 稍后尝试点击“继续学习/继续播放”并恢复播放
            setTimeout(() => {{
                try {{
                    const cont = vDoc.querySelector('.ans-videoquiz-continue, .vjs-play-control.vjs-paused');
                    if (cont) cont.click();
                    const media = vDoc.querySelector('video, audio');
                    if (media && media.paused && !media.ended) media.play();
                }} catch (e) {{}}
            }}, 800);

            return JSON.stringify({{ ok: true, message: `已提交视频弹窗题 (${{picked.join(', ')}})` }});
        }} catch (e) {{
            return JSON.stringify({{ ok: false, message: String(e) }});
        }}
    }})();
    """


def build_document_complete_js(card_index: int) -> str:
    """Complete a document / PPT / PDF task card via Chaoxing's official job/document endpoint + scroll/next-page fallback."""
    return f"""
    (function() {{
        try {{
            {FIND_CARDS_WINDOW_JS}
            const cardsWin = findCardsWindow(window);
            if (!cardsWin) return JSON.stringify({{ ok: false, reason: 'no_cards_win' }});
            const cards = getChapterTaskCards(cardsWin.document);
            const card = cards[{card_index}];
            if (!card) return JSON.stringify({{ ok: false, reason: 'card_missing' }});
            card.scrollIntoView({{ block: 'center', behavior: 'instant' }});

            const methods = [];
            const ifr = card.querySelector('iframe');

            // 1. Direct same-origin Chaoxing completion request via cardsWin.mArg (works even when inner pan-yz PPT viewer is cross-origin!)
            try {{
                const mArg = cardsWin.mArg || window.mArg;
                if (mArg && Array.isArray(mArg.attachments)) {{
                    let att = null;
                    const dataStr = (ifr && (ifr.getAttribute('data') || '')) || '';
                    let dataObj = null;
                    try {{ if (dataStr) dataObj = JSON.parse(dataStr); }} catch (e) {{}}
                    const targetObjId = (dataObj && (dataObj.objectid || dataObj.jobid)) || '';
                    if (targetObjId) {{
                        att = mArg.attachments.find(a =>
                            (a && a.property && (a.property.objectid === targetObjId || a.property.jobid === targetObjId))
                            || (a && (a.jobid === targetObjId || a.objectId === targetObjId))
                        );
                    }}
                    if (!att && mArg.attachments[{card_index}]) {{
                        att = mArg.attachments[{card_index}];
                    }}
                    const defs = mArg.defaults || {{}};
                    const jobid = (att && (att.jobid || (att.property && att.property.jobid))) || (dataObj && dataObj.jobid) || '';
                    const jtoken = (att && att.jtoken) || '';
                    const knowledgeid = defs.knowledgeid || defs.chapterId || '';
                    const courseid = defs.courseid || defs.courseId || '';
                    const clazzid = defs.clazzId || defs.clazzid || '';
                    if (jobid && jtoken && knowledgeid && courseid && clazzid) {{
                        const apiUrl = '/ananas/job/document'
                            + '?jobid=' + encodeURIComponent(jobid)
                            + '&knowledgeid=' + encodeURIComponent(knowledgeid)
                            + '&courseid=' + encodeURIComponent(courseid)
                            + '&clazzid=' + encodeURIComponent(clazzid)
                            + '&jtoken=' + encodeURIComponent(jtoken);
                        fetch(apiUrl, {{ credentials: 'include' }}).then(r => r.text()).then(txt => {{
                            try {{
                                if (txt && (txt.includes('true') || txt.includes('已'))) {{
                                    card.classList.add('ans-job-finished');
                                }}
                            }} catch (e) {{}}
                        }}).catch(() => {{}});
                        methods.push('job_document_api');
                    }}
                }}
            }} catch (e) {{}}

            // 2. Same-origin iframe hooks + scroll + multi-page next button clicks (for non-pan-yz PDF/PPT/Book viewers)
            if (ifr && ifr.contentWindow) {{
                try {{
                    const dw = ifr.contentWindow;
                    const dd = dw.document;
                    if (typeof dw.ed_complete === 'function') {{
                        try {{ dw.ed_complete(); methods.push('ed_complete'); }} catch (e) {{}}
                    }}
                    if (typeof dw.finishJob === 'function') {{
                        try {{ dw.finishJob(); methods.push('finishJob'); }} catch (e) {{}}
                    }}
                    const scroller = dd.scrollingElement || dd.documentElement || dd.body;
                    if (scroller) {{
                        scroller.scrollTop = scroller.scrollHeight;
                        methods.push('scroll');
                    }}
                    const nextBtn = dd.querySelector('.nextBtn, .mkeRbtn, .next_page, .btn-next');
                    if (nextBtn) {{
                        for (let i = 0; i < 30; i++) {{
                            if (nextBtn.disabled || nextBtn.classList.contains('disabled')) break;
                            nextBtn.click();
                        }}
                        methods.push('next_btn');
                    }}
                }} catch (e) {{}}
            }}

            return JSON.stringify({{ ok: true, finished: isCardFinished(card), methods: methods }});
        }} catch (e) {{
            return JSON.stringify({{ ok: false, error: String(e) }});
        }}
    }})();
    """


def build_chapter_quiz_submit_js(card_index: int | None = None) -> str:
    """Step 1: Click the real submit button inside the matched nested chapter quiz frame."""
    card_arg = str(int(card_index)) if card_index is not None else "null"
    return f"""
    (function() {{
        try {{
            {FIND_QUESTION_CONTEXT_JS}
            const ctx = findQuestionContext(window, {card_arg});
            if (!ctx) return JSON.stringify({{ ok: false, message: '未找到章节测试表单' }});
            const doc = ctx.doc;
            const win = ctx.win;

            // 提交前强制同步所有 UEditor 实例到隐藏 <textarea>，并校验不可提交空答案！
            try {{
                if (win.UE && win.UE.instants) {{
                    Object.values(win.UE.instants).forEach(ed => {{
                        try {{
                            if (ed && typeof ed.sync === 'function') ed.sync();
                        }} catch (e) {{}}
                    }});
                }}
                const emptyTAIds = [];
                for (const node of ctx.nodes) {{
                    const hasUE = !!node.querySelector("iframe[id^='ueditor_'], .edui-editor iframe");
                    if (!hasUE) continue;
                    const tas = Array.from(node.querySelectorAll('textarea[id^="answer"], textarea[name^="answer"]'));
                    for (const ta of tas) {{
                        if (!(ta.value || '').trim()) {{
                            emptyTAIds.push(ta.id || ta.name || 'textarea');
                        }}
                    }}
                }}
                if (emptyTAIds.length > 0) {{
                    return JSON.stringify({{
                        ok: false,
                        empty_answer: true,
                        message: `提交前安全拦截：富文本隐藏提交字段 (${{emptyTAIds.join(', ')}}) 仍为空，已拒绝空卷提交！`
                    }});
                }}
            }} catch (e) {{}}

            // 自动放行可能出现的原生 window.confirm / alert
            try {{ win.confirm = () => true; }} catch (e) {{}}
            try {{ window.confirm = () => true; }} catch (e) {{}}

            const isVis = (el, w) => {{
                if (!el) return false;
                try {{
                    const st = w.getComputedStyle(el);
                    if (!st || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                }} catch (e) {{
                    return false;
                }}
            }};

            const getText = el => (el.innerText || el.textContent || el.value || '').trim().replace(/\\s+/g, '');

            // 1. 优先精准匹配超星提交按钮（.btnSubmit / btnBlueSubmit，严格避开“暂时保存”）
            const prioritySelectors = [
                'a[onclick*="btnBlueSubmit"]',
                'button[onclick*="btnBlueSubmit"]',
                'a.btnSubmit',
                'button.btnSubmit',
                'a[onclick*="submitWork"]',
                'button[onclick*="submitWork"]',
                'a[onclick*="submitForm"]',
                '#submitBtn',
                'a.Btn_blue_1',
                'a.jb_btn_92',
                'a.jb_btn'
            ];

            let submitBtn = null;
            for (const sel of prioritySelectors) {{
                const nodes = Array.from(doc.querySelectorAll(sel));
                for (const el of nodes) {{
                    if (!isVis(el, win)) continue;
                    const t = getText(el);
                    if (t.includes('保存') || t.includes('取消') || t.includes('返回')) continue;
                    const oc = (el.getAttribute('onclick') || '').toLowerCase();
                    if (oc.includes('save') && !oc.includes('submit')) continue;
                    if (t.includes('提交') || t.includes('交卷') || oc.includes('submit')) {{
                        submitBtn = el;
                        break;
                    }}
                }}
                if (submitBtn) break;
            }}

            // 2. 文本精确/包含兜底（遍历所有可见按钮/链接）
            if (!submitBtn) {{
                const allBtns = Array.from(doc.querySelectorAll('a, button, input[type="button"], input[type="submit"], span[onclick], div[onclick]'));
                submitBtn = allBtns.find(el => {{
                    if (!isVis(el, win)) return false;
                    const t = getText(el);
                    if (t.includes('保存') || t.includes('取消')) return false;
                    return t === '提交' || t === '提交作业' || t === '提交测验' || t === '交卷' || t === '提交试卷';
                }});
            }}

            if (!submitBtn) {{
                // 输出页面底部可见按钮样本便于排查
                const sample = Array.from(doc.querySelectorAll('a, button, input[type="button"], input[type="submit"]'))
                    .filter(el => isVis(el, win))
                    .map(el => `${{el.tagName.toLowerCase()}}.${{(el.className || '').toString().trim().slice(0, 24)}}[${{getText(el).slice(0, 12)}}]`)
                    .slice(-8);
                return JSON.stringify({{ ok: false, message: `未找到提交按钮（可见按钮: ${{sample.join(', ') || '无'}}）` }});
            }}

            submitBtn.scrollIntoView({{ block: 'center', behavior: 'instant' }});
            submitBtn.click();

            return JSON.stringify({{
                ok: true,
                clickedText: getText(submitBtn) || '提交',
                onclick: (submitBtn.getAttribute('onclick') || '').slice(0, 80),
                message: `已点击提交按钮 [${{getText(submitBtn) || submitBtn.className}}]`
            }});
        }} catch (e) {{
            return JSON.stringify({{ ok: false, message: String(e) }});
        }}
    }})();
    """


def build_chapter_quiz_confirm_js(card_index: int | None = None) -> str:
    """Step 2: Click Chaoxing's submit confirmation modal button across nested & ancestor frames (fixed-position safe)."""
    card_arg = str(int(card_index)) if card_index is not None else "null"
    return f"""
    (function() {{
        try {{
            {FIND_QUESTION_CONTEXT_JS}
            const isVis = (el, w) => {{
                if (!el) return false;
                try {{
                    const st = w.getComputedStyle(el);
                    if (!st || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                }} catch (e) {{
                    return false;
                }}
            }};
            const getText = el => (el.innerText || el.textContent || el.value || '').trim().replace(/\\s+/g, '');

            const wins = [];
            const pushWin = w => {{
                if (!w || wins.includes(w)) return;
                try {{
                    void w.document.documentElement;
                    wins.push(w);
                }} catch (e) {{}}
            }};

            const ctx = findQuestionContext(window, {card_arg});
            if (ctx && ctx.win) {{
                let cur = ctx.win;
                for (let i = 0; i < 6 && cur; i++) {{
                    pushWin(cur);
                    if (cur === cur.parent) break;
                    cur = cur.parent;
                }}
            }}
            pushWin(window);

            // 若页面弹出图形验证码，直接交由人工处理，绝不尝试绕过
            for (const w of wins) {{
                const capBtn = w.document.querySelector('a[onclick*="verifyCode"]');
                if (capBtn && isVis(capBtn, w)) {{
                    return JSON.stringify({{ confirmed: false, need_captcha: true, message: '提交触发了图形验证码，请人工完成验证' }});
                }}
            }}

            const confirmSelectors = [
                'a[onclick*="submitCheckTimes"]',
                '#popok',
                '#confirmSubWin a.bluebtn',
                '#confirmSubWin .jb_btn',
                '#submitTest a.bluebtn',
                '#submitTest .Btn_blue_1',
                '.popDiv a.bluebtn',
                '.popDiv .Btn_blue_1',
                '.popDiv .jb_btn',
                '.maskDiv a.bluebtn',
                '.maskDiv .jb_btn',
                '.AlertCon a.bluebtn',
                '.confirmDiv a.bluebtn',
                '.confirmBtn',
                '.layui-layer-btn0',
                'a[onclick*="form1submit"]',
                'a[onclick*="submitWorkConfirm"]',
                'a[onclick*="confirmSubmit"]',
                'a[onclick*="submitForm"]'
            ];

            for (const w of wins) {{
                const d = w.document;
                // 1. 先按精准选择器查找可见的确认按钮（兼容 position: fixed 弹窗）
                for (const sel of confirmSelectors) {{
                    const list = Array.from(d.querySelectorAll(sel));
                    for (const btn of list) {{
                        if (!isVis(btn, w)) continue;
                        const t = getText(btn);
                        if (t.includes('取消') || t.includes('关闭') || t.includes('返回') || t.includes('保存')) continue;
                        btn.click();
                        return JSON.stringify({{
                            confirmed: true,
                            selector: sel,
                            text: t || '确定',
                            message: `已点击二次确认弹窗 [${{t || sel}}]`
                        }});
                    }}
                }}

                // 2. 兜底：在任意可见弹窗容器内寻找文字为“确定 / 确认 / 确认提交”的按钮
                const popups = Array.from(d.querySelectorAll(
                    '.popDiv, .maskDiv, #confirmSubWin, #submitTest, .AlertCon, .wid440, .confirm_pop, .layui-layer, [id*="pop"], [class*="pop"], [class*="mask"], [class*="modal"], [class*="dialog"]'
                )).filter(p => isVis(p, w));

                for (const pop of popups) {{
                    const btns = Array.from(pop.querySelectorAll('a, button, input[type="button"], input[type="submit"], span[onclick]'));
                    for (const btn of btns) {{
                        if (!isVis(btn, w)) continue;
                        const t = getText(btn);
                        if (t === '确定' || t === '确认' || t === '确认提交' || t === '确定提交' || t === '提交') {{
                            btn.click();
                            return JSON.stringify({{
                                confirmed: true,
                                selector: 'popup-text-match',
                                text: t,
                                message: `已点击弹窗确认按钮 [${{t}}]`
                            }});
                        }}
                    }}
                }}
            }}

            return JSON.stringify({{ confirmed: false, message: '未检测到二次确认弹窗（可能已直接提交）' }});
        }} catch (e) {{
            return JSON.stringify({{ confirmed: false, message: String(e) }});
        }}
    }})();
    """


def build_chapter_next_step_js(allow_next_fallback: bool = False) -> str:
    """Advance to next card tab in current chapter, or next unfinished chapter in course catalog.

    In Chaoxing's 闯关模式 (locked progression), submitting a chapter quiz unlocks the next chapter
    asynchronously after a short delay. When allow_next_fallback=False and uncompleted/locked chapters
    still exist after the current chapter, returns kind='catalog_pending' so the caller can wait for
    catalog refresh; when allow_next_fallback=True, falls back to clicking the '下一节' button.
    """
    allow_fb_js = "true" if allow_next_fallback else "false"
    return f"""
    (function() {{
        try {{
            {FIND_CARDS_WINDOW_JS}
            const allowNextFallback = {allow_fb_js};
            const activeKey = getActiveCatalogKey();

            // 1. 优先检查当前章节顶部的下一个标签页（如 1 -> 2）
            let tabEls = Array.from(document.querySelectorAll('#prev_tab .prev_ul li, .tabtags span[id^="dct"], .prev_title_pos li'));
            tabEls = tabEls.filter(el => {{
                const st = window.getComputedStyle(el);
                return st && st.display !== 'none' && st.visibility !== 'hidden';
            }});
            if (tabEls.length > 1) {{
                const curIdx = tabEls.findIndex(el =>
                    el.classList.contains('active') || el.classList.contains('currents') || el.classList.contains('blue')
                );
                if (curIdx >= 0 && curIdx + 1 < tabEls.length) {{
                    const nextTab = tabEls[curIdx + 1];
                    const lbl = (nextTab.innerText || '').trim().slice(0, 30) || `标签#${{curIdx + 2}}`;
                    nextTab.click();
                    return JSON.stringify({{ moved: true, kind: 'next_tab', label: lbl, prevActive: activeKey }});
                }}
            }}

            const isVisBtn = (el, w) => {{
                if (!el) return false;
                try {{
                    const st = w.getComputedStyle(el);
                    if (!st || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                }} catch (e) {{
                    return false;
                }}
            }};

            const findNextSectionButton = () => {{
                const wins = [window];
                try {{
                    for (const f of Array.from(document.querySelectorAll('iframe, frame'))) {{
                        try {{
                            if (f.contentWindow && f.contentWindow.document) wins.push(f.contentWindow);
                        }} catch (e) {{}}
                    }}
                }} catch (e) {{}}
                for (const w of wins) {{
                    const d = w.document;
                    const direct = d.querySelector('#prevNextFocusNext, .nextChapter, .orientationright, .prev_next.next');
                    if (isVisBtn(direct, w)) return direct;
                    const candidates = Array.from(d.querySelectorAll('a, button, div.jb_btn, span.jb_btn, div[onclick], span[onclick]'));
                    for (const el of candidates) {{
                        if (!isVisBtn(el, w)) continue;
                        const txt = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, '');
                        if (txt === '下一节' || txt === '下一章') return el;
                    }}
                }}
                return null;
            }};

            // 2. 在目录树中寻找下一个真正有待完成任务点（jobUnfinishCount.value > 0 或 orangeNew > 0）的子章节
            const catalogItems = Array.from(document.querySelectorAll(
                '.posCatalog_select:not(.firstLayer), #coursetree .ncells, .cells .ncells, li[id^="cur"]'
            ));
            const isActiveItem = el => (
                el.classList.contains('posCatalog_active')
                || el.classList.contains('currents')
                || !!el.querySelector('.posCatalog_active, .currents')
            );
            const getItemLabel = el => {{
                const nameEl = el.querySelector('.posCatalog_name, .chapterText');
                return (nameEl ? nameEl.innerText : el.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 42);
            }};
            const clickCatalogItem = el => {{
                const clickTarget = el.querySelector('.posCatalog_name, a, span[onclick], h4, h5') || el;
                clickTarget.scrollIntoView({{ block: 'center', behavior: 'instant' }});
                clickTarget.click();
            }};

            if (catalogItems.length > 0) {{
                const curIdx = catalogItems.findIndex(isActiveItem);
                // 先找当前章节之后的未完成章节
                for (let i = Math.max(0, curIdx + 1); i < catalogItems.length; i++) {{
                    const cnt = getCatalogUnfinishedCount(catalogItems[i]);
                    if (cnt > 0) {{
                        const lbl = getItemLabel(catalogItems[i]);
                        clickCatalogItem(catalogItems[i]);
                        return JSON.stringify({{ moved: true, kind: 'next_unfinished_chapter', label: `${{lbl}}（待完成 ${{cnt}}）`, prevActive: activeKey }});
                    }}
                }}
                // 再回看前面是否还有遗漏的未完成章节（跳过当前节点）
                for (let i = 0; i < Math.max(0, curIdx); i++) {{
                    const cnt = getCatalogUnfinishedCount(catalogItems[i]);
                    if (cnt > 0) {{
                        const lbl = getItemLabel(catalogItems[i]);
                        clickCatalogItem(catalogItems[i]);
                        return JSON.stringify({{ moved: true, kind: 'next_unfinished_chapter', label: `${{lbl}}（待完成 ${{cnt}}）`, prevActive: activeKey }});
                    }}
                }}

                // 2.5 闯关模式适配：当前章节之后仍有未标记绿勾（灰旗待解锁/目录尚未刷新）的章节
                let nextPendingItem = null;
                if (curIdx >= 0) {{
                    for (let i = curIdx + 1; i < catalogItems.length; i++) {{
                        if (!isCatalogItemCompleted(catalogItems[i])) {{
                            nextPendingItem = catalogItems[i];
                            break;
                        }}
                    }}
                }}
                const nextBtn = findNextSectionButton();
                if (nextPendingItem) {{
                    const nextLbl = getItemLabel(nextPendingItem);
                    if (!allowNextFallback) {{
                        return JSON.stringify({{
                            moved: false,
                            kind: 'catalog_pending',
                            label: `等待目录解锁下一章节（${{nextLbl}}）`,
                            nextLabel: nextLbl,
                            hasNextBtn: !!nextBtn,
                            prevActive: activeKey
                        }});
                    }}
                    if (nextBtn) {{
                        nextBtn.scrollIntoView({{ block: 'center', behavior: 'instant' }});
                        nextBtn.click();
                        return JSON.stringify({{ moved: true, kind: 'next_button', label: `下一节（${{nextLbl}}）`, prevActive: activeKey }});
                    }}
                    clickCatalogItem(nextPendingItem);
                    return JSON.stringify({{ moved: true, kind: 'next_catalog_item', label: nextLbl, prevActive: activeKey }});
                }}

                return JSON.stringify({{ moved: false, kind: 'all_done', label: '目录中已无未完成任务点', prevActive: activeKey }});
            }}

            // 3. 无目录树时的兜底：点击“下一节”按钮
            const nextBtn = findNextSectionButton();
            if (nextBtn) {{
                nextBtn.scrollIntoView({{ block: 'center', behavior: 'instant' }});
                nextBtn.click();
                return JSON.stringify({{ moved: true, kind: 'next_button', label: '下一节', prevActive: activeKey }});
            }}

            return JSON.stringify({{ moved: false, kind: 'all_done', label: '未找到更多任务点', prevActive: activeKey }});
        }} catch (e) {{
            return JSON.stringify({{ moved: false, kind: 'error', label: String(e) }});
        }}
    }})();
    """


def build_try_open_full_preview_js() -> str:
    """In Exam/Homework mode, detect and click Chaoxing's '整卷预览 / 全卷预览' button if available."""
    return r"""
    (function() {
        try {
            const wins = [];
            const queue = [{ win: window, depth: 0 }];
            const seen = new Set([window]);
            while (queue.length > 0) {
                const cur = queue.shift();
                wins.push(cur.win);
                if (cur.depth >= 4) continue;
                try {
                    for (const f of Array.from(cur.win.document.querySelectorAll('iframe, frame'))) {
                        try {
                            const cw = f.contentWindow;
                            if (!cw || seen.has(cw)) continue;
                            void cw.document.documentElement;
                            seen.add(cw);
                            queue.push({ win: cw, depth: cur.depth + 1 });
                        } catch (e) {}
                    }
                } catch (e) {}
            }

            const isVis = (el, w) => {
                if (!el) return false;
                try {
                    const st = w.getComputedStyle(el);
                    if (!st || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                } catch (e) {
                    return false;
                }
            };
            const getText = el => (el.innerText || el.textContent || el.value || '').trim().replace(/\s+/g, '');

            // 已处于整卷预览页（URL 明确包含 wholepage/preview，或页面已有“返回逐题/单题模式”提示）
            for (const w of wins) {
                const href = ((w.location && w.location.href) || '').toLowerCase();
                if (href.includes('wholepage') || href.includes('testpreview') || href.includes('preview=1')) {
                    return JSON.stringify({ found: false, alreadyFull: true, label: '已在全卷预览页面' });
                }
            }

            const previewSelectors = [
                '.fullPrevBtn a',
                '.fullPrevBtn',
                'a[onclick*="topreview"]',
                'a[onclick*="toPreview"]',
                'a[onclick*="wholePage"]',
                'a[onclick*="wholepage"]',
                'a[onclick*="allQuestion"]',
                'button[onclick*="topreview"]',
                'button[onclick*="wholePage"]',
                '#previewBtn',
                '.wholePageBtn',
                '.exam-preview',
                'a.completeBtn'
            ];
            const previewKeywords = ['整卷浏览', '整卷预览', '全卷预览', '整页预览', '查看整卷', '预览整卷', '整卷作答', '显示全部题目', '整卷模式'];
            const forbidden = ['交卷', '提交', '退出', '返回', '保存', '暂存', '取消'];

            const isGoodPreviewBtn = (el, w) => {
                if (!isVis(el, w)) return false;
                const t = getText(el);
                if (!t || t.length > 18) return false;
                if (forbidden.some(bad => t.includes(bad))) return false;
                if (previewKeywords.some(k => t.includes(k))) return true;
                const oc = (el.getAttribute('onclick') || '').toLowerCase();
                return (oc.includes('topreview') || oc.includes('wholepage')) && t.includes('预览');
            };

            for (const w of wins) {
                const d = w.document;
                for (const sel of previewSelectors) {
                    const list = Array.from(d.querySelectorAll(sel));
                    for (const el of list) {
                        if (isGoodPreviewBtn(el, w)) {
                            const lbl = getText(el);
                            try { w.confirm = () => true; } catch (e) {}
                            el.scrollIntoView({ block: 'center', behavior: 'instant' });
                            el.click();
                            return JSON.stringify({ found: true, clicked: true, label: lbl });
                        }
                    }
                }
                const allClickable = Array.from(d.querySelectorAll('a, button, span[onclick], div[onclick], input[type="button"]'));
                for (const el of allClickable) {
                    if (isGoodPreviewBtn(el, w)) {
                        const lbl = getText(el);
                        try { w.confirm = () => true; } catch (e) {}
                        el.scrollIntoView({ block: 'center', behavior: 'instant' });
                        el.click();
                        return JSON.stringify({ found: true, clicked: true, label: lbl });
                    }
                }
            }
            return JSON.stringify({ found: false, clicked: false });
        } catch (e) {
            return JSON.stringify({ found: false, clicked: false, error: String(e) });
        }
    })();
    """


def build_get_exam_total_count_js() -> str:
    """Detect total question count on single-question paged exam/homework pages (e.g. '1/25' header or answer sheet)."""
    return r"""
    (function() {
        try {
            const wins = [];
            const queue = [{ win: window, depth: 0 }];
            const seen = new Set([window]);
            while (queue.length > 0) {
                const cur = queue.shift();
                wins.push(cur.win);
                if (cur.depth >= 4) continue;
                try {
                    for (const f of Array.from(cur.win.document.querySelectorAll('iframe, frame'))) {
                        try {
                            const cw = f.contentWindow;
                            if (!cw || seen.has(cw)) continue;
                            void cw.document.documentElement;
                            seen.add(cw);
                            queue.push({ win: cw, depth: cur.depth + 1 });
                        } catch (e) {}
                    }
                } catch (e) {}
            }

            let bestTotal = 0;
            for (const w of wins) {
                const d = w.document;
                if (!d || !d.body) continue;

                // 1. 手机版顶部进度如 "1/25"（最直接准确）
                try {
                    const headerEls = Array.from(d.querySelectorAll('span, div, p, em, i, b, h1, h2, h3'));
                    for (const el of headerEls) {
                        if (el.children && el.children.length > 2) continue;
                        const t = (el.innerText || el.textContent || '').trim();
                        if (!t || t.length > 14) continue;
                        const m = t.match(/^(\d{1,3})\s*\/\s*(\d{1,3})$/);
                        if (m) {
                            const curNum = parseInt(m[1], 10);
                            const totNum = parseInt(m[2], 10);
                            if (totNum >= 2 && totNum <= 300 && curNum >= 1 && curNum <= totNum) {
                                const r = el.getBoundingClientRect();
                                if (r.width > 0 && r.height > 0 && r.top < 260) {
                                    return JSON.stringify({ ok: true, total: totNum, source: 'header_ratio' });
                                }
                                if (totNum > bestTotal) bestTotal = totNum;
                            }
                        }
                    }
                } catch (e) {}

                // 2. 答题卡题号总数
                try {
                    const sheetSels = [
                        '.topicNumber_list li',
                        '.answerSheet a',
                        '.card_num a',
                        '.sheet_num li',
                        '.sheetNum li',
                        '.question_num li',
                        '[onclick*="skipQuestion"]',
                        '[onclick*="jumpTo"]'
                    ];
                    for (const sel of sheetSels) {
                        const items = d.querySelectorAll(sel);
                        if (items.length >= 2 && items.length <= 300 && items.length > bestTotal) {
                            bestTotal = items.length;
                        }
                    }
                } catch (e) {}

                // 3. 隐藏表单字段
                try {
                    const inpSels = [
                        'input[name="questionCount"]',
                        'input[name="totalCount"]',
                        'input[name="allQuestionCount"]',
                        'input[id="questionCount"]',
                        'input[id="totalQuestionCount"]'
                    ];
                    for (const sel of inpSels) {
                        const inp = d.querySelector(sel);
                        if (inp && inp.value) {
                            const v = parseInt(String(inp.value).trim(), 10);
                            if (v >= 2 && v <= 300 && v > bestTotal) bestTotal = v;
                        }
                    }
                } catch (e) {}
            }
            return JSON.stringify({ ok: bestTotal > 0, total: bestTotal });
        } catch (e) {
            return JSON.stringify({ ok: false, total: 0 });
        }
    })();
    """


def build_next_question_js(click: bool = True) -> str:
    """Detect (and optionally click) Chaoxing's '下一题' button in single-question exam/homework mode."""
    click_flag = "true" if click else "false"
    return f"""
    (function() {{
        try {{
            const doClick = {click_flag};
            const wins = [];
            const queue = [{{ win: window, depth: 0 }}];
            const seen = new Set([window]);
            while (queue.length > 0) {{
                const cur = queue.shift();
                wins.push(cur.win);
                if (cur.depth >= 4) continue;
                try {{
                    for (const f of Array.from(cur.win.document.querySelectorAll('iframe, frame'))) {{
                        try {{
                            const cw = f.contentWindow;
                            if (!cw || seen.has(cw)) continue;
                            void cw.document.documentElement;
                            seen.add(cw);
                            queue.push({{ win: cw, depth: cur.depth + 1 }});
                        }} catch (e) {{}}
                    }}
                }} catch (e) {{}}
            }}

            const isVis = (el, w) => {{
                if (!el) return false;
                try {{
                    const st = w.getComputedStyle(el);
                    if (!st || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0 || st.pointerEvents === 'none') return false;
                    const cls = String(el.className || '').toLowerCase();
                    if (el.disabled || /(?:^|\\s|_|-)(disabled|disable|gray|grey|forbid|noclick|unclick)(?:$|\\s|_|-)/.test(cls)) return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                }} catch (e) {{
                    return false;
                }}
            }};
            const getText = el => (el.innerText || el.textContent || el.value || '').trim().replace(/\\s+/g, '');

            const prioritySelectors = [
                'a[onclick*="getTheNextQuestion(1)"]',
                'a[onclick*="getTheNextQuestion( 1"]',
                'a[onclick*="nextQuestion"]',
                'button[onclick*="getTheNextQuestion(1)"]',
                'button[onclick*="nextQuestion"]',
                '#nextQuestion',
                '.nextDiv a',
                'a.nextDiv',
                '.nextDiv'
            ];
            const forbidden = ['上一题', '上一页', '交卷', '提交', '保存', '暂存', '预览', '返回'];

            const matchNext = (el, w) => {{
                if (!isVis(el, w)) return false;
                const t = getText(el);
                if (t && forbidden.some(bad => t.includes(bad))) return false;
                if (t === '下一题' || t === '下一页' || t === '下一道' || t === '下一题>' || t === '下一题»') return true;
                const oc = (el.getAttribute('onclick') || '').toLowerCase();
                return (oc.includes('getthenextquestion(1)') || oc.includes('nextquestion')) && (!t || t.includes('下一'));
            }};

            for (const w of wins) {{
                const d = w.document;
                for (const sel of prioritySelectors) {{
                    for (const el of Array.from(d.querySelectorAll(sel))) {{
                        if (matchNext(el, w)) {{
                            const lbl = getText(el) || '下一题';
                            if (doClick) {{
                                el.scrollIntoView({{ block: 'center', behavior: 'instant' }});
                                el.click();
                            }}
                            return JSON.stringify({{ found: true, clicked: doClick, label: lbl }});
                        }}
                    }}
                }}
                const allBtns = Array.from(d.querySelectorAll('a, button, input[type="button"], span[onclick], div[onclick]'));
                for (const el of allBtns) {{
                    if (matchNext(el, w)) {{
                        const lbl = getText(el) || '下一题';
                        if (doClick) {{
                            el.scrollIntoView({{ block: 'center', behavior: 'instant' }});
                            el.click();
                        }}
                        return JSON.stringify({{ found: true, clicked: doClick, label: lbl }});
                    }}
                }}
            }}
            return JSON.stringify({{ found: false, clicked: false }});
        }} catch (e) {{
            return JSON.stringify({{ found: false, clicked: false, error: String(e) }});
        }}
    }})();
    """


def build_prev_question_js(click: bool = True) -> str:
    """Detect (and optionally click) Chaoxing's '上一题' button in single-question exam/homework mode."""
    click_flag = "true" if click else "false"
    return f"""
    (function() {{
        try {{
            const doClick = {click_flag};
            const wins = [];
            const queue = [{{ win: window, depth: 0 }}];
            const seen = new Set([window]);
            while (queue.length > 0) {{
                const cur = queue.shift();
                wins.push(cur.win);
                if (cur.depth >= 4) continue;
                try {{
                    for (const f of Array.from(cur.win.document.querySelectorAll('iframe, frame'))) {{
                        try {{
                            const cw = f.contentWindow;
                            if (!cw || seen.has(cw)) continue;
                            void cw.document.documentElement;
                            seen.add(cw);
                            queue.push({{ win: cw, depth: cur.depth + 1 }});
                        }} catch (e) {{}}
                    }}
                }} catch (e) {{}}
            }}

            const isVis = (el, w) => {{
                if (!el) return false;
                try {{
                    const st = w.getComputedStyle(el);
                    if (!st || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0 || st.pointerEvents === 'none') return false;
                    const cls = String(el.className || '').toLowerCase();
                    if (el.disabled || /(?:^|\\s|_|-)(disabled|disable|gray|grey|forbid|noclick|unclick)(?:$|\\s|_|-)/.test(cls)) return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                }} catch (e) {{
                    return false;
                }}
            }};
            const getText = el => (el.innerText || el.textContent || el.value || '').trim().replace(/\\s+/g, '');

            const prioritySelectors = [
                'a[onclick*="getTheNextQuestion(-1)"]',
                'a[onclick*="getTheNextQuestion( -1"]',
                'a[onclick*="prevQuestion"]',
                'a[onclick*="lastQuestion"]',
                'button[onclick*="getTheNextQuestion(-1)"]',
                '#prevQuestion',
                '.prevDiv a',
                'a.prevDiv',
                '.prevDiv'
            ];
            const forbidden = ['下一题', '下一页', '交卷', '提交', '保存', '暂存', '预览', '返回'];

            const matchPrev = (el, w) => {{
                if (!isVis(el, w)) return false;
                const t = getText(el);
                if (t && forbidden.some(bad => t.includes(bad))) return false;
                if (t === '上一题' || t === '上一页' || t === '上一道' || t === '<上一题' || t === '«上一题') return true;
                const oc = (el.getAttribute('onclick') || '').toLowerCase();
                return (oc.includes('getthenextquestion(-1)') || oc.includes('prevquestion')) && (!t || t.includes('上一'));
            }};

            for (const w of wins) {{
                const d = w.document;
                for (const sel of prioritySelectors) {{
                    for (const el of Array.from(d.querySelectorAll(sel))) {{
                        if (matchPrev(el, w)) {{
                            const lbl = getText(el) || '上一题';
                            if (doClick) {{
                                el.scrollIntoView({{ block: 'center', behavior: 'instant' }});
                                el.click();
                            }}
                            return JSON.stringify({{ found: true, clicked: doClick, label: lbl }});
                        }}
                    }}
                }}
                const allBtns = Array.from(d.querySelectorAll('a, button, input[type="button"], span[onclick], div[onclick]'));
                for (const el of allBtns) {{
                    if (matchPrev(el, w)) {{
                        const lbl = getText(el) || '上一题';
                        if (doClick) {{
                            el.scrollIntoView({{ block: 'center', behavior: 'instant' }});
                            el.click();
                        }}
                        return JSON.stringify({{ found: true, clicked: doClick, label: lbl }});
                    }}
                }}
            }}
            return JSON.stringify({{ found: false, clicked: false }});
        }} catch (e) {{
            return JSON.stringify({{ found: false, clicked: false, error: String(e) }});
        }}
    }})();
    """


def build_collapse_answer_sheet_js() -> str:
    """Auto-collapse Chaoxing's right-side floating answer card (答题卡) so it NEVER blocks options or formulas."""
    return r"""
    (function() {
        try {
            const wins = [];
            const queue = [{ win: window, depth: 0 }];
            const seen = new Set([window]);
            while (queue.length > 0) {
                const cur = queue.shift();
                wins.push(cur.win);
                if (cur.depth >= 4) continue;
                try {
                    for (const f of Array.from(cur.win.document.querySelectorAll('iframe, frame'))) {
                        try {
                            const cw = f.contentWindow;
                            if (!cw || seen.has(cw)) continue;
                            void cw.document.documentElement;
                            seen.add(cw);
                            queue.push({ win: cw, depth: cur.depth + 1 });
                        } catch (e) {}
                    }
                } catch (e) {}
            }

            const isVis = (el, w) => {
                if (!el) return false;
                try {
                    const st = w.getComputedStyle(el);
                    if (!st || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                } catch (e) {
                    return false;
                }
            };

            let collapsedAny = false;
            let method = '';

            for (const w of wins) {
                const d = w.document;
                const vw = w.innerWidth || d.documentElement.clientWidth || 1000;
                const href = String((w.location && w.location.href) || '').toLowerCase();

                // 移动端（isphone=true / 窄屏抽屉式答题卡）没有常驻右侧栏，禁止误隐藏 .answerIcon 或抽屉容器
                const hasDesktopRightCard = !!(d.querySelector('.fanyaMarking_right, .marking_right'));
                if (!hasDesktopRightCard && (href.includes('isphone=true') || vw < 720 || d.querySelector('.answerIcon, .answerSheetBox'))) {
                    continue;
                }

                // 1. 定位右侧答题卡容器
                const knownPanels = [
                    '.fanyaMarking_right',
                    '.marking_right',
                    '.answerSheet',
                    '.answer_sheet',
                    '#rightCard',
                    '.rightCard',
                    '.topicNumber',
                    '.examRight',
                    '.right_side',
                    '.sheet_box'
                ];
                let panel = null;
                for (const sel of knownPanels) {
                    const cand = d.querySelector(sel);
                    if (cand && isVis(cand, w)) {
                        const r = cand.getBoundingClientRect();
                        if (r.width >= 100 && r.right >= vw * 0.55) {
                            panel = cand;
                            break;
                        }
                    }
                }

                // 兜底：按内容特征（当前题目/已作答/只看已标记/答题卡）及右侧定位查找答题卡容器
                if (!panel) {
                    const cands = Array.from(d.querySelectorAll('div, aside, section')).filter(el => {
                        if (!isVis(el, w)) return false;
                        const r = el.getBoundingClientRect();
                        if (r.width < 120 || r.width > vw * 0.65 || r.height < 180) return false;
                        if (r.left < vw * 0.42 || r.right < vw * 0.72) return false;
                        const t = (el.innerText || '');
                        return (t.includes('当前题目') && t.includes('已作答'))
                            || (t.includes('只看已标记') && t.includes('已标记'))
                            || (t.includes('答题卡') && el.querySelectorAll('a, li, span').length >= 3);
                    });
                    // 选包含该特征的最窄外层面板（避免选到整个 body wrapper）
                    cands.sort((a, b) => a.getBoundingClientRect().width - b.getBoundingClientRect().width);
                    if (cands.length > 0) panel = cands[0];
                }

                if (panel) {
                    const pRect = panel.getBoundingClientRect();

                    // 2. 优先查找并点击学习通原生的“收起答题卡（>）”按钮
                    const toggleSelectors = [
                        '.fanyaMarking_right .arrow',
                        '.fanyaMarking_right .switchBtn',
                        '.fanyaMarking_right .packUp',
                        '.fanyaMarking_right .shrinkBtn',
                        '.marking_right .arrow',
                        '.right_arrow',
                        '.packUp',
                        '.shrinkBtn',
                        '.switchBtn',
                        '.toggleCard',
                        '.closeCard',
                        '[class*="packUp"]',
                        '[class*="shrink"]',
                        '[class*="collapse"]',
                        '[class*="arrowRight"]',
                        '[class*="arrow-right"]',
                        '[title*="收起"]'
                    ];
                    let toggleBtn = null;
                    for (const sel of toggleSelectors) {
                        const nodes = Array.from(d.querySelectorAll(sel));
                        for (const btn of nodes) {
                            if (!isVis(btn, w)) continue;
                            const br = btn.getBoundingClientRect();
                            if (br.width <= 60 && br.height <= 90 && Math.abs(br.left - pRect.left) <= 70) {
                                toggleBtn = btn;
                                break;
                            }
                        }
                        if (toggleBtn) break;
                    }

                    // 几何位置兜底：查找紧贴答题卡左边缘（pRect.left ± 45px）的小型可点击“>”箭头按钮
                    if (!toggleBtn) {
                        const smallEls = Array.from(d.querySelectorAll('a, button, div, span, i')).filter(el => {
                            if (!isVis(el, w) || el === panel) return false;
                            const r = el.getBoundingClientRect();
                            if (r.width < 12 || r.width > 54 || r.height < 16 || r.height > 88) return false;
                            if (Math.abs(r.right - pRect.left) > 40 && Math.abs(r.left - pRect.left) > 40) return false;
                            const txt = (el.innerText || '').trim();
                            const cls = (el.className || '').toString().toLowerCase();
                            const hasArrow = txt === '>' || txt === '›' || txt === '»'
                                || cls.includes('arrow') || cls.includes('right') || cls.includes('toggle')
                                || cls.includes('switch') || cls.includes('fold') || cls.includes('open')
                                || cls.includes('close') || !!el.querySelector('i, svg, img');
                            const st = w.getComputedStyle(el);
                            return hasArrow && (st.cursor === 'pointer' || el.tagName === 'A' || el.tagName === 'BUTTON' || el.onclick || el.getAttribute('onclick'));
                        });
                        if (smallEls.length > 0) {
                            smallEls.sort((a, b) => Math.abs(a.getBoundingClientRect().right - pRect.left) - Math.abs(b.getBoundingClientRect().right - pRect.left));
                            toggleBtn = smallEls[0];
                        }
                    }

                    if (toggleBtn) {
                        try {
                            toggleBtn.click();
                            toggleBtn.setAttribute('data-neo-native-collapsed', '1');
                            collapsedAny = true;
                            method = 'native_click';
                        } catch (e) {}
                    }

                    // 3. 检查点击后答题卡是否仍处于展开且遮挡题目的状态；若是，则用无损样式将其隐藏并拓宽左侧答题区
                    const afterRect = panel.getBoundingClientRect();
                    const stillExpanded = isVis(panel, w) && afterRect.width >= 100 && afterRect.left < vw - 40;
                    if (stillExpanded) {
                        if (toggleBtn) toggleBtn.removeAttribute('data-neo-native-collapsed');
                        panel.setAttribute('data-neo-sheet-collapsed', '1');
                        panel.style.setProperty('display', 'none', 'important');
                        if (toggleBtn && toggleBtn !== panel) {
                            try {
                                toggleBtn.setAttribute('data-neo-toggle-hidden', '1');
                                toggleBtn.style.setProperty('display', 'none', 'important');
                            } catch (e) {}
                        }
                        // 同步释放左侧题目容器的右侧留白/宽度限制，让长公式与选项完整显示
                        const leftContainers = d.querySelectorAll('.fanyaMarking_left, .marking_left, .mark_table, .exam_main, .left_side, .questionLi');
                        leftContainers.forEach(lc => {
                            try {
                                const st = w.getComputedStyle(lc);
                                let touched = false;
                                if (parseFloat(st.marginRight) > 80) { lc.style.setProperty('margin-right', '16px', 'important'); touched = true; }
                                if (parseFloat(st.paddingRight) > 80) { lc.style.setProperty('padding-right', '16px', 'important'); touched = true; }
                                if (lc.classList.contains('fanyaMarking_left') || lc.classList.contains('marking_left')) {
                                    lc.style.setProperty('width', 'calc(100% - 24px)', 'important');
                                    lc.style.setProperty('max-width', '100%', 'important');
                                    touched = true;
                                }
                                if (touched) lc.setAttribute('data-neo-left-expanded', '1');
                            } catch (e) {}
                        });
                        collapsedAny = true;
                        method = method ? (method + '+css') : 'css_hide';
                    }
                }

                // 4. 收起左侧独立的计时/考试信息侧边栏（防止窄屏笔记本上挤压或遮挡题目与选项，绝不误伤题目容器）
                const containsQuestion = el => !!(
                    el.querySelector('.questionLi, .TiMu, .singleQuesId, .answerBg, .stem_answer, .mark_table')
                    || el.closest('.questionLi, .TiMu')
                );
                const leftSideSelectors = [
                    '.fanyaMarking_left_box',
                    '.exam_left',
                    '.left_side',
                    '.time_box',
                    '.timeWrap',
                    '.examTime',
                    '.countDown',
                    '.countdown',
                    '.leftCard',
                    '.left_card',
                    '#leftCard',
                    '.marking_left_side',
                    '.examLeft',
                    '.side_left',
                    '.exam_info',
                    '.leftMenu',
                    '.left_nav',
                    '.topicNumber_left'
                ];
                let leftPanel = null;
                for (const sel of leftSideSelectors) {
                    const cand = d.querySelector(sel);
                    if (!cand || cand === panel || !isVis(cand, w) || containsQuestion(cand)) continue;
                    const r = cand.getBoundingClientRect();
                    if (r.width >= 80 && r.width <= vw * 0.48 && r.left <= vw * 0.25 && r.height >= 70) {
                        leftPanel = cand;
                        break;
                    }
                }
                if (!leftPanel) {
                    const leftCands = Array.from(d.querySelectorAll('div, aside, section')).filter(el => {
                        if (!isVis(el, w) || el === panel || containsQuestion(el)) return false;
                        const r = el.getBoundingClientRect();
                        if (r.width < 90 || r.width > vw * 0.45 || r.height < 90) return false;
                        if (r.left > vw * 0.20 || r.right > vw * 0.55) return false;
                        const t = (el.innerText || '');
                        return t.includes('剩余时间')
                            || t.includes('考试时间')
                            || t.includes('倒计时')
                            || t.includes('已用时间')
                            || (t.includes('答题卡') && el.querySelectorAll('a, li, span').length >= 3)
                            || (/\d{1,2}\s*:\s*\d{2}\s*:\s*\d{2}/.test(t) && r.height >= 120);
                    });
                    // 选包含该特征的最外层侧边栏（宽度不超过半屏且不含题目），避免只藏掉内部文字留白框
                    leftCands.sort((a, b) => {
                        const ra = a.getBoundingClientRect();
                        const rb = b.getBoundingClientRect();
                        return (rb.width * rb.height) - (ra.width * ra.height);
                    });
                    if (leftCands.length > 0) leftPanel = leftCands[0];
                }
                if (leftPanel) {
                    leftPanel.setAttribute('data-neo-sheet-collapsed', '1');
                    leftPanel.style.setProperty('display', 'none', 'important');
                    const mainContainers = d.querySelectorAll('.fanyaMarking_left, .marking_left, .mark_table, .exam_main, .right_main, .main_content, .question_wrap, .exam_content, .padBom50');
                    mainContainers.forEach(mc => {
                        try {
                            const st = w.getComputedStyle(mc);
                            let touched = false;
                            if (parseFloat(st.marginLeft) > 80) { mc.style.setProperty('margin-left', '16px', 'important'); touched = true; }
                            if (parseFloat(st.paddingLeft) > 80) { mc.style.setProperty('padding-left', '16px', 'important'); touched = true; }
                            if (mc.classList.contains('fanyaMarking_left') || mc.classList.contains('marking_left') || mc.classList.contains('mark_table')) {
                                mc.style.setProperty('width', 'calc(100% - 24px)', 'important');
                                mc.style.setProperty('max-width', '100%', 'important');
                                touched = true;
                            }
                            if (touched) mc.setAttribute('data-neo-left-expanded', '1');
                        } catch (e) {}
                    });
                    collapsedAny = true;
                    method = method ? (method + '+left_hide') : 'left_hide';
                }
            }

            return JSON.stringify({ ok: true, collapsed: collapsedAny, method: method });
        } catch (e) {
            return JSON.stringify({ ok: false, collapsed: false, error: String(e) });
        }
    })();
    """


def build_restore_answer_sheet_js() -> str:
    """Restore the right-side answer card if it was collapsed during question scanning/screenshotting."""
    return r"""
    (function() {
        try {
            const wins = [];
            const queue = [{ win: window, depth: 0 }];
            const seen = new Set([window]);
            while (queue.length > 0) {
                const cur = queue.shift();
                wins.push(cur.win);
                if (cur.depth >= 4) continue;
                try {
                    for (const f of Array.from(cur.win.document.querySelectorAll('iframe, frame'))) {
                        try {
                            const cw = f.contentWindow;
                            if (!cw || seen.has(cw)) continue;
                            void cw.document.documentElement;
                            seen.add(cw);
                            queue.push({ win: cw, depth: cur.depth + 1 });
                        } catch (e) {}
                    }
                } catch (e) {}
            }

            let restored = false;
            for (const w of wins) {
                const d = w.document;
                const hiddenPanels = Array.from(d.querySelectorAll('[data-neo-sheet-collapsed="1"]'));
                for (const p of hiddenPanels) {
                    p.style.removeProperty('display');
                    p.removeAttribute('data-neo-sheet-collapsed');
                    restored = true;
                }
                const hiddenOccluders = Array.from(d.querySelectorAll('[data-neo-occluder-hidden="1"]'));
                for (const oc of hiddenOccluders) {
                    oc.style.removeProperty('display');
                    oc.removeAttribute('data-neo-occluder-hidden');
                    restored = true;
                }
                const hiddenToggles = Array.from(d.querySelectorAll('[data-neo-toggle-hidden="1"]'));
                for (const t of hiddenToggles) {
                    t.style.removeProperty('display');
                    t.removeAttribute('data-neo-toggle-hidden');
                }
                const fittedNodes = Array.from(d.querySelectorAll('[data-neo-fit-orig]'));
                for (const fn of fittedNodes) {
                    const orig = fn.getAttribute('data-neo-fit-orig');
                    if (orig) fn.setAttribute('style', orig);
                    else fn.removeAttribute('style');
                    fn.removeAttribute('data-neo-fit-orig');
                    fn.removeAttribute('data-neo-fit-scaled');
                }
                const expandedLeft = Array.from(d.querySelectorAll('[data-neo-left-expanded="1"]'));
                for (const lc of expandedLeft) {
                    lc.style.removeProperty('margin-left');
                    lc.style.removeProperty('padding-left');
                    lc.style.removeProperty('margin-right');
                    lc.style.removeProperty('padding-right');
                    lc.style.removeProperty('width');
                    lc.style.removeProperty('max-width');
                    lc.removeAttribute('data-neo-left-expanded');
                }
                // 若此前通过点击原生“>”按钮收起了答题卡，再点一次恢复展开
                const clickedToggles = Array.from(d.querySelectorAll('[data-neo-native-collapsed="1"]'));
                for (const btn of clickedToggles) {
                    btn.removeAttribute('data-neo-native-collapsed');
                    try { btn.click(); restored = true; } catch (e) {}
                }
            }
            return JSON.stringify({ ok: true, restored: restored });
        } catch (e) {
            return JSON.stringify({ ok: false, error: String(e) });
        }
    })();
    """


def build_open_answer_sheet_js() -> str:
    """Open Chaoxing's mobile/desktop '答题卡' drawer/modal/page so question number buttons and full-preview entry become accessible."""
    return r"""
    (function() {
        try {
            const wins = [];
            const queue = [{ win: window, depth: 0 }];
            const seen = new Set([window]);
            while (queue.length > 0) {
                const cur = queue.shift();
                wins.push(cur.win);
                if (cur.depth >= 4) continue;
                try {
                    for (const f of Array.from(cur.win.document.querySelectorAll('iframe, frame'))) {
                        try {
                            const cw = f.contentWindow;
                            if (!cw || seen.has(cw)) continue;
                            void cw.document.documentElement;
                            seen.add(cw);
                            queue.push({ win: cw, depth: cur.depth + 1 });
                        } catch (e) {}
                    }
                } catch (e) {}
            }

            const isVis = (el, w) => {
                if (!el) return false;
                try {
                    const st = w.getComputedStyle(el);
                    if (!st || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                } catch (e) {
                    return false;
                }
            };
            const getText = el => (el.innerText || el.textContent || el.value || '').trim().replace(/\s+/g, '');

            const prioritySelectors = [
                '.answerIcon',
                '[class*="answerIcon"]',
                'a[onclick*="answerCard"]',
                'a[onclick*="answerSheet"]',
                'a[onclick*="showCard"]',
                'a[onclick*="openCard"]',
                'a[onclick*="toCard"]',
                'button[onclick*="answerCard"]',
                'button[onclick*="answerSheet"]',
                'span[onclick*="answerCard"]',
                'div[onclick*="answerCard"]',
                '#answerCard',
                '.answerCardBtn',
                '.answer_card_btn',
                '.cardBtn',
                '.topicCardBtn',
                '.sheetBtn'
            ];

            for (const w of wins) {
                const d = w.document;
                // 0. If Chaoxing mobile's answerSheetBox is already open & visible, do NOT toggle it closed!
                const openBox = d.querySelector('.answerSheetBox');
                if (openBox && isVis(openBox, w)) {
                    return JSON.stringify({ clicked: true, label: '答题卡(已展开)', via: 'already-open' });
                }
                // 1. Direct selector match (Chaoxing mobile uses <div class="answerIcon">)
                for (const sel of prioritySelectors) {
                    const els = Array.from(d.querySelectorAll(sel));
                    for (const el of els) {
                        if (!isVis(el, w)) continue;
                        el.click();
                        return JSON.stringify({ clicked: true, label: getText(el) || sel, via: sel });
                    }
                }
                // 2. Visible clickable element whose text is "答题卡"
                const clickables = Array.from(d.querySelectorAll('a, button, span, div, li, p'));
                for (const el of clickables) {
                    if (!isVis(el, w)) continue;
                    const t = getText(el);
                    if (t === '答题卡' || t === '题目列表' || t === '题卡') {
                        const target = el.closest('.answerIcon, a, button, [onclick]') || el;
                        target.click();
                        return JSON.stringify({ clicked: true, label: t, via: 'text-exact' });
                    }
                }
                // 3. Mobile header/footer icon button containing "答题卡"
                for (const el of clickables) {
                    if (!isVis(el, w)) continue;
                    const t = getText(el);
                    if (t.length <= 10 && (t.includes('答题卡') || t.includes('题卡'))) {
                        const target = el.closest('.answerIcon, a, button, [onclick]') || el;
                        target.click();
                        return JSON.stringify({ clicked: true, label: t, via: 'text-fuzzy' });
                    }
                }
            }
            return JSON.stringify({ clicked: false });
        } catch (e) {
            return JSON.stringify({ clicked: false, error: String(e) });
        }
    })();
    """


def build_jump_to_question_js(target_index: int) -> str:
    """Jump directly to the Nth question (0-based) via Chaoxing's answer-sheet question number buttons."""
    return f"""
    (function() {{
        try {{
            const targetIdx = {int(target_index)};
            const targetLabel = String(targetIdx + 1);
            const wins = [];
            const queue = [{{ win: window, depth: 0 }}];
            const seen = new Set([window]);
            while (queue.length > 0) {{
                const cur = queue.shift();
                wins.push(cur.win);
                if (cur.depth >= 4) continue;
                try {{
                    for (const f of Array.from(cur.win.document.querySelectorAll('iframe, frame'))) {{
                        try {{
                            const cw = f.contentWindow;
                            if (!cw || seen.has(cw)) continue;
                            void cw.document.documentElement;
                            seen.add(cw);
                            queue.push({{ win: cw, depth: cur.depth + 1 }});
                        }} catch (e) {{}}
                    }}
                }} catch (e) {{}}
            }}

            const selectors = [
                '.answerSheetBox li.nav-revise a',
                'li.nav-revise a',
                '.answerSheetBox a',
                '.topicNumber_list li',
                '.topicNumber_list a',
                '.fanyaMarking_right .topicNumber_list li',
                '.fanyaMarking_right a[onclick*="getTheNextQuestion"]',
                '.fanyaMarking_right li[onclick]',
                '.fanyaMarking_right span[data]',
                '.answerSheet li[onclick], .answerSheet a[onclick], .answerSheet li, .answerSheet a',
                '.answerCard li, .answerCard a, .answer_card li, .answer_card a',
                '.card_list li, .card_list a, .numberCard li, .numberCard a',
                '.topic_list li, .topic_list a, .question_card li, .question_card a',
                'a[onclick*="getTheNextQuestion"], li[onclick*="getTheNextQuestion"], span[onclick*="getTheNextQuestion"]',
                '[data-neo-sheet-collapsed="1"] li, [data-neo-sheet-collapsed="1"] a'
            ];

            const isVis = (el, w) => {{
                if (!el) return false;
                try {{
                    const st = w.getComputedStyle(el);
                    if (!st || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                }} catch (e) {{
                    return false;
                }}
            }};

            for (const w of wins) {{
                const d = w.document;
                // 1. Priority known selectors
                for (const sel of selectors) {{
                    const raw = Array.from(d.querySelectorAll(sel));
                    const numBtns = raw.filter(el => {{
                        const t = (el.innerText || el.textContent || '').trim();
                        return /^\\d{{1,3}}$/.test(t);
                    }});
                    if (numBtns.length === 0) continue;
                    // Prefer exact question number match (1-based) first, then positional index
                    const exactBtn = numBtns.find(el => (el.innerText || el.textContent || '').trim() === targetLabel);
                    const btn = exactBtn || (numBtns.length > targetIdx ? numBtns[targetIdx] : null);
                    if (btn) {{
                        const clickTarget = btn.querySelector('a, span[onclick]') || btn;
                        try {{ clickTarget.scrollIntoView({{ block: 'center', inline: 'center' }}); }} catch (e) {{}}
                        clickTarget.click();
                        return JSON.stringify({{ ok: true, total: numBtns.length, clickedIndex: targetIdx, via: sel }});
                    }}
                }}

                // 2. Universal visible answer-sheet grid detector (handles Chaoxing mobile drawers with any class name)
                const compactNums = [];
                const allCandidates = Array.from(d.querySelectorAll('a, li, span, div, button, dd, td, p'));
                for (const el of allCandidates) {{
                    if (!isVis(el, w)) continue;
                    // Only leaf-like nodes (avoid parent containers whose text concatenates multiple numbers)
                    if (el.children && el.children.length > 1) continue;
                    const t = (el.innerText || el.textContent || '').trim();
                    if (!/^\\d{{1,3}}$/.test(t)) continue;
                    const num = parseInt(t, 10);
                    if (num < 1 || num > 300) continue;
                    const r = el.getBoundingClientRect();
                    if (r.width >= 16 && r.width <= 110 && r.height >= 16 && r.height <= 110) {{
                        compactNums.push({{ el, num, r }});
                    }}
                }}
                // Verify we actually found a multi-question sheet (at least 4 distinct numbers including 1 and 2)
                const distinctNums = new Set(compactNums.map(x => x.num));
                if (distinctNums.size >= 4 && distinctNums.has(1) && distinctNums.has(2)) {{
                    const matches = compactNums.filter(x => x.num === (targetIdx + 1));
                    if (matches.length > 0) {{
                        // Prefer the deepest/most-interactive match (e.g. inside a visible modal/sheet overlay)
                        const chosen = matches[matches.length - 1].el;
                        const clickTarget = chosen.closest('a, button, li, [onclick]') || chosen;
                        try {{ clickTarget.scrollIntoView({{ block: 'center', inline: 'center' }}); }} catch (e) {{}}
                        clickTarget.click();
                        return JSON.stringify({{ ok: true, total: distinctNums.size, clickedIndex: targetIdx, via: 'visible-grid' }});
                    }}
                }}
            }}
            const describeEl = (el) => {{
                if (!el) return '';
                const tag = (el.tagName || '').toLowerCase();
                const cls = typeof el.className === 'string' ? el.className.trim().split(/\\s+/).slice(0, 3).join('.') : '';
                const oc = (el.getAttribute && el.getAttribute('onclick') || '').slice(0, 48);
                const p = el.parentElement;
                const pTag = p ? (p.tagName || '').toLowerCase() + (typeof p.className === 'string' && p.className.trim() ? '.' + p.className.trim().split(/\\s+/)[0] : '') : '';
                return `${{tag}}${{cls ? '.' + cls : ''}}(p=${{pTag}}${{oc ? ',oc=' + oc : ''}})`;
            }};
            const diagParts = [];
            try {{
                const d0 = document;
                const ai = d0.querySelector('.answerIcon');
                if (ai) diagParts.push('answerIcon=' + (ai.outerHTML || '').replace(/\\s+/g, ' ').slice(0, 120));
                const samples = [];
                for (const el of Array.from(d0.querySelectorAll('a, li, span, div, button, dd, td, p'))) {{
                    if (!isVis(el, window)) continue;
                    if (el.children && el.children.length > 1) continue;
                    const t = (el.innerText || el.textContent || '').trim();
                    if (t === '1' || t === '2' || t === targetLabel || t.includes('答题卡') || t.includes('整卷') || t.includes('交卷')) {{
                        samples.push(`${{t}}@${{describeEl(el)}}`);
                        if (samples.length >= 6) break;
                    }}
                }}
                if (samples.length) diagParts.push('vis=' + samples.join(' | '));
            }} catch (e) {{}}
            return JSON.stringify({{ ok: false, total: 0, diag: diagParts.join(' ; ').slice(0, 420) }});
        }} catch (e) {{
            return JSON.stringify({{ ok: false, error: String(e) }});
        }}
    }})();
    """


def build_exam_submit_js() -> str:
    """Click Chaoxing's Exam/Homework submit button (交卷 / 提交) after syncing all UEditors."""
    return r"""
    (function() {
        try {
            const wins = [];
            const queue = [{ win: window, depth: 0 }];
            const seen = new Set([window]);
            while (queue.length > 0) {
                const cur = queue.shift();
                wins.push(cur.win);
                if (cur.depth >= 4) continue;
                try {
                    for (const f of Array.from(cur.win.document.querySelectorAll('iframe, frame'))) {
                        try {
                            const cw = f.contentWindow;
                            if (!cw || seen.has(cw)) continue;
                            void cw.document.documentElement;
                            seen.add(cw);
                            queue.push({ win: cw, depth: cur.depth + 1 });
                        } catch (e) {}
                    }
                } catch (e) {}
            }

            // 同步所有可能存在的 UEditor 实例到隐藏表单并触发失焦保存
            for (const w of wins) {
                try {
                    if (w.UE && w.UE.instants) {
                        Object.values(w.UE.instants).forEach(ed => {
                            try {
                                if (!ed) return;
                                if (typeof ed.sync === 'function') ed.sync();
                                if (typeof ed.blur === 'function') ed.blur();
                                if (typeof ed.fireEvent === 'function') ed.fireEvent('blur');
                            } catch (e) {}
                        });
                    }
                    try { w.confirm = () => true; } catch (e) {}
                } catch (e) {}
            }

            const isVis = (el, w) => {
                if (!el) return false;
                try {
                    const st = w.getComputedStyle(el);
                    if (!st || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                } catch (e) {
                    return false;
                }
            };
            const getText = el => (el.innerText || el.textContent || el.value || '').trim().replace(/\s+/g, '');

            const prioritySelectors = [
                'a[onclick*="btnBlueSubmit"]',
                'a[onclick*="submitWork"]',
                'a[onclick*="toSubmit"]',
                'a[onclick*="submitExam"]',
                'a.completeBtn',
                'a.btnSubmit',
                'button.btnSubmit',
                '#submitBtn',
                'a.jb_btn',
                'a.Btn_blue_1'
            ];
            const exactTexts = new Set(['交卷', '提交', '提交试卷', '提交作业', '提交答卷', '确认交卷']);
            const forbidden = ['保存', '暂存', '预览', '返回', '取消', '上一题', '下一题'];

            const isGoodSubmit = (el, w) => {
                if (!isVis(el, w)) return false;
                const t = getText(el);
                if (!t || forbidden.some(b => t.includes(b))) return false;
                if (exactTexts.has(t)) return true;
                const oc = (el.getAttribute('onclick') || '').toLowerCase();
                return (oc.includes('submit') && !oc.includes('save')) && (t.includes('交卷') || t.includes('提交'));
            };

            for (const w of wins) {
                const d = w.document;
                for (const sel of prioritySelectors) {
                    for (const el of Array.from(d.querySelectorAll(sel))) {
                        if (isGoodSubmit(el, w)) {
                            el.scrollIntoView({ block: 'center', behavior: 'instant' });
                            el.click();
                            return JSON.stringify({ ok: true, message: `已点击提交按钮 [${getText(el)}]` });
                        }
                    }
                }
                for (const el of Array.from(d.querySelectorAll('a, button, input[type="button"], input[type="submit"], span[onclick]'))) {
                    if (isGoodSubmit(el, w)) {
                        el.scrollIntoView({ block: 'center', behavior: 'instant' });
                        el.click();
                        return JSON.stringify({ ok: true, message: `已点击提交按钮 [${getText(el)}]` });
                    }
                }
            }
            return JSON.stringify({ ok: false, message: '未在当前页面找到交卷/提交按钮' });
        } catch (e) {
            return JSON.stringify({ ok: false, message: String(e) });
        }
    })();
    """


def build_exam_submit_verify_js() -> str:
    """Verify whether Chaoxing exam submission actually succeeded, and dismiss blocking rejection alerts if failed."""
    return r"""
    (function() {
        try {
            const wins = [];
            const queue = [{ win: window, depth: 0 }];
            const seen = new Set([window]);
            while (queue.length > 0) {
                const cur = queue.shift();
                wins.push(cur.win);
                if (cur.depth >= 4) continue;
                try {
                    for (const f of Array.from(cur.win.document.querySelectorAll('iframe, frame'))) {
                        try {
                            const cw = f.contentWindow;
                            if (!cw || seen.has(cw)) continue;
                            void cw.document.documentElement;
                            seen.add(cw);
                            queue.push({ win: cw, depth: cur.depth + 1 });
                        } catch (e) {}
                    }
                } catch (e) {}
            }

            const isVis = (el, w) => {
                if (!el) return false;
                try {
                    const st = w.getComputedStyle(el);
                    if (!st || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                } catch (e) {
                    return false;
                }
            };
            const getText = el => (el.innerText || el.textContent || el.value || '').trim().replace(/\s+/g, ' ');

            // 1. 若出现图形验证码，交由人工处理
            for (const w of wins) {
                const capBtn = w.document.querySelector('a[onclick*="verifyCode"]');
                if (capBtn && isVis(capBtn, w)) {
                    return JSON.stringify({ submitted: false, need_captcha: true, reason: '提交触发了图形验证码，请人工完成验证' });
                }
            }

            // 2. 检测明确的交卷拒绝/失败提示弹窗或吐司（如“开考未满 X 分钟不能交卷”“网络异常”等）
            const failKeywords = [
                '不能交卷', '不允许交卷', '不可交卷', '无法交卷', '禁止交卷',
                '未满', '分钟后', '时间不足', '交卷失败', '提交失败',
                '网络异常', '网络错误', '稍后重试', '请稍后', '系统繁忙', '未到交卷时间'
            ];
            const popupSel = '.popDiv, .maskDiv, #confirmSubWin, #submitTest, .AlertCon, .wid440, .confirm_pop, .layui-layer, .toast, .tip, [id*="pop"], [class*="pop"], [class*="alert"], [class*="toast"], [class*="dialog"], [class*="modal"]';
            for (const w of wins) {
                const pops = Array.from(w.document.querySelectorAll(popupSel)).filter(p => isVis(p, w));
                for (const pop of pops) {
                    const pt = getText(pop);
                    if (!pt || pt.length > 400) continue;
                    if (failKeywords.some(k => pt.includes(k))) {
                        // 关闭提示框，方便 30 秒后再次点击交卷
                        const closeBtns = Array.from(pop.querySelectorAll('a, button, span[onclick], .popClose, .layui-layer-close'));
                        for (const cb of closeBtns) {
                            if (!isVis(cb, w)) continue;
                            const ct = getText(cb).replace(/\s+/g, '');
                            if (ct === '知道了' || ct === '我知道了' || ct === '确定' || ct === '关闭' || ct === '取消' || cb.classList.contains('popClose') || cb.classList.contains('layui-layer-close')) {
                                try { cb.click(); } catch (e) {}
                                break;
                            }
                        }
                        return JSON.stringify({ submitted: false, reason: pt.slice(0, 120) });
                    }
                }
            }

            // 3. 检测页面是否仍存在可见的“交卷/提交试卷”按钮
            const exactSubmitTexts = new Set(['交卷', '提交', '提交试卷', '提交作业', '提交答卷', '确认交卷']);
            const forbidden = ['保存', '暂存', '预览', '返回', '取消', '上一题', '下一题'];
            let stillHasSubmitBtn = false;
            for (const w of wins) {
                const btns = Array.from(w.document.querySelectorAll(
                    'a[onclick*="btnBlueSubmit"], a[onclick*="submitWork"], a[onclick*="toSubmit"], a[onclick*="submitExam"], a.completeBtn, a.btnSubmit, button.btnSubmit, #submitBtn, a.jb_btn, a.Btn_blue_1, a, button'
                ));
                for (const el of btns) {
                    if (!isVis(el, w)) continue;
                    const t = getText(el).replace(/\s+/g, '');
                    if (!t || forbidden.some(b => t.includes(b))) continue;
                    if (exactSubmitTexts.has(t)) {
                        stillHasSubmitBtn = true;
                        break;
                    }
                }
                if (stillHasSubmitBtn) break;
            }

            // 4. 检测明确的交卷成功文案或结果页特征
            const curUrl = (location.href || '').toLowerCase();
            const bodyText = getText(document.body || document.documentElement).slice(0, 3000);
            const successKeywords = ['交卷成功', '提交成功', '试卷已提交', '已交卷', '已完成考试', '等待老师批阅', '待批阅', '最终成绩', '查看详情'];
            const hasSuccessText = successKeywords.some(k => bodyText.includes(k));
            const isResultUrl = /\/(look|view|result|report|finish|score|exam\/index|mycourse)/i.test(curUrl) && !/doexam|reversion|starttest/i.test(curUrl);

            if (!stillHasSubmitBtn && (hasSuccessText || isResultUrl)) {
                return JSON.stringify({ submitted: true, message: hasSuccessText ? '页面已显示交卷成功状态' : '页面已跳转至交卷结果页' });
            }
            if (stillHasSubmitBtn) {
                return JSON.stringify({ submitted: false, reason: '仍停留在考试答题页（交卷按钮仍可见，未确认提交成功）' });
            }
            return JSON.stringify({ submitted: true, message: '交卷按钮已消失且无拦截提示，已判定交卷成功' });
        } catch (e) {
            return JSON.stringify({ submitted: false, reason: '校验交卷状态异常: ' + String(e) });
        }
    })();
    """


def build_exam_completion_check_js() -> str:
    """Check Chaoxing's answer sheet (if present) to see whether all exam questions are answered."""
    return r"""
    (function() {
        try {
            const sheetSelectors = [
                '#answerSheet .topicNumber_list li a',
                '#answerSheet .sheet_num a',
                '.topicNumber_list li a',
                '.answerSheet .num_list a',
                '.card_num a',
                '.questionNum a'
            ];
            let items = [];
            for (const sel of sheetSelectors) {
                const found = Array.from(document.querySelectorAll(sel)).filter(el => {
                    const t = (el.innerText || el.textContent || '').trim();
                    return /^\d+$/.test(t);
                });
                if (found.length > 0) {
                    items = found;
                    break;
                }
            }
            if (!items.length) {
                return JSON.stringify({ known: false, total: 0, answered: 0, unanswered: 0 });
            }
            const doneClasses = ['check_answer', 'blue', 'done', 'cur_done', 'answered', 'has_answer', 'complete', 'active_done'];
            let answered = 0;
            for (const el of items) {
                const cls = ((el.className || '') + ' ' + ((el.parentElement && el.parentElement.className) || '')).toLowerCase();
                if (doneClasses.some(k => cls.includes(k))) {
                    answered += 1;
                }
            }
            const total = items.length;
            const unanswered = Math.max(0, total - answered);
            return JSON.stringify({ known: true, total, answered, unanswered });
        } catch (e) {
            return JSON.stringify({ known: false, total: 0, answered: 0, unanswered: 0 });
        }
    })();
    """





