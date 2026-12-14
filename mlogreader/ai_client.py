"""Optional LLM API client (Gemini or OpenAI-compatible) using Python stdlib."""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional


@dataclass
class AIResponse:
    """Result from calling an external LLM API."""

    ok: bool
    provider: str
    content: str
    error: Optional[str] = None


def find_api_key_file() -> Path:
    """Return path to api_key.txt (next to .exe if frozen, else project root / CWD)."""
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "api_key.txt")
    candidates.append(Path.cwd() / "api_key.txt")
    candidates.append(Path(__file__).resolve().parent.parent / "api_key.txt")

    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]


def ensure_api_key_file() -> Path:
    """Ensure api_key.txt exists in the primary location so the user can easily find it."""
    target = (
        Path(sys.executable).resolve().parent / "api_key.txt"
        if getattr(sys, "frozen", False)
        else Path.cwd() / "api_key.txt"
    )
    if not target.exists():
        template = (
            "# Вставьте ваш API-ключ ниже после знака \"=\" (без кавычек и пробелов).\n"
            "# Если оставить поля порожніми / пустыми — программа работает 100% офлайн.\n\n"
            "GEMINI_API_KEY=\n"
            "# GEMINI_MODEL=gemini-3.5-flash-lite\n\n"
            "LLM_API_KEY=\n"
            "# LLM_API_BASE=https://api.openai.com/v1\n"
            "# LLM_MODEL=gpt-4o-mini\n"
        )
        try:
            target.write_text(template, encoding="utf-8")
        except OSError:
            pass
    return target


def _load_file_config() -> Dict[str, str]:
    """Read KEY=VALUE pairs from api_key.txt if present."""
    config: Dict[str, str] = {}
    key_file = find_api_key_file()
    if not key_file.is_file():
        return config

    try:
        for raw_line in key_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and v:
                config[k] = v
    except OSError:
        pass
    return config


def _get_setting(name: str, default: str = "") -> str:
    """Get setting from api_key.txt first, then environment variables."""
    file_cfg = _load_file_config()
    if name in file_cfg and file_cfg[name]:
        return file_cfg[name]
    return os.environ.get(name, "").strip() or default


def get_ai_configuration() -> dict:
    """Return current AI configuration status without exposing secret keys."""
    gemini_key = _get_setting("GEMINI_API_KEY")
    openai_key = _get_setting("LLM_API_KEY") or _get_setting("OPENAI_API_KEY")
    api_base = _get_setting("LLM_API_BASE")

    if gemini_key:
        gemini_model = _get_setting("GEMINI_MODEL", "gemini-3.5-flash-lite")
        return {
            "configured": True,
            "provider": "gemini",
            "model": gemini_model,
            "key_file": str(find_api_key_file()),
        }
    if openai_key:
        openai_model = _get_setting("LLM_MODEL", "gpt-4o-mini")
        return {
            "configured": True,
            "provider": "openai-compatible",
            "model": openai_model,
            "api_base": api_base or "https://api.openai.com/v1",
            "key_file": str(find_api_key_file()),
        }
    return {
        "configured": False,
        "provider": "offline",
        "model": None,
        "key_file": str(find_api_key_file()),
    }


def explain_with_ai(prompt: str, timeout_seconds: int = 30) -> AIResponse:
    """Send a single prompt to Gemini or an OpenAI-compatible endpoint."""
    return chat_with_ai([{"role": "user", "content": prompt}], timeout_seconds=timeout_seconds)


def chat_with_ai(messages: List[Dict[str, str]], timeout_seconds: int = 35) -> AIResponse:
    """Send a multi-turn conversation to Gemini or an OpenAI-compatible endpoint."""
    gemini_key = _get_setting("GEMINI_API_KEY")
    if gemini_key:
        return _call_gemini(messages, gemini_key, timeout_seconds)

    openai_key = _get_setting("LLM_API_KEY") or _get_setting("OPENAI_API_KEY")
    if openai_key:
        return _call_openai_compatible(messages, openai_key, timeout_seconds)

    key_file = find_api_key_file()
    return AIResponse(
        ok=False,
        provider="offline",
        content="",
        error=(
            f"API-ключ не задан. Вставьте GEMINI_API_KEY или LLM_API_KEY в файл {key_file.name} "
            "рядом с программой."
        ),
    )


GEMINI_FALLBACK_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.0-flash",
]


