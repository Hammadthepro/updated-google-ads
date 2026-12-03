import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import { Badge, Button, Card, ErrorBox, Input, KV, Notice, Select, Skeleton, Table, dt } from "../../components/ui";
import { numOrNull, useAdminAction } from "./useAdminAction";

const FEATURES = ["basic_reporting", "advanced_reporting", "advanced_monitoring", "optimization", "priority_processing"];

function WorkspaceDetail({ id, onClose }: { id: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ["admin", "workspace", id], queryFn: () => api.get(`/admin/workspaces/${id}`) });
  const plans = useQuery({ queryKey: ["admin", "plans"], queryFn: () => api.get("/admin/plans") });
  const a = useAdminAction();
  const [reason, setReason] = useState("");
  const [planId, setPlanId] = useState("");
  const [credit, setCredit] = useState({ metric: "campaigns", amount: "" });
  if (q.isLoading) return <Skeleton lines={6} />;
  if (q.error) return <ErrorBox error={q.error} />;
  const d = q.data;
  const ws = d.workspace;
  const override = (k: string) => (k in ws.feature_overrides ? (ws.feature_overrides[k] ? "on" : "off") : "plan");
  return (
    <Card title={ws.name} actions={<Button size="sm" variant="ghost" onClick={onClose}>Close</Button>}>
      {a.error ? <div className="mb-3"><ErrorBox error={a.error} /></div> : null}
      <KV items={[["Status", <Badge key="s" tone={ws.status === "ACTIVE" ? "green" : "red"}>{ws.status}</Badge>], ["Plan", d.plan?.name ?? "—"],
        ["Subscription", d.status], ["Period ends", dt(d.subscription?.current_period_end)], ["Created", dt(ws.created_at)],
        ["Google Ads", d.google.google_ads.connected ? d.google.google_ads.status : "Not connected"], ["GA4", d.google.ga4.connected ? d.google.ga4.status : "Not connected"],
        ["Search Console", d.google.search_console.connected ? d.google.search_console.status : "Not connected"]]} />
      <h4 className="mt-5 text-xs font-medium text-slate-700">Usage this period</h4>
      <div className="mt-1 text-[13px] text-slate-700">{Object.entries(d.usage.metrics).map(([k, m]: any) => `${k}: ${m.used}/${m.limit ?? "∞"}`).join(" · ")}</div>
      <h4 className="mt-5 text-xs font-medium text-slate-700">Members</h4>
      <ul className="mt-1 text-[13px] text-slate-700">{d.users.map((u: any) => <li key={u.id}>{u.email} · {u.role}{u.is_active ? "" : " (suspended)"}</li>)}</ul>
      <div className="mt-5 grid gap-4 md:grid-cols-2">
        <div>
          <h4 className="text-xs font-medium text-slate-700">Suspension</h4>
          <div className="mt-1 flex gap-2">
            {ws.status === "ACTIVE" ? <>
              <Input placeholder="Reason" value={reason} onChange={(e) => setReason(e.target.value)} />
              <Button variant="danger" disabled={!!a.busy} onClick={() => a.run("susp", () => api.post(`/admin/workspaces/${id}/status`, { suspended: true, reason }))}>Suspend</Button>
            </> : <Button disabled={!!a.busy} onClick={() => a.run("susp", () => api.post(`/admin/workspaces/${id}/status`, { suspended: false }))}>Reactivate</Button>}
          </div>
          <p className="mt-1 text-2xs text-slate-500">Suspending signs every member out immediately.</p>
        </div>
        <div>
          <h4 className="text-xs font-medium text-slate-700">Grant a plan (no payment)</h4>
          <div className="mt-1 flex gap-2">
            <Select value={planId} onChange={(e) => setPlanId(e.target.value)} options={[{ value: "", label: "Choose…" }, ...(plans.data?.plans ?? []).map((p: any) => ({ value: p.id, label: p.name }))]} />
            <Button disabled={!planId || !!a.busy} onClick={() => a.run("plan", () => api.post(`/admin/workspaces/${id}/plan`, { plan_id: planId }))}>Grant</Button>
          </div>
        </div>
        <div>
          <h4 className="text-xs font-medium text-slate-700">Extra allowance this period</h4>
          <div className="mt-1 flex gap-2">
            <Select value={credit.metric} onChange={(e) => setCredit({ ...credit, metric: e.target.value })} options={["campaigns", "ai_runs", "tokens"].map((m) => ({ value: m, label: m }))} />
            <Input type="number" min={1} placeholder="Amount" value={credit.amount} onChange={(e) => setCredit({ ...credit, amount: e.target.value })} />
            <Button disabled={!numOrNull(credit.amount) || !!a.busy} onClick={() => a.run("credit", () => api.post(`/admin/workspaces/${id}/credits`, { metric: credit.metric, amount: numOrNull(credit.amount) }))}>Add</Button>
          </div>
        </div>
        <div>
          <h4 className="text-xs font-medium text-slate-700">Feature access (overrides the plan)</h4>
          <ul className="mt-1 space-y-1">{FEATURES.map((f) => (
            <li key={f} className="flex items-center justify-between gap-2 text-[13px]"><span>{f.replace(/_/g, " ")} {d.features[f] ? "✓" : ""}</span>
              <Select aria-label={f} value={override(f)} onChange={(e) => a.run(f, () => api.put(`/admin/workspaces/${id}/features`, { overrides: { [f]: e.target.value === "plan" ? null : e.target.value === "on" } }))}
                options={[{ value: "plan", label: "As plan" }, { value: "on", label: "Granted" }, { value: "off", label: "Revoked" }]} /></li>))}</ul>
        </div>
      </div>
    </Card>
  );
}

