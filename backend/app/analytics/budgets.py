"""Your spending habits, learned from your own history, and the budgets and
reports built on them.

For each category the app learns from up to six recent full months:
  - what a month usually costs (the median, so one holiday doesn't move it)
    and the usual range;
  - when in the month the money usually goes (rent on the 1st, food all
    month), so "on pace" means on *your* pace, not a straight line through
    the month that makes a paid rent look like overspending on day 2;
  - which days of the week it tends to happen, whether it's rising or
    falling, and how much of it is regular bills.

Suggested limits come from those, and follow your answers: a suggestion you
turn down isn't made again until what you spend changes enough to change
it, and a category you say not to suggest for is left alone.

Weekly and month-end reports compare each week and month with what's usual
for you, in plain sentences, with the figures behind them.
"""

from __future__ import annotations

import datetime as dt
import math
from collections import Counter, defaultdict
from statistics import median
from typing import NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Budget, DismissedInsight
from ..money import to_major
from .common import load_transactions, month_bounds, month_key, per_request, spend_value
from .recurring import detect_recurring

LEARN_MONTHS = 6
# Fewer months than this with spending in a category: still learning it.
MIN_MONTHS = 3
WEEKS_BACK = 8
# A month whose data starts after this day isn't a full month to learn from.
FULL_MONTH_START_DAY = 3
# Ahead of pace: this much over what you'd usually have spent by now...
PACE_TOLERANCE = 0.15
# ...and at least this much, so a coffee doesn't count.
PACE_MIN_MINOR = 1_000
# Bills cover at least this share of a category: it's fixed, not a habit.
FIXED_SHARE = 0.8
# A category under this a month isn't worth a budget of its own.
NEW_BUDGET_MIN_MINOR = 2_000
MAX_NEW_SUGGESTIONS = 6
# A week or month's category change worth a sentence.
NOTE_MIN_MINOR = 2_000
# The pace is learned by day of the month: bills fall on dates, not fractions.
MONTH_DAYS = 31
NOT_BUDGETED = {"Uncategorised"}
SUGGEST_PREFIX = "budget:suggest:"
WEEKDAYS = ["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"]


class Spend(NamedTuple):
    day: dt.date
    category: str
    value: int  # what it adds to spending, in pence: a refund is negative
    merchant_key: str
    merchant: str


def _gbp(minor: int | float) -> str:
    return f"£{round(minor / 100):,}"


def _ceil_to(minor: int, pounds: int) -> int:
    step = pounds * 100
    return int(math.ceil(minor / step) * step) if minor > 0 else 0


@per_request
def _spending(db: Session) -> list[Spend]:
    """Every payment that counts towards spending, oldest first."""
    rows = [
        Spend(t.booked_on, t.category, value, t.merchant_key or t.merchant.lower(), t.merchant)
        for t in load_transactions(db)
        if (value := spend_value(t))
    ]
    return sorted(rows, key=lambda r: r.day)


@per_request
def _data_start(db: Session) -> dt.date | None:
    """The first day the app has payments for, on any account."""
    days = [t.booked_on for t in load_transactions(db, include_transfers=True)]
    return min(days) if days else None


def _first_full_month(db: Session) -> str | None:
    start = _data_start(db)
    if start is None:
        return None
    if start.day <= FULL_MONTH_START_DAY:
        return month_key(start)
    following = start.replace(day=28) + dt.timedelta(days=4)
    return month_key(following.replace(day=1))


def learning_months(db: Session, key: str) -> list[str]:
    """Up to six full months before `key` to learn from, newest first."""
    first = _first_full_month(db)
    if first is None:
        return []
    months = []
    start, _ = month_bounds(key)
    cursor = start - dt.timedelta(days=1)
    while len(months) < LEARN_MONTHS:
        candidate = month_key(cursor)
        if candidate < first:
            break
        months.append(candidate)
        cursor = month_bounds(candidate)[0] - dt.timedelta(days=1)
    return months


def _share_by(days: list[tuple[int, int]], total: int, cut: int) -> float:
    if total <= 0:
        return 0.0
    so_far = sum(value for day, value in days if day <= cut)
    return min(max(so_far / total, 0.0), 1.0)


