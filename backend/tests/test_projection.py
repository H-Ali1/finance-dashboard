"""The month's projection counts each bill once, whatever day you look, and
averages only use months with every account's payments.

The date is fixed in each test: these bugs only showed on certain days. Names
and amounts are made up.
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest

from app.analytics import anomalies, budgets, cashflow, common, insights, networth, recurring, report, spending
from app.models import Account, Budget, Transaction
from app.providers.base import RawTransaction
from app.services.sync import upsert_transactions

RENT = 50_000


@pytest.fixture
def on(monkeypatch):
    """on(date): what the analytics think today is."""

    def set_today(day: dt.date) -> None:
        class Frozen(dt.date):
            @classmethod
            def today(cls):
                return cls(day.year, day.month, day.day)

        clock = SimpleNamespace(date=Frozen, timedelta=dt.timedelta, datetime=dt.datetime, timezone=dt.timezone)
        for module in (anomalies, budgets, cashflow, common, insights, networth, recurring, report, spending):
            monkeypatch.setattr(module, "dt", clock)

    return set_today


def _account(db, name="Everyday", kind="current") -> Account:
    account = Account(provider="truelayer", external_id=name, name=name, kind=kind, provider_meta={})
    db.add(account)
    db.commit()
    return account


def _pay(db, account, name, pence, days, payment_type="direct_debit", description=None):
    upsert_transactions(
        db,
        account,
        [
            RawTransaction(
                external_id=f"{name}-{day}",
                booked_on=day,
                amount_minor=-pence,
                description=description or name,
                merchant=name,
                payment_type=payment_type,
            )
            for day in days
        ],
    )


def _monthly(day: int, first: tuple[int, int], count: int) -> list[dt.date]:
    return [recurring._on_day(first[0], first[1] + n, day) for n in range(count)]


def _flow(db, months=6) -> dict:
    db.commit()  # a new request: nothing remembered
    return cashflow.cashflow(db, months)


def _item(db, name: str) -> dict | None:
    db.commit()
    return next((i for i in recurring.detect_recurring(db) if i["merchant_key"].startswith(name)), None)


# --- counted once ----------------------------------------------------------------


def test_rent_paid_on_the_1st_is_not_due_again_on_the_31st(fresh_db, on):
    """Four payments, 30 days apart as often as not: 1 Jul + 30 days is 31 Jul."""
    on(dt.date(2026, 7, 30))
    _pay(fresh_db, _account(fresh_db), "EXAMPLE HOMES", RENT, _monthly(1, (2026, 4), 4), "standing_order")

    assert _item(fresh_db, "example homes")["next_expected"] == "2026-08-03"  # the 1st is a Saturday
    flow = _flow(fresh_db)
    assert (flow["fixed_so_far"], flow["committed_upcoming"], flow["projected_spend"]) == (500, 0, 500)


def test_the_last_day_of_the_month_adds_nothing_from_the_next(fresh_db, on):
    on(dt.date(2026, 7, 31))
    account = _account(fresh_db)
    _pay(fresh_db, account, "EXAMPLE HOMES", RENT, _monthly(1, (2026, 4), 4), "standing_order")
    _pay(fresh_db, account, "EXAMPLE GYM", 3_000, _monthly(20, (2026, 4), 4))

    flow = _flow(fresh_db)
    assert flow["committed_upcoming"] == 0
    assert flow["projected_spend"] == flow["spend_so_far"] == 530


@pytest.mark.parametrize(
    ("year", "payment_type"),
    [(2027, "direct_debit"), (2028, "card")],  # weekends taken on the Monday; a leap year
)
def test_every_bill_counts_once_on_every_day_of_the_year(fresh_db, on, year, payment_type):
    """Paid or still to come, a month's bills come to the same on any day of
    it: 28 days or 31, and when a weekend moves one into the next month."""
    by_bank = payment_type == "direct_debit"
    account = _account(fresh_db)
    bills = {"EXAMPLE HOMES": (RENT, 1), "EXAMPLE GYM": (3_000, 20), "EXAMPLE PHONE": (1_000, 31)}
    taken = [
        (recurring._taken_on(due, by_bank), name, pence)
        for name, (pence, day) in bills.items()
        for due in _monthly(day, (year - 1, 8), 18)
    ]
    today = dt.date(year, 1, 1)
    for name, (pence, _day) in bills.items():
        _pay(fresh_db, account, name, pence, [d for d, n, _ in taken if n == name and d < today], payment_type)

    while today.year == year:
        for day, name, pence in taken:
            if day == today:
                _pay(fresh_db, account, name, pence, [today], payment_type)
        on(today)
        flow = _flow(fresh_db)
        month = sum(p for d, _, p in taken if (d.year, d.month) == (today.year, today.month))
        assert flow["fixed_so_far"] + flow["committed_upcoming"] == month / 100, today
        today += dt.timedelta(days=1)


def test_a_late_bill_is_still_to_come(fresh_db, on):
    account = _account(fresh_db)
    _pay(fresh_db, account, "EXAMPLE ENERGY", 9_000, _monthly(8, (2026, 7), 5))

    on(dt.date(2026, 12, 10))
    flow = _flow(fresh_db)
    assert flow["committed_upcoming"] == 90
    assert [(i["next_expected"], i["days_until_due"]) for i in flow["upcoming"]] == [("2026-12-08", -2)]

    # Three weeks on it has probably been cancelled.
    on(dt.date(2026, 12, 29))
    assert _item(fresh_db, "example energy")["status"] == "overdue"
    assert _flow(fresh_db)["committed_upcoming"] == 0


def test_a_weekly_payment_counts_every_week_left(fresh_db, on):
    on(dt.date(2026, 12, 1))
    fridays = [dt.date(2026, 10, 2) + dt.timedelta(days=7 * n) for n in range(9)]
    _pay(fresh_db, _account(fresh_db), "EXAMPLE CLEANER", 2_000, fridays)

    flow = _flow(fresh_db)
    assert [i["next_expected"][-2:] for i in flow["upcoming"]] == ["04", "11", "18", "25"]
    assert flow["committed_upcoming"] == 80


# --- only real figures -----------------------------------------------------------


def _paid_on_the_25th(db) -> None:
    """Salary on the 25th, rent on the 1st, a phone bill on the 28th and
    everyday spending on the 10th, from January to October."""
    account = _account(db)
    _salary(db, account, _monthly(25, (2026, 1), 10))
    _pay(db, account, "EXAMPLE HOMES", RENT, _monthly(1, (2026, 1), 11), "standing_order")
    _pay(db, account, "EXAMPLE PHONE", 1_000, _monthly(28, (2026, 1), 10), "card")
    shops = _monthly(10, (2026, 1), 10)
    _pay(db, account, "EXAMPLE GROCER", 29_000, shops[::2], "card")
    _pay(db, account, "EXAMPLE GROCER", 31_000, shops[1::2], "card")


def test_the_projection_counts_salary_and_bills_but_guesses_nothing_else(fresh_db, on):
    on(dt.date(2026, 11, 5))
    _paid_on_the_25th(fresh_db)
    flow = _flow(fresh_db, 12)
    assert (flow["typical_income"], flow["typical_spend"]) == (2000, 810)  # known, but not counted on
    assert (flow["income_so_far"], flow["spend_so_far"], flow["committed_upcoming"]) == (0, 500, 10)
    assert (flow["salary_due"], flow["projected_net"]) == (2000, 2000 - 500 - 10)


def test_income_above_what_has_come_in_is_not_assumed(fresh_db, on):
    """Paid, but less than usual: the rest isn't made up."""
    on(dt.date(2026, 11, 26))
    _paid_on_the_25th(fresh_db)
    _salary(fresh_db, fresh_db.query(Account).one(), [dt.date(2026, 11, 25)], 150_000)
    flow = _flow(fresh_db, 12)
    assert flow["projected_net"] == 1500 - 500 - 10
    assert insights.headline(fresh_db)["projected_net"] == 990


