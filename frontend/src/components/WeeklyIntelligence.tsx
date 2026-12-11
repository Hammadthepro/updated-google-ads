import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { useAuth } from "../lib/auth";
import { useAction } from "../lib/hooks";
import { compact, DataTable } from "./report/DataTable";
import type { Col } from "./report/DataTable";
import { Badge, Button, ConfirmDialog, ErrorBox, Evidence, Field, Input, money, Notice, Select, Textarea } from "./ui";

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const pct = (v: number | null | undefined, d = 1) => (typeof v === "number" ? `${(v * 100).toFixed(d)}%` : "—");
const PACING: Record<string, [string, string]> = { on_track: ["On track", "green"], over: ["Pacing over the cap", "red"], under: ["Pacing under the cap", "amber"], no_cap: ["No monthly cap set", "slate"] };
const GOAL: Record<string, [string, string]> = { achieved: ["Goal achieved", "green"], under_goal: ["Below goal", "red"], no_goal: ["No weekly goal", "slate"] };

/** The client's reporting preferences: report day and timezone, weekly goal, monthly cap, target cost per conversion, email. */
export function ReportingPreferences({ clientId, currency = "USD" }: { clientId: string; currency?: string }) {
  const { can } = useAuth();
  const qc = useQueryClient();
  const q = useQuery<any>({ queryKey: ["reporting-prefs", clientId], enabled: !!clientId, queryFn: () => api.get(`/clients/${clientId}/reporting-preferences`) });
  const [f, setF] = useState<any>({});
  useEffect(() => { if (q.data) setF({ report_weekday: q.data.report_weekday, report_timezone: q.data.timezone_source === "client setting" ? q.data.report_timezone : "",
    weekly_conversion_goal: q.data.weekly_conversion_goal || "", monthly_budget_cap: q.data.monthly_budget_cap || "", target_cost_per_conversion: q.data.target_cost_per_conversion ?? "",
    email_weekly_report: q.data.email_weekly_report }); }, [q.data]);
  const save = useAction((body: any) => api.put(`/clients/${clientId}/reporting-preferences`, body), []);
  const errs: Record<string, string> = (save.error as any)?.details?.fields ?? {};
  if (!q.data) return null;
  const p = q.data;
  return (
    <details className="rounded-lg border border-rule bg-sheet">
      <summary className="cursor-pointer px-5 py-3 text-[13px] font-semibold text-fg">Reporting preferences
        <span className="ml-2 font-normal text-muted">{p.report_weekday_label}s · {p.report_timezone} · goal {p.weekly_conversion_goal || "not set"}/week · cap {p.monthly_budget_cap ? money(p.monthly_budget_cap, currency) : "not set"}</span></summary>
      <div className="space-y-4 border-t border-rule px-5 py-4">
        <p className="text-xs text-muted">The report covers the last completed week ({p.current_week.start} – {p.current_week.end}) and is created once on {p.report_weekday_label} in {p.report_timezone} ({p.timezone_source}).</p>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <Field label="Reporting day"><Select aria-label="Reporting day" value={String(f.report_weekday ?? 0)} onChange={(e) => setF({ ...f, report_weekday: Number(e.target.value) })} options={DAYS.map((d, i) => ({ value: String(i), label: d }))} /></Field>
          <Field label="Timezone" hint={errs.report_timezone ?? "Blank = the Google Ads account's timezone"}><Input aria-label="Timezone" value={f.report_timezone ?? ""} placeholder={p.report_timezone} onChange={(e) => setF({ ...f, report_timezone: e.target.value })} /></Field>
          <Field label="Weekly conversion goal" hint={errs.weekly_conversion_goal}><Input aria-label="Weekly conversion goal" type="number" min={0} value={f.weekly_conversion_goal ?? ""} onChange={(e) => setF({ ...f, weekly_conversion_goal: e.target.value })} /></Field>
          <Field label={`Monthly budget cap (${currency})`} hint={errs.monthly_budget_cap}><Input aria-label="Monthly budget cap" type="number" min={0} value={f.monthly_budget_cap ?? ""} onChange={(e) => setF({ ...f, monthly_budget_cap: e.target.value })} /></Field>
          <Field label={`Target cost per conversion (${currency})`} hint={errs.target_cost_per_conversion ?? (p.derived_target_cost_per_conversion ? `Blank = cap ÷ goal ≈ ${money(p.derived_target_cost_per_conversion, currency)}` : undefined)}>
            <Input aria-label="Target cost per conversion" type="number" min={0} value={f.target_cost_per_conversion ?? ""} onChange={(e) => setF({ ...f, target_cost_per_conversion: e.target.value })} /></Field>
          <Field label="Email the report" hint={p.email_note}><label className="flex items-center gap-2 py-2 text-sm"><input type="checkbox" aria-label="Email the report" checked={!!f.email_weekly_report} onChange={(e) => setF({ ...f, email_weekly_report: e.target.checked })} />Email to the client owners</label></Field>
        </div>
        <ErrorBox error={save.error} />
        {can("clients.edit") && <Button variant="primary" size="sm" disabled={save.isPending} onClick={() => save.mutate(f, { onSuccess: () => qc.invalidateQueries({ queryKey: ["reporting-prefs", clientId] }) })}>Save preferences</Button>}
      </div>
    </details>
  );
}

