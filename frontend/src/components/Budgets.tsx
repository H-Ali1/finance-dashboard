import { type FormEvent, useState } from "react";

import { api, useApi } from "../lib/api";
import { categoryColor, dateLabel, money, monthLabel } from "../lib/format";
import type {
  BudgetRow,
  BudgetStatus,
  BudgetSuggestion,
  BudgetWeek,
  LearnedBudgets,
  MonthReview,
  ReportMonth,
  WeekReport,
} from "../types";
import { Card, Empty, ErrorBanner, Loading } from "./ui";

/** Pace is a state: an icon and words carry it, the colour only repeats them. */
const PACE = {
  on_pace: { icon: "✓", label: "On pace", className: "icon-good", fill: "var(--status-good)" },
  ahead: { icon: "!", label: "Ahead of your usual pace", className: "icon-warning", fill: "var(--status-warning)" },
  over: { icon: "!", label: "Over the limit", className: "icon-critical", fill: "var(--status-critical)" },
  learning: { icon: "i", label: "Still learning", className: "icon-info", fill: "var(--series-1)" },
} as const;

export default function Budgets() {
  const [version, setVersion] = useState(0);
  const status = useApi<BudgetStatus>("/api/spending/budgets", [version]);
  const learned = useApi<LearnedBudgets>("/api/budgets/learned", [version]);
  const categories = useApi<{ categories: string[] }>("/api/categories");
  const changed = () => setVersion((v) => v + 1);

  if (status.error) return <ErrorBanner message={status.error} onRetry={status.reload} />;
  if (!status.data) return <Loading />;

  return (
    <div className="stack">
      <ThisMonth status={status.data} categories={categories.data?.categories ?? []} onChanged={changed} />
      {learned.error && <ErrorBanner message={learned.error} onRetry={learned.reload} />}
      {learned.data && learned.data.suggestions.length > 0 && (
        <Suggestions suggestions={learned.data.suggestions} onChanged={changed} />
      )}
      <div className="grid cols-2">
        <WeeklyReport version={version} />
        <MonthEndReview version={version} />
      </div>
      {learned.data && <Learned learned={learned.data} />}
    </div>
  );
}

function PaceBar({ row }: { row: BudgetRow }) {
  const ceiling = Math.max(row.limit, row.spent, 1);
  const pace = PACE[row.pace];
  return (
    <div className="pace-track" title={row.expected_by_now === null ? undefined : `Usually ${money(row.expected_by_now, true)} by now`}>
      <div className="pace-fill" style={{ width: `${Math.min((Math.max(row.spent, 0) / ceiling) * 100, 100)}%`, background: pace.fill }} />
      {row.expected_by_now !== null && (
        <div className="pace-marker" style={{ left: `${Math.min((row.expected_by_now / ceiling) * 100, 100)}%` }} />
      )}
    </div>
  );
}

function PaceLabel({ pace }: { pace: BudgetRow["pace"] }) {
  const p = PACE[pace];
  return (
    <span className="pace-label">
      <span className={`icon-sm ${p.className}`} aria-hidden>
        {p.icon}
      </span>
      {p.label}
    </span>
  );
}

