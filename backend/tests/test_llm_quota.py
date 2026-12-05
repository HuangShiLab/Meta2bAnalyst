"""Tests for the per-user daily LLM quota (delivery-design §5).

M2B_LLM_DAILY_QUOTA caps LLM calls per user per calendar day so a shared-key
deployment (the A-class intranet instance) cannot be overspent by one user.
Exhaustion degrades gracefully: chat() returns None and the rule-based
fallback path takes over, exactly like an unavailable API key.
"""
import json
import time

import pytest

from app.services import llm_client
from app.services.llm_client import (
    KimiLLMClient,
    _consume_daily_quota,
    daily_quota_limit,
    quota_status,
    reset_llm_user,
    set_llm_user,
)


@pytest.fixture(autouse=True)
def fresh_counters(monkeypatch, tmp_path):
    """Isolate the in-process counters and point the metering log at tmp."""
    llm_client._DAILY_COUNTERS.clear()
    llm_client._DAILY_LOADED.clear()
    monkeypatch.setattr("app.config.settings.LOG_DIR", str(tmp_path),
                        raising=False)
    yield
    llm_client._DAILY_COUNTERS.clear()
    llm_client._DAILY_LOADED.clear()


def test_default_limit_is_20(monkeypatch):
    monkeypatch.delenv("M2B_LLM_DAILY_QUOTA", raising=False)
    assert daily_quota_limit() == 20


def test_zero_or_negative_means_unlimited(monkeypatch):
    monkeypatch.setenv("M2B_LLM_DAILY_QUOTA", "0")
    assert daily_quota_limit() == 0
    for _ in range(50):
        assert _consume_daily_quota() is True
    monkeypatch.setenv("M2B_LLM_DAILY_QUOTA", "-3")
    assert _consume_daily_quota() is True


def test_quota_exhaustion_per_user(monkeypatch):
    monkeypatch.setenv("M2B_LLM_DAILY_QUOTA", "3")
    tok = set_llm_user("student01")
    try:
        assert [_consume_daily_quota() for _ in range(3)] == [True, True, True]
        assert _consume_daily_quota() is False  # 4th call blocked
        status = quota_status()
        assert status == {"limit": 3, "used": 3, "remaining": 0}
    finally:
        reset_llm_user(tok)
    # A different user gets a fresh bucket.
    tok = set_llm_user("student02")
    try:
        assert _consume_daily_quota() is True
    finally:
        reset_llm_user(tok)


def test_anonymous_bucket_and_counter_seed_from_log(monkeypatch, tmp_path):
    """Without attribution the (anonymous) bucket applies; the counter is
    seeded from llm_usage.jsonl so the quota survives process restarts."""
    monkeypatch.setenv("M2B_LLM_DAILY_QUOTA", "5")
    today = time.strftime("%Y-%m-%d")
    records = [
        {"ts": f"{today}T08:00:00", "user_id": None, "tag": "plan"},
        {"ts": f"{today}T09:00:00", "user_id": None, "tag": "plan"},
        {"ts": f"{today}T10:00:00", "user_id": "student01", "tag": "plan"},
        {"ts": "2020-01-01T00:00:00", "user_id": None, "tag": "plan"},  # old
    ]
    with open(tmp_path / "llm_usage.jsonl", "w") as f:
        for rec in records:
            f.write(json.dumps(rec) + "\n")
    # Anonymous bucket starts at 2 seeded records (the old-date one excluded).
    assert quota_status() == {"limit": 5, "used": 2, "remaining": 3}


def test_chat_returns_none_when_quota_exhausted(monkeypatch):
    """Graceful degradation: an exhausted quota behaves like no API key."""
    monkeypatch.setenv("M2B_LLM_DAILY_QUOTA", "1")
    assert _consume_daily_quota() is True  # burn the single slot
    client = KimiLLMClient(api_key="sk-test", base_url="http://127.0.0.1:9",
                           model="m")
    assert client.available is True
    assert client.chat("sys", "user", max_tokens=8, timeout=1) is None
