import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import { ROLE_LABEL } from "../../lib/auth";
import { Button, Card, ErrorBox, Input, Notice, Select, Skeleton, Stamp, Table, cx, dt } from "../../components/ui";
import { AdminStatus, DangerZone, DrawerRows, FilterChips, RoleChip, Toolbar, TypedConfirmDialog } from "./adminUi";
import { numOrNull, useAdminAction } from "./useAdminAction";

const FEATURES = ["basic_reporting", "advanced_reporting", "advanced_monitoring", "optimization", "priority_processing"];
const H4 = "text-[13px] font-semibold text-fg";

function WorkspaceDetail({ id, onClose }: { id: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ["admin", "workspace", id], queryFn: () => api.get(`/admin/workspaces/${id}`) });
  const plans = useQuery({ queryKey: ["admin", "plans"], queryFn: () => api.get("/admin/plans") });
  const a = useAdminAction();
  const [reason, setReason] = useState("");
  const [suspendOpen, setSuspendOpen] = useState(false);
  const [planId, setPlanId] = useState("");
  const [credit, setCredit] = useState({ metric: "campaigns", amount: "" });
  if (q.isLoading) return <Skeleton lines={6} />;
  if (q.error) return <ErrorBox error={q.error} />;
  const d = q.data;
  const ws = d.workspace;
  const override = (k: string) => (k in ws.feature_overrides ? (ws.feature_overrides[k] ? "on" : "off") : "plan");
  const google = (g: any) => (g.connected ? g.status : "Not connected");
  return (
    <aside aria-label="Workspace details" className="lg:sticky lg:top-[76px]">
    <Card title={ws.name} actions={<Button size="sm" variant="ghost" onClick={onClose}>Close</Button>}>
      {a.error ? <div className="mb-3"><ErrorBox error={a.error} /></div> : null}
      <DrawerRows items={[["Status", <AdminStatus key="s" value={ws.status} />], ["Workspace ID", <span key="i" className="meta">{id}</span>], ["Plan", d.plan?.name ?? "—"],
        ["Subscription", d.status ? <AdminStatus key="sub" value={d.status} /> : "—"], ["Period ends", dt(d.subscription?.current_period_end)], ["Created", dt(ws.created_at)],
        ["Google Ads", google(d.google.google_ads)], ["GA4", google(d.google.ga4)], ["Search Console", google(d.google.search_console)]]} />
      <h4 className={cx(H4, "mt-5")}>Usage this period</h4>
      <div className="num mt-1 text-xs text-muted">{Object.entries(d.usage.metrics).map(([k, m]: any) => `${k}: ${m.used}/${m.limit ?? "∞"}`).join(" · ")}</div>
      <h4 className={cx(H4, "mt-5")}>Members</h4>
      <ul className="mt-1 text-[13px] text-fg">{d.users.map((u: any) => <li key={u.id}>{u.email} · {u.role}{u.is_active ? "" : " (suspended)"}</li>)}</ul>
      <div className="mt-5 space-y-5 border-t border-rule pt-5">
        <div>
          <h4 className={H4}>Grant a plan (no payment)</h4>
          <div className="mt-1.5 flex gap-2">
            <Select value={planId} onChange={(e) => setPlanId(e.target.value)} options={[{ value: "", label: "Choose…" }, ...(plans.data?.plans ?? []).map((p: any) => ({ value: p.id, label: p.name }))]} />
            <Button disabled={!planId || !!a.busy} onClick={() => a.run("plan", () => api.post(`/admin/workspaces/${id}/plan`, { plan_id: planId }))}>Grant</Button>
          </div>
        </div>
        <div>
          <h4 className={H4}>Extra allowance this period</h4>
          <div className="mt-1.5 flex gap-2">
            <Select value={credit.metric} onChange={(e) => setCredit({ ...credit, metric: e.target.value })} options={["campaigns", "ai_runs", "tokens"].map((m) => ({ value: m, label: m }))} />
            <Input type="number" min={1} placeholder="Amount" value={credit.amount} onChange={(e) => setCredit({ ...credit, amount: e.target.value })} />
            <Button disabled={!numOrNull(credit.amount) || !!a.busy} onClick={() => a.run("credit", () => api.post(`/admin/workspaces/${id}/credits`, { metric: credit.metric, amount: numOrNull(credit.amount) }))}>Add</Button>
          </div>
        </div>
        <div>
          <h4 className={H4}>Feature access (overrides the plan)</h4>
          <ul className="mt-1.5 space-y-1.5">{FEATURES.map((f) => (
            <li key={f} className="flex items-center justify-between gap-2 text-[13px]"><span>{f.replace(/_/g, " ")} {d.features[f] ? "✓" : ""}</span>
              <Select aria-label={f} className="w-32" value={override(f)} onChange={(e) => a.run(f, () => api.put(`/admin/workspaces/${id}/features`, { overrides: { [f]: e.target.value === "plan" ? null : e.target.value === "on" } }))}
                options={[{ value: "plan", label: "As plan" }, { value: "on", label: "Granted" }, { value: "off", label: "Revoked" }]} /></li>))}</ul>
        </div>
        <DangerZone title={ws.status === "ACTIVE" ? "Suspend workspace" : "Reactivate workspace"}
          text={ws.status === "ACTIVE" ? "Suspending signs every member out immediately and blocks sign-in. Billing and data are kept." : "Restores member access."}>
          {ws.status === "ACTIVE"
            ? <Button size="sm" variant="danger" disabled={!!a.busy} onClick={() => setSuspendOpen(true)}>Suspend workspace</Button>
            : <Button size="sm" disabled={!!a.busy} onClick={() => a.run("susp", () => api.post(`/admin/workspaces/${id}/status`, { suspended: false }))}>Reactivate</Button>}
        </DangerZone>
      </div>
      <TypedConfirmDialog open={suspendOpen} title="Suspend workspace" name={ws.name} confirmLabel="Suspend workspace"
        body="Members lose access immediately and every session is signed out. Billing and data are kept; you can reactivate it later."
        onCancel={() => setSuspendOpen(false)} onConfirm={() => { setSuspendOpen(false); a.run("susp", () => api.post(`/admin/workspaces/${id}/status`, { suspended: true, reason })); }}>
        <Input placeholder="Reason" aria-label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} />
      </TypedConfirmDialog>
    </Card>
    </aside>
  );
}

