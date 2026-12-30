/** Mirrors the FastAPI responses in backend/app/routers. */

export type Severity = "critical" | "warning" | "info" | "good";

export interface Insight {
  key: string;
  severity: Severity;
  title: string;
  detail: string;
  impact: number | null;
  impact_period: string;
  action: string | null;
  area: string;
}

export interface Headline {
  status: "good" | "watch" | "bad";
  message: string;
  month: string;
  net_worth: number;
  projected_net: number;
  counts: Record<Severity, number>;
}

export interface NetWorthItem {
  id: string;
  name: string;
  institution: string;
  kind: string;
  value: number;
  source: string;
  updated_at: string | null;
}

export interface NetWorth {
  as_of: string;
  assets: number;
  liabilities: number;
  net: number;
  liquid: number;
  investments: number;
  pension: number;
  card_debt: number;
  asset_items: NetWorthItem[];
  liability_items: NetWorthItem[];
}

export interface NetWorthPoint {
  date: string;
  net: number;
  assets: number;
  liabilities: number;
}

export interface Upcoming {
  merchant: string;
  amount: number;
  cadence: string;
  next_expected: string;
  days_until_due: number;
  account: string;
  category: string;
}

export interface Cashflow {
  month: string;
  days_elapsed: number;
  days_in_month: number;
  income_so_far: number;
  spend_so_far: number;
  net_so_far: number;
  daily_spend_rate: number;
  fixed_so_far: number;
  variable_so_far: number;
  projected_variable: number;
  projected_spend: number;
  projected_income: number;
  projected_net: number;
  committed_upcoming: number;
  upcoming: Upcoming[];
  average_income: number;
  average_spend: number;
  typical_income: number;
  typical_spend: number;
  typical_essential: number;
  typical_discretionary: number;
  typical_variable: number;
  typical_fixed: number;
  months_of_history: number;
  savings_rate: number | null;
  current_savings_rate: number | null;
  liquid: number;
  runway_months: number | null;
  history: {
    month: string;
    income: number;
    spend: number;
    essential: number;
    discretionary: number;
    fixed: number;
    variable: number;
    net: number;
  }[];
  burn?: { date: string; spend: number; cumulative: number }[];
}

export interface CategoryRow {
  category: string;
  total: number;
  transactions: number;
  share: number;
}

export interface SpendingBreakdown {
  start: string;
  end: string;
  /** Every category, so it matches Cash flow: refunds can take one below nothing. */
  total_spend: number;
  categories: CategoryRow[];
  /** Categories where refunds came to more than was spent: in the total, with no bar. */
  refunds_outweigh?: { category: string; total: number }[];
}

/** One payment in the monthly report. `amount` is what it adds to spending: a refund is negative. */
export interface ReportLine {
  id: number;
  date: string;
  amount: number;
  merchant: string;
  description: string;
  account: string;
  category: string;
  set_by: string;
  status: string;
}

export interface ReportCategory {
  category: string;
  total: number;
  /** Of the month's spending; null for a category refunds took below nothing. */
  share: number | null;
  payments: number;
  refunds: number;
  merchants: { merchant: string; merchant_key: string; total: number; payments: number }[];
  transactions: ReportLine[];
}

/** What a payment a check lists can be told. */
export type ReportAction = "transfer" | "spending" | "leave_out" | "category" | "mine" | "fine";

export interface ReportCheck {
  key: string;
  status: "ok" | "warn" | "info";
  title: string;
  detail: string;
  amount: number | null;
  transactions: ReportLine[];
  actions: ReportAction[];
}

export interface MonthReport {
  month: string;
  start: string;
  end: string;
  complete: boolean;
  /** The last day counted: the month's end, or today while it's still going. */
  through: string;
  totals: {
    spending: number;
    money_out: number;
    spent_before_refunds: number;
    refunds: number;
    payments: number;
    typical: number | null;
    change_pct: number | null;
  };
  categories: ReportCategory[];
  /** All the money that left your counted accounts, by where it went; adds up to totals.money_out. */
  money_out: { key: string; label: string; total: number; payments: number; transactions: ReportLine[] }[];
  checks: ReportCheck[];
  to_check: number;
}

export interface ReportMonth {
  month: string;
  spending: number;
  payments: number;
  complete: boolean;
}

export interface MonthlyTrend {
  months: {
    month: string;
    income: number;
    spend: number;
    net: number;
    savings_rate: number | null;
  }[];
}

export interface CategoryTrend {
  months: string[];
  current_month: string;
  comparison: string;
  through_day: number | null;
  categories: {
    category: string;
    current: number;
    average: number;
    change_pct: number | null;
    change: number;
    series: { month: string; total: number }[];
  }[];
}

