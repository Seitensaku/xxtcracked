"""AI inference engines (pure Python standard library).

Supports:
- DeepSeek API (HTTP)
- Account-authorized CLI interfaces: Antigravity (Gemini), Claude Code (Claude), Codex (ChatGPT)
"""

from __future__ import annotations

import base64
import json
import math
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .cli_manager import hidden_subprocess_kwargs, invoke_cli_prompt, resolve_cli_binary
from .config import (
    DEEPSEEK_PRESET_MODELS,
    DOUBAO_PRESET_MODELS,
    KIMI_PRESET_MODELS,
    QWEN_PRESET_MODELS,
    ZHIPU_PRESET_MODELS,
)
from .paths import QUESTION_CACHE_FILE

OPENAI_API_SPECS: dict[str, dict[str, Any]] = {
    "deepseek": {
        "provider_name": "DeepSeek API",
        "display_name": "DeepSeek API",
        "chat_url": "https://api.deepseek.com/chat/completions",
        "models_url": "https://api.deepseek.com/models",
        "key_field": "deepseek_api_key",
        "model_field": "deepseek_model",
        "effort_field": "deepseek_reasoning_effort",
        "default_model": "deepseek-chat",
        "thinking_mode": "deepseek",
        "presets": DEEPSEEK_PRESET_MODELS,
    },
    "qwen": {
        "provider_name": "千问 API",
        "display_name": "千问 API",
        "chat_url": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        "models_url": "https://dashscope.aliyuncs.com/compatible-mode/v1/models",
        "key_field": "qwen_api_key",
        "model_field": "qwen_model",
        "effort_field": "qwen_reasoning_effort",
        "default_model": "qwen-plus",
        "thinking_mode": "qwen",
        "presets": QWEN_PRESET_MODELS,
    },
    "zhipu": {
        "provider_name": "智谱 API",
        "display_name": "智谱 API",
        "chat_url": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "models_url": "https://open.bigmodel.cn/api/paas/v4/models",
        "key_field": "zhipu_api_key",
        "model_field": "zhipu_model",
        "effort_field": "zhipu_reasoning_effort",
        "default_model": "glm-4.5-flash",
        "thinking_mode": "thinking_obj",
        "presets": ZHIPU_PRESET_MODELS,
    },
    "doubao": {
        "provider_name": "豆包 API",
        "display_name": "豆包 API",
        "chat_url": "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
        "models_url": "https://ark.cn-beijing.volces.com/api/v3/models",
        "key_field": "doubao_api_key",
        "model_field": "doubao_model",
        "effort_field": "doubao_reasoning_effort",
        "default_model": "doubao-seed-1-6-flash-250615",
        "thinking_mode": "doubao",
        "presets": DOUBAO_PRESET_MODELS,
    },
    "kimi": {
        "provider_name": "Kimi API",
        "display_name": "Kimi API",
        "chat_url": "https://api.moonshot.cn/v1/chat/completions",
        "models_url": "https://api.moonshot.cn/v1/models",
        "key_field": "kimi_api_key",
        "model_field": "kimi_model",
        "effort_field": "kimi_reasoning_effort",
        "default_model": "kimi-k2.5",
        "thinking_mode": "thinking_obj",
        "presets": KIMI_PRESET_MODELS,
    },
    "custom": {
        "provider_name": "自定义 API",
        "display_name": "自定义 API",
        "chat_url": "",
        "models_url": "",
        "base_url_field": "custom_base_url",
        "key_field": "custom_api_key",
        "model_field": "custom_model",
        "effort_field": "custom_reasoning_effort",
        "default_model": "",
        "thinking_mode": "openai_compat",
        "presets": [],
    },
}

PROVIDER_TO_API_TARGET: dict[str, str] = {
    "DeepSeek API": "deepseek",
    "千问 API": "qwen",
    "Qwen API": "qwen",
    "通义千问 API": "qwen",
    "智谱 API": "zhipu",
    "Zhipu API": "zhipu",
    "智谱AI API": "zhipu",
    "豆包 API": "doubao",
    "Doubao API": "doubao",
    "Kimi API": "kimi",
    "Moonshot API": "kimi",
    "自定义 API": "custom",
    "Custom API": "custom",
}


def _resolve_openai_api_urls(target: str, config: dict[str, Any]) -> tuple[str, str]:
    """Resolve (chat_url, models_url) for built-in or OpenAI-compatible custom providers."""
    spec = OPENAI_API_SPECS[target]
    if target != "custom":
        return spec["chat_url"], spec["models_url"]
    raw_base = (config.get("custom_base_url") or "").strip().rstrip("/")
    if not raw_base:
        raise ValueError("未配置自定义 API 地址（Base URL），请先填写如 https://api.openai.com/v1")
    if not re.match(r"^https?://", raw_base, re.IGNORECASE):
        raw_base = "https://" + raw_base
    low = raw_base.lower()
    if low.endswith("/chat/completions"):
        chat_url = raw_base
        models_url = raw_base[: -len("/chat/completions")] + "/models"
        return chat_url, models_url
    parsed = urllib.parse.urlparse(raw_base)
    path = (parsed.path or "").rstrip("/")
    if not path:
        return f"{raw_base}/v1/chat/completions", f"{raw_base}/v1/models"
    return f"{raw_base}/chat/completions", f"{raw_base}/models"

_NON_CHAT_MODEL_MARKERS = (
    "embedding",
    "rerank",
    "whisper",
    "tts",
    "asr",
    "paraformer",
    "cosyvoice",
    "sambert",
    "wanx",
    "cogview",
    "cogvideo",
    "seedream",
    "seedance",
    "image-generation",
    "text-to-image",
    "audio-only",
)


def extract_json_object(content: str) -> dict[str, Any]:
    """Robustly extract a JSON object from model output without being fooled by math braces."""
    text = (content or "").strip()
    if not text:
        raise ValueError("模型返回内容为空")

    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text, re.IGNORECASE)
    if fence_match:
        candidate = fence_match.group(1).strip()
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass

    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    candidates: list[dict[str, Any]] = []
    pos = 0
    while True:
        idx = text.find("{", pos)
        if idx == -1:
            break
        try:
            obj, end = decoder.raw_decode(text, idx)
            if isinstance(obj, dict) and obj:
                candidates.append(obj)
            pos = end
        except json.JSONDecodeError:
            pos = idx + 1

    if candidates:
        for obj in reversed(candidates):
            if any(str(k).isdigit() for k in obj.keys()):
                return obj
        return candidates[-1]

    raise ValueError(f"未能从模型输出中提取有效 JSON：\n{text[:300]}")


