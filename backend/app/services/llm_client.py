"""
LLM Enhancement Layer for Meta2bAnalyst Agent
==============================================

Integrates external LLM (Kimi API) to enhance interpretation quality
while maintaining structured knowledge base as the ground truth.

Architecture:
- KB-driven interpretation (existing) provides structured facts
- LLM rewrites narrative for clarity, depth, and publication readiness
- LLM is only called when API key is available
- KB results are always included as structured data fields
"""
from __future__ import annotations

import json
import logging
import random
import time
import os
from contextvars import ContextVar
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ───────────────────────────────────────────────────────────────
# User attribution for billing (round 12)
# ───────────────────────────────────────────────────────────────

#: best-effort request-scoped username; agent routes set it around any
#: handler that can trigger LLM calls so llm_usage.jsonl can bill per user.
_llm_user_var: ContextVar[Optional[str]] = ContextVar("llm_user", default=None)


def set_llm_user(username: Optional[str]):
    return _llm_user_var.set(username)


def reset_llm_user(token) -> None:
    _llm_user_var.reset(token)

# ───────────────────────────────────────────────────────────────
# Usage aggregation + prompt guard (round 11, MetaboT borrow #4)
# ───────────────────────────────────────────────────────────────

#: mtime-cached aggregate of llm_usage.jsonl so request paths can quote real
#: measured averages without re-reading the file on every call.
_USAGE_CACHE: Dict[str, Any] = {"mtime": None, "summary": None}


def get_usage_summary() -> Dict[str, Any]:
    """Aggregate the llm_usage.jsonl metering log (mtime-cached).

    Returns ``{"total_calls", "total_tokens", "by_tag": {tag: {calls,
    total_tokens, avg_tokens, avg_elapsed_s}}, "updated"}``. An empty or
    missing log yields zeroed counters, never an error.
    """
    import os
    try:
        from app.config import settings
        path = os.path.join(getattr(settings, "LOG_DIR", "/app/logs"),
                            "llm_usage.jsonl")
        mtime = os.path.getmtime(path) if os.path.exists(path) else None
    except Exception:  # noqa: BLE001
        path, mtime = None, None
    if path is None or mtime is None:
        return {"total_calls": 0, "total_tokens": 0, "by_tag": {}, "updated": None}
    if _USAGE_CACHE["mtime"] == mtime and _USAGE_CACHE["summary"]:
        return _USAGE_CACHE["summary"]

    by_tag: Dict[str, Dict[str, float]] = {}
    total_calls = 0
    total_tokens = 0
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                total_calls += 1
                total_tokens += rec.get("total_tokens") or 0
                tag = rec.get("tag") or "(untagged)"
                agg = by_tag.setdefault(
                    tag, {"calls": 0, "total_tokens": 0.0, "elapsed_s": 0.0})
                agg["calls"] += 1
                agg["total_tokens"] += rec.get("total_tokens") or 0
                agg["elapsed_s"] += rec.get("elapsed_s") or 0
    except Exception as e:  # noqa: BLE001
        logger.warning("llm usage aggregation failed: %s", e)
        return {"total_calls": 0, "total_tokens": 0, "by_tag": {}, "updated": None}

    for agg in by_tag.values():
        calls = max(agg["calls"], 1)
        agg["avg_tokens"] = round(agg["total_tokens"] / calls)
        agg["avg_elapsed_s"] = round(agg["elapsed_s"] / calls, 1)
    summary = {
        "total_calls": total_calls,
        "total_tokens": total_tokens,
        "by_tag": by_tag,
        "updated": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(mtime)),
    }
    _USAGE_CACHE["mtime"] = mtime
    _USAGE_CACHE["summary"] = summary
    return summary


#: prompt-size guard (MetaboT's >6000-token rule): keep the serialized
#: results well inside the model context and hand the tail back as a note.
_PROMPT_MAX_CHARS = 24_000  # ~6k tokens


# ───────────────────────────────────────────────────────────────
# Per-user daily quota (delivery-design §5)
# ───────────────────────────────────────────────────────────────

