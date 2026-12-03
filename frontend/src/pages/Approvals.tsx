import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../api/client";
import { useAuth } from "../lib/auth";
import { useAction } from "../lib/hooks";
import { Badge, Button, Card, ConfirmDialog, cx, dt, ErrorBox, JsonBlock, KV, Notice, PageHeader, Spinner, Stamp, StatusBadge, Table, Textarea } from "../components/ui";
import { ApprovalCard } from "../components/ApprovalCard";
import { ChallengerView, DraftView, HumanComparison } from "./Planner";
import { PlanReview } from "../components/PlanReview";
import { BudgetRecommendation } from "../components/BudgetRecommendation";
import { BudgetBreakdown } from "../components/BudgetBreakdown";
import { OptimizationSummary } from "../components/campaignBuild/OptimizationSummary";
import { ErrorBoundary } from "../components/ErrorBoundary";

const STATUSES = ["", "PENDING_APPROVAL", "APPROVED", "EXECUTED", "REJECTED", "CHANGES_REQUESTED", "VALIDATION_FAILED", "INVALIDATED", "EXPIRED", "EXECUTION_FAILED", "EXECUTION_BLOCKED"];

export function Approvals() {
  const nav = useNavigate();
  const [status, setStatus] = useState("PENDING_APPROVAL");
  const q = useQuery({ queryKey: ["approvals", status], queryFn: () => api.get(`/approvals${status ? `?status=${status}` : ""}`) });
  return (
    <div className="space-y-6">
      <PageHeader title="Approvals" subtitle="Every proposed change. An approval covers only the exact version reviewed; editing creates a new version."
        />
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter by status">
        {STATUSES.map((s) => (
          <button key={s} type="button" aria-pressed={status === s} onClick={() => setStatus(s)}
            className={cx("min-h-8 rounded-ctrl border px-3 text-[13px] transition-colors", status === s ? "border-ink bg-ink text-ink-fg" : "border-rule bg-sheet text-fg hover:bg-subtle")}>
            {s ? s.charAt(0) + s.slice(1).replace(/_/g, " ").toLowerCase() : "All statuses"}</button>))}
      </div>
      <Card>
        {q.isLoading ? <Spinner /> : (
          <Table rows={q.data ?? []} onRowClick={(a) => nav(`/approvals/${a.id}`)} empty="No approvals in this state." columns={[
            { key: "title", label: "Proposed change", render: (a) => <span className="font-display font-semibold text-fg">{a.title}</span> },
            { key: "approval_type", label: "Type", render: (a) => <Stamp kind="draft">{a.approval_type}</Stamp> },
            { key: "status", label: "Status", render: (a) => <StatusBadge value={a.status} /> },
            { key: "payload_version", label: "Ver.", className: "font-mono" },
            { key: "requested_by_email", label: "Requested by" },
            { key: "created_at", label: "Created", render: (a) => dt(a.created_at) },
            { key: "integration_mode", label: "Mode", render: (a) => <Stamp kind="paused">{a.integration_mode}</Stamp> },
          ]} />
        )}
      </Card>
    </div>
  );
}

function Section({ n, title, children }: { n: number; title: string; children: React.ReactNode }) {
  return (
    <Card title={<span className="flex items-center gap-2"><span className="flex h-5 w-5 items-center justify-center rounded-full bg-subtle-2 text-[11px] text-muted">{n}</span>{title}</span>}>
      <ErrorBoundary label={title}>{children}</ErrorBoundary>
    </Card>
  );
}