@per_request
def learn(db: Session, key: str | None = None) -> dict:
    """What each category usually looks like, from the months before `key`."""
    key = key or month_key(dt.date.today())
    months = learning_months(db, key)
    if not months:
        return {"month": key, "months": [], "month_totals": [], "categories": {}}
    oldest, _ = month_bounds(months[-1])
    newest_end = month_bounds(months[0])[1]

    totals: dict[str, dict[str, int]] = defaultdict(lambda: dict.fromkeys(months, 0))
    by_day: dict[tuple[str, str], list[tuple[int, int]]] = defaultdict(list)
    weekdays: dict[str, Counter] = defaultdict(Counter)
    merchants: dict[str, Counter] = defaultdict(Counter)
    names: dict[str, str] = {}
    month_totals = dict.fromkeys(months, 0)
    for row in _spending(db):
        if not oldest <= row.day <= newest_end:
            continue
        month = month_key(row.day)
        totals[row.category][month] += row.value
        month_totals[month] += row.value
        by_day[(row.category, month)].append((row.day.day, row.value))
        if row.value > 0:
            weekdays[row.category][row.day.weekday()] += 1
            merchants[row.category][row.merchant_key] += row.value
            names.setdefault(row.merchant_key, row.merchant)

    bills: dict[str, int] = defaultdict(int)
    if key == month_key(dt.date.today()):
        for item in detect_recurring(db):
            if item["status"] != "stopped":  # an overdue bill is still a bill
                bills[item["category"]] += round(item["monthly_cost"] * 100)

    categories = {}
    for category, per_month in totals.items():
        values = [per_month[m] for m in months]  # newest first
        typical = int(median(values))
        spent_months = [m for m in months if per_month[m] > 0]
        ordered = sorted(values)
        low, high = (ordered[1], ordered[-2]) if len(ordered) >= 4 else (ordered[0], ordered[-1])
        curve = None
        if len(spent_months) >= MIN_MONTHS:
            # curve[d]: the share of a usual month's spending gone by the end of day d.
            curve = [
                round(
                    median(_share_by(by_day[(category, month)], per_month[month], day) for month in spent_months),
                    4,
                )
                for day in range(MONTH_DAYS + 1)
            ]
        trend = None
        if len(values) >= 6 and len(spent_months) >= MIN_MONTHS:
            recent, earlier = median(values[:3]), median(values[3:6])
            if earlier > 0 and abs(recent - earlier) >= NOTE_MIN_MINOR and abs(recent - earlier) / earlier >= 0.15:
                trend = "rising" if recent > earlier else "falling"
        categories[category] = {
            "category": category,
            "typical": typical,
            "low": low,
            "high": high,
            "months": {m: per_month[m] for m in months},
            "months_spent": len(spent_months),
            "learning": len(spent_months) < MIN_MONTHS,
            "curve": curve,
            "when": _when(curve),
            "days": _days(weekdays[category]),
            "trend": trend,
            "bills": bills.get(category, 0),
            "fixed": typical > 0 and bills.get(category, 0) >= FIXED_SHARE * typical,
            "merchants": [names[k] for k, _ in merchants[category].most_common(3)],
        }
    return {
        "month": key,
        "months": months,
        "month_totals": [month_totals[m] for m in months],
        "categories": categories,
    }


def expected_share(profile: dict | None, day: int, month_days: int) -> float:
    """How much of a usual month's spending has usually gone by the end of
    `day`: your own pace once it's learned, a straight line before."""
    day = min(max(day, 0), month_days)
    if day == month_days:
        return 1.0
    if profile and profile.get("curve"):
        return profile["curve"][min(day, MONTH_DAYS)]
    return day / month_days


def _when(curve: list[float] | None) -> str | None:
    if not curve:
        return None
    first_week, by_23rd = curve[7], curve[23]
    if first_week >= 0.6:
        return "early in the month"
    if by_23rd <= 0.4:
        return "late in the month"
    return "through the month"


