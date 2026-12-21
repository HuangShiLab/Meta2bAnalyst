"""LLM client: rate-limit backoff, failure reporting and the cooldown that
follows an exhausted backoff.  No network: urllib and sleep are patched."""
import io
import json
import urllib.error
from email.message import Message
from unittest import mock

import pytest

from app.services import llm_client as lc
from app.services.llm_client import KimiLLMClient


def _http_error(code: int, retry_after: str = None, body: bytes = None) -> urllib.error.HTTPError:
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    fp = io.BytesIO(body) if body is not None else None
    return urllib.error.HTTPError(
        "https://example.invalid/chat/completions", code, "err", headers, fp)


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


def _body_response(body):
    class _Resp:
        def read(self):
            return body if isinstance(body, bytes) else json.dumps(body).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    return _Resp()


@pytest.fixture
def client():
    return KimiLLMClient(api_key="test-key", base_url="https://example.invalid",
                         model="test-model")


def _exhaust(client, code=429, retry_after=None, body=None):
    """Drive one chat() through the whole backoff schedule; return the error."""
    with mock.patch("time.sleep"), \
         mock.patch("urllib.request.urlopen",
                    side_effect=[_http_error(code, retry_after, body)] * 10):
        with pytest.raises(lc.LLMRateLimited) as ei:
            client.chat("sys", "user")
    return ei.value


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


class TestRetryWaits:
    def test_default_schedule(self, monkeypatch):
        assert lc.retry_waits() == [10.0, 30.0, 60.0]

    def test_env_schedule_sets_the_number_of_retries(self, client, monkeypatch):
        monkeypatch.setenv("LLM_RETRY_WAITS", "5, 15")
        with mock.patch("time.sleep") as sleep_mock, \
             mock.patch("urllib.request.urlopen", side_effect=[_http_error(429)] * 10) as up:
            with pytest.raises(lc.LLMRateLimited) as ei:
                client.chat("sys", "user")
        assert up.call_count == 3          # the attempt + two retries
        assert ei.value.attempts == 2
        for call in sleep_mock.call_args_list:
            assert 5 * 0.8 <= call.args[0] <= 5 * 1.2 or 15 * 0.8 <= call.args[0] <= 15 * 1.2

    def test_invalid_env_falls_back_to_default(self, monkeypatch):
        monkeypatch.setenv("LLM_RETRY_WAITS", "soon, later")
        assert lc.retry_waits() == [10.0, 30.0, 60.0]

    def test_waits_carry_jitter_inside_bounds(self, client):
        with mock.patch("time.sleep") as sleep_mock, \
             mock.patch("urllib.request.urlopen", side_effect=[_http_error(429)] * 10):
            with pytest.raises(lc.LLMRateLimited):
                client.chat("sys", "user")
        waits = [c.args[0] for c in sleep_mock.call_args_list]
        assert len(waits) == 3
        for wait, base in zip(waits, (10, 30, 60)):
            assert base * 0.8 <= wait <= base * 1.2
            assert wait != base            # jittered, so concurrent callers spread out

    def test_retry_after_above_the_cap_is_capped_and_reported(self, client):
        with mock.patch("time.sleep") as sleep_mock, \
             mock.patch("urllib.request.urlopen", side_effect=[_http_error(429, retry_after="1000")] * 10):
            with pytest.raises(lc.LLMRateLimited) as ei:
                client.chat("sys", "user")
        assert all(c.args[0] == lc._RETRY_WAIT_CAP for c in sleep_mock.call_args_list)
        assert ei.value.retry_after == 1000.0   # what the provider asked for is kept


