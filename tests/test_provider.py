import io
import urllib.error
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from structuring import explainer
from structuring.explainer import GroqClient, ProviderError, RateLimited, explain_flags, facts_for
from test_detector import T0, tx
from test_explainer import Fake, flags


GOOD = "Account A received 3 credits totalling 53,000.00, each below the configured threshold."


def test_json_evidence_preserves_subcent_amounts_and_microseconds():
    from structuring.detector import Config, detect_structuring
    deposits = [replace(tx(i, amount), timestamp=T0 + timedelta(microseconds=i))
                for i, amount in [(1, "20000"), (2, "20000"), (3, "10000.0001")]]
    flag = detect_structuring(deposits, Config(Decimal("50000"), Decimal("72"), 3))[0]
    facts = facts_for(flag)
    assert facts["result"]["total"] == "50,000.0001"
    assert facts["result"]["window_start"] == "2026-01-01T08:00:00.000001"
    assert facts["result"]["window_end"] == "2026-01-01T08:00:00.000003"
    assert facts["result"]["span_microseconds"] == 2
    assert facts["transactions"][-1]["amount"] == "10,000.0001"


@pytest.mark.parametrize("reply,reason", [
    ("", "empty"), ("   ", "empty"),
    (GOOD + "\nAnother paragraph.", "one paragraph"),
    (GOOD + " word" * 121, "120 words"),
    ("Account A received 3 credits totalling 98,000.00.", "numbers not in facts"),
    ("Account B received 3 credits totalling 53,000.00.", "account ID"),
    ("Account A received 3 credits.", "missing total"),
    (GOOD + " This account is guilty.", "verdict"),
    (GOOD + " The customer intentionally split the deposits.", "intent"),
])
def test_bad_narratives_use_template(reply, reason):
    result = explain_flags(flags(), Fake([reply]), min_interval_s=0)[0]
    assert result.source == "template"
    assert reason in result.fallback_reason


def test_transaction_amounts_are_not_allowed_as_invented_summary_numbers():
    # 20,000 appears in the evidence rows, but is not a supplied narration fact.
    result = explain_flags(flags(), Fake([GOOD + " Another total was 20,000.00."]), min_interval_s=0)[0]
    assert result.source == "template"
    assert "numbers not in facts" in result.fallback_reason


def test_auth_failure_disables_calls_for_remaining_flags():
    client = Fake([ProviderError("provider returned HTTP 401")])
    results = explain_flags(flags() * 3, client, min_interval_s=0)
    assert len(client.prompts) == 1
    assert len(results) == 3 and all(r.source == "template" for r in results)
    assert all("HTTP 401" in r.fallback_reason for r in results)


def test_generic_exception_text_cannot_leak_a_credential():
    marker = "private-credential-marker"
    result = explain_flags(flags(), Fake([RuntimeError(marker)]), min_interval_s=0)[0]
    assert marker not in result.fallback_reason
    assert "RuntimeError" in result.fallback_reason


def test_retry_is_bounded_to_two_attempts_then_disables_provider():
    client = Fake([RateLimited(0), RateLimited(0)])
    results = explain_flags(flags() * 3, client, min_interval_s=0)
    assert len(client.prompts) == 2
    assert all(r.source == "template" for r in results)


@pytest.mark.parametrize("delay", [None, -1, float("nan"), float("inf"), 600])
def test_bad_or_long_retry_after_never_sleeps_or_retries(delay):
    client = Fake([RateLimited(delay)])
    sleeps = []
    results = explain_flags(flags() * 2, client, sleep=sleeps.append)
    assert len(client.prompts) == 1 and sleeps == []
    assert all(r.source == "template" for r in results)


def test_request_spacing_includes_retries():
    current = [0.0]
    times = []
    client = Fake([RateLimited(1), GOOD, GOOD])
    original = client.complete

    def complete(system, user):
        times.append(current[0])
        return original(system, user)

    client.complete = complete
    results = explain_flags(flags() * 2, client, min_interval_s=2.1,
                            sleep=lambda seconds: current.__setitem__(0, current[0] + seconds),
                            clock=lambda: current[0])
    assert times == [0.0, 2.1, 4.2]
    assert all(r.source == "llm" for r in results)


def test_http_request_has_user_agent_and_no_key_in_payload(monkeypatch):
    requests = []

    def urlopen(request, timeout):
        requests.append(request)
        return io.BytesIO(b'{"ok": true}')

    monkeypatch.setattr(explainer.urllib.request, "urlopen", urlopen)
    response = explainer._post_json("https://example.test/chat", {"message": "test"},
                                    {"Authorization": "Bearer test-key"})
    assert response == {"ok": True}
    assert requests[0].get_header("User-agent") == "polarisk-structuring/1.0"
    assert b"test-key" not in requests[0].data


@pytest.mark.parametrize("status,expected", [(401, "HTTP 401"), (403, "HTTP 403"), (500, "HTTP 500")])
def test_http_errors_do_not_expose_response_bodies(monkeypatch, status, expected):
    def urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, status, "failed", {}, io.BytesIO(b"secret-marker"))

    monkeypatch.setattr(explainer.urllib.request, "urlopen", urlopen)
    with pytest.raises(ProviderError, match=expected) as exc:
        explainer._post_json("https://example.test/chat", {}, {})
    assert "secret-marker" not in str(exc.value)


def test_http_429_retry_after_is_parsed(monkeypatch):
    def urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 429, "limited", {"retry-after": "2.5"}, io.BytesIO())

    monkeypatch.setattr(explainer.urllib.request, "urlopen", urlopen)
    with pytest.raises(RateLimited) as exc:
        explainer._post_json("https://example.test/chat", {}, {})
    assert exc.value.retry_after == 2.5


@pytest.mark.parametrize("value", ["-1", "NaN", "Infinity", "nonsense", ""])
def test_retry_after_parser_rejects_invalid_values(value):
    assert explainer._retry_after(value) is None


def test_retry_after_supports_http_dates(monkeypatch):
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 29, tzinfo=timezone.utc)

    monkeypatch.setattr(explainer, "datetime", FrozenDateTime)
    assert explainer._retry_after("Sun, 29 Nov 2026 00:00:05 GMT") == 5


def test_truncated_groq_completion_is_never_accepted(monkeypatch):
    monkeypatch.setattr(explainer, "_post_json", lambda *a, **k: {
        "choices": [{"finish_reason": "length", "message": {"content": GOOD}}]})
    result = explain_flags(flags(), GroqClient(api_key="test-key"), min_interval_s=0)[0]
    assert result.source == "template" and "incomplete" in result.fallback_reason


def test_missing_key_makes_no_http_calls(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    def unexpected(*args, **kwargs):
        pytest.fail("missing API key must not make a network request")
    monkeypatch.setattr(explainer, "_post_json", unexpected)
    result = explain_flags(flags(), GroqClient(), min_interval_s=0)[0]
    assert result.source == "template" and "not set" in result.fallback_reason


def test_zero_flags_makes_no_calls():
    assert explain_flags([], Fake([])) == []


def test_faithful_count_spelled_out_is_accepted():
    reply = "Account A received three credits totalling 53,000.00, each below the threshold."
    result = explain_flags(flags(), Fake([reply]), min_interval_s=0)[0]
    assert result.source == "llm" and result.narrative == reply
