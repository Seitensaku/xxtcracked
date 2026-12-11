"""Platform-agnostic BrowserBridge contract, Mode Detection, Stopwatch & Chapter Auto-Runner.

Supports:
- Auto page mode detection: 章节模式 (chapter) / 考试模式 (exam) / 作业模式 (homework)
- Real-time stopwatch state (total / thinking / filling timing) pushed to HTML UI via SSE
- Chapter mode full-auto runner: unfinished task detection, background-safe video playback,
  in-video popup quiz AI solving, chapter quiz auto-submit, and automatic next tab/chapter jump
- Exam & Homework mode: extract -> screenshot -> AI think (live timer) -> human-paced fill
  (never auto-submits exams/homeworks)
"""

from __future__ import annotations

import base64
import hashlib
import queue
import random
import re
import shutil
import struct
import threading
import time
import webbrowser
import zlib
from dataclasses import dataclass
from typing import Any

from .ai_engine import provider_needs_screenshots, run_ai_inference
from .config import get_auto_login_credentials, load_config, set_last_login_account
from .paths import IMG_DIR, event_bus
from .scripts import (
    build_auto_login_js,
    build_chapter_inspect_js,
    build_chapter_next_step_js,
    build_chapter_quiz_confirm_js,
    build_chapter_quiz_submit_js,
    build_check_question_images_js,
    build_clear_tracked_account_cookie_js,
    build_click_sidebar_course_js,
    build_collapse_answer_sheet_js,
    build_detect_logged_in_account_js,
    build_detect_page_mode_js,
    build_document_complete_js,
    build_exam_completion_check_js,
    build_exam_submit_js,
    build_exam_submit_verify_js,
    build_extract_questions_js,
    build_fill_single_answer_js,
    build_frame_offset_js,
    build_get_exam_total_count_js,
    build_jump_to_question_js,
    build_next_question_js,
    build_open_answer_sheet_js,
    build_prepare_question_visual_js,
    build_prev_question_js,
    build_restore_answer_sheet_js,
    build_restore_question_visual_js,
    build_scroll_question_js,
    build_try_new_version_js,
    build_try_open_full_preview_js,
    build_video_quiz_submit_js,
    build_video_tick_js,
    parse_js_json,
)

CHAOXING_HOME_URL = "https://i.chaoxing.com"
CHAOXING_LOGOUT_URL = "https://passport2.chaoxing.com/logout.html?refer=https%3A%2F%2Fi.chaoxing.com"
CHAOXING_LOGIN_URL = "https://passport2.chaoxing.com/login?fid=&newversion=true&refer=https%3A%2F%2Fi.chaoxing.com"