function Section({ n, title, children, open = false }: { n: number; title: string; children: React.ReactNode; open?: boolean }) {
  return (
    <details open={open} className="rounded-lg border border-rule bg-sheet">
      <summary className="cursor-pointer px-5 py-3 text-[13px] font-semibold text-fg">{n}. {title}</summary>
      <div className="border-t border-rule px-5 py-4 text-sm">{children}</div>
    </details>
  );
}

type Kw = { keyword: string; ad_group: string | null; match_type: string | null; clicks: number; cost: number; conversions: number; cost_per_conversion: number | null; ctr: number | null; reason?: string };
const mcOf = (cur: string) => (v: unknown) => (typeof v === "number" ? money(v, cur) : null);
const kwCols = (cur: string, extra: Col<Kw>[] = []): Col<Kw>[] => [
  { key: "keyword", label: "Keyword" }, { key: "ad_group", label: "Ad group", render: (r) => r.ad_group ?? "—" }, { key: "match_type", label: "Match", render: (r) => r.match_type ?? "—" },
  { key: "clicks", label: "Clicks", align: "right" }, { key: "cost", label: "Cost", align: "right", render: (r) => mcOf(cur)(r.cost) },
  { key: "conversions", label: "Conv.", align: "right" }, { key: "cost_per_conversion", label: "Cost / conv.", align: "right", render: (r) => mcOf(cur)(r.cost_per_conversion) ?? "—" }, ...extra];

/** One proposed optimisation with its explanation and the approve / reject / defer decision (approving never executes anything). */
function Proposal({ r, onDone }: { r: any; onDone: () => void }) {
  const { can } = useAuth();
  const [dialog, setDialog] = useState<"" | "reject" | "defer">("");
  const [reason, setReason] = useState("");
  const [days, setDays] = useState("14");
  const decide = useAction((body: any) => api.post<any>(`/recommendations/${r.id}/decision`, body), []);
  const ev = r.evidence ?? {};
  const open = ["OPEN", "HELD", "SHADOW"].includes(r.status);
  return (
    <li className="space-y-1.5 px-4 py-3" aria-label={`Proposal: ${r.title}`}>
      <div className="flex flex-wrap items-center gap-2"><span className="font-medium text-fg">{r.title}</span><Badge tone={r.status === "PROPOSED" ? "blue" : open ? "amber" : "slate"}>{r.status}</Badge>
        {r.hold_reason && <span className="text-xs text-muted">On hold: {r.hold_reason}</span>}</div>
      <dl className="grid gap-x-6 gap-y-1 text-xs text-muted sm:grid-cols-2">
        {ev.current_performance && <div><dt className="inline text-muted">Current performance: </dt><dd className="inline">{Object.entries(ev.current_performance).map(([k, v]) => `${k.replace(/_/g, " ")} ${v ?? "—"}`).join(" · ")}</dd></div>}
        {ev.evidence && <div><dt className="inline text-muted">Evidence: </dt><dd className="inline">{[].concat(ev.evidence).join("; ")}</dd></div>}
        {ev.proposed_change && <div><dt className="inline text-muted">Proposed change: </dt><dd className="inline">{ev.proposed_change}</dd></div>}
        {ev.expected_impact && <div><dt className="inline text-muted">Expected impact: </dt><dd className="inline">{ev.expected_impact} {ev.uncertainty ? `(${ev.uncertainty})` : ""}</dd></div>}
        {ev.risks && <div><dt className="inline text-muted">Risks: </dt><dd className="inline">{ev.risks}</dd></div>}
        {ev.requires_authorization && <div><dt className="inline text-muted">Authorization: </dt><dd className="inline">{ev.requires_authorization}</dd></div>}
      </dl>
      {r.approval_id && <Link className="text-xs text-brand-700" to={`/approvals/${r.approval_id}`}>Open the approval →</Link>}
      <ErrorBox error={decide.error} />
      {decide.data?.note && <p className="text-xs text-muted">{decide.data.note}</p>}
      {open && can("approvals.submit") && (
        <div className="flex flex-wrap gap-2 pt-1">
          <Button size="sm" variant="primary" disabled={decide.isPending} onClick={() => decide.mutate({ decision: "approve" }, { onSuccess: onDone })}>Approve</Button>
          <Button size="sm" disabled={decide.isPending} onClick={() => { setReason(""); setDialog("reject"); }}>Reject…</Button>
          <Button size="sm" disabled={decide.isPending} onClick={() => { setReason(""); setDialog("defer"); }}>Defer…</Button>
        </div>)}
      <ConfirmDialog open={!!dialog} title={dialog === "reject" ? "Reject this proposal?" : "Defer this proposal?"} confirmLabel={dialog === "reject" ? "Reject" : "Defer"}
        body={<>It is not proposed again {dialog === "reject" ? "for 30 days" : "before the date"}; the decision is kept in the history.</>}
        onCancel={() => setDialog("")} onConfirm={() => { decide.mutate({ decision: dialog, reason, defer_days: dialog === "defer" ? Number(days) : undefined }, { onSuccess: onDone }); setDialog(""); }}>
        <Textarea aria-label={dialog === "reject" ? "Reason for rejecting" : "Note for deferring"} rows={3} value={reason} onChange={(e) => setReason(e.target.value)} placeholder={dialog === "reject" ? "Why (required)" : "Why (optional)"} />
        {dialog === "defer" && <label className="mt-2 block text-xs text-muted">Days<Input aria-label="Defer for days" type="number" min={1} max={180} value={days} onChange={(e) => setDays(e.target.value)} /></label>}
      </ConfirmDialog>
    </li>
  );
}

