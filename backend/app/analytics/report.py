"""One month's spending, every figure traced to the payments behind it, and
checks on what could make the totals wrong.

The totals come from the same rules as every other screen (common.spend_value
over common.load_transactions), so the report can't disagree with them. What
it adds is the trail: each category's tally down to merchants and payments,
where all the money that left your accounts went (spending, your own
accounts, savings, left out), and checks for the usual ways a total goes
wrong: your own money counted as spending, money to someone else counted as
your own, the same payment twice, and payments the app never got.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Account, Connection, DismissedInsight, Transaction
from ..money import to_major
from ..services.categorise import INCOME_CATEGORIES
from ..services.transfers import _TRANSFER_WORDS, MIN_MINOR
from . import cashflow as cashflow_mod
from . import spending as spending_mod
from .anomalies import detect_duplicate_accounts
from .common import full_months, load_transactions, month_bounds, month_key, spend_value

# Dismissed lines are stored with the insights', under this prefix.
DISMISS_PREFIX = "report:"
# The same amount at the same place twice within this many days.
TWIN_DAYS = 3
TWIN_MIN_MINOR = 1000
# Pending this long, it has usually settled under another reference, or never will.
STALE_PENDING_DAYS = 7
# A file import this far short of the month's end is missing payments.
IMPORT_SLACK_DAYS = 3
# A bank feed not read for this long, in the month that's still going.
SYNC_SLACK_DAYS = 2
# A stretch this long with no payments, on an account that's usually busy.
QUIET_DAYS = 10
BUSY_PER_DAY = 0.5
# Uncategorised spending above this share of the month makes the tallies unreliable.
UNCATEGORISED_SHARE = 0.05
FILE_PROVIDERS = {"csv", "manual"}
SPENDING_KINDS = {"current", "credit_card"}
# Left off a bank's name to get what statements print ("Starling Bank" -> STARLING).
GENERIC_WORDS = {"bank", "uk", "plc", "ltd", "limited", "card", "cards", "the"}
# Other names banks print for an institution you have an account with.
INSTITUTION_ALIASES = {
    "american express": ("amex", "american express"),
    "trading 212": ("trading 212", "trading212", "t212"),
}


def report_months(db: Session) -> list[dict]:
    """Months with spending, newest first."""
    totals: dict[str, int] = defaultdict(int)
    counts: dict[str, int] = defaultdict(int)
    for txn in load_transactions(db):
        if value := spend_value(txn):
            key = month_key(txn.booked_on)
            totals[key] += value
            counts[key] += 1
    current = month_key(dt.date.today())
    return [
        {"month": key, "spending": to_major(totals[key]), "payments": counts[key], "complete": key < current}
        for key in sorted(totals, reverse=True)
    ]


def month_report(db: Session, key: str, *, today: dt.date | None = None) -> dict:
    today = today or dt.date.today()
    start, end = month_bounds(key)
    through = min(end, today)  # the month so far, when it's still going
    accounts = {a.id: a for a in db.scalars(select(Account))}
    dismissed = {
        k for k in db.scalars(select(DismissedInsight.key).where(DismissedInsight.key.startswith(DISMISS_PREFIX)))
    }

    counted = load_transactions(db, start=start, end=end)
    every = list(
        db.scalars(
            select(Transaction)
            .where(Transaction.booked_on >= start, Transaction.booked_on <= end)
            .order_by(Transaction.booked_on.desc(), Transaction.id.desc())
        )
    )

    def line(txn: Transaction) -> dict:
        account = accounts.get(txn.account_id)
        return {
            "id": txn.id,
            "date": txn.booked_on.isoformat(),
            # What it adds to spending: a payment adds, a refund takes away.
            "amount": to_major(-txn.amount_minor),
            "merchant": txn.merchant,
            "description": txn.description,
            "account": account.name if account else "",
            "category": txn.category,
            "set_by": txn.category_source,
            "status": txn.status,
        }

    categories = _tallies(counted, line)
    spending = sum(row["total_minor"] for row in categories)
    positive = sum(row["total_minor"] for row in categories if row["total_minor"] > 0)
    for row in categories:
        row["share"] = round(row["total_minor"] / positive * 100, 1) if positive and row["total_minor"] > 0 else None

    refunds = sum(t.amount_minor for t in counted if t.amount_minor > 0 and spend_value(t))
    money_out, buckets = _money_out(every, accounts, line)
    typical = _typical(db, key)

    checks = [
        _totals_agree(db, key, start, end, spending),
        _own_money(counted, accounts, dismissed, line),
        _unmatched_transfers(every, accounts, dismissed, line),
        _income_out(every, accounts, dismissed, line),
        _twins(counted, accounts, dismissed, line),
        _duplicate_accounts(db),
        _pending(counted, today, dismissed, line),
        _coverage(db, accounts, start, through, today),
        _uncategorised(categories, spending),
        _refunds_outweigh(categories),
        _inactive(every, accounts),
    ]
    checks = [c for c in checks if c is not None]

    for row in categories:
        row["total"] = to_major(row.pop("total_minor"))
        for merchant in row["merchants"]:
            merchant["total"] = to_major(merchant.pop("total_minor"))
    return {
        "month": key,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "complete": end < today,
        "through": through.isoformat(),
        "totals": {
            "spending": to_major(spending),
            "money_out": to_major(money_out),
            "spent_before_refunds": to_major(spending + refunds),
            "refunds": to_major(refunds),
            "payments": sum(row["payments"] for row in categories),
            "typical": to_major(typical) if typical is not None else None,
            "change_pct": round((spending - typical) / typical * 100, 1) if typical else None,
        },
        "categories": categories,
        "money_out": buckets,
        "checks": checks,
        "to_check": sum(1 for c in checks if c["status"] == "warn"),
    }


def _tallies(counted: list[Transaction], line) -> list[dict]:
    """Category -> merchants -> payments. Every category is kept, even one
    refunds pushed below nothing, so the tallies add up to the total."""
    by_category: dict[str, dict] = {}
    for txn in counted:
        if not (value := spend_value(txn)):
            continue
        row = by_category.setdefault(
            txn.category,
            {"category": txn.category, "total_minor": 0, "payments": 0, "refunds": 0, "_m": {}, "transactions": []},
        )
        row["total_minor"] += value
        row["payments"] += 1
        if txn.amount_minor > 0:
            row["refunds"] += 1
        merchant_key = txn.merchant_key or txn.merchant.lower()
        merchant = row["_m"].setdefault(
            merchant_key, {"merchant": txn.merchant, "merchant_key": merchant_key, "total_minor": 0, "payments": 0}
        )
        merchant["total_minor"] += value
        merchant["payments"] += 1
        row["transactions"].append(line(txn))
    rows = []
    for row in by_category.values():
        row["merchants"] = sorted(row.pop("_m").values(), key=lambda m: m["total_minor"], reverse=True)
        rows.append(row)
    return sorted(rows, key=lambda r: r["total_minor"], reverse=True)


def _money_out(every: list[Transaction], accounts: dict[int, Account], line) -> tuple[int, list[dict]]:
    """All the money that left your counted accounts, split by where it went.
    The parts add up to the whole."""
    order = [
        ("spending", "Spending"),
        ("own_accounts", "Moved between your own accounts"),
        ("savings", "Savings and investments"),
        ("transfer_unmatched", "Filed as a transfer, with no matching payment in"),
        ("income_category", "Filed under an income category"),
        ("left_out", "Left out by you or a rule"),
    ]
    totals = dict.fromkeys((k for k, _ in order), 0)
    counts = dict.fromkeys((k for k, _ in order), 0)
    lines: dict[str, list[dict]] = defaultdict(list)
    for txn in every:
        account = accounts.get(txn.account_id)
        if txn.amount_minor >= 0 or account is None or not account.is_active:
            continue
        if txn.excluded:
            part = "left_out"
        elif txn.is_transfer:
            part = "own_accounts"
        elif txn.category == "Savings & Investments":
            part = "savings"
        elif txn.category == "Transfers":
            part = "transfer_unmatched"
        elif txn.category in INCOME_CATEGORIES:
            part = "income_category"
        else:
            part = "spending"
        totals[part] -= txn.amount_minor
        counts[part] += 1
        if part != "spending":  # the spending itself is in the category tallies
            lines[part].append(line(txn))
    buckets = [
        {"key": k, "label": label, "total": to_major(totals[k]), "payments": counts[k], "transactions": lines[k]}
        for k, label in order
        if counts[k]
    ]
    return sum(totals.values()), buckets


def _typical(db: Session, key: str) -> int | None:
    """The median of up to six earlier full months that have spending."""
    totals: dict[str, int] = defaultdict(int)
    start, _ = month_bounds(key)
    earliest = dt.date(start.year - 1, start.month, 1)
    for txn in load_transactions(db, start=earliest, end=start - dt.timedelta(days=1)):
        if value := spend_value(txn):
            totals[month_key(txn.booked_on)] += value
    past = [totals[k] for k in full_months(db, sorted(totals))[-6:]]
    return int(median(past)) if past else None


def _check(key, status, title, detail, *, amount=None, transactions=None, actions=()) -> dict:
    return {
        "key": key,
        "status": status,  # ok | warn | info
        "title": title,
        "detail": detail,
        "amount": to_major(amount) if amount is not None else None,
        "transactions": transactions or [],
        # What each listed payment can be told: transfer, spending, leave_out, category
        "actions": list(actions),
    }


def _day(day: dt.date, *, year: bool = False) -> str:
    """1 Oct, or 1 Oct 2025: strftime's %-d is Linux-only."""
    return f"{day.day} {day:%b %Y}" if year else f"{day.day} {day:%b}"