/** A budget at a point in the month, against your own pace through it. */
export interface BudgetRow {
  category: string;
  limit: number;
  spent: number;
  remaining: number;
  used_pct: number | null;
  /** What a month of this category usually costs you. */
  typical: number;
  /** What you'd usually have spent by now; null while still learning. */
  expected_by_now: number | null;
  /** What's gone, plus what's usually still to come. */
  projected: number;
  on_track: boolean;
  pace: "on_pace" | "ahead" | "over" | "learning";
  days_left: number;
  per_day_left: number | null;
  /** Month-end review only. */
  result?: "kept" | "over";
  streak?: number;
}

export interface BudgetStatus {
  month: string;
  days_elapsed: number;
  days_in_month: number;
  total_spent: number;
  budgets: BudgetRow[];
  unbudgeted: { category: string; spent: number }[];
}

/** What the app has learned about a category from recent months. */
export interface LearnedCategory {
  category: string;
  typical: number;
  low: number;
  high: number;
  months_spent: number;
  learning: boolean;
  when: string | null;
  days: string | null;
  trend: "rising" | "falling" | null;
  bills: number | null;
  fixed: boolean;
  merchants: string[];
}

export interface BudgetSuggestion {
  category: string;
  kind: "new" | "raise" | "lower";
  suggested: number;
  limit: number | null;
  typical: number;
  reason: string;
  dismiss_key: string;
  never_key: string;
}

export interface LearnedBudgets {
  months: string[];
  typical_month: number | null;
  categories: LearnedCategory[];
  suggestions: BudgetSuggestion[];
}

export interface BudgetWeek {
  start: string;
  end: string;
  spent: number;
  complete: boolean;
}

export interface WeekReport {
  start: string;
  end: string;
  through: string;
  complete: boolean;
  spent: number;
  payments: number;
  typical: number | null;
  weeks_compared: number;
  categories: { category: string; spent: number; usual: number | null; change: number | null }[];
  new_places: string[];
  biggest: { date: string; merchant: string; category: string; amount: number }[];
  budgets_month: string;
  budgets: BudgetRow[];
  notes: string[];
}

export interface MonthReview {
  month: string;
  complete: boolean;
  through: string;
  spent: number;
  typical: number | null;
  months_compared: number;
  budgets: BudgetRow[];
  changes: { category: string; spent: number; usual: number; change: number }[];
  notes: string[];
}

export interface Subscription {
  merchant: string;
  merchant_key: string;
  family: string;
  category: string;
  type: "bill" | "subscription";
  cadence: string;
  amount: number;
  typical_amount: number;
  annual_cost: number;
  monthly_cost: number;
  occurrences: number;
  first_seen: string;
  last_seen: string;
  next_expected: string;
  days_until_due: number;
  status: "active" | "overdue" | "stopped";
  price_change: {
    from: number;
    to: number;
    pct: number;
    direction: "up" | "down";
    annual_impact: number;
  } | null;
  account: string;
  account_id: number;
  institution: string;
  total_paid: number;
  duplicate_of?: string[];
}

export interface SubscriptionSummary {
  count: number;
  active_count: number;
  monthly_total: number;
  annual_total: number;
  subscription_count: number;
  subscription_monthly: number;
  subscription_annual: number;
  bills_monthly: number;
  bills_annual: number;
  price_rises: Subscription[];
  stopped: Subscription[];
  duplicates: Subscription[];
}

export interface Account {
  id: number;
  name: string;
  institution: string;
  provider: string;
  kind: string;
  currency: string;
  balance: number;
  available: number | null;
  is_liability: boolean;
  include_in_networth: boolean;
  is_active: boolean;
  flip_sign: boolean;
  /** "Tutoring" when bank transfers from people into this account are tutoring. */
  income_default: string | null;
  updated_at: string | null;
  holdings: {
    ticker: string;
    name?: string;
    quantity: number;
    current_price: number;
    /** Currency of current_price (the share's own, e.g. USD); value and ppl are in GBP. */
    price_currency?: string;
    value: number;
    ppl: number;
  }[];
}

export interface IncomeSource {
  source: string;
  label: string;
  this_month: number;
  this_month_payments: number;
  typical: number;
  average: number;
  total: number;
  months_paid: number;
  months_counted: number;
  regularity: string;
  variation_pct: number | null;
  payday: number | null;
  payments_per_month: number;
  payers_per_month: number;
  payers: number;
  trend: { recent: number; previous: number; change_pct: number | null; direction: "up" | "down" | "steady" | null };
  series: { month: string; total: number; payments: number; payers: number }[];
}