def build_text_prompt(questions: list[dict[str, Any]], include_local_images: bool = True) -> str:
    lines = [
        "请分析并解答以下练习条目，严格只输出一个纯 JSON 对象，不要包含 Markdown 代码块标记或多余解释。",
        '格式示例：{"1": ["A"], "2": ["A", "C"], "3": ["对"], "4": ["第一空答案", "第二空答案"], "5": ["解：详细推导步骤...最终结果"]}',
        "规则：1. 单选题数组放1个选项字母；2. 多选题放多个选项字母；3. 判断题放[\"对\"]或[\"错\"]；4. 填空题按空的顺序放对应数量的简洁最终答案（不要写“解：”或推导步骤，不要用 $ 符号或 LaTeX 命令包裹，分数写如 -4/9、幂写如 e^6、坐标写如 (1,0)、乘法尽量省略 * 如 2xsin(x^4)，直接输出最简标准文本形式）；5. 计算题/简答题数组内放完整推导步骤与答案字符串。",
        "条目列表如下：",
    ]
    for q in questions:
        block = f"第 {q['id']} 项（类型：{q['type']}）：\n"
        if include_local_images and q.get("image") and q.get("hasFontSecret"):
            block += f"[本题页面启用了特殊显示字体，提取的文本已失真省略，请直接完整阅读本地题目截图作答: {q['image']}]"
        else:
            block += str(q["text"])
            if include_local_images and q.get("image"):
                block += f"\n[请读取本地图片文件获取完整题干与公式: {q['image']}]"
        lines.append(block)
    return "\n\n".join(lines)


def _build_deepseek_multimodal_content(questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": (
                "请分析并解答以下练习条目（包含附带的题目高清截图），严格只输出一个纯 JSON 对象，不要包含 Markdown 代码块标记或多余解释。\n"
                '格式示例：{"1": ["A"], "2": ["A", "C"], "3": ["对"], "4": ["第一空答案", "第二空答案"], "5": ["解：详细推导步骤...最终结果"]}\n'
                "规则：1. 单选题数组放1个选项字母；2. 多选题放多个选项字母；3. 判断题放[\"对\"]或[\"错\"]；4. 填空题按空的顺序放对应数量的简洁最终答案（不要写“解：”或推导步骤，不要用 $ 符号或 LaTeX 命令包裹，分数写如 -4/9、幂写如 e^6、坐标写如 (1,0)、乘法尽量省略 * 如 2xsin(x^4)，直接输出最简标准文本形式）；5. 计算题/简答题数组内放完整推导步骤与答案字符串。"
            ),
        }
    ]
    for q in questions:
        b64_data = q.get("image_b64")
        if not b64_data and q.get("image"):
            p = Path(q["image"])
            if p.exists():
                b64_data = base64.b64encode(p.read_bytes()).decode("ascii")

        if q.get("hasFontSecret") and b64_data:
            # 字体混淆题不附带乱码原文，避免干扰多模态视觉识别
            text_block = f"\n第 {q['id']} 项（类型：{q['type']}）：[本题文字经过网页字体混淆，请直接完整阅读下方题目截图中的题干与选项并作答]"
        else:
            text_block = f"\n第 {q['id']} 项（类型：{q['type']}）：\n{q['text']}"
        parts.append({"type": "text", "text": text_block})

        if b64_data:
            parts.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{b64_data}"},
                }
            )
    return parts


def _post_openai_chat(url: str, payload: dict[str, Any], api_key: str, timeout_sec: int) -> str:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        content = msg.get("content", "")
        if isinstance(content, list):
            parts = [
                str(p.get("text") or "")
                for p in content
                if isinstance(p, dict) and p.get("text")
            ]
            return "\n".join(parts)
        return str(content or "")


def _post_deepseek(payload: dict[str, Any], api_key: str, timeout_sec: int) -> str:
    return _post_openai_chat(OPENAI_API_SPECS["deepseek"]["chat_url"], payload, api_key, timeout_sec)


def _strip_optional_chat_params(payload: dict[str, Any]) -> dict[str, Any]:
    """Return a clean minimal OpenAI chat payload without optional thinking/response_format/temperature params."""
    stripped = dict(payload)
    for k in ("thinking", "reasoning_effort", "enable_thinking", "response_format", "temperature"):
        stripped.pop(k, None)
    return stripped


def _is_optional_param_http_error(code: int, err_body: str) -> bool:
    if code not in (400, 422):
        return False
    low = (err_body or "").lower()
    return any(
        k in low
        for k in (
            "thinking",
            "reasoning_effort",
            "enable_thinking",
            "response_format",
            "json_object",
            "temperature",
            "unsupported parameter",
            "unknown field",
            "extra_forbidden",
        )
    )


def _is_unsupported_vision_http_error(code: int, err_body: str) -> bool:
    if code not in (400, 422):
        return False
    low = (err_body or "").lower()
    return any(
        k in low
        for k in (
            "image_url",
            "multimodal",
            "vision",
            "unknown variant",
            "expected a string",
            "does not support image",
            "not support image",
            "不支持图片",
            "不支持图像",
            "content",
        )
    )