def _short(db) -> list[str]:
    db.commit()
    return [f["title"] for f in insights.build_insights(db) if f["key"] == "cashflow:negative-month"]


def test_tutoring_counts_only_once_it_arrives(fresh_db, on):
    on(dt.date(2026, 11, 5))
    _paid_on_the_25th(fresh_db)
    account = fresh_db.query(Account).one()

    def lessons(days):
        for day in days:
            fresh_db.add(
                Transaction(
                    account_id=account.id,
                    external_id=f"lesson-{day}",
                    booked_on=day,
                    amount_minor=40_000,
                    description="EXAMPLE STUDENT",
                    merchant="Example Student",
                    merchant_key="example student",
                    category="Tutoring",
                    category_source="manual",
                    status="booked",
                )
            )

    lessons(_monthly(15, (2026, 1), 10))  # every month so far
    flow = _flow(fresh_db, 12)
    assert (flow["typical_income"], flow["salary_due"], flow["projected_net"]) == (2400, 2000, 1490)
    lessons([dt.date(2026, 11, 4)])
    assert _flow(fresh_db, 12)["projected_net"] == 1490 + 400


@pytest.mark.parametrize(
    ("this_month", "before", "due"),
    [
        (0, [2_000, 2_000, 2_000], 2_000),
        (1_999, [2_000, 2_000, 2_000], 0),  # in, give or take pennies
        (100, [2_000, 2_000, 2_000], 1_900),  # expenses paid back, not the salary
        (0, [2_000, 2_000, 4_500], 2_000),  # a bonus last month
        (0, [2_000, 4_500, 3_000], 2_000),
        (0, [2_000, 2_000, 0], 0),  # none last month: the job may have ended
        (0, [0, 0, 1_800], 1_800),  # a new job
        (0, [], 0),
    ],
)
def test_salary_still_to_come(this_month, before, due):
    assert cashflow._salary_due(this_month, before) == due