function ThisMonth({ status, categories, onChanged }: { status: BudgetStatus; categories: string[]; onChanged: () => void }) {
  const [category, setCategory] = useState("");
  const [limit, setLimit] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const options = Array.from(new Set([...categories, ...status.unbudgeted.map((row) => row.category)]))
    .filter((name) => !status.budgets.some((row) => row.category === name))
    .sort();

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (!category || !limit) return;
    setSaving(true);
    setError(null);
    try {
      await api.put("/api/budgets", { category, monthly_limit: Number(limit) });
      setCategory("");
      setLimit("");
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const remove = async (name: string) => {
    setError(null);
    try {
      await api.del(`/api/budgets/${encodeURIComponent(name)}`);
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <Card
      title={`This month: ${monthLabel(status.month, true)}`}
      hint={`Day ${status.days_elapsed} of ${status.days_in_month}. The tick on each bar is what you'd usually have spent by now, learned from your own months, so rent paid on the 1st isn't overspending. Heading for is what you've spent plus the regular payments still due.`}
    >
      {error && <ErrorBanner message={error} />}
      {status.budgets.length === 0 ? (
        <Empty>No budgets yet. Set one below, or use a suggestion.</Empty>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Category</th>
                <th>Spent of limit</th>
                <th>Pace</th>
                <th className="num">Left</th>
                <th className="num">Heading for</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {status.budgets.map((row) => (
                <tr key={row.category}>
                  <td className="nowrap">
                    <span className="swatch" style={{ background: categoryColor(row.category) }} />
                    {row.category}
                  </td>
                  <td style={{ minWidth: 180 }}>
                    <div className="tiny" style={{ marginBottom: 4 }}>
                      {money(row.spent, true)} of {money(row.limit, true)}
                    </div>
                    <PaceBar row={row} />
                  </td>
                  <td>
                    <PaceLabel pace={row.pace} />
                    {row.expected_by_now !== null && (
                      <div className="muted tiny">usually {money(row.expected_by_now, true)} by now</div>
                    )}
                  </td>
                  <td className="num">
                    {money(row.remaining, true)}
                    {row.per_day_left !== null && <div className="muted tiny">{money(row.per_day_left, true)} a day</div>}
                  </td>
                  <td className={`num ${row.on_track ? "" : "delta-down"}`}>{money(row.projected, true)}</td>
                  <td className="num">
                    <button className="btn btn-ghost" onClick={() => void remove(row.category)} title={`Remove the ${row.category} budget`}>
                      ✕
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <form className="row" style={{ marginTop: 14 }} onSubmit={save}>
        <select value={category} onChange={(event) => setCategory(event.target.value)} aria-label="Category">
          <option value="">Choose a category…</option>
          {options.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
        <input
          type="number"
          min="0"
          step="5"
          placeholder="Monthly limit (£)"
          aria-label="Monthly limit in pounds"
          value={limit}
          onChange={(event) => setLimit(event.target.value)}
        />
        <button className="btn btn-primary" disabled={saving || !category || !limit}>
          {saving ? "Saving…" : "Set budget"}
        </button>
      </form>
      {status.unbudgeted.length > 0 && (
        <div className="muted tiny" style={{ marginTop: 10 }}>
          No budget yet:{" "}
          {status.unbudgeted
            .slice(0, 6)
            .map((row) => `${row.category} ${money(row.spent, true)}`)
            .join(" · ")}
        </div>
      )}
    </Card>
  );
}

const KIND_ACTION = { new: "Set", raise: "Raise to", lower: "Lower to" } as const;

function Suggestions({ suggestions, onChanged }: { suggestions: BudgetSuggestion[]; onChanged: () => void }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const run = async (category: string, work: () => Promise<unknown>) => {
    setBusy(category);
    setError(null);
    try {
      await work();
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  return (
    <Card title="Suggested limits" hint="From what you usually spend. Say no and it isn't suggested again until your spending changes.">
      {error && <ErrorBanner message={error} />}
      {suggestions.map((s) => (
        <div className="insight" key={s.category}>
          <span className="swatch" style={{ background: categoryColor(s.category), marginTop: 6 }} />
          <div className="body">
            <div className="title">
              {s.category}
              {s.limit !== null && <span className="muted tiny"> · limit now {money(s.limit, true)}</span>}
            </div>
            <div className="detail">{s.reason}</div>
            <div className="row" style={{ gap: 6, marginTop: 8, flexWrap: "wrap" }}>
              <button
                className="btn btn-small btn-primary"
                disabled={busy === s.category}
                onClick={() => void run(s.category, () => api.put("/api/budgets", { category: s.category, monthly_limit: s.suggested }))}
              >
                {KIND_ACTION[s.kind]} {money(s.suggested, true)}
              </button>
              <button
                className="btn btn-small"
                disabled={busy === s.category}
                onClick={() => void run(s.category, () => api.post("/api/insights/dismiss", { key: s.dismiss_key }))}
              >
                Not now
              </button>
              <button
                className="btn btn-small"
                disabled={busy === s.category}
                onClick={() => void run(s.category, () => api.post("/api/insights/dismiss", { key: s.never_key }))}
              >
                Don't suggest for {s.category}
              </button>
            </div>
          </div>
        </div>
      ))}
    </Card>
  );
}

function Notes({ notes }: { notes: string[] }) {
  return (
    <ul className="notes">
      {notes.map((note) => (
        <li key={note}>{note}</li>
      ))}
    </ul>
  );
}

function weekLabel(week: { start: string; end: string }): string {
  return `${dateLabel(week.start)} – ${dateLabel(week.end, true)}`;
}

function WeeklyReport({ version }: { version: number }) {
  const weeks = useApi<{ weeks: BudgetWeek[] }>("/api/budgets/weeks", [version]);
  const [chosen, setChosen] = useState<string | null>(null);
  const list = weeks.data?.weeks ?? [];
  // Last week by default: the one that's finished.
  const start = chosen ?? list.find((w) => w.complete)?.start ?? list[0]?.start ?? null;
  const report = useApi<WeekReport>(start ? `/api/budgets/week?start=${start}` : null, [version]);
  const index = list.findIndex((w) => w.start === start);

  return (
    <Card title="Weekly report" hint="Monday to Sunday, against a usual week of yours">
      {list.length > 0 && (
        <div className="row" style={{ gap: 4, marginBottom: 12 }}>
          <button
            className="btn btn-ghost"
            disabled={index < 0 || index >= list.length - 1}
            onClick={() => setChosen(list[index + 1].start)}
            title="Week before"
          >
            ‹
          </button>
          <select value={start ?? ""} onChange={(event) => setChosen(event.target.value)} aria-label="Week">
            {list.map((w) => (
              <option key={w.start} value={w.start}>
                {weekLabel(w)}
                {w.complete ? "" : " (so far)"}
              </option>
            ))}
          </select>
          <button className="btn btn-ghost" disabled={index <= 0} onClick={() => setChosen(list[index - 1].start)} title="Week after">
            ›
          </button>
        </div>
      )}
      {weeks.error && <ErrorBanner message={weeks.error} onRetry={weeks.reload} />}
      {report.error && <ErrorBanner message={report.error} onRetry={report.reload} />}
      {list.length === 0 ? (
        <Empty>No payments yet.</Empty>
      ) : !report.data ? (
        <Loading />
      ) : (
        <div style={{ opacity: report.loading ? 0.6 : 1 }}>
          <Notes notes={report.data.notes} />
          {report.data.categories.length > 0 && (
            <div className="table-wrap" style={{ marginTop: 12 }}>
              <table>
                <thead>
                  <tr>
                    <th>Category</th>
                    <th className="num">{report.data.complete ? "This week" : "So far"}</th>
                    <th className="num">Usual week</th>
                    <th className="num">Change</th>
                  </tr>
                </thead>
                <tbody>
                  {report.data.categories.slice(0, 10).map((row) => (
                    <tr key={row.category}>
                      <td>
                        <span className="swatch" style={{ background: categoryColor(row.category) }} />
                        {row.category}
                      </td>
                      <td className="num">{money(row.spent, true)}</td>
                      <td className="num muted">{row.usual === null ? "—" : money(row.usual, true)}</td>
                      <td className="num">{row.change === null ? "—" : signed(row.change)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

function signed(value: number): string {
  if (Math.round(value) === 0) return "same";
  return `${value > 0 ? "+" : "−"}${money(Math.abs(value), true)}`;
}

function MonthEndReview({ version }: { version: number }) {
  const months = useApi<{ months: ReportMonth[] }>("/api/report/months", [version]);
  const [chosen, setChosen] = useState<string | null>(null);
  const list = (months.data?.months ?? []).filter((m) => m.complete);
  const month = chosen ?? list[0]?.month ?? null;
  const review = useApi<MonthReview>(month ? `/api/budgets/review?month=${month}` : null, [version]);

  return (
    <Card
      title="Month-end review"
      hint="How the month went against a usual month, and against your budgets as they're set now"
      actions={
        list.length > 0 && (
          <select value={month ?? ""} onChange={(event) => setChosen(event.target.value)} aria-label="Month">
            {list.map((m) => (
              <option key={m.month} value={m.month}>
                {monthLabel(m.month, true)}
              </option>
            ))}
          </select>
        )
      }
    >
      {months.error && <ErrorBanner message={months.error} onRetry={months.reload} />}
      {review.error && <ErrorBanner message={review.error} onRetry={review.reload} />}
      {list.length === 0 ? (
        <Empty>No finished month yet.</Empty>
      ) : !review.data ? (
        <Loading />
      ) : (
        <div style={{ opacity: review.loading ? 0.6 : 1 }}>
          <Notes notes={review.data.notes} />
          {review.data.budgets.length > 0 && (
            <div className="table-wrap" style={{ marginTop: 12 }}>
              <table>
                <thead>
                  <tr>
                    <th>Budget</th>
                    <th className="num">Spent</th>
                    <th className="num">Limit</th>
                    <th>Result</th>
                  </tr>
                </thead>
                <tbody>
                  {review.data.budgets.map((row) => (
                    <tr key={row.category}>
                      <td>
                        <span className="swatch" style={{ background: categoryColor(row.category) }} />
                        {row.category}
                      </td>
                      <td className="num">{money(row.spent, true)}</td>
                      <td className="num muted">{money(row.limit, true)}</td>
                      <td>
                        <PaceLabel pace={row.result === "over" ? "over" : "on_pace"} />
                        {row.streak !== undefined && row.streak > 1 && (
                          <div className="muted tiny">
                            {row.result === "over" ? "" : "kept "}
                            {row.streak} months running
                          </div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

function Learned({ learned }: { learned: LearnedBudgets }) {
  if (learned.months.length === 0) {
    return (
      <Card title="What it has learned">
        <Empty>Nothing yet: it learns from full months of spending.</Empty>
      </Card>
    );
  }
  const first = learned.months[learned.months.length - 1];
  const last = learned.months[0];
  return (
    <Card
      title="What it has learned"
      hint={`From ${learned.months.length === 1 ? monthLabel(last, true) : `${monthLabel(first, true)} to ${monthLabel(last, true)}`}. A usual month: ${money(learned.typical_month, true)}.`}
    >
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Category</th>
              <th className="num">Usual month</th>
              <th className="num">Range</th>
              <th>Habits</th>
              <th>Often at</th>
            </tr>
          </thead>
          <tbody>
            {learned.categories.map((row) => (
              <tr key={row.category}>
                <td className="nowrap">
                  <span className="swatch" style={{ background: categoryColor(row.category) }} />
                  {row.category}
                </td>
                <td className="num">{row.learning ? "—" : money(row.typical, true)}</td>
                <td className="num muted nowrap">
                  {row.low === row.high ? "—" : `${money(row.low, true)}–${money(row.high, true)}`}
                </td>
                <td className="tiny">{habits(row) || <span className="muted">—</span>}</td>
                <td className="tiny muted">{row.merchants.join(", ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function habits(row: LearnedBudgets["categories"][number]): string {
  if (row.learning) {
    return `Still learning: ${row.months_spent} month${row.months_spent === 1 ? "" : "s"} with spending so far, 3 needed`;
  }
  const parts: string[] = [];
  if (row.fixed && row.bills !== null) parts.push(`Mostly regular payments (${money(row.bills, true)} a month)`);
  if (row.when) parts.push(`Goes ${row.when}`);
  if (row.days) parts.push(`Mostly on ${row.days}`);
  if (row.trend) parts.push(row.trend === "rising" ? "Rising lately" : "Falling lately");
  return parts.join(" · ");
}