def daily_quota_limit() -> int:
    """M2B_LLM_DAILY_QUOTA: max LLM calls per user (and per anonymous bucket)
    per calendar day. Default 20; 0 or a negative value disables the quota
    (unlimited). Protects shared-key deployments (the A-class intranet
    instance) from single-user overspend."""
    try:
        return int(os.getenv("M2B_LLM_DAILY_QUOTA", "20"))
    except ValueError:
        return 20


#: in-process counters keyed by (YYYY-MM-DD, user); lazily initialised from
#: llm_usage.jsonl so the quota survives restarts (the log is a volume).
_DAILY_COUNTERS: Dict[tuple, int] = {}
_DAILY_LOADED: set = set()


def _today_user_key() -> tuple:
    user = _llm_user_var.get() or "(anonymous)"
    return (time.strftime("%Y-%m-%d"), user)


def _load_today_counter(key: tuple) -> None:
    """Seed the counter for (date, user) from the metering log, once per key
    per process. Only records whose ts starts with the date prefix count."""
    if key in _DAILY_LOADED:
        return
    date_prefix, user = key
    count = 0
    try:
        from app.config import settings
        path = os.path.join(getattr(settings, "LOG_DIR", "/app/logs"),
                            "llm_usage.jsonl")
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line.startswith("{") or date_prefix not in line[:32]:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if str(rec.get("ts", "")).startswith(date_prefix) and \
                        (rec.get("user_id") or "(anonymous)") == user:
                    count += 1
    except FileNotFoundError:
        pass
    except Exception as e:  # noqa: BLE001
        logger.warning("daily quota counter init failed: %s", e)
    _DAILY_COUNTERS[key] = count
    _DAILY_LOADED.add(key)


def _consume_daily_quota() -> bool:
    """Reserve one LLM call for the current user today. Returns False when
    the daily quota is already exhausted (caller must degrade gracefully).
    Unlimited when M2B_LLM_DAILY_QUOTA <= 0."""
    limit = daily_quota_limit()
    if limit <= 0:
        return True
    key = _today_user_key()
    _load_today_counter(key)
    used = _DAILY_COUNTERS.get(key, 0)
    if used >= limit:
        return False
    _DAILY_COUNTERS[key] = used + 1
    return True


def quota_status() -> Dict[str, Any]:
    """Quota introspection for the current request user: limit, used today,
    remaining. Exposed so routes/UIs can warn before the user hits the cap."""
    limit = daily_quota_limit()
    if limit <= 0:
        return {"limit": None, "used": 0, "remaining": None}
    key = _today_user_key()
    _load_today_counter(key)
    used = _DAILY_COUNTERS.get(key, 0)
    return {"limit": limit, "used": used, "remaining": max(limit - used, 0)}


def _refund_daily_quota() -> None:
    """Give back the call ``_consume_daily_quota`` reserved when the request
    never reached the model (refused with 429, transport error): a refused
    attempt is not usage, and twenty of them must not lock the user out."""
    if daily_quota_limit() <= 0:
        return
    key = _today_user_key()
    _DAILY_COUNTERS[key] = max(0, _DAILY_COUNTERS.get(key, 0) - 1)


# ───────────────────────────────────────────────────────────────
# Failure reporting
# ───────────────────────────────────────────────────────────────

class LLMError(RuntimeError):
    """An LLM call failed in a way the caller may need to tell the user about.

    A plain ``RuntimeError`` subclass, so every existing ``except Exception``
    fallback keeps working.  ``detail`` is the provider's own error text
    (truncated, never the key), ``status`` the HTTP status, ``retry_after``
    the wait the provider asked for in seconds when it sent one, and
    ``attempts`` / ``waited`` how often and how long the client retried.
    """

    def __init__(self, message: str, *, status: Optional[int] = None,
                 detail: Optional[str] = None, retry_after: Optional[float] = None,
                 attempts: int = 0, waited: float = 0.0):
        super().__init__(message)
        self.status = status
        self.detail = detail
        self.retry_after = retry_after
        self.attempts = int(attempts)
        self.waited = float(waited)


class LLMRateLimited(LLMError):
    """HTTP 429 (or a 5xx) for the whole backoff schedule, or the cooldown
    that follows one."""


#: longest single wait; a provider asking for more than this is told to the
#: user instead of keeping the request open
_RETRY_WAIT_CAP = 120.0
_DEFAULT_RETRY_WAITS = (10.0, 30.0, 60.0)