def test_a_budget_is_heading_for_what_is_spent_plus_regular_payments(fresh_db, on):
    on(dt.date(2026, 11, 12))
    account = _account(fresh_db)
    _pay(fresh_db, account, "EXAMPLE PHONE", 4_000, _monthly(28, (2026, 5), 6))
    _pay(fresh_db, account, "EXAMPLE PHONE SHOP", 1_500, [dt.date(2026, 11, 3)], "card")
    fresh_db.query(Transaction).update({"category": "Bills & Utilities", "category_source": "manual"})
    fresh_db.add(Budget(category="Bills & Utilities", monthly_limit_minor=5_000))
    fresh_db.commit()

    row = spending.budget_status(fresh_db)["budgets"][0]
    assert (row["spent"], row["projected"], row["on_track"]) == (15, 55, False)
    pacing = [f for f in insights.build_insights(fresh_db) if f["key"].startswith("budget:pace")]
    assert [f["title"] for f in pacing] == ["Bills & Utilities will be £5 over budget once its regular payments go out"]


def _short(db) -> list[str]:
    db.commit()
    return [f["title"] for f in insights.build_insights(db) if f["key"] == "cashflow:negative-month"]


def test_a_short_month_is_called_short_counting_the_salary_to_come(fresh_db, on):
    _paid_on_the_25th(fresh_db)
    on(dt.date(2026, 11, 5))
    assert _short(fresh_db) == []
    assert insights.headline(fresh_db)["projected_net"] == 1490

    _pay(fresh_db, fresh_db.query(Account).one(), "EXAMPLE SOFAS", 160_000, [dt.date(2026, 11, 5)], "card")
    assert _short(fresh_db) == ["This month is £110 short"]


def test_with_no_salary_to_count_on_the_warning_waits(fresh_db, on):
    """Nothing last month, so nothing is expected: short only once it's over."""
    account = _account(fresh_db)
    _salary(fresh_db, account, _monthly(25, (2026, 1), 9))
    _pay(fresh_db, account, "EXAMPLE HOMES", RENT, _monthly(1, (2026, 1), 11), "standing_order")
    on(dt.date(2026, 11, 5))
    assert (_flow(fresh_db, 12)["salary_due"], _short(fresh_db)) == (0, [])
    assert "breaking even" not in insights.headline(fresh_db)["message"]
    on(dt.date(2026, 11, 30))
    assert _short(fresh_db) == ["This month is £500 short"]


