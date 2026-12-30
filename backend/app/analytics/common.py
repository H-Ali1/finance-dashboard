"""Shared loading + date helpers for the analytics modules.

At personal-finance scale (tens of thousands of rows at most) it is clearer and
fast enough to pull transactions into Python and aggregate there, rather than
hand-writing a different GROUP BY for every view.
"""

from __future__ import annotations

import calendar
import copy
import datetime as dt
import functools
import inspect
from collections import defaultdict
from statistics import median

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from ..models import Account, Transaction
from ..services.categorise import INCOME_CATEGORIES, NOT_SPENDING_OR_INCOME

EXCLUDED_FROM_SPEND = NOT_SPENDING_OR_INCOME
# Categories that aren't spending: moving your own money, and income.
NOT_SPENDING = NOT_SPENDING_OR_INCOME | INCOME_CATEGORIES


_CACHE = "analytics_cache"


@event.listens_for(Session, "after_commit")
@event.listens_for(Session, "after_rollback")
@event.listens_for(Session, "after_flush")
def _forget_cached(session: Session, *_) -> None:
    session.info.pop(_CACHE, None)


def per_request(fn):
    """Work a result out once per request (one database session), however
    many views ask for it: one dashboard load wanted the same recurring
    payments nine times. Any write starts afresh, and every caller gets its
    own copy to change."""

    signature = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(db: Session, *args, **kwargs):
        cache = db.info.setdefault(_CACHE, {})
        bound = signature.bind(db, *args, **kwargs)
        bound.apply_defaults()  # cashflow(db) and cashflow(db, 12) are the same question
        key = (fn.__module__, fn.__qualname__, tuple(list(bound.arguments.items())[1:]))
        if key not in cache:
            cache[key] = fn(db, *args, **kwargs)
        return copy.deepcopy(cache[key])

    return wrapper


def month_key(day: dt.date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def month_bounds(key: str) -> tuple[dt.date, dt.date]:
    year, month = (int(p) for p in key.split("-"))
    last = calendar.monthrange(year, month)[1]
    return dt.date(year, month, 1), dt.date(year, month, last)


def month_keys_back(count: int, *, end: dt.date | None = None) -> list[str]:
    end = end or dt.date.today()
    keys = []
    year, month = end.year, end.month
    for _ in range(count):
        keys.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return list(reversed(keys))


def load_transactions(
    db: Session,
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
    include_transfers: bool = False,
    include_pending: bool = True,
) -> list[Transaction]:
    # Accounts taken out of the totals (a duplicate, a closed account) don't count.
    stmt = (
        select(Transaction)
        .join(Account, Account.id == Transaction.account_id)
        .where(Transaction.excluded.is_(False), Account.is_active.is_(True))
    )
    if start:
        stmt = stmt.where(Transaction.booked_on >= start)
    if end:
        stmt = stmt.where(Transaction.booked_on <= end)
    if not include_transfers:
        stmt = stmt.where(Transaction.is_transfer.is_(False))
    if not include_pending:
        stmt = stmt.where(Transaction.status == "booked")
    return list(db.scalars(stmt.order_by(Transaction.booked_on.desc())))


# An account whose payments start by this day has the whole month.
FULL_MONTH_START_DAY = 3
# An account with less of your recent money than this (a card just opened, one
# you barely use) doesn't make earlier months incomplete.
MAIN_ACCOUNT_SHARE = 0.1
RECENT_DAYS = 90
# Fewer full months than this aren't enough for an average.
MIN_FULL_MONTHS = 2


def _first_full_month(start: dt.date) -> str:
    if start.day <= FULL_MONTH_START_DAY:
        return month_key(start)
    return month_key(start.replace(day=28) + dt.timedelta(days=4))


@per_request
def _history_starts(db: Session) -> tuple[str, str] | None:
    """The first full month with any payments, and the first with payments
    from every account you mainly use."""
    recent = dt.date.today() - dt.timedelta(days=RECENT_DAYS)
    first: dict[int, dt.date] = {}
    used: dict[int, int] = defaultdict(int)
    for txn in load_transactions(db, include_transfers=True):
        first[txn.account_id] = min(txn.booked_on, first.get(txn.account_id, txn.booked_on))
        if txn.booked_on >= recent and not txn.is_transfer and (spend_value(txn) or is_income(txn)):
            used[txn.account_id] += abs(txn.amount_minor)
    if not first:
        return None
    total = sum(used.values())
    main = [first[a] for a, amount in used.items() if amount >= MAIN_ACCOUNT_SHARE * total]
    earliest = _first_full_month(min(first.values()))
    return earliest, max(map(_first_full_month, main), default=earliest)


def full_months(db: Session, keys: list[str]) -> list[str]:
    """Which of these past months are fit for an average. A bank connected
    later leaves its bills and spending out of the months before, which would
    make a usual month look far cheaper than it is."""
    starts = _history_starts(db)
    if starts is None:
        return []
    earliest, every_account = starts
    whole = [k for k in keys if k >= every_account]
    return whole if len(whole) >= MIN_FULL_MONTHS else [k for k in keys if k >= earliest]


def is_spend(txn: Transaction) -> bool:
    """A payment out, for spending. Per-payment checks (recurring bills,
    unusual payments) look at these."""
    return txn.amount_minor < 0 and txn.category not in NOT_SPENDING


def is_refund(txn: Transaction) -> bool:
    """Money back from somewhere you spend: it keeps that category."""
    return txn.amount_minor > 0 and txn.category not in NOT_SPENDING


def spend_value(txn: Transaction) -> int:
    """What a transaction adds to spending, in pence: a payment adds, a
    refund takes away, income and your own transfers count for nothing.
    Totals use this, so a returned purchase isn't spending or income."""
    return 0 if txn.category in NOT_SPENDING else -txn.amount_minor


def is_income(txn: Transaction) -> bool:
    """Money in that was earned or given: not a refund, not your own money
    coming back from another account."""
    return txn.amount_minor > 0 and txn.category in INCOME_CATEGORIES


def spend_minor(txns) -> int:
    """Positive number: how much went out, less refunds."""
    return sum(spend_value(t) for t in txns)


def income_minor(txns) -> int:
    return sum(t.amount_minor for t in txns if is_income(t))


def account_map(db: Session) -> dict[int, Account]:
    return {a.id: a for a in db.scalars(select(Account))}


def robust_stats(values: list[float]) -> tuple[float, float]:
    """(median, median absolute deviation) — outlier-resistant, unlike mean/stdev."""
    if not values:
        return 0.0, 0.0
    med = median(values)
    mad = median([abs(v - med) for v in values]) or 0.0
    return med, mad


def pct_change(current: float, previous: float) -> float | None:
    if not previous:
        return None
    return round((current - previous) / abs(previous) * 100, 1)


def project_month_total(spent_to_date: int, elapsed: int, total_days: int, historical_month_avg: int) -> int:
    """Estimate a full month's total from a partial month.

    Naively scaling day-2 spending by 15 says you'll spend fifteen rents this
    month. Instead the daily rate is a blend of what you've actually done so far
    and your historical rate, weighted by how much of the month has elapsed — so
    early in the month history dominates, and by the end it doesn't count at all.
    """
    remaining = max(total_days - elapsed, 0)
    if elapsed <= 0:
        return historical_month_avg
    if remaining == 0:
        return spent_to_date

    weight = elapsed / total_days
    daily = weight * (spent_to_date / elapsed) + (1 - weight) * (historical_month_avg / total_days)
    return int(spent_to_date + daily * remaining)


def days_in_month(key: str) -> int:
    start, end = month_bounds(key)
    return end.day
