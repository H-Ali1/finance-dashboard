import { Fragment, type ReactNode, useState } from "react";
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from "recharts";

import { api, useApi } from "../lib/api";
import { categoryColor, dateLabel, money, monthLabel, percent } from "../lib/format";
import type { MonthReport, ReportAction, ReportCategory, ReportCheck, ReportLine, ReportMonth } from "../types";
import { Card, Empty, ErrorBanner, Loading, Stat } from "./ui";

/** Past this, a pie's slices blur: the rest fold into "Other". */
const MAX_SLICES = 7;
const OTHER = "Other";
const OTHER_COLOR = "var(--text-muted)";

type Slice = { name: string; value: number; share: number; payments: number; color: string; members: string[] };

/**
 * The biggest categories get a slice each, in their own fixed colour. The
 * palette has fewer colours than there are categories, so a category whose
 * colour a bigger one already has joins "Other" rather than share it.
 */
function slicesFor(categories: ReportCategory[]): { slices: Slice[]; colorOf: Record<string, string> } {
  const spending = categories.filter((row) => row.total > 0);
  const whole = spending.reduce((sum, row) => sum + row.total, 0);
  const slices: Slice[] = [];
  const used = new Set<string>();
  const rest: ReportCategory[] = [];
  const colorOf: Record<string, string> = {};
  for (const row of spending) {
    const color = categoryColor(row.category);
    if (slices.length < MAX_SLICES - 1 && !used.has(color)) {
      used.add(color);
      colorOf[row.category] = color;
      slices.push({
        name: row.category,
        value: row.total,
        share: whole ? (row.total / whole) * 100 : 0,
        payments: row.payments,
        color,
        members: [row.category],
      });
    } else {
      rest.push(row);
    }
  }
  if (rest.length === 1 && slices.length < MAX_SLICES && !used.has(categoryColor(rest[0].category))) {
    const [row] = rest;
    colorOf[row.category] = categoryColor(row.category);
    slices.push({
      name: row.category,
      value: row.total,
      share: whole ? (row.total / whole) * 100 : 0,
      payments: row.payments,
      color: colorOf[row.category],
      members: [row.category],
    });
  } else if (rest.length > 0) {
    const value = rest.reduce((sum, row) => sum + row.total, 0);
    for (const row of rest) colorOf[row.category] = OTHER_COLOR;
    slices.push({
      name: OTHER,
      value,
      share: whole ? (value / whole) * 100 : 0,
      payments: rest.reduce((sum, row) => sum + row.payments, 0),
      color: OTHER_COLOR,
      members: rest.map((row) => row.category),
    });
  }
  return { slices, colorOf };
}

function SliceTooltip({ active, payload }: { active?: boolean; payload?: { payload: Slice }[] }) {
  if (!active || !payload?.length) return null;
  const slice = payload[0].payload;
  return (
    <div className="tooltip">
      <div className="t-label">
        <span className="swatch" style={{ background: slice.color }} />
        {slice.name}
      </div>
      <div className="t-row">
        <span className="t-name">Spent</span>
        <span className="t-value">{money(slice.value)}</span>
      </div>
      <div className="t-row">
        <span className="t-name">Share</span>
        <span className="t-value">{percent(slice.share, 1)}</span>
      </div>
      <div className="t-row">
        <span className="t-name">Payments</span>
        <span className="t-value">{slice.payments}</span>
      </div>
      {slice.members.length > 1 && <div className="muted tiny">{slice.members.join(", ")}</div>}
    </div>
  );
}

