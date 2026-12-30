"""Learning budgets: your own pace through the month, limits suggested from
your habits (and left alone when you say no), and the weekly and month-end
reports.

Names and amounts are made up.
"""

from __future__ import annotations

import datetime as dt
import itertools

from app.analytics import budgets
from app.analytics.common import month_bounds, month_key
from app.models import Account, Budget, DismissedInsight, Transaction

TODAY = dt.date.today()
_ids = itertools.count()


def _months_ago(n: int) -> str:
    day = TODAY.replace(day=1)
    for _ in range(n):
        day = (day - dt.timedelta(days=1)).replace(day=1)
    return month_key(day)


def _on(key: str, day: int) -> dt.date:
    start, end = month_bounds(key)
    return start.replace(day=min(day, end.day))


def _account(db, name: str = "Everyday") -> Account:
    account = Account(provider="csv", external_id=f"t:{name}", name=name, institution_name="Example Bank")
    db.add(account)
    db.commit()
    return account


def _spend(db, account, day: dt.date, pounds: int, category: str, merchant: str = "Somewhere") -> None:
    db.add(
        Transaction(
            account_id=account.id,
            external_id=f"b{next(_ids)}",
            booked_on=day,
            amount_minor=-pounds * 100,
            description=merchant.upper(),
            merchant=merchant,
            merchant_key=merchant.lower(),
            category=category,
            category_source="manual",
            status="booked",
        )
    )
    db.commit()


def _budget(db, category: str, pounds: int) -> None:
    db.add(Budget(category=category, monthly_limit_minor=pounds * 100))
    db.commit()


def _row(rows, category):
    return next(r for r in rows if r["category"] == category)


def test_rent_paid_on_the_first_is_not_overspending(fresh_db):
    db, account = fresh_db, _account(fresh_db)
    key = _months_ago(1)
    for back in range(2, 6):  # four months learned: rent on the 1st, food through the month
        month = _months_ago(back)
        _spend(db, account, _on(month, 1), 900, "Rent & Mortgage", "Example Lettings")
        for day in (3, 10, 17, 24):
            _spend(db, account, _on(month, day), 50, "Groceries", "Corner Shop")
    _budget(db, "Rent & Mortgage", 900)
    _budget(db, "Groceries", 220)
    _spend(db, account, _on(key, 1), 900, "Rent & Mortgage", "Example Lettings")
    for day in (1, 2):  # a big shop straight away: £160 of a usual £200 by day 2
        _spend(db, account, _on(key, day), 80, "Groceries", "Corner Shop")

    rows = budgets.budget_rows(db, key, _on(key, 2))

    rent = _row(rows, "Rent & Mortgage")
    assert (rent["pace"], rent["projected"], rent["on_track"]) == ("on_pace", 900, True)
    assert rent["expected_by_now"] == 900  # it's always gone by the 2nd
    food = _row(rows, "Groceries")
    assert food["pace"] == "ahead"
    assert food["projected"] == 160 + 200  # what's gone, plus a usual month's worth still to come
    assert food["on_track"] is False


def test_months_before_a_bank_was_connected_are_not_learned_from(fresh_db):
    """Six months of a card, three of the bank that pays the rent: the usual
    month has the rent in it."""
    db, card, bank = fresh_db, _account(fresh_db, "Card"), _account(fresh_db, "Bank")
    for back in range(1, 7):
        _spend(db, card, _on(_months_ago(back), 2), 300, "Groceries", "Corner Shop")
    for back in range(1, 4):
        _spend(db, bank, _on(_months_ago(back), 1), 900, "Rent & Mortgage", "Example Lettings")

    learned = budgets.learn(db)
    assert learned["months"] == [_months_ago(1), _months_ago(2), _months_ago(3)]
    assert learned["month_totals"] == [120_000] * 3
    rent = learned["categories"]["Rent & Mortgage"]
    assert (rent["typical"], rent["learning"]) == (90_000, False)


def test_a_card_hardly_used_does_not_cut_short_what_is_learned(fresh_db):
    db, account, new = fresh_db, _account(fresh_db), _account(fresh_db, "New card")
    for back in range(1, 7):
        _spend(db, account, _on(_months_ago(back), 2), 300, "Groceries", "Corner Shop")
    _spend(db, new, _on(_months_ago(1), 20), 4, "Eating Out", "Noodle Bar")

    assert budgets.learn(db)["months"] == [_months_ago(n) for n in range(1, 7)]


def test_a_category_with_little_history_is_still_learning(fresh_db):
    db, account = fresh_db, _account(fresh_db)
    key = _months_ago(1)
    _spend(db, account, _on(_months_ago(2), 5), 40, "Hobbies", "Model Shop")
    _budget(db, "Hobbies", 100)
    _spend(db, account, _on(key, 5), 30, "Hobbies", "Model Shop")

    row = _row(budgets.budget_rows(db, key, _on(key, 10)), "Hobbies")
    assert row["pace"] == "learning"
    assert row["expected_by_now"] is None


