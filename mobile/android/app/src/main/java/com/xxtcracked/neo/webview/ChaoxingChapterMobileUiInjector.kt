package com.xxtcracked.neo.webview

import org.json.JSONObject

/**
 * Android-only Mobile Responsive UI adapter for Chaoxing Chapter Mode (`studentstudy`).
 *
 * Strategy (Plan A — Desktop UA + Responsive Mobile CSS/Drawer + Video Small-Window Immunity):
 * - Keeps the WebView strictly on Desktop Chrome UA so Chaoxing serves 100% authentic desktop
 *   DOM, Video.js heartbeat reporting, anti-pause hooks, catalog tree (`#coursetree` /
 *   `.posCatalog_select`), and nested quiz frames (`/api/work`, `/mooc-ans/work/`).
 * - Document-start anti-small-window guard ensures Chaoxing's Video.js NEVER triggers
 *   "不支持在小窗口播放，请关闭小窗口刷新网页重试！" on phone viewports while leaving real
 *   `window.innerWidth` intact for `captureRectPng` screenshot math.
 * - Visually restructures `studentstudy` and all same-origin nested iframes into a clean mobile
 *   layout: hides redundant desktop header (`← 返回课程` / `章节详情`) and floating QR/chat widgets,
 *   converts the catalog sidebar into a slide-in drawer without detaching DOM nodes, and keeps
 *   Prev/Next section buttons & chapter tabs visible for `core/scripts.py`.
 */
object ChaoxingChapterMobileUiInjector {

    fun shouldInject(url: String): Boolean {
        val low = url.lowercase()
        return low.contains("/mycourse/studentstudy") || low.contains("/knowledge/cards")
    }

    /**
     * Injected at DOCUMENT_START (before any Chaoxing page script executes) across the main frame
     * and ALL child Chaoxing iframes.
     *
     * Prevents Chaoxing's Video.js small-window detector from popping up
     * "不支持在小窗口播放，请关闭小窗口刷新网页重试！" or pausing playback on narrow phone widths,
     * while preserving real `window.innerWidth` for our own `captureRectPng` coordinate calculations.
     */
    fun buildDocumentStartGuardJs(): String = """
        (function() {
          try {
            var host = (location && location.hostname || '').toLowerCase();
            if (host && !/(^|\.)(chaoxing\.com|xuexitong\.com|chaoxing\.cc|xueyinonline\.com|erya100\.com)$/.test(host)) {
              return;
            }
            if (window.__neoSmallWinGuardInstalled) return;
            window.__neoSmallWinGuardInstalled = true;

            var path = (location && location.pathname || '').toLowerCase();
            var isVideoFrame = path.indexOf('/ananas/modules/video') !== -1 || path.indexOf('/ananas/modules/audio') !== -1;
            var isChapterTop = path.indexOf('/mycourse/studentstudy') !== -1;

            // 1. Suppress any Chaoxing small-window alert() before it can freeze JS / pop a native Dialog
            var origAlert = window.alert;
            window.alert = function(msg) {
              var s = String(msg == null ? '' : msg);
              if (s.indexOf('小窗口') !== -1 || s.indexOf('窗口过小') !== -1) {
                return;
              }
              return origAlert.apply(this, arguments);
            };

            // 2. Report comfortable desktop outerWidth / outerHeight / screen dimensions
            function minGetter(obj, prop, minVal) {
              try {
                var desc = Object.getOwnPropertyDescriptor(obj, prop) ||
                  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(obj) || {}, prop);
                if (!desc || !desc.get || desc.configurable === false) return;
                var origGet = desc.get;
                Object.defineProperty(obj, prop, {
                  get: function() {
                    var v = Number(origGet.call(this)) || 0;
                    return v > 0 && v < minVal ? minVal : v;
                  },
                  configurable: true
                });
              } catch (e) {}
            }

            minGetter(window, 'outerWidth', 1280);
            minGetter(window, 'outerHeight', 800);
            if (window.screen) {
              minGetter(window.screen, 'width', 1280);
              minGetter(window.screen, 'availWidth', 1280);
              minGetter(window.screen, 'height', 800);
              minGetter(window.screen, 'availHeight', 800);
            }

            // 3. Inside /ananas/modules/video iframe: spoof innerWidth/innerHeight/clientWidth/clientHeight >= 800x480
            //    so Video.js & videojs-ext never enter small-window block mode
            if (isVideoFrame) {
              minGetter(window, 'innerWidth', 800);
              minGetter(window, 'innerHeight', 480);
              try {
                var origClientW = Object.getOwnPropertyDescriptor(Element.prototype, 'clientWidth');
                if (origClientW && origClientW.get) {
                  Object.defineProperty(Element.prototype, 'clientWidth', {
                    get: function() {
                      var v = origClientW.get.call(this);
                      if ((this === document.documentElement || this === document.body) && v > 0 && v < 800) {
                        return 800;
                      }
                      return v;
                    },
                    configurable: true
                  });
                }
                var origClientH = Object.getOwnPropertyDescriptor(Element.prototype, 'clientHeight');
                if (origClientH && origClientH.get) {
                  Object.defineProperty(Element.prototype, 'clientHeight', {
                    get: function() {
                      var v = origClientH.get.call(this);
                      if ((this === document.documentElement || this === document.body) && v > 0 && v < 480) {
                        return 480;
                      }
                      return v;
                    },
                    configurable: true
                  });
                }
              } catch (e) {}
            }

            // 4. On studentstudy top frame: ONLY when Chaoxing's video-js / videojs-ext inspects
            //    top.innerWidth / top.innerHeight / clientWidth / clientHeight, report >= 1280x800;
            //    all other callers (including our captureRectPng / build_scroll_question_js) get real viewport!
            if (isChapterTop) {
              function isVideoCallerStack() {
                try {
                  var st = (new Error().stack || '').toLowerCase();
                  return st.indexOf('video') !== -1 || st.indexOf('ananas') !== -1 ||
                    st.indexOf('player') !== -1 || st.indexOf('ext-all') !== -1;
                } catch (e) {
                  return false;
                }
              }
              function videoAwareMinGetter(prop, minVal) {
                try {
                  var desc = Object.getOwnPropertyDescriptor(window, prop) ||
                    Object.getOwnPropertyDescriptor(Window.prototype, prop);
                  if (!desc || !desc.get || desc.configurable === false) return;
                  var origGet = desc.get;
                  Object.defineProperty(window, prop, {
                    get: function() {
                      var v = Number(origGet.call(this)) || 0;
                      if (v > 0 && v < minVal && isVideoCallerStack()) {
                        return minVal;
                      }
                      return v;
                    },
                    configurable: true
                  });
                } catch (e) {}
              }
              videoAwareMinGetter('innerWidth', 1280);
              videoAwareMinGetter('innerHeight', 800);
              try {
                var origTopClientW = Object.getOwnPropertyDescriptor(Element.prototype, 'clientWidth');
                if (origTopClientW && origTopClientW.get) {
                  Object.defineProperty(Element.prototype, 'clientWidth', {
                    get: function() {
                      var v = origTopClientW.get.call(this);
                      if ((this === document.documentElement || this === document.body) && v > 0 && v < 1280 && isVideoCallerStack()) {
                        return 1280;
                      }
                      return v;
                    },
                    configurable: true
                  });
                }
                var origTopClientH = Object.getOwnPropertyDescriptor(Element.prototype, 'clientHeight');
                if (origTopClientH && origTopClientH.get) {
                  Object.defineProperty(Element.prototype, 'clientHeight', {
                    get: function() {
                      var v = origTopClientH.get.call(this);
                      if ((this === document.documentElement || this === document.body) && v > 0 && v < 800 && isVideoCallerStack()) {
                        return 800;
                      }
                      return v;
                    },
                    configurable: true
                  });
                }
              } catch (e) {}
            }
          } catch (e) {}
        })();
    """.trimIndent()

