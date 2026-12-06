"""Pure standard-library local HTTP + SSE server serving neo/web/ and /api/*."""

from __future__ import annotations

import base64
import json
import mimetypes
import platform
import queue
import re
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote, urlparse

from .ai_engine import (
    OPENAI_API_SPECS,
    check_api_provider_status,
    check_deepseek_status,
    fetch_available_models,
    pick_preferred_api_model,
    pick_preferred_deepseek_model,
    recognize_gesture_from_image,
)
from .bridge import CHAOXING_HOME_URL, PipelineController
from .cli_manager import (
    CLI_DISPLAY_NAMES,
    CLI_STATUS_TIMEOUT_SEC,
    check_cli_status,
    cli_auth_manager,
    cli_installer,
    get_local_cli_auth_hint,
    get_portable_cli_path,
    invoke_cli_prompt,
    uninstall_portable_cli,
)
from .config import (
    append_sign_history,
    delete_saved_account,
    delete_sign_location,
    get_presets_payload,
    group_agy_models,
    load_codex_models,
    load_config,
    load_sign_history,
    save_config,
    set_cached_agy_models,
    upsert_saved_account,
    upsert_sign_location,
)
from .paths import DATA_DIR, LOG_FILE, QUESTION_CACHE_FILE, WEB_DIR, event_bus
from .sign_engine import (
    ChaoxingSignClient,
    locate_current_position,
    parse_lat_lon,
    search_chinese_places,
)

from .wallpaper import (
    current_summary as wallpaper_current_summary,
    custom_file as wallpaper_custom_file,
    item_file as wallpaper_item_file,
    preview_file as wallpaper_preview_file,
    public_summary as wallpaper_summary,
    save_custom as wallpaper_save_custom,
    scan as scan_wallpapers,
)


def _mask_secret(value: str, head: int = 3, tail: int = 4) -> str:
    s = (value or "").strip()
    if not s:
        return "(未配置)"
    if len(s) <= head + tail:
        return "*" * len(s)
    return f"{s[:head]}****{s[-tail:]}"


