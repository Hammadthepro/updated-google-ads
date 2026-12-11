import { Fragment, useState } from "react";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import { useAuth } from "../lib/auth";
import { useAction } from "../lib/hooks";
import { TrendChart } from "./TrendChart";
import { Badge, Button, Card, dt, ErrorBox, Input, Notice, Select, Spinner } from "./ui";

const STATE: Record<string, [string, string]> = {
  ok: ["Synced", "green"], no_metrics: ["Connected, no metrics", "slate"], not_synced: ["Not synced yet", "blue"], sync_failed: ["Sync failed", "red"],
  auth_failed: ["Authentication failed", "red"], access_denied: ["No API access", "red"], not_eligible: ["Not monitored", "slate"],
};
const PAGE_STATE: Record<string, [string, "blue" | "amber" | "red" | "green"]> = {
  no_accounts: ["No Google Ads accounts have been discovered. Connect Google Ads, choose the manager account and refresh the accounts on the Accounts page.", "blue"],
  no_eligible: ["Accounts were discovered, but none is active and accessible for monitoring (all are canceled, suspended, hidden or inaccessible).", "amber"],
  not_synced: ["Accounts were discovered but have not been synced yet. Sync them to load their Google Ads data.", "blue"],
  partial_failure: ["Some accounts could not be synced; the others are shown. Each account says what went wrong.", "amber"],
  no_metrics: ["Accounts are synced, but Google Ads returned no metrics for this period.", "blue"],
};
const money = (v: number | null | undefined, cur: string) => (typeof v === "number" ? `${v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${cur}` : "—");

const pct = (v: number | null | undefined) => (typeof v === "number" ? `${(v * 100).toFixed(1)}%` : "—");
const num = (v: number | null | undefined, d = 0) => (typeof v === "number" ? v.toLocaleString("en-US", { maximumFractionDigits: d }) : "—");
const RANGES = [{ value: "7", label: "Last 7 days" }, { value: "30", label: "Last 30 days" }, { value: "90", label: "Last 90 days" }];

/** A metric with its change vs the previous period of the same length (no arrow when there is nothing to compare). */
function Kpi({ label, value, change, invert = false }: { label: string; value: string; change?: number | null; invert?: boolean }) {
  const up = typeof change === "number" && change > 0;
  const good = typeof change === "number" && change !== 0 ? (invert ? !up : up) : null;
  return (
    <div className="rounded-lg border border-rule bg-sheet px-3 py-2">
      <dt className="text-xs text-muted">{label}</dt>
      <dd className="text-lg font-semibold text-fg">{value}</dd>
      <dd className={`text-2xs ${good === null ? "text-muted" : good ? "text-signed" : "text-brake"}`}>
        {typeof change === "number" ? `${up ? "▲" : change < 0 ? "▼" : "■"} ${Math.abs(change * 100).toFixed(0)}% vs previous period` : "no previous data"}</dd>
    </div>
  );
}

const EMPTY: Record<string, string> = {
  no_campaigns: "This account has no campaigns in Google Ads.", no_active_campaigns: "No campaign is active (all paused or ended): there is no current spend to chart.",
  no_data: "No performance data was synced for this period.",
  sync_failed: "The sync failed before any campaign or metric was stored, so nothing is known about this account's campaigns yet. See the diagnostics below.",
  never_synced: "This account has not been synced yet.",
};