def _call_openai_api(
    target: str,
    questions: list[dict[str, Any]],
    config: dict[str, Any],
    on_log: Callable[[str], None] | None = None,
) -> str:
    spec = OPENAI_API_SPECS[target]
    disp = spec["display_name"]
    chat_url, _models_url = _resolve_openai_api_urls(target, config)
    api_key = (config.get(spec["key_field"]) or "").strip()
    if not api_key:
        raise ValueError(f"未配置 {disp} Key，请先在【账号与 AI 设置】中填写并保存。")
    model = (config.get(spec["model_field"]) or spec["default_model"]).strip()
    if not model:
        raise ValueError(f"未配置 {disp} 模型名称，请先在【账号与 AI 设置】中填写模型 ID。")
    effort = (config.get(spec["effort_field"]) or "").strip().lower()
    thinking_mode = spec["thinking_mode"]
    allow_vision = bool(config.get("custom_vision", True)) if target == "custom" else True
    has_images = allow_vision and any(q.get("image_b64") or q.get("image") for q in questions)

    def make_payload(user_content: Any) -> tuple[dict[str, Any], int]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": user_content}],
            "response_format": {"type": "json_object"},
        }
        model_low = model.lower()
        is_thinking_on = False
        if thinking_mode == "deepseek":
            if effort == "none":
                payload["reasoning_effort"] = "none"
                payload["thinking"] = {"type": "disabled"}
            elif effort in ("low", "medium", "high", "max"):
                payload["reasoning_effort"] = effort
                payload["thinking"] = {"type": "enabled"}
                is_thinking_on = True
            elif model_low == "deepseek-reasoner":
                is_thinking_on = True
        elif thinking_mode == "qwen":
            if effort == "none":
                payload["enable_thinking"] = False
            elif effort in ("low", "medium", "high", "max"):
                payload["enable_thinking"] = True
                is_thinking_on = True
            elif "qwq" in model_low or "thinking" in model_low:
                is_thinking_on = True
        elif thinking_mode == "doubao":
            if effort == "none":
                payload["thinking"] = {"type": "disabled"}
            elif effort in ("low", "medium", "high", "max"):
                payload["thinking"] = {"type": "enabled"}
                if effort in ("low", "medium", "high"):
                    payload["reasoning_effort"] = effort
                is_thinking_on = True
            elif "thinking" in model_low:
                is_thinking_on = True
        elif thinking_mode == "openai_compat":
            # 开源 OpenAI 兼容规范：仅在明确启用思考深度时附带标准 reasoning_effort，关闭时不附带专有字段
            if effort in ("low", "medium", "high", "max"):
                payload["reasoning_effort"] = "high" if effort == "max" else effort
                is_thinking_on = True
        else:
            # zhipu / kimi 等 OpenAI 兼容思考开关
            if effort == "none":
                payload["thinking"] = {"type": "disabled"}
            elif effort in ("low", "medium", "high", "max"):
                payload["thinking"] = {"type": "enabled"}
                is_thinking_on = True
            elif "thinking" in model_low or "z1" in model_low:
                is_thinking_on = True

        if not is_thinking_on and "kimi-k2.5" not in model_low:
            payload["temperature"] = 0.1
        return payload, (240 if is_thinking_on else 120)

    def _post_with_param_compat(payload: dict[str, Any], timeout_sec: int) -> str:
        try:
            return _post_openai_chat(chat_url, payload, api_key, timeout_sec)
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            if _is_optional_param_http_error(e.code, err_body) and not _is_unsupported_vision_http_error(e.code, err_body):
                minimal = _strip_optional_chat_params(payload)
                if minimal != payload:
                    try:
                        return _post_openai_chat(chat_url, minimal, api_key, timeout_sec)
                    except urllib.error.HTTPError as e2:
                        e2._neo_err_body = e2.read().decode("utf-8", errors="replace")  # type: ignore[attr-defined]
                        raise
            # Re-raise with captured error body attached for outer handler
            e._neo_err_body = err_body  # type: ignore[attr-defined]
            raise

    def _read_http_err(exc: urllib.error.HTTPError) -> str:
        cached = getattr(exc, "_neo_err_body", None)
        if isinstance(cached, str):
            return cached
        if isinstance(exc.__cause__, RuntimeError) and str(exc.__cause__):
            return str(exc.__cause__)
        try:
            return exc.read().decode("utf-8", errors="replace")
        except Exception:
            return str(exc)

    if has_images:
        mm_content = _build_deepseek_multimodal_content(questions)
        payload, timeout_sec = make_payload(mm_content)
        try:
            return _post_with_param_compat(payload, timeout_sec)
        except urllib.error.HTTPError as e:
            err_body = _read_http_err(e)
            if _is_unsupported_vision_http_error(e.code, err_body):
                if any(q.get("hasFontSecret") for q in questions):
                    raise RuntimeError(
                        f"当前模型 [{model}] 不支持识图，而本题包含字体混淆，纯文本读取为乱码，可能正确率极低。请切换支持多模态识图的模型后重试。"
                    ) from e
                if on_log:
                    on_log(f"[提示] 当前模型 [{model}] 不支持识图，可能正确率较低，已自动切换为纯文本推理。")
                text_payload, text_timeout = make_payload(build_text_prompt(questions, include_local_images=False))
                try:
                    return _post_with_param_compat(text_payload, text_timeout)
                except urllib.error.HTTPError as e2:
                    err2 = _read_http_err(e2)
                    raise RuntimeError(f"{disp} 请求失败 (HTTP {e2.code}): {err2[:400]}") from e2
            raise RuntimeError(f"{disp} 请求失败 (HTTP {e.code}): {err_body[:400]}") from e

    text_payload, text_timeout = make_payload(build_text_prompt(questions, include_local_images=False))
    try:
        return _post_with_param_compat(text_payload, text_timeout)
    except urllib.error.HTTPError as e:
        err_body = _read_http_err(e)
        raise RuntimeError(f"{disp} 请求失败 (HTTP {e.code}): {err_body[:400]}") from e


def _call_deepseek_api(
    questions: list[dict[str, Any]],
    config: dict[str, Any],
    on_log: Callable[[str], None] | None = None,
) -> str:
    return _call_openai_api("deepseek", questions, config, on_log=on_log)


def provider_needs_screenshots(config: dict[str, Any]) -> bool:
    if (config.get("ai_provider") or "").strip() == "自定义 API":
        return bool(config.get("custom_vision", True))
    return True


# 为避免多路并发触发上游限流或卡死，统一采用「全题本地缓存 + 严格逐批串行推理」：
# 第 1 批拿到答案并写入本地缓存后，再发送第 2 批，以此类推（整卷模式下仍支持边推边填）。
PROVIDER_CONCURRENCY_PROFILES: dict[str, dict[str, int]] = {
    "DeepSeek API": {"default": 1, "max": 1},
    "千问 API": {"default": 1, "max": 1},
    "智谱 API": {"default": 1, "max": 1},
    "豆包 API": {"default": 1, "max": 1},
    "Kimi API": {"default": 1, "max": 1},
    "自定义 API": {"default": 1, "max": 1},
    "Antigravity (Gemini)": {"default": 1, "max": 1},
    "Antigravity (agy)": {"default": 1, "max": 1},
    "Claude Code (Claude)": {"default": 1, "max": 1},
    "Claude Code (claude)": {"default": 1, "max": 1},
    "Codex (ChatGPT)": {"default": 1, "max": 1},
    "Codex (codex)": {"default": 1, "max": 1},
}

_HEAVY_QTYPE_KEYWORDS = (
    "简答",
    "计算",
    "论述",
    "问答",
    "材料",
    "阅读",
    "编程",
    "证明",
    "案例",
    "主观",
    "分析",
    "作文",
    "综合",
    "翻译",
    "应用",
)


def get_provider_concurrency(provider: str, config: dict[str, Any] | None = None) -> int:
    """Sequential batching always keeps at most 1 AI request in flight."""
    return 1