def _fmt_sec(sec: float) -> str:
    sec = max(0.0, float(sec))
    if sec < 60:
        return f"{sec:.1f}s"
    mins = int(sec // 60)
    rem = sec - mins * 60
    return f"{mins}分{rem:.1f}秒"


def _fmt_mmss(sec: float) -> str:
    s = max(0, int(sec))
    return f"{s // 60:02d}:{s % 60:02d}"


@dataclass
class FrameInfo:
    frame_id: str
    name: str
    url: str
    is_main: bool = False


class BrowserBridge:
    """Abstract interface implemented by each OS native WebView shell."""

    platform_name: str = "generic"

    def is_available(self) -> bool:
        return True

    def navigate(self, url: str) -> None:
        raise NotImplementedError

    def go_back(self) -> None:
        raise NotImplementedError

    def go_forward(self) -> None:
        raise NotImplementedError

    def reload(self) -> None:
        raise NotImplementedError

    def get_url(self) -> str:
        return ""

    def list_frames(self) -> list[FrameInfo]:
        return [FrameInfo(frame_id="main", name="mainFrame", url=self.get_url(), is_main=True)]

    def eval_js(self, script: str, frame_id: str | None = None, timeout: float = 15.0) -> Any:
        raise NotImplementedError

    def capture_rect_png(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        vw: float = 0.0,
        vh: float = 0.0,
    ) -> bytes | None:
        return None

    def stitch_pngs_vertically(self, png_slices: list[bytes]) -> bytes | None:
        """Vertically stitch multiple cropped PNG slices into a single tall PNG (Windows PIL/Qt or Android override)."""
        valid = [p for p in (png_slices or []) if p]
        if not valid:
            return None
        if len(valid) == 1:
            return valid[0]
        # 1. Try Pillow (fast path on desktop Python)
        try:
            import io
            from PIL import Image

            imgs = [Image.open(io.BytesIO(raw)).convert("RGBA") for raw in valid]
            max_w = max(im.width for im in imgs)
            total_h = sum(im.height for im in imgs)
            scale = min(1.0, 4800.0 / max(1, total_h))
            out_w = max(1, int(round(max_w * scale)))
            out_h = max(1, int(round(total_h * scale)))
            canvas = Image.new("RGB", (out_w, out_h), (255, 255, 255))
            cur_y = 0
            for im in imgs:
                if scale < 0.999:
                    im = im.resize((max(1, int(round(im.width * scale))), max(1, int(round(im.height * scale)))), Image.LANCZOS)
                canvas.paste(im, (0, cur_y), im)
                cur_y += im.height
            buf = io.BytesIO()
            canvas.save(buf, format="PNG")
            return buf.getvalue()
        except Exception:
            pass
        # 2. Try PySide6 QImage/QPainter (always present in Windows desktop app)
        try:
            from PySide6.QtCore import QBuffer, QIODevice, Qt
            from PySide6.QtGui import QColor, QImage, QPainter

            qimgs = []
            for raw in valid:
                qi = QImage.fromData(raw, "PNG")
                if not qi.isNull() and qi.width() > 0 and qi.height() > 0:
                    qimgs.append(qi)
            if qimgs:
                max_w = max(qi.width() for qi in qimgs)
                total_h = sum(qi.height() for qi in qimgs)
                scale = min(1.0, 4800.0 / max(1, total_h))
                out_w = max(1, int(round(max_w * scale)))
                out_h = max(1, int(round(total_h * scale)))
                out_img = QImage(out_w, out_h, QImage.Format.Format_ARGB32)
                out_img.fill(QColor(255, 255, 255))
                painter = QPainter(out_img)
                cur_y = 0
                for qi in qimgs:
                    dw = max(1, int(round(qi.width() * scale)))
                    dh = max(1, int(round(qi.height() * scale)))
                    if scale < 0.999:
                        qi = qi.scaled(dw, dh, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
                    painter.drawImage(0, cur_y, qi)
                    cur_y += dh
                painter.end()
                qbuf = QBuffer()
                qbuf.open(QIODevice.OpenModeFlag.WriteOnly)
                out_img.save(qbuf, "PNG")
                return bytes(qbuf.data())
        except Exception:
            pass
        # 3. Try macOS Quartz/CoreGraphics (zero third-party imaging dependency on macOS)
        try:
            import sys as _sys

            if _sys.platform == "darwin":
                from desktop.macos_shell import stitch_pngs_vertically_quartz

                res = stitch_pngs_vertically_quartz(valid)
                if res:
                    return res
        except Exception:
            pass
        return valid[0]

    def open_external_url(self, url: str) -> None:
        if url:
            webbrowser.open(url)

    def open_auth_url(self, url: str) -> None:
        self.open_external_url(url)

    def close_auth_window(self) -> None:
        return None

    def get_system_theme(self) -> str:
        return "light"

    def get_system_theme_info(self) -> dict[str, Any]:
        return {
            "theme": self.get_system_theme(),
            "transparent": False,
        }

    def get_chaoxing_cookies(self, timeout: float = 10.0) -> list[dict[str, Any]]:
        return []

    def open_map_picker(self) -> None:
        self.open_external_url("https://api.map.baidu.com/lbsapi/getpoint/index.html")

    def set_onboarding_fullscreen(self, active: bool) -> None:
        return None

    def set_web_modal_open(self, active: bool) -> None:
        return None

    def get_muted(self) -> bool:
        return False

    def set_muted(self, muted: bool) -> bool:
        return bool(muted)

    def save_text_file(
        self,
        default_name: str,
        content: str,
        title: str = "导出调试日志",
    ) -> dict[str, Any] | None:
        return None


class NullBrowserBridge(BrowserBridge):
    """Fallback bridge for --web-only / Termux server mode without an attached WebView shell."""

    platform_name = "web_only"

    def is_available(self) -> bool:
        return False

    def navigate(self, url: str) -> None:
        event_bus.emit_log(f"[纯网页模式] 当前未挂载内置 WebView，已尝试用系统浏览器打开: {url}")
        self.open_external_url(url)

    def go_back(self) -> None:
        pass

    def go_forward(self) -> None:
        pass

    def reload(self) -> None:
        pass

    def eval_js(self, script: str, frame_id: str | None = None, timeout: float = 15.0) -> Any:
        raise RuntimeError("当前运行在纯网页模式（--web-only），未挂载内置系统 WebView。")


class PipelineController:
    """Coordinates mode detection, auto-login, exam/homework solving (with live timer), and chapter auto-runner."""

    def __init__(self, bridge: BrowserBridge) -> None:
        self.bridge = bridge
        self._lock = threading.Lock()
        self._running = False
        self._stop_requested = False
        self._paused = False
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._auto_login_attempted = False
        self._startup_course_done = False
        self._startup_course_running = False
        self._switching_account = False
        self._active_username = ""
        self._current_url = CHAOXING_HOME_URL
        self._page_mode: dict[str, Any] = {
            "mode": "other",
            "label": "浏览模式",
            "detail": "请进入学习通章节、作业或考试页面",
        }
        self._task_state: dict[str, Any] = {
            "running": False,
            "paused": False,
            "kind": "",          # "solve" | "chapter"
            "mode": "other",
            "stage": "",
            "stage_label": "",
            "started_at": 0.0,
        }

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def get_page_mode(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._page_mode)

    def get_task_state(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._task_state)

    def _emit_task_state(
        self,
        running: bool,
        stage: str = "",
        stage_label: str = "",
        kind: str | None = None,
        mode: str | None = None,
        started_at: float | None = None,
    ) -> None:
        with self._lock:
            self._running = running
            if not running:
                self._paused = False
                self._pause_event.set()
            self._task_state["running"] = running
            self._task_state["paused"] = bool(self._paused and running)
            self._task_state["stage"] = stage
            self._task_state["stage_label"] = stage_label
            if kind is not None:
                self._task_state["kind"] = kind
            if mode is not None:
                self._task_state["mode"] = mode
            if started_at is not None:
                self._task_state["started_at"] = started_at
            elif not running:
                self._task_state["started_at"] = 0.0
            payload = dict(self._task_state)
        event_bus.publish("solve_state", payload)

    def _wait_if_paused(self) -> tuple[bool, bool]:
        """Block while paused until resumed or stopped. Returns (ok_to_continue, was_paused)."""
        if self._stop_requested:
            return False, False
        if not self._paused:
            return True, False
        while self._paused and not self._stop_requested:
            self._pause_event.wait(timeout=0.2)
        if self._stop_requested:
            return False, True
        return True, True

    def _get_url_question_index(self) -> int | None:
        """Extract 0-based `start=<n>` question index from Chaoxing paged exam/homework URL if present."""
        try:
            url = str(self.bridge.get_url() or "")
            m = re.search(r"[?&]start=(\d+)(?:&|#|$)", url)
            if m:
                return int(m.group(1))
        except Exception:
            pass
        return None

    @staticmethod
    def _sigs_match(sig_a: str, sig_b: str) -> bool:
        a = re.sub(r"\s+", "", (sig_a or "").strip())
        b = re.sub(r"\s+", "", (sig_b or "").strip())
        if not a or not b:
            return False
        if a == b:
            return True
        # Tolerate minor trailing DOM/editor text differences by matching leading 48 chars
        n = min(48, len(a), len(b))
        return n >= 16 and a[:n] == b[:n]

    def _jump_via_answer_sheet(
        self,
        target_step: int,
        expected_sig: str,
        mode_label: str,
    ) -> bool:
        """Jump directly to `target_step` via answer sheet (opening mobile '答题卡' first if needed)."""
        if self._stop_requested:
            return False
        # 若此前收起/隐藏过答题卡，先恢复可见再尝试打开与点击题号
        self._restore_answer_sheet()
        _, sig_before = self._peek_questions_snapshot()
        url_before = self.bridge.get_url()

        last_diag = ""
        def _try_click_num() -> bool:
            nonlocal last_diag
            raw_j = self.bridge.eval_js(build_jump_to_question_js(target_step), frame_id=None, timeout=5.0)
            j = parse_js_json(raw_j)
            if isinstance(j, dict):
                if j.get("ok"):
                    return True
                if j.get("diag"):
                    last_diag = str(j.get("diag"))
            return False

        clicked = False
        try:
            clicked = _try_click_num()
            if not clicked:
                # Mobile layout: open '答题卡' first, then poll briefly for question number buttons
                raw_open = self.bridge.eval_js(build_open_answer_sheet_js(), frame_id=None, timeout=5.0)
                op = parse_js_json(raw_open)
                if isinstance(op, dict) and op.get("clicked"):
                    via_open = op.get("via") or op.get("label") or "答题卡"
                    event_bus.emit_log(f"[{mode_label}] 已打开答题卡（{via_open}），正在直接跳转至第 {target_step + 1} 题...")
                    for _ in range(8):
                        if not self._sleep_cancelable(0.35):
                            return False
                        if _try_click_num():
                            clicked = True
                            break
                    if not clicked and last_diag:
                        event_bus.emit_log(f"[{mode_label}] [答题卡诊断] {last_diag}", level="warning")
        except Exception:
            clicked = False

        if not clicked:
            return False

        self._wait_for_question_change(
            sig_before,
            max_wait=8.0,
            expected_sig=expected_sig,
            prev_url=url_before,
        )
        cur_start = self._get_url_question_index()
        if cur_start is not None:
            return cur_start == target_step
        _, landed_sig = self._peek_questions_snapshot()
        return bool(not expected_sig or self._sigs_match(landed_sig, expected_sig))

    def _ensure_on_expected_question(
        self,
        expected_step: int,
        expected_sig: str,
        mode_label: str,
    ) -> bool:
        """Verify current single-question page matches `expected_step`/`expected_sig`; return to it if user navigated away."""
        if self._stop_requested:
            return False

        # 1. Fast exact check via URL `start=<index>` (Chaoxing mobile/desktop paged exam)
        cur_start = self._get_url_question_index()
        if cur_start is not None and cur_start == expected_step:
            return True

        # 2. Content signature check (when URL has no `start=` param)
        _, cur_sig = self._peek_questions_snapshot()
        if cur_start is None and (not expected_sig or self._sigs_match(cur_sig, expected_sig)):
            return True

        event_bus.emit_log(
            f"[{mode_label}] 检测到暂停期间题目位置发生变化，正在自动切回第 {expected_step + 1} 题...",
            level="warning",
        )
        try:
            # 3. When distance > 5 questions (or unknown URL index), open 答题卡 and jump directly!
            need_sheet_jump = cur_start is None or abs(expected_step - cur_start) > 5
            if need_sheet_jump and self._jump_via_answer_sheet(expected_step, expected_sig, mode_label):
                return True

            # 4. If URL exposes `start=<n>`, step directly in the exact right direction!
            cur_start = self._get_url_question_index()
            if cur_start is not None:
                max_hops = min(40, abs(expected_step - cur_start) + 2)
                for _ in range(max_hops):
                    if self._stop_requested:
                        return False
                    ok_p, _ = self._wait_if_paused()
                    if not ok_p:
                        return False
                    cur_start = self._get_url_question_index()
                    if cur_start is None or cur_start == expected_step:
                        return cur_start == expected_step
                    step_fn = build_next_question_js if cur_start < expected_step else build_prev_question_js
                    _, s_now = self._peek_questions_snapshot()
                    u_now = self.bridge.get_url()
                    raw_mv = self.bridge.eval_js(step_fn(click=True), frame_id=None, timeout=4.0)
                    mv = parse_js_json(raw_mv)
                    if not (isinstance(mv, dict) and mv.get("clicked")):
                        break
                    self._wait_for_question_change(s_now, max_wait=6.0, prev_url=u_now)
                return self._get_url_question_index() == expected_step

            # 5. Fallback when URL has no `start=`: search nearby questions by signature
            if expected_sig:
                for direction_fn in (build_next_question_js, build_prev_question_js):
                    for _ in range(5):
                        if self._stop_requested:
                            return False
                        _, s_now = self._peek_questions_snapshot()
                        if self._sigs_match(s_now, expected_sig):
                            return True
                        raw_mv = self.bridge.eval_js(direction_fn(click=True), frame_id=None, timeout=4.0)
                        mv = parse_js_json(raw_mv)
                        if not (isinstance(mv, dict) and mv.get("clicked")):
                            break
                        self._wait_for_question_change(s_now, max_wait=4.0, expected_sig=expected_sig)
                        _, s_after = self._peek_questions_snapshot()
                        if self._sigs_match(s_after, expected_sig):
                            return True
        except Exception as exc:
            event_bus.emit_log(f"[{mode_label}] 切回第 {expected_step + 1} 题异常: {exc}", level="warning")
        cur_start = self._get_url_question_index()
        if cur_start is not None:
            return cur_start == expected_step
        _, final_sig = self._peek_questions_snapshot()
        return bool(not expected_sig or self._sigs_match(final_sig, expected_sig))

    def _sleep_cancelable(self, seconds: float) -> bool:
        """Sleep up to `seconds`, returning False early if stop was requested."""
        end = time.time() + seconds
        while time.time() < end:
            if self._stop_requested:
                return False
            time.sleep(min(0.15, max(0.02, end - time.time())))
        return not self._stop_requested

    def get_active_account(self) -> str:
        with self._lock:
            return self._active_username

    def _emit_account_state(
        self,
        logged_in: bool = False,
        switching: bool | None = None,
        notice: str = "",
        error: str = "",
    ) -> None:
        with self._lock:
            active_u = self._active_username
            sw = self._switching_account if switching is None else switching
        event_bus.publish(
            "account_state",
            {
                "active_username": active_u,
                "logged_in": logged_in,
                "switching": sw,
                "notice": notice,
                "error": error,
            },
        )

    def _probe_logged_in_account(self) -> dict[str, Any]:
        """Inspect Chaoxing session state & synchronize active_username / last_login_username."""
        if not self.bridge.is_available():
            return {"ok": False, "loggedIn": False, "isLoginPage": False, "trackedUser": ""}
        try:
            raw = self.bridge.eval_js(build_detect_logged_in_account_js(), frame_id=None, timeout=5.0)
            info = parse_js_json(raw)
            if not isinstance(info, dict) or not info.get("ok"):
                return {"ok": False, "loggedIn": False, "isLoginPage": False, "trackedUser": ""}
            logged_in = bool(info.get("loggedIn"))
            is_login = bool(info.get("isLoginPage"))
            tracked = str(info.get("trackedUser") or "").strip()
            cfg = load_config()

            if is_login:
                with self._lock:
                    if not self._switching_account:
                        self._active_username = ""
            elif logged_in:
                resolved = tracked or self._active_username or str(cfg.get("last_login_username") or "").strip()
                if resolved:
                    with self._lock:
                        self._active_username = resolved
                    if resolved != cfg.get("last_login_username"):
                        try:
                            set_last_login_account(resolved)
                        except Exception:
                            pass
            self._emit_account_state(logged_in=logged_in)
            return info
        except Exception:
            return {"ok": False, "loggedIn": False, "isLoginPage": False, "trackedUser": ""}

    def on_url_changed(self, url: str) -> None:
        self._current_url = url or ""
        if "passport2.chaoxing.com" not in self._current_url:
            self._auto_login_attempted = False
        event_bus.publish("url", {"url": self._current_url})

    def on_page_loaded(self, url: str) -> None:
        self._current_url = url or self._current_url
        cfg = load_config()
        auto_u, auto_p = get_auto_login_credentials(cfg)
        if (
            "passport2.chaoxing.com" in self._current_url
            and cfg.get("auto_login", True)
            and auto_u
            and auto_p
            and not self._auto_login_attempted
            and not self._switching_account
        ):
            self._auto_login_attempted = True
            threading.Timer(0.25, self._auto_login_with_retry).start()

        # 页面加载完成后延迟 1.0s 自动识别当前模式及登录账号状态
        if self.bridge.is_available():
            threading.Timer(1.0, self._safe_post_load_bg).start()

        # 每次启动进入超星个人空间主页后，自动打开左侧「课程」并点击右上角「体验新版」（已在新版则跳过）
        low_url = (self._current_url or "").lower()
        if (
            self.bridge.is_available()
            and "i.chaoxing.com" in low_url
            and "passport2.chaoxing.com" not in low_url
            and not self._startup_course_done
            and not self._startup_course_running
            and not self._switching_account
        ):
            self._startup_course_running = True
            threading.Timer(0.35, self._run_startup_open_course_and_new_ui).start()

    def _run_startup_open_course_and_new_ui(self) -> None:
        """On app startup home load: open left-sidebar '课程' and click top-right '体验新版' if not already new."""
        try:
            # 1. Click left sidebar '课程' and confirm the course iframe/tab actually activates
            course_ready = False
            logged_click = False
            for _ in range(15):
                if not self.bridge.is_available() or self._switching_account:
                    return
                if "passport2.chaoxing.com" in (self.bridge.get_url() or "").lower():
                    return
                try:
                    raw = self.bridge.eval_js(build_click_sidebar_course_js(), frame_id=None, timeout=4.0)
                    res = parse_js_json(raw)
                    st = res.get("status") if isinstance(res, dict) else ""
                    if st == "CLICKED_COURSE":
                        if not logged_click:
                            event_bus.emit_log("[启动导航] 已自动打开左侧「课程」")
                            logged_click = True
                    elif st == "ALREADY_ON_COURSE":
                        course_ready = True
                        break
                    elif st == "NOT_HOME":
                        return
                except Exception:
                    pass
                time.sleep(0.45)

            if not course_ready:
                return

            # Mark done so subsequent manual home visits won't force-jump away
            self._startup_course_done = True

            # 2. Poll main + all subframes for top-right '体验新版' button (skip if already on new version)
            ready_without_btn_rounds = 0
            for _ in range(18):
                time.sleep(0.4)
                if not self.bridge.is_available() or self._switching_account:
                    return
                frames = self.bridge.list_frames()
                saw_course_ready = False
                for fr in frames:
                    try:
                        fid = None if fr.is_main else fr.frame_id
                        raw = self.bridge.eval_js(build_try_new_version_js(), frame_id=fid, timeout=4.0)
                        res = parse_js_json(raw)
                        if not isinstance(res, dict):
                            continue
                        st = res.get("status") or ""
                        if st == "ALREADY_NEW":
                            event_bus.emit_log("[启动导航] 当前已是新版课程界面，无需切换。")
                            return
                        if st == "CLICKED_NEW_VERSION":
                            event_bus.emit_log("[启动导航] 已自动点击右上角「体验新版」。")
                            return
                        if st == "COURSE_READY_NO_BTN":
                            saw_course_ready = True
                    except Exception:
                        continue
                if saw_course_ready:
                    ready_without_btn_rounds += 1
                    if ready_without_btn_rounds >= 3:
                        return
        except Exception:
            pass
        finally:
            self._startup_course_running = False

    def _auto_login_with_retry(self) -> None:
        """Run startup auto-login quickly; if page JS missed the first click, retry once after 2.2s."""
        res = self.try_auto_login()
        if not res.get("ok"):
            return

        def _check_and_retry() -> None:
            try:
                if self._switching_account or not self.bridge.is_available():
                    return
                if "passport2.chaoxing.com" not in (self.bridge.get_url() or "").lower():
                    return
                raw = self.bridge.eval_js(build_detect_logged_in_account_js(), frame_id=None, timeout=4.0)
                st = parse_js_json(raw)
                if isinstance(st, dict) and st.get("isLoginPage") and not st.get("loginError"):
                    self.try_auto_login()
            except Exception:
                pass

        threading.Timer(2.2, _check_and_retry).start()

    def _collapse_answer_sheet(self, log_once: bool = False) -> bool:
        """Auto-collapse Chaoxing's right-side answer card (答题卡) so options/formulas are never blocked."""
        if not self.bridge.is_available():
            return False
        try:
            raw = self.bridge.eval_js(build_collapse_answer_sheet_js(), frame_id=None, timeout=4.0)
            res = parse_js_json(raw)
            if isinstance(res, dict) and res.get("collapsed"):
                if log_once:
                    event_bus.emit_log("已自动收起右侧答题卡，避免遮挡题目与选项。")
                return True
        except Exception:
            pass
        return False

    def _restore_answer_sheet(self) -> None:
        """Restore right-side answer card once question scanning/screenshotting is finished."""
        if not self.bridge.is_available():
            return
        try:
            self.bridge.eval_js(build_restore_answer_sheet_js(), frame_id=None, timeout=4.0)
        except Exception:
            pass

    def _safe_post_load_bg(self) -> None:
        try:
            self.detect_page_mode()
        except Exception:
            pass
        try:
            if not self._switching_account:
                self._probe_logged_in_account()
        except Exception:
            pass

    def detect_page_mode(self) -> dict[str, Any]:
        """Auto-detect whether current page is 章节模式 / 考试模式 / 作业模式."""
        if not self.bridge.is_available():
            return self.get_page_mode()
        try:
            raw = self.bridge.eval_js(build_detect_page_mode_js(), frame_id=None, timeout=6.0)
            info = parse_js_json(raw)
            if isinstance(info, dict) and info.get("mode"):
                with self._lock:
                    self._page_mode = info
                event_bus.publish("page_mode", info)
                return info
        except Exception:
            pass
        return self.get_page_mode()

    def reset_auto_login_flag(self) -> None:
        self._auto_login_attempted = False

    def try_auto_login(self, username: str = "", password: str = "") -> dict[str, Any]:
        if not self.bridge.is_available():
            msg = "当前未挂载内置系统 WebView，无法执行页面自动登录。"
            event_bus.emit_log(msg, level="warning")
            return {"ok": False, "message": msg}
        cfg = load_config()
        u = (username or "").strip()
        p = (password or "").strip()
        if not u or not p:
            u, p = get_auto_login_credentials(cfg)
        if not u or not p:
            msg = "未配置学习通账号密码，跳过自动登录。"
            event_bus.emit_log(msg)
            return {"ok": False, "message": msg}
        try:
            res = self.bridge.eval_js(build_auto_login_js(u, p), frame_id=None)
            parsed = parse_js_json(res)
            val = parsed if isinstance(parsed, str) else str(res or "")
            if "LOGIN_SUBMITTED" in val:
                with self._lock:
                    self._active_username = u
                try:
                    set_last_login_account(u, p)
                except Exception:
                    pass
                event_bus.emit_log(f"自动登录: 已使用账号 {u} 触发登录")
                return {"ok": True, "message": f"已使用账号 {u} 触发自动登录"}
            return {"ok": False, "message": "当前不是登录页"}
        except Exception as e:
            msg = f"自动登录执行异常: {e}"
            event_bus.emit_log(msg, level="warning")
            return {"ok": False, "message": msg}

    def switch_account(self, username: str) -> tuple[bool, str, bool]:
        """Switch Chaoxing account: prompt if already logged in as same user; else logout & auto-login."""
        if not self.bridge.is_available():
            return False, "当前未挂载内置系统 WebView，无法切换学习通账号。", False
        target_u = (username or "").strip()
        if not target_u:
            return False, "请选择要切换的账号。", False

        cfg = load_config()
        acc = next(
            (a for a in (cfg.get("saved_accounts") or []) if isinstance(a, dict) and a.get("username") == target_u),
            None,
        )
        if not acc or not acc.get("password"):
            return False, f"账号 {target_u} 未保存密码，请先补充密码后保存。", False

        with self._lock:
            if self._switching_account:
                return False, "正在切换账号中，请稍候...", False

        probe = self._probe_logged_in_account()
        logged_in = bool(probe.get("loggedIn"))
        cur_user = str(probe.get("trackedUser") or self._active_username or "").strip()
        if logged_in and cur_user and cur_user == target_u:
            msg = f"当前已登录账号 {target_u}，与所选账号一致，无需重复切换。"
            event_bus.emit_log(f"[账号管理] {msg}")
            return False, msg, True

        with self._lock:
            was_running = self._running
            if was_running:
                self._stop_requested = True
                self._paused = False
                self._pause_event.set()
            self._switching_account = True
            self._auto_login_attempted = True
        if was_running:
            event_bus.emit_log(f"[账号切换] 检测到上一账号仍有任务运行，已自动停止后再切换至 {target_u}...", level="warning")
        self._emit_account_state(logged_in=logged_in, switching=True, notice=f"正在切换至账号 {target_u}...")

        t = threading.Thread(
            target=self._run_account_switch,
            args=(target_u, str(acc["password"]), logged_in),
            daemon=True,
        )
        t.start()
        return True, f"正在退出当前账号并登录 {target_u}...", False

    def _run_account_switch(self, target_u: str, target_p: str, need_logout: bool) -> None:
        try:
            # 等待上一账号正在执行的作答/刷课线程响应停止信号（最多等待 4s），避免与新账号登录并发抢占 WebView
            stop_deadline = time.time() + 4.0
            while time.time() < stop_deadline:
                with self._lock:
                    still_running = self._running
                if not still_running:
                    break
                time.sleep(0.1)
            with self._lock:
                still_running = self._running
            if still_running:
                # 若旧线程正阻塞在 AI 网络请求中，先立即通知前端/灵动岛清空运行态；旧线程返回后会因 _stop_requested 立即中止
                self._emit_task_state(False, kind="", stage="", stage_label="", mode="other", started_at=0.0)

            set_last_login_account(target_u, target_p)
            try:
                self.bridge.eval_js(build_clear_tracked_account_cookie_js(), frame_id=None, timeout=4.0)
            except Exception:
                pass

            if need_logout:
                event_bus.emit_log(f"[账号切换] 正在退出当前账号，准备登录 {target_u}...")
                self.bridge.navigate(CHAOXING_LOGOUT_URL)
                time.sleep(1.5)
            else:
                cur_url = (self._current_url or "").lower()
                if "passport2.chaoxing.com" not in cur_url or "/mlogin" in cur_url:
                    event_bus.emit_log(f"[账号切换] 正在跳转学习通登录页以登录 {target_u}...")
                    self.bridge.navigate(CHAOXING_LOGIN_URL)
                    time.sleep(1.2)

            # 等待登录页输入框就绪并触发登录
            submitted = False
            for _ in range(24):
                try:
                    raw = self.bridge.eval_js(build_auto_login_js(target_u, target_p), frame_id=None, timeout=5.0)
                    parsed = parse_js_json(raw)
                    val = parsed if isinstance(parsed, str) else str(raw or "")
                    if "LOGIN_SUBMITTED" in val:
                        submitted = True
                        event_bus.emit_log(f"[账号切换] 已自动填写账号 {target_u} 并提交登录...")
                        break
                except Exception:
                    pass
                time.sleep(0.5)

            if not submitted:
                msg = f"等待登录页超时，未能自动提交账号 {target_u}，请手动检查登录页面。"
                event_bus.emit_log(f"[账号切换] {msg}", level="warning")
                self._emit_account_state(logged_in=False, switching=False, error=msg)
                return

            # 等待跳转离开登录页，或捕获登录失败提示
            login_ok = False
            err_msg = ""
            for _ in range(20):
                time.sleep(0.6)
                try:
                    raw = self.bridge.eval_js(build_detect_logged_in_account_js(), frame_id=None, timeout=5.0)
                    st = parse_js_json(raw)
                    if isinstance(st, dict) and st.get("ok"):
                        if st.get("loggedIn") and not st.get("isLoginPage"):
                            login_ok = True
                            break
                        if st.get("loginError"):
                            err_msg = str(st["loginError"])
                            break
                except Exception:
                    pass

            if login_ok:
                with self._lock:
                    self._active_username = target_u
                set_last_login_account(target_u, target_p)
                event_bus.emit_log(f"[账号切换] 已成功登录账号: {target_u}")
                self._emit_account_state(
                    logged_in=True,
                    switching=False,
                    notice=f"已成功切换并登录账号 {target_u}",
                )
            else:
                with self._lock:
                    self._active_username = ""
                fail_text = err_msg or "登录未完成（可能需要验证码或账号密码有误，请查看左侧页面）"
                event_bus.emit_log(f"[账号切换] {fail_text}", level="warning")
                self._emit_account_state(logged_in=False, switching=False, error=fail_text)
        except Exception as e:
            err = f"账号切换异常: {e}"
            event_bus.emit_log(f"[账号切换] {err}", level="error")
            self._emit_account_state(logged_in=False, switching=False, error=err)
        finally:
            with self._lock:
                self._switching_account = False

    # ==================== 启动入口：考试/作业单页或全卷批处理作答 & 章节全自动 ====================

    def start_solve(
        self,
        auto_submit: bool = False,
        auto_submit_delay_minutes: float | None = None,
    ) -> tuple[bool, str]:
        if not self.bridge.is_available():
            return False, "当前未挂载系统 WebView，请在桌面客户端或移动端 WebView 宿主中运行。"
        delay_val: float | None = None
        if auto_submit_delay_minutes is not None:
            try:
                delay_val = max(0.0, float(auto_submit_delay_minutes))
            except (TypeError, ValueError):
                return False, "定时交卷分钟数格式不正确"
        with self._lock:
            if self._running:
                return False, "当前已有任务在运行，请等待完成或先点击停止。"
            self._running = True
            self._stop_requested = False
            self._paused = False
            self._pause_event.set()

        t = threading.Thread(
            target=self._run_single_solve_entry,
            args=(bool(auto_submit), delay_val),
            daemon=True,
        )
        t.start()
        return True, "已启动题目识别与作答流程"

    def start_exam_timed_submit(self, delay_minutes: float) -> tuple[bool, str]:
        """Start standalone exam timed auto-submit countdown with 30s retry-until-success loop."""
        if not self.bridge.is_available():
            return False, "当前未挂载系统 WebView，请在桌面客户端或移动端 WebView 宿主中运行。"
        try:
            delay_val = max(0.0, float(delay_minutes))
        except (TypeError, ValueError):
            return False, "请输入有效的定时交卷分钟数"
        with self._lock:
            if self._running:
                return False, "当前已有任务在运行，请等待完成或先点击停止。"
            self._running = True
            self._stop_requested = False
            self._paused = False
            self._pause_event.set()

        t = threading.Thread(
            target=self._run_standalone_exam_timed_submit,
            args=(delay_val,),
            daemon=True,
        )
        t.start()
        return True, f"已启动定时自动交卷（{delay_val:g} 分钟后交卷）"

    def start_chapter_auto(self, auto_submit_quiz: bool = True) -> tuple[bool, str]:
        if not self.bridge.is_available():
            return False, "当前未挂载系统 WebView，请在桌面客户端或移动端 WebView 宿主中运行。"
        with self._lock:
            if self._running:
                return False, "当前已有任务在运行，请等待完成或先点击停止。"
            self._running = True
            self._stop_requested = False
            self._paused = False
            self._pause_event.set()

        t = threading.Thread(
            target=self._run_chapter_auto_pipeline,
            args=(bool(auto_submit_quiz),),
            daemon=True,
        )
        t.start()
        return True, "已启动章节全自动任务点巡航"

    def pause_solve(self) -> tuple[bool, str]:
        with self._lock:
            if not self._running or self._stop_requested:
                return False, "当前没有运行中的任务"
            if self._paused:
                return True, "任务已处于暂停状态"
            self._paused = True
            self._pause_event.clear()
            self._task_state["paused"] = True
            payload = dict(self._task_state)
        event_bus.publish("solve_state", payload)
        event_bus.emit_log("任务已暂停，可自由操作页面，点击「继续」恢复执行。", level="warning")
        return True, "已暂停任务"

    def resume_solve(self) -> tuple[bool, str]:
        with self._lock:
            if not self._running or self._stop_requested:
                return False, "当前没有运行中的任务"
            if not self._paused:
                return True, "任务正在运行中"
            self._paused = False
            self._pause_event.set()
            self._task_state["paused"] = False
            payload = dict(self._task_state)
        event_bus.publish("solve_state", payload)
        event_bus.emit_log("已继续执行任务...")
        return True, "已继续任务"

    def toggle_pause_solve(self) -> tuple[bool, str]:
        with self._lock:
            is_paused = self._paused
        return self.resume_solve() if is_paused else self.pause_solve()

    def stop_solve(self) -> None:
        with self._lock:
            was_running = self._running
            self._stop_requested = True
            self._paused = False
            self._pause_event.set()
        if was_running:
            event_bus.emit_log("已请求停止当前任务...", level="warning")

    # ==================== 核心单页识别 / 全卷先浏览再统一回填（自动收起答题卡） ====================

    def _extract_current_page_questions(
        self, card_index: int | None = None
    ) -> tuple[FrameInfo | None, list[dict[str, Any]], list[str], str]:
        """Extract visible question(s) on the current page across all frames."""
        frames = self.bridge.list_frames()
        extract_js = build_extract_questions_js(card_index=card_index)
        diags: list[str] = []
        for idx, fr in enumerate(frames):
            if self._stop_requested:
                return None, [], diags, ""
            label = "mainFrame" if fr.is_main else (fr.name or f"frame#{idx}")
            try:
                raw = self.bridge.eval_js(extract_js, frame_id=None if fr.is_main else fr.frame_id)
            except Exception as e:
                diags.append(f"{label} 执行失败: {e}")
                continue
            res = parse_js_json(raw)
            if isinstance(res, dict) and res.get("ok") and isinstance(res.get("items"), list) and res["items"]:
                return fr, res["items"], diags, str(res.get("selector") or "unknown")
            if isinstance(res, dict):
                if res.get("error"):
                    diags.append(f"{label} JS异常: {res['error']}")
                elif res.get("diag"):
                    d = res["diag"]
                    cf = f", childFrames={d.get('childFrames')}" if d.get("childFrames") else ""
                    diags.append(
                        f"{label} ({d.get('url', '')}) | "
                        f".questionLi={d.get('questionLi')}, .TiMu={d.get('TiMu')}, "
                        f".singleQuesId={d.get('singleQuesId')}, .padBom50={d.get('padBom50')}, "
                        f".answerBg={d.get('answerBg')}, .stem_answer={d.get('stem_answer')}, "
                        f"iframes={d.get('iframes')}{cf} | 样本: {d.get('sampleNode') or '无'}"
                    )
            else:
                diags.append(f"{label} 返回异常结果: {repr(raw)[:80]}")
        return None, [], diags, ""

    def _peek_questions_snapshot(self) -> tuple[int, str]:
        """Quickly probe visible question count and first-question text signature across frames."""
        try:
            frames = self.bridge.list_frames()
            js = build_extract_questions_js(card_index=None)
            for fr in frames:
                try:
                    raw = self.bridge.eval_js(js, frame_id=None if fr.is_main else fr.frame_id, timeout=5.0)
                    res = parse_js_json(raw)
                    if isinstance(res, dict) and res.get("ok") and res.get("items"):
                        items = res["items"]
                        sig = str(items[0].get("sig") or (items[0].get("text") or "").strip()[:140])
                        return len(items), sig
                except Exception:
                    continue
        except Exception:
            pass
        return 0, ""

    def _is_page_dom_ready(self, allow_interactive: bool = False) -> bool:
        """Return True when DOM is ready (complete, or interactive when allowed) and any mounted UEditor iframe has a body."""
        ready_cond = (
            "(document.readyState !== 'complete' && document.readyState !== 'interactive')"
            if allow_interactive
            else "(document.readyState !== 'complete')"
        )
        ready_js = f"""
        (function() {{
            try {{
                if ({ready_cond}) return 'loading';
                if (!document.body) return 'loading';
                const eduiWraps = document.querySelectorAll('.edui-editor, .edui-default');
                for (const w of eduiWraps) {{
                    const ifr = w.querySelector('iframe');
                    if (ifr && (!ifr.contentDocument || !ifr.contentDocument.body)) return 'ue_loading';
                }}
                return 'ready';
            }} catch (e) {{
                return 'ready';
            }}
        }})();
        """
        try:
            raw = self.bridge.eval_js(ready_js, frame_id=None, timeout=2.5)
            state = parse_js_json(raw) if raw else "ready"
            return str(state).strip().strip('"') == "ready"
        except Exception:
            return True

    def _wait_for_page_dom_ready(self, max_wait: float = 2.0) -> None:
        """Wait until document.readyState === 'complete' (or interactive after 1.2s) and any UEditor container has mounted its iframe."""
        t0 = time.monotonic()
        while (time.monotonic() - t0) < max_wait:
            allow_inter = (time.monotonic() - t0) >= 1.2
            if self._is_page_dom_ready(allow_interactive=allow_inter):
                self._sleep_cancelable(0.20)
                return
            if not self._sleep_cancelable(0.18):
                return

    def _wait_for_question_change(
        self,
        prev_sig: str,
        max_wait: float = 10.0,
        expected_sig: str = "",
        prev_url: str = "",
    ) -> str:
        """Wait until navigation completes AND question signature changes (or matches expected_sig).

        Mobile pages often keep ``readyState === 'interactive'`` for 5+ seconds waiting on slow
        images/trackers even though the next question DOM is already parsed; after 1.4s we allow
        ``interactive`` readyState as long as the question signature genuinely changed.
        """
        t0 = time.monotonic()
        while (time.monotonic() - t0) < max_wait:
            if not self._sleep_cancelable(0.22):
                return ""
            elapsed = time.monotonic() - t0
            allow_inter = elapsed >= 1.4
            if not self._is_page_dom_ready(allow_interactive=allow_inter):
                continue
            cur_url = self.bridge.get_url() if prev_url else ""
            cnt, new_sig = self._peek_questions_snapshot()
            if cnt <= 0 or not new_sig:
                continue
            settle = 0.35 if allow_inter else 0.22
            if expected_sig:
                if new_sig == expected_sig:
                    self._sleep_cancelable(settle)
                    return new_sig
                # If URL definitely moved to a new page and signature differs from previous, accept once settled
                if prev_url and cur_url and cur_url != prev_url and new_sig != prev_sig:
                    self._sleep_cancelable(settle)
                    return new_sig
            elif new_sig != prev_sig:
                self._sleep_cancelable(settle)
                return new_sig
        return ""

    def _wait_for_question_images_ready(
        self,
        q_idx: int,
        fid: str | None,
        card_index: int | None,
        max_wait: float = 1.8,
    ) -> None:
        """Poll until all content <img> elements inside the question finish loading (up to max_wait)."""
        check_js = build_check_question_images_js(q_idx, card_index=card_index)
        steps = max(1, int(max_wait / 0.14))
        for _ in range(steps):
            if self._stop_requested:
                return
            try:
                raw = self.bridge.eval_js(check_js, frame_id=fid, timeout=3.0)
                res = parse_js_json(raw)
                if isinstance(res, dict) and res.get("ready", True):
                    return
            except Exception:
                return
            if not self._sleep_cancelable(0.14):
                return

    def _capture_items_on_page(
        self,
        target_frame: FrameInfo,
        items: list[dict[str, Any]],
        card_index: int | None = None,
        on_progress: Callable[[int, int], None] | None = None,
        return_on_pause: bool = False,
    ) -> int:
        """Capture complete HD screenshots for items with hasImg=True on the current page.

        Handles narrow mobile viewports AND nested chapter quiz iframes seamlessly:
        1. Fits wide formulas/tables/images temporarily inside viewport width (restored in finally).
        2. Waits for lazy/network images inside the question to finish loading before capture.
        3. Automatically captures multiple vertical slices and stitches them when a tall question
           exceeds a single screen height (no clipped stems or cut-off bottom options).
        """
        off_x, off_y = 0.0, 0.0
        if not target_frame.is_main:
            try:
                off_raw = self.bridge.eval_js(
                    build_frame_offset_js(target_frame.url, target_frame.name), frame_id=None
                )
                off_obj = parse_js_json(off_raw)
                if isinstance(off_obj, dict):
                    off_x = float(off_obj.get("x", 0.0))
                    off_y = float(off_obj.get("y", 0.0))
            except Exception:
                pass

        fid = None if target_frame.is_main else target_frame.frame_id
        captured_count = 0
        max_slices_per_question = 5
        total_img_items = sum(1 for it in items if it.get("hasImg"))
        img_step = 0
        prev_png_digest = ""
        q_idx = 0

        def _is_blank_or_tiny_png(png_data: bytes) -> bool:
            if not png_data or len(png_data) < 900:
                return True
            if not png_data.startswith(b"\x89PNG\r\n\x1a\n"):
                return False
            try:
                pos = 8
                idat_parts: list[bytes] = []
                n_bytes = len(png_data)
                while pos + 8 <= n_bytes:
                    chunk_len, chunk_type = struct.unpack(">I4s", png_data[pos : pos + 8])
                    pos += 8
                    if pos + chunk_len + 4 > n_bytes:
                        break
                    if chunk_type == b"IDAT":
                        idat_parts.append(png_data[pos : pos + chunk_len])
                    elif chunk_type == b"IEND":
                        break
                    pos += chunk_len + 4
                if not idat_parts:
                    return True
                raw_pixels = zlib.decompress(b"".join(idat_parts))
                if not raw_pixels:
                    return True
                step = max(1, len(raw_pixels) // 480)
                sample = raw_pixels[::step]
                # A solid white/gray/black unrendered frame has <= 3 unique byte values
                return len(set(sample)) <= 3
            except Exception:
                return False

        while q_idx < len(items):
            if self._stop_requested:
                return captured_count
            if self._paused:
                if return_on_pause:
                    return captured_count
                ok_p, _ = self._wait_if_paused()
                if not ok_p:
                    return captured_count
            item = items[q_idx]
            if not item.get("hasImg"):
                q_idx += 1
                continue
            cur_img_num = img_step + 1
            if on_progress and total_img_items > 0:
                try:
                    on_progress(cur_img_num, total_img_items)
                except Exception:
                    pass

            prepared = False
            paused_here = False
            captured_this = False
            try:
                # 1. Trigger lazy images & temporarily fit wide formulas/tables into viewport width
                try:
                    prep_raw = self.bridge.eval_js(
                        build_prepare_question_visual_js(q_idx, card_index=card_index),
                        frame_id=fid,
                        timeout=4.0,
                    )
                    prep_obj = parse_js_json(prep_raw)
                    prepared = bool(isinstance(prep_obj, dict) and prep_obj.get("ok"))
                    if isinstance(prep_obj, dict) and int(prep_obj.get("imgPending") or 0) > 0:
                        self._wait_for_question_images_ready(q_idx, fid, card_index, max_wait=1.8)
                except Exception:
                    pass

                # 2. Multi-segment vertical capture with validity self-check & retry on blank/duplicate/clipped frames
                final_png: bytes | None = None
                final_slices_count = 0
                capture_invalid_reason = ""
                for capture_attempt in range(3):
                    slices: list[bytes] = []
                    slice_offset_y = 0.0
                    first_slice_top_clipped = False
                    for slice_idx in range(max_slices_per_question):
                        if self._stop_requested:
                            return captured_count
                        if self._paused:
                            paused_here = True
                            break
                        raw_rect = self.bridge.eval_js(
                            build_scroll_question_js(q_idx, card_index=card_index, slice_offset_y=slice_offset_y),
                            frame_id=fid,
                            timeout=6.0,
                        )
                        rect = parse_js_json(raw_rect)
                        if not (isinstance(rect, dict) and all(k in rect for k in ("x", "y", "width", "height"))):
                            break

                        rw = float(rect["width"])
                        rh = float(rect["height"])
                        if rw < 16.0 or rh < 16.0:
                            break

                        if slice_idx == 0:
                            cov_start = float(rect.get("coveredStart") or 0.0)
                            el_h = float(rect.get("elemHeight") or rh)
                            if cov_start > 18.0 and el_h > 40.0:
                                first_slice_top_clipped = True
                            self._wait_for_question_images_ready(q_idx, fid, card_index, max_wait=1.2)
                            time.sleep(0.32 if capture_attempt == 0 else 0.48)
                        else:
                            time.sleep(0.22)

                        if self._paused:
                            paused_here = True
                            break

                        png_part = self.bridge.capture_rect_png(
                            x=max(0.0, float(rect["x"]) + off_x),
                            y=max(0.0, float(rect["y"]) + off_y),
                            width=max(1.0, rw),
                            height=max(1.0, rh),
                            vw=float(rect.get("vw") or 0.0),
                            vh=float(rect.get("vh") or 0.0),
                        )
                        if png_part:
                            slices.append(png_part)

                        need_more = bool(rect.get("needMore"))
                        covered_end = float(rect.get("coveredEnd") or 0.0)
                        if not need_more or covered_end <= slice_offset_y + 14.0:
                            break
                        slice_offset_y = covered_end

                    if paused_here or self._paused:
                        break

                    png_bytes = (
                        self.bridge.stitch_pngs_vertically(slices)
                        if len(slices) > 1
                        else (slices[0] if slices else None)
                    )
                    final_png = png_bytes
                    final_slices_count = len(slices)

                    bad_reason = ""
                    if not png_bytes or _is_blank_or_tiny_png(png_bytes):
                        bad_reason = "空白/未渲染帧"
                    else:
                        cur_digest = hashlib.sha256(png_bytes).hexdigest()
                        if prev_png_digest and cur_digest == prev_png_digest:
                            bad_reason = "与上一题画面完全重复（疑似未滚到位或后台未重绘）"
                        elif first_slice_top_clipped:
                            bad_reason = "题干顶部被裁剪"

                    capture_invalid_reason = bad_reason
                    if not bad_reason or capture_attempt >= 2:
                        break
                    event_bus.emit_log(
                        f"  [截图校验] 第 {item['id']} 题截图疑似{bad_reason}，重新滚动重截 ({capture_attempt + 1}/2)...",
                        level="warning",
                    )
                    if not self._sleep_cancelable(0.45):
                        return captured_count

                if not paused_here and not self._paused and final_png:
                    img_path = IMG_DIR / f"q_{item['id']}.png"
                    img_path.write_bytes(final_png)
                    item["image"] = str(img_path)
                    item["image_b64"] = base64.b64encode(final_png).decode("ascii")
                    if capture_invalid_reason:
                        item["capture_invalid"] = True
                        item["capture_invalid_reason"] = capture_invalid_reason
                    else:
                        item.pop("capture_invalid", None)
                        item.pop("capture_invalid_reason", None)
                        prev_png_digest = hashlib.sha256(final_png).hexdigest()
                    captured_this = True
                    if final_slices_count > 1:
                        event_bus.emit_log(f"  [长图拼接] 第 {item['id']} 题超出一屏，已自动拼接 {final_slices_count} 段完整截图")
            except Exception as e:
                event_bus.emit_log(f"  [提示] 第 {item['id']} 题截图跳过: {e}", level="warning")
            finally:
                try:
                    self.bridge.eval_js(
                        build_restore_question_visual_js(q_idx, card_index=card_index),
                        frame_id=fid,
                        timeout=3.0,
                    )
                except Exception:
                    pass

            if paused_here or self._paused:
                if return_on_pause:
                    return captured_count
                ok_p, _ = self._wait_if_paused()
                if not ok_p:
                    return captured_count
                # 恢复后重新扫描/截取刚才暂停时的当前题，避免漏题或截图错位
                continue

            if captured_this:
                captured_count += 1
            img_step += 1
            q_idx += 1
        return captured_count

    def _submit_exam_or_quiz(self, mode_code: str, fid: str | None, card_index: int | None) -> tuple[bool, str]:
        """Click submit button + confirmation modal; stop cleanly if CAPTCHA appears."""
        sub_js = build_chapter_quiz_submit_js(card_index=card_index) if mode_code == "chapter" else build_exam_submit_js()
        raw_sub = self.bridge.eval_js(sub_js, frame_id=fid if mode_code == "chapter" else None)
        sub_res = parse_js_json(raw_sub)
        if not (isinstance(sub_res, dict) and sub_res.get("ok")):
            msg = sub_res.get("message") if isinstance(sub_res, dict) else str(raw_sub)
            return False, str(msg or "未找到提交按钮")

        event_bus.emit_log(f"  [提交] {sub_res.get('message', '已点击提交')}")
        confirm_msg = ""
        for _attempt in range(2):
            if not self._sleep_cancelable(0.6):
                return False, "已取消提交"
            raw_cfm = self.bridge.eval_js(
                build_chapter_quiz_confirm_js(card_index=card_index),
                frame_id=fid if mode_code == "chapter" else None,
            )
            cfm_res = parse_js_json(raw_cfm)
            if isinstance(cfm_res, dict) and cfm_res.get("need_captcha"):
                event_bus.emit_log(
                    f"[需要人工] {cfm_res.get('message', '页面弹出验证码，请人工完成验证并提交')}",
                    level="warning",
                )
                self._stop_requested = True
                return False, "需要人工验证码"
            if isinstance(cfm_res, dict) and cfm_res.get("confirmed"):
                confirm_msg = cfm_res.get("message", "已确认提交")
                event_bus.emit_log(f"  [确认] {confirm_msg}")
                break
        if not confirm_msg:
            event_bus.emit_log("  [确认] 未出现二次弹窗或已直接提交")
        return True, confirm_msg or "已提交"

    def _verify_exam_submitted(self, url_before: str) -> tuple[bool, str, bool]:
        """Verify whether Chaoxing exam submission actually succeeded.
        Returns (submitted_ok, message_or_reason, need_captcha).
        """
        cur_url = (self.bridge.get_url() or "").strip()
        try:
            raw = self.bridge.eval_js(build_exam_submit_verify_js(), frame_id=None, timeout=8.0)
            res = parse_js_json(raw)
        except Exception as e:
            # 页面因交卷跳转重载导致 eval_js 瞬断时，结合 URL 变化进一步判断
            if cur_url and url_before and cur_url != url_before and any(
                k in cur_url.lower() for k in ("look", "view", "result", "report", "finish", "score", "mycourse")
            ):
                return True, "页面已跳转至结果页，交卷成功", False
            return False, f"页面状态校验异常: {e}", False

        if isinstance(res, dict):
            if res.get("need_captcha"):
                return False, str(res.get("reason") or "提交触发了图形验证码，请人工完成验证"), True
            if res.get("submitted"):
                return True, str(res.get("message") or "已确认交卷成功"), False
            return False, str(res.get("reason") or "未确认交卷成功"), False
        return False, "无法解析交卷校验结果", False

    def _check_exam_completion(self) -> tuple[bool, int, int]:
        """Check answer sheet completion status; returns (all_done_or_unknown, answered, total)."""
        try:
            raw = self.bridge.eval_js(build_exam_completion_check_js(), frame_id=None, timeout=5.0)
            res = parse_js_json(raw)
            if isinstance(res, dict) and res.get("known"):
                total = int(res.get("total") or 0)
                answered = int(res.get("answered") or 0)
                unanswered = int(res.get("unanswered") or 0)
                if total > 0 and unanswered > 0:
                    return False, answered, total
        except Exception:
            pass
        return True, 0, 0

    def _wait_and_submit_exam_with_retry(
        self,
        mode_code: str,
        mode_label: str,
        target_submit_ts: float,
        task_started_at: float,
        fid: str | None = None,
        card_index: int | None = None,
        retry_interval_sec: float = 30.0,
        settle_wait_sec: float = 2.5,
        require_sheet_complete: bool = False,
    ) -> tuple[bool, str]:
        """Wait until target_submit_ts AND exam completion, then submit; on failure retry every 30s until success."""
        target_clock = time.strftime("%H:%M:%S", time.localtime(target_submit_ts))
        rem_init = target_submit_ts - time.time()
        if rem_init > 1.0:
            event_bus.emit_log(
                f"[{mode_label}] 已进入定时自动交卷倒计时：将在 {target_clock} 自动交卷（剩余 {_fmt_mmss(rem_init)}）"
            )
            last_sec_shown = -1
            while not self._stop_requested:
                rem = target_submit_ts - time.time()
                if rem <= 0:
                    break
                sec_int = int(rem)
                if sec_int != last_sec_shown:
                    last_sec_shown = sec_int
                    self._emit_task_state(
                        True,
                        stage="waiting_submit",
                        stage_label=f"[{mode_label}] 定时自动交卷倒计时 {_fmt_mmss(rem)}（目标 {target_clock}）",
                        mode=mode_code,
                        started_at=task_started_at,
                    )
                if not self._sleep_cancelable(min(0.5, rem)):
                    event_bus.emit_log(f"[{mode_label}] 已手动取消定时自动交卷。", level="warning")
                    return False, "已手动取消"
        else:
            event_bus.emit_log(f"[{mode_label}] 计时已到且卷子已完成，立即执行自动交卷...")

        # 独立定时交卷模式下：若计时已到但答题卡显示仍有未做题目，则暂不提交，待全部做完后再提交
        if require_sheet_complete:
            logged_wait_unfinished = False
            while not self._stop_requested:
                all_done, ans_cnt, tot_cnt = self._check_exam_completion()
                if all_done:
                    if logged_wait_unfinished:
                        event_bus.emit_log(f"[{mode_label}] 检测到整张试卷已全部作答完成，开始执行自动交卷...")
                    break
                unanswered = max(1, tot_cnt - ans_cnt)
                if not logged_wait_unfinished:
                    logged_wait_unfinished = True
                    event_bus.emit_log(
                        f"[{mode_label}] 计时已结束，但当前仍有 {unanswered} 题未完成（已答 {ans_cnt}/{tot_cnt}），暂不交卷，待全部做完后自动提交...",
                        level="warning",
                    )
                self._emit_task_state(
                    True,
                    stage="waiting_complete",
                    stage_label=f"[{mode_label}] 计时已到 · 尚有 {unanswered} 题未做完（{ans_cnt}/{tot_cnt}），完成后自动交卷...",
                    mode=mode_code,
                    started_at=task_started_at,
                )
                if not self._sleep_cancelable(2.5):
                    event_bus.emit_log(f"[{mode_label}] 已手动取消定时自动交卷。", level="warning")
                    return False, "已手动取消"

        attempt = 0
        first_fail_ts = 0.0
        retry_interval = max(1.0, float(retry_interval_sec))

        while not self._stop_requested:
            attempt += 1
            self._emit_task_state(
                True,
                stage="submitting",
                stage_label=f"[{mode_label}] 正在执行第 {attempt} 次自动交卷...",
                mode=mode_code,
                started_at=task_started_at,
            )
            url_before = (self.bridge.get_url() or "").strip()
            fail_reason = ""
            try:
                ok_click, click_msg = self._submit_exam_or_quiz(mode_code, fid=fid, card_index=card_index)
                if self._stop_requested:
                    return False, click_msg or "已停止"
                if ok_click:
                    if not self._sleep_cancelable(settle_wait_sec):
                        return False, "已手动取消"
                    verified, verify_msg, need_cap = self._verify_exam_submitted(url_before)
                    if need_cap:
                        event_bus.emit_log(f"[需要人工] {verify_msg}", level="warning")
                        self._stop_requested = True
                        return False, verify_msg
                    if verified:
                        event_bus.emit_log(
                            f"=== [{mode_label}] 定时自动交卷成功（第 {attempt} 次尝试，{verify_msg}）！==="
                        )
                        event_bus.publish(
                            "solve_outcome",
                            {
                                "status": "submitted",
                                "mode": mode_code,
                                "mode_label": mode_label,
                                "message": verify_msg or "定时自动交卷成功",
                            },
                        )
                        return True, verify_msg
                    fail_reason = verify_msg or "交卷未生效"
                else:
                    fail_reason = click_msg or "未命中交卷按钮"
            except Exception as e:
                fail_reason = str(e)

            if self._stop_requested:
                return False, "已手动取消"

            # 从第一次交卷失败开始，每半分钟（30 秒）自动重试一次，直至交卷成功
            now = time.time()
            if first_fail_ts == 0.0:
                first_fail_ts = now
            k = int((now - first_fail_ts) // retry_interval) + 1
            next_try_ts = first_fail_ts + k * retry_interval
            if next_try_ts - now < 5.0:
                next_try_ts = now + retry_interval
            next_clock = time.strftime("%H:%M:%S", time.localtime(next_try_ts))
            event_bus.emit_log(
                f"[定时交卷] 第 {attempt} 次交卷失败（{fail_reason}），将于 {next_clock}（约 {int(round(next_try_ts - now))} 秒后）再次尝试交卷，每半分钟重试一次直至成功...",
                level="warning",
            )

            last_retry_sec = -1
            while not self._stop_requested:
                rem_retry = next_try_ts - time.time()
                if rem_retry <= 0:
                    break
                sec_int = int(rem_retry)
                if sec_int != last_retry_sec:
                    last_retry_sec = sec_int
                    self._emit_task_state(
                        True,
                        stage="retry_submit",
                        stage_label=f"[{mode_label}] 第 {attempt} 次交卷失败 · {max(1, sec_int)}s 后重试交卷...",
                        mode=mode_code,
                        started_at=task_started_at,
                    )
                if not self._sleep_cancelable(min(0.5, rem_retry)):
                    event_bus.emit_log(f"[{mode_label}] 已手动停止定时交卷重试。", level="warning")
                    return False, "已手动取消"

        return False, "已手动取消"

    def _run_standalone_exam_timed_submit(self, delay_minutes: float) -> None:
        start_wall = time.time()
        try:
            mode_info = self.detect_page_mode()
            mode = mode_info.get("mode", "exam")
            mode_label = mode_info.get("label", "考试模式")
            target_ts = start_wall + max(0.0, delay_minutes) * 60.0
            self._wait_and_submit_exam_with_retry(
                mode_code="exam" if mode != "chapter" else mode,
                mode_label=mode_label,
                target_submit_ts=target_ts,
                task_started_at=start_wall,
                require_sheet_complete=True,
            )
        except Exception as e:
            event_bus.emit_log(f"[定时交卷异常] {e}", level="error")
        finally:
            self._emit_task_state(False, stage="", stage_label="", kind="", started_at=0.0)

    def _run_exam_batch_scan_and_fill(
        self,
        mode: str,
        mode_label: str,
        auto_submit: bool,
        start_wall: float,
        auto_submit_delay_minutes: float | None = None,
    ) -> None:
        """Single-question exam/homework fast batch mode:
        1. Auto-collapse right answer sheet
        2. Jump to Q1 -> rapidly browse & collect ALL questions (+ HD formula screenshots)
        3. Call AI ONCE for the entire paper
        4. Unified fill back across all questions -> optional auto-submit
        """
        cfg = load_config()
        scan_t0 = time.time()
        self._emit_task_state(
            True,
            stage="scanning",
            stage_label=f"[{mode_label}] 正在准备采集全卷题目...",
            kind="solve",
            mode=mode,
            started_at=start_wall,
        )
        # 1. 若当前不在第 1 题（存在“上一题”按钮），先通过答题卡直接跳回第 1 题以采集全卷所有题目
        try:
            raw_prev = self.bridge.eval_js(build_prev_question_js(click=False), frame_id=None, timeout=4.0)
            hp = parse_js_json(raw_prev)
            if isinstance(hp, dict) and hp.get("found"):
                event_bus.emit_log(f"[{mode_label}] 当前不在第 1 题，正在通过答题卡直接跳回第 1 题以浏览全卷...")
                jumped = self._jump_via_answer_sheet(0, "", mode_label)
                if not jumped:
                    # 兜底：连续点击上一题回到第 1 题
                    for _ in range(100):
                        if self._stop_requested:
                            return
                        ok_p, _ = self._wait_if_paused()
                        if not ok_p:
                            return
                        _, cur_s = self._peek_questions_snapshot()
                        rp = parse_js_json(self.bridge.eval_js(build_prev_question_js(click=True), frame_id=None, timeout=5.0))
                        if not (isinstance(rp, dict) and rp.get("clicked")):
                            break
                        if not self._wait_for_question_change(cur_s, max_wait=3.0):
                            break
        except Exception:
            pass

        self._collapse_answer_sheet(log_once=True)

        if self._stop_requested:
            return

        # 2. 高速浏览整张试卷，逐页采集全部题目与公式高清截图
        if IMG_DIR.exists():
            shutil.rmtree(IMG_DIR, ignore_errors=True)
        IMG_DIR.mkdir(parents=True, exist_ok=True)

        event_bus.emit_log(f"[{mode_label}] 开始快速浏览全卷题目（自动收起答题卡，收集完毕后写入本地缓存并逐批调用 AI）...")
        all_items: list[dict[str, Any]] = []
        page_records: list[dict[str, Any]] = []
        total_captured = 0
        need_ss = provider_needs_screenshots(cfg)
        total_expected = 0
        try:
            tot_raw = self.bridge.eval_js(build_get_exam_total_count_js(), frame_id=None, timeout=3.0)
            tot_obj = parse_js_json(tot_raw)
            if isinstance(tot_obj, dict) and int(tot_obj.get("total") or 0) >= 2:
                total_expected = int(tot_obj["total"])
        except Exception:
            pass

        try:
            page_step = 0
            expected_step_sigs: dict[int, str] = {}
            while page_step < 200:
                if self._stop_requested:
                    event_bus.emit_log("已取消全卷浏览。")
                    return
                ok_p, was_paused = self._wait_if_paused()
                if not ok_p:
                    event_bus.emit_log("已取消全卷浏览。")
                    return
                if was_paused:
                    self._ensure_on_expected_question(
                        page_step,
                        expected_step_sigs.get(page_step, ""),
                        mode_label,
                    )
                if total_expected > 0 and (page_step + 1) > total_expected:
                    total_expected = page_step + 1
                scan_lbl = (
                    f"[{mode_label}] 正在浏览采集第 {page_step + 1}/{total_expected} 题..."
                    if total_expected > 0
                    else f"[{mode_label}] 正在浏览采集第 {page_step + 1} 题..."
                )
                self._emit_task_state(
                    True,
                    stage="scanning",
                    stage_label=scan_lbl,
                    kind="solve",
                    mode=mode,
                    started_at=start_wall,
                )
                # 每切换一题都确保右侧答题卡保持收起，避免切题重载后重新展开遮挡选项
                self._collapse_answer_sheet(log_once=False)

                target_frame, page_items, diags, _sel = self._extract_current_page_questions(card_index=None)
                if not target_frame or not page_items:
                    if page_step == 0:
                        event_bus.emit_log("[错误] 未在当前页面检测到任何题目，请确认已进入做题页面！", level="error")
                        for d in diags:
                            event_bus.emit_log(f"  [诊断] {d}")
                        return
                    break

                page_sig = str(page_items[0].get("sig") or (page_items[0].get("text") or "").strip()[:140])
                if page_sig and page_step not in expected_step_sigs:
                    expected_step_sigs[page_step] = page_sig
                # 若扫描当前题期间用户点了暂停：先等待恢复，校验仍在同一题后重新扫描该题，绝不漏题或错题
                if self._paused:
                    ok_p, _ = self._wait_if_paused()
                    if not ok_p:
                        event_bus.emit_log("已取消全卷浏览。")
                        return
                    self._ensure_on_expected_question(page_step, expected_step_sigs.get(page_step, page_sig), mode_label)
                    continue

                # 防止异常循环重复采集同一题
                if page_records and page_sig and page_sig == page_records[-1]["sig"]:
                    break

                for local_idx, it in enumerate(page_items):
                    global_id = str(len(all_items) + 1)
                    it["id"] = global_id
                    it["_local_idx"] = local_idx
                    it["_page_step"] = page_step

                cap_here = 0
                if need_ss and any(it.get("hasImg") for it in page_items):
                    cap_here = self._capture_items_on_page(
                        target_frame,
                        page_items,
                        card_index=None,
                        return_on_pause=True,
                    )
                    if self._paused:
                        ok_p, _ = self._wait_if_paused()
                        if not ok_p:
                            event_bus.emit_log("已取消全卷浏览。")
                            return
                        self._ensure_on_expected_question(page_step, expected_step_sigs.get(page_step, page_sig), mode_label)
                        continue
                    total_captured += cap_here

                all_items.extend(page_items)
                page_records.append({"step": page_step, "sig": page_sig, "items": page_items})
                q_types = "/".join(it.get("type", "题目") for it in page_items)
                event_bus.emit_log(
                    f"  [浏览] 第 {page_step + 1} 题（{q_types}，{'已截图' if cap_here > 0 else '纯文本'}）"
                )

                # 翻页前再次检查是否暂停：暂停恢复后确认仍在当前题再翻到下一题
                if self._paused:
                    ok_p, _ = self._wait_if_paused()
                    if not ok_p:
                        event_bus.emit_log("已取消全卷浏览。")
                        return
                    self._ensure_on_expected_question(page_step, page_sig, mode_label)

                # 翻到下一题继续采集
                url_before_next = self.bridge.get_url()
                try:
                    raw_nxt = self.bridge.eval_js(build_next_question_js(click=True), frame_id=None, timeout=5.0)
                    nxt = parse_js_json(raw_nxt)
                except Exception as e:
                    event_bus.emit_log(f"[{mode_label}] 浏览翻页异常: {e}", level="warning")
                    break
                if not (isinstance(nxt, dict) and nxt.get("clicked")):
                    break
                new_sig = self._wait_for_question_change(page_sig, max_wait=12.0, prev_url=url_before_next)
                if not new_sig and not self._stop_requested:
                    # 若已发生 URL 跳转但页面仍在慢加载，再给一次宽限等待；否则重试点击一次“下一题”
                    if self.bridge.get_url() != url_before_next:
                        event_bus.emit_log(
                            f"[{mode_label}] 第 {page_step + 2} 题页面加载较慢，继续等待加载完成...",
                            level="warning",
                        )
                        new_sig = self._wait_for_question_change(page_sig, max_wait=8.0, prev_url=url_before_next)
                    else:
                        event_bus.emit_log(
                            f"[{mode_label}] 第 {page_step + 1} 题翻页超时，重试点击「下一题」...",
                            level="warning",
                        )
                        try:
                            raw_retry = self.bridge.eval_js(build_next_question_js(click=True), frame_id=None, timeout=5.0)
                            nxt_retry = parse_js_json(raw_retry)
                            if isinstance(nxt_retry, dict) and nxt_retry.get("clicked"):
                                new_sig = self._wait_for_question_change(page_sig, max_wait=10.0, prev_url=url_before_next)
                        except Exception:
                            pass
                if not new_sig:
                    if not self._stop_requested:
                        event_bus.emit_log(
                            f"[警告] 第 {page_step + 1} 题点击「下一题」后页面未完成切换（当前已采集 {len(all_items)} 题），"
                            "已中止本次作答以避免漏题，请检查网络后重试！",
                            level="warning",
                        )
                    return
                expected_step_sigs[page_step + 1] = new_sig
                page_step += 1
        finally:
            # 题目识别与截图全部完成（或中途停止），立即恢复被临时隐藏的左右浮层与答题卡
            self._restore_answer_sheet()

        scan_sec = time.time() - scan_t0

        if not all_items or self._stop_requested:
            return

        if any(it.get("hasFontSecret") for it in all_items) and not need_ss:
            event_bus.emit_log("[警告] 检测到字体混淆且未开启识图，已中止作答。", level="warning")
            return

        event_bus.emit_log(
            f"[{mode_label}] 全卷浏览完成：共采集 {len(all_items)} 道题（截图 {total_captured}/{len(all_items)} 张，耗时 {_fmt_sec(scan_sec)}），已准备写入本地缓存并按顺序逐批推理..."
        )

        # 3. 全题写入本地缓存 + 后台逐批串行调用 AI，主线程边推边填（第 1 批返回即开始回填，后台同时推理下一批）
        provider = cfg.get("ai_provider", "DeepSeek API")
        self._emit_task_state(
            True,
            stage="thinking",
            stage_label=f"[{mode_label}] AI ({provider}) 正在逐批思考全部 {len(all_items)} 道题...",
            mode=mode,
            started_at=start_wall,
        )

        batch_queue: queue.Queue[Any] = queue.Queue()
        pipe_state: dict[str, Any] = {
            "answers": {},
            "err": None,
            "think_sec": 0.0,
            "done_batches": 0,
            "total_batches": 1,
            "filling_started": False,
        }
        pipe_lock = threading.Lock()

        def _on_batch_progress(done_b: int, total_b: int, done_q: int, total_q: int) -> None:
            with pipe_lock:
                pipe_state["done_batches"] = done_b
                pipe_state["total_batches"] = total_b
                already_filling = pipe_state["filling_started"]
            if self._stop_requested or self._paused:
                return
            if not already_filling:
                lbl = (
                    f"[{mode_label}] AI ({provider}) 逐批推理：已完成 {done_b}/{total_b} 批（{done_q}/{total_q} 题），正在计算下一批..."
                    if total_b > 1 and done_b < total_b
                    else f"[{mode_label}] AI ({provider}) 逐批推理完成（{done_q}/{total_q} 题）"
                )
                self._emit_task_state(True, stage="thinking", stage_label=lbl, mode=mode, started_at=start_wall)

        def _on_batch_ready(b_idx: int, total_b: int, _b_items: list[dict[str, Any]], b_answers: dict[str, Any]) -> None:
            with pipe_lock:
                pipe_state["total_batches"] = total_b
            batch_queue.put((b_idx, total_b, b_answers))

        def _ai_worker() -> None:
            t0 = time.time()
            try:
                res = run_ai_inference(
                    all_items,
                    cfg,
                    on_log=lambda msg, level="info": None if self._paused else event_bus.emit_log(msg, level=level),
                    on_progress=_on_batch_progress,
                    should_stop=lambda: self._stop_requested,
                    on_batch_ready=_on_batch_ready,
                    cache_meta={"mode": mode, "url": self.bridge.get_url()},
                )
                pipe_state["answers"] = res if isinstance(res, dict) else {}
            except BaseException as exc:
                pipe_state["err"] = exc
            finally:
                pipe_state["think_sec"] = time.time() - t0
                batch_queue.put(None)

        ai_thread = threading.Thread(target=_ai_worker, daemon=True)
        ai_thread.start()

        answers: dict[str, Any] = {}
        ai_done = False

        def _drain_batch_queue() -> None:
            nonlocal ai_done
            while not ai_done:
                try:
                    pkt = batch_queue.get_nowait()
                except queue.Empty:
                    break
                if pkt is None:
                    ai_done = True
                    break
                _bi, _tb, b_ans = pkt
                if isinstance(b_ans, dict):
                    for k, v in b_ans.items():
                        answers[str(k)] = v

        def _wait_for_first_batch_or_done() -> bool:
            nonlocal ai_done
            while True:
                if self._stop_requested:
                    return False
                _drain_batch_queue()
                if answers or ai_done or not ai_thread.is_alive():
                    return True
                try:
                    pkt = batch_queue.get(timeout=0.2)
                    if pkt is None:
                        ai_done = True
                    else:
                        _bi, _tb, b_ans = pkt
                        if isinstance(b_ans, dict):
                            for k, v in b_ans.items():
                                answers[str(k)] = v
                except queue.Empty:
                    pass

        def _wait_for_gid_answer(gid_key: str, filled_so_far: int) -> bool:
            """Wait until `gid_key` arrives in `answers` (or AI finishes). Returns False if stopped."""
            nonlocal ai_done
            waiting_shown = False
            while True:
                if self._stop_requested:
                    return False
                _drain_batch_queue()
                if gid_key in answers or ai_done or not ai_thread.is_alive():
                    return True
                if not waiting_shown and not self._paused:
                    waiting_shown = True
                    with pipe_lock:
                        cur_db = pipe_state["done_batches"]
                        cur_tb = pipe_state["total_batches"]
                    self._emit_task_state(
                        True,
                        stage="thinking",
                        stage_label=(
                            f"[{mode_label}] 已填 {filled_so_far}/{len(all_items)} 题，"
                            f"正在等待第 {gid_key} 题 AI 推理（已完成 {cur_db}/{cur_tb} 批）..."
                        ),
                        mode=mode,
                        started_at=start_wall,
                    )
                try:
                    pkt = batch_queue.get(timeout=0.2)
                    if pkt is None:
                        ai_done = True
                    else:
                        _bi, _tb, b_ans = pkt
                        if isinstance(b_ans, dict):
                            for k, v in b_ans.items():
                                answers[str(k)] = v
                except queue.Empty:
                    pass

        if not _wait_for_first_batch_or_done():
            event_bus.emit_log("已停止剩余题目推理与回填。", level="warning")
            ai_thread.join(timeout=2.0)
            return

        if not answers and ai_done:
            ai_thread.join(timeout=2.0)
            if pipe_state["err"] is not None:
                raise pipe_state["err"]
            if isinstance(pipe_state["answers"], dict) and pipe_state["answers"]:
                for k, v in pipe_state["answers"].items():
                    answers[str(k)] = v
        if not answers:
            event_bus.emit_log("[警告] 未收到可回填的答案数据。", level="warning")
            return
        if self._stop_requested:
            event_bus.emit_log("已停止回填。")
            ai_thread.join(timeout=2.0)
            return
        # 思考阶段若被暂停：后台继续静默收答案并缓存，此时停住等待用户点击「继续」再开始回填
        ok_p, _ = self._wait_if_paused()
        if not ok_p:
            event_bus.emit_log("已停止回填。")
            ai_thread.join(timeout=2.0)
            return

        # 4. 边推边填阶段：第 1 批到达即开始回填（优先「整卷预览」，无整卷预览时自动从第 1 题顺序边推边填）
        with pipe_lock:
            pipe_state["filling_started"] = True
            cur_total_b = pipe_state["total_batches"]
        if cur_total_b > 1:
            event_bus.emit_log(
                f"[{mode_label}] 第 1/{cur_total_b} 批答案已到达，开始按顺序边思考边填入（后台同步继续推理后续批次）..."
            )
        fill_t0 = time.time()
        fill_sync_failed: list[str] = []
        filled_in_full_preview = False
        self._emit_task_state(
            True,
            stage="filling",
            stage_label=f"[{mode_label}] 正在准备回填答案...",
            mode=mode,
            started_at=start_wall,
        )

        try:
            raw_pre = self.bridge.eval_js(build_try_open_full_preview_js(), frame_id=None, timeout=6.0)
            pre = parse_js_json(raw_pre)
            if isinstance(pre, dict) and pre.get("clicked"):
                pre_lbl = pre.get("label") or "整卷预览"
                event_bus.emit_log(f"[{mode_label}] 已打开「{pre_lbl}」，正在等待整卷加载以边推边填（保持答题卡展开）...")
                full_frame: FrameInfo | None = None
                full_items: list[dict[str, Any]] = []
                for _ in range(10):
                    if not self._sleep_cancelable(0.6):
                        ai_thread.join(timeout=2.0)
                        return
                    fr_cand, it_cand, _d, _s = self._extract_current_page_questions(card_index=None)
                    if fr_cand and len(it_cand) >= max(2, len(all_items)):
                        full_frame, full_items = fr_cand, it_cand
                        break
                    if fr_cand and len(it_cand) > 1:
                        full_frame, full_items = fr_cand, it_cand

                if full_frame and len(full_items) > 1:
                    fid_full = None if full_frame.is_main else full_frame.frame_id
                    self._collapse_answer_sheet(log_once=False)
                    try:
                        event_bus.emit_log(f"已在「{pre_lbl}」中定位 {len(full_items)} 道题，开始顺序回填...")
                        idx_full = 0
                        while idx_full < len(all_items):
                            if self._stop_requested:
                                event_bus.emit_log("已停止剩余题目回填。", level="warning")
                                ai_thread.join(timeout=2.0)
                                return
                            ok_p, was_paused = self._wait_if_paused()
                            if not ok_p:
                                event_bus.emit_log("已停止剩余题目回填。", level="warning")
                                ai_thread.join(timeout=2.0)
                                return
                            if was_paused:
                                fr_chk, _it_chk, _d_chk, _s_chk = self._extract_current_page_questions(card_index=None)
                                if fr_chk:
                                    fid_full = None if fr_chk.is_main else fr_chk.frame_id
                            it = all_items[idx_full]
                            gid = str(it["id"])
                            if not _wait_for_gid_answer(gid, idx_full):
                                event_bus.emit_log("已停止剩余题目回填。", level="warning")
                                ai_thread.join(timeout=2.0)
                                return
                            self._emit_task_state(
                                True,
                                stage="filling",
                                stage_label=f"[{mode_label}] 边推边填：正在填第 {gid}/{len(all_items)} 题...",
                                mode=mode,
                                started_at=start_wall,
                            )
                            opts = answers.get(gid)
                            if opts is None:
                                event_bus.emit_log(f"  [跳过] 第 {gid} 题未在 AI 返回中找到答案", level="warning")
                                idx_full += 1
                                continue
                            opts_list = opts if isinstance(opts, list) else [str(opts)]
                            fill_js = build_fill_single_answer_js(gid, [str(o) for o in opts_list], card_index=None)
                            try:
                                raw_msg = self.bridge.eval_js(fill_js, frame_id=fid_full)
                                msg = parse_js_json(raw_msg)
                                msg_str = msg if isinstance(msg, str) else str(raw_msg or "")
                                if msg_str:
                                    if "[同步失败]" in msg_str or "未找到题目" in msg_str or "未匹配到选项" in msg_str:
                                        if gid not in fill_sync_failed:
                                            fill_sync_failed.append(gid)
                                        event_bus.emit_log(f"  [警告] {msg_str}", level="warning")
                                    else:
                                        if gid in fill_sync_failed:
                                            fill_sync_failed.remove(gid)
                                        event_bus.emit_log(f"  [完成] {msg_str}")
                            except Exception as e:
                                if gid not in fill_sync_failed:
                                    fill_sync_failed.append(gid)
                                event_bus.emit_log(f"  [异常] 第 {gid} 题回填失败: {e}", level="warning")
                            if self._paused:
                                ok_p, _ = self._wait_if_paused()
                                if not ok_p:
                                    event_bus.emit_log("已停止剩余题目回填。", level="warning")
                                    ai_thread.join(timeout=2.0)
                                    return
                                # 恢复后重新作答暂停时的当前题，防止中途被打断或页面变动
                                continue
                            if not self._sleep_cancelable(random.uniform(0.25, 0.55)):
                                ai_thread.join(timeout=2.0)
                                return
                            if self._paused:
                                continue
                            idx_full += 1
                        filled_in_full_preview = True
                    finally:
                        self._restore_answer_sheet()
        except Exception as e:
            event_bus.emit_log(f"[{mode_label}] 切换整卷预览跳过，将改为单题边推边填: {e}", level="warning")

        if not filled_in_full_preview:
            total_pages = len(page_records)
            forward_mode = True
            if total_pages > 1:
                _, cur_sig_before = self._peek_questions_snapshot()
                try:
                    raw_j0 = self.bridge.eval_js(build_jump_to_question_js(0), frame_id=None, timeout=5.0)
                    j0 = parse_js_json(raw_j0)
                    if isinstance(j0, dict) and j0.get("ok"):
                        self._wait_for_question_change(cur_sig_before, max_wait=3.5)
                        _, landed_sig = self._peek_questions_snapshot()
                        if landed_sig == page_records[0]["sig"]:
                            forward_mode = True
                        else:
                            rp_chk = parse_js_json(self.bridge.eval_js(build_prev_question_js(click=False), frame_id=None, timeout=4.0))
                            forward_mode = not (isinstance(rp_chk, dict) and rp_chk.get("found"))
                    else:
                        forward_mode = False
                except Exception:
                    forward_mode = False

            order_indices = list(range(total_pages)) if forward_mode else list(range(total_pages - 1, -1, -1))
            dir_text = "顺序 1→" + str(total_pages) if forward_mode else f"倒序 {total_pages}→1"
            event_bus.emit_log(f"未检测到整卷预览，开始逐页边推边填全部 {len(all_items)} 道题（{dir_text}，不关闭答题卡）...")

            fill_step = 0
            pos = 0
            while pos < len(order_indices):
                if self._stop_requested:
                    event_bus.emit_log("已停止剩余题目回填。", level="warning")
                    ai_thread.join(timeout=2.0)
                    return
                ok_p, was_paused = self._wait_if_paused()
                if not ok_p:
                    event_bus.emit_log("已停止剩余题目回填。", level="warning")
                    ai_thread.join(timeout=2.0)
                    return

                page_idx = order_indices[pos]
                rec = page_records[page_idx]
                expected_page_sig = str(rec.get("sig") or "")
                # 仅在确实发生过暂停并恢复后，校验当前页面是不是暂停时的那一题
                if was_paused:
                    self._ensure_on_expected_question(page_idx, expected_page_sig, mode_label)

                cur_frame, _cur_items, _diags, _sel = self._extract_current_page_questions(card_index=None)
                fid = None if (not cur_frame or cur_frame.is_main) else cur_frame.frame_id

                paused_during_page = False
                for it in rec["items"]:
                    if self._stop_requested:
                        event_bus.emit_log("已停止剩余题目回填。", level="warning")
                        ai_thread.join(timeout=2.0)
                        return
                    if self._paused:
                        paused_during_page = True
                        break
                    gid = str(it["id"])
                    local_q_id = str(int(it.get("_local_idx", 0)) + 1)
                    if not _wait_for_gid_answer(gid, fill_step):
                        event_bus.emit_log("已停止剩余题目回填。", level="warning")
                        ai_thread.join(timeout=2.0)
                        return
                    cur_display_step = min(len(all_items), fill_step + 1)
                    self._emit_task_state(
                        True,
                        stage="filling",
                        stage_label=f"[{mode_label}] 边推边填 {cur_display_step}/{len(all_items)} 题（第 {gid} 题）...",
                        mode=mode,
                        started_at=start_wall,
                    )
                    opts = answers.get(gid)
                    if opts is None:
                        event_bus.emit_log(f"  [跳过] 第 {gid} 题未在 AI 返回中找到答案", level="warning")
                        continue
                    opts_list = opts if isinstance(opts, list) else [str(opts)]
                    fill_js = build_fill_single_answer_js(local_q_id, [str(o) for o in opts_list], card_index=None)
                    try:
                        msg_str = ""
                        for fill_attempt in range(3):
                            if self._paused:
                                paused_during_page = True
                                break
                            raw_msg = self.bridge.eval_js(fill_js, frame_id=fid)
                            msg = parse_js_json(raw_msg)
                            msg_str = msg if isinstance(msg, str) else str(raw_msg or "")
                            needs_retry = (
                                "[同步失败]" in msg_str
                                or "未找到题目" in msg_str
                                or "未匹配到选项" in msg_str
                            )
                            if not needs_retry or fill_attempt == 2:
                                break
                            # Mobile/UEditor DOM may still be mounting; wait briefly and retry fill
                            self._wait_for_page_dom_ready(max_wait=1.2)
                            if not self._sleep_cancelable(0.45):
                                return
                        if paused_during_page:
                            break
                        if msg_str:
                            display_msg = msg_str.replace(f"第 {local_q_id} 题:", f"第 {gid} 题:", 1)
                            if "[同步失败]" in msg_str or "未找到题目" in msg_str or "未匹配到选项" in msg_str:
                                if gid not in fill_sync_failed:
                                    fill_sync_failed.append(gid)
                                event_bus.emit_log(f"  [警告] {display_msg}", level="warning")
                            else:
                                if gid in fill_sync_failed:
                                    fill_sync_failed.remove(gid)
                                event_bus.emit_log(f"  [完成] {display_msg}")
                    except Exception as e:
                        if gid not in fill_sync_failed:
                            fill_sync_failed.append(gid)
                        event_bus.emit_log(f"  [异常] 第 {gid} 题回填失败: {e}", level="warning")

                if paused_during_page or self._paused:
                    ok_p, _ = self._wait_if_paused()
                    if not ok_p:
                        event_bus.emit_log("已停止剩余题目回填。", level="warning")
                        return
                    # 恢复后重新校验当前题并重新回答刚才暂停时的题目
                    self._ensure_on_expected_question(page_idx, expected_page_sig, mode_label)
                    continue

                fill_step += len(rec["items"])

                if not self._sleep_cancelable(random.uniform(0.25, 0.45)):
                    return
                if self._paused:
                    ok_p, _ = self._wait_if_paused()
                    if not ok_p:
                        event_bus.emit_log("已停止剩余题目回填。", level="warning")
                        return
                    self._ensure_on_expected_question(page_idx, expected_page_sig, mode_label)
                    fill_step = max(0, fill_step - len(rec["items"]))
                    continue

                if pos + 1 < len(order_indices):
                    _, sig_now = self._peek_questions_snapshot()
                    url_before = self.bridge.get_url()
                    next_page_idx = order_indices[pos + 1]
                    expected_next_sig = str(page_records[next_page_idx].get("sig") or "")
                    nav_js = build_next_question_js(click=True) if forward_mode else build_prev_question_js(click=True)
                    try:
                        raw_mv = self.bridge.eval_js(nav_js, frame_id=None, timeout=5.0)
                        mv = parse_js_json(raw_mv)
                        if not (isinstance(mv, dict) and mv.get("clicked")):
                            self.bridge.eval_js(build_jump_to_question_js(next_page_idx), frame_id=None, timeout=5.0)
                        self._wait_for_question_change(
                            sig_now,
                            max_wait=10.0,
                            expected_sig=expected_next_sig,
                            prev_url=url_before,
                        )
                    except Exception as e:
                        event_bus.emit_log(f"[{mode_label}] 回填翻页异常: {e}", level="warning")
                        break
                pos += 1

        ai_thread.join(timeout=3.0)
        _drain_batch_queue()
        think_sec = float(pipe_state["think_sec"] or 0.0)
        if isinstance(pipe_state["answers"], dict) and pipe_state["answers"]:
            for k, v in pipe_state["answers"].items():
                if str(k) not in answers:
                    answers[str(k)] = v
        if pipe_state["err"] is not None and not answers:
            raise pipe_state["err"]

        fill_sec = time.time() - fill_t0
        total_elapsed = time.time() - start_wall

        # 全部回填完成后（即将交卷/待核对提交前）：优先打开答题卡切至「整卷预览」，若无整卷预览则跳转到最后一题
        if not filled_in_full_preview and len(page_records) > 1 and not self._stop_requested:
            opened_preview = False
            try:
                raw_pre_end = self.bridge.eval_js(build_try_open_full_preview_js(), frame_id=None, timeout=5.0)
                pre_end = parse_js_json(raw_pre_end)
                if isinstance(pre_end, dict) and pre_end.get("clicked"):
                    opened_preview = True
                else:
                    raw_open_card = self.bridge.eval_js(build_open_answer_sheet_js(), frame_id=None, timeout=5.0)
                    op_card = parse_js_json(raw_open_card)
                    if isinstance(op_card, dict) and op_card.get("clicked"):
                        if self._sleep_cancelable(0.8):
                            raw_pre_card = self.bridge.eval_js(build_try_open_full_preview_js(), frame_id=None, timeout=5.0)
                            pre_card = parse_js_json(raw_pre_card)
                            if isinstance(pre_card, dict) and pre_card.get("clicked"):
                                opened_preview = True
                if opened_preview:
                    event_bus.emit_log(f"[{mode_label}] 全部题目回填完毕，已切换至「整卷预览」方便核对与交卷。")
                    self._sleep_cancelable(1.0)
                else:
                    last_idx = len(page_records) - 1
                    last_sig = str(page_records[last_idx].get("sig") or "")
                    cur_s = self._get_url_question_index()
                    if cur_s != last_idx:
                        event_bus.emit_log(
                            f"[{mode_label}] 未检测到整卷预览入口，正在跳转至最后一题（第 {last_idx + 1} 题）..."
                        )
                        if not self._jump_via_answer_sheet(last_idx, last_sig, mode_label):
                            self._ensure_on_expected_question(last_idx, last_sig, mode_label)
            except Exception as e:
                event_bus.emit_log(f"[{mode_label}] 回填后切换整卷预览/末题跳过: {e}", level="warning")

        has_timed_submit = mode == "exam" and auto_submit_delay_minutes is not None
        if auto_submit or has_timed_submit:
            if fill_sync_failed:
                event_bus.emit_log(
                    f"[安全拦截] 第 {', '.join(fill_sync_failed)} 题答案未成功同步到表单，已取消自动提交！",
                    level="warning",
                )
                event_bus.publish(
                    "solve_outcome",
                    {"status": "pending_submit", "mode": mode, "mode_label": mode_label, "message": "部分题目需核对后手动提交"},
                )
                return
            bad_phrases = (
                "乱码",
                "无法辨认",
                "无法识别",
                "无法作答",
                "未包含可读",
                "截图几乎全白",
                "请重新上传",
                "请提供清晰题干",
                "无法读取图片",
                "看不到图片",
                "无法查看图片",
            )
            suspicious = [
                str(qid)
                for qid, opts in answers.items()
                if any(p in (" ".join(opts) if isinstance(opts, list) else str(opts)) for p in bad_phrases)
            ]
            if suspicious:
                event_bus.emit_log(
                    f"[安全拦截] 第 {', '.join(suspicious)} 题 AI 回复包含疑似无法识别提示，已取消自动提交，请人工核对！",
                    level="warning",
                )
                event_bus.publish(
                    "solve_outcome",
                    {"status": "pending_submit", "mode": mode, "mode_label": mode_label, "message": "答题已完成，请人工核对后提交"},
                )
                return
            if has_timed_submit:
                event_bus.emit_log(
                    f"[{mode_label}] 全部 {len(all_items)} 题答案已填完（作答耗时 {_fmt_sec(total_elapsed)}），等待达到设定时间后自动交卷..."
                )
                target_ts = start_wall + max(0.0, float(auto_submit_delay_minutes or 0.0)) * 60.0
                self._wait_and_submit_exam_with_retry(
                    mode_code=mode,
                    mode_label=mode_label,
                    target_submit_ts=target_ts,
                    task_started_at=start_wall,
                    fid=None,
                    card_index=None,
                )
                return
            self._emit_task_state(
                True,
                stage="submitting",
                stage_label=f"[{mode_label}] 全部答案已填入，正在自动提交...",
                mode=mode,
                started_at=start_wall,
            )
            ok_sub, sub_msg = self._submit_exam_or_quiz(mode, fid=None, card_index=None)
            if ok_sub:
                event_bus.emit_log(
                    f"=== [{mode_label}] 全卷作答并自动提交完成（共 {len(all_items)} 题）！总用时 {_fmt_sec(total_elapsed)}"
                    f"（浏览 {_fmt_sec(scan_sec)}，AI 思考 {_fmt_sec(think_sec)}，回填 {_fmt_sec(fill_sec)}）==="
                )
                event_bus.publish(
                    "solve_outcome",
                    {"status": "submitted", "mode": mode, "mode_label": mode_label, "message": "已自动提交完成"},
                )
            else:
                event_bus.emit_log(
                    f"[提示] 自动提交未完成（{sub_msg}），全部 {len(all_items)} 题答案均已填入，请手动核对提交。",
                    level="warning",
                )
                event_bus.publish(
                    "solve_outcome",
                    {"status": "pending_submit", "mode": mode, "mode_label": mode_label, "message": "答案已填完，请手动核对提交"},
                )
        else:
            event_bus.emit_log(
                f"=== [{mode_label}] 全卷统一作答已完成（共 {len(all_items)} 题）！总用时 {_fmt_sec(total_elapsed)}"
                f"（浏览 {_fmt_sec(scan_sec)}，AI 思考 {_fmt_sec(think_sec)}，统一回填 {_fmt_sec(fill_sec)}），请人工核对后点击提交 ==="
            )
            event_bus.publish(
                "solve_outcome",
                {"status": "pending_submit", "mode": mode, "mode_label": mode_label, "message": f"已完成 {len(all_items)} 题，请核对后提交"},
            )

    def _run_single_solve_entry(
        self,
        auto_submit: bool = False,
        auto_submit_delay_minutes: float | None = None,
    ) -> None:
        start_wall = time.time()
        try:
            mode_info = self.detect_page_mode()
            mode = mode_info.get("mode", "other")
            mode_label = mode_info.get("label", "当前页面")

            # 考试 / 作业模式：优先自动打开「整卷预览」（截图时方案三自动避让左右固定栏并截完恢复，填写时保留答题卡）；若无整卷预览入口，兜底先浏览全卷再统一回填
            if mode in ("exam", "homework"):
                self._emit_task_state(
                    True,
                    stage="preview",
                    stage_label=f"[{mode_label}] 正在检查整卷预览入口...",
                    kind="solve",
                    mode=mode,
                    started_at=start_wall,
                )
                preview_opened = False
                try:
                    raw_pre = self.bridge.eval_js(build_try_open_full_preview_js(), frame_id=None, timeout=6.0)
                    pre = parse_js_json(raw_pre)
                    if isinstance(pre, dict) and pre.get("clicked"):
                        preview_opened = True
                        lbl = pre.get("label") or "整卷预览"
                        event_bus.emit_log(f"[{mode_label}] 已自动打开「{lbl}」，等待整卷题目加载...")
                        for _ in range(10):
                            if not self._sleep_cancelable(0.6):
                                return
                            cnt, _ = self._peek_questions_snapshot()
                            if cnt > 0:
                                break
                        self.detect_page_mode()
                except Exception as e:
                    event_bus.emit_log(f"[{mode_label}] 检查整卷预览跳过: {e}", level="warning")

                if self._stop_requested:
                    event_bus.emit_log("已取消作答。")
                    return

                # 若未打开整卷预览，且页面属于单题翻页视图，自动兜底走「高速浏览全卷 → 1 次 AI → 统一回填」
                if not preview_opened:
                    is_paged_single = False
                    try:
                        hn = parse_js_json(self.bridge.eval_js(build_next_question_js(click=False), frame_id=None, timeout=4.0))
                        hp = parse_js_json(self.bridge.eval_js(build_prev_question_js(click=False), frame_id=None, timeout=4.0))
                        if (isinstance(hn, dict) and hn.get("found")) or (isinstance(hp, dict) and hp.get("found")):
                            is_paged_single = True
                    except Exception:
                        pass

                    if is_paged_single:
                        self._run_exam_batch_scan_and_fill(
                            mode=mode,
                            mode_label=mode_label,
                            auto_submit=auto_submit,
                            start_wall=start_wall,
                            auto_submit_delay_minutes=auto_submit_delay_minutes if mode == "exam" else None,
                        )
                        return

            self._emit_task_state(
                True,
                stage="scanning",
                stage_label=f"[{mode_label}] 正在扫描页面题目...",
                kind="solve",
                mode=mode,
                started_at=start_wall,
            )
            self._solve_current_questions(
                mode_label=mode_label,
                mode_code=mode,
                auto_submit=auto_submit if mode in ("exam", "homework") else False,
                task_started_at=start_wall,
                auto_submit_delay_minutes=auto_submit_delay_minutes if mode == "exam" else None,
            )
        except Exception as e:
            event_bus.emit_log(f"[AI/流程错误] {e}", level="error")
        finally:
            self._emit_task_state(False, stage="", stage_label="", kind="", started_at=0.0)

    def _solve_current_questions(
        self,
        mode_label: str,
        mode_code: str,
        auto_submit: bool,
        task_started_at: float,
        card_index: int | None = None,
        stats_out: dict[str, Any] | None = None,
        suppress_summary: bool = False,
        auto_submit_delay_minutes: float | None = None,
    ) -> bool:
        """Scan, screenshot, AI-think (with live stopwatch), fill, and optionally auto-submit (chapter quiz only)."""
        cfg = load_config()
        step_t0 = time.time()
        frames = self.bridge.list_frames()
        card_hint = f"（定位任务卡 #{card_index + 1}）" if card_index is not None else ""
        self._emit_task_state(
            True,
            stage="scanning",
            stage_label=f"[{mode_label}] 正在采集页面题目...",
            mode=mode_code,
            started_at=task_started_at,
        )
        event_bus.emit_log(f"[{mode_label}] 开始扫描页面 DOM{card_hint}（共 {len(frames)} 个 Frame）...")

        if IMG_DIR.exists():
            shutil.rmtree(IMG_DIR, ignore_errors=True)
        IMG_DIR.mkdir(parents=True, exist_ok=True)

        extract_js = build_extract_questions_js(card_index=card_index)
        target_frame: FrameInfo | None = None
        items: list[dict[str, Any]] = []
        diags: list[str] = []

        # 章节测验嵌套多层 iframe（knowledge/cards -> work/index.html -> frame_content），切 tab 后最内层常需 2~10 秒才加载完；
        # 轮询等待题目渲染完成再扫描，避免 iframe 尚未就绪时 0.05s 就误判“无题目”直接跳过！
        max_scan_attempts = 12 if (mode_code == "chapter" or card_index is not None) else 3
        logged_wait = False
        for scan_attempt in range(max_scan_attempts):
            if self._stop_requested:
                event_bus.emit_log("已取消扫描。")
                return False
            ok_p, _ = self._wait_if_paused()
            if not ok_p:
                event_bus.emit_log("已取消扫描。")
                return False
            if scan_attempt > 0:
                frames = self.bridge.list_frames()
            diags = []
            for idx, fr in enumerate(frames):
                if self._stop_requested:
                    event_bus.emit_log("已取消扫描。")
                    return False
                label = "mainFrame" if fr.is_main else (fr.name or f"frame#{idx}")
                try:
                    raw = self.bridge.eval_js(extract_js, frame_id=None if fr.is_main else fr.frame_id)
                except Exception as e:
                    diags.append(f"{label} 执行失败: {e}")
                    continue

                res = parse_js_json(raw)
                if isinstance(res, dict) and res.get("ok") and isinstance(res.get("items"), list) and res["items"]:
                    target_frame = fr
                    items = res["items"]
                    selector = res.get("selector", "unknown")
                    event_bus.emit_log(f"成功定位 {len(items)} 道题目（Frame: {label}，规则: {selector}）")
                    break

                if isinstance(res, dict):
                    if res.get("error"):
                        diags.append(f"{label} JS异常: {res['error']}")
                    elif res.get("diag"):
                        d = res["diag"]
                        cf = f", childFrames={d.get('childFrames')}" if d.get("childFrames") else ""
                        diags.append(
                            f"{label} ({d.get('url', '')}) | "
                            f".questionLi={d.get('questionLi')}, .TiMu={d.get('TiMu')}, "
                            f".singleQuesId={d.get('singleQuesId')}, .padBom50={d.get('padBom50')}, "
                            f".answerBg={d.get('answerBg')}, .stem_answer={d.get('stem_answer')}, "
                            f"iframes={d.get('iframes')}{cf} | 样本: {d.get('sampleNode') or '无'}"
                        )
                else:
                    diags.append(f"{label} 返回异常结果: {repr(raw)[:80]}")
            if items:
                break
            if scan_attempt + 1 < max_scan_attempts:
                if not logged_wait:
                    logged_wait = True
                    event_bus.emit_log(f"[{mode_label}] 题目 iframe 正在加载中，等待渲染完成后自动扫描...")
                    self._emit_task_state(
                        True,
                        stage="scanning",
                        stage_label=f"[{mode_label}] 正在等待测验题目加载完成...",
                        mode=mode_code,
                        started_at=task_started_at,
                    )
                if not self._sleep_cancelable(1.0):
                    event_bus.emit_log("已取消扫描。")
                    return False

        if not target_frame or not items:
            event_bus.emit_log("[错误] 未在当前页面检测到任何题目，请确认已进入做题页面！", level="error")
            for d in diags:
                event_bus.emit_log(f"  [诊断] {d}")
            return False

        # 检测超星 font-cxsecret 字体混淆：纯文本引擎（DeepSeek）会读成乱码，必须拦截防误交
        if any(item.get("hasFontSecret") for item in items):
            if not provider_needs_screenshots(cfg):
                event_bus.emit_log(
                    "[警告] 检测到当前题目启用了超星字体混淆（font-cxsecret），当前未开启图片识图，纯文本读取会乱码！"
                    "已中止作答并取消提交，请在 DeepSeek 配置中开启「多模态识图」或切换至 agy / codex 后重试。",
                    level="warning",
                )
                return False
            event_bus.emit_log("[提示] 检测到题目启用了特殊显示字体（font-cxsecret），将自动截取高清题目图片供 AI 识图作答。")

        # 考试 / 作业模式：在截图、AI 思考与回填全过程保持侧边答题卡/计时栏收起，方便用户看清 AI 在每道题中的选择；结束后自动恢复
        side_sheet_collapsed = False
        if mode_code in ("exam", "homework"):
            self._collapse_answer_sheet(log_once=True)
            side_sheet_collapsed = True

        try:
            # 局部截图（如有图片/公式/主观题且引擎支持）
            if provider_needs_screenshots(cfg) and any(item.get("hasImg") for item in items):
                self._emit_task_state(
                    True,
                    stage="capturing",
                    stage_label=f"[{mode_label}] 正在截取题目公式/图片（共 {len(items)} 题）...",
                    mode=mode_code,
                    started_at=task_started_at,
                )
                def _on_capture_progress(cur_c: int, tot_c: int) -> None:
                    self._emit_task_state(
                        True,
                        stage="capturing",
                        stage_label=f"[{mode_label}] 正在采集题目截图 {cur_c}/{tot_c} 题...",
                        mode=mode_code,
                        started_at=task_started_at,
                    )

                event_bus.emit_log("正在生成题目局部视觉截图...")
                captured_count = self._capture_items_on_page(
                    target_frame,
                    items,
                    card_index=card_index,
                    on_progress=_on_capture_progress,
                )
                event_bus.emit_log(f"局部截图完成，共保存 {captured_count}/{len(items)} 张。")

                # 若字体混淆题大面积截图仍异常（如后台/息屏导致 WebView 未渲染新帧），立即中止防误答/浪费额度
                font_secret_items = [it for it in items if it.get("hasFontSecret")]
                invalid_fs = [it for it in font_secret_items if it.get("capture_invalid") or not it.get("image_b64")]
                if font_secret_items and len(invalid_fs) >= max(2, (len(font_secret_items) + 2) // 3):
                    bad_ids = ", ".join(str(it.get("id")) for it in invalid_fs[:8])
                    event_bus.emit_log(
                        f"[需要人工] 检测到 {len(invalid_fs)}/{len(font_secret_items)} 道字体混淆题截图异常（第 {bad_ids} 题，疑似后台/息屏导致页面未刷新渲染），"
                        "已中止本次自动作答，请回到前台页面后重试！",
                        level="warning",
                    )
                    event_bus.publish(
                        "solve_outcome",
                        {"status": "pending_submit", "mode": mode_code, "mode_label": mode_label, "message": "截图异常，请切回前台重试"},
                    )
                    return False

            if self._stop_requested:
                event_bus.emit_log("已取消推理。")
                return False
            ok_p, _ = self._wait_if_paused()
            if not ok_p:
                event_bus.emit_log("已取消推理。")
                return False

            # 全题先缓存本地 + 严格逐批串行推理 + 整卷「边推边填」（第 1 批返回即按 1→N 回填，同时后台按顺序发第 2 批，永不并发卡死）
            provider = cfg.get("ai_provider", "DeepSeek API")
            self._emit_task_state(
                True,
                stage="thinking",
                stage_label=f"[{mode_label}] AI ({provider}) 正在逐批思考 {len(items)} 道题目...",
                mode=mode_code,
                started_at=task_started_at,
            )

            batch_queue: queue.Queue[Any] = queue.Queue()
            pipe_state: dict[str, Any] = {
                "answers": {},
                "err": None,
                "think_sec": 0.0,
                "done_batches": 0,
                "total_batches": 1,
                "filling_started": False,
            }
            pipe_lock = threading.Lock()

            def _on_page_batch_progress(done_b: int, total_b: int, done_q: int, total_q: int) -> None:
                with pipe_lock:
                    pipe_state["done_batches"] = done_b
                    pipe_state["total_batches"] = total_b
                    already_filling = pipe_state["filling_started"]
                if self._stop_requested or self._paused:
                    return
                if total_b > 1 and not already_filling:
                    self._emit_task_state(
                        True,
                        stage="thinking",
                        stage_label=f"[{mode_label}] AI ({provider}) 逐批推理：已完成 {done_b}/{total_b} 批（{done_q}/{total_q} 题）...",
                        mode=mode_code,
                        started_at=task_started_at,
                    )

            def _on_batch_ready(b_idx: int, total_b: int, _b_items: list[dict[str, Any]], b_answers: dict[str, Any]) -> None:
                with pipe_lock:
                    pipe_state["total_batches"] = total_b
                batch_queue.put((b_idx, total_b, b_answers))

            def _ai_worker() -> None:
                t0 = time.time()
                try:
                    res = run_ai_inference(
                        items,
                        cfg,
                        on_log=lambda msg, level="info": None if self._paused else event_bus.emit_log(msg, level=level),
                        on_progress=_on_page_batch_progress,
                        should_stop=lambda: self._stop_requested,
                        on_batch_ready=_on_batch_ready,
                        cache_meta={"mode": mode_code, "url": self.bridge.get_url()},
                    )
                    pipe_state["answers"] = res if isinstance(res, dict) else {}
                except BaseException as exc:
                    pipe_state["err"] = exc
                finally:
                    pipe_state["think_sec"] = time.time() - t0
                    batch_queue.put(None)

            ai_thread = threading.Thread(target=_ai_worker, daemon=True)
            ai_thread.start()

            fid = None if target_frame.is_main else target_frame.frame_id
            total_items = len(items)
            fill_t0: float | None = None
            fill_sync_failed: list[str] = []
            filled_ids: set[str] = set()
            filled_count = 0
            answers: dict[str, Any] = {}
            pending_answer_queue: list[tuple[str, Any]] = []
            cached_qids: set[str] = set()
            ai_done = False
            waiting_next_shown = -1
            first_batch_logged = False

            while True:
                if self._stop_requested:
                    event_bus.emit_log("已停止剩余题目推理与回填。", level="warning")
                    ai_thread.join(timeout=2.0)
                    return False

                # 持续静默接收并缓存 AI 返回的所有批次答案（即使处于暂停状态也会先缓存，绝不丢失）
                while not ai_done:
                    try:
                        pkt = batch_queue.get_nowait()
                    except queue.Empty:
                        break
                    if pkt is None:
                        ai_done = True
                        break
                    b_idx, total_b, b_answers = pkt
                    if b_answers:
                        for q_id, opts in b_answers.items():
                            qid_str = str(q_id)
                            answers[qid_str] = opts
                            if qid_str not in cached_qids:
                                cached_qids.add(qid_str)
                                pending_answer_queue.append((qid_str, opts))

                if self._paused:
                    # 暂停时只静默缓存已到达的 AI 答案，不执行任何页面点击或填写
                    if not ai_done and not ai_thread.is_alive():
                        ai_done = True
                    self._pause_event.wait(timeout=0.2)
                    continue

                if not pending_answer_queue:
                    if ai_done or not ai_thread.is_alive():
                        break
                    try:
                        pkt = batch_queue.get(timeout=0.2)
                        if pkt is None:
                            ai_done = True
                        else:
                            b_idx, total_b, b_answers = pkt
                            if b_answers:
                                for q_id, opts in b_answers.items():
                                    qid_str = str(q_id)
                                    answers[qid_str] = opts
                                    if qid_str not in cached_qids:
                                        cached_qids.add(qid_str)
                                        pending_answer_queue.append((qid_str, opts))
                    except queue.Empty:
                        if fill_t0 is not None and not self._paused:
                            with pipe_lock:
                                cur_done_b = pipe_state["done_batches"]
                                cur_tot_b = pipe_state["total_batches"]
                            if cur_tot_b > 1 and cur_done_b < cur_tot_b and waiting_next_shown != cur_done_b:
                                waiting_next_shown = cur_done_b
                                self._emit_task_state(
                                    True,
                                    stage="thinking",
                                    stage_label=(
                                        f"[{mode_label}] 已填 {filled_count}/{total_items} 题，"
                                        f"正在等待 AI 逐批推理第 {cur_done_b + 1}/{cur_tot_b} 批..."
                                    ),
                                    mode=mode_code,
                                    started_at=task_started_at,
                                )
                    continue

                if not first_batch_logged:
                    first_batch_logged = True
                    fill_t0 = time.time()
                    with pipe_lock:
                        pipe_state["filling_started"] = True
                        cur_tot_b = pipe_state["total_batches"]
                    if cur_tot_b > 1:
                        event_bus.emit_log(
                            f"答案已缓存到达，开始按顺序边推边填（后台将逐批顺序请求下一批）..."
                        )
                    else:
                        event_bus.emit_log(f"收到完整答案并已缓存，开始逐题模拟人工节奏回填 {len(pending_answer_queue)} 道题...")

                qid_str, opts = pending_answer_queue[0]
                if qid_str in filled_ids:
                    pending_answer_queue.pop(0)
                    continue

                with pipe_lock:
                    cur_done_b = pipe_state["done_batches"]
                    cur_tot_b = pipe_state["total_batches"]
                cur_step_num = min(total_items, filled_count + 1)
                if cur_tot_b > 1 and cur_done_b < cur_tot_b:
                    lbl = f"[{mode_label}] 边推边填：正在填第 {cur_step_num}/{total_items} 题（AI 逐批推理：已完成 {cur_done_b}/{cur_tot_b} 批）..."
                else:
                    lbl = f"[{mode_label}] 正在填写第 {cur_step_num}/{total_items} 题..."
                self._emit_task_state(
                    True,
                    stage="filling",
                    stage_label=lbl,
                    mode=mode_code,
                    started_at=task_started_at,
                )
                opts_list = opts if isinstance(opts, list) else [str(opts)]
                fill_js = build_fill_single_answer_js(qid_str, [str(o) for o in opts_list], card_index=card_index)
                try:
                    raw_msg = self.bridge.eval_js(fill_js, frame_id=fid)
                    msg = parse_js_json(raw_msg)
                    msg_str = msg if isinstance(msg, str) else str(raw_msg or "")
                    if msg_str:
                        if "[同步失败]" in msg_str or "未找到题目" in msg_str or "未匹配到选项" in msg_str:
                            if qid_str not in fill_sync_failed:
                                fill_sync_failed.append(qid_str)
                            event_bus.emit_log(f"  [警告] {msg_str}", level="warning")
                        else:
                            if qid_str in fill_sync_failed:
                                fill_sync_failed.remove(qid_str)
                            event_bus.emit_log(f"  [完成] {msg_str}")
                except Exception as e:
                    if qid_str not in fill_sync_failed:
                        fill_sync_failed.append(qid_str)
                    event_bus.emit_log(f"  [异常] 第 {qid_str} 题回填失败: {e}", level="warning")

                # 若填答该题期间点了暂停：暂不弹出该题，恢复后重新校验 frame 并重新填答该题，确保不漏题
                if self._paused:
                    ok_p, _ = self._wait_if_paused()
                    if not ok_p:
                        event_bus.emit_log("已停止剩余题目回填。", level="warning")
                        ai_thread.join(timeout=2.0)
                        return False
                    fr_chk, _it_chk, _d_chk, _s_chk = self._extract_current_page_questions(card_index=card_index)
                    if fr_chk:
                        fid = None if fr_chk.is_main else fr_chk.frame_id
                    continue

                filled_ids.add(qid_str)
                filled_count += 1
                pending_answer_queue.pop(0)

                if not self._sleep_cancelable(random.uniform(0.35, 0.85)):
                    event_bus.emit_log("已停止剩余题目回填。", level="warning")
                    ai_thread.join(timeout=2.0)
                    return False
                if self._paused:
                    # 刚填完后立即暂停：等待恢复并刷新 frame，继续下一题
                    ok_p, _ = self._wait_if_paused()
                    if not ok_p:
                        event_bus.emit_log("已停止剩余题目回填。", level="warning")
                        ai_thread.join(timeout=2.0)
                        return False
                    fr_chk, _it_chk, _d_chk, _s_chk = self._extract_current_page_questions(card_index=card_index)
                    if fr_chk:
                        fid = None if fr_chk.is_main else fr_chk.frame_id

            ai_thread.join(timeout=3.0)
            think_sec = float(pipe_state["think_sec"] or 0.0)
            if pipe_state["err"] is not None:
                raise pipe_state["err"]

            if isinstance(pipe_state["answers"], dict) and pipe_state["answers"]:
                for k, v in pipe_state["answers"].items():
                    if str(k) not in answers:
                        answers[str(k)] = v

            if not answers:
                event_bus.emit_log("[警告] 未收到可回填的答案数据。", level="warning")
                return False

            if self._stop_requested:
                event_bus.emit_log("已停止回填。")
                return False
        finally:
            if side_sheet_collapsed:
                self._restore_answer_sheet()

        fill_sec = (time.time() - fill_t0) if fill_t0 is not None else 0.0
        total_sec = time.time() - step_t0
        if isinstance(stats_out, dict):
            stats_out["count"] = len(items)
            stats_out["think_sec"] = think_sec
            stats_out["fill_sec"] = fill_sec
            stats_out["total_sec"] = total_sec
            stats_out["signature"] = str(items[0].get("sig") or (items[0].get("text") or "").strip()[:140]) if items else ""

        has_timed_submit = mode_code == "exam" and auto_submit_delay_minutes is not None
        if auto_submit or has_timed_submit:
            if fill_sync_failed:
                event_bus.emit_log(
                    f"[安全拦截] 第 {', '.join(fill_sync_failed)} 题答案未成功同步到提交表单，已自动取消提交，防止交白卷！",
                    level="warning",
                )
                event_bus.publish(
                    "solve_outcome",
                    {"status": "pending_submit", "mode": mode_code, "mode_label": mode_label, "message": "部分题目需核对后手动提交"},
                )
                return False

            # 提交前检查答案是否疑似 AI 拒答/乱码报错，防止把无效回复误提交上去
            bad_phrases = (
                "乱码",
                "无法辨认",
                "无法识别",
                "无法作答",
                "未包含可读",
                "截图几乎全白",
                "请重新上传",
                "请提供清晰题干",
                "无法读取图片",
                "看不到图片",
                "无法查看图片",
            )
            suspicious = []
            for q_id, opts in answers.items():
                joined = " ".join(opts) if isinstance(opts, list) else str(opts)
                if any(p in joined for p in bad_phrases):
                    suspicious.append(str(q_id))
            if suspicious:
                event_bus.emit_log(
                    f"[安全拦截] 第 {', '.join(suspicious)} 题的 AI 回复包含疑似乱码/无法识别提示，已自动取消提交，请人工核对或切换识图引擎重试！",
                    level="warning",
                )
                event_bus.publish(
                    "solve_outcome",
                    {"status": "pending_submit", "mode": mode_code, "mode_label": mode_label, "message": "答题已完成，请人工核对后提交"},
                )
                return False

            if has_timed_submit:
                event_bus.emit_log(
                    f"[{mode_label}] 全部 {len(items)} 题答案已填完（作答耗时 {_fmt_sec(total_sec)}），等待达到设定时间后自动交卷..."
                )
                target_ts = task_started_at + max(0.0, float(auto_submit_delay_minutes or 0.0)) * 60.0
                self._wait_and_submit_exam_with_retry(
                    mode_code=mode_code,
                    mode_label=mode_label,
                    target_submit_ts=target_ts,
                    task_started_at=task_started_at,
                    fid=fid,
                    card_index=card_index,
                )
                return True

            self._emit_task_state(
                True,
                stage="submitting",
                stage_label=f"[{mode_label}] 正在自动提交...",
                mode=mode_code,
                started_at=task_started_at,
            )
            try:
                ok_sub, sub_msg = self._submit_exam_or_quiz(mode_code, fid=fid, card_index=card_index)
                if ok_sub:
                    event_bus.emit_log(
                        f"=== [{mode_label}] 已完成并自动提交！本次用时 {_fmt_sec(total_sec)}"
                        f"（AI 思考 {_fmt_sec(think_sec)}，填写 {_fmt_sec(fill_sec)}）==="
                    )
                    event_bus.publish(
                        "solve_outcome",
                        {"status": "submitted", "mode": mode_code, "mode_label": mode_label, "message": "已自动提交完成"},
                    )
                else:
                    event_bus.emit_log(f"[提示] {mode_label}自动提交未命中按钮或已拦截: {sub_msg}", level="warning")
                    event_bus.publish(
                        "solve_outcome",
                        {"status": "pending_submit", "mode": mode_code, "mode_label": mode_label, "message": "答案已填完，请手动核对提交"},
                    )
            except Exception as e:
                event_bus.emit_log(f"[警告] {mode_label}自动提交异常: {e}", level="warning")
                event_bus.publish(
                    "solve_outcome",
                    {"status": "pending_submit", "mode": mode_code, "mode_label": mode_label, "message": "答案已填完，请手动核对提交"},
                )
            self._sleep_cancelable(3.5)
        else:
            if not suppress_summary:
                event_bus.emit_log(
                    f"=== [{mode_label}] 全部作答已完成！本次总用时 {_fmt_sec(total_sec)}"
                    f"（AI 思考 {_fmt_sec(think_sec)}，填写作答 {_fmt_sec(fill_sec)}），请人工核对后点击提交 ==="
                )
            event_bus.publish(
                "solve_outcome",
                {"status": "pending_submit", "mode": mode_code, "mode_label": mode_label, "message": f"已完成 {len(items)} 题，请核对后提交"},
            )
        return True

    # ==================== 章节模式全自动任务点巡航 ====================

    def _run_chapter_auto_pipeline(self, auto_submit_quiz: bool) -> None:
        cruise_start = time.time()
        try:
            mode_info = self.detect_page_mode()
            if mode_info.get("mode") != "chapter":
                event_bus.emit_log(
                    f"[提示] 当前识别为【{mode_info.get('label', '非章节页')}】，"
                    "请先进入学习通课程章节学习页（studentstudy）再启动章节全自动。",
                    level="warning",
                )
                return

            event_bus.emit_log(
                f"=== 已启动章节全自动任务巡航（章节测试自动提交: {'开启' if auto_submit_quiz else '关闭'}，后台防暂停已启用）==="
            )
            self._emit_task_state(
                True,
                stage="inspecting",
                stage_label="[章节模式] 正在扫描未完成任务点...",
                kind="chapter",
                mode="chapter",
                started_at=cruise_start,
            )

            attempted_cards: dict[str, int] = {}
            consecutive_empty_hops = 0
            cards_loading_waits = 0

            while not self._stop_requested:
                ok_p, _ = self._wait_if_paused()
                if not ok_p:
                    break
                raw_ins = self.bridge.eval_js(build_chapter_inspect_js(), frame_id=None, timeout=10.0)
                ins = parse_js_json(raw_ins)
                if not isinstance(ins, dict) or not ins.get("ok"):
                    event_bus.emit_log("等待章节内容加载...", level="warning")
                    if not self._sleep_cancelable(2.5):
                        break
                    consecutive_empty_hops += 1
                    if consecutive_empty_hops > 6:
                        event_bus.emit_log("[提示] 多次未能读取章节任务卡片，自动停止。", level="warning")
                        break
                    continue

                if ins.get("captchaBlocked"):
                    event_bus.emit_log(
                        "[需要人工] 检测到学习通【9010】图形验证码，已自动暂停章节巡航，请在页面手动输入验证码后再重新启动。",
                        level="warning",
                    )
                    break

                tasks = ins.get("tasks") or []
                active_ch_unfin = ins.get("activeChapterUnfinished")
                active_ch_unfin = int(active_ch_unfin) if active_ch_unfin is not None else -1

                # 先判断本章目录是否确有未完成任务点：无未完成任务点直接跳过不空等；
                # 有未完成任务点才耐心等待卡片加载（最多 ~12 秒），超时无反应也自动跳过避免卡死。
                if not ins.get("hasCardsWin") or len(tasks) == 0:
                    if active_ch_unfin == 0:
                        cards_loading_waits = 0
                    else:
                        max_waits = 8 if active_ch_unfin > 0 else 2
                        wait_step = 1.5 if active_ch_unfin > 0 else 1.2
                        if cards_loading_waits < max_waits:
                            if cards_loading_waits == 0 and active_ch_unfin > 0:
                                event_bus.emit_log(
                                    f"[章节模式] 检测到本章仍有 {active_ch_unfin} 个未完成任务点，等待任务卡片加载..."
                                )
                            cards_loading_waits += 1
                            if not self._sleep_cancelable(wait_step):
                                break
                            continue
                        if active_ch_unfin > 0:
                            event_bus.emit_log(
                                "[章节模式] 本章未完成任务点长时间未加载出内容，自动跳过以避免卡死。",
                                level="warning",
                            )
                        cards_loading_waits = 0
                else:
                    cards_loading_waits = 0

                cur_url = ins.get("url") or self._current_url
                active_tab_idx = next((t["index"] for t in (ins.get("tabs") or []) if t.get("active")), 0)

                # 优先找有任务点标识且未完成的卡片；若页面无 job-icon 标识但有 work/video，也支持兜底
                unfinished = [t for t in tasks if t.get("isJob") and not t.get("finished")]
                if not unfinished:
                    unfinished = [t for t in tasks if not t.get("finished") and t.get("type") in ("video", "audio", "work")]

                picked = None
                for t in unfinished:
                    key = f"{cur_url}|tab={active_tab_idx}|card={t['index']}|{t['type']}"
                    if attempted_cards.get(key, 0) < 2:
                        picked = (t, key)
                        break

                if picked is not None:
                    consecutive_empty_hops = 0
                    task, key = picked
                    attempted_cards[key] = attempted_cards.get(key, 0) + 1
                    ttype = task["type"]
                    cidx = int(task["index"])

                    if ttype in ("video", "audio"):
                        vid_outcome = self._handle_video_task(cidx, ttype, cruise_start)
                        if vid_outcome == "captcha_9010":
                            event_bus.emit_log(
                                "[需要人工] 检测到学习通【9010】图形验证码，已自动暂停章节巡航，请在页面手动输入验证码后再重新启动。",
                                level="warning",
                            )
                            break
                    elif ttype == "work":
                        event_bus.emit_log(f"[章节模式] 检测到未完成的章节测试（任务卡 #{cidx + 1}），开始自动作答...")
                        solved_ok = self._solve_current_questions(
                            mode_label="章节测试",
                            mode_code="chapter",
                            auto_submit=auto_submit_quiz,
                            task_started_at=cruise_start,
                            card_index=cidx,
                        )
                        ok_p, _ = self._wait_if_paused()
                        if not ok_p:
                            break
                        if not self._stop_requested:
                            self._emit_task_state(
                                True,
                                stage="inspecting",
                                stage_label="[章节模式] 章节测试处理完成，正在检查后续任务点...",
                                mode="chapter",
                                started_at=cruise_start,
                            )
                        if solved_ok and not auto_submit_quiz:
                            attempted_cards[key] = 99
                        elif not solved_ok and not self._stop_requested:
                            # _solve_current_questions 已等待最多 12 秒加载，若仍无反应则不再原地死等，跳过本卡继续巡航
                            attempted_cards[key] = 99
                            event_bus.emit_log(
                                f"[章节模式] 章节测试任务卡 #{cidx + 1} 长时间未响应或被安全拦截，已跳过并继续后续任务点。",
                                level="warning",
                            )
                    elif ttype == "document":
                        event_bus.emit_log(f"[章节模式] 正在自动浏览文档/课件任务点（任务卡 #{cidx + 1}）...")
                        self._emit_task_state(
                            True,
                            stage="document",
                            stage_label="[章节模式] 正在自动完成课件阅读任务点...",
                            mode="chapter",
                            started_at=cruise_start,
                        )
                        try:
                            raw_doc = self.bridge.eval_js(build_document_complete_js(cidx), frame_id=None, timeout=8.0)
                            doc_res = parse_js_json(raw_doc)
                            if isinstance(doc_res, dict) and doc_res.get("methods"):
                                event_bus.emit_log(
                                    f"[章节模式] 文档/课件任务点 #{cidx + 1} 已触发完成信号（{', '.join(str(m) for m in doc_res['methods'])}）"
                                )
                        except Exception:
                            pass
                        self._sleep_cancelable(2.8)
                    else:
                        event_bus.emit_log(f"[章节模式] 跳过暂不支持的扩展任务点（#{cidx + 1}: {task.get('module') or ttype}）")
                        attempted_cards[key] = 99

                    self.detect_page_mode()
                    continue

                # 当前标签页所有未完成任务点均已完成 -> 自动跳转下一标签页或下一未完成章节
                self._emit_task_state(
                    True,
                    stage="navigating",
                    stage_label="[章节模式] 当前任务点已完成，正在跳转下一任务点...",
                    mode="chapter",
                    started_at=cruise_start,
                )
                prev_active_ch = str(ins.get("activeChapter") or "")
                raw_next = self.bridge.eval_js(
                    build_chapter_next_step_js(allow_next_fallback=False), frame_id=None, timeout=10.0
                )
                nxt = parse_js_json(raw_next)

                # 闯关模式适配：刚交完章节测试时，右侧目录解锁下一章节的 AJAX 常需 4~10 秒才会把灰旗刷新为橙色数字
                if isinstance(nxt, dict) and not nxt.get("moved") and nxt.get("kind") == "catalog_pending":
                    pending_lbl = nxt.get("nextLabel") or "下一章节"
                    event_bus.emit_log(
                        f"[章节模式] 检测到后续仍有待解锁章节（{pending_lbl}），等待学习通目录状态刷新..."
                    )
                    self._emit_task_state(
                        True,
                        stage="navigating",
                        stage_label=f"[章节模式] 等待目录解锁下一章节（{pending_lbl}）...",
                        mode="chapter",
                        started_at=cruise_start,
                    )
                    for _poll in range(5):
                        if not self._sleep_cancelable(2.0):
                            break
                        raw_poll = self.bridge.eval_js(
                            build_chapter_next_step_js(allow_next_fallback=False), frame_id=None, timeout=10.0
                        )
                        nxt = parse_js_json(raw_poll)
                        if isinstance(nxt, dict) and (nxt.get("moved") or nxt.get("kind") != "catalog_pending"):
                            break

                    # 若等待后目录仍未自动变橙（部分课程需点「下一节」触发解锁/刷新），尝试点击「下一节」兜底
                    if not self._stop_requested and isinstance(nxt, dict) and not nxt.get("moved") and nxt.get("kind") == "catalog_pending":
                        event_bus.emit_log(f"[章节模式] 目录尚未自动刷新，尝试点击「下一节」进入 {pending_lbl}...")
                        raw_fb = self.bridge.eval_js(
                            build_chapter_next_step_js(allow_next_fallback=True), frame_id=None, timeout=10.0
                        )
                        nxt = parse_js_json(raw_fb)

                if self._stop_requested:
                    break

                if isinstance(nxt, dict) and nxt.get("moved"):
                    move_kind = nxt.get("kind") or ""
                    event_bus.emit_log(f"[章节模式] 自动跳转 -> {nxt.get('label', '下一任务点')}（{move_kind}）")
                    consecutive_empty_hops += 1
                    if consecutive_empty_hops > 40:
                        event_bus.emit_log("[提示] 连续空章节跳转过多，安全停止。", level="warning")
                        break
                    if not self._sleep_cancelable(3.5):
                        break
                    self.detect_page_mode()

                    # 若是通过兜底按钮/灰旗点击跳转的，确认页面确实切换到了新章节，防止遇到教师定时锁死章节时死循环
                    if move_kind in ("next_button", "next_catalog_item"):
                        try:
                            chk_raw = self.bridge.eval_js(build_chapter_inspect_js(), frame_id=None, timeout=8.0)
                            chk_ins = parse_js_json(chk_raw)
                        except Exception:
                            chk_ins = None
                        if isinstance(chk_ins, dict) and chk_ins.get("ok"):
                            new_active_ch = str(chk_ins.get("activeChapter") or "")
                            new_url = str(chk_ins.get("url") or "")
                            if (
                                prev_active_ch
                                and new_active_ch == prev_active_ch
                                and new_url == cur_url
                                and int(chk_ins.get("unfinishedCatalogCount") or 0) == 0
                            ):
                                total_elapsed = time.time() - cruise_start
                                event_bus.emit_log(
                                    f"=== 章节全自动巡航结束：下一章节暂未解锁或目录中已无未完成任务点！本次总用时 {_fmt_sec(total_elapsed)} ==="
                                )
                                break
                else:
                    total_elapsed = time.time() - cruise_start
                    reason = nxt.get("label") if isinstance(nxt, dict) else "全部任务已完成"
                    event_bus.emit_log(f"=== 章节全自动巡航结束：{reason}！本次总用时 {_fmt_sec(total_elapsed)} ===")
                    break
        except Exception as e:
            event_bus.emit_log(f"[章节巡航异常] {e}", level="error")
        finally:
            self._emit_task_state(False, stage="", stage_label="", kind="", started_at=0.0)

    def _handle_video_task(self, card_index: int, media_type: str, cruise_start: float) -> str:
        label_cn = "视频" if media_type == "video" else "音频"
        event_bus.emit_log(f"[章节模式] 开始自动播放{label_cn}任务点（任务卡 #{card_index + 1}，后台不暂停）...")
        vid_t0 = time.time()
        last_quiz_stem = ""
        quiz_retries = 0
        no_media_ticks = 0
        last_shown_sec = -1
        last_real_cur = -1.0
        last_real_mono = 0.0
        stall_ticks = 0
        zero_dur_ticks = 0
        need_recover = False
        video_sync_interval = 10.0

        def _emit_video_progress(cur_val: float, dur_val: float) -> None:
            if dur_val > 0:
                clamped = max(0.0, min(cur_val, dur_val))
                pct = min(100, int(clamped * 100 / dur_val))
                prog_text = f"[章节模式] {label_cn}播放中 {_fmt_mmss(clamped)} / {_fmt_mmss(dur_val)} ({pct}%)"
            else:
                prog_text = f"[章节模式] 正在启动{label_cn}播放..."
            self._emit_task_state(
                True,
                stage="video",
                stage_label=prog_text,
                mode="chapter",
                started_at=cruise_start,
            )

        while not self._stop_requested:
            ok_p, _ = self._wait_if_paused()
            if not ok_p:
                return "stopped"
            try:
                raw = self.bridge.eval_js(
                    build_video_tick_js(card_index, force_recover=need_recover),
                    frame_id=None,
                    timeout=8.0,
                )
                need_recover = False
                st = parse_js_json(raw)
            except Exception as e:
                event_bus.emit_log(f"[提示] 读取{label_cn}状态失败: {e}", level="warning")
                if not self._sleep_cancelable(2.0):
                    return "stopped"
                continue

            if isinstance(st, dict) and st.get("captchaBlocked"):
                return "captcha_9010"

            if isinstance(st, dict) and st.get("reason") == "not_media_card":
                event_bus.emit_log(f"[章节模式] 当前任务卡 #{card_index + 1} 为非视频/音频组件（如 PPT/文档/测验），自动切换处理方式...")
                return "no_media"

            if not isinstance(st, dict) or not st.get("ok"):
                no_media_ticks += 1
                if no_media_ticks > 8:
                    event_bus.emit_log(f"[提示] 未检测到可播放的{label_cn}组件，跳过本任务卡。", level="warning")
                    return "no_media"
                if not self._sleep_cancelable(1.5):
                    return "stopped"
                continue

            no_media_ticks = 0

            if st.get("finished"):
                event_bus.emit_log(f"[章节模式] {label_cn}任务点 #{card_index + 1} 已完成（耗时 {_fmt_sec(time.time() - vid_t0)}）")
                return "finished"

            # 检测到视频中跳出的随堂题目 -> 调用 AI 自动解答并提交
            quiz = st.get("quiz")
            if isinstance(quiz, dict) and quiz.get("options"):
                last_shown_sec = -1
                stem = (quiz.get("stem") or "").strip()
                if stem == last_quiz_stem:
                    quiz_retries += 1
                else:
                    last_quiz_stem = stem
                    quiz_retries = 1

                if quiz_retries <= 3:
                    opts_text = "\n".join(o.get("text", "") for o in quiz["options"])
                    q_type = "多选题" if quiz.get("isMulti") else "单选题"
                    event_bus.emit_log(f"[视频弹题] 检测到视频弹窗题目（{q_type}），正在调用 AI 作答...")
                    self._emit_task_state(
                        True,
                        stage="video_quiz",
                        stage_label="[章节模式] AI 正在思考视频弹窗题目...",
                        mode="chapter",
                        started_at=cruise_start,
                    )
                    try:
                        cfg = load_config()
                        qt0 = time.time()
                        ans_dict = run_ai_inference(
                            [{"id": "1", "type": q_type, "text": f"{stem}\n{opts_text}"}],
                            cfg,
                            on_log=event_bus.emit_log,
                            should_stop=lambda: self._stop_requested,
                            cache_meta={"mode": "video_quiz", "url": self.bridge.get_url()},
                        )
                        q_elapsed = time.time() - qt0
                        first_val = ans_dict.get("1") or (next(iter(ans_dict.values())) if ans_dict else ["A"])
                        ans_list = first_val if isinstance(first_val, list) else [str(first_val)]
                        sub_raw = self.bridge.eval_js(
                            build_video_quiz_submit_js(card_index, [str(x) for x in ans_list]),
                            frame_id=None,
                        )
                        sub_obj = parse_js_json(sub_raw)
                        msg = sub_obj.get("message") if isinstance(sub_obj, dict) else str(sub_raw)
                        event_bus.emit_log(f"[视频弹题] {msg}（AI 思考 {_fmt_sec(q_elapsed)}）")
                    except Exception as e:
                        event_bus.emit_log(f"[视频弹题] AI 解答异常: {e}", level="warning")
                    if not self._sleep_cancelable(2.0):
                        return "stopped"
                    continue

            if st.get("ended"):
                event_bus.emit_log(f"[章节模式] {label_cn}播放结束，等待任务点状态同步...")
                self._sleep_cancelable(2.5)
                return "ended"

            cur_t = max(0.0, float(st.get("currentTime") or 0.0))
            dur_t = max(0.0, float(st.get("duration") or 0.0))
            is_paused = bool(st.get("paused"))
            rate = float(st.get("playbackRate") or 1.0)
            if rate <= 0.1 or rate > 16.0:
                rate = 1.0

            # 尚未识别到有效总时长 -> 保持较快探测直到视频元数据就绪；若连续多次仍无时长则退出防止死循环
            if dur_t <= 0:
                zero_dur_ticks += 1
                if zero_dur_ticks > 14:
                    event_bus.emit_log(f"[提示] {label_cn}组件长时间未加载出有效时长，自动退出视频等待以重新检测任务点。", level="warning")
                    return "no_media"
                last_shown_sec = -1
                _emit_video_progress(0.0, 0.0)
                if not self._sleep_cancelable(1.5):
                    return "stopped"
                continue
            zero_dur_ticks = 0

            # 刚触发 play() 或处于暂停/缓冲态 -> 更新当前实际时间并在 2s 后重新同步，不盲目空数
            if is_paused:
                last_real_cur = min(cur_t, dur_t)
                last_real_mono = time.monotonic()
                stall_ticks = 0
                real_sec = int(last_real_cur)
                if last_shown_sec < 0 or real_sec > last_shown_sec or (last_shown_sec - last_real_cur) >= 3.0:
                    last_shown_sec = real_sec
                    _emit_video_progress(last_real_cur, dur_t)
                if not self._sleep_cancelable(2.0):
                    return "stopped"
                continue

            # 已识别到视频时间且正在播放：先对比真实进度增量，识别后台卡死/降速，避免盲目走秒导致 10s 回跳
            anchor_mono = time.monotonic()
            anchor_cur = min(cur_t, dur_t)
            real_sec = int(anchor_cur)
            is_stalled = False
            interp_rate = rate
            target_sync_interval = video_sync_interval

            if last_real_cur >= 0.0:
                delta_w = anchor_mono - last_real_mono
                delta_v = anchor_cur - last_real_cur
                if delta_w >= 2.0:
                    if delta_v < 0.35:
                        stall_ticks += 1
                        is_stalled = True
                        interp_rate = 0.0
                        target_sync_interval = 3.0
                        if stall_ticks >= 2:
                            need_recover = True
                            if stall_ticks == 2 or stall_ticks % 5 == 0:
                                event_bus.emit_log(
                                    f"[章节模式] 检测到{label_cn}进度停滞在 {_fmt_mmss(anchor_cur)}，正在自动唤醒播放...",
                                    level="warning",
                                )
                    else:
                        stall_ticks = 0
                        observed_ratio = delta_v / max(0.2, delta_w * rate)
                        if observed_ratio < 0.75:
                            # 播放实际增速明显偏慢（如弱网缓冲/系统限频）：缩短同步周期并按真实速率插值，防止超前走秒后回跳
                            interp_rate = rate * max(0.0, min(1.0, observed_ratio))
                            target_sync_interval = 4.0
            else:
                # 首次确认正在播放：3 秒后先核验一次真实推进，再进入常规 10 秒同步节奏
                target_sync_interval = 3.0

            last_real_cur = anchor_cur
            last_real_mono = anchor_mono

            # 校准显示时间：仅在真实时间前进，或回退超过 3 秒（如手动拖动进度条）时回撤，忽略 1~2s 关键帧/音画重同步抖动
            if last_shown_sec < 0 or real_sec > last_shown_sec or (last_shown_sec - anchor_cur) >= 3.0:
                last_shown_sec = real_sec
                _emit_video_progress(anchor_cur, dur_t)

            # 卡死或有效增速极低时，直接等待下一次真实同步，不本地空数
            if is_stalled or interp_rate <= 0.05:
                if not self._sleep_cancelable(target_sync_interval):
                    return "stopped"
                continue

            # 距离视频结尾不足 sync_window 时提前同步，避免播完后空等
            rem_video = max(0.0, dur_t - anchor_cur)
            sync_window = min(target_sync_interval, max(1.5, rem_video / interp_rate + 0.8))
            next_sync_mono = anchor_mono + sync_window

            while not self._stop_requested:
                now_mono = time.monotonic()
                if now_mono >= next_sync_mono:
                    break
                est_cur = min(dur_t, anchor_cur + (now_mono - anchor_mono) * interp_rate)
                est_sec = int(est_cur)
                if est_sec > last_shown_sec:
                    last_shown_sec = est_sec
                    _emit_video_progress(est_cur, dur_t)
                if est_cur < dur_t:
                    next_tick_in = max(0.05, ((est_sec + 1.0) - est_cur) / interp_rate)
                else:
                    next_tick_in = 0.25
                step = min(0.25, next_tick_in, max(0.02, next_sync_mono - now_mono))
                if not self._sleep_cancelable(step):
                    return "stopped"
        return "stopped"