/** What the last sync did, step by step; for a failed step Google's own error code, request ID, the resource and the GAQL query. */
function SyncDiagnostics({ t }: { t: any }) {
  if (!t) return null;
  const f = t.failed_operation;
  return (
    <details className="rounded border border-rule px-3 py-2 text-xs" open={!!f}>
      <summary className="cursor-pointer font-medium text-fg">Sync diagnostics{f ? ` — failed at ${f.operation}` : ""}</summary>
      {f && <dl className="mt-2 grid gap-x-4 gap-y-1 sm:grid-cols-[10rem_1fr]" aria-label="Failed request">
        <dt className="text-muted">Operation</dt><dd>{f.operation}</dd>
        <dt className="text-muted">Google error code</dt><dd>{f.code || (f.google_errors ?? [])[0]?.code || "not returned"}</dd>
        {(f.google_errors ?? []).map((e: any, i: number) => <Fragment key={i}><dt className="text-muted">Google message</dt><dd>{e.message}{e.field_path ? ` [field ${e.field_path}]` : ""}{e.trigger ? ` (trigger ${e.trigger})` : ""}</dd></Fragment>)}
        <dt className="text-muted">Request ID</dt><dd>{f.request_id || "not returned"}</dd>
        <dt className="text-muted">Advertiser / manager</dt><dd>{f.customer_id || "—"} / {f.login_customer_id || "direct"}</dd>
        <dt className="text-muted">Resource</dt><dd>{f.resource || "—"}</dd>
        {f.query && <><dt className="text-muted">Query (GAQL)</dt><dd><code className="break-all">{f.query}</code></dd></>}
      </dl>}
      <ul className="mt-2 space-y-0.5" aria-label="Sync steps">{(t.operations ?? []).map((o: any, i: number) => (
        <li key={i}><Badge tone={o.status === "ok" ? "green" : o.status === "incomplete" ? "amber" : "red"}>{o.status}</Badge> {o.operation}
          {o.rows !== undefined && o.rows !== null ? ` · ${o.rows} row(s)` : ""}{o.stored !== undefined ? ` · ${o.stored} stored` : ""}{o.duplicates_merged ? ` · ${o.duplicates_merged} duplicate(s) merged` : ""}
          {o.status === "failed" && o.error ? ` — ${o.error}` : ""}</li>))}</ul>
    </details>);
}

