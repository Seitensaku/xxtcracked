"""Android 17 WebView + Live Updates bridge adapter for xxtcracked.

Design guarantees:
1. ZERO modifications to ``core/``, ``web/``, or ``desktop/``.
2. Writable runtime bootstrapping: accepts ``runtime_root`` (Android ``filesDir/neo_runtime``)
   where Gradle-synced ``core/`` and ``web/`` are unpacked, inserts it at ``sys.path[0]``
   BEFORE importing ``core.*``, so ``core.paths.NEO_ROOT`` resolves to a writable path
   automatically.
3. Full ``BrowserBridge`` contract compatibility (including ``vw``/``vh`` screenshot DPR
   scaling, multi-domain HttpOnly cookies via Android ``CookieManager``, Bing Maps picker,
   Material You dynamic theme_info sync, and embedded OAuth dialog).
4. Zero-invasive Android 16/17 Live Updates telemetry: subscribes to ``core.paths.event_bus``
   and emits structured progress snapshots to Kotlin's ``StudyLiveUpdateService``
   (ProgressStyle segments, milestones, shortCriticalText <= 7 chars, chapter name,
   completed task counter, and human-attention alerts).
5. Linux-on-ARM64 CLI runtime patch via ``mobile.android_cli_arm64``.
"""

from __future__ import annotations

import base64
import json
import math
import os
import queue
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable


_BOOTSTRAPPED = False
_RUNTIME_ROOT: Path | None = None


def bootstrap_android_runtime(
    runtime_root: str,
    native_lib_dir: str = "",
    home_dir: str = "",
    user_data_root: str = "",
) -> str:
    """Prepare sys.path and Android CLI environment BEFORE importing ``core.*``.

    Returns the resolved writable runtime root path.
    """
    global _BOOTSTRAPPED, _RUNTIME_ROOT
    root_path = Path(runtime_root).resolve()
    root_path.mkdir(parents=True, exist_ok=True)
    _RUNTIME_ROOT = root_path

    # Store user-visible config.json & data/ (cache, screenshots, logs, sign history) under
    # Android/data/<package>/files/ when provided, keeping core/, web/, and CLI home/ in internal filesDir.
    user_root_str = (user_data_root or "").strip()
    if user_root_str:
        try:
            user_root = Path(user_root_str).resolve()
            user_root.mkdir(parents=True, exist_ok=True)
            (user_root / "data").mkdir(parents=True, exist_ok=True)
            # One-time safe migration from legacy internal neo_runtime if external file not yet present
            import shutil
            for rel in ("config.json", "data/sign_history.json", "data/question_cache.json"):
                old_f = root_path / rel
                new_f = user_root / rel
                if old_f.is_file() and not new_f.exists():
                    new_f.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(old_f, new_f)
            os.environ["XXTCRACKED_USER_ROOT"] = str(user_root)
        except Exception:
            os.environ.pop("XXTCRACKED_USER_ROOT", None)
    else:
        os.environ.pop("XXTCRACKED_USER_ROOT", None)

    # Ensure mobile/ directory is importable alongside the synced core/ + web/ root
    mobile_dir = Path(__file__).resolve().parent
    parent_of_mobile = mobile_dir.parent
    for p in (str(parent_of_mobile), str(mobile_dir), str(root_path)):
        if p in sys.path:
            sys.path.remove(p)
    # Highest priority: writable runtime_root so ``import core`` loads from writable filesDir
    sys.path.insert(0, str(root_path))
    sys.path.append(str(mobile_dir))
    sys.path.append(str(parent_of_mobile))

    os.environ["XXTCRACKED_PLATFORM"] = "android"
    from android_cli_arm64 import configure_android_cli_env

    configure_android_cli_env(
        native_lib_dir=native_lib_dir or None,
        home_dir=home_dir or str(root_path / "home"),
        runtime_root=str(root_path),
    )

    # All Python logs share the single 2 MB ring log file (core.paths.LOG_FILE = data/logs/app.log)
    _install_android_full_runtime_logger(root_path)

    _BOOTSTRAPPED = True
    return str(root_path)


def set_runtime_user_agents(mobile_ua: str = "", desktop_ua: str = "") -> None:
    """Propagate the host device's real dynamic mobile/desktop UAs to Python HTTP clients."""
    m = (mobile_ua or "").strip()
    d = (desktop_ua or "").strip()
    if m:
        os.environ["XXTCRACKED_MOBILE_UA"] = m
    if d:
        os.environ["XXTCRACKED_DESKTOP_UA"] = d


_FULL_LOG_HANDLER_INSTALLED = False