class TestFailureReporting:
    def test_exhausted_429_is_a_typed_error_with_the_provider_text(self, client):
        body = json.dumps({"error": {"code": "1302",
                                     "message": "The API rate limit reached"}}).encode()
        e = _exhaust(client, body=body)
        assert isinstance(e, RuntimeError)              # existing except-clauses hold
        assert e.status == 429 and e.attempts == 3
        assert e.detail == "1302 The API rate limit reached"
        assert "rate-limited (HTTP 429) after 3 backoff retries" in str(e)
        assert "1302 The API rate limit reached" in str(e)

    def test_the_key_never_reaches_the_error_text(self, client):
        body = json.dumps({"error": {"code": "1302",
                                     "message": "key test-key is over quota"}}).encode()
        e = _exhaust(client, body=body)
        assert "test-key" not in e.detail and "test-key" not in str(e)
        assert "[redacted]" in e.detail

    def test_non_json_error_body_is_kept_as_text(self, client):
        e = _exhaust(client, body=b"<html>429 Too Many Requests</html>")
        assert "429 Too Many Requests" in e.detail

    def test_exhausted_5xx_is_a_service_error(self, client):
        e = _exhaust(client, code=500)
        assert e.status == 500 and "service error (HTTP 500)" in str(e)

    def test_provider_error_inside_an_http_200_body_is_retried(self, client):
        with mock.patch("time.sleep"), \
             mock.patch("urllib.request.urlopen",
                        side_effect=[_body_response({"error": {"code": 429, "message": "slow down"}}),
                                     _ok_response("ok")]):
            assert client.chat("sys", "user") == "ok"

    def test_provider_code_inside_an_http_200_body_is_reported(self, client):
        with mock.patch("time.sleep") as sleep_mock, \
             mock.patch("urllib.request.urlopen",
                        return_value=_body_response({"error": {"code": "1113",
                                                              "message": "balance exhausted"}})):
            with pytest.raises(lc.LLMError) as ei:
                client.chat("sys", "user")
        assert not isinstance(ei.value, lc.LLMRateLimited)
        assert ei.value.detail == "1113 balance exhausted"
        sleep_mock.assert_not_called()

    def test_non_json_response_is_an_llm_error_not_a_json_error(self, client):
        with mock.patch("urllib.request.urlopen", return_value=_body_response(b"<html>gateway</html>")):
            with pytest.raises(lc.LLMError, match="non-JSON"):
                client.chat("sys", "user")

    def test_response_without_choices_is_an_llm_error(self, client):
        with mock.patch("urllib.request.urlopen", return_value=_body_response({"choices": []})):
            with pytest.raises(lc.LLMError, match="no choices"):
                client.chat("sys", "user")

    def test_content_parts_are_joined(self, client):
        body = {"choices": [{"message": {"content": [{"type": "text", "text": "a"},
                                                     {"type": "text", "text": "b"}]}}]}
        with mock.patch("urllib.request.urlopen", return_value=_body_response(body)):
            assert client.chat("sys", "user") == "ab"


class TestCooldown:
    def test_exhaustion_opens_a_cooldown_and_the_next_call_does_not_wait(self, client, monkeypatch):
        monkeypatch.setenv("LLM_RATE_LIMIT_COOLDOWN", "30")
        _exhaust(client, body=b'{"error": {"code": "1302", "message": "busy"}}')
        status = lc.rate_limit_status()
        assert status["rate_limited"] and 0 < status["retry_in"] <= 30
        assert status["detail"] == "1302 busy" and status["attempts"] == 3
        with mock.patch("time.sleep") as sleep_mock, \
             mock.patch("urllib.request.urlopen") as up:
            with pytest.raises(lc.LLMRateLimited) as ei:
                client.chat("sys", "user")
        up.assert_not_called()                           # no second backoff schedule
        sleep_mock.assert_not_called()
        assert 0 < ei.value.retry_after <= 30 and "1302 busy" in str(ei.value)

    def test_cooldown_ends_and_the_provider_is_asked_again(self, client, monkeypatch):
        monkeypatch.setenv("LLM_RATE_LIMIT_COOLDOWN", "30")
        _exhaust(client)
        lc._RATE_LIMITED_UNTIL = 0.0                     # as after the cooldown
        with mock.patch("urllib.request.urlopen", return_value=_ok_response("ok")):
            assert client.chat("sys", "user") == "ok"

    def test_longer_retry_after_extends_the_cooldown(self, client, monkeypatch):
        monkeypatch.setenv("LLM_RATE_LIMIT_COOLDOWN", "30")
        _exhaust(client, retry_after="120")
        assert lc.rate_limit_status()["retry_in"] > 100

    def test_cooldown_can_be_disabled(self, client, monkeypatch):
        monkeypatch.setenv("LLM_RATE_LIMIT_COOLDOWN", "0")
        _exhaust(client)
        assert lc.rate_limit_status() == {"rate_limited": False, "retry_in": 0.0,
                                          "status": 429, "detail": None, "attempts": 3}
        with mock.patch("time.sleep"), \
             mock.patch("urllib.request.urlopen", return_value=_ok_response("ok")):
            assert client.chat("sys", "user") == "ok"

    def test_cooldown_is_not_opened_by_a_single_refusal_that_recovers(self, client):
        with mock.patch("time.sleep"), \
             mock.patch("urllib.request.urlopen",
                        side_effect=[_http_error(429), _ok_response("ok")]):
            assert client.chat("sys", "user") == "ok"
        assert not lc.rate_limit_status()["rate_limited"]


class TestRefusedCallsAreNotUsage:
    @pytest.fixture(autouse=True)
    def quota_of_three(self, monkeypatch):
        monkeypatch.setenv("M2B_LLM_DAILY_QUOTA", "3")

    def test_exhausted_backoff_is_refunded(self, client):
        _exhaust(client)
        assert lc.quota_status()["used"] == 0

    def test_4xx_and_transport_errors_are_refunded(self, client):
        with mock.patch("urllib.request.urlopen", side_effect=_http_error(401)):
            with pytest.raises(urllib.error.HTTPError):
                client.chat("sys", "user")
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            with pytest.raises(TimeoutError):
                client.chat("sys", "user")
        assert lc.quota_status()["used"] == 0

    def test_successful_call_stays_metered(self, client):
        with mock.patch("urllib.request.urlopen", return_value=_ok_response("ok")):
            client.chat("sys", "user")
        assert lc.quota_status()["used"] == 1
