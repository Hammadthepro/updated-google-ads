import { useState } from "react";
import { compact, DataTable, usd } from "./report/DataTable";
import type { Col } from "./report/DataTable";
import { Badge, Button, Input, Notice } from "./ui";

type Row = { keyword: string; ad_group: string; match_types: string[]; avg_monthly_searches: number | null; cpc: number | null; cpc_basis: string;
  competition: string | null; metric_source: string; retrieved_at: string | null; measured: boolean };

const money = (v: number | null | undefined, digits = 0) => (typeof v === "number" ? `$${v.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })}` : "not measured");
const range = (r: any, fmt: (v: number) => string) => (r ? `${fmt(r.low)} – ${fmt(r.high)} (expected ${fmt(r.expected)})` : "—");

/** The budget recommendation produced AFTER drafting, from the drafted keywords and their measured metrics. Accepting = keeping this
 *  version's budget (it is approved with the version); changing it creates a new version through the plan editor. */
export function BudgetRecommendation({ rec, currentMonthly, canEdit, onSetBudget, busy }: {
  rec: any; currentMonthly?: number | null; canEdit?: boolean; onSetBudget?: (monthly: number) => void; busy?: boolean;
}) {
  const [value, setValue] = useState("");
  if (!rec) return <p className="text-sm text-slate-500">No post-draft budget analysis for this version (it was prepared before budgets were analysed after drafting).</p>;
  const cols: Col<Row>[] = [
    { key: "keyword", label: "Keyword" },
    { key: "ad_group", label: "Ad group" },
    { key: "match_types", label: "Match", value: (r) => r.match_types.join(", ") },
    { key: "avg_monthly_searches", label: "Searches/mo", align: "right", render: (r) => compact(r.avg_monthly_searches) ?? <span className="text-slate-400">not measured</span> },
    { key: "cpc", label: "Avg CPC", align: "right", render: (r) => usd(r.cpc) ?? <span className="text-slate-400">not measured</span> },
    { key: "competition", label: "Competition", render: (r) => r.competition ?? "—" },
    { key: "metric_source", label: "Source", render: (r) => <span className="text-xs">{r.metric_source}{r.retrieved_at ? ` · ${String(r.retrieved_at).slice(0, 10)}` : ""}</span> },
  ];
  const e = rec.estimates || {};
  const matches = typeof currentMonthly === "number" && rec.recommended_monthly_budget && Math.abs(currentMonthly - rec.recommended_monthly_budget) < 0.5;
  if (rec.forecast_status === "unavailable") {
    return (
      <div className="space-y-3" aria-label="Budget recommendation">
        <Notice tone="red"><b>Forecast unavailable — research incomplete.</b> {rec.explanation}</Notice>
        {(rec.provider_failures ?? []).length > 0 && <ul className="list-disc pl-5 text-sm text-slate-700" aria-label="Why metrics are missing">{rec.provider_failures.map((f: string) => <li key={f}>{f}</li>)}</ul>}
        <p className="text-sm text-slate-600">No budget, clicks, conversions or cost per lead are estimated from assumptions alone.{typeof currentMonthly === "number" && currentMonthly > 0 ? ` This version uses the budget the team entered (${money(currentMonthly)}/month), without a forecast.` : ""}</p>
        {canEdit && onSetBudget && (
          <div className="flex flex-wrap items-end gap-2">
            <div className="w-40"><Input aria-label="Monthly budget" inputMode="decimal" placeholder="Monthly budget $" value={value} onChange={(ev) => setValue(ev.target.value)} /></div>
            <Button disabled={busy || !(Number(value) > 0)} onClick={() => onSetBudget(Number(value))}>Use this budget (new version)</Button>
          </div>)}
      </div>);
  }
  return (
    <div className="space-y-3" aria-label="Budget recommendation">
      {rec.forecast_headline && <p className="text-sm font-medium text-slate-900">{rec.forecast_headline}</p>}
      {(rec.structure_excluded ?? []).length > 0 && <p className="text-xs text-slate-500">Not counted (blocked by the campaign's own negatives): {rec.structure_excluded.map((x: any) => x.keyword).join(", ")}</p>}
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={rec.provisional ? "amber" : "green"}>{rec.provisional ? "Provisional" : "Based on measured keyword data"}</Badge>
        <Badge tone={rec.confidence === "high" ? "green" : rec.confidence === "medium" ? "blue" : "amber"}>Confidence: {rec.confidence}</Badge>
        {rec.capped_by_limit && <Badge tone="slate">Capped at the client's limit</Badge>}
      </div>
      <p className="text-sm text-slate-800">{rec.explanation}</p>
      {rec.provisional && <Notice tone="amber"><b>Provisional:</b> {rec.provisional_reasons.join(" ")}</Notice>}
      <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2 lg:grid-cols-3">
        {[["Recommended monthly budget", money(rec.recommended_monthly_budget)], ["Recommended daily budget", money(rec.recommended_daily_budget, 2)],
          ["Budget in this version", typeof currentMonthly === "number" ? money(currentMonthly) : "—"],
          ["Selected keywords", `${rec.coverage.selected} (${rec.coverage.measured_volume} with measured volume, ${rec.coverage.measured_cpc} with CPC)`],
          ["Measured searches / month", compact(rec.monthly_searches) ?? "0"], ["Click opportunity / month", range(rec.click_opportunity, (v) => v.toLocaleString("en-US"))],
          ["Average CPC", rec.average_cpc ? `${money(rec.average_cpc, 2)} · ${rec.average_cpc_basis}` : rec.average_cpc_basis],
          ["Conversion-rate assumption", `${(rec.conversion_rate_assumption.low * 100).toFixed(1)}% – ${(rec.conversion_rate_assumption.high * 100).toFixed(1)}% · ${rec.conversion_rate_assumption.basis}`],
          ["Estimated conversions / week", range(e.weekly_conversions, (v) => String(v))], ["Estimated cost per conversion", range(e.cost_per_conversion, (v) => money(v))],
          ["Target cost per conversion", rec.target_cost_per_conversion ? money(rec.target_cost_per_conversion, 2) : "not set"],
          ["Client budget limit", rec.budget_limit ? money(rec.budget_limit) : "not set"]].map(([k, v]) => (
          <div key={String(k)}><dt className="text-xs text-slate-500">{k}</dt><dd className="text-slate-900">{v}</dd></div>))}
      </dl>
      {rec.notes?.length > 0 && <ul className="list-disc pl-5 text-xs text-slate-600">{rec.notes.map((n: string) => <li key={n}>{n}</li>)}</ul>}
      <details><summary className="cursor-pointer text-sm text-slate-600">Keyword-level volume and CPC ({rec.keywords.length})</summary>
        <div className="mt-2"><DataTable label="Budget keywords" rows={rec.keywords as Row[]} cols={cols} initialSort={{ key: "avg_monthly_searches", dir: "desc" }} /></div>
      </details>
      <p className="text-xs text-slate-500">{rec.disclaimer} Sources: {rec.sources?.length ? rec.sources.join(", ") : "none measured"}{rec.retrieved?.length ? ` · retrieved ${rec.retrieved.join(", ")}` : ""}.</p>
      {canEdit && onSetBudget && (
        <div className="flex flex-wrap items-end gap-2 border-t border-slate-100 pt-3">
          {rec.recommended_monthly_budget && !matches && <Button size="sm" variant="primary" disabled={busy} onClick={() => onSetBudget(rec.recommended_monthly_budget)}>
            Use the recommended {money(rec.recommended_monthly_budget)}/month</Button>}
          {matches && <span className="text-xs text-slate-600">This version uses the recommended budget; approving the version accepts it.</span>}
          <label className="text-xs text-slate-600">Change the monthly budget
            <Input aria-label="New monthly budget" type="number" min={1} value={value} onChange={(ev) => setValue(ev.target.value)} className="mt-1 w-36" /></label>
          <Button size="sm" disabled={busy || !(Number(value) > 0)} onClick={() => onSetBudget(Number(value))}>Set budget (new version)</Button>
        </div>)}
    </div>
  );
}