def _plural(count: int, one: str, many: str | None = None) -> str:
    return f"{count} {one if count == 1 else (many or one + 's')}"


def _open(txns: list[Transaction], check: str, dismissed: set[str]) -> list[Transaction]:
    return [t for t in txns if f"{DISMISS_PREFIX}{check}:{t.id}" not in dismissed]


def _totals_agree(db: Session, key: str, start: dt.date, end: dt.date, spending: int) -> dict:
    """Every screen showing this month's spending should show the same figure."""
    shown = {
        "the Spending tab": round(spending_mod.category_breakdown(db, start, end)["total_spend"] * 100),
        "Budgets": round(spending_mod.budget_status(db, key)["total_spent"] * 100),
    }
    back = _months_between(key, month_key(dt.date.today())) + 1
    if 0 < back <= 24:
        flows = cashflow_mod._month_totals(db, back, set())  # recurring split doesn't change the total
        if key in flows:
            shown["Overview and Cash flow"] = flows[key]["spend"]
    off = {where: value for where, value in shown.items() if value != spending}
    if not off:
        return _check(
            "totals_agree",
            "ok",
            "Every screen shows the same total",
            "Overview, Cash flow, the Spending tab, Budgets and this report all add up the same payments the same way.",
            amount=spending,
        )
    where = ", ".join(f"{name} shows £{value / 100:,.2f}" for name, value in off.items())
    return _check(
        "totals_agree",
        "warn",
        "Screens disagree on this month's total",
        f"This report counts £{spending / 100:,.2f}, but {where}.",
        amount=max(abs(v - spending) for v in off.values()),
    )