def _install_android_full_runtime_logger(root_path: Path) -> None:
    """Ensure all Python loggers write into the single unified 2 MB ring log (data/logs/app.log)."""
    global _FULL_LOG_HANDLER_INSTALLED
    if _FULL_LOG_HANDLER_INSTALLED:
        return
    try:
        import logging
        from core.paths import LOG_DIR, LOG_FILE

        LOG_DIR.mkdir(parents=True, exist_ok=True)
        for legacy_name in ("android_runtime_full.log", "startup_diag.log"):
            legacy_p = LOG_DIR / legacy_name
            try:
                if legacy_p.is_file():
                    legacy_p.unlink()
            except OSError:
                pass
        root_logger = logging.getLogger()
        if root_logger.level > logging.INFO or root_logger.level == logging.NOTSET:
            root_logger.setLevel(logging.INFO)
        logging.getLogger("StudyV2").setLevel(logging.INFO)
        _FULL_LOG_HANDLER_INSTALLED = True
        logging.getLogger("AndroidRuntime").info(
            "Unified runtime logger initialized (cap=2MB, path=%s)",
            LOG_FILE,
        )
    except Exception:
        pass


# Regexes for parsing structured telemetry from core.bridge logs & stage labels without modifying core/
_RE_VIDEO_PCT = re.compile(r"(\d{1,2}:\d{2})\s*/\s*(\d{1,2}:\d{2})\s*\((\d{1,3})%\)")
_RE_RATIO = re.compile(r"(\d+)\s*/\s*(\d+)\s*[题批]")
_RE_SINGLE_Q = re.compile(r"第\s*(\d+)\s*题")
_RE_CHAPTER_JUMP = re.compile(r"自动跳转\s*->\s*([^（(]+)")
_RE_COUNTDOWN = re.compile(r"(\d+)\s*分\s*(\d+)\s*秒|(\d+)\s*秒")


