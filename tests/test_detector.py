from datetime import datetime, timedelta
from decimal import Decimal

from structuring.detector import (Config, Transaction, detect_structuring,
                                  load_config, load_transactions)

CFG = Config(Decimal("50000"), Decimal("72"), 3)
T0 = datetime(2026, 1, 1, 8, 0)


def tx(i, amount, hours=0.0, acct="A", direction="credit", minutes=0):
    return Transaction(f"T{i}", acct, "CP", Decimal(str(amount)), direction,
                       T0 + timedelta(hours=hours, minutes=minutes), "NEFT")


def ids(flags):
    return [[t.txn_id for t in f.transactions] for f in flags]


def test_clear_structuring_is_flagged_with_exact_evidence():
    flags = detect_structuring([tx(1, 20000, 0), tx(2, 18000, 5), tx(3, 15000, 10)], CFG)
    assert len(flags) == 1
    f = flags[0]
    assert (f.account_id, f.count, f.total) == ("A", 3, Decimal("53000"))
    assert ids(flags) == [["T1", "T2", "T3"]]
    assert (f.window_start, f.window_end) == (T0, T0 + timedelta(hours=10))


def test_sum_not_above_threshold_is_not_flagged():
    assert detect_structuring([tx(1, 15000, 0), tx(2, 15000, 1), tx(3, 15000, 2)], CFG) == []


def test_below_minimum_count_is_not_flagged_even_if_sum_exceeds_threshold():
    assert detect_structuring([tx(1, 30000, 0), tx(2, 30000, 1)], CFG) == []


def test_EDGE_deposit_exactly_at_threshold_is_not_below_threshold():
    # Why: the spec says each deposit must be *below* the threshold. Three deposits of exactly
    # 50,000 sum to 150,000 and would flag under a sloppy `<=`; a deposit AT the threshold is
    # itself a reportable amount, not an attempt to stay under it. This is the shape of the
    # provided near-miss ACC-2001.
    assert detect_structuring([tx(1, 50000, 0), tx(2, 50000, 11), tx(3, 50000, 22)], CFG) == []


def test_EDGE_at_threshold_deposit_is_excluded_from_evidence_not_just_ignored():
    # Mirrors ACC-1004: one 85,000 deposit among four sub-threshold ones. The account still
    # flags (the four sum > threshold) but the 85,000 deposit must NOT appear in the evidence.
    flags = detect_structuring(
        [tx(1, 85000, 0), tx(2, 13500, 6), tx(3, 12800, 14), tx(4, 14100, 22), tx(5, 12200, 30)], CFG)
    assert ids(flags) == [["T2", "T3", "T4", "T5"]]
    assert flags[0].total == Decimal("52600")


def test_EDGE_window_boundary_is_inclusive_at_exactly_72h_and_exclusive_one_minute_over():
    # Why: this is where off-by-one and `<` vs `<=` bugs live; the near-miss ACC-2002 spans
    # 72h01m. Chosen semantics: "within 72 hours" includes exactly 72h.
    on_edge = [tx(1, 20000, 0), tx(2, 20000, 36), tx(3, 20000, 72)]
    assert len(detect_structuring(on_edge, CFG)) == 1
    over = [tx(1, 20000, 0), tx(2, 20000, 36), tx(3, 20000, 72, minutes=1)]
    assert detect_structuring(over, CFG) == []


def test_EDGE_sum_exactly_equal_to_threshold_is_not_flagged_but_one_cent_over_is():
    # Decimal, not float: 0.01 over must be visible.
    assert detect_structuring([tx(1, 20000, 0), tx(2, 20000, 1), tx(3, "10000.00", 2)], CFG) == []
    assert len(detect_structuring([tx(1, 20000, 0), tx(2, 20000, 1), tx(3, "10000.01", 2)], CFG)) == 1


def test_debits_are_ignored():
    txns = [tx(1, 20000, 0, direction="debit"), tx(2, 20000, 1, direction="debit"), tx(3, 20000, 2, direction="debit")]
    assert detect_structuring(txns, CFG) == []


def test_accounts_are_never_combined():
    txns = [tx(1, 20000, 0, "A"), tx(2, 20000, 1, "B"), tx(3, 20000, 2, "C")]
    assert detect_structuring(txns, CFG) == []


def test_activity_split_across_two_windows_is_not_flagged():
    # Four 15k deposits, 40h apart: any 72h window holds only two of them.
    txns = [tx(i, 15000, i * 40) for i in range(4)]
    assert detect_structuring(txns, CFG) == []


def test_overlapping_windows_collapse_to_one_flag_with_a_valid_best_window():
    # Chain of 25k deposits every 30h. Many overlapping qualifying windows -> one episode, one flag,
    # and the reported evidence is a real window (<= 72h) with the largest total.
    txns = [tx(i, 25000, i * 30) for i in range(6)]
    flags = detect_structuring(txns, CFG)
    assert len(flags) == 1
    f = flags[0]
    assert f.count == 3 and f.total == Decimal("75000")
    assert f.window_end - f.window_start <= timedelta(hours=72)


def test_two_separate_episodes_on_one_account_give_two_flags():
    a = [tx(1, 20000, 0), tx(2, 20000, 1), tx(3, 20000, 2)]
    b = [tx(4, 20000, 1000), tx(5, 20000, 1001), tx(6, 20000, 1002)]
    assert ids(detect_structuring(a + b, CFG)) == [["T1", "T2", "T3"], ["T4", "T5", "T6"]]


def test_config_is_respected_not_hardcoded():
    txns = [tx(1, 600, 0), tx(2, 600, 1), tx(3, 600, 2)]
    assert detect_structuring(txns, CFG) == []
    assert len(detect_structuring(txns, Config(Decimal("1000"), Decimal("72"), 3))) == 1
    assert detect_structuring(txns, Config(Decimal("1000"), Decimal("1"), 3)) == []      # window too short
    assert detect_structuring(txns, Config(Decimal("1000"), Decimal("72"), 4)) == []     # min count too high


def test_deterministic_regardless_of_input_order():
    txns = [tx(1, 20000, 0), tx(2, 18000, 5), tx(3, 15000, 10), tx(4, 9000, 200), tx(5, 9000, 201)]
    assert detect_structuring(txns, CFG) == detect_structuring(list(reversed(txns)), CFG)


def test_provided_dataset_expected_results():
    flags = detect_structuring(load_transactions("data/transactions.csv"), load_config("data/config.json"))
    assert [f.account_id for f in flags] == [f"ACC-100{i}" for i in range(1, 7)]
    not_flagged = {"ACC-2001", "ACC-2002", "ACC-3011", "ACC-3012", "ACC-3013"}
    assert not not_flagged & {f.account_id for f in flags}
    acc1004 = next(f for f in flags if f.account_id == "ACC-1004")
    assert "T1012" not in [t.txn_id for t in acc1004.transactions]


def test_config_loads_values_from_dict_and_file(tmp_path):
    cfg = Config.from_dict({"reporting_threshold": 1000, "rolling_window_hours": 24, "min_transaction_count": 2})
    assert (cfg.reporting_threshold, cfg.rolling_window_hours, cfg.min_transaction_count) == (Decimal("1000"), Decimal("24"), 2)
    p = tmp_path / "c.json"
    p.write_text('{"reporting_threshold": 7, "rolling_window_hours": 5, "min_transaction_count": 9}')
    assert load_config(str(p)).reporting_threshold == Decimal("7")