export default function Report() {
  const months = useApi<{ months: ReportMonth[] }>("/api/report/months");
  const [month, setMonth] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const chosen = month ?? months.data?.months[0]?.month ?? null;
  const report = useApi<MonthReport>(chosen ? `/api/report?month=${chosen}` : null, [version]);
  const categories = useApi<{ categories: string[] }>("/api/categories");
  // The category opened, and in which month: another month starts folded.
  const [opened, setOpened] = useState<{ month: string | null; category: string } | null>(null);
  const open = opened?.month === chosen ? opened.category : null;
  const setOpen = (category: string | null) => setOpened(category === null ? null : { month: chosen, category });

  if (months.error) return <ErrorBanner message={months.error} onRetry={months.reload} />;
  if (!months.data) return <Loading />;
  if (months.data.months.length === 0) return <Empty>No spending yet. Connect a bank or import a statement first.</Empty>;

  const list = months.data.months;
  const index = list.findIndex((m) => m.month === chosen);
  const changed = () => {
    setVersion((v) => v + 1);
    void months.reload();
  };

  const showCategory = (name: string) => {
    setOpen(name);
    requestAnimationFrame(() => document.getElementById(`cat-${name}`)?.scrollIntoView({ block: "nearest", behavior: "smooth" }));
  };

  return (
    <div className="stack">
      <div className="row-between">
        <div className="row">
          <button
            className="btn btn-ghost"
            onClick={() => setMonth(list[index + 1].month)}
            disabled={index < 0 || index >= list.length - 1}
            title="Month before"
          >
            ‹
          </button>
          <label className="muted tiny" htmlFor="report-month">
            Month
          </label>
          <select id="report-month" value={chosen ?? ""} onChange={(event) => setMonth(event.target.value)}>
            {list.map((m) => (
              <option key={m.month} value={m.month}>
                {monthLabel(m.month, true)}
                {m.complete ? "" : " (so far)"}
              </option>
            ))}
          </select>
          <button
            className="btn btn-ghost"
            onClick={() => setMonth(list[index - 1].month)}
            disabled={index <= 0}
            title="Month after"
          >
            ›
          </button>
        </div>
        {report.data && !report.data.complete && (
          <div className="muted tiny">So far: to {dateLabel(report.data.through)}</div>
        )}
      </div>

      {report.error && <ErrorBanner message={report.error} onRetry={report.reload} />}
      {!report.data ? (
        <Loading />
      ) : (
        <div className="stack" style={{ opacity: report.loading ? 0.6 : 1 }}>
          <Summary report={report.data} />
          <div className="grid cols-2">
            <WhereItWent report={report.data} onPick={showCategory} />
            <MoneyOut report={report.data} />
          </div>
          <Tallies report={report.data} open={open} onToggle={(name) => setOpen(open === name ? null : name)} />
          <Checks report={report.data} categories={categories.data?.categories ?? []} onChanged={changed} />
        </div>
      )}
    </div>
  );
}

function Summary({ report }: { report: MonthReport }) {
  const { totals } = report;
  const change = totals.change_pct;
  return (
    <div className="grid cols-4">
      <Stat
        label={report.complete ? `Spent in ${monthLabel(report.month, true)}` : "Spent so far"}
        value={money(totals.spending)}
        note={totals.refunds > 0 ? `after ${money(totals.refunds)} of refunds` : "no refunds"}
      />
      <Stat
        label="Typical month"
        value={money(totals.typical)}
        note={
          change === null
            ? "not enough history"
            : `${report.complete ? "" : "so far "}${percent(Math.abs(change))} ${change >= 0 ? "above" : "below"} typical`
        }
        small
      />
      <Stat label="Payments" value={totals.payments.toLocaleString("en-GB")} note="in spending categories" small />
      <Stat
        label="Checks"
        value={report.to_check === 0 ? "All clear" : `${report.to_check} to look at`}
        note="on how the total is worked out"
        small
      />
    </div>
  );
}