export interface IncomePayer {
  merchant_key: string;
  payer: string;
  source: string;
  source_set_by: string;
  last_date: string;
  last_amount: number;
  payments: number;
  total: number;
  months: number;
  accounts: string[];
}

export interface IncomeBreakdown {
  months: string[];
  current_month: string;
  sources: IncomeSource[];
  total: { this_month: number; typical: number };
  series: Record<string, number | string>[];
  not_income: { refunds_this_month: number; own_money_this_month: number; refunds: number; own_money: number };
  payers: IncomePayer[];
}

export interface ManualAsset {
  id: number;
  name: string;
  kind: "asset" | "liability";
  category: string;
  value: number;
  currency: string;
  notes: string | null;
  updated_at: string | null;
}

export interface Transaction {
  id: number;
  date: string;
  amount: number;
  currency: string;
  merchant: string;
  merchant_key: string;
  description: string;
  category: string;
  /** auto | rule | manual | learned */
  category_source: string;
  /** What the bank calls the merchant, when a rule or you renamed it. */
  bank_merchant: string | null;
  merchant_source: "rule" | "manual" | null;
  status: string;
  is_transfer: boolean;
  excluded: boolean;
  notes: string | null;
  account: string;
  account_id: number;
  institution: string;
}

export interface UncategorisedMerchant {
  merchant: string;
  merchant_key: string;
  example: string;
  last_date: string;
  account: string;
  /** "Uncategorised", or for a learned row the category it was filed in. */
  category: string;
  transactions: number;
  total: number;
  /** A guess from the merchants you've categorised, when there's a fair one. */
  suggestion?: { category: string; probability: number; because: string[] } | null;
}

export interface UncategorisedList {
  days: number;
  total: number;
  transactions: number;
  merchant_count: number;
  /** Merchants filed by learning, waiting for you to check. */
  learned_count: number;
  /** How many merchants you've categorised, to learn from. */
  learned_from: number;
  merchants: UncategorisedMerchant[];
  learned: UncategorisedMerchant[];
}

export type MatchType = "contains" | "words" | "exact" | "regex";

/** A rule: every condition set must hold, then every action applies. */
export interface Rule {
  id: number;
  pattern: string;
  match_type: MatchType;
  field: "merchant" | "description";
  direction: "in" | "out" | null;
  /** The size of the amount in pounds, whichever way the money went. */
  amount_min: number | null;
  amount_max: number | null;
  account_id: number | null;
  payment_type: string | null;
  category: string | null;
  rename_to: string | null;
  exclude: boolean;
  priority: number;
}

export interface RulePreview {
  matches: number;
  changes: number;
  examples: {
    id: number;
    date: string;
    amount: number;
    description: string;
    account: string;
    merchant: string;
    category: string;
    excluded: boolean;
    new_merchant: string;
    new_category: string;
    new_excluded: boolean;
    changes: boolean;
    /** False: the rule before this edit matched it, and the edit lets it go. */
    matched: boolean;
  }[];
}

export interface Connection {
  id: number;
  provider: string;
  institution_name: string;
  status: string;
  last_synced_at: string | null;
  last_error: string | null;
  account_count: number;
  /** TrueLayer banks: when the 90 days of access end. */
  expires_at: string | null;
  /** TrueLayer banks: TrueLayer's id for the bank, e.g. ob-hsbc. */
  bank_id: string | null;
}

export interface TrueLayerBank {
  provider_id: string;
  name: string;
  logo_url: string | null;
  scopes: string[];
}

export interface ConnectionsResponse {
  connections: Connection[];
  providers: Record<string, { configured: boolean; how: string }>;
}

export interface Anomaly {
  id: number;
  date: string;
  merchant: string;
  category: string;
  amount: number;
  account: string;
  z_score: number;
  severity: Severity;
  reasons: string[];
}

export interface DoubleCharge {
  merchant: string;
  amount: number;
  dates: string[];
  account: string;
  transaction_ids: number[];
}

export interface Dashboard {
  headline: Headline;
  networth: NetWorth;
  networth_history: NetWorthPoint[];
  cashflow: Cashflow;
  spending: SpendingBreakdown;
  trend: MonthlyTrend;
  budgets: BudgetStatus;
  subscriptions: SubscriptionSummary;
  upcoming: Upcoming[];
  insights: Insight[];
  top_merchants: {
    merchant: string;
    category: string;
    total: number;
    transactions: number;
    average: number;
  }[];
}

export interface Health {
  status: string;
  accounts: number;
  transactions: number;
  latest_transaction: string | null;
  providers_configured: Record<string, boolean>;
  base_currency: string;
}