export function ApprovalDetail() {
  const { id } = useParams();
  const { can, user } = useAuth();
  const qc = useQueryClient();
  const nav = useNavigate();
  const q = useQuery({ queryKey: ["approval", id], queryFn: () => api.get(`/approvals/${id}`) });
  const inv = [["approval", id!], ["approvals"]];
  const approve = useAction((h) => api.post(`/approvals/${id}/approve`, { payload_hash: h }), inv);
  const reject = useAction((r) => api.post(`/approvals/${id}/reject`, { reason: r }), inv);
  const changes = useAction((r) => api.post(`/approvals/${id}/request-changes`, { reason: r }), inv);
  const execute = useAction(() => api.post(`/approvals/${id}/execute`), inv);
  const edit = useAction((p) => api.put(`/approvals/${id}/payload`, { payload: p }), inv);
  const setBudget = useAction((monthly: number) => api.post<any>(`/approvals/${id}/plan-edit`, { note: "Budget set from the budget recommendation step",
    edits: [{ op: "set_budget", monthly_budget: monthly }] }), inv);
  const [dialog, setDialog] = useState<"" | "approve" | "reject" | "changes" | "execute" | "edit">("");
  const [reason, setReason] = useState("");
  const [payloadText, setPayloadText] = useState("");
  if (q.isLoading || !q.data) return <Spinner />;
  const a = q.data;
  const ctx = a.context || {};
  const v = a.validation || {};
  const pending = a.status === "PENDING_APPROVAL";
  // Mirrors the server's separation-of-duties rule (services/approvals.py) so the reason is visible instead of a failed click.
  const selfBlocked = pending && !!user?.id && user.id === a.requested_by_id && !!a.requires_other_approver;  // server-computed rule
  const blockedReason = a.status === "VALIDATION_FAILED" ? "Deterministic validation failed. Fix the failing checks before this can be countersigned."
    : selfBlocked ? "You requested this change. Another approver must countersign." : undefined;
  const err = approve.error || reject.error || changes.error || execute.error || edit.error || setBudget.error;
  const close = () => { setDialog(""); setReason(""); qc.invalidateQueries({ queryKey: ["approval", id] }); };
  return (
    <div className="space-y-6">
      <ApprovalCard a={a} ctx={ctx} publishesPaused={a.payload?.kind !== "ENABLE"} blockedReason={blockedReason}
        notices={<>
          {a.supersedes_id && <p className="meta">Supersedes <Link className="underline" to={`/approvals/${a.supersedes_id}`}>previous version</Link></p>}
          {a.integration_mode === "MOCK" && <Notice tone="violet">Test fixture — executing this approval changes only a test double, never Google Ads.</Notice>}
          {a.superseded_by_id && <Notice tone="hold">This version was superseded. <Link className="font-medium underline" to={`/approvals/${a.superseded_by_id}`}>Open the current version →</Link></Notice>}
          {ctx.requires_super_admin && <Notice tone="hold">Budget increase above threshold — only a Super Admin can approve.</Notice>}
        </>}
        actions={<>
          {["PENDING_APPROVAL", "VALIDATION_FAILED"].includes(a.status) && can("approvals.decide") && <Button variant="ghost" onClick={() => setDialog("reject")}>Reject</Button>}
          {pending && can("approvals.decide") && <Button onClick={() => setDialog("changes")}>Request changes</Button>}
          {(pending || a.status === "VALIDATION_FAILED") && can("approvals.decide") && <Button variant="sign" disabled={!!blockedReason} title={blockedReason} onClick={() => setDialog("approve")}>Countersign &amp; queue</Button>}
          {a.status === "APPROVED" && can("execution.run") && <Button variant="primary" onClick={() => setDialog("execute")}>Execute approved change</Button>}
          {!pending && a.status !== "APPROVED" && a.status !== "VALIDATION_FAILED" && <span className="text-sm text-muted">Status: {a.status.replace(/_/g, " ").toLowerCase()}.</span>}
        </>} />
      <ErrorBox error={err} />

      <Section n={1} title="Final campaign and approval readiness">
        <Readiness a={a} ctx={ctx} v={v} />
      </Section>
      <Section n={2} title="Final ad groups, keywords, ads and landing pages">
        {ctx.draft ? <DraftView draft={ctx.draft} planId={ctx.plan_id} /> : <span className="text-sm text-muted">This change has no campaign plan.</span>}
        <p className="mt-2 text-2xs text-muted">This is the final version after the automatic Challenger corrections (plan v{ctx.plan_version ?? 1}); each keyword shows its stored measurements on hover, focus or tap.</p>
      </Section>
      <Section n={3} title="Budget and forecast calculation">
        {a.task_id && ctx.plan_id ? <BudgetBreakdown taskId={a.task_id} defaultOpen accepting={setBudget.isPending}
          onAcceptHigher={can("approvals.submit") && ["PENDING_APPROVAL", "VALIDATION_FAILED", "CHANGES_REQUESTED"].includes(a.status)
            ? (m) => setBudget.mutate(m, { onSuccess: (r: any) => r?.approval_id && nav(`/approvals/${r.approval_id}`) }) : undefined} />
          : <BudgetRecommendation rec={ctx.budget_recommendation} currentMonthly={a.payload?.internal?.monthly_budget ?? null} busy={setBudget.isPending} canEdit={false} onSetBudget={() => {}} />}
      </Section>
      <Section n={4} title="Targeting, schedule and conversion tracking">
        <Targeting planId={ctx.plan_id} />
        {ctx.measurement?.evaluated_at ? <div className="mt-3 space-y-1 text-sm">
          <p className="text-fg"><b>Conversion tracking:</b> {ctx.measurement.conversion_bidding?.reason}</p>
          {ctx.measurement.findings.filter((f: any) => f.result === "issue").map((f: any) => <p key={f.key} className="text-muted"><span className="font-medium text-fg">{f.inspected}:</span> {f.actual}. {f.impact}</p>)}
          {ctx.measurement.counts.issue === 0 && <p className="text-muted">No measurement problems found ({ctx.measurement.counts.not_assessable} check(s) could not be read).</p>}
        </div> : <p className="mt-3 text-sm text-muted">Conversion tracking was not audited for this approval.</p>}
      </Section>
      <Section n={5} title="Applied AI improvements">{a.task_id ? <OptimizationSummary taskId={a.task_id} /> : <AutoImprovements rec={ctx.challenger?.auto_improvement} />}</Section>
      <Section n={6} title="Remaining blockers">
        {(v.errors ?? []).length > 0
          ? <><Notice tone="red"><b>{v.errors.length} technical publishing blocker(s)</b> (deterministic Google Ads checks; the AI cannot override them).</Notice>
            <ul className="mt-2 space-y-1 text-sm" aria-label="Blockers">{v.errors.map((e: any, i: number) => <li key={i}><Badge tone="red">{e.code}</Badge> {e.message}</li>)}</ul></>
          : <p className="text-sm text-muted">No technical publishing blockers.</p>}
        <p className="mt-2 text-xs text-muted">Only deterministic technical validation blocks approval; advisory AI recommendations never do.</p>
      </Section>
      {ctx.plan_id && (
        <Section n={7} title={`Human review and optional manual edits (plan v${ctx.plan_version ?? 1})`}>
          <PlanReview planId={ctx.plan_id} approvalId={a.id} canEdit={can("approvals.submit")}
            editable={["PENDING_APPROVAL", "VALIDATION_FAILED", "CHANGES_REQUESTED"].includes(a.status)} />
        </Section>)}
      <Section n={8} title="Approval">
        <p className="text-sm text-fg">{pending ? "Decide with the action bar at the top of this page." : `Status: ${a.status.replace(/_/g, " ").toLowerCase()}.`}</p>
        <p className="mt-2 text-xs text-muted">Countersigning covers only this exact version (hash {a.payload_hash.slice(0, 12)}…); it does not execute anything. Google Ads writes stay under their own controls.</p>
      </Section>

      <details className="rounded-lg border border-rule bg-sheet px-4 py-3">
        <summary className="cursor-pointer text-sm font-semibold text-fg">Technical audit: original draft, Challenger findings, validation log and payload</summary>
        <div className="mt-3 space-y-4">
          <div><h3 className="mb-1 text-xs font-semibold uppercase text-muted">Automatic changes and rejected findings (before / after)</h3><AutoImprovements rec={ctx.challenger?.auto_improvement} /></div>
          <div><h3 className="mb-1 text-xs font-semibold uppercase text-muted">Challenger findings (as reviewed)</h3><ChallengerView ch={ctx.challenger} /></div>
          <div><h3 className="mb-1 text-xs font-semibold uppercase text-muted">Human plan comparison</h3><HumanComparison hc={ctx.human_comparison} /></div>
          <div><h3 className="mb-1 text-xs font-semibold uppercase text-muted">Validation log</h3>
            <div className="mb-2 flex items-center gap-2 text-sm"><StatusBadge value={v.passed ? "PASS" : "FAIL"} /> {v.errors?.length ?? 0} blockers · {v.warnings?.length ?? 0} warnings
              {a.validation_run?.ai_fix_attempts > 0 && <Badge tone="violet">{a.validation_run.ai_fix_attempts} fix attempt(s)</Badge>}</div>
            <Table rows={[...(v.errors ?? []), ...(v.warnings ?? [])]} empty="All checks passed." columns={[{ key: "severity", label: "", render: (e) => <StatusBadge value={e.severity === "warning" ? "WARN" : "FAIL"} /> },
              { key: "code", label: "Rule" }, { key: "message", label: "Message" }]} /></div>
          <div><h3 className="mb-1 text-xs font-semibold uppercase text-muted">Proposed change</h3>
            <div className="grid gap-4 md:grid-cols-2">
              <div><div className="mb-1 text-xs text-muted">Current state</div><JsonBlock value={a.current_state} maxHeight={220} /></div>
              <div><div className="mb-1 text-xs text-muted">New state</div><JsonBlock value={a.proposed_state} maxHeight={220} /></div>
            </div>
            {a.risks?.length > 0 && <div className="mt-2"><Notice tone="amber"><b>Risks:</b> {a.risks.join(" · ")}</Notice></div>}
            <details className="mt-2"><summary className="cursor-pointer text-sm text-muted">Exact payload ({a.payload?.operations?.length ?? 0} operations) — this is what an approval authorises</summary><JsonBlock value={a.payload} /></details>
            {["PENDING_APPROVAL", "VALIDATION_FAILED", "CHANGES_REQUESTED", "APPROVED"].includes(a.status) && can("approvals.submit") && a.payload?.operations?.length > 0 &&
              <div className="mt-2"><Button size="sm" onClick={() => { setPayloadText(JSON.stringify(a.payload, null, 2)); setDialog("edit"); }}>Edit payload (new version)</Button></div>}</div>
          <div><h3 className="mb-1 text-xs font-semibold uppercase text-muted">Research summary and client fixes</h3>
            <KV items={[["Website audit", ctx.research_summary?.website ?? "—"], ["Business profile", ctx.research_summary?.gbp ?? "—"], ["Competitors", ctx.research_summary?.competitor ?? "—"],
              ["Open client fixes", ctx.open_client_fixes?.length ? ctx.open_client_fixes.join("; ") : "None"]]} /></div>
          <div><h3 className="mb-1 text-xs font-semibold uppercase text-muted">AI explanation</h3><p className="text-sm text-fg">{a.ai_explanation || "—"}</p></div>
        </div>
      </details>

      {a.operations?.length > 0 && (
        <Card title="Execution record">
          <Table rows={a.operations} columns={[{ key: "state", label: "State", render: (o) => <StatusBadge value={o.state} /> },
            { key: "adapter_name", label: "Adapter" }, { key: "integration_mode", label: "Mode", render: (o) => <Badge tone="violet">{o.integration_mode}</Badge> },
            { key: "verification_passed", label: "Read-back verified", render: (o) => o.verification_passed === null ? "—" : o.verification_passed ? <Badge tone="green">verified</Badge> : <Badge tone="red">mismatch</Badge> },
            { key: "attempts", label: "Attempts" }, { key: "reconciled_at", label: "Reconciled", render: (o) => dt(o.reconciled_at) },
            { key: "external_resource_names", label: "Resources", render: (o) => o.external_resource_names.length }, { key: "error", label: "Error", className: "max-w-xs text-xs" }]} />
        </Card>
      )}
      <Card title="Approval history">
        <Table rows={a.events ?? []} columns={[{ key: "event", label: "Event", render: (e) => <StatusBadge value={e.event} /> }, { key: "actor", label: "By" }, { key: "at", label: "When", render: (e) => dt(e.at) },
          { key: "version", label: "Ver." }, { key: "payload_hash", label: "Hash", render: (e) => <code className="text-xs">{e.payload_hash.slice(0, 12)}</code> }, { key: "reason", label: "Reason" }]} />
      </Card>

      <ConfirmDialog open={dialog === "approve"} title="Approve this exact version?" tone="sign" confirmLabel="Countersign & queue"
        body={<>You approve payload version {a.payload_version} (hash <code>{a.payload_hash.slice(0, 12)}…</code>) only. Any later change invalidates this approval. Approving does not execute it.</>}
        onCancel={close} onConfirm={() => approve.mutate(a.payload_hash, { onSettled: close })} />
      <ConfirmDialog open={dialog === "reject" || dialog === "changes"} title={dialog === "reject" ? "Reject this change" : "Request changes"} tone={dialog === "reject" ? "danger" : "primary"}
        confirmLabel={dialog === "reject" ? "Reject" : "Request changes"} body="A reason is required and is saved for the learning loop."
        onCancel={close} onConfirm={() => (dialog === "reject" ? reject : changes).mutate(reason, { onSettled: close })}>
        <Textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason" />
      </ConfirmDialog>
      <ConfirmDialog open={dialog === "execute"} title="Execute the approved change?" confirmLabel="Execute"
        body={<>The backend re-validates, re-checks the approval hash, kill switches and manual changes, then {a.payload?.kind === "ENABLE" ? "turns the verified resources on" : "creates resources PAUSED and verifies them by reading them back"}. {a.integration_mode === "MOCK" && <b>MOCK: only the simulated environment changes.</b>}</>}
        onCancel={close} onConfirm={() => execute.mutate({}, { onSettled: close })} />
      <ConfirmDialog open={dialog === "edit"} title="Edit payload → new version" confirmLabel="Create new version"
        body="Saving creates version +1, re-runs validation and invalidates this version. The new version needs its own approval."
        onCancel={close} onConfirm={() => { try { edit.mutate(JSON.parse(payloadText), { onSuccess: (n: any) => nav(`/approvals/${n.id}`), onSettled: () => setDialog("") }); } catch { alert("Invalid JSON"); } }}>
        <Textarea rows={14} className="font-mono text-xs" value={payloadText} onChange={(e) => setPayloadText(e.target.value)} />
      </ConfirmDialog>
    </div>
  );
}