/** One advertiser: KPIs vs the previous period, daily graphs, campaigns, budget pacing, conversion tracking and alerts. */
function AccountDetail({ customerId, days, onClose }: { customerId: string; days: number; onClose: () => void }) {
  const q = useQuery<any>({ queryKey: ["mcc-account", customerId, days], queryFn: () => api.get(`/monitor/accounts/${customerId}?days=${days}`),
    refetchInterval: 60_000, refetchIntervalInBackground: false });  // live: re-read the stored Google Ads data every minute
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  const d = q.data;
  const k = d.kpis ?? {};
  const ch = d.change ?? {};
  const cur = d.currency;
  const pts = (f: string) => (d.series ?? []).map((p: any) => ({ date: p.date, value: p[f] }));
  return (
    <Card title={`${d.name || d.customer_id} · ${cur} · ${d.time_zone}`} actions={<Button size="sm" variant="ghost" onClick={onClose}>Close</Button>}>
      <div className="space-y-3" aria-label="Account performance">
        {d.sync_error && <Notice tone={d.sync_status === "PARTIAL" ? "amber" : "red"}>{d.sync_status_label}: {d.sync_error}</Notice>}
        {!d.eligible && <Notice tone="amber">Not monitored: {d.not_eligible_reason}</Notice>}
        {(d.alerts ?? []).length > 0 && <ul className="space-y-1 text-sm" aria-label="Alerts">{d.alerts.map((a: any, i: number) => (
          <li key={i} className="flex gap-2"><Badge tone={a.level}>{a.level === "red" ? "Problem" : a.level === "amber" ? "Attention" : "Note"}</Badge><span className="text-fg">{a.text}</span></li>))}</ul>}
        {d.stale && <Notice tone="amber">The latest sync failed. The figures below are the last successfully stored data{d.data_as_of ? ` (as of ${dt(d.data_as_of)})` : ""}, not current.</Notice>}
        {d.empty_state && <Notice tone={d.empty_state === "sync_failed" ? "red" : "blue"}>{EMPTY[d.empty_state]}</Notice>}
        <SyncDiagnostics t={d.sync_trace} />
        <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4" aria-label="KPI summary">
          <Kpi label={`Spend (${cur})`} value={money(k.cost, cur)} change={ch.cost} invert />
          <Kpi label="Clicks" value={num(k.clicks)} change={ch.clicks} />
          <Kpi label="Conversions" value={num(k.conversions, 1)} change={ch.conversions} />
          <Kpi label="Cost / conversion" value={k.cpa ? money(k.cpa, cur) : "—"} change={ch.cpa} invert />
          <Kpi label="Impressions" value={num(k.impressions)} change={ch.impressions} />
          <Kpi label="CTR" value={pct(k.ctr)} change={ch.ctr} />
          <Kpi label="Avg CPC" value={k.avg_cpc ? money(k.avg_cpc, cur) : "—"} change={ch.avg_cpc} invert />
          <Kpi label="Conversion value" value={k.conversion_value != null ? money(k.conversion_value, cur) : "not reported"} change={ch.conversion_value} />
        </dl>
        <div className="grid gap-3 md:grid-cols-2">
          <TrendChart title={`Spend per day (${cur})`} points={pts("cost")} format={(v) => money(v, cur)} />
          <TrendChart title="Conversions per day" points={pts("conversions")} format={(v) => num(v, 1)} />
          <TrendChart title="Clicks per day" points={pts("clicks")} format={(v) => num(v)} />
          <div className="rounded-lg border border-rule bg-sheet p-3 text-sm" aria-label="Budget pacing">
            <div className="text-xs font-medium text-fg">Budget pacing (this month)</div>
            {d.pacing?.expected_to_date ? <>
              <div className="mt-2 h-2 w-full rounded bg-subtle"><div className="h-2 rounded bg-brand-600" style={{ width: `${Math.min(100, (d.pacing.pace ?? 0) * 100)}%` }} /></div>
              <p className="mt-1 text-xs text-muted">{money(d.pacing.month_to_date_spend, cur)} spent of {money(d.pacing.expected_to_date, cur)} expected after {d.pacing.days_elapsed} day(s) ({pct(d.pacing.pace)}). Daily budgets: {money(d.pacing.daily_budget_total, cur)}.</p>
            </> : <p className="mt-2 text-xs text-muted">No enabled campaign budget to pace against.</p>}
            <div className="mt-3 text-xs font-medium text-fg">Conversion tracking</div>
            <p className="text-xs text-muted">{({ configured: "Configured", no_primary: "No primary conversion action", none: "No conversion action enabled", not_read: "Not read yet" } as any)[d.tracking?.status] ?? d.tracking?.status}
              {" · "}{d.tracking?.enabled ?? 0} enabled action(s){d.tracking?.auto_tagging === false ? " · auto-tagging off" : ""}</p>
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] text-left text-sm" aria-label="Campaigns of the account">
            <thead className="text-xs text-muted"><tr><th className="py-1">Campaign</th><th>Status</th><th>Type</th><th className="text-right">Budget/day</th><th className="text-right">Spend</th>
              <th className="text-right">Clicks</th><th className="text-right">CTR</th><th className="text-right">Avg CPC</th><th className="text-right">Conv.</th><th className="text-right">CPA</th></tr></thead>
            <tbody className="divide-y divide-rule">{d.campaigns.map((c: any) => (
              <tr key={c.id}><td className="py-1.5">{c.name}</td><td><Badge tone={c.status === "ENABLED" ? "green" : "slate"}>{c.status === "ENABLED" ? "Active" : c.status === "PAUSED" ? "Paused" : c.status}</Badge></td>
                <td className="text-xs">{c.type}</td><td className="text-right">{money(c.daily_budget, cur)}</td><td className="text-right">{c.has_data ? money(c.cost, cur) : "no data"}</td>
                <td className="text-right">{c.has_data ? num(c.clicks) : "—"}</td><td className="text-right">{pct(c.ctr)}</td><td className="text-right">{c.avg_cpc ? money(c.avg_cpc, cur) : "—"}</td>
                <td className="text-right">{c.has_data ? num(c.conversions, 1) : "—"}</td><td className="text-right">{c.cpa ? money(c.cpa, cur) : "—"}</td></tr>))}
              {d.campaigns.length === 0 && <tr><td colSpan={10} className="py-3 text-muted">No campaigns were read from this account.</td></tr>}</tbody>
          </table>
        </div>
        <p className="text-xs text-muted">{d.period.start} – {d.period.end} ({d.time_zone}; compared with {d.period.previous.start} – {d.period.previous.end}) · last synced {d.last_synced_at ? dt(d.last_synced_at) : "never"}</p>
      </div>
    </Card>
  );
}