def _sanitize_question_for_cache(q: dict[str, Any]) -> dict[str, Any]:
    """Strip bulky base64 payloads while preserving full question text, metadata, and screenshot paths."""
    return {
        "id": str(q.get("id", "")),
        "type": str(q.get("type") or ""),
        "text": str(q.get("text") or ""),
        "image": str(q.get("image") or ""),
        "hasImg": bool(q.get("hasImg")),
        "hasFontSecret": bool(q.get("hasFontSecret")),
        "sig": str(q.get("sig") or ""),
    }


def save_question_cache(
    questions: list[dict[str, Any]],
    batches: list[list[dict[str, Any]]],
    answers: dict[str, Any] | None = None,
    meta: dict[str, Any] | None = None,
    cache_path: Path | None = None,
) -> Path:
    """Atomically persist all extracted questions, batch plan, and accumulated answers to local cache."""
    target = Path(cache_path) if cache_path is not None else QUESTION_CACHE_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    sanitized = [_sanitize_question_for_cache(q) for q in questions]
    payload: dict[str, Any] = {
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "meta": dict(meta or {}),
        "total_questions": len(sanitized),
        "total_batches": len(batches),
        "batch_ranges": [
            {
                "batch": idx + 1,
                "count": len(b),
                "range": _format_batch_range(b),
                "ids": [str(q.get("id", "")) for q in b],
            }
            for idx, b in enumerate(batches)
        ],
        "questions": sanitized,
        "answers": dict(answers or {}),
    }
    tmp = target.with_name(f".{target.name}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)
    return target


def load_question_cache(cache_path: Path | None = None) -> dict[str, Any]:
    """Read the most recent local question & answer cache if present."""
    target = Path(cache_path) if cache_path is not None else QUESTION_CACHE_FILE
    if not target.exists():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _is_heavy_thinking_config(config: dict[str, Any]) -> bool:
    provider = config.get("ai_provider", "DeepSeek API")
    api_target = PROVIDER_TO_API_TARGET.get(provider)
    if api_target:
        spec = OPENAI_API_SPECS[api_target]
        model = (config.get(spec["model_field"]) or "").strip().lower()
        ef = (config.get(spec["effort_field"]) or "").strip().lower()
        return ef in ("high", "max") or any(k in model for k in ("reasoner", "thinking", "qwq", "glm-z1"))
    if provider in ("Antigravity (Gemini)", "Antigravity (agy)"):
        ef = (config.get("agy_effort") or "").strip().lower()
        m = (config.get("agy_model") or "").strip().lower()
        return ef in ("high", "xhigh", "max", "ultra") or m.endswith(("-high", "-xhigh", "-max"))
    if provider in ("Claude Code (Claude)", "Claude Code (claude)"):
        ef = (config.get("claude_effort") or "").strip().lower()
        return ef in ("high", "max")
    if provider in ("Codex (ChatGPT)", "Codex (codex)"):
        ef = (config.get("codex_effort") or "").strip().lower()
        return ef in ("high", "xhigh", "max", "ultra")
    return False


def _estimate_question_weight(q: dict[str, Any]) -> float:
    """Estimate relative reasoning/token cost of a single question for smart batching."""
    qtype = str(q.get("type") or "").strip()
    if any(k in qtype for k in _HEAVY_QTYPE_KEYWORDS):
        w = 2.2
    elif "填空" in qtype:
        w = 1.3
    elif "多选" in qtype:
        w = 1.1
    elif "单选" in qtype or "判断" in qtype or "选词" in qtype:
        w = 1.0
    else:
        w = 1.2

    if q.get("image_b64") or q.get("image"):
        w += 0.8

    text_len = len(str(q.get("text") or ""))
    if text_len > 500:
        w += min(1.8, ((text_len - 500) / 500.0) * 0.35)
    return w


def split_questions_into_batches(
    questions: list[dict[str, Any]],
    config: dict[str, Any],
) -> list[list[dict[str, Any]]]:
    """Split a large exam into larger, evenly balanced batches to minimize CLI cold-start overhead."""
    if not questions:
        return []
    heavy_thinking = _is_heavy_thinking_config(config)
    # 智能分批上限：
    # - 标准/低中思考：每批最多 35 题 / 权重 40 / 最多 16 张图
    # - 高深度思考（high / max / reasoner / thinking）：每批最多 20 题 / 权重 22 / 最多 8 张图
    #   （例如 12 张字体混淆高清图会自动均匀拆分为 6+6，既降低手机后台断连风险又能边推边填）
    max_weight = 22.0 if heavy_thinking else 40.0
    max_items = 20 if heavy_thinking else 35
    max_images = 8 if heavy_thinking else 16

    weights = [_estimate_question_weight(q) for q in questions]
    has_img_flags = [bool(q.get("image_b64") or q.get("image")) for q in questions]
    total_w = sum(weights)
    total_imgs = sum(1 for flag in has_img_flags if flag)
    if len(questions) <= max_items and total_w <= max_weight and total_imgs <= max_images:
        return [list(questions)]

    # 先按上限估算最少批次数 k，再将总权重/图片数均匀分配到 k 批，避免出现“8+1”的畸形尾批
    k = max(
        math.ceil(len(questions) / max_items),
        math.ceil(total_w / max_weight),
        math.ceil(total_imgs / max_images) if total_imgs > 0 else 1,
    )
    target_w = total_w / k

    batches: list[list[dict[str, Any]]] = []
    cur_batch: list[dict[str, Any]] = []
    cur_weight = 0.0
    cur_imgs = 0

    for idx, (q, qw, q_has_img) in enumerate(zip(questions, weights, has_img_flags)):
        remaining_items = len(questions) - idx
        remaining_slots = k - len(batches)
        if cur_batch and remaining_slots > 1:
            slot_target_n = math.ceil((remaining_items + len(cur_batch)) / remaining_slots)
            over_hard = (
                len(cur_batch) >= max_items
                or (cur_weight + qw > max_weight)
                or (q_has_img and cur_imgs + 1 > max_images)
            )
            over_balanced = len(cur_batch) >= slot_target_n or (cur_weight + qw > target_w * 1.12 and cur_weight >= target_w * 0.72)
            # 仅当剩余题目足够填满剩余批次时才切分
            if (over_hard or over_balanced) and remaining_items >= remaining_slots:
                batches.append(cur_batch)
                cur_batch = [q]
                cur_weight = qw
                cur_imgs = 1 if q_has_img else 0
                continue
        cur_batch.append(q)
        cur_weight += qw
        if q_has_img:
            cur_imgs += 1

    if cur_batch:
        batches.append(cur_batch)
    return batches


def _is_fatal_ai_error(exc: BaseException) -> bool:
    """Detect permanent auth/config errors that should fail fast instead of retrying/splitting."""
    msg = str(exc or "").lower()
    if "未配置" in msg and "api" in msg and "key" in msg:
        return True
    fatal_markers = (
        "未配置 deepseek api key",
        "http 401",
        "http 402",
        "http 403",
        "invalid api key",
        "insufficient balance",
        "未检测到",
        "未知的 ai 引擎",
        "不支持识图，而本题包含字体混淆",
        "检测到错误程序",
    )
    return any(m in msg for m in fatal_markers)


def _is_rate_limit_error(exc: BaseException) -> bool:
    msg = str(exc or "").lower()
    return any(k in msg for k in ("http 429", "rate limit", "too many requests", "resource exhausted", "overloaded"))


def _is_transient_network_error(exc: BaseException) -> bool:
    """Detect mobile background/network drops (e.g. Errno 103, EOF, reset) worth retrying before splitting."""
    if isinstance(exc, urllib.error.HTTPError):
        return int(getattr(exc, "code", 0) or 0) in (502, 503, 504)
    if isinstance(
        exc,
        (
            ConnectionResetError,
            ConnectionAbortedError,
            BrokenPipeError,
            TimeoutError,
            urllib.error.URLError,
        ),
    ):
        return True
    msg = str(exc or "").lower()
    return any(
        k in msg
        for k in (
            "errno 103",
            "software caused connection abort",
            "connection reset",
            "unexpected_eof",
            "eof occurred",
            "remote end closed",
            "broken pipe",
            "timed out",
            "temporarily unavailable",
        )
    )


def _run_single_ai_call(
    questions: list[dict[str, Any]],
    config: dict[str, Any],
    on_log: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Execute one raw AI request for a single batch and parse its JSON response."""
    provider = config.get("ai_provider", "DeepSeek API")
    api_target = PROVIDER_TO_API_TARGET.get(provider)
    if api_target:
        content = _call_openai_api(api_target, questions, config, on_log=on_log)
    elif provider in ("Antigravity (Gemini)", "Antigravity (agy)"):
        prompt = build_text_prompt(questions, include_local_images=True)
        content = invoke_cli_prompt("agy", prompt, config, should_stop=should_stop)
    elif provider in ("Claude Code (Claude)", "Claude Code (claude)"):
        prompt = build_text_prompt(questions, include_local_images=True)
        content = invoke_cli_prompt("claude", prompt, config, should_stop=should_stop)
    elif provider in ("Codex (ChatGPT)", "Codex (codex)"):
        prompt = build_text_prompt(questions, include_local_images=True)
        img_paths = [str(q["image"]) for q in questions if q.get("image")]
        content = invoke_cli_prompt("codex", prompt, config, images=img_paths, should_stop=should_stop)
    else:
        raise ValueError(f"未知的 AI 引擎: {provider}")
    return extract_json_object(content)


def _format_batch_range(batch: list[dict[str, Any]]) -> str:
    if not batch:
        return ""
    first_id = str(batch[0].get("id", "?"))
    last_id = str(batch[-1].get("id", "?"))
    return f"第 {first_id} 题" if len(batch) == 1 else f"第 {first_id}~{last_id} 题"


def _run_batch_with_retry(
    batch: list[dict[str, Any]],
    config: dict[str, Any],
    batch_label: str,
    log_msg: Callable[[str], None],
    should_stop: Callable[[], bool] | None = None,
    depth: int = 0,
) -> dict[str, Any]:
    """Run one batch with 429 backoff, missing-ID补漏, and automatic binary-split fallback on timeout/error."""
    if should_stop and should_stop():
        return {}

    last_exc: BaseException | None = None
    max_attempts = 3
    for attempt in range(max_attempts):
        if should_stop and should_stop():
            return {}
        try:
            parsed = _run_single_ai_call(batch, config, on_log=log_msg, should_stop=should_stop)
            # 规范化 key 为字符串
            normalized: dict[str, Any] = {str(k): v for k, v in parsed.items()}

            # 补漏机制：若一批返回了部分答案但漏掉少数题号，自动只针对漏题补问 1 次
            if len(batch) > 1 and depth < 2 and not (should_stop and should_stop()):
                missing = [q for q in batch if str(q.get("id")) not in normalized]
                if 0 < len(missing) < len(batch):
                    log_msg(
                        f"  [补漏] {batch_label} 遗漏 {len(missing)} 题（{', '.join(str(m['id']) for m in missing)}），正在自动补问..."
                    )
                    try:
                        patch = _run_single_ai_call(missing, config, on_log=log_msg, should_stop=should_stop)
                        for k, v in patch.items():
                            normalized[str(k)] = v
                    except Exception as patch_err:
                        log_msg(f"  [补漏失败] {batch_label} 漏题补问未成功: {patch_err}")
            return normalized
        except Exception as exc:
            if should_stop and should_stop():
                return {}
            last_exc = exc
            if _is_fatal_ai_error(exc):
                raise
            if _is_rate_limit_error(exc) and attempt + 1 < max_attempts:
                wait_s = 2.5 * (attempt + 1)
                log_msg(f"  [限流退避] {batch_label} 触发频率限制，{wait_s:.1f}s 后重试...")
                if not _sleep_cancelable(wait_s, should_stop):
                    return {}
                continue
            if _is_transient_network_error(exc) and attempt + 1 < max_attempts:
                wait_s = 2.0 * (attempt + 1)
                log_msg(
                    f"  [网络重连] {batch_label} 遇到连接中断（{str(exc)[:80]}），{wait_s:.0f}s 后重试 ({attempt + 1}/{max_attempts - 1})..."
                )
                if not _sleep_cancelable(wait_s, should_stop):
                    return {}
                continue
            # JSON 截断或重试后仍异常 -> 跳出尝试二分降级
            break

    # 自动二分降级：把失败批次对半拆成两小批分别求解，彻底避免大题拖垮整批超时
    if len(batch) > 1 and depth < 4 and not (should_stop and should_stop()):
        mid = len(batch) // 2
        left, right = batch[:mid], batch[mid:]
        log_msg(
            f"  [降级拆分] {batch_label}（{_format_batch_range(batch)}）异常（{str(last_exc)[:90]}），"
            f"自动对半拆分为 {len(left)} + {len(right)} 题继续推理..."
        )
        merged: dict[str, Any] = {}
        merged.update(
            _run_batch_with_retry(
                left, config, f"{batch_label}-左半", log_msg, should_stop=should_stop, depth=depth + 1
            )
        )
        if not (should_stop and should_stop()):
            merged.update(
                _run_batch_with_retry(
                    right, config, f"{batch_label}-右半", log_msg, should_stop=should_stop, depth=depth + 1
                )
            )
        if merged:
            return merged

    if last_exc is not None:
        raise last_exc
    return {}


def _order_answers_for_questions(
    questions: list[dict[str, Any]],
    raw_answers: dict[str, Any],
) -> dict[str, Any]:
    """Order answer dict strictly by original question sequence so filling never jumps around."""
    ordered: dict[str, Any] = {}
    for q in questions:
        qid = str(q.get("id"))
        if qid in raw_answers:
            ordered[qid] = raw_answers[qid]
    for k, v in raw_answers.items():
        ks = str(k)
        if ks not in ordered:
            ordered[ks] = v
    return ordered


def _sleep_cancelable(seconds: float, should_stop: Callable[[], bool] | None) -> bool:
    """Cancelable sleep helper; returns False if stop was requested."""
    if seconds <= 0:
        return not (should_stop and should_stop())
    end = time.time() + seconds
    while time.time() < end:
        if should_stop and should_stop():
            return False
        time.sleep(min(0.1, max(0.0, end - time.time())))
    return not (should_stop and should_stop())


def run_ai_inference(
    questions: list[dict[str, Any]],
    config: dict[str, Any],
    on_log: Callable[[str], None] | None = None,
    on_progress: Callable[[int, int, int, int], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    on_batch_ready: Callable[[int, int, list[dict[str, Any]], dict[str, Any]], None] | None = None,
    cache_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Cache all questions locally first, then run strictly sequential batch-by-batch AI inference."""
    if not questions:
        return {}
    provider = config.get("ai_provider", "DeepSeek API")

    def log_msg(msg: str) -> None:
        if on_log:
            on_log(msg)

    api_target = PROVIDER_TO_API_TARGET.get(provider)

    img_cnt = sum(1 for q in questions if q.get("image_b64") or q.get("image"))
    img_part = f"，附图: {img_cnt} 张" if img_cnt > 0 else ""
    detail = ""
    if provider in ("Antigravity (Gemini)", "Antigravity (agy)"):
        m = (config.get("agy_model") or "").strip() or "默认"
        ef = (config.get("agy_effort") or "").strip() or "默认"
        detail = f"（模型: {m}，思考深度: {ef}{img_part}）"
    elif provider in ("Claude Code (Claude)", "Claude Code (claude)"):
        m = (config.get("claude_model") or "").strip() or "默认"
        ef = (config.get("claude_effort") or "").strip() or "默认"
        detail = f"（模型: {m}，思考深度: {ef}{img_part}）"
    elif provider in ("Codex (ChatGPT)", "Codex (codex)"):
        m = (config.get("codex_model") or "").strip() or "默认"
        ef = (config.get("codex_effort") or "").strip() or "默认"
        detail = f"（模型: {m}，思考深度: {ef}{img_part}）"
    elif api_target:
        spec = OPENAI_API_SPECS[api_target]
        m = (config.get(spec["model_field"]) or spec["default_model"]).strip()
        ef = (config.get(spec["effort_field"]) or "").strip() or "默认"
        detail = f"（模型: {m}，思考深度: {ef}{img_part}）"

    batches = split_questions_into_batches(questions, config)
    total_batches = len(batches)
    total_questions = len(questions)
    size_summary = "+".join(str(len(b)) for b in batches)
    cache_info: dict[str, Any] = {**(cache_meta or {}), "provider": provider}

    # 1. 开始推理前一次性将全部题目写入本地缓存（data/question_cache.json）
    try:
        cached_path = save_question_cache(questions, batches, answers={}, meta=cache_info)
        if total_batches > 1:
            log_msg(
                f"已将全部 {total_questions} 道题目写入本地缓存（{cached_path.name}），拆分为 {total_batches} 批（{size_summary}）按顺序逐批发送给 AI。"
            )
        else:
            log_msg(f"已将全部 {total_questions} 道题目写入本地缓存（{cached_path.name}）。")
    except Exception as cache_err:
        log_msg(f"[提示] 写入本地题目缓存失败（不影响继续作答）: {cache_err}")

    start_t = time.time()

    # 小中卷子（仅 1 批）：直接单次调用，完成后更新本地缓存答案
    if total_batches == 1:
        log_msg(f"正在调用 [{provider}]{detail} 进行分析，共 {total_questions} 题...")
        parsed = _run_batch_with_retry(
            batches[0], config, "第 1/1 批", log_msg, should_stop=should_stop, depth=0
        )
        ordered = _order_answers_for_questions(batches[0], parsed)
        if ordered:
            try:
                save_question_cache(questions, batches, answers=ordered, meta=cache_info)
            except Exception:
                pass
        if on_batch_ready and ordered and not (should_stop and should_stop()):
            on_batch_ready(0, 1, batches[0], ordered)
        if on_progress:
            on_progress(1, 1, len(ordered), total_questions)
        elapsed = time.time() - start_t
        log_msg(f"[{provider}] 推理完成，耗时 {elapsed:.1f}s")
        return ordered

    # 2. 多批大卷：严格逐批顺序发送（第 1 批返回答案并落盘后再发第 2 批，彻底避免并发限流与卡死）
    log_msg(
        f"开始逐批调用 [{provider}]{detail}：共 {total_questions} 题 → 分为 {total_batches} 批（{size_summary}，严格逐批串行，每批返回答案后再发下一批）..."
    )

    merged_answers: dict[str, Any] = {}
    batch_errors: list[tuple[str, BaseException]] = []
    done_batches = 0
    done_questions = 0

    for idx, batch in enumerate(batches):
        if should_stop and should_stop():
            break
        label = f"第 {idx + 1}/{total_batches} 批"
        rng = _format_batch_range(batch)
        log_msg(f"  [逐批发送] 正在发送 {label}（{rng}，共 {len(batch)} 题）给 [{provider}]...")
        bt0 = time.time()
        try:
            res = _run_batch_with_retry(
                batch, config, label, log_msg, should_stop=should_stop, depth=0
            )
            if should_stop and should_stop():
                break
            b_elapsed = time.time() - bt0
            part = _order_answers_for_questions(batch, res)
            merged_answers.update(part)
            done_batches += 1
            done_questions += len(batch)

            ordered_snapshot = _order_answers_for_questions(questions, merged_answers)
            try:
                save_question_cache(questions, batches, answers=ordered_snapshot, meta=cache_info)
            except Exception:
                pass

            if part:
                batch_ids = {str(q.get("id")) for q in batch}
                matched_cnt = sum(1 for k in part if str(k) in batch_ids)
                log_msg(
                    f"  [批次完成] {label}（{rng}，共 {matched_cnt}/{len(batch)} 题）耗时 {b_elapsed:.1f}s，已同步到本地缓存"
                )
            if on_batch_ready and part and not (should_stop and should_stop()):
                on_batch_ready(idx, total_batches, batch, part)
            if on_progress:
                on_progress(done_batches, total_batches, done_questions, total_questions)
        except Exception as exc:
            if should_stop and should_stop():
                break
            if _is_fatal_ai_error(exc):
                raise
            batch_errors.append((label, exc))
            done_batches += 1
            log_msg(f"  [批次失败] {label}（{rng}）未能获得答案: {exc}")
            if on_progress:
                on_progress(done_batches, total_batches, done_questions, total_questions)

    elapsed = time.time() - start_t
    if should_stop and should_stop():
        return _order_answers_for_questions(questions, merged_answers)

    if not merged_answers and batch_errors:
        first_lbl, first_exc = batch_errors[0]
        raise RuntimeError(f"所有批次均推理失败（{first_lbl}: {first_exc}）")

    ordered_all = _order_answers_for_questions(questions, merged_answers)
    if batch_errors:
        log_msg(
            f"[{provider}] 逐批推理结束（总耗时 {elapsed:.1f}s）：已获取 {len(ordered_all)}/{total_questions} 题答案，{len(batch_errors)} 批失败已跳过。"
        )
    else:
        log_msg(
            f"[{provider}] 逐批推理全部完成（共 {total_batches} 批，总耗时 {elapsed:.1f}s，共 {len(ordered_all)} 题）！"
        )
    return ordered_all


def recognize_gesture_from_image(
    image_path: str,
    image_b64: str,
    mime: str,
    config: dict[str, Any],
    provider_override: str = "",
    on_log: Callable[[str], None] | None = None,
) -> str:
    """Use the selected multimodal AI engine to recognize a 3x3 Chaoxing gesture sequence (1-9)."""
    provider = (provider_override or config.get("ai_provider") or "DeepSeek API").strip()

    def log_msg(msg: str) -> None:
        if on_log:
            on_log(msg)

    prompt_text = (
        "这是一张超星学习通【手势签到】的 3x3 九宫格图案照片或截图。\n"
        "九宫格点位编号严格固定为：\n"
        "1 2 3\n"
        "4 5 6\n"
        "7 8 9\n"
        "请仔细辨认图中手势连线的起点、方向箭头与经过的每一个圆点（按先后顺序，不能重复，通常是4~9个数字）。\n"
        '严格只输出一个纯 JSON 对象，不要输出任何额外解释，格式：{"gesture": "1235789"}'
    )
    log_msg(f"正在调用 [{provider}] 识别手势签到图案...")

    api_target = PROVIDER_TO_API_TARGET.get(provider)
    if api_target:
        spec = OPENAI_API_SPECS[api_target]
        disp = spec["display_name"]
        api_key = (config.get(spec["key_field"]) or "").strip()
        if not api_key:
            raise ValueError(f"请先在「账号与 AI 设置」填写 {disp} Key，或切换其他 AI 引擎。")
        model = (config.get(spec["model_field"]) or spec["default_model"]).strip()
        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt_text},
                        {"type": "image_url", "image_url": {"url": f"data:{mime or 'image/png'};base64,{image_b64}"}},
                    ],
                }
            ],
        }
        effort = (config.get(spec["effort_field"]) or "").strip().lower()
        if spec["thinking_mode"] == "deepseek" and effort in ("none", "low", "medium", "high", "max"):
            payload["reasoning_effort"] = effort
        try:
            content = _post_openai_chat(spec["chat_url"], payload, api_key, 120)
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            if _is_optional_param_http_error(e.code, err_body) and not _is_unsupported_vision_http_error(e.code, err_body):
                try:
                    content = _post_openai_chat(spec["chat_url"], _strip_optional_chat_params(payload), api_key, 120)
                except urllib.error.HTTPError as e2:
                    err2 = e2.read().decode("utf-8", errors="replace")
                    raise RuntimeError(
                        f"当前 {disp} 模型 [{model}] 识图失败（HTTP {e2.code}），可能不支持多模态图片输入，请切换支持识图的模型或 AI 引擎。详情: {err2[:200]}"
                    ) from e2
            else:
                raise RuntimeError(
                    f"当前 {disp} 模型 [{model}] 识图失败（HTTP {e.code}），可能不支持多模态图片输入，请切换支持识图的模型或 AI 引擎。详情: {err_body[:200]}"
                ) from e
    elif provider in ("Antigravity (Gemini)", "Antigravity (agy)"):
        full_prompt = f"{prompt_text}\n[请直接读取本地图片文件分析九宫格轨迹: {image_path}]"
        content = invoke_cli_prompt("agy", full_prompt, config)
    elif provider in ("Claude Code (Claude)", "Claude Code (claude)"):
        full_prompt = f"{prompt_text}\n[请直接读取本地图片文件分析九宫格轨迹: {image_path}]"
        content = invoke_cli_prompt("claude", full_prompt, config)
    elif provider in ("Codex (ChatGPT)", "Codex (codex)"):
        full_prompt = f"{prompt_text}\n[请结合附带图片分析九宫格轨迹: {image_path}]"
        content = invoke_cli_prompt("codex", full_prompt, config, images=[image_path])
    else:
        raise ValueError(f"未知的 AI 引擎: {provider}")

    raw_seq = ""
    try:
        obj = extract_json_object(content)
        raw_seq = str(obj.get("gesture") or obj.get("code") or obj.get("signCode") or "")
    except Exception:
        m = re.search(r"\b([1-9]{3,9})\b", content or "")
        if m:
            raw_seq = m.group(1)

    # Deduplicate while preserving order, keeping only digits 1-9
    digits: list[str] = []
    for ch in raw_seq:
        if "1" <= ch <= "9" and ch not in digits:
            digits.append(ch)
    seq = "".join(digits)
    if len(seq) < 3:
        raise ValueError(f"AI 未能从图片中识别出有效的九宫格手势序列（原始输出: {(content or '')[:120]}）")
    log_msg(f"[{provider}] 识别手势序列: {seq}")
    return seq


