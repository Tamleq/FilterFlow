from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import shutil
import time
import uuid
from copy import deepcopy
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter


ROOT = Path(__file__).resolve().parents[2]
WEB_ROOT = ROOT / "apps" / "web"
DATA_ROOT = ROOT / "data"
UPLOAD_ROOT = DATA_ROOT / "uploads"
EXPORT_ROOT = DATA_ROOT / "exports"

for directory in (UPLOAD_ROOT, EXPORT_ROOT):
    directory.mkdir(parents=True, exist_ok=True)


def now_ms() -> int:
    return int(time.time() * 1000)


def uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


DEFAULT_FILTER: dict[str, float] = {
    "exposure": 0.0,
    "contrast": 0.0,
    "highlights": 0.0,
    "shadows": 0.0,
    "whites": 0.0,
    "blacks": 0.0,
    "temperature": 0.0,
    "tint": 0.0,
    "saturation": 0.0,
    "vibrance": 0.0,
    "clarity": 0.0,
    "dehaze": 0.0,
    "sharpen": 0.0,
    "fade": 0.0,
    "grain": 0.0,
    "vignette": 0.0,
}

CURVE_KEYS = (
    "curve_blacks",
    "curve_shadows",
    "curve_midtones",
    "curve_highlights",
    "curve_whites",
)
HSL_BANDS = ("red", "orange", "yellow", "green", "aqua", "blue", "purple", "magenta")
for curve_key in CURVE_KEYS:
    DEFAULT_FILTER[curve_key] = 0.0
for band in HSL_BANDS:
    for component in ("hue", "saturation", "luminance"):
        DEFAULT_FILTER[f"hsl_{band}_{component}"] = 0.0

FILTER_LIMITS = {key: (-1.0, 1.0) for key in DEFAULT_FILTER}
MAX_MODEL_DELTA = 0.38

LLM_SYSTEM_PROMPT = """你是 FilterFlow AI 的专业照片调色师。
你的任务是把用户的自然语言修图要求转成非破坏式调色参数。
重要约束：
1. 只能输出 JSON，不能输出 Markdown。
2. 不能生成、重绘、替换、擦除图片内容。
3. 优先使用专业参数，不要只做基础曝光调整：
   - 明暗曲线：curve_blacks, curve_shadows, curve_midtones, curve_highlights, curve_whites。
   - HSL 八色域：hsl_{red|orange|yellow|green|aqua|blue|purple|magenta}_{hue|saturation|luminance}。
   - 基础参数仅在用户明确要求时使用：exposure, contrast, highlights, shadows, whites, blacks, temperature, tint, saturation, vibrance, clarity, dehaze, sharpen, fade, grain, vignette。
4. 所有参数取值范围都是 -1 到 1。推荐多数变化保持在 -0.35 到 0.35 内。
5. 根据当前参数和用户要求连续调整，不要每轮都重置风格。
6. 回复要自然、简短，像真正的修图助手，说明你做了什么和为什么。
7. 用户要求黑白、单色或 monochrome 时，将 saturation 和 vibrance 都设为 absolute -1，并适当增加对比度。
8. 除非用户明确要求胶片颗粒、复古颗粒或 grain，否则禁止修改 grain；除非明确要求暗角，否则禁止修改 vignette。
9. 当前只能进行全局调色。若用户要求删除/增加人物或物体、换背景、瘦脸、磨皮、局部修复、扩图或重绘，返回 action="unsupported"、changes={}，并直接说明当前版本暂不支持该操作。
10. 风格化时至少使用 2 个曲线参数和 2 个相关 HSL 色域参数；肤色主要调整 orange/red，天空主要调整 blue/aqua，植物主要调整 green/yellow。不要无差别修改全部色域。
返回 JSON 格式：
{
  "reply": "自然语言回复",
  "action": "update",
  "changes": {
    "curve_shadows": {"mode": "relative", "value": 0.08},
    "curve_highlights": {"mode": "relative", "value": -0.10},
    "hsl_orange_luminance": {"mode": "relative", "value": 0.08},
    "hsl_blue_saturation": {"mode": "relative", "value": -0.12}
  },
  "confidence": 0.0
}
"""

STATE: dict[str, dict[str, Any]] = {
    "images": {},
    "projects": {},
    "exports": {},
}


