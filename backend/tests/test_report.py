"""The monthly report: tallies that add up, every payment out accounted for,
and the checks on what could make a total wrong.

Names and amounts are made up.
"""

from __future__ import annotations

import datetime as dt
import itertools

from app.analytics import spending as spending_mod
from app.analytics.report import DISMISS_PREFIX, month_report
from app.models import Account, DismissedInsight, Transaction

TODAY = dt.date.today()
# A finished month, so nothing depends on what day the tests run.
START = (TODAY.replace(day=1) - dt.timedelta(days=40)).replace(day=1)
KEY = f"{START.year:04d}-{START.month:02d}"
_ids = itertools.count()


def _day(n: int) -> dt.date:
    return START + dt.timedelta(days=n)


def _account(db, name="Everyday", *, kind="current", institution="Example Bank", provider="csv") -> Account:
    account = Account(provider=provider, external_id=f"t:{name}", name=name, institution_name=institution, kind=kind)
    db.add(account)
    db.commit()
    return account


def _txn(db, account, day, amount, description, category, *, merchant=None, **extra) -> Transaction:
    merchant = merchant or description.title()
    txn = Transaction(
        account_id=account.id,
        external_id=f"x{next(_ids)}",
        booked_on=day,
        amount_minor=amount,
        description=description,
        merchant=merchant,
        merchant_key=merchant.lower(),
        category=category,
        category_source="manual",
        status=extra.pop("status", "booked"),
        **extra,
    )
    db.add(txn)
    db.commit()
    return txn


def _whole_month(db, account, *, every=2):
    """Small payments through the whole month, so the account has no gaps."""
    for n in range(0, 31, every):
        if _day(n).month == START.month:
            _txn(db, account, _day(n), -300, "CORNER SHOP", "Groceries")


def _check(report, key):
    return next((c for c in report["checks"] if c["key"] == key), None)


def test_the_tallies_add_up_and_every_payment_out_is_accounted_for(fresh_db):
    db = fresh_db
    current = _account(db)
    savings = _account(db, "Rainy day", kind="savings")
    _txn(db, current, _day(1), -4_000, "GREEN GROCER", "Groceries")
    _txn(db, current, _day(2), -1_500, "NOODLE BAR", "Eating Out")
    _txn(db, current, _day(3), -6_000, "SHOE SHOP", "Shopping")
    _txn(db, current, _day(9), 2_000, "SHOE SHOP", "Shopping")  # a refund
    _txn(db, current, _day(4), -10_000, "TO RAINY DAY", "Transfers", is_transfer=True)
    _txn(db, savings, _day(4), 10_000, "FROM EVERYDAY", "Transfers", is_transfer=True)
    _txn(db, current, _day(5), -2_500, "INDEX FUND", "Savings & Investments")
    _txn(db, current, _day(6), -900, "LEFT OUT", "Shopping", excluded=True)
    _txn(db, current, _day(7), 150_000, "EMPLOYER LTD", "Salary")

    report = month_report(db, KEY, today=TODAY)
    totals = report["totals"]

    assert totals["spending"] == 40 + 15 + 60 - 20
    assert totals["refunds"] == 20
    assert totals["spent_before_refunds"] == 40 + 15 + 60
    assert sum(row["total"] for row in report["categories"]) == totals["spending"]
    assert sum(len(row["transactions"]) for row in report["categories"]) == totals["payments"] == 4
    shopping = next(r for r in report["categories"] if r["category"] == "Shopping")
    assert (shopping["total"], shopping["payments"], shopping["refunds"]) == (40, 2, 1)
    assert shopping["merchants"] == [{"merchant": "Shoe Shop", "merchant_key": "shoe shop", "payments": 2, "total": 40}]

    parts = {part["key"]: part["total"] for part in report["money_out"]}
    assert parts == {"spending": 115, "own_accounts": 100, "savings": 25, "left_out": 9}
    assert sum(parts.values()) == totals["money_out"]
    assert parts["spending"] == totals["spent_before_refunds"]
    assert _check(report, "totals_agree")["status"] == "ok"