def test_limits_are_suggested_from_habits_and_left_alone_when_you_say_no(fresh_db):
    db, account = fresh_db, _account(fresh_db)
    for back, pounds in zip(range(1, 6), (120, 140, 100, 130, 110), strict=True):
        month = _months_ago(back)
        _spend(db, account, _on(month, 2), pounds, "Eating Out", "Noodle Bar")
        _spend(db, account, _on(month, 6), 300, "Shopping", "Shoe Shop")
        _spend(db, account, _on(month, 9), 40, "Transport", "Bus Co")
    _budget(db, "Shopping", 100)  # over it every month
    _budget(db, "Transport", 400)  # never near it

    found = {s["category"]: s for s in budgets.suggestions(db)}
    eating = found["Eating Out"]
    assert (eating["kind"], eating["suggested"], eating["typical"]) == ("new", 120, 120)
    assert "(£110–£130)" in eating["reason"]  # the usual range leaves out the highest and lowest month
    assert (found["Shopping"]["kind"], found["Shopping"]["suggested"]) == ("raise", 300)
    assert (found["Transport"]["kind"], found["Transport"]["suggested"]) == ("lower", 40)

    db.add(DismissedInsight(key=eating["dismiss_key"]))
    db.add(DismissedInsight(key=found["Shopping"]["never_key"]))
    db.commit()
    left = {s["category"] for s in budgets.suggestions(db)}
    assert left == {"Transport"}

    # Spending changes enough to change the suggestion: it's offered again.
    _spend(db, account, _on(_months_ago(1), 20), 100, "Eating Out", "Noodle Bar")
    _spend(db, account, _on(_months_ago(2), 20), 100, "Eating Out", "Noodle Bar")
    _spend(db, account, _on(_months_ago(3), 20), 100, "Eating Out", "Noodle Bar")
    again = {s["category"]: s for s in budgets.suggestions(db)}
    assert again["Eating Out"]["suggested"] > 120


def test_regular_bills_are_learned_but_not_suggested_as_budgets(fresh_db):
    db, account = fresh_db, _account(fresh_db)
    for back in range(1, 7):
        _spend(db, account, _on(_months_ago(back), 12), 45, "Bills & Utilities", "Example Phone Co")

    learned = budgets.learned_summary(db)
    bills = _row(learned["categories"], "Bills & Utilities")
    assert bills["fixed"] is True
    assert bills["when"] is not None
    assert "Bills & Utilities" not in {s["category"] for s in learned["suggestions"]}


def test_the_weekly_report_compares_with_a_usual_week(fresh_db):
    db, account = fresh_db, _account(fresh_db)
    this_week = budgets.monday_of(TODAY) - dt.timedelta(days=7)  # last week: a full one
    for back in range(1, 9):
        week = this_week - dt.timedelta(days=7 * back)
        _spend(db, account, week, 100, "Groceries", "Corner Shop")
    _spend(db, account, this_week + dt.timedelta(days=1), 100, "Groceries", "Corner Shop")
    _spend(db, account, this_week + dt.timedelta(days=4), 150, "Groceries", "Big Market")

    report = budgets.week_report(db, this_week, today=TODAY)

    assert (report["spent"], report["typical"], report["weeks_compared"]) == (250, 100, 8)
    assert report["complete"] is True
    assert report["new_places"] == ["Big Market"]
    assert report["notes"][0] == "You spent £250, £150 more than a usual week (£100)."
    assert any(n.startswith("Groceries came to £250, against a usual £100 a week") for n in report["notes"])
    assert _row(report["categories"], "Groceries")["change"] == 150


def test_the_month_end_review_counts_a_streak_over_budget(fresh_db):
    db, account = fresh_db, _account(fresh_db)
    key = _months_ago(1)
    for back, pounds in zip(range(2, 6), (120, 130, 90, 150), strict=True):
        _spend(db, account, _on(_months_ago(back), 8), pounds, "Eating Out", "Noodle Bar")
    _spend(db, account, _on(key, 8), 140, "Eating Out", "Noodle Bar")
    _spend(db, account, _on(key, 9), 60, "Shopping", "Shoe Shop")
    _budget(db, "Eating Out", 100)

    review = budgets.month_review(db, key, today=TODAY)

    row = _row(review["budgets"], "Eating Out")
    assert (row["result"], row["streak"]) == ("over", 3)  # this month and the two before; then a month under
    assert "Kept to 0 of 1 budgets." in review["notes"]
    assert any(n.startswith("Eating Out went over by £40 (£140 of £100, 3rd month running)") for n in review["notes"])
    assert any(n.startswith("Shopping was £60 above usual") for n in review["notes"])


def test_the_budget_endpoints_answer_on_demo_data(client):
    learned = client.get("/api/budgets/learned").json()
    assert learned["months"] and learned["categories"]
    weeks = client.get("/api/budgets/weeks").json()["weeks"]
    assert weeks and weeks[0]["start"] > weeks[-1]["start"]
    week = client.get(f"/api/budgets/week?start={weeks[1]['start']}").json()
    assert week["notes"] and week["complete"] is True
    review = client.get("/api/budgets/review").json()
    assert review["complete"] is True and review["notes"]
    status = client.get("/api/spending/budgets").json()
    assert all(row["pace"] in {"on_pace", "ahead", "over", "learning"} for row in status["budgets"])
    assert client.get("/api/budgets/review?month=2026-13").status_code == 422