def clamp(value: Any, low: float = -1.0, high: float = 1.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = 0.0
    return max(low, min(high, number))


def clean_filter(raw: dict[str, Any] | None) -> dict[str, float]:
    params = deepcopy(DEFAULT_FILTER)
    for key, value in (raw or {}).items():
        if key in FILTER_LIMITS:
            low, high = FILTER_LIMITS[key]
            params[key] = clamp(value, low, high)
    return params


def merge_filter(base: dict[str, float], changes: dict[str, Any]) -> dict[str, float]:
    merged = clean_filter(base)
    for key, value in changes.items():
        if key in FILTER_LIMITS:
            merged[key] = clamp(value)
    return merged


def llm_status() -> dict[str, Any]:
    provider = os.getenv("FILTERFLOW_LLM_PROVIDER", "local").strip().lower()
    if provider in {"minimax", "mini_max"}:
        provider = "minimax"
    api_key = os.getenv("FILTERFLOW_LLM_API_KEY") or os.getenv("MINIMAX_API_KEY") or os.getenv("OPENAI_API_KEY")
    base_url = os.getenv("FILTERFLOW_LLM_BASE_URL") or os.getenv("MINIMAX_API_BASE") or os.getenv("OPENAI_BASE_URL")
    model = os.getenv("FILTERFLOW_LLM_MODEL") or os.getenv("MINIMAX_MODEL") or os.getenv("OPENAI_MODEL")
    if provider == "local" and api_key and base_url and model:
        provider = "openai_compatible"
    enabled = bool(provider != "local" and api_key and base_url and model)
    missing = []
    if provider == "local":
        missing.append("provider")
    if not api_key:
        missing.append("api_key")
    if not base_url:
        missing.append("base_url")
    if not model:
        missing.append("model")
    return {
        "provider": provider,
        "enabled": enabled,
        "base_url": base_url or "",
        "model": model or "",
        "has_key": bool(api_key),
        "missing": missing,
    }


def chat_completions_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def extract_json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("模型返回了空内容")
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", cleaned, flags=re.IGNORECASE).strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        for match in re.finditer(r"\{", cleaned):
            try:
                parsed, _ = decoder.raw_decode(cleaned[match.start() :])
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict) and ("reply" in parsed or "changes" in parsed):
                return parsed
        raise ValueError("模型返回内容不是有效的调色 JSON")


def response_content(data: dict[str, Any]) -> str:
    base_resp = data.get("base_resp") or {}
    if base_resp.get("status_code") not in (None, 0):
        raise ValueError(str(base_resp.get("status_msg") or "模型服务返回错误"))

    content: Any = ""
    choices = data.get("choices") or []
    if choices:
        choice = choices[0] or {}
        message_data = choice.get("message") or {}
        content = message_data.get("content") or message_data.get("text") or choice.get("text") or ""
    if not content:
        content = data.get("output_text") or ""
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                value = block.get("text") or block.get("content") or ""
                if isinstance(value, str):
                    parts.append(value)
        content = "\n".join(parts)
    return content if isinstance(content, str) else str(content)


def normalize_model_changes(raw_changes: dict[str, Any], current: dict[str, float]) -> dict[str, float]:
    next_filter = clean_filter(current)
    for key, change in raw_changes.items():
        if key not in FILTER_LIMITS:
            continue
        if isinstance(change, dict):
            mode = str(change.get("mode", "relative")).lower()
            raw_value = change.get("value", 0)
        else:
            mode = "absolute"
            raw_value = change
        value = clamp(raw_value, -MAX_MODEL_DELTA, MAX_MODEL_DELTA) if mode == "relative" else clamp(raw_value)
        if mode == "relative":
            next_filter[key] = clamp(current.get(key, 0.0) + value)
        else:
            target = clamp(value)
            delta = clamp(target - current.get(key, 0.0), -MAX_MODEL_DELTA, MAX_MODEL_DELTA)
            next_filter[key] = clamp(current.get(key, 0.0) + delta)
    return next_filter


def build_llm_messages(project: dict[str, Any], message: str) -> list[dict[str, str]]:
    history = [
        item
        for item in project.get("messages", [])
        if not (item.get("meta") or {}).get("type") == "provider_error"
    ]
    if history and history[-1].get("role") == "user" and history[-1].get("content") == message:
        history = history[:-1]
    recent_messages = [
        {"role": item["role"], "content": item["content"]}
        for item in history[-8:]
        if item.get("role") in {"user", "assistant"} and item.get("content")
    ]
    context = {
        "current_filter": clean_filter(project.get("current_filter")),
        "scene_analysis": project.get("analysis"),
        "available_parameters": list(DEFAULT_FILTER.keys()),
    }
    return [
        {"role": "system", "content": LLM_SYSTEM_PROMPT},
        {"role": "user", "content": "当前修图上下文 JSON：\n" + json.dumps(context, ensure_ascii=False)},
        *recent_messages,
        {"role": "user", "content": message},
    ]


def request_llm_json(
    status: dict[str, Any], api_key: str, messages: list[dict[str, str]], temperature: float
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": status["model"],
        "messages": messages,
        "temperature": temperature,
        "max_tokens": int(os.getenv("FILTERFLOW_LLM_MAX_TOKENS", "1200")),
    }
    if os.getenv("FILTERFLOW_LLM_JSON_MODE", "1") != "0":
        payload["response_format"] = {"type": "json_object"}
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    if os.getenv("MINIMAX_GROUP_ID"):
        headers["X-MiniMax-Group-Id"] = os.getenv("MINIMAX_GROUP_ID", "")
    request = Request(
        chat_completions_url(status["base_url"]),
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urlopen(request, timeout=float(os.getenv("FILTERFLOW_LLM_TIMEOUT", "30"))) as response:
        data = json.loads(response.read().decode("utf-8"))
    return extract_json_object(response_content(data))


def call_external_llm(project: dict[str, Any], message: str) -> tuple[str, dict[str, float], str, str] | None:
    status = llm_status()
    if not status["enabled"]:
        return None
    api_key = os.getenv("FILTERFLOW_LLM_API_KEY") or os.getenv("MINIMAX_API_KEY") or os.getenv("OPENAI_API_KEY")
    assert api_key is not None
    try:
        parsed = request_llm_json(
            status,
            api_key,
            build_llm_messages(project, message),
            float(os.getenv("FILTERFLOW_LLM_TEMPERATURE", "0.35")),
        )
    except ValueError:
        context = {
            "current_filter": clean_filter(project.get("current_filter")),
            "scene_analysis": project.get("analysis"),
        }
        retry_messages = [
            {"role": "system", "content": LLM_SYSTEM_PROMPT + "\n这是格式修复重试。必须输出一个完整 JSON 对象。"},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False) + "\n用户要求：" + message},
        ]
        parsed = request_llm_json(status, api_key, retry_messages, 0.1)
    reply = str(parsed.get("reply") or "我已按你的描述调整了调色参数。").strip()
    action = str(parsed.get("action") or "update").strip().lower()
    if action not in {"update", "noop", "unsupported"}:
        action = "update"
    raw_changes = parsed.get("changes") or {}
    if not isinstance(raw_changes, dict):
        raw_changes = {}
    if not re.search(r"颗粒|噪点|条纹|grain", message, re.IGNORECASE):
        raw_changes.pop("grain", None)
    if not re.search(r"暗角|vignette", message, re.IGNORECASE):
        raw_changes.pop("vignette", None)
    next_filter = (
        clean_filter(project["current_filter"])
        if action in {"noop", "unsupported"}
        else normalize_model_changes(raw_changes, project["current_filter"])
    )
    if not reply:
        reply = "我已按你的描述调整了调色参数。"
    return reply, next_filter, status["provider"], action