def _months_between(earlier: str, later: str) -> int:
    (y1, m1), (y2, m2) = (map(int, earlier.split("-")), map(int, later.split("-")))
    return (y2 - y1) * 12 + (m2 - m1)


def _own_names(accounts: dict[int, Account]) -> re.Pattern | None:
    """The banks and cards you have accounts with, as they appear on statements."""
    names: set[str] = set()
    for account in accounts.values():
        institution = " ".join(w for w in (account.institution_name or "").lower().split() if w not in GENERIC_WORDS)
        if institution:
            names.update(INSTITUTION_ALIASES.get(institution, (institution,)))
    names.discard("")
    if not names:
        return None
    alternatives = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    return re.compile(rf"(?<![a-z0-9])({alternatives})(?![a-z0-9])", re.IGNORECASE)


def _mentions_own(txn: Transaction, names: re.Pattern | None) -> bool:
    text = f"{txn.merchant} {txn.description}"
    return bool(names and names.search(text))


def _looks_like_own_money(txn: Transaction, names: re.Pattern | None) -> bool:
    if txn.payment_type in ("card", "fee", "interest", "cash"):
        return False
    return (
        txn.payment_type == "internal"
        or bool(_TRANSFER_WORDS.search(txn.description or ""))
        or _mentions_own(txn, names)
    )


