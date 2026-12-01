"""Meta Llama API client (OpenAI-compatible endpoint), stdlib only.

Env vars:
  LLAMA_API_KEY   - required for LLM mode
  LLAMA_BASE_URL  - default https://api.meta.ai/v1 (Meta Model API)
  LLAMA_MODEL     - default muse-spark-1.3
If the key is missing or the call fails, callers fall back to rules and
lower confidence (the system never pretends the LLM answered).
"""
import json
import os
import re
import urllib.request
import urllib.error

_ENV = os.path.join(os.path.dirname(__file__), "..", ".env")
if os.path.exists(_ENV):  # minimal .env loader (KEY=value lines)
    for _line in open(_ENV, encoding="utf-8"):
        _k, _, _v = _line.strip().partition("=")
        if _k and not _k.startswith("#") and _v.strip():
            os.environ.setdefault(_k.strip(), _v.strip().strip('"'))

BASE_URL = os.environ.get("LLAMA_BASE_URL", "https://api.meta.ai/v1").rstrip("/")
MODEL = os.environ.get("LLAMA_MODEL", "muse-spark-1.3")


class LLMError(Exception):
    pass


def available() -> bool:
    return bool(os.environ.get("LLAMA_API_KEY"))


DAILY_LIMIT = int(os.environ.get("LLM_DAILY_LIMIT", "0"))  # 0 = unlimited (public deploy sets it)
_usage = {"day": None, "count": 0}


def _consume_quota():
    import datetime
    today = datetime.date.today().isoformat()
    if _usage["day"] != today:
        _usage.update(day=today, count=0)
    if DAILY_LIMIT and _usage["count"] >= DAILY_LIMIT:
        raise LLMError(f"daily LLM quota ({DAILY_LIMIT}) reached on this public demo")
    _usage["count"] += 1


def chat_json(system: str, user: str, timeout: int = 30) -> dict:
    key = os.environ.get("LLAMA_API_KEY")
    if not key:
        raise LLMError("LLAMA_API_KEY not set")
    _consume_quota()
    body = {
        "model": MODEL,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    req = urllib.request.Request(
        BASE_URL + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "Accept": "application/json", "User-Agent": "student-support-desk-agent/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:200]
        raise LLMError(f"LLM call failed: HTTP {e.code} at {BASE_URL} model={MODEL}: {body}") from e
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        raise LLMError(f"LLM call failed: {e}") from e

    text = None
    if "choices" in data:  # OpenAI-compatible shape
        text = data["choices"][0]["message"]["content"]
    elif "completion_message" in data:  # native Llama API shape
        c = data["completion_message"]["content"]
        text = c.get("text") if isinstance(c, dict) else c
    if not text:
        raise LLMError(f"Unexpected LLM response: {str(data)[:200]}")
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise LLMError(f"LLM did not return JSON: {text[:200]}")
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError as e:
        raise LLMError(f"LLM returned invalid JSON: {text[:200]}") from e