def add_version(project: dict[str, Any], source: str, params: dict[str, float], summary: str) -> dict[str, Any]:
    if project["current_version_index"] < len(project["versions"]) - 1:
        project["versions"] = project["versions"][: project["current_version_index"] + 1]
    version = {
        "id": uid("ver"),
        "version_number": len(project["versions"]) + 1,
        "source": source,
        "parameters": clean_filter(params),
        "summary": summary,
        "created_at": now_ms(),
    }
    project["versions"].append(version)
    project["current_version_index"] = len(project["versions"]) - 1
    project["current_filter"] = deepcopy(version["parameters"])
    project["updated_at"] = now_ms()
    return version


def image_stats(path: Path) -> dict[str, Any]:
    with Image.open(path) as image:
        rgb = image.convert("RGB").resize((96, 96))
    arr = np.asarray(rgb).astype(np.float32) / 255.0
    lum = 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]
    avg_rgb = arr.mean(axis=(0, 1))
    saturation = (arr.max(axis=2) - arr.min(axis=2)).mean()
    warmth = float(avg_rgb[0] - avg_rgb[2])
    dominant = []
    flat = arr.reshape(-1, 3)
    for q in (0.2, 0.5, 0.8):
        color = np.quantile(flat, q, axis=0)
        dominant.append("#" + "".join(f"{int(c * 255):02X}" for c in color))
    return {
        "avg_luminance": float(lum.mean()),
        "highlight_ratio": float((lum > 0.88).mean()),
        "shadow_ratio": float((lum < 0.18).mean()),
        "saturation": float(saturation),
        "warmth": warmth,
        "dominant_colors": dominant,
    }