def _days(counts: Counter) -> str | None:
    """'Fridays and Saturdays' when most payments land on one or two days."""
    total = sum(counts.values())
    if total < 8:
        return None
    (top, n1), *rest = counts.most_common(2) + [(None, 0)]
    if n1 / total >= 0.4:
        return WEEKDAYS[top]
    second, n2 = rest[0]
    if second is not None and (n1 + n2) / total >= 0.55:
        return " and ".join(WEEKDAYS[d] for d in sorted((top, second)))
    return None


def budget_rows(db: Session, key: str, as_of: dt.date) -> list[dict]:
    """Each budget for month `key` as it stood at the end of `as_of`: spent,
    what you'd usually have spent by then, and where it's heading."""
    start, end = month_bounds(key)
    total_days = end.day
    as_of = min(max(as_of, start - dt.timedelta(days=1)), end)
    elapsed = (as_of - start).days + 1
    spent: dict[str, int] = defaultdict(int)
    for row in _spending(db):
        if start <= row.day <= as_of:
            spent[row.category] += row.value
    profiles = learn(db, key)["categories"]

    rows = []
    for budget in db.scalars(select(Budget).order_by(Budget.category)):
        limit = budget.monthly_limit_minor
        used = spent.get(budget.category, 0)
        profile = profiles.get(budget.category)
        typical = profile["typical"] if profile else 0
        learned = bool(profile and not profile["learning"])
        share = expected_share(profile if learned else None, elapsed, total_days)
        expected = int(typical * share)
        if elapsed >= total_days:
            projected = used
        elif learned:
            # What's left of a usual month, on top of what's gone: rent paid
            # on the 1st doesn't come round again before the month ends.
            projected = used + max(typical - expected, 0)
        else:
            projected = int(used * total_days / elapsed) if elapsed > 0 else typical
        days_left = total_days - elapsed
        if used > limit:
            pace = "over"
        elif not learned:
            pace = "learning"
        elif used - expected >= PACE_MIN_MINOR and used > expected * (1 + PACE_TOLERANCE):
            pace = "ahead"
        else:
            pace = "on_pace"
        rows.append(
            {
                "category": budget.category,
                "limit": to_major(limit),
                "spent": to_major(used),
                "remaining": to_major(limit - used),
                "used_pct": round(used / limit * 100, 1) if limit else None,
                "typical": to_major(typical),
                "expected_by_now": to_major(expected) if learned else None,
                "projected": to_major(projected),
                "on_track": projected <= limit,
                "pace": pace,
                "days_left": days_left,
                "per_day_left": to_major(int((limit - used) / days_left)) if days_left and limit > used else None,
            }
        )
    return rows


def _dismissed(db: Session) -> set[str]:
    return set(db.scalars(select(DismissedInsight.key).where(DismissedInsight.key.startswith(SUGGEST_PREFIX))))


def suggestions(db: Session) -> list[dict]:
    """Limits worth setting or changing, from what you usually spend."""
    learned = learn(db)
    limits = {b.category: b.monthly_limit_minor for b in db.scalars(select(Budget))}
    dismissed = _dismissed(db)
    out, new = [], 0
    for profile in sorted(learned["categories"].values(), key=lambda p: p["typical"], reverse=True):
        category = profile["category"]
        never = f"{SUGGEST_PREFIX}{category}:never"
        if category in NOT_BUDGETED or profile["learning"] or never in dismissed:
            continue
        typical = profile["typical"]
        suggested = _ceil_to(max(typical, profile["bills"]), 5) if profile["fixed"] else _ceil_to(typical, 10)
        if suggested <= 0:
            continue
        usual = f"You usually spend {_gbp(typical)} a month on it"
        if profile["high"] > profile["low"]:
            usual += f" ({_gbp(profile['low'])}–{_gbp(profile['high'])})"
        if profile["trend"]:
            usual += f", and it's been {profile['trend']}"
        limit = limits.get(category)
        recent = list(profile["months"].values())[:4]
        if limit is not None:
            over = sum(1 for v in recent if v > limit)
            under = sum(1 for v in recent if v < 0.75 * limit)
            if over >= 3 and suggested > limit:
                kind = "raise"
                reason = f"Over its limit in {over} of the last {len(recent)} months. {usual}."
            elif under >= 3 and suggested < 0.85 * limit:
                kind = "lower"
                reason = f"Well under its limit in {under} of the last {len(recent)} months. {usual}."
            else:
                continue
        else:
            if profile["fixed"] or typical < NEW_BUDGET_MIN_MINOR or new >= MAX_NEW_SUGGESTIONS:
                continue
            kind = "new"
            reason = f"{usual}."
            new += 1
        dismiss_key = f"{SUGGEST_PREFIX}{category}:{suggested}"
        if dismiss_key in dismissed:
            continue
        out.append(
            {
                "category": category,
                "kind": kind,
                "suggested": to_major(suggested),
                "limit": to_major(limit) if limit is not None else None,
                "typical": to_major(typical),
                "reason": reason,
                "dismiss_key": dismiss_key,
                "never_key": never,
            }
        )
    return out