#: monotonic time until which chat() refuses without a network call
_RATE_LIMITED_UNTIL = 0.0
_LAST_REFUSAL: Dict[str, Any] = {"status": None, "detail": None, "attempts": 0}
_COOLDOWN_CAP = 900.0


def rate_limit_cooldown() -> float:
    """``LLM_RATE_LIMIT_COOLDOWN``: seconds to stop asking a provider that
    refused every retry (default 60; 0 disables)."""
    try:
        return max(0.0, float(os.getenv("LLM_RATE_LIMIT_COOLDOWN", "60")))
    except ValueError:
        return 60.0


def rate_limit_status() -> Dict[str, Any]:
    """Is this process currently refusing LLM calls because the provider
    did, and for how long.  Read by routes that tell the user how to proceed."""
    left = _RATE_LIMITED_UNTIL - time.monotonic()
    return {"rate_limited": left > 0, "retry_in": round(left, 1) if left > 0 else 0.0,
            **_LAST_REFUSAL}


def _start_cooldown(retry_after: Optional[float]) -> None:
    """After an exhausted backoff the provider is still refusing; a longer
    ``Retry-After`` from it wins over the configured cooldown."""
    global _RATE_LIMITED_UNTIL
    seconds = min(max(rate_limit_cooldown(), retry_after or 0.0), _COOLDOWN_CAP)
    _RATE_LIMITED_UNTIL = time.monotonic() + seconds


def retry_waits() -> List[float]:
    """Seconds to wait between retries of an HTTP 429 / 5xx.

    ``LLM_RETRY_WAITS`` (comma-separated; default ``10,30,60``).  A shared key
    on a provider with a per-minute limit can be given a longer schedule,
    e.g. ``15,45,90,120``.  ``Retry-After`` from the provider always wins over
    the schedule; without it each wait carries +/-20 % jitter so concurrent
    callers do not retry in lockstep.
    """
    raw = os.getenv("LLM_RETRY_WAITS", "")
    if not raw.strip():
        return list(_DEFAULT_RETRY_WAITS)
    try:
        waits = [max(0.0, float(v)) for v in raw.replace(";", ",").split(",") if v.strip()]
    except ValueError:
        logger.warning("LLM_RETRY_WAITS %r is not a list of seconds; using %s",
                       raw, list(_DEFAULT_RETRY_WAITS))
        return list(_DEFAULT_RETRY_WAITS)
    return waits or list(_DEFAULT_RETRY_WAITS)


def http_error_detail(exc: BaseException, secret: str = "") -> str:
    """The provider's own error text from an ``HTTPError`` body, key-free and
    short.  Rate limits have very different causes (requests per minute,
    tokens per minute, concurrency, an exhausted balance or quota) and only
    the body says which; OpenAI-compatible endpoints put it in
    ``error.code`` / ``error.message``, some in ``message`` / ``msg``.
    """
    try:
        raw = exc.read() if hasattr(exc, "read") else b""
    except Exception:  # noqa: BLE001 - the body is optional
        raw = b""
    if not raw:
        return ""
    text = raw.decode("utf-8", "replace")
    detail = ""
    try:
        body = json.loads(text)
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                code, msg = err.get("code"), err.get("message")
            elif isinstance(err, str) and err:
                code, msg = body.get("code"), err
            else:
                code, msg = body.get("code"), body.get("message") or body.get("msg") or body.get("error_msg")
            detail = " ".join(str(x) for x in (code, msg) if x not in (None, ""))
    except Exception:  # noqa: BLE001 - not JSON: fall back to the raw text
        detail = ""
    if not detail:
        detail = " ".join(text.split())
    if secret:
        detail = detail.replace(secret, "[redacted]")
    return detail[:240]


def _provider_error_detail(info: Any, secret: str = "") -> tuple:
    """``(http_status, text)`` of a provider error object sent inside an HTTP
    200 body.  ``http_status`` is None when the provider's code is not an
    HTTP status (BigModel uses "1302", "1113", ...)."""
    if not isinstance(info, dict):
        return None, str(info)[:240]
    code, msg = info.get("code"), info.get("message") or info.get("msg") or info.get("error_msg")
    status = int(code) if str(code).isdigit() and 100 <= int(code) < 600 else None
    detail = " ".join(str(x) for x in (code, msg) if x not in (None, "", status))
    if secret:
        detail = detail.replace(secret, "[redacted]")
    return status, detail[:240]