def test_a_category_refunds_push_below_nothing_still_counts_on_every_screen(fresh_db):
    db = fresh_db
    current = _account(db)
    _txn(db, current, _day(1), -5_000, "GREEN GROCER", "Groceries")
    _txn(db, current, _day(2), 3_000, "GADGET STORE", "Shopping")  # returned, bought last month

    report = month_report(db, KEY, today=TODAY)

    assert report["totals"]["spending"] == 20
    shopping = next(r for r in report["categories"] if r["category"] == "Shopping")
    assert (shopping["total"], shopping["share"]) == (-30, None)
    assert _check(report, "refunds_outweigh")["status"] == "info"
    # The Spending tab used to drop the category, and its refund, from its total.
    breakdown = spending_mod.category_breakdown(db, *(_day(0), _day(27)))
    assert breakdown["total_spend"] == 20
    assert [r["category"] for r in breakdown["categories"]] == ["Groceries"]
    assert breakdown["refunds_outweigh"] == [{"category": "Shopping", "total": -30}]
    assert _check(report, "totals_agree")["status"] == "ok"


def test_a_card_repayment_counted_as_spending_is_flagged_until_you_say(fresh_db):
    db = fresh_db
    current = _account(db)
    _account(db, "Card", kind="credit_card", institution="Example Card Co")
    repayment = _txn(
        db, current, _day(3), -25_000, "EXAMPLE CARD CO PAYMENT", "Bills & Utilities", payment_type="direct_debit"
    )
    # A purchase never is: card payments can't be transfers.
    _txn(db, current, _day(4), -2_000, "EXAMPLE CARD CO SHOP", "Shopping", payment_type="card")
    _txn(db, current, _day(5), -1_000, "PAINT SUPPLIES", "Shopping", payment_type="transfer")

    check = _check(month_report(db, KEY, today=TODAY), "own_money")
    assert check["status"] == "warn"
    assert [t["id"] for t in check["transactions"]] == [repayment.id]
    assert "Example Card Co" in check["detail"]
    assert check["actions"] == ["transfer", "spending"]

    db.add(DismissedInsight(key=f"{DISMISS_PREFIX}own_money:{repayment.id}"))
    db.commit()
    assert _check(month_report(db, KEY, today=TODAY), "own_money")["status"] == "ok"


def test_statements_print_a_bank_without_bank_or_uk(fresh_db):
    db = fresh_db
    current = _account(db, institution="Example Bank UK")
    _account(db, "Pot", kind="savings", institution="Pebble Bank")
    sent = _txn(db, current, _day(3), -5_000, "PEBBLE J DOE", "Shopping", payment_type="transfer")

    check = _check(month_report(db, KEY, today=TODAY), "own_money")
    assert [t["id"] for t in check["transactions"]] == [sent.id]


def test_a_transfer_nothing_arrived_for_may_be_missing_spending(fresh_db):
    db = fresh_db
    current = _account(db)
    _account(db, "Pot", kind="savings", institution="Pebble Bank")
    to_someone = _txn(db, current, _day(2), -80_000, "J BLOGGS RENT", "Transfers", payment_type="transfer")

    report = month_report(db, KEY, today=TODAY)
    check = _check(report, "unmatched_transfer")
    assert check["status"] == "warn"
    assert [t["id"] for t in check["transactions"]] == [to_someone.id]
    assert {p["key"]: p["total"] for p in report["money_out"]}["transfer_unmatched"] == 800
    assert report["totals"]["spending"] == 0  # not counted, which is what the check is about

    db.add(DismissedInsight(key=f"{DISMISS_PREFIX}unmatched_transfer:{to_someone.id}"))
    db.commit()
    # One to a bank you have an account with is likely yours: worth a look, not a warning.
    _txn(db, current, _day(3), -5_000, "PEBBLE SAVINGS", "Transfers", payment_type="transfer")
    assert _check(month_report(db, KEY, today=TODAY), "unmatched_transfer")["status"] == "info"