def learned_summary(db: Session) -> dict:
    """What the app has learned about each category, for showing you."""
    learned = learn(db)
    rows = []
    for p in sorted(learned["categories"].values(), key=lambda p: p["typical"], reverse=True):
        if p["typical"] <= 0 and p["months_spent"] == 0:
            continue
        rows.append(
            {
                "category": p["category"],
                "typical": to_major(p["typical"]),
                "low": to_major(p["low"]),
                "high": to_major(p["high"]),
                "months_spent": p["months_spent"],
                "learning": p["learning"],
                "when": p["when"],
                "days": p["days"],
                "trend": p["trend"],
                "bills": to_major(p["bills"]) if p["bills"] else None,
                "fixed": p["fixed"],
                "merchants": p["merchants"],
            }
        )
    totals = learned["month_totals"]
    return {
        "months": learned["months"],
        "typical_month": to_major(int(median(totals))) if totals else None,
        "categories": rows,
        "suggestions": suggestions(db),
    }


# --- weekly report ---------------------------------------------------------------


def monday_of(day: dt.date) -> dt.date:
    return day - dt.timedelta(days=day.weekday())


def _week_totals(rows: list[Spend], start: dt.date) -> tuple[int, dict[str, int]]:
    end = start + dt.timedelta(days=6)
    by_category: dict[str, int] = defaultdict(int)
    for row in rows:
        if start <= row.day <= end:
            by_category[row.category] += row.value
    return sum(by_category.values()), by_category


def weeks(db: Session, count: int = 12, *, today: dt.date | None = None) -> list[dict]:
    """Recent weeks (Monday to Sunday), newest first."""
    today = today or dt.date.today()
    first = _data_start(db)
    if first is None:
        return []
    rows = _spending(db)
    out = []
    start = monday_of(today)
    while len(out) < count and start + dt.timedelta(days=6) >= first:
        total, _ = _week_totals(rows, start)
        out.append(
            {
                "start": start.isoformat(),
                "end": (start + dt.timedelta(days=6)).isoformat(),
                "spent": to_major(total),
                "complete": start + dt.timedelta(days=6) < today,
            }
        )
        start -= dt.timedelta(days=7)
    return out


def _day_label(day: dt.date) -> str:
    return f"{day:%a} {day.day} {day:%b}"


