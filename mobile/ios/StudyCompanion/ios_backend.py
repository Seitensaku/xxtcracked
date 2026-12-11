"""JSON entry point for native iOS views, using the existing study and AI modules."""

import json

import ios_live


def dispatch(raw_request, browser=None):
    request = json.loads(raw_request)
    operation = request["operation"]
    if operation.startswith("live_"):
        return ios_live.dispatch(request)
    if operation == "console":
        from ios_console import handle

        return json.dumps(handle(request, browser), ensure_ascii=False)
    if operation.startswith("sign_"):
        from ios_sign import handle

        return json.dumps(handle(request), ensure_ascii=False)
    if operation.startswith("ai_"):
        return json.dumps(_ai_request(operation, request), ensure_ascii=False)

    import android_study_data as study

    cookie_data = json.dumps(request.get("cookies", []))
    if operation == "session":
        client = study._make_client(cookie_data)
        return json.dumps({"account": client.uid if client.is_logged_in() else None})

    args = request.get("arguments", [])
    handlers = {
        "courses": study.fetch_study_courses_json,
        "homeworks": study.fetch_study_homeworks_json,
        "inbox": study.fetch_study_inbox_json,
        "detail": study.fetch_study_course_detail_json,
        "detail_tab": study.fetch_study_course_tab_json,
    }
    if operation == "progress":
        return study.fetch_single_course_progress_json(cookie_data, *args, force_refresh=request["force"])
    return handlers[operation](cookie_data, *args)


def _ai_request(operation, request):
    from core.ai_engine import OPENAI_API_SPECS, _post_openai_chat, check_api_provider_status
    from urllib.error import HTTPError, URLError

    target = request["provider"]
    spec = OPENAI_API_SPECS[target]
    if operation == "ai_model_presets":
        default = spec["default_model"]
        return {"models": list(dict.fromkeys([default, *spec["presets"]])), "defaultModel": default}
    key = request["key"]
    model = (request.get("model") or "").strip() or spec["default_model"]
    if operation == "ai_status":
        result = check_api_provider_status(target, {spec["key_field"]: key, spec["model_field"]: model})
        if key:
            result["message"] = result["message"].replace(key, "••••")
        return result

    if operation != "ai_inference":
        raise ValueError("Unknown AI operation")
    try:
        payload = {"model": model, "messages": request["messages"]}
        content = _post_openai_chat(spec["chat_url"], payload, key, timeout_sec=45)
        return {"ok": bool(content), "content": content, "error": "" if content else "模型未返回内容"}
    except HTTPError as error:
        return {"ok": False, "error": f"模型请求失败（HTTP {error.code}）"}
    except (URLError, TimeoutError):
        return {"ok": False, "error": "无法连接模型，请检查网络后重试"}