def _build_live_update_snapshot(
    task_state: dict[str, Any],
    page_mode: dict[str, Any],
    chapter_title: str,
    completed_tasks: int,
    last_log: str,
    needs_attention: bool,
    attention_text: str,
    stage_elapsed_sec: float = 0.0,
    substage_elapsed_sec: float = 0.0,
    min_stage_progress: int = 0,
) -> dict[str, Any]:
    """Convert core EventBus state into an Android 17 Notification.ProgressStyle payload."""
    running = bool(task_state.get("running"))
    paused = bool(task_state.get("paused")) and running
    stage = str(task_state.get("stage") or "")
    stage_label = str(task_state.get("stage_label") or "").strip()
    mode = str(task_state.get("mode") or page_mode.get("mode") or "other")
    kind = str(task_state.get("kind") or "")
    started_at = float(task_state.get("started_at") or 0.0)
    elapsed_sec = max(0, int(time.time() - started_at)) if (running and started_at > 0) else 0

    # Progress & segment mapping (3 segments: 0=准备/视频, 1=AI推理/弹题, 2=填写/提交)
    progress = 0
    indeterminate = True
    segment_index = 0
    short_chip = "运行中"

    mode_cn = {
        "chapter": "章节巡航",
        "exam": "考试模式",
        "homework": "作业模式",
    }.get(mode, "学习助手")

    if needs_attention:
        short_chip = "需验证"
        indeterminate = False
        progress = 100
        segment_index = 2
    elif not running:
        short_chip = "待命中"
        indeterminate = False
        progress = 0
        segment_index = 0
    elif paused:
        short_chip = "已暂停"
        indeterminate = False
        progress = max(progress, min_stage_progress) if min_stage_progress > 0 else 50
        segment_index = 1
    elif stage == "video":
        segment_index = 0
        m = _RE_VIDEO_PCT.search(stage_label)
        if m:
            pct = max(0, min(100, int(m.group(3))))
            progress = pct
            indeterminate = False
            short_chip = f"视频{pct}%"
        else:
            short_chip = "播放中"
            indeterminate = True
    elif stage == "video_quiz":
        segment_index = 1
        short_chip = "解弹题"
        indeterminate = True
        progress = 60
    elif stage == "document":
        segment_index = 0
        short_chip = "读课件"
        indeterminate = True
        progress = 40
    elif stage == "inspecting":
        segment_index = 0
        short_chip = "扫描中"
        indeterminate = True
        progress = 0
    elif stage in ("preview", "scanning", "browsing", "capturing"):
        segment_index = 0
        indeterminate = False
        m = _RE_RATIO.search(stage_label)
        if m:
            cur, tot = int(m.group(1)), max(1, int(m.group(2)))
            progress = max(2, min(34, int(cur * 34 / tot)))
            short_chip = f"扫{cur}/{tot}"
        else:
            m_q = _RE_SINGLE_Q.search(stage_label)
            if m_q:
                cur_q = max(1, int(m_q.group(1)))
                progress = max(4, min(31, int(32 * cur_q / (cur_q + 6))))
                short_chip = f"扫第{cur_q}题"
            else:
                progress = 4
                short_chip = "扫描中"
    elif stage == "thinking":
        segment_index = 1
        indeterminate = False
        m = _RE_RATIO.search(stage_label)
        if m:
            cur, tot = int(m.group(1)), max(1, int(m.group(2)))
            if cur >= tot:
                progress = 67
                short_chip = "AI完成"
            else:
                base = 34 + min(32, int(cur * 33 / tot))
                nxt = 34 + min(33, int((cur + 1) * 33 / tot))
                span = max(0, nxt - base - 1)
                sub_t = max(0.0, float(substage_elapsed_sec))
                progress = base + int(span * (1.0 - math.exp(-sub_t / 25.0)))
                short_chip = f"AI{cur}/{tot}"
        else:
            # 仍在推理第 1 批（或单批整卷）时，在第 2 段 (34..67) 内按耗时平滑推进，保持三段进度条稳定可见
            think_t = max(0.0, float(stage_elapsed_sec))
            max_span = 14 if "逐批" in stage_label else 28
            progress = 36 + int(max_span * (1.0 - math.exp(-think_t / 25.0)))
            short_chip = "AI思考"
        if min_stage_progress > 0:
            progress = max(progress, min(67, min_stage_progress))
    elif stage == "filling":
        segment_index = 2
        indeterminate = False
        m = _RE_RATIO.search(stage_label)
        if m:
            cur, tot = int(m.group(1)), max(1, int(m.group(2)))
            progress = 67 + min(33, int(cur * 33 / tot))
            short_chip = f"填{cur}/{tot}"
        else:
            progress = 68
            short_chip = "填写中"
    elif stage in ("submitting", "navigating"):
        segment_index = 2
        progress = 95
        indeterminate = False
        short_chip = "提交中" if stage == "submitting" else "切章节"
    elif "wait" in stage or "countdown" in stage or "倒计时" in stage_label:
        segment_index = 2
        indeterminate = False
        progress = 90
        short_chip = "待交卷"

    # Keep Android 16/17 status bar chip concise (<= 7 chars recommended)
    short_chip = short_chip[:7]

    title_parts = [mode_cn]
    if chapter_title and mode == "chapter":
        title_parts.append(chapter_title[:18])
    elif completed_tasks > 0 and mode == "chapter":
        title_parts.append(f"已完成 {completed_tasks} 项")
    title = " · ".join(title_parts)

    if needs_attention and attention_text:
        subtitle = attention_text
    elif paused:
        subtitle = "任务已暂停（点击继续恢复）"
    elif stage_label:
        subtitle = stage_label
    elif running:
        subtitle = f"{mode_cn}正在后台运行"
    else:
        subtitle = str(page_mode.get("detail") or "本地服务已就绪")

    return {
        "running": running,
        "paused": paused,
        "kind": kind,
        "mode": mode,
        "stage": stage,
        "title": title,
        "subtitle": subtitle,
        "short_critical_text": short_chip,
        "progress": progress,
        "indeterminate": indeterminate,
        "segment_index": segment_index,
        "chapter_title": chapter_title,
        "completed_tasks": completed_tasks,
        "elapsed_sec": elapsed_sec,
        "needs_attention": needs_attention,
        "last_log": last_log,
        "ts": time.time(),
    }