def _parse_response(body: str, url: str, secret: str = "") -> Dict[str, Any]:
    """Decode a chat-completion body into a dict with ``choices``.

    A gateway that answers 200 with an error object (instead of a 4xx) is
    turned into the HTTPError the retry logic already handles, so a rate
    limit is retried and a quota error is reported with the provider's text.
    Anything else unusable raises ``LLMError`` instead of a JSONDecodeError
    or KeyError from deep inside the caller.
    """
    import io
    import urllib.error

    try:
        response = json.loads(body)
    except json.JSONDecodeError:
        raise LLMError(f"LLM provider returned a non-JSON response "
                       f"({' '.join(body[:120].split())!r})") from None
    if isinstance(response, dict) and response.get("error") and not response.get("choices"):
        status, detail = _provider_error_detail(response["error"], secret)
        if status is not None:
            raise urllib.error.HTTPError(
                url, status, "provider error inside an HTTP 200 body", None,
                io.BytesIO(json.dumps({"error": {"message": detail}}).encode()))
        raise LLMError(f"LLM provider error: {detail}", detail=detail or None)
    if not isinstance(response, dict) or not response.get("choices"):
        raise LLMError("LLM returned no choices")
    return response


def clip_prompt_text(text: str, max_chars: int = _PROMPT_MAX_CHARS) -> tuple:
    """Clip an over-long prompt, keeping head and tail, with a disclosure
    note. Returns ``(text, clipped)``.
    """
    if not isinstance(text, str) or len(text) <= max_chars:
        return text, False
    keep = max_chars // 2
    dropped = len(text) - 2 * keep
    clipped = (
        text[:keep]
        + "\n\n[... TRUNCATED %d characters to fit the model context; the "
          "complete data remains available in the platform results ...]\n\n"
        + text[-keep:]
    )
    return clipped, True


def get_usage_records(months: int = 3) -> List[Dict[str, Any]]:
    """Raw llm_usage.jsonl records from the last ``months`` months (for the
    admin billing endpoint). Bad lines are skipped, never raised.
    """
    import os
    cutoff = time.strftime("%Y-%m", time.localtime(
        time.time() - months * 31 * 86400))
    records: List[Dict[str, Any]] = []
    try:
        from app.config import settings
        path = os.path.join(getattr(settings, "LOG_DIR", "/app/logs"),
                            "llm_usage.jsonl")
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if str(rec.get("ts", ""))[:7] >= cutoff:
                    records.append(rec)
    except Exception as e:  # noqa: BLE001
        logger.warning("llm usage record read failed: %s", e)
    return records


# ───────────────────────────────────────────────────────────────
# LLM Client
# ───────────────────────────────────────────────────────────────

def _log_llm_usage(provider: str, model: str, usage: dict, elapsed: float,
                   tag: str = "") -> None:
    """Append one JSONL usage record for billing/analytics.

    Written to ``<LOG_DIR>/llm_usage.jsonl`` (a docker volume, so records
    survive restarts). Never raises: metering must not break the call.
    ``user_id`` is the request-scoped attribution (see set_llm_user) when the
    caller is an authenticated route, else omitted.
    """
    import os
    record = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "provider": provider, "model": model, "tag": tag,
        "user_id": _llm_user_var.get(),
        "elapsed_s": round(elapsed, 2),
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "total_tokens": usage.get("total_tokens"),
    }
    try:
        from app.config import settings
        log_dir = getattr(settings, "LOG_DIR", "/app/logs")
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, "llm_usage.jsonl"), "a") as f:
            f.write(json.dumps(record) + "\n")
        logger.info("LLM usage: %s %s prompt=%s completion=%s (%.1fs)%s",
                    provider, model, record["prompt_tokens"],
                    record["completion_tokens"], elapsed,
                    f" [{tag}]" if tag else "")
    except Exception as e:  # noqa: BLE001
        logger.warning("llm usage logging failed: %s", e)


