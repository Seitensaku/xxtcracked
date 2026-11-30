"""iOS transport for the shared console and foreground solve pipeline."""

import base64
import json
import threading

from core import bridge as common_bridge
from core.ai_engine import OPENAI_API_SPECS
from core.paths import event_bus
from core.scripts import build_exam_submit_js, build_exam_submit_verify_js

_exam_submit = build_exam_submit_js()
_exam_verify = build_exam_submit_verify_js()


class WebKitBridge(common_bridge.BrowserBridge):
    platform_name = "ios_wkwebview"

    def __init__(self, call):
        self.call = call

    def _request(self, action, timeout=6, **params):
        return json.loads(self.call(json.dumps(dict(action=action, **params)), timeout))

    def is_available(self):
        try:
            return bool(self._request("available"))
        except (RuntimeError, TimeoutError):
            return False

    def get_url(self):
        try:
            return str(self._request("url") or "")
        except (RuntimeError, TimeoutError):
            return ""

    def list_frames(self):
        frames = self._request("frames")
        return [common_bridge.FrameInfo(**frame) for frame in frames]

    def eval_js(self, script, frame_id=None, timeout=15.0):
        return self._request("eval", timeout, script=script, frame=frame_id,
                             submitting=script == _exam_submit, verifying=script == _exam_verify)

    def capture_rect_png(self, x, y, width, height, vw=0.0, vh=0.0):
        data = self._request("snapshot", 10, rect=[x, y, width, height, vw, vh])
        return base64.b64decode(data) if data else None

    def stitch_pngs_vertically(self, png_slices):
        encoded = [base64.b64encode(item).decode("ascii") for item in png_slices]
        data = self._request("stitch", 10, images=encoded)
        return base64.b64decode(data) if data else None


class SolveTask(common_bridge.PipelineController):
    def __init__(self, bridge, mode, config):
        super().__init__(bridge)
        self._page_mode = mode
        self.api_config = config

    def _emit_task_state(self, running, *args, **kwargs):
        super()._emit_task_state(running, *args, **kwargs)
        if not running:
            self.api_config.clear()


_lock = threading.Lock()
_task = None
_owner = ""
_task_id = ""
_last_page = ""
_shared_inference = common_bridge.run_ai_inference


def _current_configuration():
    with _lock:
        return dict(_task.api_config) if _task else {}


def _run_inference(questions, config, on_log=None, **options):
    secrets = [config.get(spec["key_field"]) for spec in OPENAI_API_SPECS.values()]

    def redact(message):
        text = str(message)
        for secret in secrets:
            if secret:
                text = text.replace(secret, "••••")
        return text

    try:
        logger = (lambda message: on_log(redact(message))) if on_log else None
        return _shared_inference(questions, config, on_log=logger, **options)
    except Exception as error:
        raise RuntimeError(redact(error)) from None


# The shared controller reads its configuration from a module-level callable.
# Keep this substitution confined to the embedded iOS interpreter.
common_bridge.load_config = _current_configuration
common_bridge.run_ai_inference = _run_inference


def _status(page):
    with _lock:
        task = _task if page == _owner else None
        logs = event_bus.get_recent_logs() if page == _last_page else []
    state = task.get_task_state() if task else {"running": False}
    if task and task.is_running:
        state["running"] = True
    return {"ok": True, "task_state": state, "logs": logs}


def _detect(browser, hint):
    controller = common_bridge.PipelineController(WebKitBridge(browser))
    info = controller.detect_page_mode()
    return info if info.get("mode") != "other" else hint


def handle(request, browser):
    global _task, _owner, _task_id, _last_page

    path = request["path"]
    page = request["page"]
    if path == "/api/ios/events":
        return _status(page)
    if path == "/api/mode/detect":
        return {"ok": True, "page_mode": _detect(browser, request["hint"])}
    if path in ("/api/solve/start", "/api/chapter/start", "/api/exam/timed-submit"):
        timer_only = path == "/api/exam/timed-submit"
        provider = OPENAI_API_SPECS.get(request.get("target"))
        if not timer_only and (not provider or not request.get("key")):
            return {"ok": False, "error": "请先在「账号与 AI」配置 API Key。"}
        config = {
            "ai_provider": provider["provider_name"],
            provider["key_field"]: request["key"],
            provider["model_field"]: request.get("model") or provider["default_model"],
            provider["effort_field"]: request.get("effort") or "medium",
        } if provider else {}
        mode = _detect(browser, request["hint"])
        active = mode.get("mode")
        if active not in ("chapter", "homework", "exam") or (timer_only and active != "exam") or (
            path == "/api/chapter/start" and active != "chapter"
        ):
            return {"ok": False, "error": "请先进入章节测验、作业或考试的做题页面。"}
        delay = request.get("delay_minutes") if active == "exam" else None
        if (delay is not None and not (0.5 <= float(delay) <= 300)) or (timer_only and delay is None):
            return {"ok": False, "error": "请输入有效的交卷分钟数。"}
        task = SolveTask(WebKitBridge(browser), mode, config)
        with _lock:
            if _task and (_task.is_running or _task.api_config):
                return {"ok": False, "error": "上一个作答任务仍在结束，请稍后再试。"}
            _task, _owner, _last_page = task, page, page
            _task_id = request["task"]
            event_bus.clear_logs()
            if path == "/api/chapter/start":
                ok, message = task.start_chapter_auto(auto_submit_quiz=bool(request.get("auto_submit_quiz")))
            elif timer_only:
                ok, message = task.start_exam_timed_submit(delay)
            else:
                ok, message = task.start_solve(auto_submit=active == "homework" and bool(request.get("auto_submit")),
                                               auto_submit_delay_minutes=delay)
            if not ok:
                task.api_config.clear()
        return {"ok": ok, "message": message}
    if path == "/api/solve/stop":
        with _lock:
            if _task and _owner == page and _task_id == request.get("task"):
                _task.stop_solve()
        return {"ok": True}
    if path == "/api/solve/toggle_pause":
        with _lock:
            if _task and _owner == page:
                ok, message = _task.toggle_pause_solve()
                return {"ok": ok, "message": message}
        return {"ok": False, "error": "当前没有运行中的任务。"}
    if path == "/api/logs/clear":
        with _lock:
            if page == _last_page:
                event_bus.clear_logs()
        return {"ok": True}
    return {"ok": False, "error": "该功能暂未移植到 iOS。"}
