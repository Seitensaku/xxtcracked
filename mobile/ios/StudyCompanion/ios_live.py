"""Use the Android EventBus telemetry relay for ActivityKit."""

import json

from android_bridge import _LiveUpdateTelemetryRelay
from core.paths import event_bus

_snapshot = None


def _receive(raw):
    global _snapshot
    state = json.loads(raw)
    # ActivityKit bounds the encoded payload. The Android capsule only renders the latest stage label.
    state["last_log"] = state.get("last_log", "")[:160]
    _snapshot = state


_relay = _LiveUpdateTelemetryRelay(_receive)
_relay.start()


def dispatch(request):
    operation = request["operation"]
    if operation == "live_url":
        event_bus.publish("url", {"url": request["arguments"][0]})
    elif operation == "live_account":
        event_bus.publish("account_state", {"switching": True})
        event_bus.publish("account_state", {"switching": False})
    return json.dumps(_snapshot, ensure_ascii=False)