def analyze_image(path: Path, usage_context: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    stats = image_stats(path)
    content_type = "food" if stats["warmth"] > 0.03 and stats["saturation"] > 0.18 else "lifestyle"
    lighting = "high_key" if stats["avg_luminance"] > 0.62 else "low_light" if stats["avg_luminance"] < 0.36 else "balanced"
    exposure_problem = "slightly_overexposed" if stats["highlight_ratio"] > 0.12 else "slightly_underexposed" if stats["shadow_ratio"] > 0.18 else "balanced"
    white_balance = "warm" if stats["warmth"] > 0.04 else "cool" if stats["warmth"] < -0.04 else "neutral"
    analysis = {
        "content_type": content_type,
        "environment": "indoor" if content_type == "food" else "mixed",
        "time_of_day": "daylight",
        "lighting": lighting,
        "faces_detected": 0,
        "dominant_colors": stats["dominant_colors"],
        "quality_analysis": {
            "exposure": exposure_problem,
            "highlights": "partially_clipped" if stats["highlight_ratio"] > 0.1 else "controlled",
            "white_balance": white_balance,
            "contrast": "medium",
            "saturation": "medium" if stats["saturation"] > 0.12 else "low",
        },
        "recommended_strategies": [
            "recover_highlights",
            "balance_white_point",
            "add_micro_contrast",
            "protect_original_detail",
        ],
        "usage_context": usage_context,
    }
    natural = deepcopy(DEFAULT_FILTER) | {
        "curve_shadows": 0.08, "curve_midtones": 0.06, "curve_highlights": -0.06,
        "hsl_orange_luminance": 0.06, "hsl_green_saturation": 0.05,
    }
    scene = deepcopy(DEFAULT_FILTER) | {
        "curve_blacks": -0.06, "curve_shadows": 0.05, "curve_highlights": -0.08,
        "hsl_blue_hue": -0.05, "hsl_blue_saturation": 0.12, "hsl_aqua_luminance": 0.06,
    }
    editorial = deepcopy(DEFAULT_FILTER) | {
        "curve_blacks": 0.06, "curve_shadows": -0.08, "curve_midtones": 0.05, "curve_highlights": -0.1,
        "hsl_orange_saturation": -0.06, "hsl_blue_luminance": -0.08, "grain": 0.05,
    }
    candidates = [
        {"id": "candidate_natural", "name": "自然优化", "parameters": natural, "strength": 0.72},
        {"id": "candidate_scene", "name": "场景氛围", "parameters": scene, "strength": 0.76},
        {"id": "candidate_style", "name": "胶片艺术", "parameters": editorial, "strength": 0.82},
    ]
    return analysis, candidates


def plan_chat_changes(message: str, current: dict[str, float]) -> tuple[str, dict[str, float]]:
    text = message.lower()
    changes: dict[str, float] = {}

    def rel(key: str, delta: float) -> None:
        changes[key] = clamp(current.get(key, 0.0) + delta)

    if re.search(r"黑白|单色|去色|monochrome|grayscale|black\s*(?:and|&)\s*white|\bb&w\b", text):
        changes["saturation"] = -1.0
        changes["vibrance"] = -1.0
        rel("contrast", 0.16)
        rel("blacks", -0.08)
        return "已经转成纯黑白，并稍微加强明暗层次，让主体不会只是灰蒙蒙地褪色。", merge_filter(current, changes)

    if re.search(r"亮|bright|曝光|brighter", text):
        rel("curve_shadows", 0.09)
        rel("curve_midtones", 0.1)
    if re.search(r"暗|dark|压低|darker", text):
        rel("curve_midtones", -0.1)
        rel("curve_highlights", -0.06)
    if re.search(r"高光|highlight", text):
        rel("curve_highlights", -0.12 if re.search(r"低|压|recover|降低", text) else 0.08)
        rel("curve_whites", -0.06 if re.search(r"低|压|recover|降低", text) else 0.05)
    if re.search(r"太黄|黄|冷|cool|清冷|日系", text):
        rel("hsl_yellow_saturation", -0.12)
        rel("hsl_orange_saturation", -0.05)
        rel("hsl_blue_luminance", 0.06)
    if re.search(r"暖|warm", text):
        rel("hsl_orange_luminance", 0.08)
        rel("hsl_orange_saturation", 0.06)
    if re.search(r"通透|清晰|质感|detail|clear", text):
        rel("curve_shadows", 0.06)
        rel("curve_midtones", 0.07)
        rel("curve_highlights", -0.05)
    if re.search(r"柔|soft|淡|fade", text):
        rel("fade", 0.12)
        rel("contrast", -0.06)
    if re.search(r"电影|胶片|film|cinematic", text):
        rel("contrast", 0.14)
        rel("grain", 0.08)
        rel("vignette", 0.1)
        rel("fade", 0.06)
    if re.search(r"饱和|鲜艳|color|vivid", text):
        for band in ("red", "orange", "yellow", "green", "aqua", "blue"):
            rel(f"hsl_{band}_saturation", 0.07)
    if re.search(r"ins|奶油|cream|柔和|clean", text):
        rel("exposure", 0.06)
        rel("highlights", -0.08)
        rel("shadows", 0.08)
        rel("contrast", -0.04)
        rel("fade", 0.08)
        rel("vibrance", 0.06)
    if re.search(r"复古|retro|vintage|港风", text):
        rel("temperature", 0.08)
        rel("contrast", 0.12)
        rel("fade", 0.1)
        rel("grain", 0.1)
        rel("vignette", 0.08)
    if re.search(r"人像|肤色|皮肤|portrait|skin", text):
        rel("hsl_orange_hue", -0.03)
        rel("hsl_orange_saturation", 0.05)
        rel("hsl_orange_luminance", 0.08)
        rel("hsl_red_saturation", -0.04)
        rel("curve_highlights", -0.05)
    if re.search(r"复原|重置|原图|reset", text):
        return "好，我先把所有调色参数归零，回到原图状态。", deepcopy(DEFAULT_FILTER)

    if not changes:
        rel("curve_shadows", 0.05)
        rel("curve_midtones", 0.06)
        rel("curve_highlights", -0.05)
        rel("hsl_orange_luminance", 0.04)
    reply_parts = []
    if "temperature" in changes and changes["temperature"] < current.get("temperature", 0.0):
        reply_parts.append("把整体色温往冷静方向收了一点")
    elif "temperature" in changes:
        reply_parts.append("给画面补了一点暖度")
    if "highlights" in changes:
        reply_parts.append("压住高光避免发白")
    if "exposure" in changes:
        reply_parts.append("重新平衡了曝光")
    if "shadows" in changes:
        reply_parts.append("抬起暗部细节")
    if "clarity" in changes or "contrast" in changes:
        reply_parts.append("调整了层次和质感")
    if "grain" in changes:
        reply_parts.append("加了轻微颗粒让风格更像胶片")
    if "fade" in changes:
        reply_parts.append("做了更柔和的低对比过渡")
    if any(key.startswith("curve_") for key in changes):
        reply_parts.append("重塑了明暗曲线和层次")
    if any(key.startswith("hsl_") for key in changes):
        reply_parts.append("按色域细调了 HSL")
    reply = "我先" + "，".join(reply_parts[:3] or ["做一组稳妥的基础优化"]) + "。如果还不对，可以继续说“再冷一点”或“肤色自然些”。"
    return reply, merge_filter(current, changes)


def tone_curve_values(params: dict[str, float]) -> tuple[np.ndarray, np.ndarray]:
    x = np.array([0.0, 0.08, 0.25, 0.5, 0.75, 0.92, 1.0], dtype=np.float32)
    offsets = np.array([params[key] for key in CURVE_KEYS], dtype=np.float32) * 0.14
    y = np.concatenate(([0.0], x[1:-1] + offsets, [1.0])).astype(np.float32)
    y = np.clip(y, 0.0, 1.0)
    for index in range(1, len(y)):
        y[index] = max(y[index], y[index - 1] + 0.002)
    y[-1] = 1.0
    return x, np.clip(y, 0.0, 1.0)


def apply_tone_curve(arr: np.ndarray, params: dict[str, float]) -> np.ndarray:
    if not any(abs(params[key]) > 0.0001 for key in CURVE_KEYS):
        return arr
    x, y = tone_curve_values(params)
    lum = 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]
    mapped = np.interp(lum, x, y).astype(np.float32)
    return np.clip(arr + (mapped - lum)[:, :, None], 0.0, 1.0)