def week_report(db: Session, start: dt.date, *, today: dt.date | None = None) -> dict:
    today = today or dt.date.today()
    start = monday_of(start)
    end = start + dt.timedelta(days=6)
    through = min(end, today)
    rows = _spending(db)
    first = _data_start(db)

    this = [r for r in rows if start <= r.day <= through]
    spent = sum(r.value for r in this)
    by_category: dict[str, int] = defaultdict(int)
    by_merchant: dict[tuple[str, str], int] = defaultdict(int)
    names: dict[str, str] = {}
    for r in this:
        by_category[r.category] += r.value
        by_merchant[(r.category, r.merchant_key)] += r.value
        names.setdefault(r.merchant_key, r.merchant)

    # The full weeks before, since the data began.
    earlier = []
    for back in range(1, WEEKS_BACK + 1):
        week = start - dt.timedelta(days=7 * back)
        if first is None or week < first:
            break
        earlier.append(_week_totals(rows, week))
    typical = int(median(t for t, _ in earlier)) if len(earlier) >= 3 else None
    usual = {
        c: int(median(cats.get(c, 0) for _, cats in earlier)) if len(earlier) >= 3 else None
        for c in set(by_category) | {c for _, cats in earlier for c in cats}
    }

    categories = sorted(
        (
            {
                "category": c,
                "spent": to_major(by_category.get(c, 0)),
                "usual": to_major(usual[c]) if usual[c] is not None else None,
                "change": to_major(by_category.get(c, 0) - usual[c]) if usual[c] is not None else None,
            }
            for c in usual
            if by_category.get(c, 0) or (usual[c] or 0) > 0
        ),
        key=lambda r: (r["spent"], r["usual"] or 0),
        reverse=True,
    )

    seen_before = {r.merchant_key for r in rows if r.day < start}
    new_places = sorted(
        {r.merchant_key for r in this if r.value > 0 and r.merchant_key not in seen_before},
        key=lambda k: -sum(v for (_, mk), v in by_merchant.items() if mk == k),
    )
    biggest = sorted((r for r in this if r.value > 0), key=lambda r: r.value, reverse=True)[:3]

    month = month_key(through)
    budgets = budget_rows(db, month, through)

    notes = []
    if typical is not None:
        difference = spent - typical
        if abs(difference) < max(NOTE_MIN_MINOR, typical * 0.1):
            notes.append(f"You spent {_gbp(spent)}, about the same as a usual week ({_gbp(typical)}).")
        else:
            notes.append(
                f"You spent {_gbp(spent)}, {_gbp(abs(difference))} {'more' if difference > 0 else 'less'} "
                f"than a usual week ({_gbp(typical)})."
            )
    else:
        notes.append(f"You spent {_gbp(spent)}. A few more weeks and the app can say what's usual for you.")
    if through < end:
        notes[-1] = notes[-1].replace("You spent", f"So far, to {_day_label(through)}, you've spent", 1)
    rises = sorted(
        (
            (by_category.get(c, 0) - u, c)
            for c, u in usual.items()
            if u is not None
            and by_category.get(c, 0) - u >= NOTE_MIN_MINOR
            and by_category.get(c, 0) >= 1.5 * max(u, 1)
        ),
        reverse=True,
    )[:2]
    for _rise, c in rises:
        top = max((k for (cat, k) in by_merchant if cat == c), key=lambda k: by_merchant[(c, k)], default=None)
        where = f", mostly {names[top]}" if top else ""
        notes.append(f"{c} came to {_gbp(by_category[c])}, against a usual {_gbp(usual[c])} a week{where}.")
    if new_places:
        shown = ", ".join(names[k] for k in new_places[:3])
        more = f" and {len(new_places) - 3} more" if len(new_places) > 3 else ""
        notes.append(f"New to you this week: {shown}{more}.")
    if biggest:
        b = biggest[0]
        notes.append(f"Biggest payment: {_gbp(b.value)} at {b.merchant} on {_day_label(b.day)}.")
    for row in budgets:
        if row["pace"] == "over":
            notes.append(f"{row['category']} is over its {_gbp(row['limit'] * 100)} limit for {_month_name(month)}.")
        elif row["pace"] == "ahead":
            notes.append(
                f"{row['category']} is ahead of your usual pace: {_gbp(row['spent'] * 100)} of "
                f"{_gbp(row['limit'] * 100)} by {_day_label(through)}, when you'd usually have spent "
                f"{_gbp(row['expected_by_now'] * 100)}."
            )

    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "through": through.isoformat(),
        "complete": end < today,
        "spent": to_major(spent),
        "payments": sum(1 for r in this if r.value > 0),
        "typical": to_major(typical) if typical is not None else None,
        "weeks_compared": len(earlier),
        "categories": categories,
        "new_places": [names[k] for k in new_places],
        "biggest": [
            {"date": r.day.isoformat(), "merchant": r.merchant, "category": r.category, "amount": to_major(r.value)}
            for r in biggest
        ],
        "budgets_month": month,
        "budgets": budgets,
        "notes": notes,
    }