def create_android_bridge_from_host(host: Any) -> Any:
    """Instantiate MobileHostBridge bound directly to a Kotlin AndroidHostDelegate object.

    Using explicit Java/Kotlin methods instead of Kotlin FunctionN lambdas avoids Chaquopy's
    non-callable FunctionN wrapper and eliminates cross-thread PyObject callback issues.
    """
    from core.bridge import BrowserBridge, CHAOXING_HOME_URL, FrameInfo
    from android_cli_arm64 import set_android_plugin_resolver

    def _resolve_plugin_lib_dir(target: str) -> str:
        try:
            return str(host.getPluginNativeLibDir(str(target)) or "")
        except Exception:
            return ""

    def _resolve_plugin_asset_text(target: str, asset_name: str) -> str:
        try:
            return str(host.getPluginAssetText(str(target), str(asset_name)) or "")
        except Exception:
            return ""

    set_android_plugin_resolver(_resolve_plugin_lib_dir, _resolve_plugin_asset_text)

    class MobileHostBridge(BrowserBridge):
        """Android System WebView implementation of ``core.bridge.BrowserBridge``."""

        platform_name = "android_webview"

        def __init__(self) -> None:
            from core.config import load_config

            self._current_url = CHAOXING_HOME_URL
            self._muted = bool(load_config().get("browser_muted", True))
            self._host = host
            self._on_live_update_json_fn = self._emit_live_update
            try:
                self._muted = bool(self._host.setMuted(self._muted))
            except Exception:
                pass

        def _emit_live_update(self, raw_json: str) -> None:
            try:
                self._host.onLiveUpdateJson(str(raw_json))
            except Exception:
                pass

        def _notify_account_switch(self, username: str) -> None:
            try:
                self._host.onAccountSwitchStarted(str(username))
            except Exception:
                pass

        def set_current_url(self, url: str) -> None:
            if url:
                self._current_url = str(url)

        def is_available(self) -> bool:
            try:
                return bool(self._host.isWebViewReady())
            except Exception:
                return True

        def navigate(self, url: str) -> None:
            self._host.navigate(str(url))

        def go_back(self) -> None:
            self._host.goBack()

        def go_forward(self) -> None:
            self._host.goForward()

        def reload(self) -> None:
            self._host.reload()

        def get_url(self) -> str:
            try:
                live = str(self._host.getCurrentUrl() or "").strip()
                if live:
                    self._current_url = live
            except Exception:
                pass
            return self._current_url

        def list_frames(self) -> list[FrameInfo]:
            # core/scripts.py handles recursive same-origin iframe traversal automatically
            return [FrameInfo(frame_id="main", name="mainFrame", url=self.get_url(), is_main=True)]

        def eval_js(self, script: str, frame_id: str | None = None, timeout: float = 15.0) -> Any:
            timeout_ms = max(1000, int(float(timeout) * 1000))
            res = self._host.evalJsSync(str(script), str(frame_id or "main"), timeout_ms)
            if res is None:
                raise TimeoutError(f"Android WebView JS 执行超时或未就绪 ({timeout}s)")
            return str(res)

        def capture_rect_png(
            self,
            x: float,
            y: float,
            width: float,
            height: float,
            vw: float = 0.0,
            vh: float = 0.0,
        ) -> bytes | None:
            if width < 10 or height < 10:
                return None
            b64 = self._host.captureRectPngBase64(
                float(x), float(y), float(width), float(height), float(vw), float(vh)
            )
            if not b64:
                return None
            return base64.b64decode(str(b64))

        def stitch_pngs_vertically(self, png_slices: list[bytes]) -> bytes | None:
            valid = [p for p in (png_slices or []) if p]
            if not valid:
                return None
            if len(valid) == 1:
                return valid[0]
            try:
                payload = json.dumps([base64.b64encode(p).decode("ascii") for p in valid])
                b64 = self._host.stitchPngsVerticallyBase64(payload)
                if b64:
                    return base64.b64decode(str(b64))
            except Exception:
                pass
            return super().stitch_pngs_vertically(valid)

        def get_chaoxing_cookies(self, timeout: float = 10.0) -> list[dict[str, Any]]:
            try:
                raw = self._host.getChaoxingCookiesJson()
                if not raw:
                    return []
                parsed = json.loads(str(raw))
                return parsed if isinstance(parsed, list) else []
            except Exception:
                return []

        def open_external_url(self, url: str) -> None:
            if url:
                self._host.openExternalUrl(str(url))

        def open_auth_url(self, url: str) -> None:
            if url:
                self._host.openAuthUrl(str(url))

        def close_auth_window(self) -> None:
            self._host.closeAuthWindow()

        def open_map_picker(self) -> None:
            self._host.openMapPicker()

        def get_system_theme(self) -> str:
            info = self.get_system_theme_info()
            return str(info.get("theme") or "light")

        def get_system_theme_info(self) -> dict[str, Any]:
            try:
                raw = self._host.getThemeInfoJson()
                if raw:
                    obj = json.loads(str(raw))
                    if isinstance(obj, dict):
                        return obj
            except Exception:
                pass
            return {"theme": "light", "transparent": False}

        def get_muted(self) -> bool:
            return self._muted

        def set_muted(self, muted: bool) -> bool:
            want = bool(muted)
            try:
                self._muted = bool(self._host.setMuted(want))
                return self._muted
            except Exception:
                self._muted = want
                return self._muted

        def set_onboarding_fullscreen(self, active: bool) -> None:
            try:
                self._host.setOnboardingFullscreen(bool(active))
            except Exception:
                pass

        def set_web_modal_open(self, active: bool) -> None:
            try:
                self._host.setWebModalOpen(bool(active))
            except Exception:
                pass

    return MobileHostBridge()