const TH = "whitespace-nowrap px-4 py-2.5 text-left font-mono text-[11px] font-medium uppercase tracking-[0.04em] text-muted";

/** Workspace list. A selected row carries an inset 2px ink rule and a subtle fill (kit selected-row treatment). */
function WorkspaceTable({ rows, selected, onSelect }: { rows: any[]; selected: string | null; onSelect: (id: string) => void }) {
  if (!rows.length) return <p className="py-8 text-center text-[13px] text-muted">No workspaces match.</p>;
  const cols: [string, (r: any) => React.ReactNode][] = [
    ["Workspace", (r) => <><div className="font-semibold text-fg">{r.name}{r.is_platform && <span className="ml-2 align-middle"><Stamp kind="paused">platform</Stamp></span>}</div><div className="meta">{r.owner_email}</div></>],
    ["Plan", (r) => r.plan], ["Subscription", (r) => <AdminStatus value={r.subscription_status} />], ["Status", (r) => <AdminStatus value={r.status} />],
    ["Members", (r) => <span className="num">{r.members}</span>], ["Clients", (r) => <span className="num">{r.clients}</span>],
    ["Created", (r) => <span className="num text-xs text-muted">{dt(r.created_at)}</span>],
  ];
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full text-[13px]">
        <thead><tr className="border-b border-rule">{cols.map(([h]) => <th key={h} scope="col" className={TH}>{h}</th>)}</tr></thead>
        <tbody className="divide-y divide-rule">{rows.map((r) => (
          <tr key={r.id} tabIndex={0} aria-selected={r.id === selected} onClick={() => onSelect(r.id)} onKeyDown={(e) => { if (e.key === "Enter") onSelect(r.id); }}
            className={cx("cursor-pointer transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-fg",
              r.id === selected ? "bg-subtle shadow-[inset_2px_0_0_theme(colors.ink.DEFAULT)]" : "hover:bg-subtle/60")}>
            {cols.map(([h, f]) => <td key={h} className="px-4 py-3 align-top text-fg">{f(r)}</td>)}
          </tr>))}</tbody>
      </table>
    </div>
  );
}