# --- month-end review ---------------------------------------------------------------


def _month_name(key: str) -> str:
    start, _ = month_bounds(key)
    return f"{start:%B}"


def month_review(db: Session, key: str, *, today: dt.date | None = None) -> dict:
    today = today or dt.date.today()
    start, end = month_bounds(key)
    through = min(end, today)
    learned = learn(db, key)
    profiles = learned["categories"]

    by_category: dict[str, int] = defaultdict(int)
    by_merchant: dict[tuple[str, str], int] = defaultdict(int)
    names: dict[str, str] = {}
    for r in _spending(db):
        if start <= r.day <= through:
            by_category[r.category] += r.value
            by_merchant[(r.category, r.merchant_key)] += r.value
            names.setdefault(r.merchant_key, r.merchant)
    spent = sum(by_category.values())
    totals = learned["month_totals"]
    typical = int(median(totals)) if totals else None

    budgets = budget_rows(db, key, through)
    for row in budgets:
        profile = profiles.get(row["category"])
        limit = round(row["limit"] * 100)
        over = row["spent"] * 100 > limit
        streak = 1
        for value in profile["months"].values() if profile else []:  # newest first
            if (value > limit) != over:
                break
            streak += 1
        row["result"] = "over" if over else "kept"
        row["streak"] = streak

    def top_merchants(category: str) -> list[str]:
        ranked = sorted(((v, k) for (c, k), v in by_merchant.items() if c == category and v > 0), reverse=True)
        return [names[k] for _, k in ranked[:2]]

    changes = []
    for category in set(by_category) | set(profiles):
        usual = profiles[category]["typical"] if category in profiles else 0
        changes.append((by_category.get(category, 0) - usual, category, usual))
    rises = [c for c in sorted(changes, reverse=True) if c[0] >= NOTE_MIN_MINOR][:3]
    falls = [c for c in sorted(changes) if c[0] <= -NOTE_MIN_MINOR][:2]

    label = _month_name(key)
    notes = []
    if typical is not None and learned["months"]:
        difference = spent - typical
        verb = "spent" if end < today else "spent so far"
        if abs(difference) < max(NOTE_MIN_MINOR, typical * 0.05):
            notes.append(f"You {verb} {_gbp(spent)} in {label}, about a usual month ({_gbp(typical)}).")
        else:
            notes.append(
                f"You {verb} {_gbp(spent)} in {label}, {_gbp(abs(difference))} "
                f"{'more' if difference > 0 else 'less'} than a usual month ({_gbp(typical)})."
            )
    else:
        notes.append(f"You spent {_gbp(spent)} in {label}.")
    if budgets:
        kept = [r for r in budgets if r["result"] == "kept"]
        notes.append(f"Kept to {len(kept)} of {len(budgets)} budgets.")
        for row in budgets:
            if row["result"] == "over":
                running = f", {_ordinal(row['streak'])} month running" if row["streak"] > 1 else ""
                notes.append(
                    f"{row['category']} went over by {_gbp(-row['remaining'] * 100)} "
                    f"({_gbp(row['spent'] * 100)} of {_gbp(row['limit'] * 100)}{running})."
                )
    for change, category, usual in rises:
        who = top_merchants(category)
        mostly = f", mostly {' and '.join(who)}" if who else ""
        notes.append(f"{category} was {_gbp(change)} above usual ({_gbp(usual)}){mostly}.")
    for change, category, usual in falls:
        notes.append(f"{category} was {_gbp(-change)} below usual ({_gbp(usual)}).")

    return {
        "month": key,
        "complete": end < today,
        "through": through.isoformat(),
        "spent": to_major(spent),
        "typical": to_major(typical) if typical is not None else None,
        "months_compared": len(learned["months"]),
        "budgets": budgets,
        "changes": [
            {"category": c, "spent": to_major(by_category.get(c, 0)), "usual": to_major(u), "change": to_major(d)}
            for d, c, u in rises + falls
        ],
        "notes": notes,
    }


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"