class KimiLLMClient:
    """Lightweight client for any OpenAI-compatible chat API (Kimi, GLM/
    bigmodel, DeepSeek, OpenAI, ...). The class keeps its historical
    KimiLLMClient name so existing imports keep working.

    Resolution order per field: explicit constructor arg, then the generic
    LLM_* environment variable, then app.config.settings (which reads
    backend/.env, where LLM_PROVIDER picks a preset), then the legacy
    KIMI_* names. Any OpenAI-compatible endpoint therefore works without
    code changes:

        LLM_PROVIDER=bigmodel  LLM_API_KEY=...   # open.bigmodel.cn, glm-4.7
        LLM_PROVIDER=deepseek  LLM_API_KEY=...   # api.deepseek.com
        LLM_PROVIDER=kimi      KIMI_API_KEY=...  # historical default
        LLM_BASE_URL=... LLM_MODEL=... LLM_API_KEY=...   # fully custom
    """

    #: preset table: provider -> (default base_url, default model, extra
    #: request-body fields). bigmodel disables thinking because glm-4.7's
    #: reasoning tokens otherwise consume the ENTIRE max_tokens budget
    #: (measured: 16380/16384 on the paper-to-plan prompt, content truncated
    #: to 10 chars), exactly like kimi-for-coding before it.
    PROVIDER_PRESETS: Dict[str, tuple] = {
        "kimi": ("https://api.moonshot.cn/v1", "moonshot-v1-8k", {}),
        "bigmodel": ("https://open.bigmodel.cn/api/paas/v4", "glm-4.7",
                     {"thinking": {"type": "disabled"}}),
        "deepseek": ("https://api.deepseek.com/v1", "deepseek-chat", {}),
        "openai": ("https://api.openai.com/v1", "gpt-4o-mini", {}),
    }

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
    ):
        from app.config import settings

        provider = (os.getenv("LLM_PROVIDER") or settings.LLM_PROVIDER or "kimi").lower()
        preset_url, preset_model, preset_extra = \
            self.PROVIDER_PRESETS.get(provider, ("", "", {}))
        if not preset_url:  # unknown provider name: treat as fully custom
            logger.warning("unknown LLM_PROVIDER %r; falling back to kimi/kimi vars", provider)

        # LLM_EXTRA_BODY (JSON object) overrides the preset's extra fields.
        extra_env = os.getenv("LLM_EXTRA_BODY")
        if extra_env:
            try:
                preset_extra = json.loads(extra_env)
            except json.JSONDecodeError:
                logger.warning("LLM_EXTRA_BODY is not valid JSON; ignored")
        self.extra_body: Dict[str, Any] = dict(preset_extra or {})

        # Legacy KIMI_* names only participate when the provider actually is
        # kimi -- otherwise a leftover KIMI_BASE_URL/KIMI_API_KEY pair in the
        # environment would override the selected provider's endpoint (and
        # send the wrong key to it).
        use_kimi_vars = provider == "kimi" or not preset_url
        kimi_env_key = os.getenv("KIMI_API_KEY") if use_kimi_vars else None
        kimi_env_url = os.getenv("KIMI_BASE_URL") if use_kimi_vars else None
        kimi_env_model = os.getenv("KIMI_MODEL") if use_kimi_vars else None

        self.provider = provider
        self.api_key = (
            api_key or os.getenv("LLM_API_KEY") or settings.LLM_API_KEY
            or kimi_env_key or settings.KIMI_API_KEY
        )
        # Resolution: explicit arg > LLM_* env > (provider-scoped KIMI_* env)
        # > settings.LLM_* > provider preset > settings.KIMI_* (pydantic
        # defaults). Env vars beat the preset so an explicitly configured
        # endpoint is never silently overridden by the provider default.
        self.base_url = (
            base_url or os.getenv("LLM_BASE_URL") or kimi_env_url
            or settings.LLM_BASE_URL or preset_url or settings.KIMI_BASE_URL
        ).rstrip("/")
        self.model = (
            model or os.getenv("LLM_MODEL") or kimi_env_model
            or settings.LLM_MODEL or preset_model or settings.KIMI_MODEL
        )
        # None = omit temperature from the payload (required by reasoning
        # models such as kimi-for-coding, which only accept temperature=1).
        temp_env = os.getenv("LLM_TEMPERATURE") or os.getenv("KIMI_TEMPERATURE")
        self.temperature = float(temp_env) if temp_env else None
        self._available = bool(self.api_key)

    @property
    def available(self) -> bool:
        return self._available

    def chat(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 6000,
        timeout: int = 60,
        tag: str = "",
    ) -> Optional[str]:
        """Generic chat completion. Returns the assistant message content,
        or None on any failure (caller decides the fallback).

        Reasoning-model resilience: when reasoning tokens exhaust
        max_tokens, the API returns empty content with
        finish_reason="length". Retry with a doubled completion budget
        (up to 32768) so the answer itself still gets tokens."""
        if not self.available:
            return None
        if not _consume_daily_quota():
            status = quota_status()
            logger.warning(
                "LLM daily quota exhausted for %s (%d/%d calls today); "
                "degrading to rule-based fallback",
                _today_user_key()[1], status["used"], status["limit"])
            return None
        import time
        import urllib.error
        import urllib.request

        # The provider refused every retry a moment ago in this process: do
        # not spend another backoff schedule (nor quota) discovering it again.
        left = _RATE_LIMITED_UNTIL - time.monotonic()
        if left > 0:
            raise LLMRateLimited(
                f"LLM provider still refusing requests ({left:.0f} s of cooldown left"
                + (f"; last error: {_LAST_REFUSAL['detail']}" if _LAST_REFUSAL.get("detail") else "")
                + ")",
                status=_LAST_REFUSAL.get("status"), detail=_LAST_REFUSAL.get("detail"),
                retry_after=left)

        _t0 = time.time()
        budget = max_tokens
        waits = retry_waits()  # bounded backoff for HTTP 429/5xx
        rl_attempt = 0       # rate-limit retries (independent budget)
        budget_attempt = 0   # finish_reason=length budget escalations
        waited = 0.0         # seconds spent backing off so far
        last_retry_after: Optional[float] = None
        last_detail = ""     # the provider's own words, from the last body that had any
        url = f"{self.base_url}/chat/completions"
        while True:
            payload = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                # kimi-for-coding is a reasoning model: it rejects any
                # temperature other than 1 and its reasoning tokens count
                # against max_tokens, so omit temperature and keep headroom.
                "max_tokens": budget,
            }
            if self.temperature is not None:
                payload["temperature"] = self.temperature
            if self.extra_body:
                payload.update(self.extra_body)
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode(),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.api_key}",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    response = _parse_response(r.read().decode("utf-8", "replace"),
                                               url, self.api_key or "")
            except urllib.error.HTTPError as e:
                # Rate limits and transient server errors: honour Retry-After
                # when present, otherwise the (jittered) schedule. Any other
                # HTTP error (4xx auth/quota) is raised unchanged. The
                # provider's own error text is kept: "429" covers a per-minute
                # limit, a concurrency cap and an exhausted balance alike.
                detail = http_error_detail(e, self.api_key or "")
                if detail:
                    last_detail = detail   # keep what the provider said when a later body is empty
                else:
                    detail = last_detail
                if e.code == 429 or 500 <= e.code < 600:
                    if rl_attempt < len(waits):
                        retry_after = e.headers.get("Retry-After") if e.headers else None
                        try:
                            wait = float(retry_after) if retry_after else 0.0
                        except (TypeError, ValueError):
                            wait = 0.0
                        last_retry_after = wait if wait > 0 else None
                        if wait <= 0:
                            wait = waits[rl_attempt] * (1.0 + random.uniform(-0.2, 0.2))
                        wait = min(wait, _RETRY_WAIT_CAP)
                        rl_attempt += 1
                        waited += wait
                        logger.warning(
                            "LLM HTTP %s (%s %s); backing off %.0fs "
                            "(attempt %d/%d)%s", e.code, self.provider, self.model, wait,
                            rl_attempt, len(waits), f" -- provider said: {detail}" if detail else ""
                        )
                        time.sleep(wait)
                        continue
                    _refund_daily_quota()
                    _start_cooldown(last_retry_after)
                    _LAST_REFUSAL.update(status=e.code, detail=detail or None,
                                         attempts=rl_attempt)
                    what = "rate-limited" if e.code == 429 else "service error"
                    raise LLMRateLimited(
                        f"LLM {what} (HTTP {e.code}) after {rl_attempt} backoff retries"
                        f" ({waited:.0f} s)" + (f": {detail}" if detail else ""),
                        status=e.code, detail=detail or None, retry_after=last_retry_after,
                        attempts=rl_attempt, waited=waited) from e
                _refund_daily_quota()
                raise
            except Exception:
                # timeout, connection reset, or an unusable 200 body: the call
                # produced nothing, so it is not usage
                _refund_daily_quota()
                raise
            if isinstance(response.get("usage"), dict):
                _log_llm_usage(self.provider, self.model, response["usage"],
                               time.time() - _t0, tag=tag)
            choice = response["choices"][0]
            message = choice.get("message") if isinstance(choice, dict) else None
            content = message.get("content") if isinstance(message, dict) else None
            if isinstance(content, list):
                # OpenAI-style content parts
                content = "".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
            content = content if isinstance(content, str) else str(content or "")
            if content:
                return content
            if choice.get("finish_reason") == "length" and budget < 32768 \
                    and budget_attempt < 2:
                budget_attempt += 1
                budget = min(budget * 2, 32768)
                logger.warning(
                    f"LLM returned empty content (finish_reason=length, "
                    f"budget exhausted by reasoning); retrying with "
                    f"max_tokens={budget}"
                )
                continue
            return content or None

    def enhance_narrative(
        self,
        integrated_narrative: str,
        biological_context: List[str],
        caveats: List[str],
        follow_up: List[str],
        contradictions: List[str],
        disease_relevance: List[Dict[str, Any]],
        question: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Use LLM to rewrite the integrated narrative while preserving all facts.
        Returns enhanced text + reasoning trace.
        """
        if not self.available:
            return {"enhanced_narrative": integrated_narrative, "llm_used": False}

        system_prompt = (
            "You are a senior microbiome bioinformatician and scientific writer. "
            "Your task is to rewrite a draft interpretation of microbiome analysis results "
            "into a clear, professional, publication-ready narrative. "
            "You must preserve ALL factual claims and statistics exactly. "
            "Do not invent new data. Make the writing more engaging and structured. "
            "Respond in the same language as the input (Chinese or English)."
        )

        # Build the user prompt
        sections = []
        sections.append("## DRAFT INTERPRETATION\n" + integrated_narrative)

        if biological_context:
            sections.append("## BIOLOGICAL CONTEXT (from knowledge base)\n" + "\n".join(f"- {c}" for c in biological_context[:5]))
        if caveats:
            sections.append("## METHOD CAVEATS\n" + "\n".join(f"- {c}" for c in caveats[:5]))
        if follow_up:
            sections.append("## FOLLOW-UP SUGGESTIONS\n" + "\n".join(f"- {s}" for s in follow_up[:5]))
        if contradictions:
            sections.append("## DETECTED CONTRADICTIONS\n" + "\n".join(f"- {c}" for c in contradictions[:3]))
        if disease_relevance:
            sections.append("## DISEASE RELEVANCE\n" + "\n".join(
                f"- {d['disease']}: {d['description'][:100]}..." for d in disease_relevance[:3]
            ))

        if question:
            sections.append(f"## USER QUESTION\n{question}")
            sections.append(
                "Please rewrite the interpretation to directly address the user's question "
                "while maintaining scientific accuracy. Structure the answer clearly."
            )
        else:
            sections.append(
                "Please rewrite the interpretation into a cohesive, well-structured narrative. "
                "Use markdown formatting (headers, bullet points) for readability."
            )

        user_prompt = "\n\n".join(sections)
        user_prompt, _clipped = clip_prompt_text(user_prompt)

        try:
            content = self.chat(system_prompt, user_prompt, max_tokens=6000,
                                tag="interpret_narrative")
            if content is None:
                return {"enhanced_narrative": integrated_narrative, "llm_used": False}
            return {
                "enhanced_narrative": content,
                "llm_used": True,
                "model": self.model,
            }
        except Exception as e:
            logger.warning(f"LLM enhancement failed: {e}. Falling back to KB-only.")
            return {"enhanced_narrative": integrated_narrative, "llm_used": False, "error": str(e)}


# Singleton client
_llm_client: Optional[KimiLLMClient] = None

def get_llm_client() -> KimiLLMClient:
    global _llm_client
    if _llm_client is None:
        _llm_client = KimiLLMClient()
    return _llm_client
