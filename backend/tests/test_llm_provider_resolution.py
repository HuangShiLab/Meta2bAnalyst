"""LLM client multi-provider resolution tests (round 5).

No network calls: only the constructor's configuration resolution and the
request-body assembly are exercised. Isolation clears both the environment
variables and the pydantic settings attributes, because backend/.env on a
developer machine may carry a real key.
"""
import json

import pytest

from app.services.llm_client import KimiLLMClient

_ALL_VARS = ["LLM_PROVIDER", "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL",
             "KIMI_API_KEY", "KIMI_BASE_URL", "KIMI_MODEL",
             "LLM_TEMPERATURE", "KIMI_TEMPERATURE"]
_ALL_SETTINGS = ["LLM_PROVIDER", "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL",
                 "KIMI_API_KEY", "KIMI_BASE_URL", "KIMI_MODEL"]


@pytest.fixture
def clean_env(monkeypatch):
    for var in _ALL_VARS:
        monkeypatch.delenv(var, raising=False)
    from app.config import settings
    for attr in _ALL_SETTINGS:
        monkeypatch.setattr(settings, attr, None)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "kimi")
    yield


class TestProviderResolution:

    def test_bigmodel_preset(self, clean_env, monkeypatch):
        monkeypatch.setenv("LLM_PROVIDER", "bigmodel")
        monkeypatch.setenv("LLM_API_KEY", "bm-key")
        c = KimiLLMClient()
        assert c.base_url == "https://open.bigmodel.cn/api/paas/v4"
        assert c.model == "glm-4.7"
        assert c.api_key == "bm-key"
        assert c.provider == "bigmodel"
        assert c.available

    def test_deepseek_preset(self, clean_env, monkeypatch):
        monkeypatch.setenv("LLM_PROVIDER", "deepseek")
        monkeypatch.setenv("LLM_API_KEY", "ds-key")
        c = KimiLLMClient()
        assert c.base_url == "https://api.deepseek.com/v1"
        assert c.model == "deepseek-chat"

    def test_kimi_default_uses_legacy_vars(self, clean_env, monkeypatch):
        monkeypatch.setenv("KIMI_API_KEY", "kimi-key")
        monkeypatch.setenv("KIMI_BASE_URL", "https://api.kimi.com/coding/v1/")
        monkeypatch.setenv("KIMI_MODEL", "moonshot-v1-8k")
        c = KimiLLMClient()
        assert c.provider == "kimi"
        assert c.base_url == "https://api.kimi.com/coding/v1"  # rstrip("/")
        assert c.model == "moonshot-v1-8k"
        assert c.api_key == "kimi-key"

    def test_legacy_kimi_vars_ignored_for_other_providers(self, clean_env, monkeypatch):
        """A leftover KIMI_* block must not hijack a non-kimi provider:
        its endpoint/key would otherwise receive the wrong credentials."""
        monkeypatch.setenv("LLM_PROVIDER", "bigmodel")
        monkeypatch.setenv("KIMI_API_KEY", "kimi-key")
        monkeypatch.setenv("KIMI_BASE_URL", "https://api.kimi.com/coding/v1")
        monkeypatch.setenv("KIMI_MODEL", "moonshot-v1-8k")
        c = KimiLLMClient()
        assert c.base_url == "https://open.bigmodel.cn/api/paas/v4"
        assert c.model == "glm-4.7"
        assert not c.available  # kimi key must NOT be reused for bigmodel

    def test_generic_vars_override_preset(self, clean_env, monkeypatch):
        monkeypatch.setenv("LLM_PROVIDER", "bigmodel")
        monkeypatch.setenv("LLM_API_KEY", "k")
        monkeypatch.setenv("LLM_BASE_URL", "https://proxy.example/v1")
        monkeypatch.setenv("LLM_MODEL", "custom-model")
        c = KimiLLMClient()
        assert c.base_url == "https://proxy.example/v1"
        assert c.model == "custom-model"

    def test_generic_key_beats_legacy_key(self, clean_env, monkeypatch):
        monkeypatch.setenv("LLM_API_KEY", "new-key")
        monkeypatch.setenv("KIMI_API_KEY", "old-key")
        c = KimiLLMClient()
        assert c.api_key == "new-key"

    def test_unknown_provider_falls_back_to_kimi_vars(self, clean_env, monkeypatch):
        monkeypatch.setenv("LLM_PROVIDER", "nonexistent-gateway")
        monkeypatch.setenv("KIMI_API_KEY", "k")
        monkeypatch.setenv("KIMI_BASE_URL", "https://legacy.example/v1")
        monkeypatch.setenv("KIMI_MODEL", "legacy-model")
        c = KimiLLMClient()
        assert c.base_url == "https://legacy.example/v1"
        assert c.model == "legacy-model"

    def test_explicit_constructor_args_win(self, clean_env, monkeypatch):
        monkeypatch.setenv("LLM_PROVIDER", "bigmodel")
        monkeypatch.setenv("LLM_API_KEY", "env-key")
        c = KimiLLMClient(api_key="arg-key", base_url="https://arg.example/v1",
                          model="arg-model")
        assert (c.api_key, c.base_url, c.model) == \
            ("arg-key", "https://arg.example/v1", "arg-model")

    def test_no_key_anywhere_is_unavailable(self, clean_env):
        c = KimiLLMClient()
        assert not c.available


class TestExtraBody:
    """bigmodel preset must disable thinking: glm-4.7's reasoning tokens
    otherwise consume the entire max_tokens budget and truncate the answer
    (measured 16380/16384 on the paper-to-plan prompt)."""

    def _captured_payload(self, client):
        import urllib.request
        from unittest import mock
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["body"] = json.loads(req.data.decode())
            return _ok_response_obj()

        with mock.patch.object(urllib.request, "urlopen", side_effect=fake_urlopen):
            client.chat("sys", "user", max_tokens=32)
        return captured["body"]

    def test_bigmodel_preset_sends_thinking_disabled(self, clean_env, monkeypatch):
        monkeypatch.setenv("LLM_PROVIDER", "bigmodel")
        monkeypatch.setenv("LLM_API_KEY", "k")
        c = KimiLLMClient()
        assert c.extra_body == {"thinking": {"type": "disabled"}}
        body = self._captured_payload(c)
        assert body["thinking"] == {"type": "disabled"}

    def test_extra_body_env_overrides_preset(self, clean_env, monkeypatch):
        monkeypatch.setenv("LLM_PROVIDER", "bigmodel")
        monkeypatch.setenv("LLM_API_KEY", "k")
        monkeypatch.setenv("LLM_EXTRA_BODY", '{"thinking": {"type": "enabled"}}')
        c = KimiLLMClient()
        assert c.extra_body == {"thinking": {"type": "enabled"}}

    def test_kimi_preset_has_no_extra_body(self, clean_env, monkeypatch):
        monkeypatch.setenv("KIMI_API_KEY", "k")
        c = KimiLLMClient()
        assert c.extra_body == {}
        body = self._captured_payload(c)
        assert "thinking" not in body


def _ok_response_obj():
    import json as _json
    payload = _json.dumps({
        "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]
    }).encode()

    class _Resp:
        def read(self):
            return payload

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    return _Resp()
