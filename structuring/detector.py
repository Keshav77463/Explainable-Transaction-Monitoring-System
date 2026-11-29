"""Deterministic structuring detector.

Pure functions only: no network, no LLM, no clock, no randomness. Same input
and config always produce the same flags, in the same order.

Rule (all must hold for a window of one account's transactions):
  1. every transaction is a credit with 0 < amount < reporting_threshold  (STRICT <)
  2. all transactions fall within a window of rolling_window_hours
     (last - first <= window, i.e. the boundary is INCLUSIVE)
  3. count >= min_transaction_count
  4. sum(amount) > reporting_threshold                                    (STRICT >)

Money is Decimal end to end; floats never touch an amount.
"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Iterable

CREDIT = "credit"


@dataclass(frozen=True)
class Config:
    reporting_threshold: Decimal
    rolling_window_hours: Decimal
    min_transaction_count: int

    def __post_init__(self) -> None:
        for field in ("reporting_threshold", "rolling_window_hours"):
            try:
                value = Decimal(str(getattr(self, field)))
            except InvalidOperation as exc:
                raise ValueError(f"{field} must be a finite positive number") from exc
            if not value.is_finite() or value <= 0:
                raise ValueError(f"{field} must be a finite positive number")
            object.__setattr__(self, field, value)
        if (isinstance(self.min_transaction_count, bool)
                or not isinstance(self.min_transaction_count, int)
                or self.min_transaction_count < 1):
            raise ValueError("min_transaction_count must be a positive integer")
        # datetime has microsecond resolution. Reject unsupported precision instead
        # of silently rounding the inclusive time boundary through a float.
        micros = self.rolling_window_hours * Decimal(3_600_000_000)
        if micros != micros.to_integral_value():
            raise ValueError("rolling_window_hours must resolve to whole microseconds")
        try:
            timedelta(microseconds=int(micros))
        except OverflowError as exc:
            raise ValueError("rolling_window_hours exceeds datetime's supported range") from exc

    @property
    def window(self) -> timedelta:
        return timedelta(microseconds=int(self.rolling_window_hours * Decimal(3_600_000_000)))

    @classmethod
    def from_dict(cls, d: dict) -> "Config":
        try:
            return cls(d["reporting_threshold"], d["rolling_window_hours"], d["min_transaction_count"])
        except (KeyError, TypeError) as exc:
            raise ValueError("config requires reporting_threshold, rolling_window_hours and min_transaction_count") from exc


@dataclass(frozen=True)
class Transaction:
    txn_id: str
    account_id: str
    counterparty: str
    amount: Decimal
    direction: str
    timestamp: datetime
    channel: str

    def __post_init__(self) -> None:
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite():
            raise ValueError("transaction amount must be a finite Decimal")
        if self.amount <= 0:
            raise ValueError("transaction amount must be positive; use direction for debits")
        if self.direction not in {"credit", "debit"}:
            raise ValueError("transaction direction must be credit or debit")
        if not isinstance(self.timestamp, datetime):
            raise ValueError("transaction timestamp must be a datetime")
        for field in ("txn_id", "account_id", "counterparty", "channel"):
            value = getattr(self, field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"transaction {field} must not be blank")
        if self.timestamp.utcoffset() is not None:
            object.__setattr__(self, "timestamp", self.timestamp.astimezone(timezone.utc))


@dataclass(frozen=True)
class Flag:
    """Exact evidence for one flagged episode. Everything the explainer may say."""
    account_id: str
    transactions: tuple[Transaction, ...]
    total: Decimal
    window_start: datetime
    window_end: datetime
    # echo of the rule that produced the flag, so the evidence is self-contained
    reporting_threshold: Decimal
    rolling_window_hours: Decimal
    min_transaction_count: int

    @property
    def count(self) -> int:
        return len(self.transactions)

    @property
    def span_hours(self) -> Decimal:
        return Decimal(self.span_microseconds) / Decimal(3_600_000_000)

    @property
    def span_microseconds(self) -> int:
        span = self.window_end - self.window_start
        return (span.days * 86400 + span.seconds) * 1_000_000 + span.microseconds


# ---------------------------------------------------------------- loading (I/O kept out of the detector)

def load_config(path: str) -> Config:
    with open(path, encoding="utf-8") as f:
        return Config.from_dict(json.load(f, parse_float=Decimal))


def load_transactions(path: str) -> list[Transaction]:
    out = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        required = {"txn_id", "account_id", "counterparty", "amount", "direction", "timestamp", "channel"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError(f"CSV is missing required columns: {', '.join(sorted(required - set(reader.fieldnames or [])))}")
        if len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError("CSV contains duplicate column names")
        seen_ids: set[str] = set()
        aware = None
        for row in reader:
            try:
                if None in row or any(row.get(name) is None for name in required):
                    raise ValueError("wrong number of CSV fields")
                t = Transaction(
                    txn_id=row["txn_id"].strip(),
                    account_id=row["account_id"].strip(),
                    counterparty=row["counterparty"].strip(),
                    amount=Decimal(row["amount"].strip()),
                    direction=row["direction"].strip().lower(),
                    timestamp=datetime.fromisoformat(row["timestamp"].strip()),
                    channel=row["channel"].strip(),
                )
                aware = _check_input(t, seen_ids, aware)
                out.append(t)
            except (ValueError, InvalidOperation) as exc:
                raise ValueError(f"CSV line {reader.line_num}: {exc}") from exc
    return out


def _check_input(t: Transaction, seen_ids: set[str], aware: bool | None) -> bool:
    if t.txn_id in seen_ids:
        raise ValueError(f"duplicate txn_id: {t.txn_id}")
    seen_ids.add(t.txn_id)
    current_aware = t.timestamp.utcoffset() is not None
    if aware is not None and current_aware != aware:
        raise ValueError("cannot mix timezone-aware and timezone-naive timestamps")
    return current_aware


# ---------------------------------------------------------------- the detector

def is_candidate(t: Transaction, cfg: Config) -> bool:
    """Rule 1. A deposit AT the threshold is not 'below' it, so it is excluded."""
    return t.direction == CREDIT and Decimal(0) < t.amount < cfg.reporting_threshold


def detect_structuring(transactions: Iterable[Transaction], cfg: Config) -> list[Flag]:
    by_account: dict[str, list[Transaction]] = defaultdict(list)
    seen_ids: set[str] = set()
    aware = None
    for t in transactions:
        aware = _check_input(t, seen_ids, aware)
        if is_candidate(t, cfg):
            by_account[t.account_id].append(t)

    flags: list[Flag] = []
    for account_id in sorted(by_account):
        txns = sorted(by_account[account_id], key=lambda t: (t.timestamp, t.txn_id))
        flags.extend(_detect_account(account_id, txns, cfg))
    return flags


def _detect_account(account_id: str, txns: list[Transaction], cfg: Config) -> list[Flag]:
    window = cfg.window
    # For each right edge, the longest window ending there (two pointers).
    # Amounts are positive, so count and sum only grow as the window grows:
    # if ANY window ending at `right` qualifies, the longest one does too.
    flags: list[Flag] = []
    best: tuple[int, int, Decimal] | None = None
    episode_end = -1
    left = 0
    total = Decimal(0)
    for right, txn in enumerate(txns):
        total += txn.amount
        while txns[right].timestamp - txns[left].timestamp > window:  # inclusive boundary
            total -= txns[left].amount
            left += 1
        count = right - left + 1
        if count >= cfg.min_transaction_count and total > cfg.reporting_threshold:
            candidate = (left, right, total)
            # Keep only the best bounds, not prefix sums or all qualifying windows.
            # Exact ties retain the earlier right edge because traversal is sorted.
            if best is not None and left > episode_end:
                flags.append(_make_flag(account_id, txns, best, cfg))
                best = None
            if best is None or (total, -left) > (best[2], -best[0]):
                best = candidate
            episode_end = right
    if best is not None:
        flags.append(_make_flag(account_id, txns, best, cfg))
    return flags


def _make_flag(account_id, txns, bounds, cfg) -> Flag:
    left, right, total = bounds
    chosen = tuple(txns[left : right + 1])
    return Flag(
        account_id=account_id,
        transactions=chosen,
        total=total,
        window_start=chosen[0].timestamp,
        window_end=chosen[-1].timestamp,
        reporting_threshold=cfg.reporting_threshold,
        rolling_window_hours=cfg.rolling_window_hours,
        min_transaction_count=cfg.min_transaction_count,
    )
