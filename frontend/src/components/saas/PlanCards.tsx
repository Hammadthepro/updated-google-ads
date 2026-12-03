import { ReactNode } from "react";
import { cx } from "../ui";

export type Plan = {
  id: string; code: string; name: string; description: string; highlights: string[]; is_free: boolean; currency: string;
  price_monthly_cents: number; price_yearly_cents: number; trial_days: number; usage_period: string;
  limits: Record<string, number | null>; features: Record<string, boolean>; purchasable: { month: boolean; year: boolean };
  models: { id: string; name: string; category: string; category_label: string; model_name: string | null; campaign_limit: number | null }[];
};
export type Interval = "month" | "year";

export const cents = (v: number | null | undefined, currency = "USD") =>
  v === null || v === undefined ? "—" : (v / 100).toLocaleString(undefined, { style: "currency", currency, minimumFractionDigits: v % 100 ? 2 : 0 });

export const limitText = (v: number | null | undefined, unit: string) => (v === null || v === undefined ? `Unlimited ${unit}` : `${v.toLocaleString()} ${unit}`);

const FEATURE_LABEL: Record<string, string> = {
  basic_reporting: "Weekly reports", advanced_reporting: "Advanced reporting", advanced_monitoring: "Advanced monitoring",
  optimization: "Optimization & experiments", priority_processing: "Priority processing",
};

export function IntervalToggle({ value, onChange }: { value: Interval; onChange: (v: Interval) => void }) {
  return (
    <div role="radiogroup" aria-label="Billing period" className="inline-flex rounded-md bg-slate-100 p-0.5 text-[13px]">
      {(["month", "year"] as Interval[]).map((v) => (
        <button key={v} role="radio" aria-checked={value === v} onClick={() => onChange(v)}
          className={cx("rounded px-3 py-1.5 font-medium", value === v ? "bg-white text-slate-900 shadow-sm" : "text-slate-600 hover:text-slate-900")}>
          {v === "month" ? "Monthly" : "Yearly"}
        </button>))}
    </div>
  );
}

/** Plan comparison. `action` renders the button of each card (sign up, subscribe, current plan …). */
export function PlanCards({ plans, interval, currentPlanId, action }: {
  plans: Plan[]; interval: Interval; currentPlanId?: string | null; action: (p: Plan) => ReactNode;
}) {
  return (
    <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
      {plans.map((p) => {
        const price = interval === "month" ? p.price_monthly_cents : p.price_yearly_cents;
        const current = p.id === currentPlanId;
        const categories = Array.from(new Set(p.models.map((m) => m.category_label)));
        return (
          <div key={p.id} className={cx("flex flex-col rounded-xl border bg-white p-5", current ? "border-brand-500 ring-1 ring-brand-500" : "border-slate-200")}>
            <div className="flex items-baseline justify-between">
              <h3 className="text-base font-semibold text-slate-900">{p.name}</h3>
              {current && <span className="text-2xs font-medium text-brand-700">Current plan</span>}
            </div>
            <p className="mt-1 min-h-[2.5rem] text-[13px] text-slate-600">{p.description}</p>
            <div className="mt-3">
              {p.is_free ? <span className="text-2xl font-semibold text-slate-900">Free</span> : (
                <><span className="text-2xl font-semibold text-slate-900">{cents(price, p.currency)}</span>
                  <span className="text-[13px] text-slate-500"> / {interval === "month" ? "month" : "year"}</span></>)}
              {!p.is_free && p.trial_days > 0 && <div className="text-xs text-emerald-700">{p.trial_days}-day free trial</div>}
            </div>
            <ul className="mt-4 flex-1 space-y-1.5 text-[13px] text-slate-700">
              <li>{limitText(p.limits.campaigns, "campaign builds")} / {p.usage_period}</li>
              <li>{limitText(p.limits.ai_runs, "AI runs")} / {p.usage_period}</li>
              {categories.length > 0 && <li>Models: {categories.join(", ")}</li>}
              {Object.entries(p.features).filter(([, on]) => on).map(([k]) => <li key={k}>{FEATURE_LABEL[k] ?? k}</li>)}
              {p.highlights.filter((h) => !/campaign builds|models|reporting|monitoring|optimization/i.test(h)).map((h) => <li key={h}>{h}</li>)}
            </ul>
            <div className="mt-5">{action(p)}</div>
          </div>);
      })}
    </div>
  );
}