# --- when it's next due ----------------------------------------------------------


@pytest.mark.parametrize(
    ("paid", "expected"),
    [
        # Moved to the Monday by a weekend: still due on the 1st.
        (["2026-05-01", "2026-06-01", "2026-07-01", "2026-08-03"], "2026-09-01"),
        (["2026-07-09", "2026-08-10", "2026-09-09", "2026-10-09"], "2026-11-09"),
        (["2026-07-01", "2026-08-03"], "2026-09-01"),
        # The last day of the month, whatever that is.
        (["2026-08-31", "2026-09-30", "2026-10-31", "2026-11-30"], "2026-12-31"),
        (["2026-09-30", "2026-11-02", "2026-11-30", "2026-12-31"], "2027-02-01"),  # 31 January is a Sunday
        # This bank pays at weekends: 31 October was a Saturday.
        (["2026-10-31", "2026-11-30", "2026-12-31"], "2027-01-31"),
        (["2027-11-30", "2027-12-31", "2028-01-31"], "2028-02-29"),
        # Taken a day early, in the month before.
        (["2026-10-01", "2026-11-01", "2026-12-01", "2026-12-31"], "2027-02-01"),
        # You moved it from the 1st to the 15th.
        (["2026-09-01", "2026-10-01", "2026-11-01", "2026-12-15"], "2027-01-15"),
        # 28 days apart, but a month.
        (["2027-02-01", "2027-03-01"], "2027-04-01"),
        # Every three months.
        (["2026-03-10", "2026-06-10", "2026-09-10", "2026-12-10"], "2027-03-10"),
        # Every four weeks is a number of days.
        (["2026-09-04", "2026-10-02", "2026-10-30", "2026-11-27"], "2026-12-25"),
    ],
)
def test_the_next_due_date(fresh_db, on, paid, expected):
    days = [dt.date.fromisoformat(d) for d in paid]
    on(days[-1])
    _pay(fresh_db, _account(fresh_db), "EXAMPLE BILL", 4_000, days, "standing_order")
    assert _item(fresh_db, "example bill")["next_expected"] == expected


# --- one bill, two names ---------------------------------------------------------


@pytest.mark.parametrize("first_name", ["ACME FIRST PAYMENT", "ACMEFIRST PAYMENT"])
def test_first_payment_in_the_name_is_still_the_same_bill(fresh_db, on, first_name):
    """One short word isn't enough to join names on, so this one is taken off."""
    on(dt.date(2026, 7, 5))
    account = _account(fresh_db)
    april, may, *later = _monthly(1, (2026, 4), 4)
    _pay(fresh_db, account, "ACME", 2_500, [april, *later])
    _pay(fresh_db, account, first_name, 2_500, [may])

    item = _item(fresh_db, "acme")
    assert (item["merchant"], item["merchant_key"], item["occurrences"]) == ("Acme", "acme", 4)
    # Every month's payment is a fixed cost, whichever name it went by.
    fixed = {m["month"]: m["fixed"] for m in _flow(fresh_db)["history"]}
    assert [fixed[f"2026-{m:02d}"] for m in (4, 5, 6, 7)] == [25, 25, 25, 25]


# --- visits aren't subscriptions --------------------------------------------------


def _cinema(db, pence: list[int], every: int, payment_type="card") -> dict | None:
    account = _account(db)
    for n, amount in enumerate(pence):
        _pay(db, account, "EXAMPLE CINEMA", amount, [dt.date(2026, 1, 9) + dt.timedelta(days=every * n)], payment_type)
    return _item(db, "example cinema")


def test_evenly_spaced_cinema_trips_are_not_a_subscription(fresh_db, on):
    on(dt.date(2027, 1, 10))
    assert _cinema(fresh_db, [2_400, 1_200, 1_000, 5_000, 1_000], 88) is None
    # Out of the subscriptions, still in the spending.
    assert sum(m["spend"] for m in _flow(fresh_db, 13)["history"]) == 106