function WhereItWent({ report, onPick }: { report: MonthReport; onPick: (category: string) => void }) {
  const { slices } = slicesFor(report.categories);
  return (
    <Card title="Where it went" hint="Each slice is a category's share of the month. Pick one to see its payments.">
      {slices.length === 0 ? (
        <Empty>No spending this month.</Empty>
      ) : (
        <div className="pie-layout">
          <div className="pie-chart">
            <ResponsiveContainer width="100%" height={240}>
              <PieChart>
                <Pie
                  data={slices}
                  dataKey="value"
                  nameKey="name"
                  outerRadius="95%"
                  startAngle={90}
                  endAngle={-270}
                  stroke="var(--surface-1)"
                  strokeWidth={2}
                  isAnimationActive={false}
                  onClick={(_: unknown, index: number) => onPick(slices[index].members[0])}
                  cursor="pointer"
                >
                  {slices.map((slice) => (
                    <Cell key={slice.name} fill={slice.color} />
                  ))}
                </Pie>
                <Tooltip content={<SliceTooltip />} />
              </PieChart>
            </ResponsiveContainer>
          </div>
          {/* The legend names every slice with its figure, so colour is never the only cue. */}
          <ul className="pie-legend">
            {slices.map((slice) => (
              <li key={slice.name}>
                <button className="link-button" onClick={() => onPick(slice.members[0])}>
                  <span className="swatch" style={{ background: slice.color }} />
                  <span className="name" title={slice.members.join(", ")}>
                    {slice.name}
                  </span>
                  <span className="value">{money(slice.value, true)}</span>
                  <span className="muted tiny share">{percent(slice.share)}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}

function MoneyOut({ report }: { report: MonthReport }) {
  const [open, setOpen] = useState<string | null>(null);
  const { totals } = report;
  return (
    <Card title="Where the total comes from" hint="Everything that left your counted accounts, and why only some is spending">
      <div className="table-wrap">
        <table>
          <tbody>
            {report.money_out.map((part) => (
              <Fragment key={part.key}>
                <tr>
                  <td>
                    {part.transactions.length > 0 ? (
                      <button className="link-button" onClick={() => setOpen((k) => (k === part.key ? null : part.key))}>
                        {open === part.key ? "▾" : "▸"} {part.label}
                      </button>
                    ) : (
                      <strong>{part.label}</strong>
                    )}
                    <span className="muted tiny"> · {part.payments}</span>
                  </td>
                  <td className="num">{money(part.total)}</td>
                </tr>
                {open === part.key && (
                  <tr>
                    <td colSpan={2}>
                      <Lines lines={part.transactions} />
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
            <tr className="total-row">
              <td>Money out</td>
              <td className="num">{money(totals.money_out)}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p className="muted tiny" style={{ marginTop: 10 }}>
        {money(totals.spent_before_refunds)} spending − {money(totals.refunds)} refunds ={" "}
        <strong>{money(totals.spending)}</strong> spent.
      </p>
    </Card>
  );
}

function Tallies({ report, open, onToggle }: { report: MonthReport; open: string | null; onToggle: (name: string) => void }) {
  const { colorOf } = slicesFor(report.categories);
  const total = report.categories.reduce((sum, row) => sum + row.total, 0);
  return (
    <Card title="Category tallies" hint="Each total is the payments under it, less refunds. Open a category to see them.">
      {report.categories.length === 0 ? (
        <Empty>No spending this month.</Empty>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Category</th>
                <th className="num">Payments</th>
                <th className="num">Share</th>
                <th className="num">Total</th>
              </tr>
            </thead>
            <tbody>
              {report.categories.map((row) => (
                <Fragment key={row.category}>
                  <tr id={`cat-${row.category}`} className={open === row.category ? "row-open" : undefined}>
                    <td>
                      <button className="link-button" onClick={() => onToggle(row.category)} aria-expanded={open === row.category}>
                        {open === row.category ? "▾" : "▸"}{" "}
                        <span className="swatch" style={{ background: colorOf[row.category] ?? OTHER_COLOR }} />
                        {row.category}
                      </button>
                      {colorOf[row.category] === OTHER_COLOR && <span className="muted tiny"> · in Other</span>}
                    </td>
                    <td className="num">
                      {row.payments}
                      {row.refunds > 0 && <span className="muted tiny"> ({row.refunds} back)</span>}
                    </td>
                    <td className="num">{row.share === null ? "—" : percent(row.share, 1)}</td>
                    <td className="num">{money(row.total)}</td>
                  </tr>
                  {open === row.category && (
                    <tr>
                      <td colSpan={4} className="drill">
                        <div className="muted tiny" style={{ marginBottom: 6 }}>
                          By merchant
                        </div>
                        <table className="inner">
                          <tbody>
                            {row.merchants.map((m) => (
                              <tr key={m.merchant_key}>
                                <td>{m.merchant}</td>
                                <td className="num muted">{m.payments}</td>
                                <td className="num">{money(m.total)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                        <div className="muted tiny" style={{ margin: "12px 0 6px" }}>
                          Every payment
                        </div>
                        <Lines lines={row.transactions} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
              <tr className="total-row">
                <td>Total</td>
                <td className="num">{report.totals.payments}</td>
                <td />
                <td className="num">{money(total)}</td>
              </tr>
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

const SET_BY: Record<string, string> = { manual: "you", rule: "a rule", learned: "learning", auto: "the app" };

function Lines({ lines, children }: { lines: ReportLine[]; children?: (line: ReportLine) => ReactNode }) {
  return (
    <table className="inner">
      <tbody>
        {lines.map((line) => (
          <tr key={line.id}>
            <td className="nowrap">{dateLabel(line.date)}</td>
            <td>
              <div>{line.merchant}</div>
              <div className="muted tiny" title={`Category set by ${SET_BY[line.set_by] ?? line.set_by}`}>
                {line.description !== line.merchant ? line.description : ""}
                {line.status === "pending" ? " · pending" : ""}
              </div>
            </td>
            <td className="muted tiny">{line.account}</td>
            <td className="num">{money(line.amount)}</td>
            {children && <td className="actions">{children(line)}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const STATUS = {
  warn: { icon: "!", label: "To check", className: "icon-warning" },
  info: { icon: "i", label: "For info", className: "icon-info" },
  ok: { icon: "✓", label: "Fine", className: "icon-good" },
} as const;

const ORDER = { warn: 0, info: 1, ok: 2 } as const;

function Checks({
  report,
  categories,
  onChanged,
}: {
  report: MonthReport;
  categories: string[];
  onChanged: () => void;
}) {
  const checks = [...report.checks].sort((a, b) => ORDER[a.status] - ORDER[b.status]);
  return (
    <Card title="Checks on the totals" hint="The usual ways a total goes wrong, checked for this month">
      {checks.map((check) => (
        // Keyed by month too: a check opens or folds afresh in each month.
        <CheckRow key={`${report.month}:${check.key}`} check={check} categories={categories} onChanged={onChanged} />
      ))}
    </Card>
  );
}

function CheckRow({ check, categories, onChanged }: { check: ReportCheck; categories: string[]; onChanged: () => void }) {
  const [open, setOpen] = useState(check.status === "warn" && check.transactions.length <= 5);
  const [busy, setBusy] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const status = STATUS[check.status];

  const act = async (line: ReportLine, action: ReportAction, category?: string) => {
    setBusy(line.id);
    setError(null);
    try {
      if (action === "transfer") await api.patch(`/api/transactions/${line.id}`, { is_transfer: true });
      else if (action === "leave_out") await api.patch(`/api/transactions/${line.id}`, { excluded: true });
      else if (action === "category" && category) await api.patch(`/api/transactions/${line.id}`, { category });
      else await api.post("/api/insights/dismiss", { key: `report:${check.key}:${line.id}` });
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="insight">
      <span className={`icon ${status.className}`} aria-label={status.label} title={status.label}>
        {status.icon}
      </span>
      <div className="body">
        <div className="title">{check.title}</div>
        <div className="detail">{check.detail}</div>
        {error && <div className="banner error tiny">{error}</div>}
        {check.transactions.length > 0 && (
          <>
            <button className="link-button tiny" onClick={() => setOpen((o) => !o)} style={{ marginTop: 6 }}>
              {open ? "▾ Hide" : "▸ Show"} {check.transactions.length === 1 ? "the payment" : `the ${check.transactions.length} payments`}
            </button>
            {open && (
              <div style={{ marginTop: 6 }}>
                <Lines lines={check.transactions}>
                  {(line) => (
                    <div className="row" style={{ gap: 6, justifyContent: "flex-end", flexWrap: "wrap" }}>
                      {check.actions.map((action) =>
                        action === "category" ? (
                          <select
                            key={action}
                            aria-label="Give it a category"
                            value=""
                            disabled={busy === line.id}
                            onChange={(event) => void act(line, "category", event.target.value)}
                          >
                            <option value="">File under…</option>
                            {categories
                              .filter((name) => name !== line.category)
                              .map((name) => (
                                <option key={name} value={name}>
                                  {name}
                                </option>
                              ))}
                          </select>
                        ) : (
                          <button
                            key={action}
                            className="btn btn-small"
                            disabled={busy === line.id}
                            onClick={() => void act(line, action)}
                          >
                            {ACTION_LABEL[action]}
                          </button>
                        ),
                      )}
                    </div>
                  )}
                </Lines>
              </div>
            )}
          </>
        )}
      </div>
      {check.amount !== null && check.status !== "ok" && <div className="impact">{money(check.amount)}</div>}
    </div>
  );
}

const ACTION_LABEL: Record<Exclude<ReportAction, "category">, string> = {
  transfer: "It's a transfer",
  spending: "It's spending",
  leave_out: "Leave this one out",
  mine: "It went to my account",
  fine: "It's right",
};