def test_money_out_filed_as_income_counts_as_neither(fresh_db):
    db = fresh_db
    current = _account(db)
    wrong = _txn(db, current, _day(2), -3_000, "A STUDENT", "Tutoring", payment_type="transfer")

    report = month_report(db, KEY, today=TODAY)
    check = _check(report, "income_out")
    assert check["status"] == "warn"
    assert [t["id"] for t in check["transactions"]] == [wrong.id]
    assert report["totals"]["spending"] == 0


def test_the_same_payment_twice_is_flagged_once(fresh_db):
    db = fresh_db
    current = _account(db)
    _txn(db, current, _day(1), -4_500, "MUSIC SHOP", "Shopping")
    copy = _txn(db, current, _day(2), -4_500, "MUSIC SHOP", "Shopping")
    _txn(db, current, _day(20), -4_500, "MUSIC SHOP", "Shopping")  # a fortnight on: a second purchase
    _txn(db, current, _day(2), -500, "CAFE", "Eating Out")
    _txn(db, current, _day(2), -500, "CAFE", "Eating Out")  # small repeats are common

    check = _check(month_report(db, KEY, today=TODAY), "twin")
    assert check["status"] == "warn"
    assert [t["id"] for t in check["transactions"]] == [copy.id]
    assert check["actions"] == ["leave_out", "fine"]


def test_a_payment_pending_for_over_a_week_is_flagged(fresh_db):
    db = fresh_db
    current = _account(db)
    stale = _txn(db, current, _day(1), -3_000, "HOTEL", "Holidays", status="pending")

    check = _check(month_report(db, KEY, today=TODAY), "pending")
    assert check["status"] == "warn"
    assert [t["id"] for t in check["transactions"]] == [stale.id]

    recent = month_report(db, KEY, today=_day(3))  # two days after: still settling
    assert _check(recent, "pending")["status"] == "info"


def test_missing_payments_are_called_out(fresh_db):
    db = fresh_db
    whole = _account(db, "Whole")
    _whole_month(db, whole)
    assert _check(month_report(db, KEY, today=TODAY), "coverage")["status"] == "ok"

    short = _account(db, "Imported", institution="Other Bank")
    for n in range(0, 12):
        _txn(db, short, _day(n), -200, "BAKERY", "Groceries")  # the statement stops on day 12
    late = _account(db, "Late", institution="Third Bank")
    for n in range(14, 27):
        _txn(db, late, _day(n), -200, "BAKERY", "Groceries")  # history starts mid-month

    check = _check(month_report(db, KEY, today=TODAY), "coverage")
    assert check["status"] == "warn"
    assert "Imported is imported up to" in check["detail"]
    assert "Late: the app has nothing before" in check["detail"]
    assert "Whole" not in check["detail"]


def test_uncategorised_spending_is_shown_with_its_payments(fresh_db):
    db = fresh_db
    current = _account(db)
    _txn(db, current, _day(1), -1_000, "GREEN GROCER", "Groceries")
    mystery = _txn(db, current, _day(2), -1_000, "QX 4471", "Uncategorised")

    check = _check(month_report(db, KEY, today=TODAY), "uncategorised")
    assert check["status"] == "warn"  # half the month
    assert [t["id"] for t in check["transactions"]] == [mystery.id]


def test_the_report_on_demo_data_is_consistent(client):
    months = client.get("/api/report/months").json()["months"]
    assert months and months[0]["month"] >= months[-1]["month"]
    for month in [m["month"] for m in months[:4]]:
        report = client.get(f"/api/report?month={month}").json()
        totals = report["totals"]
        assert round(sum(row["total"] for row in report["categories"]), 2) == totals["spending"]
        parts = {p["key"]: p["total"] for p in report["money_out"]}
        assert round(sum(parts.values()), 2) == totals["money_out"]
        assert parts.get("spending", 0) == totals["spent_before_refunds"]
        assert next(c for c in report["checks"] if c["key"] == "totals_agree")["status"] == "ok"


def test_a_month_that_is_not_a_month_is_refused(client):
    assert client.get("/api/report?month=2026-13").status_code == 422
    assert client.get("/api/report?month=last").status_code == 422