/** Agency-wide: KPIs per currency vs the previous period, daily spend and conversions, campaign status, accounts needing attention. */
function AgencySummary({ d }: { d: any }) {
  const curs: string[] = (d.kpis_by_currency ?? []).map((k: any) => k.currency);
  const [cur, setCur] = useState("");
  const c = cur && curs.includes(cur) ? cur : curs[0];
  const k = (d.kpis_by_currency ?? []).find((x: any) => x.currency === c);
  const series = (d.series_by_currency ?? {})[c] ?? [];
  const pts = (f: string) => series.map((p: any) => ({ date: p.date, value: p[f] }));
  if (!k) return null;
  return (
    <section className="space-y-3" aria-label="Agency performance">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-fg">Agency performance · {c} ({k.accounts} account{k.accounts === 1 ? "" : "s"})</h3>
        {curs.length > 1 && <div className="w-40"><Select aria-label="Currency" value={c} onChange={(e) => setCur(e.target.value)} options={curs.map((x) => ({ value: x, label: x }))} /></div>}
      </div>
      <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
        <Kpi label={`Spend (${c})`} value={money(k.cost, c)} change={k.change?.cost} invert />
        <Kpi label="Clicks" value={num(k.clicks)} change={k.change?.clicks} />
        <Kpi label="Conversions" value={num(k.conversions, 1)} change={k.change?.conversions} />
        <Kpi label="Conversion value" value={k.conversion_value != null ? money(k.conversion_value, c) : "not reported"} change={k.change?.conversion_value} />
        <Kpi label="CPA" value={k.cpa ? money(k.cpa, c) : "—"} change={k.change?.cpa} invert />
        <Kpi label="Campaigns" value={`${d.campaigns?.active ?? 0} active · ${d.campaigns?.paused ?? 0} paused`} />
      </dl>
      <div className="grid gap-3 md:grid-cols-2">
        <TrendChart title={`Spend per day (${c})`} points={pts("cost")} format={(v) => money(v, c)} />
        <TrendChart title={`Conversions per day (${c} accounts)`} points={pts("conversions")} format={(v) => num(v, 1)} />
      </div>
      {(d.attention ?? []).length > 0 && (
        <div className="rounded-lg border border-hold bg-hold-soft p-3" aria-label="Accounts requiring attention">
          <div className="text-xs font-semibold text-fg">Accounts requiring attention ({d.attention.length})</div>
          <ul className="mt-1 space-y-0.5 text-xs text-fg">{d.attention.slice(0, 10).map((a: any) => <li key={a.customer_id}><b>{a.name}</b> — {a.reason}</li>)}</ul>
        </div>)}
    </section>
  );
}