def _own_money(counted, accounts, dismissed, line) -> dict:
    """Your own money moving, counted as spending: paying a card off from a
    current account counts its purchases twice."""
    names = _own_names(accounts)
    cards = sorted({a.institution_name for a in accounts.values() if a.kind == "credit_card" and a.is_active})
    found = [t for t in counted if t.amount_minor <= -MIN_MINOR and spend_value(t) and _looks_like_own_money(t, names)]
    found = _open(found, "own_money", dismissed)
    if not found:
        return _check(
            "own_money",
            "ok",
            "No transfers or card repayments counted as spending",
            "Payments to your own accounts and cards are paired up and left out of spending.",
        )
    total = -sum(t.amount_minor for t in found)
    card_note = f" Purchases on {', '.join(cards)} are already counted from the card itself." if cards else ""
    return _check(
        "own_money",
        "warn",
        f"{_plural(len(found), 'payment')} counted as spending may be your own money moving",
        ("It mentions" if len(found) == 1 else "Each mentions")
        + " a transfer or a bank you have an account with, but no matching payment arrived in another of your "
        "accounts." + card_note + " If it's a transfer or a card repayment, say so and it leaves the total.",
        amount=total,
        transactions=[line(t) for t in found],
        actions=("transfer", "spending"),
    )


def _unmatched_transfers(every, accounts, dismissed, line) -> dict | None:
    """Filed as a transfer but nothing arrived anywhere: if it went to
    someone else, it's spending the total is missing."""
    rows = [
        t
        for t in every
        if t.amount_minor <= -MIN_MINOR
        and t.category == "Transfers"
        and not t.is_transfer
        and not t.excluded
        and (a := accounts.get(t.account_id)) is not None
        and a.is_active
    ]
    rows = _open(rows, "unmatched_transfer", dismissed)
    if not rows:
        return None
    names = _own_names(accounts)
    unknown = [t for t in rows if not _mentions_own(t, names)]
    return _check(
        "unmatched_transfer",
        "warn" if unknown else "info",
        f"{_plural(len(rows), 'payment')} filed as transfers, with no matching money in",
        ("It isn't" if len(rows) == 1 else "They aren't")
        + " counted as spending. That's right if the money went to an account of yours that isn't connected "
        "here; if it went to someone else (rent, a friend), give it a category so it counts.",
        amount=-sum(t.amount_minor for t in rows),
        transactions=[line(t) for t in rows],
        actions=("category", "mine"),
    )


def _income_out(every, accounts, dismissed, line) -> dict | None:
    """Money out filed under an income category counts as neither."""
    rows = [
        t
        for t in every
        if t.amount_minor < 0
        and t.category in INCOME_CATEGORIES
        and not t.is_transfer
        and not t.excluded
        and (a := accounts.get(t.account_id)) is not None
        and a.is_active
    ]
    rows = _open(rows, "income_out", dismissed)
    if not rows:
        return None
    return _check(
        "income_out",
        "warn",
        f"{_plural(len(rows), 'payment')} out filed under an income category",
        "Money going out isn't income, so these count as neither spending nor income. Give each a spending "
        "category, or say it's right.",
        amount=-sum(t.amount_minor for t in rows),
        transactions=[line(t) for t in rows],
        actions=("category", "fine"),
    )