export function AdminWorkspaces() {
  const [q, setQ] = useState("");
  const [state, setState] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const list = useQuery({ queryKey: ["admin", "workspaces", q], queryFn: () => api.get(`/admin/workspaces?q=${encodeURIComponent(q)}`) });
  const all: any[] = list.data?.workspaces ?? [];
  const rows = state ? all.filter((r) => (state === "ACTIVE") === (r.status === "ACTIVE")) : all;
  return (
    <div className={cx("grid items-start gap-5", open && "lg:grid-cols-[minmax(0,1fr)_400px]")}>
      <div className="min-w-0 space-y-4">
        {list.error ? <ErrorBox error={list.error} /> : null}
        <Card flush>
          <Toolbar>
            <Input className="max-w-xs" aria-label="Search workspaces" placeholder="Search workspaces" value={q} onChange={(e) => setQ(e.target.value)} />
            <FilterChips label="Filter by status" value={state} onChange={setState} options={[{ value: "", label: "All" }, { value: "ACTIVE", label: "Active" }, { value: "SUSPENDED", label: "Suspended" }]} />
            <span className="meta ml-auto">{rows.length} of {all.length}</span>
          </Toolbar>
          <WorkspaceTable rows={rows} selected={open} onSelect={setOpen} />
        </Card>
      </div>
      {open && <WorkspaceDetail key={open} id={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

export function AdminUsers() {
  const [q, setQ] = useState("");
  const [target, setTarget] = useState<any | null>(null);
  const list = useQuery({ queryKey: ["admin", "users", q], queryFn: () => api.get(`/admin/users?q=${encodeURIComponent(q)}`) });
  const a = useAdminAction();
  const setActive = (u: any, active: boolean) => a.run(u.id, () => api.post(`/admin/users/${u.id}/status`, active ? { active: true } : { active: false, reason: "Suspended by platform admin" }));
  return (
    <div className="space-y-4">
      <Input className="max-w-xs" aria-label="Search users" placeholder="Search by email or name" value={q} onChange={(e) => setQ(e.target.value)} />
      {a.error ? <ErrorBox error={a.error} /> : null}
      <Notice tone="run">Suspending a user signs them out everywhere at once. Roles inside a workspace are managed by that workspace's admins.</Notice>
      <Card>
        <Table rows={list.data?.users ?? []} columns={[
          { key: "email", label: "Email", render: (r) => <><div className="font-semibold">{r.name || r.email}</div><div className="meta">{r.email}</div></> },
          { key: "workspace_name", label: "Workspace" }, { key: "role", label: "Role", render: (r) => <RoleChip role={r.role} label={ROLE_LABEL[r.role] ?? r.role} /> },
          { key: "is_active", label: "Status", render: (r) => <AdminStatus value={r.is_active ? "active" : "suspended"} /> },
          { key: "email_verified", label: "Verified" }, { key: "last_login_at", label: "Last active", render: (r) => <span className="num text-xs text-muted">{dt(r.last_login_at)}</span> },
          { key: "actions", label: "", render: (r) => r.is_active
            ? <Button size="sm" variant="ghost" disabled={!!a.busy} onClick={() => setTarget(r)}>Suspend</Button>
            : <Button size="sm" disabled={!!a.busy} onClick={() => setActive(r, true)}>Reactivate</Button> }]} />
      </Card>
      <TypedConfirmDialog open={!!target} title="Suspend user" name={target?.email ?? ""} confirmLabel="Suspend user"
        body="They are signed out everywhere at once and cannot sign in until reactivated."
        onCancel={() => setTarget(null)} onConfirm={() => { const u = target; setTarget(null); setActive(u, false); }} />
    </div>
  );
}