def _discover_gemini_models(api_key: str, timeout_seconds: int = 10) -> List[str]:
    """Query Gemini ListModels to find available generateContent models."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        models = []
        for m in body.get("models", []):
            methods = m.get("supportedGenerationMethods", [])
            name = m.get("name", "")
            if "generateContent" in methods and name.startswith("models/gemini"):
                models.append(name.split("/", 1)[1])
        return models
    except Exception:
        return []


def _to_gemini_payload(messages: List[Dict[str, str]]) -> dict:
    """Convert standard OpenAI-style messages into Gemini contents + systemInstruction."""
    system_parts = []
    contents = []
    for msg in messages:
        role = msg.get("role", "user")
        text = msg.get("content", "")
        if not text:
            continue
        if role == "system":
            system_parts.append({"text": text})
        else:
            gemini_role = "model" if role == "assistant" else "user"
            contents.append({"role": gemini_role, "parts": [{"text": text}]})

    payload: dict = {
        "contents": contents or [{"role": "user", "parts": [{"text": "Привет"}]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 1500},
    }
    if system_parts:
        payload["systemInstruction"] = {"parts": system_parts}
    return payload


def _call_gemini(messages: List[Dict[str, str]], api_key: str, timeout_seconds: int) -> AIResponse:
    preferred = _get_setting("GEMINI_MODEL", "gemini-3.5-flash-lite")
    candidates: List[str] = []
    for m in [preferred, *GEMINI_FALLBACK_MODELS]:
        if m and m not in candidates:
            candidates.append(m)

    payload = _to_gemini_payload(messages)
    last_resp: Optional[AIResponse] = None
    tried = set()

    def try_models(model_list: List[str]) -> Optional[AIResponse]:
        nonlocal last_resp
        for model in model_list:
            if model in tried:
                continue
            tried.add(model)
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            for attempt in range(2):
                resp = _post_json(
                    url,
                    payload,
                    headers={"Content-Type": "application/json"},
                    provider="gemini",
                    timeout=timeout_seconds,
                )
                if resp.ok:
                    return resp
                last_resp = resp
                if resp.error and any(code in resp.error for code in ("HTTP 503", "HTTP 429", "HTTP 500", "HTTP 502", "HTTP 504")):
                    if attempt == 0:
                        time.sleep(1.5)
                        continue
                    break
                if resp.error and "HTTP 404" in resp.error:
                    break
                return resp
        return None

    result = try_models(candidates)
    if result:
        return result

    discovered = _discover_gemini_models(api_key)
    if discovered:
        result = try_models(discovered[:5])
        if result:
            return result

    if last_resp and last_resp.error and any(c in last_resp.error for c in ("HTTP 503", "HTTP 429")):
        return AIResponse(
            ok=False,
            provider="gemini",
            content="",
            error=(
                "Серверы Gemini сейчас временно перегружены (ошибка 503/429 даже после повторов и запасных моделей).\n"
                "Подождите 10–20 секунд и попробуйте снова."
            ),
        )
    return last_resp or AIResponse(ok=False, provider="gemini", content="", error="Не удалось получить ответ от Gemini API.")


def _discover_openai_models(api_base: str, api_key: str, timeout_seconds: int = 10) -> List[str]:
    """Query OpenAI-compatible GET /models to find available model IDs."""
    url = f"{api_base}/models"
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {api_key}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        data = body.get("data", [])
        return [m["id"] for m in data if isinstance(m, dict) and m.get("id")]
    except Exception:
        return []


def _call_openai_compatible(messages: List[Dict[str, str]], api_key: str, timeout_seconds: int) -> AIResponse:
    api_base = _get_setting("LLM_API_BASE", "https://api.openai.com/v1").rstrip("/")
    preferred = _get_setting("LLM_MODEL", "gpt-4o-mini")
    url = f"{api_base}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }

    tried = set()
    last_resp: Optional[AIResponse] = None

    def try_models(models: List[str]) -> Optional[AIResponse]:
        nonlocal last_resp
        for model in models:
            if not model or model in tried:
                continue
            tried.add(model)
            payload = {
                "model": model,
                "messages": messages,
                "temperature": 0.2,
            }
            for attempt in range(2):
                resp = _post_json(url, payload, headers=headers, provider="openai-compatible", timeout=timeout_seconds)
                if resp.ok:
                    return resp
                last_resp = resp
                if resp.error and any(c in resp.error for c in ("HTTP 503", "HTTP 429", "HTTP 500", "HTTP 502", "HTTP 504")):
                    if attempt == 0:
                        time.sleep(1.5)
                        continue
                    break
                if resp.error and ("HTTP 404" in resp.error or "model_not_found" in resp.error):
                    break
                return resp
        return None

    result = try_models([preferred])
    if result:
        return result

    available = _discover_openai_models(api_base, api_key)
    if available:
        prioritized = sorted(
            available,
            key=lambda m: (0 if any(k in m.lower() for k in ("chat", "flash", "mini", "deepseek", "gpt")) else 1, m),
        )
        result = try_models(prioritized[:5])
        if result:
            return result

    if last_resp and last_resp.error and ("HTTP 404" in last_resp.error or "model_not_found" in last_resp.error) and available:
        sample = ", ".join(available[:10])
        return AIResponse(
            ok=False,
            provider="openai-compatible",
            content="",
            error=(
                f"Модель `{preferred}` недоступна на `{api_base}`.\n"
                f"Доступные модели: {sample}\n"
                "Укажите одну из них в `LLM_MODEL=` в файле `api_key.txt`."
            ),
        )

    return last_resp or AIResponse(ok=False, provider="openai-compatible", content="", error="Не удалось получить ответ от API.")


def _post_json(url: str, payload: dict, headers: dict, provider: str, timeout: int) -> AIResponse:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:300]
        return AIResponse(ok=False, provider=provider, content="", error=f"HTTP {exc.code}: {err_body}")
    except Exception as exc:
        return AIResponse(ok=False, provider=provider, content="", error=f"Ошибка сети: {exc}")

    if provider == "gemini":
        try:
            text = body["candidates"][0]["content"]["parts"][0]["text"]
            return AIResponse(ok=True, provider=provider, content=text.strip())
        except (KeyError, IndexError, TypeError):
            return AIResponse(ok=False, provider=provider, content="", error="Неожиданный ответ от Gemini API.")

    try:
        text = body["choices"][0]["message"]["content"]
        return AIResponse(ok=True, provider=provider, content=text.strip())
    except (KeyError, IndexError, TypeError):
        return AIResponse(ok=False, provider=provider, content="", error="Неожиданный ответ от OpenAI-совместимого API.")