def _twins(counted, accounts, dismissed, line) -> dict:
    """The same amount at the same place within a few days: often two real
    payments, sometimes one counted twice (a pending copy next to the settled
    one, or two statement files that overlap)."""
    groups: dict[tuple, list[Transaction]] = defaultdict(list)
    for txn in counted:
        if txn.amount_minor <= -TWIN_MIN_MINOR and spend_value(txn):
            groups[(txn.account_id, txn.merchant_key or txn.merchant.lower(), txn.amount_minor)].append(txn)
    found: list[Transaction] = []
    for rows in groups.values():
        rows.sort(key=lambda t: (t.booked_on, t.id))
        for first, second in zip(rows, rows[1:], strict=False):
            if (second.booked_on - first.booked_on).days <= TWIN_DAYS:
                found.append(second)  # the later one is the one to leave out
    found = _open(found, "twin", dismissed)
    if not found:
        return _check(
            "twin",
            "ok",
            "No payment appears twice",
            f"No two payments over £{TWIN_MIN_MINOR // 100} match on place, amount and account "
            f"within {TWIN_DAYS} days.",
        )
    return _check(
        "twin",
        "warn",
        f"{_plural(len(found), 'payment')} may be counted twice",
        ("It matches" if len(found) == 1 else "Each matches")
        + f" another at the same place, for the same amount, within {TWIN_DAYS} days. Often that's two real "
        "payments; if it's one payment twice, leave the copy out.",
        amount=-sum(t.amount_minor for t in found),
        transactions=[line(t) for t in found],
        actions=("leave_out", "fine"),
    )


def _duplicate_accounts(db: Session) -> dict | None:
    found = detect_duplicate_accounts(db)
    if not found:
        return None
    pairs = "; ".join(" and ".join(d["accounts"]) for d in found)
    return _check(
        "duplicate_accounts",
        "warn",
        "An account may be connected twice",
        f"{pairs}: most of their payments match, so that spending is counted twice. Untick 'Counted' for "
        "the copy, under Accounts on the Net worth tab.",
    )


def _pending(counted, today, dismissed, line) -> dict | None:
    pending = [t for t in counted if t.status == "pending" and spend_value(t)]
    if not pending:
        return None
    stale = _open([t for t in pending if (today - t.booked_on).days > STALE_PENDING_DAYS], "pending", dismissed)
    if stale:
        return _check(
            "pending",
            "warn",
            f"{_plural(len(stale), 'payment')} pending for over a week",
            "Banks usually settle a payment within days. One still pending may have settled under another "
            "reference (and be counted twice) or been cancelled. Leave it out if it never happened.",
            amount=sum(spend_value(t) for t in stale),
            transactions=[line(t) for t in stale],
            actions=("leave_out", "fine"),
        )
    return _check(
        "pending",
        "info",
        f"{_plural(len(pending), 'payment')} still pending",
        "Counted already. The amount can change a little when the bank settles it (fuel and hotels often do).",
        amount=sum(spend_value(t) for t in pending),
        transactions=[line(t) for t in pending],
    )


def _coverage(db: Session, accounts, start: dt.date, through: dt.date, today: dt.date) -> dict:
    """Payments the app never got: an account whose history starts after the
    month began, a statement not imported to the end, a feed not read lately,
    or a long quiet spell on a busy account."""
    connections = {c.id: c for c in db.scalars(select(Connection))}
    dates: dict[int, list[dt.date]] = defaultdict(list)
    for account_id, booked_on in db.execute(select(Transaction.account_id, Transaction.booked_on)):
        dates[account_id].append(booked_on)

    notes: list[tuple[str, str]] = []  # (warn | info, what)
    watched = 0
    for account in sorted(accounts.values(), key=lambda a: a.name):
        if not account.is_active or account.kind not in SPENDING_KINDS or not dates.get(account.id):
            continue
        watched += 1
        days = sorted(dates[account.id])
        first, last = days[0], days[-1]
        connection = connections.get(account.connection_id) if account.connection_id else None
        if connection is not None and connection.status in ("error", "expired"):
            notes.append(
                ("warn", f"{account.name} isn't syncing ({connection.status}), so recent payments may be missing.")
            )
        if first > through:
            # Maybe the account didn't exist yet; maybe its history wasn't fetched.
            notes.append(
                (
                    "info",
                    f"{account.name}: the app has nothing before {_day(first, year=True)}. If you had it then, "
                    "its spending isn't in this month.",
                )
            )
            continue
        if first > start:
            notes.append(
                (
                    "warn",
                    f"{account.name}: the app has nothing before {_day(first, year=True)}, part-way through the "
                    "month, so its spending before then is missing.",
                )
            )
        if account.provider in FILE_PROVIDERS:
            if last < through - dt.timedelta(days=IMPORT_SLACK_DAYS):
                notes.append(
                    ("warn", f"{account.name} is imported up to {_day(last)}; anything after that is missing.")
                )
        elif through == today:
            synced = [
                s
                for s in (account.balance_updated_at, connection.last_synced_at if connection else None)
                if s is not None
            ]
            if synced and max(synced).date() < today - dt.timedelta(days=SYNC_SLACK_DAYS):
                notes.append(("warn", f"{account.name} was last read on {_day(max(synced).date())}."))
        quiet = _longest_quiet(
            days, max(start, first), min(through, last) if account.provider in FILE_PROVIDERS else through
        )
        span = max((last - first).days, 1)
        if quiet and (quiet[1] - quiet[0]).days + 1 >= QUIET_DAYS and len(days) / span >= BUSY_PER_DAY:
            notes.append(
                (
                    "info",
                    f"{account.name} has no payments from {_day(quiet[0])} to {_day(quiet[1])}: a quiet spell, "
                    "or a gap in the bank feed.",
                )
            )
    if not notes:
        return _check(
            "coverage",
            "ok",
            "No gaps in the data",
            f"All {_plural(watched, 'spending account')} have payments through the whole of this month.",
        )
    return _check(
        "coverage",
        "warn" if any(status == "warn" for status, _ in notes) else "info",
        "Some payments may be missing",
        " ".join(text for _, text in notes),
    )


