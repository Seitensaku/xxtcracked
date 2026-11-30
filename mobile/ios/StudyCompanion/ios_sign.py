"""Native iOS sign-in actions backed by the shared Chaoxing client."""

import base64
import re
import tempfile
import threading
from urllib.parse import parse_qs, urlparse

from core.ai_engine import OPENAI_API_SPECS, recognize_gesture_from_image
from core.config import append_sign_history, delete_sign_location, load_config, load_sign_history, upsert_sign_location
from core.paths import event_bus
from core.sign_engine import ChaoxingSignClient, gcj02_to_bd09, parse_lat_lon, wgs84_to_gcj02

_location_lock = threading.Lock()


def _coords(value):
    lat, lon = parse_lat_lon(value)
    if not (-90 <= float(lat) <= 90 and -180 <= float(lon) <= 180):
        raise ValueError("请输入有效的纬度和经度。")
    return lat, lon


def _qr_token(text, activity):
    parsed = urlparse(text.strip())
    host = parsed.hostname or ""
    if parsed.scheme not in ("https", "http") or not (host == "chaoxing.com" or host.endswith(".chaoxing.com")):
        raise ValueError("未识别到学习通签到二维码。")
    params = parse_qs(parsed.query)
    active_id = (params.get("activeId") or params.get("activePrimaryId") or [""])[0]
    if active_id and active_id != activity:
        raise ValueError("此二维码不属于当前签到。")
    token = (params.get("enc") or [""])[0]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", token):
        raise ValueError("未识别到有效的签到二维码。")
    return token


def _submit(request, client):
    active = request["activity"]
    aid, course, classroom = (active[key] for key in ("activeId", "courseId", "classId"))
    mode = active["signType"]
    if active.get("isFace") or mode not in ("general", "location", "gesture", "code", "qrcode"):
        raise ValueError("请使用学习通 App 完成此项签到。")
    location = request.get("location") or {}
    lat, lon = _coords(location["coords"]) if location.get("coords") else ("", "")
    address = location.get("name") or ""
    if (active.get("requireLocation") or mode == "location") and not lat:
        raise ValueError("此签到需要位置，请先选择位置。")
    if mode == "general":
        ok, message = client.sign_general(aid, course, classroom)
    elif mode == "location":
        ok, message = client.sign_location(aid, course, classroom, lat, lon, address)
    elif mode in ("gesture", "code"):
        value = request.get("input", "").strip()
        pattern = r"[1-9]{2,9}" if mode == "gesture" else r"[0-9]{4,8}"
        count = active.get("numberCount") or 0
        if not re.fullmatch(pattern, value) or (mode == "code" and count > 0 and len(value) != count):
            raise ValueError("请输入完整的手势或签到码。")
        result = client.sign_with_code(aid, course, classroom, value, lat=lat, lon=lon, address=address)
        ok, message = bool(result.get("ok")), str(result.get("message") or "")
    else:
        token = _qr_token(request.get("input", ""), aid)
        ok, message = client.sign_qrcode(aid, course, classroom, token, lat, lon, address)
    if ok:
        event_bus.publish("sign_result", {
            "ok": True, "mode": mode, "label": active["signTypeLabel"], "message": message,
        })
        append_sign_history(
            course_name=active["courseName"], sign_type=mode, sign_type_label=active["signTypeLabel"],
            class_name=active["className"], course_id=course, active_id=aid,
            username=client._uid, has_location=bool(lat), location_remark=location.get("remark", ""),
            location_name=address, message=message,
        )
    return {"ok": bool(ok), "message": message}


def _gesture(request):
    spec = OPENAI_API_SPECS.get(request.get("provider"))
    key = request.get("key")
    if not spec or not key:
        raise ValueError("请先配置支持图像的 API 引擎。")
    config = {
        "ai_provider": spec["provider_name"],
        spec["key_field"]: key,
        spec["model_field"]: request.get("model") or spec["default_model"],
    }
    image = request.get("image", "")
    with tempfile.TemporaryDirectory() as directory:
        path = f"{directory}/gesture.jpg"
        with open(path, "wb") as handle:
            handle.write(base64.b64decode(image, validate=True))
        return recognize_gesture_from_image(path, image, "image/jpeg", config,
                                            provider_override=spec["provider_name"])


def handle(request):
    operation = request["operation"]
    try:
        if operation == "sign_gesture":
            return {"ok": True, "gesture": _gesture(request)}
        if operation.startswith("sign_location_"):
            with _location_lock:
                if operation == "sign_location_save":
                    item = request["location"]
                    coords = ",".join(_coords(item["coords"]))
                    config = upsert_sign_location(item["id"], item["remark"], item["name"], coords)
                elif operation == "sign_location_delete":
                    config = delete_sign_location(request["location"]["id"])
                else:
                    config = load_config()
                return {"ok": True, "locations": config.get("sign_locations", [])}
        if operation == "sign_map_coordinates":
            lat, lon = _coords(request["input"])
            lat, lon = gcj02_to_bd09(*wgs84_to_gcj02(float(lat), float(lon)))
            return {"ok": True, "coords": f"{lat:.6f},{lon:.6f}"}
        client = ChaoxingSignClient(request.get("cookies", []))
        if operation == "sign_settings":
            history = [row for row in load_sign_history() if client.is_logged_in()
                       and row.get("username") == client._uid]
            return {"ok": True, "locations": load_config().get("sign_locations", []), "history": history}
        if not client.is_logged_in():
            raise ValueError("请先登录学习通再操作签到。")
        if operation == "sign_detect":
            return {"ok": True, **client.detect_all_active_signs()}
        if operation == "sign_submit":
            return _submit(request, client)
        return {"ok": False, "message": "未知签到操作。"}
    except Exception as error:
        message = str(error) or "签到操作失败。"
        if request.get("key"):
            message = message.replace(request["key"], "••••")
        return {"ok": False, "message": message}