export function AdminWorkspaces() {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const list = useQuery({ queryKey: ["admin", "workspaces", q], queryFn: () => api.get(`/admin/workspaces?q=${encodeURIComponent(q)}`) });
  return (
    <div className="space-y-4">
      <Input placeholder="Search workspaces" value={q} onChange={(e) => setQ(e.target.value)} />
      {open && <WorkspaceDetail id={open} onClose={() => setOpen(null)} />}
      {list.error ? <ErrorBox error={list.error} /> : null}
      <Card flush>
        <Table onRowClick={(r) => setOpen(r.id)} rows={list.data?.workspaces ?? []} columns={[
          { key: "name", label: "Workspace", render: (r) => <>{r.name}{r.is_platform && <Badge tone="violet">platform</Badge>}</> },
          { key: "owner_email", label: "Owner" }, { key: "plan", label: "Plan" },
          { key: "subscription_status", label: "Subscription" }, { key: "members", label: "Members" }, { key: "clients", label: "Clients" },
          { key: "status", label: "Status", render: (r) => <Badge tone={r.status === "ACTIVE" ? "green" : "red"}>{r.status}</Badge> },
          { key: "created_at", label: "Created", render: (r) => dt(r.created_at) }]} />
      </Card>
    </div>
  );
}

export function AdminUsers() {
  const [q, setQ] = useState("");
  const list = useQuery({ queryKey: ["admin", "users", q], queryFn: () => api.get(`/admin/users?q=${encodeURIComponent(q)}`) });
  const a = useAdminAction();
  return (
    <div className="space-y-4">
      <Input placeholder="Search by email or name" value={q} onChange={(e) => setQ(e.target.value)} />
      {a.error ? <ErrorBox error={a.error} /> : null}
      <Notice tone="blue">Suspending a user signs them out everywhere at once. Roles inside a workspace are managed by that workspace's admins.</Notice>
      <Card flush>
        <Table rows={list.data?.users ?? []} columns={[
          { key: "email", label: "Email" }, { key: "name", label: "Name" }, { key: "workspace_name", label: "Workspace" }, { key: "role", label: "Role" },
          { key: "email_verified", label: "Verified" }, { key: "last_login_at", label: "Last active", render: (r) => dt(r.last_login_at) },
          { key: "actions", label: "", render: (r) => r.is_active
            ? <Button size="sm" variant="ghost" disabled={!!a.busy} onClick={() => a.run(r.id, () => api.post(`/admin/users/${r.id}/status`, { active: false, reason: "Suspended by platform admin" }))}>Suspend</Button>
            : <Button size="sm" disabled={!!a.busy} onClick={() => a.run(r.id, () => api.post(`/admin/users/${r.id}/status`, { active: true }))}>Reactivate</Button> }]} />
      </Card>
    </div>
  );
}