def _filter_chat_model_ids(raw_ids: list[str]) -> list[str]:
    cleaned = sorted({str(m or "").strip() for m in raw_ids if str(m or "").strip()})
    chat_like = [
        m for m in cleaned if not any(bad in m.lower() for bad in _NON_CHAT_MODEL_MARKERS)
    ]
    return chat_like or cleaned


def _fetch_openai_api_models(target: str, config: dict[str, Any], timeout_sec: int = 15) -> tuple[list[str], bool]:
    """Fetch models from an OpenAI-compatible API; falls back to chat probe + presets if /models is unavailable.

    Returns (models, used_presets_fallback).
    """
    spec = OPENAI_API_SPECS[target]
    disp = spec["display_name"]
    chat_url, models_url = _resolve_openai_api_urls(target, config)
    api_key = (config.get(spec["key_field"]) or "").strip()
    if not api_key:
        raise ValueError(f"请先填写 {disp} Key 再刷新模型列表。")

    req = urllib.request.Request(
        models_url,
        headers={"Authorization": f"Bearer {api_key}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        raw_list = data.get("data") if isinstance(data, dict) else data
        ids = [
            item.get("id", "").strip()
            for item in (raw_list or [])
            if isinstance(item, dict) and item.get("id")
        ]
        models = _filter_chat_model_ids(ids)
        if models:
            return models, False
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        if e.code in (401, 403):
            raise RuntimeError(f"HTTP {e.code}: {err_body[:200]}") from e
        if e.code not in (404, 405):
            raise RuntimeError(f"HTTP {e.code}: {err_body[:200]}") from e

    # /models 返回 404/405 或空列表时（例如部分智谱/火山方舟 Key 仅开通对话接口），用极简 1-token 对话探测鉴权
    probe_model = (config.get(spec["model_field"]) or spec["default_model"]).strip() or spec["default_model"]
    probe_payload: dict[str, Any] = {
        "model": probe_model,
        "messages": [{"role": "user", "content": "hi"}],
        "max_tokens": 1,
    }
    try:
        _post_openai_chat(chat_url, probe_payload, api_key, timeout_sec)
        presets = list(spec["presets"])
        if probe_model and probe_model not in presets:
            presets.insert(0, probe_model)
        return presets, True
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code}: {err_body[:200]}") from e


def fetch_available_models(target: str, config: dict[str, Any]) -> list[Any]:
    target = (target or "").strip().lower()
    if target in OPENAI_API_SPECS:
        models, _used_fb = _fetch_openai_api_models(target, config, timeout_sec=15)
        if not models:
            raise RuntimeError("接口未返回任何可用模型。")
        return models

    if target == "agy":
        bin_path = resolve_cli_binary(
            config.get("agy_path", "agy"),
            "Antigravity (Gemini)",
            source=config.get("agy_source", "auto"),
            target_hint="agy",
        )
        result = subprocess.run(
            [bin_path, "models"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            **hidden_subprocess_kwargs(),
        )
        output = (result.stdout or "").strip()
        if result.returncode != 0 and not output:
            raise RuntimeError((result.stderr or "").strip() or f"agy models 退出码 {result.returncode}")
        items: list[tuple[str, str]] = []
        for line in output.splitlines():
            line = line.strip()
            if not line or line.lower().startswith("fetching"):
                continue
            if "\t" in line:
                mid, label = line.split("\t", 1)
                mid, label = mid.strip(), label.strip()
            else:
                parts = line.split(None, 1)
                mid = parts[0].strip()
                label = parts[1].strip() if len(parts) > 1 else mid
            if mid:
                items.append((mid, label))
        if not items:
            raise RuntimeError("未解析到可用 agy 模型，请确认已登录 agy。")
        return items

    raise ValueError(f"不支持的模型拉取目标: {target}")


def pick_preferred_api_model(
    target: str,
    models: list[str],
    current_model: str = "",
    prefer_flash: bool = True,
) -> str:
    """Pick the best model for any OpenAI-compatible API provider, prioritizing flash/default models."""
    spec = OPENAI_API_SPECS.get(target, OPENAI_API_SPECS["deepseek"])
    default_model = spec["default_model"]
    clean = [str(m or "").strip() for m in (models or []) if str(m or "").strip()]
    cur = (current_model or "").strip()
    if not clean:
        return cur or default_model
    if prefer_flash:
        if target == "deepseek":
            for m in clean:
                if m.lower() == "deepseek-flash":
                    return m
        for m in clean:
            if "flash" in m.lower():
                return m
    if cur and cur in clean:
        return cur
    if default_model in clean:
        return default_model
    for m in clean:
        if "flash" in m.lower():
            return m
    return clean[0]


def pick_preferred_deepseek_model(models: list[str], current_model: str = "", prefer_flash: bool = True) -> str:
    return pick_preferred_api_model("deepseek", models, current_model, prefer_flash=prefer_flash)


def check_api_provider_status(target: str, config: dict[str, Any], timeout_sec: int = 10) -> dict[str, Any]:
    """Verify connectivity and fetch available models for any OpenAI-compatible API provider."""
    target = (target or "deepseek").strip().lower()
    if target not in OPENAI_API_SPECS:
        return {
            "ok": False,
            "connected": False,
            "message": f"不支持的 API 引擎: {target}",
            "models": [],
            "recommended_model": "",
        }
    spec = OPENAI_API_SPECS[target]
    disp = spec["display_name"]
    api_key = (config.get(spec["key_field"]) or "").strip()
    if not api_key:
        return {
            "ok": False,
            "connected": False,
            "message": "未填写 API Key（输入后将自动检测连接并拉取模型）",
            "models": [],
            "recommended_model": "",
        }
    try:
        models, used_fb = _fetch_openai_api_models(target, config, timeout_sec=timeout_sec)
    except RuntimeError as e:
        raw_msg = str(e)
        if "HTTP 401" in raw_msg or "HTTP 403" in raw_msg:
            code = "401" if "HTTP 401" in raw_msg else "403"
            msg = f"API Key 无效或无权限（HTTP {code}）"
        else:
            msg = f"{disp} 连接失败：{raw_msg[:140]}"
        return {
            "ok": False,
            "connected": False,
            "message": msg,
            "models": [],
            "recommended_model": "",
        }
    except Exception as e:
        return {
            "ok": False,
            "connected": False,
            "message": f"无法连接 {disp}：{e}",
            "models": [],
            "recommended_model": "",
        }

    if not models:
        return {
            "ok": False,
            "connected": False,
            "message": "连接成功但未返回可用模型列表",
            "models": [],
            "recommended_model": "",
        }
    rec = pick_preferred_api_model(
        target,
        models,
        config.get(spec["model_field"], ""),
        prefer_flash=(target == "deepseek"),
    )
    msg = (
        f"连接正常 · 已载入 {len(models)} 个预设模型"
        if used_fb
        else f"连接正常 · 已拉取 {len(models)} 个可用模型"
    )
    return {
        "ok": True,
        "connected": True,
        "message": msg,
        "models": models,
        "recommended_model": rec,
    }


def check_deepseek_status(config: dict[str, Any], timeout_sec: int = 10) -> dict[str, Any]:
    """Verify DeepSeek API connectivity and fetch available models in one lightweight request."""
    return check_api_provider_status("deepseek", config, timeout_sec=timeout_sec)
