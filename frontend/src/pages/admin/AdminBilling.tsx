import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import { cents } from "../../components/saas/PlanCards";
import { Badge, Card, ErrorBox, Input, Select, Table, Tabs, dt } from "../../components/ui";

const tone = (s: string) => ({ PROCESSED: "green", IGNORED: "slate", FAILED: "red", RECEIVED: "amber", active: "green", paid: "green" } as Record<string, string>)[s] ?? "slate";

function Subscriptions() {
  const [status, setStatus] = useState("");
  const q = useQuery({ queryKey: ["admin", "subscriptions", status], queryFn: () => api.get(`/admin/subscriptions?status=${status}`) });
  return (
    <div className="space-y-3">
      <Select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)} options={["", "free", "trialing", "active", "past_due", "scheduled_cancel", "unpaid", "canceled", "expired"]
        .map((s) => ({ value: s, label: s || "All statuses" }))} />
      {q.error ? <ErrorBox error={q.error} /> : null}
      <Card flush><Table rows={q.data?.subscriptions ?? []} columns={[{ key: "workspace", label: "Workspace" }, { key: "plan", label: "Plan" },
        { key: "status", label: "Status", render: (r) => <Badge tone={tone(r.status)}>{r.status}</Badge> }, { key: "interval", label: "Billing" }, { key: "provider", label: "Source" },
        { key: "current_period_end", label: "Period ends", render: (r) => dt(r.current_period_end) }, { key: "creem_subscription_id", label: "Creem id" }]} /></Card>
    </div>
  );
}

function Payments() {
  const q = useQuery({ queryKey: ["admin", "payments"], queryFn: () => api.get("/admin/payments") });
  return (
    <Card flush>{q.error ? <ErrorBox error={q.error} /> : null}
      <Table rows={q.data?.payments ?? []} empty="No payments yet." columns={[{ key: "paid_at", label: "Date", render: (r) => dt(r.paid_at) }, { key: "workspace", label: "Workspace" },
        { key: "description", label: "Description" }, { key: "amount", label: "Amount", render: (r) => cents(r.amount_cents, r.currency) },
        { key: "refunded", label: "Refunded", render: (r) => r.refunded_cents ? cents(r.refunded_cents, r.currency) : "—" },
        { key: "status", label: "Status", render: (r) => <Badge tone={tone(r.status)}>{r.status}</Badge> }, { key: "creem_transaction_id", label: "Transaction" }]} />
    </Card>
  );
}

function Events() {
  const [status, setStatus] = useState("");
  const q = useQuery({ queryKey: ["admin", "events", status], queryFn: () => api.get(`/admin/billing-events?status=${status}`) });
  return (
    <div className="space-y-3">
      <Select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)} options={["", "PROCESSED", "IGNORED", "FAILED", "RECEIVED"].map((s) => ({ value: s, label: s || "All events" }))} />
      <Card flush><Table rows={q.data?.events ?? []} empty="No webhook events received yet." columns={[{ key: "created_at", label: "Received", render: (r) => dt(r.created_at) },
        { key: "event_type", label: "Event" }, { key: "status", label: "Status", render: (r) => <Badge tone={tone(r.status)}>{r.status}</Badge> },
        { key: "workspace_id", label: "Workspace" }, { key: "error", label: "Error" }, { key: "event_id", label: "Event id" }]} /></Card>
    </div>
  );
}

export function AdminBilling() {
  return <Tabs tabs={[{ key: "subs", label: "Subscriptions", content: <Subscriptions /> }, { key: "payments", label: "Payments", content: <Payments /> },
    { key: "events", label: "Webhook events", content: <Events /> }]} />;
}

export function AdminReports() {
  const [period, setPeriod] = useState("");
  const usage = useQuery({ queryKey: ["admin", "usage", period], queryFn: () => api.get(`/admin/reports/usage?period=${period}`) });
  const revenue = useQuery({ queryKey: ["admin", "revenue"], queryFn: () => api.get("/admin/reports/revenue") });
  return (
    <div className="space-y-4">
      <Input aria-label="Period" placeholder="Period (e.g. 2026-12; blank = this month)" value={period} onChange={(e) => setPeriod(e.target.value)} />
      <Card title={`Usage by workspace · ${usage.data?.period_key ?? ""}`} flush>
        <Table rows={usage.data?.workspaces ?? []} empty="No usage in this period." columns={[{ key: "name", label: "Workspace" }, { key: "campaigns", label: "Campaigns" },
          { key: "ai_runs", label: "AI runs" }, { key: "tokens", label: "Tokens" }, { key: "cost_usd", label: "Est. cost (USD)" }]} />
      </Card>
      <Card title="Usage by model" flush>
        <Table rows={usage.data?.models ?? []} empty="No model usage in this period." columns={[{ key: "model_id", label: "Model" }, { key: "campaigns", label: "Campaigns" },
          { key: "tokens", label: "Tokens" }, { key: "cost_usd", label: "Est. cost (USD)" }]} />
      </Card>
      <Card title="Revenue by month" flush>
        <Table rows={revenue.data?.months ?? []} empty="No payments yet." columns={[{ key: "month", label: "Month" }, { key: "payments", label: "Payments" },
          { key: "gross", label: "Gross", render: (r) => cents(r.gross_cents, r.currency) }, { key: "refunded", label: "Refunded", render: (r) => cents(r.refunded_cents, r.currency) },
          { key: "net", label: "Net", render: (r) => cents(r.net_cents, r.currency) }]} />
      </Card>
    </div>
  );
}

export function AdminAuditLog() {
  const [action, setAction] = useState("");
  const q = useQuery({ queryKey: ["admin", "audit", action], queryFn: () => api.get(`/admin/audit-log?action=${encodeURIComponent(action)}`) });
  return (
    <div className="space-y-3">
      <Input aria-label="Action prefix" placeholder="Filter by action prefix, e.g. billing. or admin." value={action} onChange={(e) => setAction(e.target.value)} />
      <Card flush><Table rows={q.data?.entries ?? []} columns={[{ key: "created_at", label: "When", render: (r) => dt(r.created_at) }, { key: "actor_email", label: "Actor" },
        { key: "action", label: "Action" }, { key: "entity", label: "Entity", render: (r) => `${r.entity} ${r.entity_id}` }, { key: "workspace_id", label: "Workspace" }, { key: "ip", label: "IP" }]} /></Card>
    </div>
  );
}