def _build_debug_log_bundle(controller: PipelineController) -> tuple[str, str]:
    """Assemble a single sanitized debug log file combining runtime state and the unified 2 MB app.log."""
    now_str = time.strftime("%Y-%m-%d %H:%M:%S")
    filename = f"xxtcracked_debug_{time.strftime('%Y%m%d_%H%M%S')}.log"
    cfg = load_config()
    page_mode = controller.get_page_mode() or {}
    task_state = controller.get_task_state() or {}
    saved_accounts = cfg.get("saved_accounts") or []
    masked_accounts = [
        _mask_secret(str(acc.get("username") or ""), 3, 2)
        for acc in saved_accounts
        if isinstance(acc, dict) and str(acc.get("username") or "").strip()
    ]
    sign_locations = cfg.get("sign_locations") or []

    sanitized_cfg = {
        "ai_provider": cfg.get("ai_provider", ""),
        "deepseek_api_key": _mask_secret(str(cfg.get("deepseek_api_key") or ""), 4, 4),
        "deepseek_model": cfg.get("deepseek_model", ""),
        "deepseek_reasoning_effort": cfg.get("deepseek_reasoning_effort", ""),
        "qwen_api_key": _mask_secret(str(cfg.get("qwen_api_key") or ""), 4, 4),
        "qwen_model": cfg.get("qwen_model", ""),
        "qwen_reasoning_effort": cfg.get("qwen_reasoning_effort", ""),
        "zhipu_api_key": _mask_secret(str(cfg.get("zhipu_api_key") or ""), 4, 4),
        "zhipu_model": cfg.get("zhipu_model", ""),
        "zhipu_reasoning_effort": cfg.get("zhipu_reasoning_effort", ""),
        "doubao_api_key": _mask_secret(str(cfg.get("doubao_api_key") or ""), 4, 4),
        "doubao_model": cfg.get("doubao_model", ""),
        "doubao_reasoning_effort": cfg.get("doubao_reasoning_effort", ""),
        "kimi_api_key": _mask_secret(str(cfg.get("kimi_api_key") or ""), 4, 4),
        "kimi_model": cfg.get("kimi_model", ""),
        "kimi_reasoning_effort": cfg.get("kimi_reasoning_effort", ""),
        "custom_base_url": cfg.get("custom_base_url", ""),
        "custom_api_key": _mask_secret(str(cfg.get("custom_api_key") or ""), 4, 4),
        "custom_model": cfg.get("custom_model", ""),
        "custom_vision": bool(cfg.get("custom_vision", True)),
        "agy_source": cfg.get("agy_source", ""),
        "agy_model": cfg.get("agy_model", ""),
        "agy_effort": cfg.get("agy_effort", ""),
        "claude_source": cfg.get("claude_source", ""),
        "claude_model": cfg.get("claude_model", ""),
        "claude_effort": cfg.get("claude_effort", ""),
        "codex_source": cfg.get("codex_source", ""),
        "codex_model": cfg.get("codex_model", ""),
        "codex_effort": cfg.get("codex_effort", ""),
        "browser_muted": bool(controller.bridge.get_muted()),
        "onboarding_completed": bool(cfg.get("onboarding_completed", False)),
        "saved_accounts_count": len(masked_accounts),
        "saved_accounts_masked": masked_accounts,
        "sign_locations_count": len(sign_locations) if isinstance(sign_locations, list) else 0,
    }

    lines: list[str] = [
        "============================================================",
        "超星学习通【破解版】电脑版调试日志",
        "============================================================",
        f"导出时间: {now_str}",
        f"操作系统: {platform.platform()}",
        f"Python 版本: {sys.version.split()[0]}",
        f"运行壳层: {controller.bridge.platform_name}",
        f"当前登录账号: {_mask_secret(controller.get_active_account() or '', 3, 2)}",
        f"当前页面 URL: {controller.bridge.get_url() or ''}",
        f"页面模式: {page_mode.get('mode', 'other')} / {page_mode.get('label', '')} / {page_mode.get('detail', '')}",
        f"任务状态: running={bool(task_state.get('running'))}, stage={task_state.get('stage', '')}, label={task_state.get('stage_label', '')}",
        f"软件静音: {'开启' if controller.bridge.get_muted() else '关闭'}",
        "",
        "--- 脱敏配置摘要 ---",
        json.dumps(sanitized_cfg, ensure_ascii=False, indent=2),
    ]

    if QUESTION_CACHE_FILE.exists():
        try:
            qcache = json.loads(QUESTION_CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(qcache, dict):
                q_summary = {
                    "updated_at": qcache.get("updated_at", ""),
                    "meta": qcache.get("meta", {}),
                    "total_questions": qcache.get("total_questions", 0),
                    "total_batches": qcache.get("total_batches", 0),
                    "answered_count": len(qcache.get("answers") or {}),
                }
                lines.extend(
                    [
                        "",
                        "--- 最近一次做题缓存摘要 ---",
                        json.dumps(q_summary, ensure_ascii=False, indent=2),
                    ]
                )
        except Exception as e:
            lines.extend(["", f"--- 最近一次做题缓存摘要（读取失败: {e}）---"])

    lines.append("")
    lines.append("--- 统一日志文件 (data/logs/app.log，上限 2 MB) ---")
    file_log = ""
    if LOG_FILE.exists():
        try:
            file_log = LOG_FILE.read_text(encoding="utf-8", errors="replace").strip()
            lines.append(file_log or "(app.log 为空)")
        except Exception as e:
            lines.append(f"(读取 app.log 失败: {e})")
    else:
        lines.append("(尚未生成 app.log)")

    if not file_log:
        recent = event_bus.get_recent_logs()
        lines.append("")
        lines.append(f"--- 实时运行面板日志缓存（共 {len(recent)} 条）---")
        if recent:
            for item in recent:
                ts = str(item.get("ts") or "--:--:--")
                data = item.get("data") or {}
                lvl = str(data.get("level") or "info").upper()
                msg = str(data.get("message") or "")
                lines.append(f"[{ts}] [{lvl}] {msg}")
        else:
            lines.append("(当前运行面板无日志)")

    lines.append("")
    return filename, "\n".join(lines)


class NeoAppServer:
    """Local HTTP/SSE server shared by Windows WebView2, Android WebView, iOS WKWebView, and browsers."""

    def __init__(self, controller: PipelineController, host: str = "127.0.0.1", port: int = 0) -> None:
        self.controller = controller
        self.host = host
        self.port = port
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> str:
        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send_json(self, data: Any, status: int = 200) -> None:
                body = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length") or "0")
                if length <= 0:
                    return {}
                raw = self.rfile.read(length).decode("utf-8", errors="replace")
                if not raw.strip():
                    return {}
                obj = json.loads(raw)
                return obj if isinstance(obj, dict) else {}

            def do_OPTIONS(self) -> None:
                self.send_response(HTTPStatus.NO_CONTENT)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                path = parsed.path

                if path == "/api/bootstrap":
                    cfg = load_config()
                    portable = {
                        k: get_portable_cli_path(k).exists() for k in CLI_DISPLAY_NAMES.keys()
                    }
                    cli_auth_hints = {
                        k: get_local_cli_auth_hint(k, cfg) for k in CLI_DISPLAY_NAMES.keys()
                    }
                    self._send_json(
                        {
                            "ok": True,
                            "config": cfg,
                            "presets": get_presets_payload(),
                            "platform": server_ref.controller.bridge.platform_name,
                            "theme": server_ref.controller.bridge.get_system_theme(),
                            "theme_info": server_ref.controller.bridge.get_system_theme_info(),
                            "bridge_available": server_ref.controller.bridge.is_available(),
                            "current_url": server_ref.controller.bridge.get_url() or CHAOXING_HOME_URL,
                            "page_mode": server_ref.controller.get_page_mode(),
                            "solving": server_ref.controller.is_running,
                            "task_state": server_ref.controller.get_task_state(),
                            "active_account": server_ref.controller.get_active_account(),
                            "browser_muted": server_ref.controller.bridge.get_muted(),
                            "cli_installs": cli_installer.get_states(),
                            "cli_auth_hints": cli_auth_hints,
                            "logs": event_bus.get_recent_logs(),
                            "portable_clis": portable,
                            "sign_history": load_sign_history(),
                            "wallpaper_current": wallpaper_current_summary(),
                        }
                    )
                    return

                if path == "/api/events":
                    self._handle_sse()
                    return

                if path == "/api/health":
                    self._send_json({"ok": True, "ts": time.time()})
                    return

                if path == "/api/logs/export":
                    filename, content = _build_debug_log_bundle(server_ref.controller)
                    raw_bytes = content.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
                    self.send_header("Content-Length", str(len(raw_bytes)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self.wfile.write(raw_bytes)
                    return

                # ==================== 壁纸（Wallpaper Engine 库） ====================
                if path == "/api/wallpaper/list":
                    res = scan_wallpapers(force="refresh=1" in (parsed.query or ""))
                    items = [dict(it) for it in (res.get("items") or [])]
                    for it in items:
                        it.pop("dir", None)
                    cfg = load_config()
                    self._send_json(
                        {
                            "ok": True,
                            "items": items,
                            "we": res.get("we") or {},
                            "current_id": str(cfg.get("wallpaper_id") or ""),
                            "error": res.get("error") or "",
                        }
                    )
                    return

                if path.startswith("/api/wallpaper/custom/"):
                    name = unquote(path[len("/api/wallpaper/custom/") :]).strip()
                    target = wallpaper_custom_file(name)
                    if target is None:
                        self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                        return
                    self._serve_file(target, cache_control="no-store")
                    return

                if path.startswith("/api/wallpaper/preview/"):
                    item_id = unquote(path[len("/api/wallpaper/preview/") :]).strip()
                    target = wallpaper_preview_file(item_id)
                    if target is None:
                        self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                        return
                    self._serve_file(target, cache_control="public, max-age=3600")
                    return

                if path.startswith("/api/wallpaper/dir/"):
                    rest = unquote(path[len("/api/wallpaper/dir/") :])
                    item_id, _, rel = rest.partition("/")
                    target = wallpaper_item_file(item_id.strip(), rel)
                    if target is None:
                        self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                        return
                    # 媒体走 no-store：不写浏览器磁盘缓存（大包/大视频不进 data 目录）
                    self._serve_file(target, cache_control="no-store")
                    return

                self._serve_static(path)

            def do_POST(self) -> None:
                parsed = urlparse(self.path)
                path = parsed.path
                try:
                    body = self._read_json()
                except Exception as e:
                    self._send_json({"ok": False, "error": f"无效 JSON: {e}"}, status=400)
                    return

                try:
                    if path == "/api/appearance":
                        material = body.get("material")
                        if material not in ("mica", "acrylic"):
                            self._send_json({"ok": False, "error": "请选择 Mica 云母或 Acrylic 磨砂"}, status=400)
                            return
                        saved = save_config({"ui_material": material})
                        refresh = getattr(server_ref.controller.bridge, "refresh_appearance", None)
                        if refresh:
                            refresh()
                        self._send_json({"ok": True, "config": saved})
                        return

                    if path == "/api/config":
                        saved = save_config(body)
                        server_ref.controller.reset_auto_login_flag()
                        if body.get("_log_save", True):
                            event_bus.emit_log("配置已保存到 config.json。")
                        self._send_json({"ok": True, "config": saved})
                        return

                    if path == "/api/ui/onboarding-mode":
                        active = bool(body.get("active", False))
                        server_ref.controller.bridge.set_onboarding_fullscreen(active)
                        self._send_json({"ok": True, "active": active})
                        return

                    if path == "/api/ui/modal-state":
                        active = bool(body.get("open", False))
                        server_ref.controller.bridge.set_web_modal_open(active)
                        self._send_json({"ok": True, "open": active})
                        return

                    if path == "/api/browser/navigate":
                        url = (body.get("url") or "").strip()
                        if url and "://" not in url:
                            url = "https://" + url
                        if url:
                            server_ref.controller.bridge.navigate(url)
                        self._send_json({"ok": True, "url": url})
                        return

                    if path == "/api/browser/back":
                        server_ref.controller.bridge.go_back()
                        self._send_json({"ok": True})
                        return

                    if path == "/api/browser/forward":
                        server_ref.controller.bridge.go_forward()
                        self._send_json({"ok": True})
                        return

                    if path == "/api/browser/reload":
                        server_ref.controller.bridge.reload()
                        self._send_json({"ok": True})
                        return

                    if path == "/api/browser/home":
                        server_ref.controller.bridge.navigate(CHAOXING_HOME_URL)
                        self._send_json({"ok": True})
                        return

                    if path == "/api/browser/mute":
                        want = bool(body.get("muted", False))
                        actual = server_ref.controller.bridge.set_muted(want)
                        cfg = load_config()
                        cfg["browser_muted"] = actual
                        save_config(cfg)
                        event_bus.emit_log(
                            "已开启软件层静音（仅屏蔽外放，网页端仍识别为正常有声播放）"
                            if actual
                            else "已关闭软件层静音，恢复正常声音播放"
                        )
                        self._send_json({"ok": True, "muted": actual})
                        return

                    if path == "/api/accounts/save":
                        u = str(body.get("username") or "").strip()
                        p = str(body.get("password") or "").strip()
                        r = str(body.get("remark") or "").strip()
                        saved = upsert_saved_account(u, p, r)
                        server_ref.controller.reset_auto_login_flag()
                        event_bus.emit_log(f"已保存学习通账号: {u}")
                        self._send_json({"ok": True, "config": saved})
                        return

                    if path == "/api/accounts/delete":
                        u = str(body.get("username") or "").strip()
                        saved = delete_saved_account(u)
                        event_bus.emit_log(f"已删除已保存账号: {u}")
                        self._send_json({"ok": True, "config": saved})
                        return

                    if path == "/api/accounts/switch":
                        u = str(body.get("username") or "").strip()
                        ok, msg, already = server_ref.controller.switch_account(u)
                        self._send_json(
                            {
                                "ok": bool(ok or already),
                                "switched": bool(ok),
                                "already_logged_in": bool(already),
                                "message": msg,
                                "active_account": server_ref.controller.get_active_account(),
                            }
                        )
                        return

                    if path == "/api/browser/auto-login":
                        res = server_ref.controller.try_auto_login()
                        self._send_json(res)
                        return

                    if path == "/api/browser/open-external":
                        url = (body.get("url") or "").strip()
                        if url:
                            server_ref.controller.bridge.open_external_url(url)
                        self._send_json({"ok": True})
                        return

                    if path == "/api/browser/open-auth-url":
                        url = (body.get("url") or "").strip()
                        if url:
                            server_ref.controller.bridge.open_auth_url(url)
                        self._send_json({"ok": True})
                        return

                    if path == "/api/mode/detect":
                        info = server_ref.controller.detect_page_mode()
                        self._send_json({"ok": True, "page_mode": info})
                        return

                    if path == "/api/chapter/start":
                        auto_submit = bool(body.get("auto_submit_quiz", True))
                        ok, msg = server_ref.controller.start_chapter_auto(auto_submit_quiz=auto_submit)
                        self._send_json({"ok": ok, "message": msg})
                        return

                    if path == "/api/solve/start":
                        auto_submit = bool(body.get("auto_submit", False))
                        delay_raw = body.get("auto_submit_delay_minutes", None)
                        delay_min = float(delay_raw) if delay_raw is not None and str(delay_raw).strip() != "" else None
                        ok, msg = server_ref.controller.start_solve(
                            auto_submit=auto_submit,
                            auto_submit_delay_minutes=delay_min,
                        )
                        self._send_json({"ok": ok, "message": msg})
                        return

                    if path == "/api/exam/timed-submit":
                        delay_raw = body.get("delay_minutes", None)
                        if delay_raw is None or str(delay_raw).strip() == "":
                            self._send_json({"ok": False, "error": "请输入定时交卷分钟数"}, status=400)
                            return
                        ok, msg = server_ref.controller.start_exam_timed_submit(float(delay_raw))
                        self._send_json({"ok": ok, "message": msg})
                        return

                    if path == "/api/solve/stop":
                        server_ref.controller.stop_solve()
                        self._send_json({"ok": True})
                        return

                    if path == "/api/solve/pause":
                        ok, msg = server_ref.controller.pause_solve()
                        self._send_json({"ok": ok, "message": msg})
                        return

                    if path == "/api/solve/resume":
                        ok, msg = server_ref.controller.resume_solve()
                        self._send_json({"ok": ok, "message": msg})
                        return

                    if path == "/api/solve/toggle_pause":
                        ok, msg = server_ref.controller.toggle_pause_solve()
                        self._send_json({"ok": ok, "message": msg})
                        return

                    if path == "/api/logs/clear":
                        event_bus.clear_logs()
                        self._send_json({"ok": True})
                        return

                    if path == "/api/logs/export":
                        filename, content = _build_debug_log_bundle(server_ref.controller)
                        native_res = server_ref.controller.bridge.save_text_file(
                            filename, content, title="导出调试日志"
                        )
                        if native_res is not None:
                            if native_res.get("saved") and native_res.get("path"):
                                event_bus.emit_log(f"已导出调试日志: {native_res['path']}")
                            self._send_json(
                                {
                                    "ok": True,
                                    "mode": "native",
                                    "filename": filename,
                                    **native_res,
                                }
                            )
                            return
                        self._send_json(
                            {
                                "ok": True,
                                "mode": "download",
                                "filename": filename,
                                "content": content,
                            }
                        )
                        return

                    if path == "/api/models/refresh":
                        target = (body.get("target") or "").strip().lower()
                        if target == "codex":
                            models = load_codex_models()
                            event_bus.emit_log(f"Codex 模型列表已刷新（共 {len(models) - 1} 个可选模型）。")
                            self._send_json({"ok": True, "target": target, "models": models})
                            return
                        cfg = load_config()
                        for k in (
                            "deepseek_api_key",
                            "qwen_api_key",
                            "zhipu_api_key",
                            "doubao_api_key",
                            "kimi_api_key",
                            "custom_base_url",
                            "custom_api_key",
                            "custom_model",
                            "agy_path",
                            "agy_source",
                        ):
                            if k in body and body[k] is not None:
                                cfg[k] = str(body[k]).strip()
                        if target in OPENAI_API_SPECS:
                            spec = OPENAI_API_SPECS[target]
                            if "api_key" in body and body["api_key"] is not None:
                                cfg[spec["key_field"]] = str(body["api_key"]).strip()
                            if target == "custom" and "base_url" in body and body["base_url"] is not None:
                                cfg["custom_base_url"] = str(body["base_url"]).strip()
                        items = fetch_available_models(target, cfg)
                        if target == "agy":
                            set_cached_agy_models(items)
                            order, groups = group_agy_models(items)
                            event_bus.emit_log(
                                f"Antigravity (Gemini) 模型列表已刷新，共 {len(order)} 个模型（{len(items)} 个档位）。"
                            )
                            self._send_json({"ok": True, "target": target, "order": order, "groups": groups})
                        elif target in OPENAI_API_SPECS:
                            spec = OPENAI_API_SPECS[target]
                            rec = pick_preferred_api_model(
                                target,
                                items,
                                cfg.get(spec["model_field"], ""),
                                prefer_flash=bool(body.get("prefer_flash", target == "deepseek")),
                            )
                            event_bus.emit_log(f"{spec['display_name']} 模型列表已刷新，共 {len(items)} 个模型。")
                            self._send_json(
                                {"ok": True, "target": target, "models": items, "recommended_model": rec}
                            )
                        else:
                            rec = pick_preferred_deepseek_model(
                                items, cfg.get("deepseek_model", ""), prefer_flash=bool(body.get("prefer_flash", False))
                            )
                            event_bus.emit_log(f"DeepSeek 模型列表已刷新，共 {len(items)} 个模型。")
                            self._send_json(
                                {"ok": True, "target": target, "models": items, "recommended_model": rec}
                            )
                        return

                    if path in ("/api/deepseek/status", "/api/provider/status"):
                        target = "deepseek" if path == "/api/deepseek/status" else (body.get("target") or "deepseek").strip().lower()
                        cfg = load_config()
                        if target in OPENAI_API_SPECS:
                            spec = OPENAI_API_SPECS[target]
                            kf, mf = spec["key_field"], spec["model_field"]
                            if "api_key" in body and body["api_key"] is not None:
                                cfg[kf] = str(body["api_key"]).strip()
                            if kf in body and body[kf] is not None:
                                cfg[kf] = str(body[kf]).strip()
                            if "model" in body and body["model"] is not None:
                                cfg[mf] = str(body["model"]).strip()
                            if mf in body and body[mf] is not None:
                                cfg[mf] = str(body[mf]).strip()
                            if target == "custom":
                                if "base_url" in body and body["base_url"] is not None:
                                    cfg["custom_base_url"] = str(body["base_url"]).strip()
                                if "custom_base_url" in body and body["custom_base_url"] is not None:
                                    cfg["custom_base_url"] = str(body["custom_base_url"]).strip()
                            res = check_api_provider_status(target, cfg, timeout_sec=10)
                        else:
                            res = check_deepseek_status(cfg, timeout_sec=10)
                        self._send_json({"ok": True, "target": target, "status": res})
                        return

                    if path == "/api/cli/status":
                        target = (body.get("target") or "").strip().lower()
                        cfg = load_config()
                        for k in (f"{target}_path", f"{target}_source"):
                            if k in body and body[k] is not None:
                                cfg[k] = str(body[k]).strip()
                        res = check_cli_status(target, cfg, timeout_sec=CLI_STATUS_TIMEOUT_SEC)
                        self._send_json({"ok": True, "status": res})
                        return

                    if path == "/api/cli/install":
                        target = (body.get("target") or "").strip().lower()
                        ok, msg = cli_installer.start_install(target)
                        self._send_json({"ok": ok, "message": msg})
                        return

                    if path == "/api/cli/install/cancel":
                        target = (body.get("target") or "").strip().lower()
                        cli_installer.cancel(target)
                        self._send_json({"ok": True})
                        return

                    if path == "/api/cli/uninstall":
                        target = (body.get("target") or "").strip().lower()
                        ok, msg = uninstall_portable_cli(target)
                        self._send_json({"ok": ok, "message": msg})
                        return

                    if path == "/api/cli/auth/start":
                        target = (body.get("target") or "").strip().lower()
                        cfg = load_config()
                        for k in (f"{target}_path", f"{target}_source"):
                            if k in body and body[k] is not None:
                                cfg[k] = str(body[k]).strip()
                        force_reauth = bool(body.get("force_reauth"))
                        if not force_reauth:
                            hint = get_local_cli_auth_hint(target, cfg)
                            if hint.get("logged_in"):
                                self._send_json(
                                    {
                                        "ok": True,
                                        "already_logged_in": True,
                                        "message": hint.get("message") or "当前已登录账号",
                                    }
                                )
                                return
                        else:
                            cfg["_force_reauth"] = True
                        ok, msg = cli_auth_manager.start_oauth(
                            target,
                            cfg,
                            open_url_cb=server_ref.controller.bridge.open_auth_url,
                            close_window_cb=server_ref.controller.bridge.close_auth_window,
                        )
                        self._send_json({"ok": ok, "message": msg})
                        return

                    if path == "/api/cli/auth/stdin":
                        text = str(body.get("text") or "")
                        ok, msg = cli_auth_manager.send_stdin(text)
                        self._send_json({"ok": ok, "message": msg})
                        return

                    if path == "/api/cli/auth/stop":
                        cli_auth_manager.stop()
                        self._send_json({"ok": True})
                        return

                    if path == "/api/cli/invoke":
                        target = (body.get("target") or "").strip().lower()
                        prompt = (body.get("prompt") or "").strip()
                        if not prompt:
                            self._send_json({"ok": False, "error": "请输入要发送给 CLI 的指令/提示词"}, status=400)
                            return
                        cfg = load_config()
                        for k in (
                            "agy_source", "agy_path", "agy_model", "agy_effort",
                            "claude_source", "claude_path", "claude_model", "claude_effort",
                            "codex_source", "codex_path", "codex_model", "codex_effort",
                        ):
                            if k in body and body[k] is not None:
                                cfg[k] = str(body[k]).strip()
                        event_bus.emit_log(f"手动调用 CLI [{target}] 中...")
                        t0 = time.time()
                        output = invoke_cli_prompt(target, prompt, cfg)
                        elapsed = time.time() - t0
                        event_bus.emit_log(f"手动调用 CLI [{target}] 完成，耗时 {elapsed:.1f}s")
                        self._send_json({"ok": True, "output": output, "elapsed": round(elapsed, 2)})
                        return

                    # ==================== 签到模式（6 种学习通签到接口 + 多位置配置） ====================
                    if path == "/api/sign/detect":
                        cookies = server_ref.controller.bridge.get_chaoxing_cookies()
                        client = ChaoxingSignClient(cookies)
                        res = client.detect_all_active_signs()
                        cnt = res.get("courses_count", 0)
                        acts = res.get("activities") or []
                        event_bus.emit_log(f"[签到检测] 已扫描 {cnt} 门课程，发现 {len(acts)} 个进行中签到。")
                        self._send_json({"ok": True, **res})
                        return

                    if path == "/api/sign/map-picker":
                        server_ref.controller.bridge.open_map_picker()
                        self._send_json({"ok": True})
                        return

                    if path == "/api/sign/map-search":
                        query = str(body.get("query") or "").strip()
                        places = search_chinese_places(query)
                        self._send_json({"ok": True, "places": places})
                        return

                    if path == "/api/sign/map-locate":
                        res = locate_current_position()
                        self._send_json(res, status=200 if res.get("ok") else 502)
                        return

                    if path == "/api/sign/map-confirm":
                        lat = str(body.get("lat") or "").strip()
                        lon = str(body.get("lon") or "").strip()
                        name = str(body.get("name") or "").strip()
                        if not (lat and lon):
                            self._send_json({"ok": False, "error": "请先在地图上点击选定一个位置"}, status=400)
                            return
                        coords_str = f"{lat},{lon}"
                        event_bus.publish(
                            "map_point_picked",
                            {"lat": lat, "lon": lon, "coords": coords_str, "name": name},
                        )
                        self._send_json({"ok": True, "coords": coords_str})
                        return

                    if path == "/api/sign/locations/save":
                        saved = upsert_sign_location(
                            str(body.get("id") or ""),
                            str(body.get("remark") or ""),
                            str(body.get("name") or ""),
                            str(body.get("coords") or ""),
                        )
                        self._send_json({"ok": True, "config": saved})
                        return

                    if path == "/api/sign/locations/delete":
                        saved = delete_sign_location(str(body.get("id") or ""))
                        self._send_json({"ok": True, "config": saved})
                        return

                    if path == "/api/sign/gesture-ai":
                        raw_b64 = str(body.get("image_b64") or "").strip()
                        provider = str(body.get("provider") or "").strip()
                        if not raw_b64:
                            self._send_json({"ok": False, "error": "请先上传包含手势图案的图片"}, status=400)
                            return
                        mime = "image/png"
                        if raw_b64.startswith("data:") and "," in raw_b64:
                            head, raw_b64 = raw_b64.split(",", 1)
                            if ";" in head:
                                mime = head[5:].split(";", 1)[0] or "image/png"
                        img_bytes = base64.b64decode(raw_b64)
                        ext = ".jpg" if "jpeg" in mime or "jpg" in mime else ".png"
                        tmp_path = DATA_DIR / f"tmp_gesture_{int(time.time() * 1000)}{ext}"
                        tmp_path.write_bytes(img_bytes)
                        try:
                            cfg = load_config()
                            seq = recognize_gesture_from_image(
                                str(tmp_path),
                                raw_b64,
                                mime,
                                cfg,
                                provider_override=provider,
                                on_log=event_bus.emit_log,
                            )
                        finally:
                            try:
                                tmp_path.unlink(missing_ok=True)
                            except Exception:
                                pass
                        self._send_json({"ok": True, "gesture": seq})
                        return

                    if path == "/api/sign/submit":
                        mode = str(body.get("mode") or "").strip().lower()
                        active_id = str(body.get("activeId") or "").strip()
                        course_id = str(body.get("courseId") or "").strip()
                        class_id = str(body.get("classId") or "").strip()
                        if not (active_id and course_id and class_id):
                            self._send_json({"ok": False, "error": "缺少活动参数 activeId / courseId / classId"}, status=400)
                            return
                        cookies = server_ref.controller.bridge.get_chaoxing_cookies()
                        client = ChaoxingSignClient(cookies)
                        if not client.is_logged_in():
                            self._send_json({"ok": False, "error": "学习通未登录，请在账号和 AI 设置中登录账号。"}, status=400)
                            return

                        course_name = str(body.get("courseName") or "").strip()
                        class_name = str(body.get("className") or "").strip()
                        loc_remark = str(body.get("locationRemark") or "").strip()

                        def _record_sign_success(
                            sign_mode: str,
                            sign_label: str,
                            sign_msg: str,
                            used_loc: bool = False,
                            remark_val: str = "",
                            addr_val: str = "",
                        ) -> list[dict[str, Any]]:
                            event_bus.publish(
                                "sign_result",
                                {"ok": True, "mode": sign_mode, "label": sign_label, "message": sign_msg},
                            )
                            hist = append_sign_history(
                                course_name=course_name or "未知科目",
                                sign_type=sign_mode,
                                sign_type_label=sign_label,
                                class_name=class_name,
                                course_id=course_id,
                                active_id=active_id,
                                username=server_ref.controller.get_active_account() or "",
                                has_location=used_loc,
                                location_remark=remark_val or addr_val,
                                location_name=addr_val,
                                message=sign_msg,
                            )
                            event_bus.publish("sign_history_updated", hist)
                            return hist

                        if mode == "general":
                            ok, msg = client.sign_general(active_id, course_id, class_id)
                            event_bus.emit_log(f"[普通签到] {msg}", "info" if ok else "warning")
                            hist = _record_sign_success("general", "普通签到", msg) if ok else None
                            self._send_json({"ok": ok, "message": msg, **({"sign_history": hist} if hist is not None else {})})
                            return

                        if mode == "location":
                            coords = str(body.get("coords") or "").strip()
                            address = str(body.get("address") or "").strip()
                            lat, lon = parse_lat_lon(coords)
                            ok, msg = client.sign_location(active_id, course_id, class_id, lat, lon, address)
                            event_bus.emit_log(f"[位置签到] {address} ({lat},{lon}) -> {msg}", "info" if ok else "warning")
                            hist = (
                                _record_sign_success(
                                    "location",
                                    "位置签到",
                                    msg,
                                    used_loc=True,
                                    remark_val=loc_remark,
                                    addr_val=address,
                                )
                                if ok
                                else None
                            )
                            self._send_json({"ok": ok, "message": msg, **({"sign_history": hist} if hist is not None else {})})
                            return

                        if mode in ("gesture", "code"):
                            sign_code = str(body.get("signCode") or "").strip()
                            coords = str(body.get("coords") or "").strip()
                            address = str(body.get("address") or "").strip()
                            lat = str(body.get("lat") or "").strip()
                            lon = str(body.get("lon") or "").strip()
                            if coords and not (lat and lon):
                                lat, lon = parse_lat_lon(coords)
                            res = client.sign_with_code(
                                active_id, course_id, class_id, sign_code, lat=lat, lon=lon, address=address
                            )
                            tag = "手势签到" if mode == "gesture" else "签到码签到"
                            event_bus.emit_log(f"[{tag}] {res.get('message')}", "info" if res.get("ok") else "warning")
                            if res.get("ok"):
                                used_loc = bool(coords or (lat and lon) or loc_remark or address)
                                hist = _record_sign_success(
                                    mode,
                                    f"{tag}（含位置）" if used_loc else tag,
                                    str(res.get("message") or "签到成功"),
                                    used_loc=used_loc,
                                    remark_val=loc_remark,
                                    addr_val=address,
                                )
                                res = {**res, "sign_history": hist}
                            self._send_json(res)
                            return

                        if mode == "qrcode":
                            enc = str(body.get("enc") or "").strip()
                            coords = str(body.get("coords") or "").strip()
                            lat = str(body.get("lat") or "").strip()
                            lon = str(body.get("lon") or "").strip()
                            address = str(body.get("address") or "").strip()
                            used_explicit_loc = bool(coords or (lat and lon) or loc_remark or address)
                            if coords and not (lat and lon):
                                lat, lon = parse_lat_lon(coords)
                            if not (lat and lon):
                                locs = load_config().get("sign_locations") or []
                                if locs and isinstance(locs[0], dict) and locs[0].get("coords"):
                                    try:
                                        lat, lon = parse_lat_lon(str(locs[0]["coords"]))
                                        address = str(locs[0].get("name") or address or "教室")
                                        if not loc_remark:
                                            loc_remark = str(locs[0].get("remark") or locs[0].get("name") or "")
                                    except Exception:
                                        pass
                            ok, msg = client.sign_qrcode(
                                active_id,
                                course_id,
                                class_id,
                                enc,
                                lat,
                                lon,
                                address,
                                skip_pre_sign=bool(body.get("skip_pre_sign")),
                            )
                            event_bus.emit_log(f"[二维码签到] {msg}", "info" if ok else "warning")
                            hist = (
                                _record_sign_success(
                                    "qrcode",
                                    "二维码签到（含位置）" if used_explicit_loc else "二维码签到",
                                    msg,
                                    used_loc=used_explicit_loc,
                                    remark_val=loc_remark if used_explicit_loc else "",
                                    addr_val=address if used_explicit_loc else "",
                                )
                                if ok
                                else None
                            )
                            self._send_json({"ok": ok, "message": msg, **({"sign_history": hist} if hist is not None else {})})
                            return

                        self._send_json({"ok": False, "error": f"不支持的签到模式: {mode}"}, status=400)
                        return

                    # ==================== 壁纸选择 ====================
                    if path == "/api/wallpaper/upload":
                        name = str(body.get("name") or "").strip()
                        raw = str(body.get("data") or "")
                        if "," in raw and raw.lower().startswith("data:"):
                            raw = raw.split(",", 1)[1]
                        try:
                            payload = base64.b64decode(raw, validate=False)
                        except Exception:
                            payload = b""
                        if not payload:
                            self._send_json({"ok": False, "error": "图片内容为空"}, status=400)
                            return
                        if len(payload) > 30 * 1024 * 1024:
                            self._send_json({"ok": False, "error": "图片太大（上限 30MB）"}, status=400)
                            return
                        saved_path = wallpaper_save_custom(payload, name or "custom.png")
                        if saved_path is None:
                            self._send_json({"ok": False, "error": "不支持的图片格式（JPG/PNG/WebP/GIF/BMP）"}, status=400)
                            return
                        saved = save_config({
                            "wallpaper_source": "custom", "wallpaper_custom": saved_path.name,
                            "wallpaper_enabled": True, "wallpaper_fit": "contain",
                        })
                        event_bus.emit_log("[壁纸] 已换成自定义图片背景")
                        self._send_json(
                            {
                                "ok": True,
                                "config": saved,
                                "item": wallpaper_current_summary(),
                                "file": saved_path.name,
                            }
                        )
                        return

                    if path == "/api/wallpaper/config":
                        cfg = {}
                        if "enabled" in body:
                            cfg["wallpaper_enabled"] = bool(body.get("enabled"))
                        if "id" in body:
                            cfg["wallpaper_id"] = str(body.get("id") or "").strip()
                        if body.get("fit") in ("cover", "contain", "stretch"):
                            cfg["wallpaper_fit"] = str(body.get("fit"))
                        for key, dest, lo, hi in (
                            ("scrim", "wallpaper_scrim", 0, 90),
                            ("blur", "wallpaper_blur", 0, 30),
                            ("fps", "wallpaper_fps", 10, 60),
                            ("pos_x", "wallpaper_pos_x", 0, 100),
                            ("pos_y", "wallpaper_pos_y", 0, 100),
                        ):
                            if key in body:
                                try:
                                    cfg[dest] = max(lo, min(hi, int(float(body.get(key)))))
                                except (TypeError, ValueError, OverflowError):
                                    pass
                        if "pause_on_task" in body:
                            cfg["wallpaper_pause_on_task"] = bool(body.get("pause_on_task"))
                        if body.get("source") in ("we", "custom"):
                            cfg["wallpaper_source"] = str(body.get("source"))
                            cfg["wallpaper_enabled"] = True
                        if "custom" in body:
                            cfg["wallpaper_custom"] = str(body.get("custom") or "").strip()
                        saved = save_config(cfg)
                        self._send_json({"ok": True, "config": saved})
                        return

                    if path == "/api/wallpaper/select":
                        item_id = str(body.get("id") or "").strip()
                        if not item_id:
                            self._send_json({"ok": False, "error": "请先选择一张壁纸"}, status=400)
                            return
                        summary = wallpaper_summary(item_id)
                        if not summary:
                            self._send_json(
                                {"ok": False, "error": "未找到该壁纸（可能已被删除或重命名），请刷新列表"},
                                status=404,
                            )
                            return
                        saved = save_config({
                            "wallpaper_id": item_id, "wallpaper_source": "we",
                            "wallpaper_enabled": bool(body.get("enabled", True)),
                        })
                        event_bus.emit_log(
                            f"[壁纸] 已切换为「{summary.get('title') or item_id}」（{summary.get('kindLabel') or '壁纸'}）"
                        )
                        self._send_json({"ok": True, "config": saved, "item": summary})
                        return

                    self._send_json({"ok": False, "error": f"未知接口: {path}"}, status=404)
                except Exception as e:
                    self._send_json({"ok": False, "error": str(e)}, status=500)

            def _handle_sse(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()

                sub = event_bus.subscribe()
                try:
                    self.wfile.write(b": connected\n\n")
                    self.wfile.flush()
                    while True:
                        try:
                            evt = sub.get(timeout=15.0)
                            chunk = f"data: {json.dumps(evt, ensure_ascii=False)}\n\n".encode("utf-8")
                            self.wfile.write(chunk)
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    event_bus.unsubscribe(sub)

            def _serve_file(self, target: Any, cache_control: str = "no-cache") -> None:
                """Stream a local file with HTTP Range support (videos / multi-hundred-MB scene.pkg)."""
                try:
                    size = int(target.stat().st_size)
                except OSError:
                    self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                    return

                suffix = target.suffix.lower()
                ctype, _ = mimetypes.guess_type(str(target))
                if suffix == ".pkg":
                    ctype = "application/octet-stream"
                elif suffix == ".json":
                    ctype = "application/json; charset=utf-8"
                elif suffix in (".mp4",):
                    ctype = "video/mp4"
                elif suffix in (".webm",):
                    ctype = "video/webm"
                ctype = ctype or "application/octet-stream"

                start, end, partial = 0, size - 1, False
                rng = (self.headers.get("Range") or "").strip()
                if rng.lower().startswith("bytes=") and size > 0:
                    spec = rng[6:].split(",")[0].strip()
                    match = re.fullmatch(r"(\d*)-(\d*)", spec)
                    if match and any(match.groups()):
                        head, tail = match.groups()
                        if head:
                            start = int(head)
                            end = int(tail) if tail else size - 1
                        elif tail:
                            suffix = int(tail)
                            start = max(0, size - suffix) if suffix else size
                            end = size - 1
                        if start >= size or end < start:
                            self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                            self.send_header("Content-Range", f"bytes */{size}")
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                        end = min(end, size - 1)
                        partial = True

                length = max(0, end - start + 1) if size > 0 else 0
                try:
                    self.send_response(HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(length))
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Cache-Control", cache_control)
                    if partial:
                        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                    self.end_headers()
                    if length <= 0:
                        return
                    with open(target, "rb") as fh:
                        fh.seek(start)
                        remaining = length
                        while remaining > 0:
                            chunk = fh.read(min(262144, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    return

            def _serve_static(self, req_path: str) -> None:
                rel = req_path.lstrip("/") or "index.html"
                target = (WEB_DIR / rel).resolve()
                if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                    return
                ctype, _ = mimetypes.guess_type(str(target))
                if target.suffix == ".js":
                    ctype = "application/javascript; charset=utf-8"
                elif target.suffix == ".css":
                    ctype = "text/css; charset=utf-8"
                elif target.suffix == ".html":
                    ctype = "text/html; charset=utf-8"
                data = target.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype or "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(data)

        self._httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.url

    def stop(self) -> None:
        cli_auth_manager.stop()
        if self._httpd:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None