    fun buildInjectJs(accentHex: String = "#3b6df6"): String {
        val safeAccent = if (accentHex.matches(Regex("^#[0-9a-fA-F]{6}$"))) accentHex else "#3b6df6"

        val mainFrameCss = """
            html, body {
              width: 100% !important;
              max-width: 100vw !important;
              min-width: 0 !important;
              overflow-x: hidden !important;
              background: #f5f7fb !important;
              margin: 0 !important;
              padding: 0 !important;
              -webkit-text-size-adjust: 100% !important;
              font-family: "Roboto", system-ui, -apple-system, sans-serif !important;
            }
            * {
              box-sizing: border-box !important;
              -webkit-tap-highlight-color: transparent !important;
            }
            .neo-m-hide {
              display: none !important;
            }

            /* Hide redundant desktop Chaoxing top chrome (Android TopAppBar already shows back arrow & title) */
            .goback, .header .back_btn, .header .logo, .header .courseLogo,
            .switchbtn, .right_btn, .fullScreen, .fullScreenBtn, .noteBtn, .discussBtn,
            .prev_right_icon, .chapter_right_tools, .study_right_bar,
            .prev_title_pos .goback, .prev_title_pos .title, .prev_title_pos h1,
            .header .title, .header .prev_title, .header .courseName, .header .head_left, .header .head_mid {
              display: none !important;
            }

            /* If a header remains because it hosts Prev/Next buttons, render it as one clean horizontal row */
            .header:not(.neo-m-hide), .head:not(.neo-m-hide), .prev_title_pos_head:not(.neo-m-hide) {
              position: relative !important;
              width: 100% !important;
              min-width: 0 !important;
              height: auto !important;
              min-height: 0 !important;
              padding: 6px 12px !important;
              background: #ffffff !important;
              border-bottom: 1px solid #e6eaf2 !important;
              display: flex !important;
              flex-wrap: nowrap !important;
              align-items: center !important;
              justify-content: flex-end !important;
              gap: 8px !important;
              box-shadow: none !important;
              z-index: 20 !important;
            }

            /* Keep Prev/Next section buttons clean, single-line, and visible for core/scripts.py isVisBtn() */
            #prevNextFocusPrev, #prevNextFocusNext, .prev_next, .nextChapter, .preChapter,
            .orientationleft, .orientationright {
              position: static !important;
              float: none !important;
              display: inline-flex !important;
              align-items: center !important;
              justify-content: center !important;
              height: 34px !important;
              min-height: 34px !important;
              padding: 0 14px !important;
              margin: 4px 4px !important;
              border-radius: 999px !important;
              font-size: 13px !important;
              font-weight: 600 !important;
              line-height: 1 !important;
              background: #eef2fa !important;
              color: #1f2937 !important;
              border: none !important;
              text-decoration: none !important;
              white-space: nowrap !important;
            }
            #prevNextFocusNext, .prev_next.next, .nextChapter {
              background: $safeAccent !important;
              color: #ffffff !important;
            }

            /* Main learning stage fills 100% phone width */
            .neo-m-main-stage,
            .fanyaStudy, .fanyaStudy_left, .main, .left, .prev_main, #mainid, .content {
              position: relative !important;
              float: none !important;
              width: 100% !important;
              max-width: 100vw !important;
              min-width: 0 !important;
              left: 0 !important;
              right: 0 !important;
              top: 0 !important;
              margin: 0 !important;
              padding: 0 !important;
              overflow: visible !important;
              background: #f5f7fb !important;
            }

            /* Chapter heading above iframe: clean left-aligned mobile typography */
            .prev_title, #mainid h1, .prev_main h1, .prev_main .title_name {
              display: block !important;
              width: 100% !important;
              padding: 10px 14px 4px !important;
              margin: 0 !important;
              font-size: 17px !important;
              font-weight: 700 !important;
              line-height: 1.4 !important;
              color: #111827 !important;
              text-align: left !important;
              white-space: normal !important;
              word-break: break-word !important;
            }

            /* Top chapter card tabs (#prev_tab / .tabtags): sleek horizontal pill bar */
            #prev_tab, .tabtags {
              position: sticky !important;
              top: 0 !important;
              z-index: 15 !important;
              width: 100% !important;
              max-width: 100vw !important;
              height: auto !important;
              margin: 0 !important;
              padding: 8px 12px !important;
              background: rgba(255, 255, 255, 0.96) !important;
              backdrop-filter: blur(8px) !important;
              border-bottom: 1px solid #e6eaf2 !important;
              overflow-x: auto !important;
              overflow-y: hidden !important;
              white-space: nowrap !important;
              -webkit-overflow-scrolling: touch !important;
              scrollbar-width: none !important;
            }
            #prev_tab::-webkit-scrollbar, .tabtags::-webkit-scrollbar {
              display: none !important;
            }
            #prev_tab .prev_ul {
              display: inline-flex !important;
              flex-wrap: nowrap !important;
              align-items: center !important;
              gap: 8px !important;
              width: auto !important;
              margin: 0 !important;
              padding: 0 !important;
              list-style: none !important;
            }
            #prev_tab .prev_ul li, .tabtags span[id^="dct"] {
              float: none !important;
              display: inline-flex !important;
              align-items: center !important;
              justify-content: center !important;
              width: auto !important;
              min-width: 48px !important;
              height: 34px !important;
              line-height: 34px !important;
              padding: 0 14px !important;
              margin: 0 !important;
              border-radius: 999px !important;
              font-size: 13.5px !important;
              font-weight: 500 !important;
              background: #eef2fa !important;
              color: #374151 !important;
              border: none !important;
              cursor: pointer !important;
              flex-shrink: 0 !important;
              white-space: nowrap !important;
            }
            #prev_tab .prev_ul li.active, #prev_tab .prev_ul li.currents, #prev_tab .prev_ul li.blue,
            .tabtags span[id^="dct"].currents, .tabtags span[id^="dct"].blue {
              background: $safeAccent !important;
              color: #ffffff !important;
              font-weight: 600 !important;
            }

            /* Content iframe fills full mobile width */
            iframe#iframe, iframe[src*="knowledge/cards"] {
              display: block !important;
              width: 100% !important;
              max-width: 100vw !important;
              min-width: 0 !important;
              min-height: calc(100vh - 90px) !important;
              margin: 0 !important;
              padding: 0 !important;
              border: 0 !important;
              background: #f5f7fb !important;
            }

            /* Desktop catalog sidebar converted into a clean right-side mobile drawer (DOM stays 100% intact!) */
            .neo-m-catalog-drawer {
              position: fixed !important;
              top: 0 !important;
              right: 0 !important;
              bottom: 0 !important;
              left: auto !important;
              width: min(84vw, 340px) !important;
              max-width: 88vw !important;
              height: 100vh !important;
              z-index: 99990 !important;
              background: #ffffff !important;
              box-shadow: -8px 0 28px rgba(15, 23, 42, 0.22) !important;
              overflow-y: auto !important;
              overflow-x: hidden !important;
              -webkit-overflow-scrolling: touch !important;
              padding: 56px 12px 96px !important;
              margin: 0 !important;
              transform: translateX(106%) !important;
              transition: transform 240ms cubic-bezier(0.05, 0.7, 0.1, 1.0) !important;
              display: block !important;
              visibility: visible !important;
            }
            .neo-m-catalog-drawer.neo-m-drawer-open {
              transform: translateX(0) !important;
            }
            .neo-m-catalog-drawer .posCatalog_select,
            .neo-m-catalog-drawer .ncells,
            .neo-m-catalog-drawer li[id^="cur"] {
              width: 100% !important;
              min-height: 42px !important;
              padding: 8px 10px !important;
              border-radius: 12px !important;
              font-size: 14px !important;
              line-height: 1.45 !important;
              margin-bottom: 4px !important;
            }
            .neo-m-catalog-drawer .posCatalog_active,
            .neo-m-catalog-drawer .currents {
              background: rgba(59, 109, 246, 0.12) !important;
              color: $safeAccent !important;
              font-weight: 600 !important;
            }

            /* Backdrop & Floating Catalog Drawer Trigger */
            #__neo_m_backdrop {
              position: fixed !important;
              inset: 0 !important;
              background: rgba(15, 23, 42, 0.42) !important;
              z-index: 99985 !important;
              opacity: 0 !important;
              pointer-events: none !important;
              transition: opacity 200ms ease !important;
            }
            #__neo_m_backdrop.open {
              opacity: 1 !important;
              pointer-events: auto !important;
            }
            #__neo_m_catalog_fab {
              position: fixed !important;
              right: 14px !important;
              bottom: 16px !important;
              z-index: 99980 !important;
              height: 42px !important;
              padding: 0 16px !important;
              border-radius: 999px !important;
              border: none !important;
              background: $safeAccent !important;
              color: #ffffff !important;
              font-size: 14px !important;
              font-weight: 600 !important;
              letter-spacing: 0.2px !important;
              box-shadow: 0 6px 18px rgba(15, 23, 42, 0.22) !important;
              display: inline-flex !important;
              align-items: center !important;
              gap: 6px !important;
              cursor: pointer !important;
            }
            #__neo_m_drawer_header {
              position: fixed !important;
              top: 0 !important;
              right: 0 !important;
              width: min(84vw, 340px) !important;
              height: 48px !important;
              padding: 0 14px !important;
              background: #ffffff !important;
              border-bottom: 1px solid #e6eaf2 !important;
              z-index: 99995 !important;
              display: flex !important;
              align-items: center !important;
              justify-content: space-between !important;
              transform: translateX(106%) !important;
              transition: transform 240ms cubic-bezier(0.05, 0.7, 0.1, 1.0) !important;
            }
            #__neo_m_drawer_header.open {
              transform: translateX(0) !important;
            }
            #__neo_m_drawer_close {
              border: none !important;
              background: #eef2fa !important;
              color: #1f2937 !important;
              border-radius: 999px !important;
              padding: 5px 12px !important;
              font-size: 13px !important;
              font-weight: 600 !important;
            }
        """.trimIndent()

        val cardsFrameCss = """
            html, body {
              width: 100% !important;
              max-width: 100% !important;
              min-width: 0 !important;
              margin: 0 !important;
              padding: 8px 12px 76px !important;
              background: #f5f7fb !important;
              overflow-x: hidden !important;
              font-family: "Roboto", system-ui, -apple-system, sans-serif !important;
              font-size: 15px !important;
              line-height: 1.65 !important;
              color: #1f2937 !important;
              -webkit-text-size-adjust: 100% !important;
            }
            * {
              box-sizing: border-box !important;
              max-width: 100% !important;
            }
            .neo-m-hide {
              display: none !important;
            }
            .ans-cc, .wrap, .main, .content {
              width: 100% !important;
              max-width: 100% !important;
              min-width: 0 !important;
              padding: 0 !important;
              margin: 0 !important;
            }
            .ans-cc p, .ans-cc div, .ans-cc span {
              word-break: break-word !important;
            }
            .ans-cc img, .ans-cc table {
              max-width: 100% !important;
              height: auto !important;
            }
            /* Mobile task point cards */
            .ans-attach-ct {
              width: 100% !important;
              max-width: 100% !important;
              min-width: 0 !important;
              margin: 10px 0 !important;
              padding: 10px !important;
              border-radius: 16px !important;
              background: #ffffff !important;
              box-shadow: 0 1px 6px rgba(15, 23, 42, 0.06) !important;
              overflow: hidden !important;
            }
            /* Responsive 16:9 video & audio embeds */
            iframe.ans-insertvideo-online,
            iframe[module="video"],
            iframe[src*="/ananas/modules/video"] {
              display: block !important;
              width: 100% !important;
              max-width: 100% !important;
              min-width: 0 !important;
              aspect-ratio: 16 / 9 !important;
              height: auto !important;
              min-height: 205px !important;
              max-height: 62vh !important;
              border: 0 !important;
              border-radius: 12px !important;
              background: #000000 !important;
            }
            iframe[module="audio"],
            iframe[src*="/ananas/modules/audio"] {
              display: block !important;
              width: 100% !important;
              min-width: 0 !important;
              min-height: 84px !important;
              border: 0 !important;
            }
            /* Responsive chapter quiz & document embeds */
            iframe[module="work"],
            iframe[src*="/ananas/modules/work"],
            iframe[module="pdf"],
            iframe[module="doc"],
            iframe[module="ppt"],
            iframe[src*="/ananas/modules/pdf"],
            iframe[src*="/ananas/modules/doc"] {
              display: block !important;
              width: 100% !important;
              max-width: 100% !important;
              min-width: 0 !important;
              border: 0 !important;
            }
        """.trimIndent()

        val videoFrameCss = """
            html, body {
              width: 100% !important;
              height: 100% !important;
              margin: 0 !important;
              padding: 0 !important;
              overflow: hidden !important;
              background: #000000 !important;
            }
            #reader, .ans-video-wrap, #video, .video-js {
              width: 100% !important;
              height: 100% !important;
              min-height: 190px !important;
              max-width: 100% !important;
              margin: 0 !important;
              padding: 0 !important;
            }
            video {
              width: 100% !important;
              height: 100% !important;
              object-fit: contain !important;
            }
            /* Keep in-video popup quiz readable and scrollable on mobile screens */
            .ans-videoquiz, .tkTopic {
              position: fixed !important;
              inset: 6px !important;
              width: auto !important;
              height: auto !important;
              max-width: calc(100% - 12px) !important;
              max-height: calc(100% - 12px) !important;
              overflow-y: auto !important;
              border-radius: 12px !important;
              padding: 10px 12px !important;
              font-size: 13.5px !important;
              line-height: 1.45 !important;
              box-sizing: border-box !important;
              z-index: 9999 !important;
            }
            .ans-videoquiz-opts li, .tkItem li {
              padding: 6px 8px !important;
              font-size: 13.5px !important;
            }
        """.trimIndent()

        val workFrameCss = """
            html, body {
              width: 100% !important;
              max-width: 100% !important;
              min-width: 0 !important;
              margin: 0 !important;
              padding: 8px 6px 28px !important;
              background: #ffffff !important;
              overflow-x: hidden !important;
              font-family: "Roboto", system-ui, -apple-system, sans-serif !important;
              font-size: 15px !important;
              line-height: 1.6 !important;
              color: #1f2937 !important;
              -webkit-text-size-adjust: 100% !important;
            }
            * {
              box-sizing: border-box !important;
            }
            iframe#frame_content, iframe[src*="/api/work"], iframe[src*="/work/"] {
              display: block !important;
              width: 100% !important;
              max-width: 100% !important;
              min-width: 0 !important;
              border: 0 !important;
            }
            .CeYan, .ZyBottom, .ZyTop, .TiMu, .questionLi, .padBom50,
            .fanyaMarking, .fanyaMarking_left, .marking_left, .mark_table, .singleQuesId,
            .Py_answer, .mark_item {
              width: 100% !important;
              max-width: 100% !important;
              min-width: 0 !important;
              margin-left: 0 !important;
              margin-right: 0 !important;
              padding-left: 8px !important;
              padding-right: 8px !important;
              float: none !important;
            }
            .TiMu, .questionLi, .padBom50, .mark_item {
              background: #f8fafd !important;
              border-radius: 14px !important;
              padding: 12px !important;
              margin-bottom: 12px !important;
              border: 1px solid #e6eaf2 !important;
            }
            .Zy_TItle, .mark_name, .qtContent {
              width: 100% !important;
              font-size: 15px !important;
              line-height: 1.6 !important;
              word-break: break-word !important;
            }
            img, table {
              max-width: 100% !important;
              height: auto !important;
            }
            /* Touch-friendly choice options */
            .Zy_ulTop li, .Zy_ulBottom li, .answerBg, .stem_answer > div, .stem_answer > li {
              width: 100% !important;
              min-height: 44px !important;
              padding: 10px 12px !important;
              margin: 6px 0 !important;
              border-radius: 12px !important;
              background: #ffffff !important;
              border: 1px solid #e2e8f0 !important;
              font-size: 14.5px !important;
              line-height: 1.5 !important;
              display: flex !important;
              align-items: center !important;
              gap: 8px !important;
              word-break: break-word !important;
            }
            .Zy_ulTop li:has(input:checked), .Zy_ulBottom li:has(input:checked),
            .answerBg.cur, .answerBg.check_answer, .answerBg.check_answer_dx {
              border-color: $safeAccent !important;
              background: rgba(59, 109, 246, 0.08) !important;
            }
            /* Narrow-screen safe UEditor & inputs */
            .edui-editor, .edui-editor-iframeholder, textarea, input[type="text"] {
              width: 100% !important;
              max-width: 100% !important;
              min-width: 0 !important;
            }
            .edui-default .edui-toolbar {
              display: flex !important;
              flex-wrap: wrap !important;
            }
            /* Submit & action buttons */
            a[onclick*="btnBlueSubmit"], a.btnSubmit, button.btnSubmit, a.Btn_blue_1, a.jb_btn, a.jb_btn_92 {
              display: inline-flex !important;
              align-items: center !important;
              justify-content: center !important;
              min-height: 42px !important;
              padding: 0 20px !important;
              border-radius: 999px !important;
              font-size: 14.5px !important;
              font-weight: 600 !important;
            }
            /* Keep Chaoxing submit confirm modals centered inside phone viewport */
            .popDiv, #confirmSubWin, #submitTest, .AlertCon, .wid440 {
              max-width: calc(100vw - 24px) !important;
              left: 50% !important;
              right: auto !important;
              margin-left: 0 !important;
              transform: translateX(-50%) !important;
              border-radius: 16px !important;
            }
        """.trimIndent()

        val docFrameCss = """
            html, body {
              width: 100% !important;
              max-width: 100% !important;
              margin: 0 !important;
              padding: 0 !important;
              overflow-x: hidden !important;
            }
            img, canvas, .imglook, .panView {
              max-width: 100% !important;
              height: auto !important;
            }
        """.trimIndent()

        return """
            (function() {
              try {
                var MAIN_CSS = ${JSONObject.quote(mainFrameCss)};
                var CARDS_CSS = ${JSONObject.quote(cardsFrameCss)};
                var VIDEO_CSS = ${JSONObject.quote(videoFrameCss)};
                var WORK_CSS = ${JSONObject.quote(workFrameCss)};
                var DOC_CSS = ${JSONObject.quote(docFrameCss)};

                function ensureViewport(doc) {
                  if (!doc || !doc.head) return;
                  var vp = doc.querySelector('meta[name="viewport"]');
                  if (!vp) {
                    vp = doc.createElement('meta');
                    vp.name = 'viewport';
                    doc.head.appendChild(vp);
                  }
                  var target = 'width=device-width, initial-scale=1.0, maximum-scale=3.0, user-scalable=yes';
                  if (vp.content !== target) vp.content = target;
                }

                function injectCss(doc, styleId, cssText) {
                  if (!doc || !doc.head) return;
                  var st = doc.getElementById(styleId);
                  if (!st) {
                    st = doc.createElement('style');
                    st.id = styleId;
                    doc.head.appendChild(st);
                  }
                  if (st.textContent !== cssText) {
                    st.textContent = cssText;
                  }
                }

                function hideDesktopClutter(doc, win, contentFrame, drawerEl) {
                  // 1. Hide redundant Chaoxing top header ("返回课程" / "章节详情") unless it directly hosts Prev/Next buttons
                  var headers = doc.querySelectorAll('.header, .head, .prev_title_pos_head, .prev_title_pos');
                  headers.forEach(function(hdr) {
                    if (contentFrame && hdr.contains(contentFrame)) return;
                    if (hdr.querySelector('#prev_tab, .tabtags')) return;
                    var hasNextPrev = !!hdr.querySelector('#prevNextFocusNext, #prevNextFocusPrev, .nextChapter, .preChapter, .prev_next');
                    if (!hasNextPrev) {
                      hdr.classList.add('neo-m-hide');
                    } else {
                      // Keep Prev/Next visible, hide only "返回课程" and "章节详情" children so text never stacks vertically
                      Array.from(hdr.children).forEach(function(ch) {
                        if (ch.querySelector('#prevNextFocusNext, #prevNextFocusPrev, .nextChapter, .preChapter, .prev_next')) return;
                        var t = (ch.innerText || '').replace(/\s+/g, '');
                        if (t.indexOf('返回课程') !== -1 || t.indexOf('章节详情') !== -1 || ch.classList.contains('goback')) {
                          ch.classList.add('neo-m-hide');
                        }
                      });
                    }
                  });

                  // Also hide standalone "章节详情" / "返回课程" nodes and their empty dark top bar wrapper
                  doc.querySelectorAll('a, span, div, h1, h2').forEach(function(el) {
                    if (el.id && el.id.indexOf('__neo_m_') === 0) return;
                    if (drawerEl && drawerEl.contains(el)) return;
                    if (el.children.length > 2) return;
                    var t = (el.innerText || '').replace(/\s+/g, '');
                    if (t === '章节详情' || t === '返回课程') {
                      el.classList.add('neo-m-hide');
                      // Walk up to collapse the redundant dark Chaoxing top bar if it holds no tabs or Prev/Next buttons
                      var bar = el.parentElement;
                      for (var step = 0; step < 3 && bar && bar !== doc.body; step++) {
                        if (contentFrame && bar.contains(contentFrame)) break;
                        if (bar.querySelector('#prev_tab, .tabtags, #prevNextFocusNext, #prevNextFocusPrev, .nextChapter, .preChapter, .prev_next')) break;
                        var br = bar.getBoundingClientRect();
                        if (br.top >= -10 && br.top <= 24 && br.height > 0 && br.height <= 96 && br.width >= window.innerWidth * 0.6) {
                          bar.classList.add('neo-m-hide');
                          break;
                        }
                        bar = bar.parentElement;
                      }
                    }
                  });

                  // 2. Hide desktop floating side widgets (QR code icon, floating chat/note/AI helper icons)
                  hideFloatingWidgets(doc, win, contentFrame, drawerEl);
                }

                function hideFloatingWidgets(doc, win, contentFrame, drawerEl) {
                  try {
                    var allEls = doc.body ? doc.body.querySelectorAll('div, aside, ul, a, section, button, span') : [];
                    for (var i = 0; i < allEls.length; i++) {
                      var el = allEls[i];
                      if (!el || (el.id && el.id.indexOf('__neo_m_') === 0)) continue;
                      if (el.classList.contains('neo-m-catalog-drawer') || (drawerEl && drawerEl.contains(el))) continue;
                      if (contentFrame && el.contains(contentFrame)) continue;
                      if (el.matches('.popDiv, #confirmSubWin, #submitTest, .AlertCon, .maskDiv, .layui-layer')) continue;
                      if (el.querySelector('#prevNextFocusNext, .nextChapter, .prev_next, #prev_tab, .tabtags')) continue;
                      var st = win.getComputedStyle(el);
                      if (st && st.position === 'fixed') {
                        var r = el.getBoundingClientRect();
                        // Small floating desktop toolbar / QR / chat icon box
                        if (r.width > 0 && r.width <= 120 && r.height > 0 && r.height <= 360) {
                          el.classList.add('neo-m-hide');
                        }
                      }
                    }
                  } catch (_) {}
                }

                function setupMainStudentStudy(doc) {
                  ensureViewport(doc);
                  injectCss(doc, '__neo_chapter_mobile_main', MAIN_CSS);

                  var contentFrame = doc.querySelector('iframe#iframe, iframe[src*="knowledge/cards"]');
                  // Locate real desktop catalog sidebar without ever detaching DOM nodes
                  var treeEl = doc.querySelector('#coursetree, .posCatalog_level, .posCatalog_box, .fanyaChapterWhite');
                  var drawerEl = null;
                  if (treeEl) {
                    var cur = treeEl;
                    while (cur && cur.parentElement && cur.parentElement !== doc.body) {
                      if (contentFrame && cur.parentElement.contains(contentFrame)) {
                        break;
                      }
                      cur = cur.parentElement;
                    }
                    if (cur && cur !== doc.body && (!contentFrame || !cur.contains(contentFrame))) {
                      drawerEl = cur;
                      drawerEl.classList.add('neo-m-catalog-drawer');
                    }
                  }

                  if (contentFrame) {
                    var p = contentFrame.parentElement;
                    while (p && p !== doc.body) {
                      if (!drawerEl || !p.contains(drawerEl)) {
                        p.classList.add('neo-m-main-stage');
                      }
                      p = p.parentElement;
                    }
                  }

                  hideDesktopClutter(doc, window, contentFrame, drawerEl);

                  // Install drawer toggle FAB + backdrop + close header once
                  if (drawerEl && !doc.getElementById('__neo_m_catalog_fab')) {
                    var backdrop = doc.createElement('div');
                    backdrop.id = '__neo_m_backdrop';

                    var dHeader = doc.createElement('div');
                    dHeader.id = '__neo_m_drawer_header';
                    var dTitle = doc.createElement('span');
                    dTitle.textContent = '课程章节目录';
                    dTitle.style.cssText = 'font-size:15px;font-weight:700;color:#111827;';
                    var dClose = doc.createElement('button');
                    dClose.type = 'button';
                    dClose.id = '__neo_m_drawer_close';
                    dClose.textContent = '收起';
                    dHeader.appendChild(dTitle);
                    dHeader.appendChild(dClose);

                    var fab = doc.createElement('button');
                    fab.type = 'button';
                    fab.id = '__neo_m_catalog_fab';
                    fab.textContent = '☰ 目录';

                    function setDrawerOpen(open) {
                      drawerEl.classList.toggle('neo-m-drawer-open', open);
                      backdrop.classList.toggle('open', open);
                      dHeader.classList.toggle('open', open);
                    }

                    fab.addEventListener('click', function() { setDrawerOpen(true); });
                    backdrop.addEventListener('click', function() { setDrawerOpen(false); });
                    dClose.addEventListener('click', function() { setDrawerOpen(false); });
                    drawerEl.addEventListener('click', function(ev) {
                      var item = ev.target && ev.target.closest
                        ? ev.target.closest('.posCatalog_select:not(.firstLayer), .ncells, li[id^="cur"]')
                        : null;
                      if (item) {
                        setTimeout(function() { setDrawerOpen(false); }, 180);
                      }
                    });

                    doc.body.appendChild(backdrop);
                    doc.body.appendChild(dHeader);
                    doc.body.appendChild(fab);
                  }
                }

                function styleSubWindow(win, depth) {
                  if (!win || depth > 5) return;
                  var doc, href = '';
                  try {
                    doc = win.document;
                    if (!doc || !doc.documentElement) return;
                    href = ((win.location && win.location.href) || '').toLowerCase();
                  } catch (e) {
                    return;
                  }

                  if (depth === 0 && (href.indexOf('/mycourse/studentstudy') !== -1 || doc.querySelector('#coursetree, .posCatalog_level, #prev_tab'))) {
                    setupMainStudentStudy(doc);
                  } else if (href.indexOf('knowledge/cards') !== -1 || doc.querySelector('.ans-attach-ct')) {
                    ensureViewport(doc);
                    injectCss(doc, '__neo_chapter_mobile_cards', CARDS_CSS);
                    hideFloatingWidgets(doc, win, null, null);
                    doc.querySelectorAll('iframe').forEach(function(ifr) {
                      try {
                        var src = (ifr.getAttribute('src') || '').toLowerCase();
                        var isWorkIframe = src.indexOf('/modules/work') !== -1 ||
                          src.indexOf('/api/work') !== -1 ||
                          src.indexOf('/mooc2/work') !== -1 ||
                          src.indexOf('/mooc-ans/work') !== -1 ||
                          src.indexOf('dohomework') !== -1;
                        if (isWorkIframe) {
                          // Keep chapter quiz iframe in authentic desktop layout (scrollable horizontally if needed)
                          var ct = ifr.closest('.ans-attach-ct');
                          if (ct) {
                            ct.style.setProperty('overflow-x', 'auto', 'important');
                            ct.style.setProperty('-webkit-overflow-scrolling', 'touch', 'important');
                          }
                          return;
                        }
                        ifr.removeAttribute('width');
                        ifr.style.width = '100%';
                        ifr.style.maxWidth = '100%';
                      } catch (_) {}
                    });
                  } else if (href.indexOf('/ananas/modules/video') !== -1 || doc.querySelector('.video-js, #video')) {
                    ensureViewport(doc);
                    injectCss(doc, '__neo_chapter_mobile_video', VIDEO_CSS);
                  } else if (
                    href.indexOf('/ananas/modules/work') !== -1 ||
                    href.indexOf('/api/work') !== -1 ||
                    href.indexOf('/mooc2/work') !== -1 ||
                    href.indexOf('/mooc-ans/work/') !== -1 ||
                    doc.querySelector('.CeYan, .TiMu, .questionLi, .Zy_ulTop, .Py_answer')
                  ) {
                    // Chapter quiz keeps authentic desktop layout (do not inject mobile WORK_CSS or viewport override)
                    var oldWorkCss = doc.getElementById('__neo_chapter_mobile_work');
                    if (oldWorkCss && oldWorkCss.parentNode) {
                      oldWorkCss.parentNode.removeChild(oldWorkCss);
                    }
                    return;
                  } else if (href.indexOf('/ananas/modules/pdf') !== -1 || href.indexOf('/ananas/modules/doc') !== -1 || href.indexOf('/ananas/modules/ppt') !== -1) {
                    ensureViewport(doc);
                    injectCss(doc, '__neo_chapter_mobile_doc', DOC_CSS);
                  }

                  // Recurse into same-origin nested iframes and hook future loads (chapter/tab AJAX swaps)
                  try {
                    var frames = doc.querySelectorAll('iframe, frame');
                    for (var i = 0; i < frames.length; i++) {
                      var f = frames[i];
                      if (!f.__neoMobileUiHooked) {
                        f.__neoMobileUiHooked = true;
                        (function(frameEl, nextDepth) {
                          frameEl.addEventListener('load', function() {
                            try {
                              if (frameEl.contentWindow) {
                                styleSubWindow(frameEl.contentWindow, nextDepth);
                                setTimeout(function() {
                                  try { if (frameEl.contentWindow) styleSubWindow(frameEl.contentWindow, nextDepth); } catch (_) {}
                                }, 450);
                              }
                            } catch (_) {}
                          });
                        })(f, depth + 1);
                      }
                      try {
                        if (f.contentWindow) {
                          styleSubWindow(f.contentWindow, depth + 1);
                        }
                      } catch (_) {}
                    }
                  } catch (_) {}
                }

                styleSubWindow(window, 0);

                // Lightweight periodic pass catches late AJAX-loaded work/video iframes after auto-study jumps chapters
                if (!window.__neoChapterMobileWatcher) {
                  window.__neoChapterMobileWatcher = setInterval(function() {
                    try {
                      styleSubWindow(window, 0);
                    } catch (_) {}
                  }, 1400);
                }
              } catch (e) {}
            })();
        """.trimIndent()
    }
}