/** The ten sections of a weekly report, each collapsible, with searchable tables. */
export function WeeklyIntelligence({ w, onChanged, currency = "USD" }: { w: any; onChanged?: () => void; currency?: string }) {
  const cur = currency;
  const mc = mcOf(cur);
  if (!w) return null;
  if (w.error) return <Notice tone="red">The weekly analysis could not be built: {w.error}</Notice>;
  const g = w.goal, sp = w.spend_and_pacing, cp = w.conversion_performance, h = w.approval_status_and_history ?? {};
  const [gl, gt] = GOAL[g.status] ?? GOAL.no_goal;
  const [pl, pt] = PACING[sp.status] ?? PACING.no_cap;
  const confirmed = w.problems.filter((p: any) => p.type === "confirmed"), hyp = w.problems.filter((p: any) => p.type === "hypothesis");
  return (
    <div className="space-y-3" aria-label="Weekly campaign intelligence">
      {!w.data_quality.complete && <Notice tone="amber"><b>Incomplete data:</b> {w.data_quality.issues.join(" ")}</Notice>}
      <Section n={1} title="Weekly executive summary" open>
        <div className="mb-2 flex flex-wrap gap-2"><Badge tone={gt}>{gl}</Badge><Badge tone={pt}>{pl}</Badge></div>
        <ul className="space-y-1">{w.executive_summary.lines.map((l: string) => <li key={l}>{l}</li>)}</ul>
        <p className="mt-2 text-xs text-muted">Google Ads data retrieved {w.data_quality.retrieved_at ?? "—"} · {w.data_quality.days_covered}/7 days · {w.campaign_status.ENABLED} active, {w.campaign_status.PAUSED} paused campaign(s)</p>
      </Section>
      <Section n={2} title="Goal vs actual conversions" open>
        <dl className="grid gap-3 sm:grid-cols-4">
          {[["Weekly goal", g.weekly_goal ?? "not set"], ["Actual", g.actual_conversions], ["Achievement", g.achievement_rate != null ? pct(g.achievement_rate, 0) : "—"],
            ["Previous 4 weeks", (g.previous_weeks ?? []).join(" → ")]].map(([k, v]) => <div key={String(k)}><dt className="text-xs text-muted">{k}</dt><dd className="text-base font-medium text-fg">{v}</dd></div>)}
        </dl>
      </Section>
      <Section n={3} title="Spend and budget pacing">
        <dl className="grid gap-3 sm:grid-cols-3">
          {[["Spend this week", mc(sp.week_spend)], [`Month to date (${sp.month})`, mc(sp.month_to_date_spend)], ["Monthly cap", sp.monthly_budget_cap ? mc(sp.monthly_budget_cap) : "not set"],
            ["Expected by now", sp.expected_to_date != null ? mc(sp.expected_to_date) : "—"], ["Projected month", mc(sp.projected_month_spend) ?? "—"], ["Pacing", sp.pacing_ratio != null ? pct(sp.pacing_ratio, 0) : "—"]]
            .map(([k, v]) => <div key={String(k)}><dt className="text-xs text-muted">{k}</dt><dd className="text-fg">{v}</dd></div>)}
        </dl>
      </Section>
      <Section n={4} title={`Top performing keywords (${w.top_keywords.length})`}><DataTable label="Top keywords" rows={w.top_keywords as Kw[]} cols={kwCols(cur)} empty="No keyword converted this week." /></Section>
      <Section n={5} title={`Underperforming keywords (${w.underperforming_keywords.length})`}><DataTable label="Underperforming keywords" rows={w.underperforming_keywords as Kw[]} cols={kwCols(cur, [{ key: "reason", label: "Why" }])} empty="None above the spend threshold." /></Section>
      <Section n={6} title={`Ad-group performance (${w.ad_groups.length})`}>
        <DataTable label="Ad groups" rows={w.ad_groups} cols={[{ key: "ad_group", label: "Ad group" }, { key: "status", label: "Status", render: (r: any) => r.status ?? "—" }, { key: "clicks", label: "Clicks", align: "right" },
          { key: "cost", label: "Cost", align: "right", render: (r: any) => mc(r.cost) }, { key: "conversions", label: "Conv.", align: "right" }, { key: "cvr", label: "Conv. rate", align: "right", render: (r: any) => pct(r.cvr) },
          { key: "cost_per_conversion", label: "Cost / conv.", align: "right", render: (r: any) => mc(r.cost_per_conversion) ?? "—" }]} />
      </Section>
      <Section n={7} title="Conversion performance">
        <dl className="grid gap-3 sm:grid-cols-3">
          {[["Conversions", cp.conversions], ["Cost per conversion", mc(cp.cost_per_conversion) ?? "—"], ["Target", cp.target_cost_per_conversion ? `${mc(cp.target_cost_per_conversion)} (${cp.target_source})` : "not set"],
            ["Conversion rate", pct(cp.conversion_rate)], ["Previous 4 weeks", pct(cp.baseline_conversion_rate)], ["Tracking", cp.tracking_issues.length ? `${cp.tracking_issues.length} open issue(s)` : cp.tracking_audited ? "no open issues" : "not audited"]]
            .map(([k, v]) => <div key={String(k)}><dt className="text-xs text-muted">{k}</dt><dd className="text-fg">{v}</dd></div>)}
        </dl>
        <p className="mt-2 text-xs text-muted">{cp.note}</p>
        {w.impression_share?.lost_to_budget != null && <p className="mt-1 text-xs text-muted">Impression share {pct(w.impression_share.search_impression_share, 0)} · lost to budget {pct(w.impression_share.lost_to_budget, 0)} · lost to rank {pct(w.impression_share.lost_to_rank, 0)}</p>}
      </Section>
      <Section n={8} title={`Diagnosed problems (${confirmed.length} confirmed, ${hyp.length} hypotheses)`} open={confirmed.length > 0}>
        {w.problems.length === 0 ? <p className="text-muted">No problems found in this week's data.</p> : (
          <ul className="space-y-2">{w.problems.map((p: any) => (
            <li key={p.key}><Badge tone={p.type === "confirmed" ? "red" : "violet"}>{p.type === "confirmed" ? "Confirmed" : "Hypothesis"}</Badge> <span className="text-fg">{p.finding}</span>
              <Evidence className="mt-0.5">{p.evidence.join("; ")}</Evidence></li>))}</ul>)}
      </Section>
      <Section n={9} title={`Recommended optimizations (${(h.proposed ?? []).length})`} open={(h.proposed ?? []).length > 0}>
        <p className="mb-2 text-xs text-muted">Approving creates an approval request. Nothing changes in Google Ads until it is approved and executed with writes enabled, under the usual validation, audit log and read-back.</p>
        {(h.proposed ?? []).length === 0 ? <p className="text-muted">No open proposals.</p> : <ul className="divide-y divide-rule rounded-md border border-rule">{h.proposed.map((r: any) => <Proposal key={r.id} r={r} onDone={() => onChanged?.()} />)}</ul>}
      </Section>
      <Section n={10} title="Approval status and action history">
        <DataTable label="Decisions" rows={h.decided ?? []} cols={[{ key: "title", label: "Proposal" }, { key: "status", label: "Decision" }, { key: "reason", label: "Reason", render: (r: any) => r.reason || "—" },
          { key: "at", label: "When", render: (r: any) => (r.at ?? "").slice(0, 10) }, { key: "defer_until", label: "Deferred until", render: (r: any) => r.defer_until ?? "—" }]} empty="No decisions recorded." search={false} />
        <div className="mt-3"><DataTable label="Approvals" rows={h.approvals ?? []} cols={[{ key: "title", label: "Approval", render: (r: any) => <Link className="text-brand-700" to={`/approvals/${r.id}`}>{r.title}</Link> }, { key: "status", label: "Status" },
          { key: "created_at", label: "Created", render: (r: any) => r.created_at.slice(0, 10) }]} empty="No approvals in this period." search={false} /></div>
        <p className="mt-2 text-xs text-muted">{(h.changes_in_period ?? []).length} change(s) recorded in Google Ads during the week. {compact((h.changes_in_period ?? []).filter((c: any) => c.made_outside_app).length) ?? 0} made outside the app.</p>
      </Section>
    </div>
  );
}