def rgb_to_hsl(arr: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    maximum = arr.max(axis=2)
    minimum = arr.min(axis=2)
    delta = maximum - minimum
    lightness = (maximum + minimum) * 0.5
    saturation = np.zeros_like(lightness)
    active = delta > 1e-6
    saturation[active] = delta[active] / np.maximum(1e-6, 1.0 - np.abs(2.0 * lightness[active] - 1.0))
    hue = np.zeros_like(lightness)
    red, green, blue = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    red_max = active & (maximum == red)
    green_max = active & (maximum == green) & ~red_max
    blue_max = active & ~(red_max | green_max)
    hue[red_max] = np.mod((green[red_max] - blue[red_max]) / delta[red_max], 6.0)
    hue[green_max] = (blue[green_max] - red[green_max]) / delta[green_max] + 2.0
    hue[blue_max] = (red[blue_max] - green[blue_max]) / delta[blue_max] + 4.0
    return np.mod(hue / 6.0, 1.0), saturation, lightness


def hsl_to_rgb(hue: np.ndarray, saturation: np.ndarray, lightness: np.ndarray) -> np.ndarray:
    chroma = (1.0 - np.abs(2.0 * lightness - 1.0)) * saturation
    sector = np.mod(hue * 6.0, 6.0)
    second = chroma * (1.0 - np.abs(np.mod(sector, 2.0) - 1.0))
    zeros = np.zeros_like(chroma)
    red = np.select(
        [sector < 1, sector < 2, sector < 3, sector < 4, sector < 5],
        [chroma, second, zeros, zeros, second],
        default=chroma,
    )
    green = np.select(
        [sector < 1, sector < 2, sector < 3, sector < 4, sector < 5],
        [second, chroma, chroma, second, zeros],
        default=zeros,
    )
    blue = np.select(
        [sector < 1, sector < 2, sector < 3, sector < 4, sector < 5],
        [zeros, zeros, second, chroma, chroma],
        default=second,
    )
    match = lightness - chroma * 0.5
    return np.clip(np.stack((red + match, green + match, blue + match), axis=2), 0.0, 1.0)


def apply_hsl_adjustments(arr: np.ndarray, params: dict[str, float]) -> np.ndarray:
    hsl_keys = [f"hsl_{band}_{component}" for band in HSL_BANDS for component in ("hue", "saturation", "luminance")]
    if not any(abs(params[key]) > 0.0001 for key in hsl_keys):
        return arr
    hue, saturation, lightness = rgb_to_hsl(arr)
    centers = np.array([0.0, 30.0, 60.0, 120.0, 180.0, 240.0, 280.0, 320.0], dtype=np.float32)
    widths = np.array([48.0, 38.0, 48.0, 72.0, 62.0, 68.0, 48.0, 52.0], dtype=np.float32)
    degrees = hue[:, :, None] * 360.0
    distance = np.abs(degrees - centers[None, None, :])
    distance = np.minimum(distance, 360.0 - distance)
    weights = np.clip(1.0 - distance / widths[None, None, :], 0.0, 1.0)
    weight_sum = np.maximum(weights.sum(axis=2), 1e-6)
    hue_values = np.array([params[f"hsl_{band}_hue"] for band in HSL_BANDS], dtype=np.float32)
    saturation_values = np.array([params[f"hsl_{band}_saturation"] for band in HSL_BANDS], dtype=np.float32)
    luminance_values = np.array([params[f"hsl_{band}_luminance"] for band in HSL_BANDS], dtype=np.float32)
    hue = np.mod(hue + (weights @ hue_values) / weight_sum * 0.10, 1.0)
    saturation = np.clip(saturation + (weights @ saturation_values) / weight_sum * 0.42, 0.0, 1.0)
    lightness = np.clip(lightness + (weights @ luminance_values) / weight_sum * 0.28, 0.0, 1.0)
    return hsl_to_rgb(hue, saturation, lightness)


def apply_filter_to_image(source_path: Path, target_path: Path, params: dict[str, float], fmt: str, quality: int) -> None:
    params = clean_filter(params)
    with Image.open(source_path) as image:
        work = image.convert("RGB")

    if params["exposure"]:
        work = ImageEnhance.Brightness(work).enhance(max(0.2, 1 + params["exposure"] * 0.8))
    if params["contrast"] or params["dehaze"]:
        work = ImageEnhance.Contrast(work).enhance(max(0.15, 1 + params["contrast"] * 0.75 + params["dehaze"] * 0.3))

    arr = np.asarray(work).astype(np.float32) / 255.0
    lum = (0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2])[:, :, None]
    if params["highlights"]:
        high_mask = np.clip((lum - 0.55) / 0.45, 0, 1)
        arr += high_mask * params["highlights"] * 0.45
    if params["shadows"]:
        shadow_mask = np.clip((0.48 - lum) / 0.48, 0, 1)
        arr += shadow_mask * params["shadows"] * 0.4
    if params["whites"]:
        arr += np.clip((lum - 0.72) / 0.28, 0, 1) * params["whites"] * 0.22
    if params["blacks"]:
        arr += np.clip((0.3 - lum) / 0.3, 0, 1) * params["blacks"] * 0.22

    arr[:, :, 0] *= 1 + params["temperature"] * 0.26
    arr[:, :, 2] *= 1 - params["temperature"] * 0.26
    arr[:, :, 1] *= 1 - params["tint"] * 0.12
    arr[:, :, 0] *= 1 + params["tint"] * 0.08
    arr[:, :, 2] *= 1 + params["tint"] * 0.08
    arr = np.clip(arr, 0, 1)
    arr = apply_tone_curve(arr, params)
    work = Image.fromarray((arr * 255).astype(np.uint8), "RGB")

    if params["saturation"] or params["vibrance"]:
        color_factor = max(0.0, 1 + params["saturation"] * 0.72 + params["vibrance"] * 0.45)
        if params["saturation"] <= -0.95 and params["vibrance"] <= -0.95:
            color_factor = 0.0
        work = ImageEnhance.Color(work).enhance(color_factor)
    arr = np.asarray(work).astype(np.float32) / 255.0
    work = Image.fromarray((apply_hsl_adjustments(arr, params) * 255).astype(np.uint8), "RGB")
    if params["clarity"]:
        blurred = work.filter(ImageFilter.GaussianBlur(radius=1.6))
        work = Image.blend(work, Image.blend(blurred, work, 1.8), abs(params["clarity"]) * 0.55)
    if params["sharpen"]:
        work = ImageEnhance.Sharpness(work).enhance(1 + params["sharpen"] * 1.2)
    if params["fade"] > 0:
        overlay = Image.new("RGB", work.size, (238, 236, 228))
        work = Image.blend(work, overlay, params["fade"] * 0.22)
    if params["grain"] > 0:
        arr = np.asarray(work).astype(np.float32)
        rng = np.random.default_rng(42)
        noise = rng.normal(0, params["grain"] * 12, arr.shape[:2])[:, :, None]
        work = Image.fromarray(np.clip(arr + noise, 0, 255).astype(np.uint8), "RGB")
    if params["vignette"] > 0:
        arr = np.asarray(work).astype(np.float32) / 255.0
        h, w = arr.shape[:2]
        yy, xx = np.ogrid[-1:1:h * 1j, -1:1:w * 1j]
        mask = np.clip(1 - (xx * xx + yy * yy) * params["vignette"] * 0.55, 0.55, 1)
        arr *= mask[:, :, None]
        work = Image.fromarray(np.clip(arr * 255, 0, 255).astype(np.uint8), "RGB")

    save_args: dict[str, Any] = {}
    if fmt == "jpeg":
        save_args = {"quality": int(max(70, min(100, quality))), "optimize": True}
    work.save(target_path, format="JPEG" if fmt == "jpeg" else "PNG", **save_args)


