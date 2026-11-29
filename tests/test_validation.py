from dataclasses import replace
from datetime import timedelta, timezone
from decimal import Decimal

import pytest

from structuring.detector import Config, detect_structuring, load_config, load_transactions
from test_detector import CFG, T0, tx


@pytest.mark.parametrize("field,value", [
    ("reporting_threshold", "NaN"), ("reporting_threshold", "Infinity"),
    ("reporting_threshold", 0), ("reporting_threshold", -1),
    ("reporting_threshold", True), ("rolling_window_hours", 0),
    ("rolling_window_hours", "NaN"), ("rolling_window_hours", "1e50"),
    ("rolling_window_hours", "0.00000000001"),
    ("min_transaction_count", 0), ("min_transaction_count", -1),
    ("min_transaction_count", 3.5), ("min_transaction_count", True),
    ("min_transaction_count", "3"),
])
def test_invalid_config_is_rejected(field, value):
    data = {"reporting_threshold": 50000, "rolling_window_hours": 72, "min_transaction_count": 3}
    data[field] = value
    with pytest.raises(ValueError, match=field):
        Config.from_dict(data)


def test_config_missing_field_has_clear_error():
    with pytest.raises(ValueError, match="config requires"):
        Config.from_dict({})


def test_config_json_decimal_is_not_parsed_through_float(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"reporting_threshold": 50000.00000000001, '
                    '"rolling_window_hours": 72, "min_transaction_count": 3}')
    assert load_config(path).reporting_threshold == Decimal("50000.00000000001")


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "-1", "0"])
def test_invalid_amount_is_rejected(amount):
    with pytest.raises(ValueError, match="amount"):
        tx(1, amount)


def test_duplicate_id_cannot_create_a_false_positive():
    deposit = tx(1, 20000)
    with pytest.raises(ValueError, match="duplicate txn_id"):
        detect_structuring([deposit] * 3, CFG)


def test_mixed_naive_and_aware_timestamps_are_rejected():
    aware = replace(tx(2, 20000), timestamp=T0.replace(tzinfo=timezone.utc))
    with pytest.raises(ValueError, match="cannot mix"):
        detect_structuring([tx(1, 20000), aware], CFG)


def test_timezone_offsets_are_normalized_to_utc_before_windowing():
    india = timezone(timedelta(hours=5, minutes=30))
    start = T0.replace(tzinfo=timezone.utc)
    deposits = [replace(tx(i, 20000), timestamp=(start + timedelta(hours=h)).astimezone(zone))
                for i, h, zone in [(1, 0, timezone.utc), (2, 36, india), (3, 72, india)]]
    flag = detect_structuring(deposits, CFG)[0]
    assert flag.window_start == start
    assert flag.window_end == start + timedelta(hours=72)
    assert flag.window_end.tzinfo == timezone.utc


def test_window_boundary_is_exact_to_the_microsecond():
    cfg = Config(Decimal("50000"), Decimal("0.0000000025"), 3)  # exactly 9 microseconds
    deposits = [replace(tx(i, 20000), timestamp=T0 + timedelta(microseconds=us))
                for i, us in [(1, 0), (2, 4), (3, 9)]]
    assert detect_structuring(deposits, cfg)[0].span_microseconds == 9
    deposits[-1] = replace(deposits[-1], timestamp=T0 + timedelta(microseconds=10))
    assert detect_structuring(deposits, cfg) == []


HEADER = "txn_id,account_id,counterparty,amount,direction,timestamp,channel\n"


@pytest.mark.parametrize("body,match", [
    ("T1,A,CP,NaN,credit,2026-01-01T00:00:00,UPI\n", "amount"),
    ("T1,A,CP,100,unknown,2026-01-01T00:00:00,UPI\n", "direction"),
    ("T1,A,CP,100,credit,bad-date,UPI\n", "Invalid isoformat"),
    ("T1,,CP,100,credit,2026-01-01T00:00:00,UPI\n", "account_id"),
    ("T1,A,CP,100,credit,2026-01-01T00:00:00\n", "CSV fields"),
])
def test_csv_errors_include_line_number(tmp_path, body, match):
    path = tmp_path / "bad.csv"
    path.write_text(HEADER + body)
    with pytest.raises(ValueError, match=f"CSV line 2: .*{match}"):
        load_transactions(path)


def test_csv_duplicate_ids_are_rejected(tmp_path):
    path = tmp_path / "duplicate.csv"
    row = "T1,A,CP,100,credit,2026-01-01T00:00:00,UPI\n"
    path.write_text(HEADER + row * 2)
    with pytest.raises(ValueError, match="CSV line 3: duplicate txn_id"):
        load_transactions(path)


def test_csv_utf8_bom_and_header_only_file(tmp_path):
    path = tmp_path / "empty.csv"
    path.write_text(HEADER, encoding="utf-8-sig")
    assert load_transactions(path) == []
    assert detect_structuring([], CFG) == []


def test_missing_csv_columns_are_rejected(tmp_path):
    path = tmp_path / "missing.csv"
    path.write_text("txn_id,amount\nT1,100\n")
    with pytest.raises(ValueError, match="missing required columns"):
        load_transactions(path)


def test_duplicate_csv_headers_are_rejected(tmp_path):
    path = tmp_path / "duplicate-header.csv"
    path.write_text(HEADER.rstrip() + ",amount\n")
    with pytest.raises(ValueError, match="duplicate column"):
        load_transactions(path)