def create_android_bridge(
    navigate_fn: Callable[[str], None],
    back_fn: Callable[[], None],
    forward_fn: Callable[[], None],
    reload_fn: Callable[[], None],
    eval_js_async_fn: Callable[[str, str, Callable[[str], None]], None],
    capture_png_fn: Callable[[float, float, float, float, float, float], Any] | None = None,
    get_cookies_json_fn: Callable[[], str] | None = None,
    open_external_fn: Callable[[str], None] | None = None,
    open_auth_url_fn: Callable[[str], None] | None = None,
    close_auth_window_fn: Callable[[], None] | None = None,
    open_map_picker_fn: Callable[[], None] | None = None,
    get_theme_info_json_fn: Callable[[], str] | None = None,
    set_muted_fn: Callable[[bool], bool] | None = None,
    on_live_update_json_fn: Callable[[str], None] | None = None,
) -> Any:
    """Instantiate MobileHostBridge bound to Android Kotlin callbacks."""
    from core.bridge import BrowserBridge, CHAOXING_HOME_URL, FrameInfo
    from core.config import load_config

    class MobileHostBridge(BrowserBridge):
        """Android System WebView implementation of ``core.bridge.BrowserBridge``."""

        platform_name = "android_webview"

        def __init__(self) -> None:
            self._current_url = CHAOXING_HOME_URL
            self._muted = bool(load_config().get("browser_muted", True))
            self._on_live_update_json_fn = on_live_update_json_fn
            if set_muted_fn:
                try:
                    self._muted = bool(set_muted_fn(self._muted))
                except Exception:
                    pass

        def set_current_url(self, url: str) -> None:
            if url:
                self._current_url = url

        def is_available(self) -> bool:
            return True

        def navigate(self, url: str) -> None:
            navigate_fn(url)

        def go_back(self) -> None:
            back_fn()

        def go_forward(self) -> None:
            forward_fn()

        def reload(self) -> None:
            reload_fn()

        def get_url(self) -> str:
            return self._current_url

        def list_frames(self) -> list[FrameInfo]:
            # core/scripts.py handles recursive same-origin iframe traversal automatically
            return [FrameInfo(frame_id="main", name="mainFrame", url=self._current_url, is_main=True)]

        def eval_js(self, script: str, frame_id: str | None = None, timeout: float = 15.0) -> Any:
            done = threading.Event()
            box: dict[str, Any] = {"value": None}

            def callback(result_str: str) -> None:
                box["value"] = result_str
                done.set()

            eval_js_async_fn(script, frame_id or "main", callback)
            if not done.wait(timeout=timeout):
                raise TimeoutError(f"Android WebView JS 执行超时 ({timeout}s)")
            return box["value"]

        def capture_rect_png(
            self,
            x: float,
            y: float,
            width: float,
            height: float,
            vw: float = 0.0,
            vh: float = 0.0,
        ) -> bytes | None:
            if not capture_png_fn or width < 10 or height < 10:
                return None
            raw = capture_png_fn(float(x), float(y), float(width), float(height), float(vw), float(vh))
            if raw is None:
                return None
            return bytes(raw)

        def get_chaoxing_cookies(self, timeout: float = 10.0) -> list[dict[str, Any]]:
            if not get_cookies_json_fn:
                return []
            try:
                raw = get_cookies_json_fn()
                if not raw:
                    return []
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, list) else []
            except Exception:
                return []

        def open_external_url(self, url: str) -> None:
            if url and open_external_fn:
                open_external_fn(url)

        def open_auth_url(self, url: str) -> None:
            if not url:
                return
            if open_auth_url_fn:
                open_auth_url_fn(url)
            else:
                self.open_external_url(url)

        def close_auth_window(self) -> None:
            if close_auth_window_fn:
                close_auth_window_fn()

        def open_map_picker(self) -> None:
            if open_map_picker_fn:
                open_map_picker_fn()
            else:
                self.open_external_url("https://www.bing.com/maps")

        def get_system_theme(self) -> str:
            info = self.get_system_theme_info()
            return str(info.get("theme") or "light")

        def get_system_theme_info(self) -> dict[str, Any]:
            if get_theme_info_json_fn:
                try:
                    raw = get_theme_info_json_fn()
                    if raw:
                        obj = json.loads(raw)
                        if isinstance(obj, dict):
                            return obj
                except Exception:
                    pass
            return {"theme": "light", "transparent": False}

        def get_muted(self) -> bool:
            return self._muted

        def set_muted(self, muted: bool) -> bool:
            want = bool(muted)
            if set_muted_fn:
                try:
                    self._muted = bool(set_muted_fn(want))
                    return self._muted
                except Exception:
                    pass
            self._muted = want
            return self._muted

        def set_onboarding_fullscreen(self, active: bool) -> None:
            # Mobile layout switches tabs natively; no desktop SplitContainer collapse needed
            return None

    return MobileHostBridge()


