package com.xxtcracked.neo.ui.theme

import androidx.compose.material3.ColorScheme
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import org.json.JSONObject

/**
 * Generates an Android-only Material 3 Expressive CSS & Motion override injected into the shared
 * ``web/`` control panel WebView at runtime.
 *
 * - Replaces ALL Windows 11 Fluent animations/easings with Google Material 3 Expressive motion
 *   tokens (Emphasized Decelerate, Emphasized Accelerate, Standard Spring) and Fade-Through curves.
 * - Guarantees smooth native touch scrolling inside the Android BottomSheet WebView.
 * - Leaves ``web/`` completely untouched on disk so Windows & future cross-platform updates stay intact.
 */
object Material3WebInjector {

    private fun Color.hex(): String {
        val argb = toArgb()
        return "#%02x%02x%02x".format((argb shr 16) and 0xFF, (argb shr 8) and 0xFF, argb and 0xFF)
    }

    private fun Color.rgbCsv(): String {
        val argb = toArgb()
        return "${(argb shr 16) and 0xFF}, ${(argb shr 8) and 0xFF}, ${argb and 0xFF}"
    }

    fun buildExpressiveSkinJs(
        colorScheme: ColorScheme,
        isDark: Boolean,
        fontScale: Float = 1.0f,
        uiStyle: AndroidUiStyle = AndroidUiStyle.MATERIAL,
    ): String {
        val safeFontScale = fontScale.coerceIn(0.85f, 1.65f)
        val scaleStr = "%.3f".format(java.util.Locale.US, safeFontScale)
        val cardRadius = when (uiStyle) {
            AndroidUiStyle.MIUIX -> "18px"
            AndroidUiStyle.OLED -> "20px"
            AndroidUiStyle.MATERIAL -> "24px"
        }
        val cardBorder = when (uiStyle) {
            AndroidUiStyle.OLED -> "1px solid ${colorScheme.outlineVariant.hex()}"
            AndroidUiStyle.MIUIX -> "1px solid ${colorScheme.outlineVariant.hex()}"
            AndroidUiStyle.MATERIAL -> "transparent"
        }
        val bgHex = when (uiStyle) {
            AndroidUiStyle.OLED -> "#000000"
            AndroidUiStyle.MIUIX -> colorScheme.background.hex()
            AndroidUiStyle.MATERIAL -> colorScheme.surfaceContainerLow.hex()
        }
        val css = """
            :root, :root[data-theme="dark"], :root[data-theme="light"] {
              --m3-fs: $scaleStr;
              --bg: $bgHex !important;
              --header-bg: $bgHex !important;
              --card: ${colorScheme.surfaceContainer.hex()} !important;
              --modal-bg: ${colorScheme.surfaceContainerHigh.hex()} !important;
              --flyout-bg: ${colorScheme.surfaceContainerHigh.hex()} !important;
              --input-bg: ${colorScheme.surfaceContainerHighest.hex()} !important;
              --log-bg: ${colorScheme.surface.hex()} !important;
              --border: ${colorScheme.outlineVariant.hex()} !important;
              --card-border: $cardBorder !important;
              --card-highlight: none !important;
              --text: ${colorScheme.onSurface.hex()} !important;
              --muted: ${colorScheme.onSurfaceVariant.hex()} !important;
              --primary: ${colorScheme.primary.hex()} !important;
              --primary-hover: ${colorScheme.primary.hex()} !important;
              --text-accent: ${colorScheme.primary.hex()} !important;
              --on-primary: ${colorScheme.onPrimary.hex()} !important;
              --primary-rgb: ${colorScheme.primary.rgbCsv()} !important;
              --btn-bg: ${colorScheme.secondaryContainer.hex()} !important;
              --btn-hover: ${colorScheme.surfaceContainerHighest.hex()} !important;
              --danger: ${colorScheme.error.hex()} !important;
              --radius: $cardRadius !important;

              /* Google Material 3 Expressive Motion Tokens (replacing Windows 11 Fluent motion) */
              --ease-decelerate: cubic-bezier(0.05, 0.7, 0.1, 1.0) !important;   /* M3 Emphasized Decelerate */
              --ease-accelerate: cubic-bezier(0.3, 0.0, 0.8, 0.15) !important;   /* M3 Emphasized Accelerate */
              --ease-collapse: cubic-bezier(0.2, 0.0, 0.0, 1.0) !important;      /* M3 Standard */
              --ease-point: cubic-bezier(0.34, 1.36, 0.64, 1.0) !important;      /* M3 Expressive Spring */
              --dur-micro: 100ms !important;
              --dur-fast: 200ms !important;
              --dur-normal: 300ms !important;
              --dur-collapse: 350ms !important;
              --dur-entrance: 320ms !important;
            }

            /* Hide Windows-only appearance/wallpaper cards on Android; reveal Android-exclusive style card */
            #appearanceCard, #wallpaperCard {
              display: none !important;
            }
            #androidThemeCard {
              display: block !important;
            }
            ${if (uiStyle == AndroidUiStyle.OLED || uiStyle == AndroidUiStyle.MIUIX) """
            .card, .ai-card {
              border: 1px solid ${colorScheme.outlineVariant.hex()} !important;
              box-shadow: none !important;
            }
            """ else ""}

            /* Replace Win11 keyframes with Material 3 Expressive Fade-Through & Spring Scale */
            @keyframes win11PageRefresh {
              from { opacity: 0; transform: scale(0.97); }
              to { opacity: 1; transform: scale(1); }
            }
            @keyframes win11CardEnter {
              from { opacity: 0; transform: scale(0.96) translateY(8px); }
              to { opacity: 1; transform: scale(1) translateY(0); }
            }
            @keyframes win11Reveal {
              from { opacity: 0; transform: scale(0.94); }
              to { opacity: 1; transform: scale(1); }
            }

            html, body {
              height: 100% !important;
              width: 100% !important;
              overflow: hidden !important;
              font-family: "Roboto", system-ui, -apple-system, sans-serif !important;
              font-size: calc(15px * var(--m3-fs, 1)) !important;
              line-height: 1.48 !important;
              background: ${colorScheme.surfaceContainerLow.hex()} !important;
              color: ${colorScheme.onSurface.hex()} !important;
              overscroll-behavior-y: contain !important;
              touch-action: pan-y !important;
              -webkit-text-size-adjust: 100% !important;
            }
            .app-shell {
              height: 100% !important;
              max-height: 100% !important;
              display: flex !important;
              flex-direction: column !important;
              overflow: hidden !important;
            }
            /* Hide Windows Fluent header, tab bar, and redundant URL bar */
            .app-header, .tab-bar, #mobileNavCard {
              display: none !important;
            }
            .tab-content {
              flex: 1 1 auto !important;
              min-height: 0 !important;
              overflow-y: auto !important;
              overflow-x: hidden !important;
              -webkit-overflow-scrolling: touch !important;
              overscroll-behavior-y: contain !important;
              touch-action: pan-y !important;
              padding: 12px 14px 40px !important;
            }
            /* Subtle M3 standard opacity fade for WebView-hosted tabs (Sign <-> Settings) without jarring card stagger */
            @keyframes neoM3TabFade {
              from { opacity: 0.01; }
              to { opacity: 1; }
            }
            .tab-panel.active {
              animation: neoM3TabFade 170ms cubic-bezier(0.05, 0.7, 0.1, 1.0) both !important;
            }
            .tab-panel.active > * {
              animation: none !important;
              animation-delay: 0ms !important;
            }
            .card {
              background: ${colorScheme.surfaceContainer.hex()} !important;
              border: none !important;
              border-radius: 24px !important;
              padding: 16px !important;
              box-shadow: none !important;
              transition: transform 220ms cubic-bezier(0.34, 1.36, 0.64, 1.0), background-color 200ms cubic-bezier(0.2, 0.0, 0.0, 1.0) !important;
            }
            /* Fix collapsible cards (.ai-card) on Android touchscreens:
               1) Restore padding:0 so header fills rounded card cleanly (no inner rectangular box)
               2) Remove sticky :hover/:focus light rectangle on the last-tapped collapsible card */
            .card.ai-card {
              padding: 0 !important;
              overflow: hidden !important;
            }
            .ai-card-header {
              padding: 14px 16px !important;
              background: transparent !important;
              border-radius: 24px !important;
              outline: none !important;
              box-shadow: none !important;
              -webkit-tap-highlight-color: transparent !important;
            }
            .ai-card-header:hover,
            .ai-card-header:focus {
              background: transparent !important;
              outline: none !important;
              box-shadow: none !important;
            }
            .ai-card-header:active {
              background: rgba(var(--primary-rgb), 0.08) !important;
            }
            .ai-card-body {
              padding: 12px 16px 16px !important;
            }
            .ai-card:not(.collapsed) .ai-card-body {
              pointer-events: auto !important;
            }
            .ai-card.collapsed .ai-card-body {
              padding-top: 0 !important;
              padding-bottom: 0 !important;
            }
            input, textarea {
              -webkit-user-select: text !important;
              user-select: text !important;
              pointer-events: auto !important;
              touch-action: manipulation !important;
            }
            /* Android-only: hide unnecessary desktop CLI source selector, on-demand download & uninstall controls */
            #rowAgyCustomPath, #rowClaudeCustomPath, #rowCodexCustomPath,
            #btnInstallAgy, #btnUninstallAgy,
            #btnInstallClaude, #btnUninstallClaude,
            #btnInstallCodex, #btnUninstallCodex,
            [data-cli-install], [data-cli-uninstall],
            #dlStripAgy, #dlStripClaude, #dlStripCodex,
            .settings-cmd-note {
              display: none !important;
            }
            /* Keep :has() isolated so Chrome < 105 never discards the standard rule above */
            .form-row:has(#cfgAgySource),
            .form-row:has(#cfgClaudeSource),
            .form-row:has(#cfgCodexSource) {
              display: none !important;
            }
            /* Android-only: "重新查看使用教程" and "测试日志" share one full-width 50/50 row */
            .settings-footer-row {
              display: flex !important;
              align-items: stretch !important;
              justify-content: stretch !important;
              gap: 10px !important;
              width: 100% !important;
              margin-top: 4px !important;
            }
            .settings-footer-row > .btn,
            #btnReplayOnboarding,
            #__neo_android_debug_log_btn {
              flex: 1 1 0 !important;
              width: 50% !important;
              min-width: 0 !important;
              min-height: 44px !important;
              display: inline-flex !important;
              align-items: center !important;
              justify-content: center !important;
              text-align: center !important;
              font-size: calc(14.5px * var(--m3-fs, 1)) !important;
            }
            /* Full-screen onboarding comfortable spacing on Android */
            .ob-overlay {
              background: ${colorScheme.surfaceContainerLow.hex()} !important;
            }
            .ob-shell {
              max-width: 600px !important;
              padding: 20px 18px 18px !important;
            }
            * {
              -webkit-tap-highlight-color: transparent !important;
              scrollbar-width: none !important;
              -ms-overflow-style: none !important;
            }
            button:focus,
            .btn:focus,
            a:focus,
            [tabindex]:focus {
              outline: none !important;
              outline-width: 0 !important;
            }
            *::-webkit-scrollbar {
              display: none !important;
              width: 0 !important;
              height: 0 !important;
            }

            /* ==================== Android Material 3 Dynamic Typography (follows system fontScale) ==================== */
            .card-title,
            .ai-card-title,
            .modal-header,
            .sign-activity-course,
            .sign-history-course-name,
            .sign-history-detail-title {
              font-size: calc(16px * var(--m3-fs, 1)) !important;
              font-weight: 600 !important;
              letter-spacing: 0.1px !important;
              line-height: 1.38 !important;
            }
            .section-divider {
              font-size: calc(14px * var(--m3-fs, 1)) !important;
              font-weight: 600 !important;
              padding: 6px 4px 2px !important;
            }
            .form-row > label,
            .form-col > label,
            .exam-timed-label {
              font-size: calc(14px * var(--m3-fs, 1)) !important;
              line-height: 1.35 !important;
            }
            .form-row > label {
              width: auto !important;
              min-width: calc(82px * var(--m3-fs, 1)) !important;
              max-width: 128px !important;
            }
            .check-row,
            .account-user,
            .sign-history-record-loc,
            .sign-alert-text,
            .auth-stage-text,
            .sign-loc-addon-title,
            .ob-feature-title,
            .ob-provider-name,
            .ob-loc-title,
            .ob-brand-mini {
              font-size: calc(14.5px * var(--m3-fs, 1)) !important;
              line-height: 1.45 !important;
            }
            .meta-line,
            .status-text,
            .hint,
            .account-empty,
            .account-remark,
            .ai-card-summary,
            .sign-activity-sub,
            .sign-history-course-meta,
            .sign-history-course-right,
            .sign-history-detail-sub,
            .sign-history-record-time,
            .sign-item-result,
            .gesture-divider,
            .gesture-seq-row,
            .ob-hero-sub,
            .ob-step-desc,
            .ob-feature-desc,
            .ob-soft-note,
            .ob-mini-label,
            .ob-provider-tagline,
            .ob-provider-count,
            .ob-loc-sub,
            .ob-outro-sub,
            .adv-details summary {
              font-size: calc(13.5px * var(--m3-fs, 1)) !important;
              line-height: 1.48 !important;
            }
            .ai-card-summary {
              max-width: 175px !important;
            }
            .acc-status-pill,
            .mode-pill,
            .account-tag,
            .ai-active-tag,
            .sign-type-pill,
            .sign-status-pill,
            .sign-history-latest-tag,
            .sign-history-record-type,
            .ob-step-pill,
            .ob-chip,
            .ob-provider-badge {
              font-size: calc(12.5px * var(--m3-fs, 1)) !important;
              padding: 3px 10px !important;
              line-height: 1.3 !important;
            }
            .stopwatch-stage {
              font-size: calc(14px * var(--m3-fs, 1)) !important;
            }
            .stopwatch-clock {
              font-size: calc(16px * var(--m3-fs, 1)) !important;
            }
            .ob-hero-title {
              font-size: calc(22px * var(--m3-fs, 1)) !important;
              line-height: 1.3 !important;
            }
            .ob-outro-title {
              font-size: calc(21px * var(--m3-fs, 1)) !important;
              line-height: 1.3 !important;
            }
            .ob-step-title {
              font-size: calc(19px * var(--m3-fs, 1)) !important;
              line-height: 1.35 !important;
            }
            .sign-code-single {
              font-size: calc(22px * var(--m3-fs, 1)) !important;
            }
            .toast {
              font-size: calc(14px * var(--m3-fs, 1)) !important;
              padding: 10px 16px !important;
            }
            .btn {
              min-height: 44px !important;
              border-radius: 999px !important;
              border: none !important;
              background: ${colorScheme.secondaryContainer.hex()} !important;
              color: ${colorScheme.onSecondaryContainer.hex()} !important;
              font-size: calc(14.5px * var(--m3-fs, 1)) !important;
              font-weight: 600 !important;
              padding: 8px 16px !important;
              transition: transform 180ms cubic-bezier(0.34, 1.36, 0.64, 1.0), opacity 160ms ease !important;
            }
            .btn:active:not(:disabled) {
              transform: scale(0.96) !important;
              border-radius: 16px !important;
            }
            .btn-lg {
              min-height: 50px !important;
              height: auto !important;
              font-size: calc(15.5px * var(--m3-fs, 1)) !important;
              line-height: 1.35 !important;
              white-space: normal !important;
              text-align: center !important;
              padding: 11px 16px !important;
              border-radius: 999px !important;
            }
            .tab-panel {
              gap: 12px !important;
              min-height: auto !important;
            }
            .card {
              flex-shrink: 0 !important;
            }
            .action-stack {
              gap: 10px !important;
            }
            .mode-banner {
              padding: 10px 12px !important;
              gap: 10px !important;
            }
            .exam-timed-box {
              padding: 12px 14px !important;
              gap: 10px !important;
              margin-top: 2px !important;
              overflow: hidden !important;
            }
            .exam-timed-box .check-row {
              align-items: flex-start !important;
            }
            .exam-timed-row {
              padding-left: 0 !important;
              gap: 8px !important;
              row-gap: 8px !important;
            }
            .exam-timed-row .btn-xs {
              min-height: 34px !important;
              padding: 4px 12px !important;
            }
            .neo-plugin-row {
              display: grid !important;
              grid-template-columns: repeat(2, 1fr) !important;
              gap: 6px !important;
              margin-top: 2px !important;
            }
            .neo-plugin-progress {
              display: flex !important;
              flex-direction: column !important;
              gap: 4px !important;
              padding: 8px 12px !important;
              border-radius: 16px !important;
              background: ${colorScheme.surfaceContainerHigh.hex()} !important;
            }
            .neo-plugin-progress.hidden {
              display: none !important;
            }
            .neo-plugin-msg {
              font-size: calc(13px * var(--m3-fs, 1)) !important;
              color: ${colorScheme.onSurfaceVariant.hex()} !important;
              line-height: 1.4 !important;
              word-break: break-word !important;
            }
            .btn-primary {
              background: ${colorScheme.primary.hex()} !important;
              color: ${colorScheme.onPrimary.hex()} !important;
            }
            .btn-success {
              background: ${colorScheme.tertiaryContainer.hex()} !important;
              color: ${colorScheme.onTertiaryContainer.hex()} !important;
            }
            .btn-danger {
              background: ${colorScheme.errorContainer.hex()} !important;
              color: ${colorScheme.onErrorContainer.hex()} !important;
            }
            .btn-xs, .btn-sm {
              min-height: 38px !important;
              font-size: calc(14px * var(--m3-fs, 1)) !important;
              padding: 6px 14px !important;
            }
            .input, .fluent-select-trigger {
              min-height: 46px !important;
              border-radius: 16px !important;
              border: 1px solid ${colorScheme.outlineVariant.hex()} !important;
              background: ${colorScheme.surfaceContainerHighest.hex()} !important;
              color: ${colorScheme.onSurface.hex()} !important;
              font-size: calc(15px * var(--m3-fs, 1)) !important;
              padding: 10px 14px !important;
              transition: border-color 200ms cubic-bezier(0.2, 0.0, 0.0, 1.0), box-shadow 200ms cubic-bezier(0.2, 0.0, 0.0, 1.0) !important;
            }
            .pwd-input-wrap > .input.pwd-input-field {
              padding-right: 44px !important;
            }
            .pwd-eye-btn {
              right: 6px !important;
              width: 34px !important;
              height: 34px !important;
              color: ${colorScheme.onSurfaceVariant.hex()} !important;
            }
            .input.exam-min-input {
              width: 72px !important;
              flex: 0 0 72px !important;
              min-height: 36px !important;
              padding: 5px 8px !important;
              text-align: center !important;
            }
            .fluent-option {
              font-size: calc(15px * var(--m3-fs, 1)) !important;
              padding: 11px 14px !important;
            }
            .mode-banner, .stopwatch-box, .account-item, .sign-activity-item, .exam-timed-box, .sign-history-course, .sign-history-record {
              border-radius: 20px !important;
              border: none !important;
              background: ${colorScheme.surfaceContainerHigh.hex()} !important;
            }
            .sign-history-course.is-latest {
              background: rgba(46, 125, 50, 0.16) !important;
              border: 1px solid rgba(46, 125, 50, 0.45) !important;
            }
            .sign-history-course:hover,
            .sign-history-course:focus {
              outline: none !important;
              box-shadow: none !important;
            }
            .log-box, .output-box {
              border-radius: 18px !important;
              border: 1px solid ${colorScheme.outlineVariant.hex()} !important;
              background: ${colorScheme.surface.hex()} !important;
              font-size: calc(13px * var(--m3-fs, 1)) !important;
              line-height: 1.55 !important;
              -webkit-overflow-scrolling: touch !important;
              touch-action: pan-y !important;
            }
            .sign-support-tag {
              font-size: calc(13px * var(--m3-fs, 1)) !important;
              padding: 4px 10px !important;
            }
            .sign-guide-modal-card .modal-header {
              font-size: calc(17px * var(--m3-fs, 1)) !important;
              padding: 14px 16px !important;
            }
            .sign-guide-name {
              font-size: calc(16px * var(--m3-fs, 1)) !important;
            }
            .sign-guide-badge {
              font-size: calc(12.5px * var(--m3-fs, 1)) !important;
              padding: 2px 9px !important;
            }
            .sign-guide-desc,
            .sign-guide-bullets {
              font-size: calc(14.5px * var(--m3-fs, 1)) !important;
              line-height: 1.65 !important;
            }
            .sign-guide-item {
              border-radius: 16px !important;
              padding: 12px 14px !important;
            }
            .modal-card {
              border-radius: 28px !important;
              border: none !important;
              background: ${colorScheme.surfaceContainerHigh.hex()} !important;
            }
            .fluent-flyout {
              border-radius: 20px !important;
              background: ${colorScheme.surfaceContainerHighest.hex()} !important;
              border: 1px solid ${colorScheme.outlineVariant.hex()} !important;
              animation: win11Reveal 220ms cubic-bezier(0.05, 0.7, 0.1, 1.0) both !important;
            }
            * {
              corner-shape: round !important;
            }
            /* Legacy Android WebView (Chrome < 84) flexbox gap polyfill — ZERO effect on modern phones! */
            html.legacy-no-flex-gap .tab-panel > * + * {
              margin-top: 12px !important;
            }
            html.legacy-no-flex-gap .card > * + *,
            html.legacy-no-flex-gap .ai-card-body > * + *,
            html.legacy-no-flex-gap .form-col > * + *,
            html.legacy-no-flex-gap .account-list > * + *,
            html.legacy-no-flex-gap .sign-activity-list > * + *,
            html.legacy-no-flex-gap .sign-history-list > * + *,
            html.legacy-no-flex-gap .modal-body > * + * {
              margin-top: 10px !important;
            }
            html.legacy-no-flex-gap .form-row > * + *,
            html.legacy-no-flex-gap .inline-row > * + *,
            html.legacy-no-flex-gap .btn-row > * + *,
            html.legacy-no-flex-gap .settings-footer-row > * + *,
            html.legacy-no-flex-gap .card-title-row > * + *,
            html.legacy-no-flex-gap .mode-banner > * + *,
            html.legacy-no-flex-gap .ai-card-right > * + * {
              margin-left: 10px !important;
            }
            html.legacy-no-flex-gap .settings-footer-row {
              margin-top: 14px !important;
            }
            /* Compact-width phones (<= 380dp, e.g. 1080p@3x iQOO/Redmi): match flagship 411dp visual proportion */
            @media (max-width: 380px) {
              :root, :root[data-theme="dark"], :root[data-theme="light"] {
                --m3-fs: calc($scaleStr * 0.92);
              }
              .tab-content {
                padding: 10px 12px 36px !important;
              }
              .card {
                padding: 14px !important;
                border-radius: 20px !important;
              }
              .ai-card-header {
                padding: 12px 14px !important;
              }
              .ai-card-body {
                padding: 10px 14px 14px !important;
              }
              .form-row > label {
                min-width: calc(70px * var(--m3-fs, 1)) !important;
                max-width: 104px !important;
              }
              .ai-card-summary {
                max-width: 140px !important;
              }
              .ob-shell {
                padding: 16px 14px 14px !important;
              }
              .ob-footer .btn {
                padding-left: 12px !important;
                padding-right: 12px !important;
              }
            }
        """.trimIndent()

        val themeMode = if (isDark) "dark" else "light"
        return """
            (function(){
              try {
                document.documentElement.dataset.theme = '$themeMode';
                document.documentElement.dataset.mica = 'off';
                // Runtime flexbox gap feature detection (only activates polyfill on Chrome < 84 WebView)
                try {
                  var _fg = document.createElement('div');
                  _fg.style.cssText = 'display:flex;flex-direction:column;row-gap:1px;position:absolute;visibility:hidden;pointer-events:none;';
                  _fg.appendChild(document.createElement('div'));
                  _fg.appendChild(document.createElement('div'));
                  if (document.body) {
                    document.body.appendChild(_fg);
                    var _hasFlexGap = (_fg.scrollHeight === 1);
                    _fg.parentNode.removeChild(_fg);
                    document.documentElement.classList.toggle('legacy-no-flex-gap', !_hasFlexGap);
                  }
                } catch(_) {}
                var st = document.getElementById('__neo_android_m3_skin');
                if (!st) {
                  st = document.createElement('style');
                  st.id = '__neo_android_m3_skin';
                  document.head.appendChild(st);
                }
                st.textContent = ${JSONObject.quote(css)};

                // Android-only enhancement: inject manual OAuth authorization code input + smart paste/auto-submit into #authFlowBox
                // (uses existing POST /api/cli/auth/stdin without touching shared web/index.html)
                var modalAuthEl = document.getElementById('modalAuth');
                var authFlowBoxEl = document.getElementById('authFlowBox');
                var modalBody = authFlowBoxEl || document.querySelector('#modalAuth .modal-body');
                if (modalBody && !document.getElementById('__neo_android_auth_code_box')) {
                  var box = document.createElement('div');
                  box.id = '__neo_android_auth_code_box';
                  box.style.cssText = 'margin-top:12px;padding:12px;border-radius:18px;background:var(--card);display:flex;flex-direction:column;gap:8px;';

                  var lbl = document.createElement('div');
                  lbl.textContent = '授权代码';
                  lbl.style.cssText = 'font-size:calc(13px * var(--m3-fs, 1));color:var(--muted);line-height:1.45;';

                  var row = document.createElement('div');
                  row.style.cssText = 'display:flex;gap:8px;align-items:center;';

                  var inp = document.createElement('input');
                  inp.id = '__neo_android_auth_code_input';
                  inp.className = 'input';
                  inp.type = 'text';
                  inp.autocomplete = 'off';
                  inp.placeholder = '粘贴授权码...';
                  inp.style.cssText = 'flex:1;min-width:0;';

                  var btn = document.createElement('button');
                  btn.id = '__neo_android_auth_code_btn';
                  btn.type = 'button';
                  btn.className = 'btn btn-primary btn-sm';
                  btn.textContent = '粘贴并提交代码';
                  btn.style.cssText = 'flex-shrink:0;';

                  var tip = document.createElement('div');
                  tip.id = '__neo_android_auth_code_tip';
                  tip.style.cssText = 'font-size:calc(13px * var(--m3-fs, 1));color:var(--text-accent);display:none;';

                  var authSubmitting = false;
                  var preAuthClipSnapshot = '';
                  var lastAutoSubmittedClip = '';
                  var lastGlobalSubmittedClip = '';

                  function syncAuthBtnLabel() {
                    if (authSubmitting) return;
                    var hasText = (inp.value || '').trim().length > 0;
                    btn.textContent = hasText ? '提交代码' : '粘贴并提交代码';
                  }

                  async function readAndroidClipboard() {
                    try {
                      if (window.AndroidAuthClipboardBridge && window.AndroidAuthClipboardBridge.readClipboardText) {
                        var nativeTxt = window.AndroidAuthClipboardBridge.readClipboardText();
                        if (typeof nativeTxt === 'string') return nativeTxt.trim();
                      }
                    } catch (_) {}
                    try {
                      if (navigator.clipboard && navigator.clipboard.readText) {
                        var webTxt = await navigator.clipboard.readText();
                        if (typeof webTxt === 'string') return webTxt.trim();
                      }
                    } catch (_) {}
                    return '';
                  }

                  function looksLikeOAuthPayload(text, changedSinceOpen) {
                    if (!text || text.length < 10 || text.length > 2048) return false;
                    if (/[\r\n]/.test(text)) return false;
                    var low = text.toLowerCase();
                    if ((low.indexOf('http://localhost:') === 0 || low.indexOf('http://127.0.0.1:') === 0) &&
                        (low.indexOf('code=') !== -1 || low.indexOf('state=') !== -1 || low.indexOf('callback') !== -1 || low.indexOf('oauth') !== -1)) {
                      return true;
                    }
                    // Only accept known provider codes when newly copied or matching current provider
                    var curTitle = (document.getElementById('authTitle') && document.getElementById('authTitle').textContent || '').toLowerCase();
                    // Google OAuth manual code (4/0A... or 4/...)
                    if (/^4\/[A-Za-z0-9._~\/+=-]{16,}$/.test(text)) {
                      return changedSinceOpen || curTitle.indexOf('agy') !== -1;
                    }
                    // Claude Code manual auth code (<code>#<state>)
                    if (/^[A-Za-z0-9._~\/+=-]{12,}#[A-Za-z0-9._~\/+=-]{8,}$/.test(text)) {
                      return changedSinceOpen || curTitle.indexOf('claude') !== -1;
                    }
                    // Newly copied single-line OAuth code / token after browser launch
                    if (changedSinceOpen && /^[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]{16,600}$/.test(text) && !/^https?:\/\/(?!localhost|127\.0\.0\.1)/i.test(text)) {
                      return true;
                    }
                    return false;
                  }

                  async function submitAuthCode(overrideVal, isAuto) {
                    if (authSubmitting) return;
                    var val = (overrideVal !== undefined && overrideVal !== null ? String(overrideVal) : (inp.value || '')).trim();
                    if (!val) {
                      var clip = await readAndroidClipboard();
                      if (!clip) {
                        tip.style.display = 'block';
                        tip.textContent = '剪贴板为空，请先复制浏览器中的授权码或回调链接';
                        return;
                      }
                      inp.value = clip;
                      val = clip;
                    }
                    authSubmitting = true;
                    btn.disabled = true;
                    btn.textContent = '提交中...';
                    if (isAuto) {
                      tip.style.display = 'block';
                      tip.textContent = '已自动识别剪贴板授权码，正在提交...';
                    }
                    try {
                      var res = await fetch('/api/cli/auth/stdin', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ text: val })
                      });
                      var data = await res.json();
                      tip.style.display = 'block';
                      tip.textContent = data.message || (data.ok ? '已提交，等待授权生效...' : '提交失败');
                      if (data.ok) {
                        lastAutoSubmittedClip = val;
                        lastGlobalSubmittedClip = val;
                        inp.value = '';
                      }
                    } catch (err) {
                      tip.style.display = 'block';
                      tip.textContent = '发送失败：' + (err && err.message ? err.message : err);
                    } finally {
                      authSubmitting = false;
                      btn.disabled = false;
                      syncAuthBtnLabel();
                    }
                  }

                  function isAuthFlowVisible() {
                    if (!modalAuthEl || modalAuthEl.classList.contains('hidden')) return false;
                    if (authFlowBoxEl && authFlowBoxEl.classList.contains('hidden')) return false;
                    return true;
                  }

                  window.__neoAndroidCheckAuthClipboard = async function() {
                    try {
                      if (!isAuthFlowVisible()) return;
                      if (authSubmitting) return;
                      if ((inp.value || '').trim().length > 0) return;
                      var clip = await readAndroidClipboard();
                      if (!clip || clip === lastAutoSubmittedClip || clip === lastGlobalSubmittedClip) return;
                      var changed = clip !== preAuthClipSnapshot;
                      if (!looksLikeOAuthPayload(clip, changed)) return;
                      inp.value = clip;
                      syncAuthBtnLabel();
                      await submitAuthCode(clip, true);
                    } catch (_) {}
                  };

                  if (modalAuthEl && typeof MutationObserver !== 'undefined') {
                    var wasFlowVisible = isAuthFlowVisible();
                    var onAuthVisChange = function() {
                      var nowFlowVisible = isAuthFlowVisible();
                      if (!wasFlowVisible && nowFlowVisible) {
                        inp.value = '';
                        tip.style.display = 'none';
                        lastAutoSubmittedClip = '';
                        syncAuthBtnLabel();
                        readAndroidClipboard().then(function(c) { preAuthClipSnapshot = c || ''; });
                      }
                      wasFlowVisible = nowFlowVisible;
                    };
                    var authVisObs = new MutationObserver(onAuthVisChange);
                    authVisObs.observe(modalAuthEl, { attributes: true, attributeFilter: ['class'] });
                    if (authFlowBoxEl) {
                      authVisObs.observe(authFlowBoxEl, { attributes: true, attributeFilter: ['class'] });
                    }
                  }

                  inp.addEventListener('input', syncAuthBtnLabel);
                  inp.addEventListener('change', syncAuthBtnLabel);
                  inp.addEventListener('paste', function() { setTimeout(syncAuthBtnLabel, 20); });
                  inp.addEventListener('cut', function() { setTimeout(syncAuthBtnLabel, 20); });
                  btn.addEventListener('click', function() { submitAuthCode(null, false); });
                  inp.addEventListener('keydown', function(ev) {
                    if (ev.key === 'Enter') { ev.preventDefault(); submitAuthCode(null, false); }
                  });
                  syncAuthBtnLabel();

                  row.appendChild(inp);
                  row.appendChild(btn);
                  box.appendChild(lbl);
                  box.appendChild(row);
                  box.appendChild(tip);

                  var detailsEl = modalBody.querySelector('details');
                  if (detailsEl) {
                    modalBody.insertBefore(box, detailsEl);
                  } else {
                    modalBody.appendChild(box);
                  }
                }

                // Android-only: inject "下载插件 / 卸载插件" row under each CLI AI card (agy / claude / codex)
                var cliPluginCards = [
                  { target: 'agy', cardId: 'aiCardAgy' },
                  { target: 'claude', cardId: 'aiCardClaude' },
                  { target: 'codex', cardId: 'aiCardCodex' }
                ];
                cliPluginCards.forEach(function(item) {
                  var cardEl = document.getElementById(item.cardId);
                  var btnGrid = cardEl ? cardEl.querySelector('.btn-grid') : null;
                  if (btnGrid && !document.getElementById('__neo_plugin_row_' + item.target)) {
                    var pRow = document.createElement('div');
                    pRow.id = '__neo_plugin_row_' + item.target;
                    pRow.className = 'neo-plugin-row';

                    var dlBtn = document.createElement('button');
                    dlBtn.type = 'button';
                    dlBtn.id = '__neo_plugin_dl_' + item.target;
                    dlBtn.className = 'btn btn-sm';
                    dlBtn.textContent = '下载插件';
                    dlBtn.addEventListener('click', function() {
                      var mode = dlBtn.getAttribute('data-action-mode') || 'download';
                      if (mode === 'check-update') {
                        if (window.AndroidCliPluginBridge && window.AndroidCliPluginBridge.checkPluginUpdate) {
                          window.AndroidCliPluginBridge.checkPluginUpdate(item.target);
                        }
                      } else if (window.AndroidCliPluginBridge && window.AndroidCliPluginBridge.downloadPlugin) {
                        window.AndroidCliPluginBridge.downloadPlugin(item.target);
                      }
                    });

                    var unBtn = document.createElement('button');
                    unBtn.type = 'button';
                    unBtn.id = '__neo_plugin_un_' + item.target;
                    unBtn.className = 'btn btn-sm';
                    unBtn.textContent = '卸载插件';
                    unBtn.disabled = true;
                    unBtn.addEventListener('click', function() {
                      if (window.AndroidCliPluginBridge && window.AndroidCliPluginBridge.uninstallPlugin) {
                        window.AndroidCliPluginBridge.uninstallPlugin(item.target);
                      }
                    });

                    pRow.appendChild(dlBtn);
                    pRow.appendChild(unBtn);

                    var progBox = document.createElement('div');
                    progBox.id = '__neo_plugin_prog_' + item.target;
                    progBox.className = 'neo-plugin-progress hidden';

                    var progMsg = document.createElement('div');
                    progMsg.id = '__neo_plugin_msg_' + item.target;
                    progMsg.className = 'neo-plugin-msg';

                    var progTrack = document.createElement('div');
                    progTrack.className = 'progress-track';
                    var progBar = document.createElement('div');
                    progBar.id = '__neo_plugin_bar_' + item.target;
                    progBar.className = 'progress-bar';
                    progBar.style.width = '0%';
                    progTrack.appendChild(progBar);

                    progBox.appendChild(progMsg);
                    progBox.appendChild(progTrack);

                    btnGrid.insertAdjacentElement('afterend', pRow);
                    pRow.insertAdjacentElement('afterend', progBox);
                  }
                });

                window.__neoAndroidRefreshPlugins = function(rawJson) {
                  try {
                    var parsed = typeof rawJson === 'string' ? JSON.parse(rawJson) : rawJson;
                    if (!parsed || typeof parsed !== 'object') return;
                    ['agy', 'claude', 'codex'].forEach(function(t) {
                      var st = parsed[t];
                      if (!st) return;
                      var dlBtn = document.getElementById('__neo_plugin_dl_' + t);
                      var unBtn = document.getElementById('__neo_plugin_un_' + t);
                      var progBox = document.getElementById('__neo_plugin_prog_' + t);
                      var progMsg = document.getElementById('__neo_plugin_msg_' + t);
                      var progBar = document.getElementById('__neo_plugin_bar_' + t);
                      if (dlBtn) {
                        var busy = !!st.downloading || !!st.checkingUpdate;
                        dlBtn.disabled = busy;
                        if (st.downloading) {
                          dlBtn.setAttribute('data-action-mode', 'download');
                          dlBtn.className = 'btn btn-sm';
                          dlBtn.textContent = st.installed ? '更新中...' : '下载中...';
                        } else if (st.checkingUpdate) {
                          dlBtn.setAttribute('data-action-mode', 'check-update');
                          dlBtn.className = 'btn btn-sm';
                          dlBtn.textContent = '检查中...';
                        } else if (st.installed && st.updateAvailable) {
                          dlBtn.setAttribute('data-action-mode', 'update');
                          dlBtn.className = 'btn btn-sm btn-primary';
                          dlBtn.textContent = '更新插件';
                        } else if (st.installed) {
                          dlBtn.setAttribute('data-action-mode', 'check-update');
                          dlBtn.className = 'btn btn-sm';
                          dlBtn.textContent = '检查更新';
                        } else {
                          dlBtn.setAttribute('data-action-mode', 'download');
                          dlBtn.className = 'btn btn-sm';
                          dlBtn.textContent = '下载插件';
                        }
                      }
                      if (unBtn) {
                        unBtn.disabled = !st.installed || !!st.downloading || !!st.checkingUpdate;
                      }
                      if (progBox && progMsg && progBar) {
                        var showProg = !!st.downloading || !!st.checkingUpdate ||
                          (st.message && (st.message.indexOf('失败') !== -1 || st.message.indexOf('新版本') !== -1 || st.message.indexOf('最新版本') !== -1));
                        if (showProg) {
                          progBox.classList.remove('hidden');
                          progMsg.textContent = st.message || '正在下载插件...';
                          var pct = st.checkingUpdate ? 65 : (typeof st.percent === 'number' && st.percent >= 0 ? Math.min(100, st.percent) : (st.downloading ? 35 : 100));
                          progBar.style.width = pct + '%';
                        } else {
                          progBox.classList.add('hidden');
                        }
                      }
                    });
                  } catch (_) {}
                };

                try {
                  if (window.AndroidCliPluginBridge && window.AndroidCliPluginBridge.getPluginStatusesJson) {
                    window.__neoAndroidRefreshPlugins(window.AndroidCliPluginBridge.getPluginStatusesJson());
                  }
                } catch (_) {}

                // Android-only: inject "开启灵动岛" quick jump button above .settings-footer-row in 账号与 AI 设置
                var footerRow = document.querySelector('#tab-settings .settings-footer-row');
                if (footerRow && !document.getElementById('__neo_android_live_island_btn')) {
                  var liveBtn = document.createElement('button');
                  liveBtn.type = 'button';
                  liveBtn.id = '__neo_android_live_island_btn';
                  liveBtn.className = 'btn btn-primary';
                  liveBtn.style.cssText = 'width:100%;min-height:46px;display:flex;align-items:center;justify-content:space-between;padding:0 16px;margin-top:12px;margin-bottom:4px;font-size:calc(14.5px * var(--m3-fs, 1));';
                  var liveLeft = document.createElement('span');
                  liveLeft.id = '__neo_android_live_island_label';
                  liveLeft.textContent = '开启灵动岛';
                  liveLeft.style.fontWeight = '600';
                  var liveRight = document.createElement('span');
                  liveRight.id = '__neo_android_live_island_state';
                  liveRight.textContent = '去设置 ›';
                  liveRight.style.cssText = 'font-size:calc(12.5px * var(--m3-fs, 1));opacity:0.9;';
                  liveBtn.appendChild(liveLeft);
                  liveBtn.appendChild(liveRight);
                  liveBtn.addEventListener('click', function() {
                    if (window.AndroidLiveUpdateBridge && window.AndroidLiveUpdateBridge.openSettings) {
                      window.AndroidLiveUpdateBridge.openSettings();
                    }
                  });
                  footerRow.parentNode.insertBefore(liveBtn, footerRow);
                }
                window.__neoAndroidRefreshLiveUpdateBtn = function() {
                  try {
                    if (!window.AndroidLiveUpdateBridge || !window.AndroidLiveUpdateBridge.getStatusJson) return;
                    var info = JSON.parse(window.AndroidLiveUpdateBridge.getStatusJson());
                    var lbl = document.getElementById('__neo_android_live_island_label');
                    var st = document.getElementById('__neo_android_live_island_state');
                    var btn = document.getElementById('__neo_android_live_island_btn');
                    if (btn) {
                      btn.style.display = 'flex';
                      btn.className = info.enabled ? 'btn' : 'btn btn-primary';
                    }
                    if (lbl) {
                      lbl.textContent = '开启灵动岛';
                    }
                    if (st) {
                      if (info.brandKey === 'samsung') {
                        st.textContent = info.enabled ? '已开启 · 查看说明 ›' : '查看开启步骤 ›';
                      } else {
                        st.textContent = info.enabled ? '已开启 · 去调整 ›' : '去设置 ›';
                      }
                    }
                  } catch (_) {}
                };
                window.__neoAndroidRefreshLiveUpdateBtn();

                // Android-only: place "日志导出" beside "重新查看使用教程" in .settings-footer-row (50% / 50%)
                if (footerRow && !document.getElementById('__neo_android_debug_log_btn')) {
                  var dbgBtn = document.createElement('button');
                  dbgBtn.type = 'button';
                  dbgBtn.id = '__neo_android_debug_log_btn';
                  dbgBtn.className = 'btn btn-xs';
                  dbgBtn.textContent = '日志导出';
                  dbgBtn.addEventListener('click', function() {
                    if (window.AndroidDebugLogBridge && window.AndroidDebugLogBridge.exportLogs) {
                      window.AndroidDebugLogBridge.exportLogs();
                    }
                  });
                  footerRow.appendChild(dbgBtn);
                }

                // Android-only: ensure desktop CLI source rows stay hidden & clear sticky focus on collapsible cards
                ['cfgAgySource', 'cfgClaudeSource', 'cfgCodexSource'].forEach(function(id) {
                  var el = document.getElementById(id);
                  var row = el && el.closest ? el.closest('.form-row') : null;
                  if (row) row.style.display = 'none';
                });
                if (!window.__neoAndroidCardBlurBound) {
                  window.__neoAndroidCardBlurBound = true;
                  document.addEventListener('click', function(ev) {
                    var hdr = ev.target && ev.target.closest ? ev.target.closest('.ai-card-header') : null;
                    if (hdr && typeof hdr.blur === 'function') {
                      setTimeout(function() { try { hdr.blur(); } catch (_) {} }, 120);
                    }
                  }, true);
                  document.addEventListener('focusin', function(ev) {
                    var t = ev.target;
                    if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA') && typeof t.scrollIntoView === 'function') {
                      setTimeout(function() {
                        try { t.scrollIntoView({ behavior: 'smooth', block: 'center' }); } catch (_) {}
                      }, 220);
                    }
                  }, true);
                }

                // Android-only: polyfill navigator.mediaDevices.getDisplayMedia via native MediaProjection
                // (video-only, ZERO audio capture, exact same 65ms QR scan cadence as Windows)
                if (window.AndroidScreenShare && !window.__neoAndroidScreenSharePolyfilled) {
                  window.__neoAndroidScreenSharePolyfilled = true;
                  var pendingResolve = null;
                  var pendingReject = null;
                  var activeTrack = null;
                  var activeStream = null;
                  var shareCanvas = document.createElement('canvas');
                  shareCanvas.width = 540;
                  shareCanvas.height = 960;
                  var shareCtx = shareCanvas.getContext('2d');
                  var frameImg = new Image();
                  var frameBusy = false;

                  window.__neoAndroidScreenCanvas = shareCanvas;
                  window.__neoAndroidScreenShareActive = false;

                  // Ensure background QR decoding still reads live canvas frames even if <video> pauses in background
                  var origDrawImage = CanvasRenderingContext2D.prototype.drawImage;
                  CanvasRenderingContext2D.prototype.drawImage = function(img) {
                    if (window.__neoAndroidScreenShareActive && img && img.id === 'screenQrVideo' && shareCanvas.width > 0 && shareCanvas.height > 0) {
                      var args = Array.prototype.slice.call(arguments);
                      args[0] = shareCanvas;
                      return origDrawImage.apply(this, args);
                    }
                    return origDrawImage.apply(this, arguments);
                  };

                  window.__neoAndroidScreenShareOnStarted = function(w, h) {
                    try {
                      shareCanvas.width = Math.max(16, w || 540);
                      shareCanvas.height = Math.max(16, h || 960);
                      if (shareCtx) {
                        shareCtx.fillStyle = '#000';
                        shareCtx.fillRect(0, 0, shareCanvas.width, shareCanvas.height);
                      }
                      window.__neoAndroidScreenShareActive = true;
                      var stream = shareCanvas.captureStream ? shareCanvas.captureStream(16) : new MediaStream();
                      var tracks = stream.getVideoTracks ? stream.getVideoTracks() : [];
                      var track = tracks[0] || null;
                      activeStream = stream;
                      activeTrack = track;
                      if (track) {
                        var origStop = track.stop.bind(track);
                        track.stop = function() {
                          window.__neoAndroidScreenShareActive = false;
                          try { window.AndroidScreenShare.stopScreenShare(); } catch (_) {}
                          try { origStop(); } catch (_) {}
                        };
                      }
                      if (pendingResolve) {
                        var resFn = pendingResolve;
                        pendingResolve = null;
                        pendingReject = null;
                        resFn(stream);
                      }
                    } catch (err) {
                      if (pendingReject) {
                        var rejFn = pendingReject;
                        pendingResolve = null;
                        pendingReject = null;
                        rejFn(err);
                      }
                    }
                  };

                  window.__neoAndroidScreenShareOnFrame = function(b64Jpeg) {
                    if (!window.__neoAndroidScreenShareActive || !b64Jpeg || frameBusy) return;
                    frameBusy = true;
                    frameImg.onload = function() {
                      try {
                        if (frameImg.naturalWidth > 0 && frameImg.naturalHeight > 0) {
                          if (shareCanvas.width !== frameImg.naturalWidth || shareCanvas.height !== frameImg.naturalHeight) {
                            shareCanvas.width = frameImg.naturalWidth;
                            shareCanvas.height = frameImg.naturalHeight;
                          }
                          if (shareCtx) {
                            shareCtx.drawImage(frameImg, 0, 0);
                          }
                        }
                      } catch (_) {}
                      frameBusy = false;
                    };
                    frameImg.onerror = function() { frameBusy = false; };
                    frameImg.src = 'data:image/jpeg;base64,' + b64Jpeg;
                  };

                  window.__neoAndroidScreenShareOnError = function(name, msg) {
                    window.__neoAndroidScreenShareActive = false;
                    if (pendingReject) {
                      var rejFn = pendingReject;
                      pendingResolve = null;
                      pendingReject = null;
                      var e = new Error(msg || '屏幕共享失败');
                      e.name = name || 'NotAllowedError';
                      rejFn(e);
                    }
                  };

                  window.__neoAndroidScreenShareOnEnded = function() {
                    window.__neoAndroidScreenShareActive = false;
                    if (activeTrack && typeof activeTrack.onended === 'function') {
                      try { activeTrack.onended(); } catch (_) {}
                    }
                    activeTrack = null;
                    activeStream = null;
                  };

                  if (!navigator.mediaDevices) {
                    try { Object.defineProperty(navigator, 'mediaDevices', { value: {}, configurable: true }); } catch (_) {}
                  }
                  if (navigator.mediaDevices) {
                    navigator.mediaDevices.getDisplayMedia = function() {
                      return new Promise(function(resolve, reject) {
                        pendingResolve = resolve;
                        pendingReject = reject;
                        try {
                          window.AndroidScreenShare.startScreenShare();
                        } catch (err) {
                          pendingResolve = null;
                          pendingReject = null;
                          reject(err);
                        }
                      });
                    };
                  }
                }
              } catch(e) {}
            })();
        """.trimIndent()
    }

    fun buildSwitchTabJs(tabKey: String): String {
        val safeKey = when (tabKey) {
            "sign", "settings" -> tabKey
            else -> "console"
        }
        return """
            (function(){
              try {
                // Auto-collapse all collapsible cards whenever switching major tabs
                document.querySelectorAll('.ai-card').forEach(function(c){
                  c.classList.add('collapsed');
                });
                if (typeof window.__neoCloseSignHistoryDetail === 'function') {
                  window.__neoCloseSignHistoryDetail();
                }
                var btn = document.querySelector('.tab-btn[data-tab="$safeKey"]');
                if (btn) {
                  btn.click();
                } else {
                  document.querySelectorAll('.tab-panel').forEach(function(p){
                    p.classList.toggle('active', p.id === 'tab-$safeKey');
                  });
                }
              } catch(e) {}
            })();
        """.trimIndent()
    }
}
