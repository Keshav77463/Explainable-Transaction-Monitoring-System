from datetime import datetime
from decimal import Decimal

from structuring.detector import Config, Transaction, detect_structuring
from structuring.explainer import (RateLimited, explain_flags, facts_for, build_messages,
                                   template_narrative, unsupported_numbers)

CFG = Config(Decimal("50000"), Decimal("72"), 3)


def mk(i, acct, amount, h):
    return Transaction(f"T{i}", acct, "CP-1", Decimal(str(amount)), "credit", datetime(2026, 1, 1, h, 0), "UPI")


def flags():
    t = [mk(1, "A", 20000, 8), mk(2, "A", 18000, 9), mk(3, "A", 15000, 10),
         mk(4, "A", 85000, 7),                      # at/over threshold: excluded by detector
         mk(5, "B", 1234, 8)]                       # unrelated account
    return detect_structuring(t, CFG)


class Fake:
    name = "fake"
    def __init__(self, replies): self.replies, self.prompts = list(replies), []
    def complete(self, system, user):
        self.prompts.append(user)
        r = self.replies.pop(0)
        if isinstance(r, Exception): raise r
        return r


NOSLEEP = dict(sleep=lambda s: None)


def test_prompt_contains_computed_summary_without_transaction_rows():
    f = flags()[0]
    _, user = build_messages(facts_for(f))
    assert '"transaction_count": 3' in user and "53,000.00" in user
    assert '"individual_credits_below_threshold": true' in user
    assert all(f'"{t.txn_id}"' not in user for t in f.transactions)
    assert '"transactions"' not in user and '"counterparty"' not in user and '"channel"' not in user
    assert "T4" not in user and "85,000" not in user      # excluded transaction never reaches the LLM
    assert "T5" not in user and "1,234" not in user       # other accounts never reach the LLM


def test_guard_accepts_faithful_narrative_and_marks_source_llm():
    f = flags()
    good = "ACC A received 3 credits totalling 53,000.00 between 2026-01-01 08:00 and 2026-01-01 10:00."
    out = explain_flags(f, Fake([good]), **NOSLEEP)
    assert out[0].source == "llm" and out[0].narrative == good


def test_guard_rejects_invented_number_and_falls_back_to_template():
    f = flags()
    out = explain_flags(f, Fake(["The account moved 98,000.00 in total."]), **NOSLEEP)
    assert out[0].source == "template" and "guard rejected" in out[0].fallback_reason


def test_unsupported_numbers_detects_only_new_numbers():
    facts = facts_for(flags()[0])
    assert unsupported_numbers(template_narrative(facts), facts) == set()
    assert unsupported_numbers("total 53,001.00", facts) == {Decimal("53001.00").normalize()}


def test_429_with_short_retry_after_retries_once_then_succeeds():
    slept = []
    ok = "Account A received 3 credits totalling 53,000.00, each below the threshold."
    out = explain_flags(flags(), Fake([RateLimited(2.0), ok]), sleep=slept.append)
    assert out[0].source == "llm" and 2.0 in slept


def test_429_with_long_retry_after_degrades_to_template_without_crashing():
    out = explain_flags(flags(), Fake([RateLimited(600.0)]), **NOSLEEP)
    assert out[0].source == "template" and "rate limited" in out[0].fallback_reason


def test_provider_error_degrades_to_template():
    out = explain_flags(flags(), Fake([ConnectionError("boom")]), **NOSLEEP)
    assert out[0].source == "template" and "llm error" in out[0].fallback_reason


def test_no_client_means_zero_llm_calls():
    out = explain_flags(flags(), None, **NOSLEEP)
    assert out[0].source == "template"