/** Every advertiser account of the connected manager, monitored without any internal client link. */
export function MccMonitor() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [state, setState] = useState("");
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState("");
  const [days, setDays] = useState(30);
  const per = 25;
  const ov = useQuery<any>({ queryKey: ["mcc-overview", q, state, page, days], refetchInterval: 60_000, refetchIntervalInBackground: false,  // live: re-read the stored Google Ads data every minute
    queryFn: () => api.get(`/monitor/accounts?per_page=${per}&page=${page}&q=${encodeURIComponent(q)}&state=${state}&days=${days}`),
    placeholderData: keepPreviousData });  // searching keeps the list (and the search box) on screen while the next page loads
  const sync = useAction(() => api.post("/monitor/accounts/sync", {}), []);
  if (ov.isLoading) return <Spinner label="Loading the Google Ads accounts…" />;
  if (ov.error) return <ErrorBox error={ov.error} />;
  const d = ov.data;
  const c = d.counts;
  const banner = PAGE_STATE[d.state];
  const pages = Math.max(1, Math.ceil(d.total / per));
  return (
    <div className="space-y-4" aria-label="MCC overview">
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-muted">
        <span>{d.manager?.customer_id ? <>Manager <b>{d.manager.name || d.manager.customer_id}</b> ({d.manager.customer_id})</> : "No manager account selected"} · last refresh {d.last_refresh ? dt(d.last_refresh) : "never"}</span>
        <div className="w-40"><Select aria-label="Date range" value={String(days)} onChange={(e) => { setDays(Number(e.target.value)); setPage(1); }} options={RANGES} /></div>
        {can("monitor.run") && <Button size="sm" disabled={sync.isPending} onClick={() => sync.mutate({}, { onSuccess: () => setTimeout(() => qc.invalidateQueries({ queryKey: ["mcc-overview"] }), 1500) })}>{sync.isPending ? "Starting…" : "Sync all accounts"}</Button>}
      </div>
      <ErrorBox error={sync.error} />
      {sync.data && <Notice tone="blue">Sync started for {sync.data.accounts} account(s). Results appear as each account finishes.</Notice>}
      {banner && <Notice tone={banner[1]}>{banner[0]}</Notice>}
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        {[["Discovered", c.discovered], ["Eligible", c.eligible], ["Synced", c.synced], ["Failed syncs", c.failed], ["Not synced yet", c.never_synced], ["Linked to a client", c.linked]].map(([k, v]) => (
          <div key={String(k)} className="rounded-lg border border-rule bg-sheet px-3 py-2"><dt className="text-xs text-muted">{k}</dt><dd className="text-lg font-semibold text-fg">{v}</dd></div>))}
      </dl>
      <AgencySummary d={d} />
      {d.totals_by_currency.length > 0 && (
        <div className="space-y-1 text-sm" aria-label="Totals by currency">
          {d.totals_by_currency.map((t: any) => <p key={t.currency}><b>{t.currency}</b> ({t.accounts} accounts, {d.period.days} days): spend {money(t.cost, t.currency)} · {t.clicks.toLocaleString()} clicks · {t.impressions.toLocaleString()} impressions · {t.conversions} conversions</p>)}
          {d.mixed_currencies && <p className="text-xs text-hold-text">Accounts use different currencies, so spend is shown per currency and never added together.</p>}
          <p className="text-xs text-muted">{d.attribution_note}</p>
        </div>)}
      <div className="flex flex-wrap gap-2">
        <Input aria-label="Search accounts" placeholder="Search name, customer ID or client" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} className="w-full sm:w-72" />
        <div className="w-full sm:w-56"><Select aria-label="Filter accounts" value={state} onChange={(e) => { setState(e.target.value); setPage(1); }} options={[{ value: "", label: "All accounts" },
          { value: "ok", label: "Synced with metrics" }, { value: "no_metrics", label: "No metrics" }, { value: "not_synced", label: "Not synced yet" }, { value: "sync_failed", label: "Sync failed" },
          { value: "access_denied", label: "No API access" }, { value: "auth_failed", label: "Authentication failed" }, { value: "not_eligible", label: "Not monitored" }, { value: "unlinked", label: "Not linked to a client" }]} /></div>
      </div>
      <Card flush>
        <ul className="divide-y divide-rule" aria-label="Advertiser accounts">
          {d.accounts.map((r: any) => {
            const [label, tone] = STATE[r.state] ?? STATE.not_synced;
            return (
              <li key={r.customer_id}>
                <button type="button" onClick={() => setOpen(open === r.customer_id ? "" : r.customer_id)} aria-expanded={open === r.customer_id}
                  className="grid w-full grid-cols-1 gap-1 px-4 py-3 text-left text-sm hover:bg-subtle sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_minmax(0,1.4fr)_auto] sm:items-center sm:gap-3">
                  <span className="min-w-0"><span className="block truncate font-medium text-fg">{r.name}</span>
                    <span className="block text-xs text-muted">{r.customer_id.replace(/(\d{3})(\d{3})(\d{4})/, "$1-$2-$3")} · {r.currency} · {r.time_zone}{r.level > 1 ? " · under a sub-manager" : ""}</span></span>
                  <span className="text-xs text-muted">{r.client_name ? <>Client: {r.client_name}</> : <span className="text-muted">No client linked</span>}</span>
                  <span className="text-xs text-muted">{r.metrics ? `${money(r.metrics.cost, r.currency)} · ${r.metrics.clicks} clicks · ${r.metrics.conversions} conv.` : "—"}</span>
                  <span className="flex flex-col items-start gap-0.5 sm:items-end"><Badge tone={tone}>{label}</Badge>
                    <span className="text-2xs text-muted">{r.last_synced_at ? `synced ${dt(r.last_synced_at)}` : r.not_eligible_reason || r.sync_error || ""}</span></span>
                </button>
                {open === r.customer_id && <div className="px-4 pb-4"><AccountDetail customerId={r.customer_id} days={days} onClose={() => setOpen("")} /></div>}
              </li>);
          })}
          {d.accounts.length === 0 && <li className="px-4 py-6 text-sm text-muted">{d.total === 0 && (q || state) ? "No account matches the search or filter." : "No accounts to show."}</li>}
        </ul>
      </Card>
      {pages > 1 && <div className="flex items-center gap-2 text-sm"><Button size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button><span>Page {page} of {pages}</span><Button size="sm" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</Button></div>}
    </div>
  );
}
