"""Portable paths, logging setup, and thread-safe SSE EventBus."""

from __future__ import annotations

import logging
import os
import queue
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

NEO_ROOT = Path(__file__).resolve().parent.parent
_USER_ROOT_ENV = (os.environ.get("XXTCRACKED_USER_ROOT") or "").strip()
USER_DATA_ROOT = Path(_USER_ROOT_ENV).resolve() if _USER_ROOT_ENV else NEO_ROOT
DATA_DIR = USER_DATA_ROOT / "data"
TOOLS_DIR = (USER_DATA_ROOT / "tools") if _USER_ROOT_ENV else (NEO_ROOT / "tools")
WEB_DIR = NEO_ROOT / "web"
PROFILE_DIR = DATA_DIR / "browser_profile"
IMG_DIR = DATA_DIR / "temp_imgs"
LOG_DIR = DATA_DIR / "logs"
LOG_FILE = LOG_DIR / "app.log"
LOG_MAX_BYTES = 2 * 1024 * 1024  # 2 MB unified ring log
QUESTION_CACHE_FILE = DATA_DIR / "question_cache.json"
SIGN_HISTORY_FILE = DATA_DIR / "sign_history.json"
CONFIG_FILE = USER_DATA_ROOT / "config.json"


def ensure_dirs() -> None:
    for d in (DATA_DIR, PROFILE_DIR, IMG_DIR, LOG_DIR):
        d.mkdir(parents=True, exist_ok=True)
    # Clean up legacy split log files so all logs live strictly in data/logs/app.log
    for legacy_name in ("android_runtime_full.log", "startup_diag.log"):
        legacy_file = LOG_DIR / legacy_name
        try:
            if legacy_file.is_file():
                legacy_file.unlink()
        except OSError:
            pass


ensure_dirs()


def _trim_log_bytes(raw: bytes, target_bytes: int) -> bytes:
    """Keep the newest UTF-8-safe complete lines within target_bytes."""
    if len(raw) <= target_bytes:
        return raw
    tail = raw[-target_bytes:]
    nl = tail.find(b"\n")
    if nl != -1 and nl + 1 < len(tail):
        return tail[nl + 1 :]
    # Single line longer than target_bytes: strip broken leading UTF-8 continuation bytes
    i = 0
    while i < len(tail) and (tail[i] & 0xC0) == 0x80:
        i += 1
    return tail[i:]


class CappedTailFileHandler(logging.FileHandler):
    """Append-mode log file handler that strictly caps file size at max_bytes (2 MB) by overwriting oldest front lines."""

    def __init__(self, filename: Path | str, max_bytes: int = LOG_MAX_BYTES, encoding: str = "utf-8") -> None:
        self.max_bytes = max(1024, int(max_bytes))
        self._trim_target = max(512, int(self.max_bytes * 0.90))
        path = Path(filename)
        if path.exists():
            try:
                raw = path.read_bytes()
                if len(raw) > self.max_bytes:
                    path.write_bytes(_trim_log_bytes(raw, self._trim_target))
            except OSError:
                pass
        super().__init__(str(path), mode="a", encoding=encoding)

    def emit(self, record: logging.LogRecord) -> None:
        super().emit(record)
        try:
            if Path(self.baseFilename).stat().st_size > self.max_bytes:
                self._truncate_tail()
        except Exception:
            pass

    def _truncate_tail(self) -> None:
        if self.stream is not None:
            try:
                self.stream.flush()
                self.stream.close()
            finally:
                self.stream = None
        path = Path(self.baseFilename)
        raw = path.read_bytes()
        if len(raw) > self.max_bytes:
            path.write_bytes(_trim_log_bytes(raw, self._trim_target))
        self.stream = self._open()


_log_handlers: list[logging.Handler] = [
    CappedTailFileHandler(LOG_FILE, max_bytes=LOG_MAX_BYTES, encoding="utf-8")
]
if sys.stdout is not None:
    _log_handlers.append(logging.StreamHandler(sys.stdout))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
    datefmt="%H:%M:%S",
    handlers=_log_handlers,
)
log = logging.getLogger("xxtcracked")


class EventBus:
    """Thread-safe pub/sub event bus for pushing real-time logs & state to HTML clients via SSE."""

    def __init__(self, max_logs: int = 500) -> None:
        self._lock = threading.Lock()
        self._subscribers: set[queue.Queue[dict[str, Any]]] = set()
        self._logs: deque[dict[str, Any]] = deque(maxlen=max_logs)
        self._seq = 0

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=256)
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def publish(self, event_type: str, data: dict[str, Any]) -> None:
        with self._lock:
            self._seq += 1
            payload = {
                "seq": self._seq,
                "type": event_type,
                "ts": time.strftime("%H:%M:%S"),
                "data": data,
            }
            if event_type == "log":
                self._logs.append(payload)
            subs = list(self._subscribers)

        for q in subs:
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except Exception:
                    pass

    def emit_log(self, message: str, level: str = "info") -> None:
        if level == "error":
            log.error(message)
        elif level == "warning":
            log.warning(message)
        else:
            log.info(message)
        self.publish("log", {"message": message, "level": level})

    def get_recent_logs(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._logs)

    def clear_logs(self) -> None:
        with self._lock:
            self._logs.clear()
        self.publish("logs_cleared", {})


event_bus = EventBus()
