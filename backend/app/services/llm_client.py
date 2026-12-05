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

        _t0 = time.time()
        budget = max_tokens
        rate_limit_wait = [10, 30, 60]  # bounded backoff for HTTP 429/5xx
        rl_attempt = 0       # rate-limit retries (independent budget)
        budget_attempt = 0   # finish_reason=length budget escalations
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
                f"{self.base_url}/chat/completions",
                data=json.dumps(payload).encode(),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.api_key}",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    response = json.loads(r.read().decode())
            except urllib.error.HTTPError as e:
                # Rate limits and transient server errors: honour Retry-After
                # when present, otherwise bounded exponential backoff. Any
                # other HTTP error (4xx auth/quota) is raised unchanged.
                if e.code == 429 or 500 <= e.code < 600:
                    if rl_attempt < len(rate_limit_wait):
                        retry_after = e.headers.get("Retry-After") if e.headers else None
                        try:
                            wait = float(retry_after) if retry_after else rate_limit_wait[rl_attempt]
                        except (TypeError, ValueError):
                            wait = rate_limit_wait[rl_attempt]
                        wait = min(wait, 120)
                        rl_attempt += 1
                        logger.warning(
                            f"LLM HTTP {e.code}; backing off {wait:.0f}s "
                            f"(attempt {rl_attempt}/{len(rate_limit_wait)})"
                        )
                        time.sleep(wait)
                        continue
                    raise RuntimeError(
                        f"LLM rate-limited (HTTP {e.code}) after "
                        f"{rl_attempt} backoff retries"
                    ) from e
                raise
            if isinstance(response.get("usage"), dict):
                _log_llm_usage(self.provider, self.model, response["usage"],
                               time.time() - _t0, tag=tag)
            choice = response["choices"][0]
            content = choice["message"].get("content") or ""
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
