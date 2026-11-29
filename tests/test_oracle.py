"""Compare the optimized scan with exhaustive windows, independently of its pointers."""
import random
from decimal import Decimal

from structuring.detector import Config, detect_structuring
from test_detector import tx


def exhaustive(transactions, cfg):
    output = []
    for account in sorted({t.account_id for t in transactions}):
        deposits = sorted((t for t in transactions if t.account_id == account
                           and t.direction == "credit" and 0 < t.amount < cfg.reporting_threshold),
                          key=lambda t: (t.timestamp, t.txn_id))
        candidates = []
        for right in range(len(deposits)):
            for left in range(right + 1):
                evidence = deposits[left:right + 1]
                total = sum((t.amount for t in evidence), Decimal(0))
                if (len(evidence) >= cfg.min_transaction_count
                        and evidence[-1].timestamp - evidence[0].timestamp <= cfg.window
                        and total > cfg.reporting_threshold):
                    candidates.append((left, right, total))
        episodes = []
        for candidate in candidates:
            if not episodes or candidate[0] > max(c[1] for c in episodes[-1]):
                episodes.append([])
            episodes[-1].append(candidate)
        for episode in episodes:
            left, right, total = max(episode, key=lambda c: (c[2], -c[0], -c[1]))
            output.append((account, tuple(t.txn_id for t in deposits[left:right + 1]), total))
    return output


def test_sliding_window_matches_exhaustive_search_on_generated_data():
    rng = random.Random(7421)
    for _ in range(150):
        cfg = Config(Decimal(rng.choice([100, 500, 1000])), Decimal(rng.choice([1, 24, 72])), rng.randint(2, 5))
        transactions = [tx(i, Decimal(rng.randrange(1, 100000)) / 100,
                           hours=rng.randrange(200), acct=rng.choice(["A", "B"]),
                           direction=rng.choice(["credit", "credit", "debit"]))
                        for i in range(rng.randrange(1, 35))]
        expected = exhaustive(transactions, cfg)
        rng.shuffle(transactions)
        actual = [(f.account_id, tuple(t.txn_id for t in f.transactions), f.total)
                  for f in detect_structuring(transactions, cfg)]
        assert actual == expected
