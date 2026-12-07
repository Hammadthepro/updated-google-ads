import { ReactNode } from "react";
import { buttonCls, cx } from "../ui";

export type Plan = {
  id: string; code: string; name: string; description: string; highlights: string[]; is_free: boolean; currency: string;
  price_monthly_cents: number; price_yearly_cents: number; trial_days: number; usage_period: string;
  limits: Record<string, number | null>; features: Record<string, boolean>; purchasable: { month: boolean; year: boolean };
  models: { id: string; name: string; category: string; category_label: string; model_name: string | null; campaign_limit: number | null }[];
};
export type Interval = "month" | "year";
/** Where the "Contact sales" card sends people (server setting SALES_CONTACT); null = not set yet. */
export type SalesContact = { kind: "email" | "url"; href: string; label: string } | null;
export type PlansResponse = { plans: Plan[]; sales_contact?: SalesContact };

export const cents = (v: number | null | undefined, currency = "USD") =>
  v === null || v === undefined ? "—" : (v / 100).toLocaleString(undefined, { style: "currency", currency, minimumFractionDigits: v % 100 ? 2 : 0 });

/** `unit` is plural; a limit of exactly 1 drops the trailing "s". */
export const limitText = (v: number | null | undefined, unit: string) =>
  v === null || v === undefined ? `Unlimited ${unit}` : `${v.toLocaleString()} ${v === 1 ? unit.replace(/s$/, "") : unit}`;

// Highlights that repeat a limit or feature line already shown on the card.
const DUPLICATE_HIGHLIGHT = /campaign builds?|ai runs?|models|reporting|monitoring|optimization|priority/i;

const FEATURE_LABEL: Record<string, string> = {
  basic_reporting: "Weekly reports", advanced_reporting: "Advanced reporting", advanced_monitoring: "Advanced monitoring",
  optimization: "Optimization & experiments", priority_processing: "Priority processing",
};

export function IntervalToggle({ value, onChange }: { value: Interval; onChange: (v: Interval) => void }) {
  return (
    <div role="radiogroup" aria-label="Billing period" className="inline-flex rounded-ctrl bg-subtle p-0.5 text-[13px]">
      {(["month", "year"] as Interval[]).map((v) => (
        <button key={v} role="radio" aria-checked={value === v} onClick={() => onChange(v)}
          className={cx("rounded-[6px] px-3 py-1.5 font-medium", value === v ? "bg-sheet text-fg ring-1 ring-rule" : "text-muted hover:text-fg")}>
          {v === "month" ? "Monthly" : "Yearly"}
        </button>))}
    </div>
  );
}

const COLS: Record<number, string> = { 1: "xl:grid-cols-1", 2: "xl:grid-cols-2", 3: "xl:grid-cols-3", 4: "xl:grid-cols-4", 5: "xl:grid-cols-5" };

/** The bottom row of every card: one button height, so buttons and text-only states line up across cards; children fill the width. */
const ActionRow = ({ children }: { children: ReactNode }) => (
  <div className="mt-5 flex min-h-10 items-center [&>*]:w-full">{children}</div>);

/** The last card: bigger or custom plans through sales. Without a configured contact it shows without a button. */
function SalesCard({ contact }: { contact: SalesContact }) {
  return (
    <div className="flex flex-col rounded-panel border border-rule bg-sheet p-5" data-testid="sales-card">
      <h3 className="eyebrow !text-fg">Custom</h3>
      <p className="mt-1 min-h-[2.5rem] text-[13px] text-muted">For agencies and teams that need more than Business.</p>
      <div className="mt-4"><span className="font-display text-[34px] font-bold leading-none tracking-tight text-fg">Let’s talk</span></div>
      <ul className="mt-4 flex-1 space-y-1.5 border-t border-rule pt-4 text-[13px] text-fg">
        <li>More campaign builds and AI runs</li>
        <li>Limits and models set for your team</li>
        <li>A bigger or custom plan</li>
      </ul>
      <ActionRow>
        {contact
          ? <a href={contact.href} className={buttonCls("secondary")} {...(contact.kind === "url" ? { target: "_blank", rel: "noopener noreferrer" } : {})}>Contact sales</a>
          : <div className="text-center text-xs text-muted">Sales contact coming soon</div>}
      </ActionRow>
    </div>
  );
}

/** Plan comparison. `action` renders the button of each card (sign up, subscribe, current plan …). `sales` adds the Contact sales
 * card (pass null when no contact is configured; leave undefined to hide the card). */
export function PlanCards({ plans, interval, currentPlanId, action, sales }: {
  plans: Plan[]; interval: Interval; currentPlanId?: string | null; action: (p: Plan) => ReactNode; sales?: SalesContact;
}) {
  const withSales = sales !== undefined;
  const count = Math.min(plans.length + (withSales ? 1 : 0), 5);
  return (
    <div className={cx("grid gap-4 md:grid-cols-2", count >= 5 ? "lg:grid-cols-3" : "", COLS[count] ?? "xl:grid-cols-4")}>
      {plans.map((p) => {
        const price = interval === "month" ? p.price_monthly_cents : p.price_yearly_cents;
        const current = p.id === currentPlanId;
        const categories = Array.from(new Set(p.models.map((m) => m.category_label)));
        return (
          <div key={p.id} className={cx("flex flex-col rounded-panel border bg-sheet p-5", current ? "border-ink ring-1 ring-ink" : "border-rule")}>
            <div className="flex items-baseline justify-between">
              <h3 className="eyebrow !text-fg">{p.name}</h3>
              {current && <span className="eyebrow">Current plan</span>}
            </div>
            <p className="mt-1 min-h-[2.5rem] text-[13px] text-muted">{p.description}</p>
            <div className="mt-4">
              {p.is_free ? <span className="font-display text-[34px] font-bold leading-none tracking-tight text-fg">Free</span> : (
                <><span className="font-display text-[34px] font-bold leading-none tracking-tight text-fg">{cents(price, p.currency)}</span>
                  <span className="meta"> / {interval === "month" ? "month" : "year"}</span></>)}
              {!p.is_free && p.trial_days > 0 && <div className="meta mt-1">{p.trial_days}-day free trial</div>}
            </div>
            <ul className="mt-4 flex-1 space-y-1.5 border-t border-rule pt-4 text-[13px] text-fg">
              <li>{limitText(p.limits.campaigns, "campaign builds")} / {p.usage_period}</li>
              <li>{limitText(p.limits.ai_runs, "AI runs")} / {p.usage_period}</li>
              {categories.length > 0 && <li>Models: {categories.join(", ")}</li>}
              {Object.entries(p.features).filter(([, on]) => on).map(([k]) => <li key={k}>{FEATURE_LABEL[k] ?? k}</li>)}
              {p.highlights.filter((h) => !DUPLICATE_HIGHLIGHT.test(h)).map((h) => <li key={h}>{h}</li>)}
            </ul>
            <ActionRow>{action(p)}</ActionRow>
          </div>);
      })}
      {withSales && <SalesCard contact={sales ?? null} />}
    </div>
  );
}