function Readiness({ a, ctx, v }: { a: any; ctx: any; v: any }) {
  const rec = ctx.challenger?.auto_improvement;
  const blockers = (v.errors ?? []).length;
  return (
    <div className="space-y-2 text-sm" aria-label="Approval readiness">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={blockers ? "red" : "green"}>{blockers ? `${blockers} technical blocker(s)` : "Ready for your review"}</Badge>
        {rec && <Badge tone="blue">{rec.applied} Challenger improvement(s) applied</Badge>}
        {rec && rec.rejected > 0 && <Badge tone="slate">{rec.rejected} finding(s) rejected as not justified</Badge>}
        {rec && rec.technical > 0 && <Badge tone="slate">{rec.technical} technical correction(s)</Badge>}
        {rec && (rec.unresolved ?? []).length > 0 && <Badge tone="amber">{rec.unresolved.length} advisory point(s) for you</Badge>}
      </div>
      <p className="text-fg">Plan v{ctx.plan_version ?? 1}{rec ? `; the Challenger reviewed v${rec.reviewed_version}` : ""}. Budget: {a.payload?.internal?.monthly_budget ? `$${Number(a.payload.internal.monthly_budget).toLocaleString()}/month` : "see section 3"} (only the team changes it).</p>
    </div>);
}