@pytest.mark.parametrize(
    ("pence", "payment_type"),
    [
        ([1_800] * 6, "card"),
        ([1_800, 1_800, 1_800, 2_000, 2_000, 2_000], "card"),  # the price went up
        ([1_800, 1_815, 1_790, 1_822, 1_801, 1_809], "card"),  # billed in another currency
        ([1_800, 2_000, 1_800, 2_000, 1_800, 2_000], "direct_debit"),  # set up to repeat
    ],
)
def test_a_cinema_membership_still_is(fresh_db, on, pence, payment_type):
    on(dt.date(2026, 6, 15))
    item = _cinema(fresh_db, pence, 30, payment_type)
    assert (item["category"], item["cadence"], item["status"]) == ("Entertainment", "monthly", "active")


# --- averages --------------------------------------------------------------------


def _salary(db, account, days, pence=200_000):
    upsert_transactions(
        db,
        account,
        [
            RawTransaction(
                external_id=f"pay-{day}",
                booked_on=day,
                amount_minor=pence,
                description="EXAMPLE EMPLOYER SALARY",
                merchant="EXAMPLE EMPLOYER SALARY",
                payment_type="transfer",
                provider_category="Income",
            )
            for day in days
        ],
    )


def _bank_connected_late(db) -> None:
    """A card with a year of history, and the bank that pays the rent, read
    only from the end of May."""
    card = _account(db, "Card", "credit_card")
    _pay(db, card, "EXAMPLE GROCER", 30_000, _monthly(12, (2026, 1), 9), "card")
    bank = _account(db, "Bank")
    _pay(db, bank, "EXAMPLE HOMES", RENT, [dt.date(2026, 5, 27), *_monthly(1, (2026, 6), 4)], "standing_order")
    _salary(db, card, _monthly(25, (2026, 1), 8))


def test_months_missing_a_bank_are_left_out_of_averages(fresh_db, on):
    on(dt.date(2026, 9, 20))
    _bank_connected_late(fresh_db)

    flow = _flow(fresh_db, 12)
    assert flow["months_of_history"] == 3  # June to August
    assert (flow["typical_spend"], flow["typical_income"]) == (800, 2000)
    assert flow["savings_rate"] == 60.0  # not the 85% of months with no rent in them
    assert len(flow["history"]) == 12  # still shown, just not averaged

    assert report._typical(fresh_db, "2026-09") == 80_000
    trend = {row["category"]: row for row in spending.category_trend(fresh_db, 12)["categories"]}
    assert trend["Rent & Mortgage"]["average"] == 500


def test_a_card_you_hardly_use_does_not_shorten_the_history(fresh_db, on):
    on(dt.date(2026, 12, 20))
    bank = _account(fresh_db, "Bank")
    _pay(fresh_db, bank, "EXAMPLE HOMES", RENT, _monthly(1, (2026, 1), 12), "standing_order")
    _pay(fresh_db, _account(fresh_db, "New card", "credit_card"), "EXAMPLE CAFE", 400, [dt.date(2026, 11, 20)], "card")
    assert _flow(fresh_db, 12)["months_of_history"] == 11


def test_a_new_main_account_does_not_leave_nothing_to_average(fresh_db, on):
    """One full month is too few: better every month there is."""
    on(dt.date(2026, 12, 20))
    _pay(fresh_db, _account(fresh_db, "Old"), "EXAMPLE GROCER", 30_000, _monthly(3, (2026, 1), 12), "card")
    _pay(fresh_db, _account(fresh_db, "New"), "EXAMPLE HOMES", RENT, _monthly(1, (2026, 11), 2), "standing_order")
    assert _flow(fresh_db, 12)["months_of_history"] == 11


def test_months_before_any_payments_are_not_averaged_as_nothing(fresh_db, on):
    on(dt.date(2026, 12, 20))
    _pay(fresh_db, _account(fresh_db), "EXAMPLE HOMES", RENT, _monthly(1, (2026, 10), 3), "standing_order")
    flow = _flow(fresh_db, 12)
    assert (flow["months_of_history"], flow["typical_spend"]) == (2, 500)


def test_no_payments_at_all(fresh_db, on):
    on(dt.date(2026, 12, 31))
    flow = _flow(fresh_db)
    assert (flow["months_of_history"], flow["projected_spend"], flow["upcoming"]) == (0, 0, [])