class _LiveUpdateTelemetryRelay:
    """Subscribes to ``core.paths.event_bus`` and pushes throttled Live Update snapshots to Kotlin."""

    def __init__(
        self,
        callback: Callable[[str], None] | None,
        on_account_switch: Callable[[str], None] | None = None,
    ) -> None:
        self._callback = callback
        self._on_account_switch = on_account_switch
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not self._callback:
            return
        self._thread = threading.Thread(target=self._run, name="LiveUpdateRelay", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        from core.paths import event_bus

        sub = event_bus.subscribe()
        task_state: dict[str, Any] = {"running": False}
        page_mode: dict[str, Any] = {"mode": "other", "label": "浏览模式", "detail": ""}
        chapter_title = ""
        completed_tasks = 0
        last_log = ""
        needs_attention = False
        attention_text = ""
        sign_success_until = 0.0
        sign_success_label = ""
        sign_success_msg = ""
        post_solve_status = ""  # "", "pending_submit", "submitted"
        post_solve_mode = "other"
        post_solve_label = ""
        post_solve_msg = ""
        post_solve_url = ""
        post_solve_until = 0.0
        current_url = ""
        last_push = 0.0
        last_video_bus_log = 0.0
        was_switching_account = False
        stage_entered_at = 0.0
        substage_entered_at = 0.0
        last_stage_name = ""
        last_stage_label = ""
        stage_max_progress = 0

        def _url_base(u: str) -> str:
            return (u or "").split("#", 1)[0].split("?", 1)[0].strip()

        def push(force: bool = False) -> None:
            nonlocal last_push, sign_success_until, post_solve_status, post_solve_until, stage_max_progress
            try:
                now = time.time()
                if not force and (now - last_push) < 0.75:
                    return
                last_push = now
                if post_solve_until > 0.0 and now >= post_solve_until:
                    post_solve_status = ""
                    post_solve_until = 0.0

                is_running_now = bool(task_state.get("running"))
                if sign_success_until > now:
                    snap = {
                        "running": is_running_now,
                        "kind": "sign",
                        "mode": "sign",
                        "stage": "sign_success",
                        "title": f"签到成功 · {sign_success_label}" if sign_success_label else "签到成功",
                        "subtitle": sign_success_msg or "已完成学习通签到",
                        "short_critical_text": "签到成功",
                        "progress": 100,
                        "indeterminate": False,
                        "segment_index": 2,
                        "chapter_title": chapter_title,
                        "completed_tasks": completed_tasks,
                        "elapsed_sec": 0,
                        "needs_attention": False,
                        "last_log": last_log,
                        "ts": now,
                    }
                elif (
                    post_solve_status == "submitted"
                    and (not is_running_now or task_state.get("kind") != "chapter")
                    and (post_solve_until == 0.0 or post_solve_until > now)
                ):
                    sign_success_until = 0.0
                    snap = {
                        "running": False,
                        "kind": "solve_done",
                        "mode": post_solve_mode or "other",
                        "stage": "submitted",
                        "title": f"已提交 · {post_solve_label}" if post_solve_label else "已提交",
                        "subtitle": post_solve_msg or "答案已自动提交完成",
                        "short_critical_text": "已提交",
                        "progress": 100,
                        "indeterminate": False,
                        "segment_index": 2,
                        "chapter_title": chapter_title,
                        "completed_tasks": completed_tasks,
                        "elapsed_sec": 0,
                        "needs_attention": False,
                        "last_log": last_log,
                        "ts": now,
                    }
                elif post_solve_status == "pending_submit" and not is_running_now:
                    sign_success_until = 0.0
                    snap = {
                        "running": False,
                        "kind": "solve_done",
                        "mode": post_solve_mode or "other",
                        "stage": "pending_submit",
                        "title": f"待提交 · {post_solve_label}" if post_solve_label else "待提交",
                        "subtitle": post_solve_msg or "答题已完成，请核对后点击提交",
                        "short_critical_text": "待提交",
                        "progress": 100,
                        "indeterminate": False,
                        "segment_index": 2,
                        "chapter_title": chapter_title,
                        "completed_tasks": completed_tasks,
                        "elapsed_sec": 0,
                        "needs_attention": False,
                        "last_log": last_log,
                        "ts": now,
                    }
                else:
                    sign_success_until = 0.0
                    snap = _build_live_update_snapshot(
                        task_state=task_state,
                        page_mode=page_mode,
                        chapter_title=chapter_title,
                        completed_tasks=completed_tasks,
                        last_log=last_log,
                        needs_attention=needs_attention,
                        attention_text=attention_text,
                        stage_elapsed_sec=(max(0.0, now - stage_entered_at) if stage_entered_at > 0.0 else 0.0),
                        substage_elapsed_sec=(max(0.0, now - substage_entered_at) if substage_entered_at > 0.0 else 0.0),
                        min_stage_progress=stage_max_progress,
                    )
                    if is_running_now and str(task_state.get("stage") or "") == "thinking":
                        stage_max_progress = max(stage_max_progress, int(snap.get("progress") or 0))
                if self._callback:
                    self._callback(json.dumps(snap, ensure_ascii=False))
            except Exception as exc:
                try:
                    import logging as _lg
                    _lg.getLogger("LiveUpdateRelay").exception("push failed: %s", exc)
                except Exception:
                    pass

        try:
            while not self._stop.is_set():
                wait_sec = 1.5
                now_t = time.time()
                next_deadline = 0.0
                if sign_success_until > 0.0:
                    next_deadline = sign_success_until
                if post_solve_until > 0.0 and (next_deadline == 0.0 or post_solve_until < next_deadline):
                    next_deadline = post_solve_until
                if next_deadline > 0.0:
                    rem = next_deadline - now_t
                    if rem <= 0.0:
                        if sign_success_until > 0.0 and now_t >= sign_success_until:
                            sign_success_until = 0.0
                        if post_solve_until > 0.0 and now_t >= post_solve_until:
                            post_solve_status = ""
                            post_solve_until = 0.0
                        push(force=True)
                        continue
                    wait_sec = max(0.05, min(0.35, rem))
                try:
                    evt = sub.get(timeout=wait_sec)
                except queue.Empty:
                    now_t = time.time()
                    expired = False
                    if sign_success_until > 0.0 and now_t >= sign_success_until:
                        sign_success_until = 0.0
                        expired = True
                    if post_solve_until > 0.0 and now_t >= post_solve_until:
                        post_solve_status = ""
                        post_solve_until = 0.0
                        expired = True
                    if expired:
                        push(force=True)
                    elif task_state.get("running"):
                        push(force=False)
                    continue

                etype = evt.get("type")
                data = evt.get("data") or {}
                if not isinstance(data, dict):
                    continue

                # Mirror all non-log EventBus state transitions into android_runtime_full.log
                # (export-only, never emitted back to the in-app AI console; skip sensitive config payload)
                if etype not in ("log", "config_updated"):
                    is_video_tick = (etype == "solve_state" and data.get("stage") == "video")
                    now_log_t = time.time()
                    if (not is_video_tick) or (now_log_t - last_video_bus_log >= 9.5):
                        if is_video_tick:
                            last_video_bus_log = now_log_t
                        try:
                            import logging as _lg
                            _lg.getLogger("EventBus").info("[%s] %s", etype, json.dumps(data, ensure_ascii=False)[:400])
                        except Exception:
                            pass

                if etype == "sign_result" and data.get("ok"):
                    sign_success_label = str(data.get("label") or "签到").strip()
                    sign_success_msg = str(data.get("message") or "签到成功").strip()
                    sign_success_until = time.time() + 3.0
                    push(force=True)
                    continue

                if etype == "solve_outcome":
                    st = str(data.get("status") or "").strip()
                    if st in ("pending_submit", "submitted"):
                        post_solve_status = st
                        post_solve_mode = str(data.get("mode") or page_mode.get("mode") or "other")
                        post_solve_label = str(data.get("mode_label") or "").strip()
                        post_solve_msg = str(data.get("message") or "").strip()
                        post_solve_url = current_url
                        post_solve_until = (time.time() + 6.0) if st == "submitted" else 0.0
                        push(force=True)
                    continue

                if etype == "url":
                    new_u = str(data.get("url") or "").strip()
                    if new_u:
                        current_url = new_u
                        if (
                            post_solve_status == "pending_submit"
                            and post_solve_url
                            and _url_base(new_u) != _url_base(post_solve_url)
                        ):
                            post_solve_status = ""
                            post_solve_until = 0.0
                            push(force=True)
                    continue

                if etype == "solve_state":
                    prev_running = bool(task_state.get("running"))
                    task_state = dict(data)
                    cur_stage_name = str(task_state.get("stage") or "")
                    cur_stage_label = str(task_state.get("stage_label") or "").strip()
                    if not task_state.get("running"):
                        stage_entered_at = 0.0
                        substage_entered_at = 0.0
                        last_stage_name = ""
                        last_stage_label = ""
                        stage_max_progress = 0
                    elif cur_stage_name != last_stage_name or not prev_running:
                        now_st = time.time()
                        last_stage_name = cur_stage_name
                        last_stage_label = cur_stage_label
                        stage_entered_at = now_st
                        substage_entered_at = now_st
                        stage_max_progress = 0
                    elif cur_stage_label != last_stage_label:
                        last_stage_label = cur_stage_label
                        substage_entered_at = time.time()
                    if task_state.get("running") and not prev_running:
                        completed_tasks = 0
                        needs_attention = False
                        attention_text = ""
                        post_solve_status = ""
                        post_solve_until = 0.0
                    elif task_state.get("running") and cur_stage_name in ("scanning", "capturing", "thinking", "video", "navigating"):
                        # Entering a new active work stage clears any stale safety/attention banner from a previous quiz
                        if needs_attention and "[需要人工]" not in attention_text and "验证码" not in attention_text:
                            needs_attention = False
                            attention_text = ""
                    elif not task_state.get("running") and prev_running and post_solve_status == "submitted":
                        # Keep "已提交" visible for 5s after task finishes
                        post_solve_until = time.time() + 5.0
                    push(force=True)

                elif etype == "page_mode":
                    page_mode = dict(data)
                    push(force=False)

                elif etype == "account_state":
                    is_sw = bool(data.get("switching"))
                    if is_sw:
                        if not was_switching_account:
                            was_switching_account = True
                            # 切换账号时立即清空上一个账号遗留的作答/待提交/章节状态
                            task_state = {"running": False}
                            post_solve_status = ""
                            post_solve_until = 0.0
                            sign_success_until = 0.0
                            needs_attention = False
                            attention_text = ""
                            chapter_title = ""
                            completed_tasks = 0
                            stage_entered_at = 0.0
                            substage_entered_at = 0.0
                            last_stage_name = ""
                            last_stage_label = ""
                            stage_max_progress = 0
                            push(force=True)
                            if self._on_account_switch:
                                try:
                                    self._on_account_switch("start:" + str(data.get("active_username") or ""))
                                except Exception:
                                    pass
                    elif was_switching_account:
                        was_switching_account = False
                        if self._on_account_switch:
                            try:
                                err_txt = str(data.get("error") or "").strip()
                                if data.get("logged_in") and not err_txt:
                                    self._on_account_switch("done:" + str(data.get("active_username") or ""))
                                else:
                                    self._on_account_switch("fail:" + (err_txt or "账号切换未完成"))
                            except Exception:
                                pass

                elif etype == "log":
                    msg = str(data.get("message") or "").strip()
                    if not msg:
                        continue
                    last_log = msg
                    m_jump = _RE_CHAPTER_JUMP.search(msg)
                    if m_jump:
                        chapter_title = m_jump.group(1).strip()
                    if "已完成（耗时" in msg or "已完成并自动提交" in msg:
                        completed_tasks += 1
                    if "[需要人工]" in msg or "验证码" in msg or "[安全拦截]" in msg:
                        needs_attention = True
                        attention_text = msg[:120]
                        push(force=True)
                    elif "巡航结束" in msg or "全部作答已完成" in msg:
                        push(force=True)

                elif etype == "cli_install":
                    # Reflect Linux ARM64 CLI download progress in Live Updates too
                    running_dl = bool(data.get("running"))
                    if running_dl or data.get("done"):
                        dl_snap = {
                            "running": running_dl,
                            "kind": "cli_install",
                            "mode": "cli_install",
                            "stage": str(data.get("stage") or "downloading"),
                            "title": f"下载 Linux ARM64 CLI · {data.get('target', '')}",
                            "subtitle": str(data.get("message") or ""),
                            "short_critical_text": (
                                f"下{int(data.get('percent', 0))}%"
                                if int(data.get("percent", -1)) >= 0
                                else "下载中"
                            ),
                            "progress": max(0, min(100, int(data.get("percent", 0)))),
                            "indeterminate": int(data.get("percent", -1)) < 0,
                            "segment_index": 0 if running_dl else 2,
                            "chapter_title": "",
                            "completed_tasks": 0,
                            "elapsed_sec": 0,
                            "needs_attention": False,
                            "last_log": str(data.get("message") or ""),
                            "ts": time.time(),
                        }
                        try:
                            if self._callback:
                                self._callback(json.dumps(dl_snap, ensure_ascii=False))
                        except Exception:
                            pass
        finally:
            event_bus.unsubscribe(sub)


def start_mobile_backend(bridge: Any, port: int = 0) -> tuple[Any, Any, str, _LiveUpdateTelemetryRelay]:
    """Start the embedded Python HTTP/SSE backend + Android ARM64 CLI patch + Live Update relay."""
    from android_cli_arm64 import install_android_cli_patch

    # MUST patch core.cli_manager & core.ai_engine BEFORE importing core.bridge / core.server
    # so all `from .cli_manager import ...` bindings receive the Android ARM64 implementations.
    install_android_cli_patch()

    from core.bridge import PipelineController
    from core.server import NeoAppServer

    controller = PipelineController(bridge)
    server = NeoAppServer(controller, host="127.0.0.1", port=port)
    ui_url = server.start()

    relay = _LiveUpdateTelemetryRelay(
        getattr(bridge, "_on_live_update_json_fn", None),
        on_account_switch=getattr(bridge, "_notify_account_switch", None),
    )
    relay.start()
    return server, controller, ui_url, relay


def get_always_foreground_js() -> str:
    """Expose core/scripts.py's anti-pause init script so Kotlin can register it on WebView."""
    from core.scripts import build_always_foreground_init_js

    return build_always_foreground_init_js()
