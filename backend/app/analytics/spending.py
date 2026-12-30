"""Category breakdowns, month-on-month trends and budget tracking."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Transaction
from ..money import to_major
from . import budgets as budgets_mod
from .common import (
    account_map,
    days_in_month,
    full_months,
    is_income,
    load_transactions,
    month_bounds,
    month_key,
    month_keys_back,
    pct_change,
    spend_value,
)


def category_breakdown(db: Session, start: dt.date, end: dt.date) -> dict:
    txns = load_transactions(db, start=start, end=end)
    totals: dict[str, int] = defaultdict(int)
    counts: dict[str, int] = defaultdict(int)
    for txn in txns:
        if value := spend_value(txn):
            totals[txn.category] += value
            counts[txn.category] += 1
    # Every category counts towards the total, as on Cash flow: refunds for
    # something bought earlier can push one below nothing, and dropping it
    # would make this total disagree with every other screen.
    grand = sum(totals.values())
    # A category with nothing left after refunds has no bar to draw.
    shown = {category: amount for category, amount in totals.items() if amount > 0}
    positive = sum(shown.values())
    rows = [
        {
            "category": category,
            "total": to_major(amount),
            "total_minor": amount,
            "transactions": counts[category],
            "share": round(amount / positive * 100, 1) if positive else 0.0,
        }
        for category, amount in sorted(shown.items(), key=lambda kv: kv[1], reverse=True)
    ]
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "total_spend": to_major(grand),
        "categories": rows,
        "refunds_outweigh": [
            {"category": category, "total": to_major(amount)}
            for category, amount in sorted(totals.items(), key=lambda kv: kv[1])
            if amount < 0
        ],
    }


def monthly_trend(db: Session, months: int = 12) -> dict:
    keys = month_keys_back(months)
    start, _ = month_bounds(keys[0])
    txns = load_transactions(db, start=start)

    buckets: dict[str, dict[str, int]] = {k: {"income": 0, "spend": 0} for k in keys}
    for txn in txns:
        key = month_key(txn.booked_on)
        if key not in buckets:
            continue
        if value := spend_value(txn):
            buckets[key]["spend"] += value
        elif is_income(txn):
            buckets[key]["income"] += txn.amount_minor

    series = []
    for key in keys:
        income = buckets[key]["income"]
        spend = buckets[key]["spend"]
        series.append(
            {
                "month": key,
                "income": to_major(income),
                "spend": to_major(spend),
                "net": to_major(income - spend),
                "savings_rate": round((income - spend) / income * 100, 1) if income else None,
            }
        )
    return {"months": series}


def category_trend(db: Session, months: int = 6, limit: int = 8) -> dict:
    """Per-category spend by month, plus how the latest month compares.

    On the 3rd of the month, comparing three days of spending against whole
    previous months would say every category has collapsed. The comparison is
    therefore like-for-like: month-to-date now against the same stretch of each
    previous month. `series` stays as full months, for the chart.
    """
    keys = month_keys_back(months)
    start, _ = month_bounds(keys[0])
    txns = load_transactions(db, start=start)

    today = dt.date.today()
    current, *previous = list(reversed(keys))
    # The average leaves out months some of your accounts have no data for.
    previous = full_months(db, sorted(previous)) or previous
    partial = month_key(today) == current
    cutoff_day = today.day if partial else 31

    full: dict[str, dict[str, int]] = defaultdict(lambda: dict.fromkeys(keys, 0))
    to_date: dict[str, dict[str, int]] = defaultdict(lambda: dict.fromkeys(keys, 0))
    for txn in txns:
        key = month_key(txn.booked_on)
        value = spend_value(txn)
        if key not in full[txn.category] or not value:
            continue
        full[txn.category][key] += value
        if txn.booked_on.day <= cutoff_day:
            to_date[txn.category][key] += value

    rows = []
    for category, by_month in full.items():
        now = to_date[category][current]
        history = [to_date[category][k] for k in previous]
        average = sum(history) / len(history) if history else 0
        if now == 0 and average == 0:
            continue  # nothing to compare — don't pad the table with zeroes
        rows.append(
            {
                "category": category,
                "current": to_major(now),
                "average": to_major(int(average)),
                "change_pct": pct_change(now, average),
                "change": to_major(int(now - average)),
                "series": [{"month": k, "total": to_major(by_month[k])} for k in keys],
            }
        )

    rows.sort(key=lambda r: r["current"], reverse=True)
    return {
        "months": keys,
        "current_month": current,
        "comparison": "month-to-date" if partial else "full-month",
        "through_day": cutoff_day if partial else None,
        "categories": rows[:limit],
    }


def top_merchants(db: Session, start: dt.date, end: dt.date, limit: int = 15) -> dict:
    txns = load_transactions(db, start=start, end=end)
    totals: dict[str, int] = defaultdict(int)
    counts: dict[str, int] = defaultdict(int)
    labels: dict[str, str] = {}
    categories: dict[str, str] = {}
    for txn in txns:
        if not (value := spend_value(txn)):
            continue
        key = txn.merchant_key or txn.merchant.lower()
        totals[key] += value
        counts[key] += 1
        labels.setdefault(key, txn.merchant)
        categories.setdefault(key, txn.category)
    totals = {key: amount for key, amount in totals.items() if amount > 0}

    rows = [
        {
            "merchant": labels[key],
            "merchant_key": key,
            "category": categories[key],
            "total": to_major(amount),
            "transactions": counts[key],
            "average": to_major(int(amount / counts[key])),
        }
        for key, amount in sorted(totals.items(), key=lambda kv: kv[1], reverse=True)[:limit]
    ]
    return {"merchants": rows}


def budget_status(db: Session, key: str | None = None) -> dict:
    key = key or month_key(dt.date.today())
    start, end = month_bounds(key)
    today = dt.date.today()
    txns = load_transactions(db, start=start, end=end)

    spent: dict[str, int] = defaultdict(int)
    for txn in txns:
        if value := spend_value(txn):
            spent[txn.category] += value

    total_days = days_in_month(key)
    elapsed = min(today.day, total_days) if month_key(today) == key else total_days

    # Each budget against your own pace through the month, learned from
    # recent months (budgets.py): rent paid on the 1st isn't overspending.
    rows = budgets_mod.budget_rows(db, key, min(today, end))

    budgeted = {r["category"] for r in rows}
    unbudgeted = [
        {"category": category, "spent": to_major(amount)}
        for category, amount in sorted(spent.items(), key=lambda kv: kv[1], reverse=True)
        if category not in budgeted and amount > 0
    ]
    return {
        "month": key,
        "days_elapsed": elapsed,
        "days_in_month": total_days,
        "budgets": rows,
        "unbudgeted": unbudgeted,
        "total_spent": to_major(sum(spent.values())),
    }


def account_spend(db: Session, start: dt.date, end: dt.date) -> dict:
    txns = load_transactions(db, start=start, end=end)
    accounts = account_map(db)
    totals: dict[int, int] = defaultdict(int)
    for txn in txns:
        if value := spend_value(txn):
            totals[txn.account_id] += value
    rows = [
        {
            "account": accounts[aid].name if aid in accounts else f"Account {aid}",
            "institution": accounts[aid].institution_name if aid in accounts else "",
            "total": to_major(amount),
        }
        for aid, amount in sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
    ]
    return {"accounts": rows}


def uncategorised_count(db: Session) -> int:
    return len([t for t in db.scalars(select(Transaction).where(Transaction.category == "Uncategorised"))])