function AutoImprovements({ rec }: { rec?: any }) {
  if (!rec) return <p className="text-sm text-muted">No automatic improvement record for this version (it predates automatic improvements, or no review was performed).</p>;
  const applied = (rec.rounds ?? []).flatMap((r: any) => (r.applied ?? []).map((x: any) => ({ ...x, round: r.round })));
  const rejected = (rec.rounds ?? []).flatMap((r: any) => r.rejected ?? []);
  const tech = (rec.rounds ?? []).flatMap((r: any) => r.technical ?? []);
  return (
    <div className="space-y-3 text-sm">
      {applied.length > 0 ? <ul className="space-y-1" aria-label="Applied improvements">{applied.map((x: any, i: number) => <li key={i}><Badge tone="green">applied</Badge> {(x.changes ?? []).join("; ")}
        <span className="block text-xs text-muted">Finding: {x.message}</span></li>)}</ul> : <p className="text-muted">No Challenger correction needed applying.</p>}
      {tech.length > 0 && <ul className="space-y-1" aria-label="Technical corrections">{tech.map((x: string, i: number) => <li key={i}><Badge tone="slate">fixed in code</Badge> {x}</li>)}</ul>}
      {rejected.length > 0 && <details><summary className="cursor-pointer text-xs text-muted">{rejected.length} finding(s) rejected as not justified, with the reason</summary>
        <ul className="mt-1 space-y-1 text-xs">{rejected.map((x: any, i: number) => <li key={i}><Badge tone="slate">{String(x.verdict).replace(/_/g, " ")}</Badge> {x.message} — <span className="text-muted">{x.reason}</span></li>)}</ul></details>}
      <p className="text-2xs text-muted">{rec.policy} {rec.reviews} review(s), at most {rec.max_rounds} rounds.</p>
    </div>);
}

function Targeting({ planId }: { planId?: string }) {
  const q = useQuery<any>({ queryKey: ["plan-appendix", planId], enabled: !!planId, queryFn: () => api.get(`/plans/${planId}/appendix`) });
  const st = q.data?.settings;
  if (!planId) return null;
  if (q.isLoading) return <Spinner />;
  if (!st) return <p className="text-sm text-muted">Settings not recorded for this version.</p>;
  return <KV items={[["Location", st.location?.label ?? "—"], ["Location option", st.location_targeting_mode?.label ?? "—"], ["Language", st.language?.label ?? "—"],
    ["Ad schedule", st.ad_schedule?.label ?? "—"]]} />;
}
