"""LLM client rate-limit backoff tests."""
import json
import urllib.error
from email.message import Message
from unittest import mock

import pytest

from app.services.llm_client import KimiLLMClient


def _http_error(code: int, retry_after: str = None) -> urllib.error.HTTPError:
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError(
        "https://example.invalid/chat/completions", code, "err", headers, None)


def _ok_response(content: str = "{}"):
    payload = json.dumps({
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}]
    }).encode()

    class _Resp:
        def read(self):
            return payload

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    return _Resp()


@pytest.fixture
def client():
    return KimiLLMClient(api_key="test-key", base_url="https://example.invalid",
                         model="test-model")


class TestRateLimitBackoff:
    def test_429_retried_then_succeeds(self, client):
        with mock.patch("time.sleep") as sleep_mock, \
             mock.patch("urllib.request.urlopen",
                        side_effect=[_http_error(429), _ok_response("ok")]):
            assert client.chat("sys", "user") == "ok"
            sleep_mock.assert_called_once()

    def test_retry_after_header_honoured(self, client):
        with mock.patch("time.sleep") as sleep_mock, \
             mock.patch("urllib.request.urlopen",
                        side_effect=[_http_error(429, retry_after="7"),
                                     _ok_response("ok")]):
            assert client.chat("sys", "user") == "ok"
            sleep_mock.assert_called_once_with(7.0)

    def test_persistent_429_raises_runtime_error(self, client):
        with mock.patch("time.sleep"), \
             mock.patch("urllib.request.urlopen",
                        side_effect=[_http_error(429)] * 10):
            with pytest.raises(RuntimeError, match="rate-limited"):
                client.chat("sys", "user")

    def test_5xx_retried(self, client):
        with mock.patch("time.sleep"), \
             mock.patch("urllib.request.urlopen",
                        side_effect=[_http_error(503), _ok_response("ok")]):
            assert client.chat("sys", "user") == "ok"

    def test_4xx_not_retried(self, client):
        with mock.patch("time.sleep") as sleep_mock, \
             mock.patch("urllib.request.urlopen",
                        side_effect=_http_error(401)):
            with pytest.raises(urllib.error.HTTPError):
                client.chat("sys", "user")
            sleep_mock.assert_not_called()

    def test_unavailable_client_returns_none(self):
        c = KimiLLMClient(api_key=None, base_url="https://example.invalid",
                          model="m")
        # force-unavailable regardless of env/settings
        c._available = False
        assert c.chat("sys", "user") is None