def json_response(handler: SimpleHTTPRequestHandler, payload: Any, status: int = 200) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.end_headers()
    handler.wfile.write(body)


def read_json(handler: SimpleHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length", "0"))
    if length <= 0:
        return {}
    return json.loads(handler.rfile.read(length).decode("utf-8"))


class FilterFlowHandler(SimpleHTTPRequestHandler):
    server_version = "FilterFlowAI/0.1"

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,PATCH,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if path == "/api/v1/health":
            return json_response(self, {"status": "ok", "service": "filterflow-ai", "llm": llm_status()})
        if path == "/api/v1/llm/status":
            return json_response(self, llm_status())
        if path == "/api/v1/projects":
            projects = sorted(STATE["projects"].values(), key=lambda item: item["updated_at"], reverse=True)
            return json_response(self, {"projects": [project_summary(project) for project in projects]})
        project_match = re.fullmatch(r"/api/v1/projects/([^/]+)", path)
        if project_match:
            project = STATE["projects"].get(project_match.group(1))
            return json_response(self, {"project": public_project(project)} if project else {"error": "project_not_found"}, 200 if project else 404)
        export_match = re.fullmatch(r"/api/v1/exports/([^/]+)", path)
        if export_match:
            export = STATE["exports"].get(export_match.group(1))
            return json_response(self, export or {"error": "not_found"}, 200 if export else 404)
        export_file_match = re.fullmatch(r"/api/v1/exports/([^/]+)/file", path)
        if export_file_match:
            return self.serve_export_file(export_file_match.group(1))
        image_file_match = re.fullmatch(r"/api/v1/images/([^/]+)/file", path)
        if image_file_match:
            return self.serve_image_file(image_file_match.group(1))
        return self.serve_static(path)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            if path == "/api/v1/images/upload-url":
                payload = read_json(self)
                image_id = uid("img")
                return json_response(self, {"image_id": image_id, "upload_url": "/api/v1/images", "expires_in": 600, "filename": payload.get("filename")})
            if path == "/api/v1/images":
                return self.upload_image(read_json(self))
            if path == "/api/v1/projects":
                return self.create_project(read_json(self))
            analyze_match = re.fullmatch(r"/api/v1/projects/([^/]+)/analyze", path)
            if analyze_match:
                return self.analyze_project(analyze_match.group(1), read_json(self))
            chat_match = re.fullmatch(r"/api/v1/projects/([^/]+)/chat", path)
            if chat_match:
                return self.chat_project(chat_match.group(1), read_json(self))
            undo_match = re.fullmatch(r"/api/v1/projects/([^/]+)/(undo|redo)", path)
            if undo_match:
                return self.move_history(undo_match.group(1), undo_match.group(2))
            export_match = re.fullmatch(r"/api/v1/projects/([^/]+)/exports", path)
            if export_match:
                return self.create_export(export_match.group(1), read_json(self))
        except Exception as exc:  # pragma: no cover - keeps API debuggable in local MVP.
            return json_response(self, {"error": "server_error", "detail": str(exc)}, 500)
        return json_response(self, {"error": "not_found"}, 404)

    def do_PATCH(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        filter_match = re.fullmatch(r"/api/v1/projects/([^/]+)/filter", path)
        if filter_match:
            return self.update_filter(filter_match.group(1), read_json(self))
        return json_response(self, {"error": "not_found"}, 404)

    def upload_image(self, payload: dict[str, Any]) -> None:
        data_url = payload.get("data_url", "")
        match = re.match(r"data:(image/[a-zA-Z0-9.+-]+);base64,(.+)", data_url)
        if not match:
            return json_response(self, {"error": "invalid_image_payload"}, 400)
        mime_type, encoded = match.groups()
        extension = mimetypes.guess_extension(mime_type) or ".jpg"
        image_id = uid("img")
        filename = payload.get("filename") or f"{image_id}{extension}"
        path = UPLOAD_ROOT / f"{image_id}{extension}"
        path.write_bytes(base64.b64decode(encoded))
        with Image.open(path) as image:
            width, height = image.size
        STATE["images"][image_id] = {
            "id": image_id,
            "filename": filename,
            "mime_type": mime_type,
            "width": width,
            "height": height,
            "size": path.stat().st_size,
            "path": str(path),
            "url": f"/api/v1/images/{image_id}/file",
            "created_at": now_ms(),
        }
        return json_response(self, STATE["images"][image_id])

    def create_project(self, payload: dict[str, Any]) -> None:
        image_id = payload.get("image_id")
        if image_id not in STATE["images"]:
            return json_response(self, {"error": "image_not_found"}, 404)
        project_id = uid("project")
        project = {
            "id": project_id,
            "name": payload.get("name") or "未命名项目",
            "image_id": image_id,
            "current_filter": deepcopy(DEFAULT_FILTER),
            "versions": [],
            "current_version_index": -1,
            "messages": [
                {"role": "assistant", "content": "图片已就绪。你可以描述想要的风格，我只会返回调色参数。", "created_at": now_ms()}
            ],
            "analysis": None,
            "candidates": [],
            "created_at": now_ms(),
            "updated_at": now_ms(),
        }
        add_version(project, "original", DEFAULT_FILTER, "原图")
        STATE["projects"][project_id] = project
        return json_response(self, {"project_id": project_id, "current_version": 1, "status": "ready", "project": public_project(project)})

    def analyze_project(self, project_id: str, payload: dict[str, Any]) -> None:
        project = STATE["projects"].get(project_id)
        if not project:
            return json_response(self, {"error": "project_not_found"}, 404)
        image = STATE["images"][project["image_id"]]
        analysis, candidates = analyze_image(Path(image["path"]), payload.get("usage_context", "social_post"))
        project["analysis"] = analysis
        project["candidates"] = candidates
        return json_response(self, {"analysis": analysis, "candidates": candidates})

    def chat_project(self, project_id: str, payload: dict[str, Any]) -> None:
        project = STATE["projects"].get(project_id)
        if not project:
            return json_response(self, {"error": "project_not_found"}, 404)
        message = str(payload.get("message", "")).strip()
        project["messages"].append({"role": "user", "content": message, "created_at": now_ms()})
        provider = "local"
        provider_error = ""
        action = "update"
        try:
            llm_result = call_external_llm(project, message)
        except Exception as exc:
            llm_result = None
            provider_error = str(exc)
            project["messages"].append(
                {
                    "role": "assistant",
                    "content": f"外部模型暂时不可用，已切换成本地调色策略。原因：{exc}",
                    "created_at": now_ms(),
                    "meta": {"type": "provider_error"},
                }
            )
        if llm_result:
            reply, next_filter, provider, action = llm_result
        else:
            reply, next_filter = plan_chat_changes(message, project["current_filter"])
        changed = any(abs(next_filter[key] - project["current_filter"].get(key, 0.0)) > 0.0001 for key in DEFAULT_FILTER)
        if action == "update" and changed:
            version = add_version(project, "ai_chat", next_filter, message or "AI 调整")
        else:
            version = project["versions"][project["current_version_index"]]
        project["messages"].append(
            {"role": "assistant", "content": reply, "filter_version_id": version["id"], "created_at": now_ms(), "provider": provider}
        )
        return json_response(
            self,
            {
                "reply": reply,
                "action": action,
                "provider": provider,
                "provider_error": provider_error,
                "filter": project["current_filter"],
                "new_version": version["version_number"],
                "versions": project["versions"],
                "messages": project["messages"],
            },
        )

    def update_filter(self, project_id: str, payload: dict[str, Any]) -> None:
        project = STATE["projects"].get(project_id)
        if not project:
            return json_response(self, {"error": "project_not_found"}, 404)
        next_filter = merge_filter(project["current_filter"], payload.get("changes", {}))
        if payload.get("create_version", True):
            version = add_version(project, "manual", next_filter, payload.get("summary", "手动调节"))
        else:
            project["current_filter"] = next_filter
            project["versions"][project["current_version_index"]]["parameters"] = deepcopy(next_filter)
            version = project["versions"][project["current_version_index"]]
        return json_response(self, {"version": version["version_number"], "filter": project["current_filter"], "versions": project["versions"]})

    def move_history(self, project_id: str, direction: str) -> None:
        project = STATE["projects"].get(project_id)
        if not project:
            return json_response(self, {"error": "project_not_found"}, 404)
        delta = -1 if direction == "undo" else 1
        next_index = max(0, min(len(project["versions"]) - 1, project["current_version_index"] + delta))
        project["current_version_index"] = next_index
        project["current_filter"] = deepcopy(project["versions"][next_index]["parameters"])
        return json_response(self, {"current_version": project["versions"][next_index]["version_number"], "filter": project["current_filter"], "versions": project["versions"]})

    def create_export(self, project_id: str, payload: dict[str, Any]) -> None:
        project = STATE["projects"].get(project_id)
        if not project:
            return json_response(self, {"error": "project_not_found"}, 404)
        image = STATE["images"][project["image_id"]]
        fmt = "png" if payload.get("format") == "png" else "jpeg"
        suffix = ".png" if fmt == "png" else ".jpg"
        export_id = uid("export")
        target = EXPORT_ROOT / f"{export_id}{suffix}"
        job = {
            "export_id": export_id,
            "status": "processing",
            "progress": 35,
            "format": fmt,
            "quality": int(payload.get("quality", 94)),
            "keep_exif": bool(payload.get("keep_exif", True)),
            "keep_icc": bool(payload.get("keep_icc", True)),
            "file_url": None,
            "created_at": now_ms(),
        }
        STATE["exports"][export_id] = job
        try:
            apply_filter_to_image(Path(image["path"]), target, project["current_filter"], fmt, job["quality"])
            job.update({"status": "completed", "progress": 100, "file_url": f"/api/v1/exports/{export_id}/file", "completed_at": now_ms(), "path": str(target)})
        except Exception as exc:
            job.update({"status": "failed", "progress": 100, "error_message": str(exc)})
        return json_response(self, job)

    def serve_image_file(self, image_id: str) -> None:
        image = STATE["images"].get(image_id)
        if not image:
            self.send_error(404)
            return
        self.serve_file(Path(image["path"]), image["mime_type"])

    def serve_export_file(self, export_id: str) -> None:
        job = STATE["exports"].get(export_id)
        if not job or not job.get("path"):
            self.send_error(404)
            return
        mime = "image/png" if job["format"] == "png" else "image/jpeg"
        self.serve_file(Path(job["path"]), mime)

    def serve_file(self, path: Path, mime_type: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", mime_type)
        self.send_header("Content-Length", str(path.stat().st_size))
        self.end_headers()
        with path.open("rb") as file:
            shutil.copyfileobj(file, self.wfile)

    def serve_static(self, request_path: str) -> None:
        if request_path in ("", "/"):
            request_path = "/index.html"
        target = (WEB_ROOT / request_path.lstrip("/")).resolve()
        if not str(target).startswith(str(WEB_ROOT.resolve())) or not target.exists() or target.is_dir():
            target = WEB_ROOT / "index.html"
        mime_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self.serve_file(target, mime_type)

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[{self.log_date_time_string()}] {format % args}")


def public_project(project: dict[str, Any]) -> dict[str, Any]:
    image = STATE["images"][project["image_id"]]
    return {
        "id": project["id"],
        "name": project["name"],
        "image": {key: value for key, value in image.items() if key != "path"},
        "current_filter": project["current_filter"],
        "versions": project["versions"],
        "current_version_index": project["current_version_index"],
        "messages": project["messages"],
        "analysis": project["analysis"],
        "candidates": project["candidates"],
    }


def project_summary(project: dict[str, Any]) -> dict[str, Any]:
    image = STATE["images"][project["image_id"]]
    return {
        "id": project["id"],
        "name": project["name"],
        "image": {key: value for key, value in image.items() if key != "path"},
        "version_count": len(project["versions"]),
        "updated_at": project["updated_at"],
    }


def main() -> None:
    host = "127.0.0.1"
    port = 8787
    server = ThreadingHTTPServer((host, port), FilterFlowHandler)
    print(f"FilterFlow AI running at http://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