def _longest_quiet(days: list[dt.date], start: dt.date, end: dt.date) -> tuple[dt.date, dt.date] | None:
    """The longest run of days in [start, end] with no payment."""
    inside = sorted({d for d in days if start <= d <= end})
    edges = [start - dt.timedelta(days=1), *inside, end + dt.timedelta(days=1)]
    best = None
    for before, after in zip(edges, edges[1:], strict=False):
        if (after - before).days > 1:
            gap = (before + dt.timedelta(days=1), after - dt.timedelta(days=1))
            if best is None or (gap[1] - gap[0]) > (best[1] - best[0]):
                best = gap
    return best


def _uncategorised(categories: list[dict], spending: int) -> dict:
    row = next((r for r in categories if r["category"] == "Uncategorised"), None)
    if row is None or row["total_minor"] <= 0:
        return _check(
            "uncategorised",
            "ok",
            "Everything has a category",
            "Every payment this month is filed, so the category tallies are complete.",
        )
    share = row["total_minor"] / spending if spending > 0 else 1
    return _check(
        "uncategorised",
        "warn" if share > UNCATEGORISED_SHARE else "info",
        f"{_plural(row['payments'], 'payment')} without a category",
        ("It's" if row["payments"] == 1 else "They're")
        + f" in the total but in no category's tally ({round(share * 100)}% of the month). Give "
        + ("it" if row["payments"] == 1 else "them")
        + " a category below, or on the Spending tab where one choice files the whole merchant.",
        amount=row["total_minor"],
        transactions=row["transactions"],
        actions=("category",),
    )


def _refunds_outweigh(categories: list[dict]) -> dict | None:
    rows = [r for r in categories if r["total_minor"] < 0]
    if not rows:
        return None
    names = ", ".join(f"{r['category']} (£{-r['total_minor'] / 100:,.2f})" for r in rows)
    return _check(
        "refunds_outweigh",
        "info",
        "More came back than went out in some categories",
        f"{names}: refunds this month, often for something bought earlier, are more than was spent. They "
        "lower the total, so they're in the tallies as money back; the pie chart can only show spending.",
        amount=sum(r["total_minor"] for r in rows),
    )


def _inactive(every, accounts) -> dict | None:
    rows = [t for t in every if (a := accounts.get(t.account_id)) is not None and not a.is_active]
    if not rows:
        return None
    names = sorted({accounts[t.account_id].name for t in rows})
    return _check(
        "inactive",
        "info",
        f"{_plural(len(rows), 'payment')} on accounts you've turned off",
        f"{', '.join(names)}: not counted anywhere. Turn an account back on under Accounts on the Net worth "
        "tab if it should count.",
    )
