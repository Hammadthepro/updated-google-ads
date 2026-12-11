import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { compact, DataTable } from "./report/DataTable";
import { Badge, Button, ErrorBox, money, Notice, Spinner } from "./ui";

const pct = (v: number | null | undefined) => (typeof v === "number" ? `${(v * 100).toFixed(1)}%` : "—");
const SCOPE: Record<string, string> = { target_area: "Targeted area", national: "US-wide (context only)", other_area: "Other area (context only)", not_recorded: "Not recorded" };
const rng = (r: any, f: (v: number) => string) => (r ? `${f(r.low)} / ${f(r.base)} / ${f(r.high)}` : "—");

/** Budget Calculation Breakdown: every keyword's inputs and contribution, each ad group's aggregate, the formulas, low/base/high
 *  scenarios and the comparison with the current budget, recomputed from the task's stored research (read-only). */
export function BudgetBreakdown({ taskId, defaultOpen = false, onAcceptHigher, accepting = false, currency }: {
  taskId: string; defaultOpen?: boolean; currency?: string; onAcceptHigher?: (monthly: number) => void; accepting?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const q = useQuery<any>({ queryKey: ["budget-breakdown", taskId], enabled: open, queryFn: () => api.get(`/tasks/${taskId}/budget-breakdown`) });
  if (!open) return <Button size="sm" onClick={() => setOpen(true)}>Show the budget calculation</Button>;
  if (q.isLoading) return <Spinner label="Recomputing from the stored research…" />;
  if (q.error) return <ErrorBox error={q.error} />;
  const d = q.data;
  const cur: string = currency ?? d.currency ?? "USD";
  const mc = (v: unknown) => (typeof v === "number" ? money(v, cur) : null);
  const b = d.breakdown ?? {};
  const scope: Record<string, string> = Object.fromEntries((d.coverage?.keywords ?? []).map((k: any) => [k.keyword, k.volume_scope]));
  return (
    <section className="space-y-3" aria-label="Budget calculation breakdown">
      <h3 className="text-sm font-semibold text-fg">Budget calculation breakdown</h3>
      {d.forecast_status === "unavailable" && <Notice tone="red"><b>Forecast unavailable — research incomplete.</b> {d.explanation}</Notice>}
      <p className="text-sm text-fg">{d.forecast_headline}: recommended <b>{mc(d.recommended_monthly_budget) ?? "—"}</b>/month ({mc(d.recommended_daily_budget) ?? "—"}/day)
        {d.current_budget ? <> · current {mc(d.current_budget)}/month</> : null} · average planning CPC {mc(d.average_cpc) ?? "—"} ({d.average_cpc_basis}).</p>
      {d.reconciliation && <p className={`text-2xs ${d.reconciliation.same ? "text-muted" : "text-hold-text"}`} aria-label="Reconciliation">
        Calculation {d.calculation_version}. {d.reconciliation.note}</p>}
      {b.within_budget && <WithinBudget w={b.within_budget} target={b.vs_current?.target_leads_per_week} cur={cur} />}
      {b.higher_budget && <div className="rounded-md border border-rule p-3" aria-label="Optional higher-budget scenario">
        <div className="text-xs font-semibold text-fg">Optional higher-budget scenario — {mc(b.higher_budget.monthly_budget)}/month (needs the team's approval)</div>
        <p className="mt-1 text-xs text-fg">{b.higher_budget.why}</p>
        {b.higher_budget.leads_per_week && <p className="mt-1 text-xs text-fg">Estimated leads/week (low / base / high): {rng(b.higher_budget.leads_per_week, (v) => String(v))}
          {b.higher_budget.difference_leads_per_week && <> · difference vs current budget: {rng(b.higher_budget.difference_leads_per_week, (v) => `${v >= 0 ? "+" : ""}${v}`)}</>}</p>}
        {(b.higher_budget.groups ?? []).length > 0 && <p className="mt-1 text-2xs text-muted">Per ad group: {b.higher_budget.groups.map((g: any) => `${g.ad_group} ${mc(g.allocated)} → ${g.clicks} clicks`).join(" · ")}</p>}
        <p className="mt-1 text-2xs text-muted">{b.higher_budget.note}</p>
        {onAcceptHigher && <div className="mt-2"><Button size="sm" disabled={accepting} onClick={() => onAcceptHigher(b.higher_budget.monthly_budget)}>
          {accepting ? "Creating a new version…" : `Use ${mc(b.higher_budget.monthly_budget)}/month (new version, approval again)`}</Button></div>}
      </div>}
      {b.vs_current && <Notice tone="blue"><b>How the forecast is reached:</b> {b.vs_current.explanation}</Notice>}
      {Array.isArray(b.forecast_keywords) && <p className="text-xs text-fg" aria-label="Forecast inputs"><b>Keywords used in the calculation ({b.forecast_keywords.length}):</b> {b.forecast_keywords.join(", ") || "none"}
        {(b.excluded_from_forecast ?? []).length > 0 && <span className="text-muted"> · {b.excluded_from_forecast.length} selected keyword(s) stay in the campaign but are not in the forecast (no measured volume or no returned CPC / bid)</span>}</p>}
      {d.coverage && <p className="text-xs text-fg" aria-label="Measurement coverage"><b>Measurement coverage:</b> {d.coverage.measured_cpc} of {d.coverage.selected} selected
        keywords have a usable CPC or bid; {d.coverage.measured_volume} have search volume measured for the targeted area
        {d.coverage.national_only ? `; ${d.coverage.national_only} only a wider-area (e.g. US-wide) volume` : ""}.</p>}
      {d.national_context && <Notice tone="amber"><b>Wider-area volumes kept separate:</b> {d.national_context.keywords} keyword(s), {compact(d.national_context.monthly_searches)} searches/month measured
        for a wider area than the campaign targets. {d.national_context.note}</Notice>}
      <div>
        <div className="mb-1 text-xs font-semibold text-fg">Formulas</div>
        <ol className="list-decimal space-y-0.5 pl-5 text-xs text-fg" aria-label="Formulas">{(b.formulas ?? []).map((f: string) => <li key={f}>{f}</li>)}</ol>
      </div>
      {b.scenarios && Object.keys(b.scenarios).length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[520px] text-left text-xs" aria-label="Scenarios">
            <thead className="text-muted"><tr><th className="py-1">Scenario</th><th className="text-right">Planning CPC</th><th className="text-right">Conversion rate</th>
              <th className="text-right">Budget for target</th><th className="text-right">Leads/week at recommended</th><th className="text-right">Leads/week at current</th></tr></thead>
            <tbody className="divide-y divide-rule">{(["low", "base", "high"] as const).filter((k) => b.scenarios[k]).map((k) => (
              <tr key={k}><td className="py-1 capitalize">{k}</td><td className="text-right">{mc(b.scenarios[k].planning_cpc)}</td><td className="text-right">{pct(b.scenarios[k].conversion_rate)}</td>
                <td className="text-right">{mc(b.scenarios[k].budget_for_target) ?? "—"}</td><td className="text-right">{b.scenarios[k].leads_per_week_at_recommended ?? "—"}</td>
                <td className="text-right">{b.scenarios[k].leads_per_week_at_current ?? "—"}</td></tr>))}</tbody>
          </table>
          <p className="mt-1 text-2xs text-muted">Conversion rates and the addressable share are assumptions ({b.assumptions?.addressable_share?.basis}); scenarios show the range, not a promise.</p>
        </div>)}
      <div>
        <div className="mb-1 text-xs font-semibold text-fg">By ad group</div>
        <DataTable<any> label="Budget by ad group" search={false} rows={b.ad_groups ?? []} cols={[
          { key: "ad_group", label: "Ad group" },
          { key: "keywords_in_model", label: "Keywords (in model / selected)", render: (g) => `${g.keywords_in_model} / ${g.selected_keywords}` },
          { key: "search_demand", label: "Demand / mo", align: "right", render: (g) => compact(g.search_demand) ?? "0" },
          { key: "planning_cpc_range", label: "Planning CPC", render: (g) => g.planning_cpc_range ? `${mc(g.planning_cpc_range[0])}–${mc(g.planning_cpc_range[1])}` : "—" },
          { key: "expected_clicks_available", label: "Clicks available", align: "right" },
          { key: "allocation_percent", label: "Allocation", render: (g) => <span title={g.allocation_basis}>{g.allocation_percent ?? "—"}%</span> },
          { key: "allocated_budget", label: "Budget", align: "right", render: (g) => mc(g.allocated_budget) ?? "—" },
          { key: "expected_leads", label: "Leads (low/base/high)", render: (g) => rng(g.expected_leads, (v) => String(v)) },
          { key: "expected_cpl", label: "Cost per lead", render: (g) => rng(g.expected_cpl, (v) => mc(v) ?? "—") },
          { key: "confidence", label: "Confidence", render: (g) => <span title={(g.limitations ?? []).join("; ")}><Badge tone={g.confidence === "high" ? "green" : g.confidence === "medium" ? "blue" : "amber"}>{g.confidence}</Badge></span> },
        ]} />
      </div>
      <div>
        <div className="mb-1 text-xs font-semibold text-fg">By keyword</div>
        <DataTable<any> label="Budget by keyword" rows={b.keywords ?? []} pageSize={20} filters={[
          { key: "included", label: "In forecast", options: [{ value: "yes", label: "Included" }, { value: "no", label: "Excluded" }], test: (k: any, v: string) => (v === "yes") === !!k.included },
          { key: "ad_group", label: "Ad group", options: Array.from(new Set((b.keywords ?? []).map((k: any) => k.ad_group))).map((g: any) => ({ value: g, label: g })), test: (k: any, v: string) => k.ad_group === v },
        ]} cols={[
          { key: "keyword", label: "Keyword" }, { key: "ad_group", label: "Ad group" },
          { key: "match_types", label: "Match", value: (k) => (k.match_types ?? []).join(", ") },
          { key: "avg_monthly_searches", label: "Searches/mo", align: "right", render: (k) => compact(k.avg_monthly_searches) ?? <span className="text-muted">not measured</span> },
          { key: "competition", label: "Competition", render: (k) => k.competition ?? "—" },
          { key: "bids", label: "Top-of-page bids", value: (k) => k.high_top_of_page_bid, render: (k) => k.high_top_of_page_bid ? `${mc(k.low_top_of_page_bid) ?? "?"}–${mc(k.high_top_of_page_bid)}` : "—" },
          { key: "historical_avg_cpc", label: "Historical avg CPC (Google)", render: (k) => mc(k.historical_avg_cpc) ?? <span className="text-muted" title={k.historical_note}>none</span> },
          { key: "planning_cpc", label: "Planning CPC (method)", render: (k) => <span>{mc(k.planning_cpc) ?? "—"}
            {k.planning_cpc_derivation && <span className="block max-w-[14rem] text-2xs text-muted">{k.planning_cpc_derivation}</span>}</span> },
          { key: "geo", label: "Measured for", value: (k) => [k.geo, k.language].filter(Boolean).join(" · ") },
          { key: "scope", label: "Volume scope", value: (k) => scope[k.keyword] ?? "", render: (k) => <span>{SCOPE[scope[k.keyword]] ?? "—"}</span> },
          { key: "forecast_clicks", label: "Clicks", align: "right", render: (k) => k.forecast_clicks ?? "—" },
          { key: "spend_contribution", label: "Spend", align: "right", render: (k) => mc(k.spend_contribution) ?? "—" },
          { key: "campaign_eligibility", label: "Campaign", render: (k) => <span className="text-muted">{String(k.campaign_eligibility ?? "—").replace(/_/g, " ")}</span> },
          { key: "included", label: "In forecast", render: (k) => k.included ? <Badge tone="green">yes</Badge> : <Badge>no</Badge> },
          { key: "excluded_reason", label: "Reason", value: (k) => k.included ? "measured volume and CPC" : k.excluded_reason,
            render: (k) => <span className="text-muted">{k.included ? "measured volume and CPC" : k.excluded_reason}</span> },
          { key: "metric_source", label: "Source", value: (k) => `${k.metric_source ?? ""} ${String(k.retrieved_at ?? "").slice(0, 10)}` },
        ]} />
      </div>
      <p className="text-2xs text-muted">{d.recomputed_from}. Keyword Planner top-of-page bids are bid estimates, never shown as an observed average CPC.</p>
    </section>
  );
}

/** The plan within the team's current budget: per ad group, a prioritised allocation and the plain reasons for the gap to the goal. */
function WithinBudget({ w, target, cur }: { w: any; target?: number | null; cur: string }) {
  const mc = (v: unknown) => (typeof v === "number" ? money(v, cur) : null);
  return (
    <div className="rounded-md border border-rule bg-subtle p-3" aria-label="Within your current budget">
      <div className="text-xs font-semibold text-fg">Within your current budget — {mc(w.monthly_budget)}/month (kept unless the team changes it)</div>
      <p className="mt-1 text-xs text-fg">Estimated leads/week (low / base / high): <b>{rng(w.leads_per_week, (v) => String(v))}</b>{target ? ` against a target of ${target}/week` : ""}.</p>
      <ul className="mt-1 list-disc space-y-0.5 pl-5 text-xs text-fg" aria-label="Why">{(w.diagnosis ?? []).map((x: string) => <li key={x}>{x}</li>)}</ul>
      {(w.groups ?? []).length > 0 && <div className="mt-2 overflow-x-auto"><table className="w-full min-w-[520px] text-left text-xs" aria-label="Allocation within the current budget">
        <thead className="text-muted"><tr><th className="py-1">Ad group</th><th className="text-right">Allocated</th><th className="text-right">Spendable</th><th className="text-right">Planning CPC</th>
          <th className="text-right">Clicks</th><th className="text-right">Leads/week (base)</th></tr></thead>
        <tbody className="divide-y divide-rule">{w.groups.map((g: any) => <tr key={g.ad_group}><td className="py-1">{g.ad_group}</td><td className="text-right">{mc(g.allocated)}</td>
          <td className="text-right" title={g.unspendable ? `${mc(g.unspendable)} cannot be spent: its measured demand is smaller` : undefined}>{mc(g.spendable)}</td>
          <td className="text-right">{mc(g.planning_cpc) ?? "—"}</td><td className="text-right">{g.clicks}</td><td className="text-right">{g.leads?.base ?? "—"}</td></tr>)}</tbody></table></div>}
      {(w.prioritised?.groups ?? []).length > 0 && <p className="mt-2 text-xs text-fg"><b>Prioritised option:</b> {w.prioritised.note} {w.prioritised.groups.map((g: any) => `${g.ad_group} ${mc(g.spend)}`).join(" · ")} →
        about {w.prioritised.leads_per_week_base} leads/week (base){w.prioritised.unspent ? `; ${mc(w.prioritised.unspent)} left unspent (no more measured demand)` : ""}.</p>}
    </div>);
}
