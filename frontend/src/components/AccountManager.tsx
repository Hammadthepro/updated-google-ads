import { Fragment, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { useAuth } from "../lib/auth";
import { clientOptions, useAction, useClients } from "../lib/hooks";
import { Badge, Button, Card, ConfirmDialog, dt, ErrorBox, Input, Notice, Select, Spinner, Textarea } from "./ui";

const STATUS_TONE: Record<string, string> = { ENABLED: "green", SUSPENDED: "amber", CLOSED: "red", CANCELED: "red", UNKNOWN: "slate" };
const MON_TONE: Record<string, string> = { synced: "green", not_synced: "blue", not_eligible: "slate", sync_failed: "red", auth_failed: "red", access_denied: "red" };
const OAUTH: Record<string, [string, string]> = { CONNECTED: ["OAuth connected", "green"], NOT_CONNECTED: ["OAuth not connected", "red"], EXPIRED: ["OAuth expired — reconnect", "red"] };
const KEYS = [["gads-accounts"], ["gads-selection"], ["gads-status"], ["accounts"], ["mcc-overview"]];
const fmt = (id?: string | null) => (id ? id.replace(/(\d{3})(\d{3})(\d{4})/, "$1-$2-$3") : "");
const PER = 25;
const COLS = "sm:grid-cols-[minmax(0,2.2fr)_minmax(0,1fr)_minmax(0,1.3fr)_minmax(0,1.3fr)_minmax(0,1.2fr)_minmax(0,1fr)]";

/** GA4 property of one account: discovered and suggested from a verified Ads-GA4 link, confirmed by the team, never guessed. */
function Ga4Control({ a, canEdit }: { a: any; canEdit: boolean }) {
  const [look, setLook] = useState(false);
  const [pick, setPick] = useState("");
  const q = useQuery<any>({ queryKey: ["ga4", a.customer_id], enabled: look, retry: false, queryFn: () => api.get(`/google-ads/accounts/${a.customer_id}/ga4`) });
  const confirm = useAction((property_id: string) => api.put(`/google-ads/accounts/${a.customer_id}/ga4`, { property_id }), [["gads-accounts"], ["ga4", a.customer_id]]);
  const clear = useAction(() => api.del(`/google-ads/accounts/${a.customer_id}/ga4`), [["gads-accounts"], ["ga4", a.customer_id]]);
  const g = a.ga4 ?? {};
  const d = q.data;
  const choices = d ? [...(d.suggested ?? []), ...(d.properties ?? []).filter((p: any) => !(d.suggested ?? []).some((s: any) => s.property === p.property))] : [];
  return (
    <div className="space-y-2" aria-label="GA4 property">
      <div className="text-sm">{g.property_id ? <>GA4 property <b>{g.property_name || g.property_id}</b> ({g.property_id}) <Badge tone={g.association === "CONFIRMED" ? "green" : "amber"}>{g.association === "CONFIRMED" ? "confirmed" : "suggested from the Ads link"}</Badge></>
        : <span className="text-slate-500">No GA4 property associated. GA4 is optional: Google Ads monitoring works without it.</span>}</div>
      {canEdit && <div className="flex flex-wrap gap-2">
        <Button size="sm" onClick={() => (look ? q.refetch() : setLook(true))} disabled={q.isFetching}>{q.isFetching ? "Looking in GA4…" : "Find GA4 property"}</Button>
        {g.property_id && <Button size="sm" variant="ghost" onClick={() => clear.mutate({})}>Remove</Button>}</div>}
      <ErrorBox error={q.error || confirm.error || clear.error} />
      {d && d.message && <Notice tone={d.status === "suggested" ? "green" : d.status === "ambiguous" || d.status === "no_match" ? "amber" : d.status === "confirmed" ? "blue" : "red"}>{d.message}</Notice>}
      {canEdit && d && choices.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <div className="w-full sm:w-72"><Select aria-label="GA4 property to use" value={pick} onChange={(e) => setPick(e.target.value)} options={[{ value: "", label: "Choose a property…" },
            ...choices.map((p: any) => ({ value: p.property, label: `${p.name} (${p.property})${p.ads_customer_ids?.includes(a.customer_id) ? " · linked to this account" : ""}` }))]} /></div>
          <Button size="sm" variant="primary" disabled={!pick || confirm.isPending} onClick={() => confirm.mutate(pick)}>Confirm property</Button>
        </div>)}
    </div>
  );
}

/** The single account-management view: MCC connection header and one Client Accounts table (link, monitoring, GA4, write authorization). */
export default function AccountManager() {
  const { can } = useAuth();
  const clients = useClients();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [linked, setLinked] = useState("");
  const [monitoring, setMonitoring] = useState("");
  const [sort, setSort] = useState("name");
  const [dir, setDir] = useState("asc");
  const [group, setGroup] = useState(false);
  const [page, setPage] = useState(0);
  const [open, setOpen] = useState("");
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [relink, setRelink] = useState<{ a: any; to: string } | null>(null);
  const [allowFor, setAllowFor] = useState<any>(null);
  const [reason, setReason] = useState("");
  const status_ = useQuery<any>({ queryKey: ["gads-status"], queryFn: () => api.get("/google-ads/status") });
  const list = useQuery<any>({ queryKey: ["gads-accounts", q, status, linked, monitoring, sort, dir, page, group],
    queryFn: () => api.get(`/google-ads/accounts?q=${encodeURIComponent(q)}&status=${status}&linked=${linked}&monitoring=${monitoring}&sort=${group ? "hierarchy" : sort}&direction=${dir}&limit=${PER}&offset=${page * PER}`),
    placeholderData: keepPreviousData });
  const refresh = useAction(() => api.post("/google-ads/accounts/refresh"), KEYS);
  const select = useAction((customer_id: string) => api.put("/google-ads/selection", { customer_id }), KEYS);
  const link = useAction(({ id, client_id }: any) => api.post(`/ads-accounts/${id}/link`, { client_id: client_id || null }), KEYS);
  const sync = useAction((customer_id: string) => api.post("/monitor/accounts/sync", { customer_ids: [customer_id] }), KEYS);
  const allow = useAction(({ id, allowed, reason }: any) => api.put(`/ads-accounts/${id}/write-allowlist`, { allowed, reason }), [...KEYS, ["write-readiness"]]);
  const sel = status_.data?.selected;
  const ws = list.data ?? status_.data;
  const managers: any[] = ws?.manager_accounts ?? [];
  const noClients = !!ws?.manager_customer_id && ws.client_accounts === 0 && !!ws.accounts_discovered_at;
  const done = refresh.data;
  const oauth = OAUTH[ws?.oauth?.status] ?? [ws?.oauth?.status ? `OAuth ${String(ws.oauth.status).toLowerCase().replace(/_/g, " ")}` : "OAuth unknown", "amber"];
  const items: any[] = list.data?.items ?? [];
  const total = list.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PER));
  const changeLink = (a: any, to: string) => (a.client_id && a.client_id !== to ? setRelink({ a, to }) : link.mutate({ id: a.id, client_id: to }));
  const nameOf = (id: string) => clients.data?.find((c: any) => c.id === id)?.name;
  const managerName = (cid: string) => managers.find((m) => m.customer_id === cid)?.name || (cid === ws?.manager_customer_id ? ws?.manager_name : "") || "";
  const groups: [string, any[]][] = group ? Object.entries(items.reduce((acc: Record<string, any[]>, a) => { (acc[a.parent_customer_id || ""] ||= []).push(a); return acc; }, {})) : [["", items]];
  const reset = (fn: (v: string) => void) => (e: any) => { fn(e.target.value); setPage(0); };
  const sortBy = (k: string) => { if (sort === k) setDir(dir === "asc" ? "desc" : "asc"); else { setSort(k); setDir("asc"); } setPage(0); };
  const head = (k: string, label: string) => <button type="button" className="text-left hover:text-slate-800" onClick={() => sortBy(k)} aria-label={`Sort by ${label}`}>{label}{sort === k ? (dir === "asc" ? " ↑" : " ↓") : ""}</button>;

  const row = (a: any) => {
    const isOpen = open === a.customer_id;
    const m = a.monitoring ?? {};
    return (
      <li key={a.customer_id}>
        <button type="button" onClick={() => setOpen(isOpen ? "" : a.customer_id)} aria-expanded={isOpen}
          className={`grid w-full grid-cols-1 gap-1 px-4 py-3 text-left text-sm hover:bg-slate-50 sm:items-center sm:gap-3 ${COLS}`}>
          <span className="min-w-0"><span className="block truncate font-medium text-slate-900">{a.name || "(unnamed account)"} {a.is_test_account && <Badge tone="violet">test account</Badge>} {sel?.customer_id === a.customer_id && <Badge tone="blue">selected</Badge>}</span>
            <span className="block text-xs text-slate-500"><span className="font-mono">{a.customer_id_display ?? fmt(a.customer_id)}</span> · {a.currency_code} · {a.time_zone}{a.parent_customer_id && a.parent_customer_id !== ws?.manager_customer_id ? ` · under ${a.parent_customer_id}` : ""}</span>
            {a.unavailable_reason && <span className="block text-xs text-slate-500">{a.unavailable_reason}</span>}</span>
          <span className="flex flex-wrap gap-1"><Badge tone={STATUS_TONE[a.status] ?? "slate"}>{a.status}</Badge>{a.discovery_state === "NOT_SEEN" && <Badge tone="amber">not seen in last refresh</Badge>}</span>
          <span className="text-xs text-slate-600">{a.client_name ? <>Client: {a.client_name}</> : <span className="text-slate-400">No client linked (optional)</span>}</span>
          <span className="flex flex-col items-start gap-0.5"><Badge tone={MON_TONE[m.state] ?? "slate"}>{m.label ?? "—"}</Badge>
            <span className="text-2xs text-slate-400">{a.last_synced_at ? `synced ${dt(a.last_synced_at)}` : m.reason || m.error || "never synced"}</span></span>
          <span className="text-xs text-slate-600">{a.ga4?.property_id ? <>GA4 {a.ga4.property_name || a.ga4.property_id}{a.ga4.association !== "CONFIRMED" ? " (suggested)" : ""}</> : <span className="text-slate-400">GA4 not associated</span>}</span>
          <span>{a.writes_allowed ? <Badge tone="amber">Writes allowed</Badge> : <Badge>Read-only</Badge>}</span>
        </button>
        {isOpen && (
          <div className="grid gap-4 border-t border-slate-100 bg-slate-50/50 px-4 py-4 text-sm lg:grid-cols-2" aria-label={`Details of ${a.customer_id_display ?? a.customer_id}`}>
            <div className="space-y-3">
              <div><div className="mb-1 text-xs font-medium text-slate-500">Hierarchy</div>
                {managerName(ws?.manager_customer_id) || ws?.manager_customer_id} {a.parent_customer_id && a.parent_customer_id !== ws?.manager_customer_id ? <>→ {managerName(a.parent_customer_id) || "sub-manager"} ({fmt(a.parent_customer_id)})</> : null} → {a.name || a.customer_id}</div>
              <div><div className="mb-1 text-xs font-medium text-slate-500">Working account (your own selection)</div>
                {sel?.customer_id === a.customer_id ? <Badge tone="blue">selected</Badge>
                  : <Button size="sm" disabled={!a.selectable || select.isPending} onClick={() => select.mutate(a.customer_id)}>Select</Button>}</div>
              <div><div className="mb-1 text-xs font-medium text-slate-500">Linked client (optional; monitoring does not need it)</div>
                {can("clients.edit") ? <div className="max-w-xs"><Select aria-label={`Change the client linked to ${a.customer_id_display ?? a.customer_id}`} value={a.client_id ?? ""} onChange={(e) => changeLink(a, e.target.value)}
                  options={[{ value: "", label: a.client_id ? "Unlink…" : "Link to a client…" }, ...clientOptions(clients.data)]} /></div> : (a.client_name ?? "None")}
                {!a.client_id && <Link className="mt-1 block text-xs text-brand-700 underline" to={`/clients/new?customer_id=${a.customer_id}`}>Create a client for this account</Link>}</div>
              <div><div className="mb-1 text-xs font-medium text-slate-500">Monitoring</div>
                {m.error && <div className="mb-1"><Notice tone="red">{m.error}</Notice></div>}
                {!m.eligible && m.reason && <p className="mb-1 text-xs text-slate-500">{m.reason}</p>}
                {m.eligible && <p className="mb-1 text-xs text-slate-500">Monitored automatically by the daily read-only sync{a.last_synced_at ? `; last synced ${dt(a.last_synced_at)}` : "; not synced yet"}.</p>}
                {can("monitor.run") && m.eligible && <Button size="sm" disabled={sync.isPending} onClick={() => sync.mutate(a.customer_id)}>Sync now (read-only)</Button>}</div>
            </div>
            <div className="space-y-3">
              <Ga4Control a={a} canEdit={can("clients.edit")} />
              <div><div className="mb-1 text-xs font-medium text-slate-500">Write authorization (separate from monitoring and linking)</div>
                <div className="flex flex-wrap items-center gap-2">{a.writes_allowed ? <Badge tone="amber">on the write allowlist</Badge> : <Badge>not allowed</Badge>}
                  {can("real_writes.authorize") && (a.writes_allowed
                    ? <Button size="sm" onClick={() => allow.mutate({ id: a.id, allowed: false, reason: "" })}>Remove</Button>
                    : a.status === "ENABLED" && <Button size="sm" onClick={() => { setReason(""); setAllowFor(a); }}>Allow writes…</Button>)}</div>
                <p className="mt-1 text-xs text-slate-500">Every change still needs its own approval, the deployment permit, execution mode and the Super Admin key.</p></div>
            </div>
          </div>)}
      </li>);
  };

  return (
    <div className="space-y-4">
      <Card title="MCC connection" actions={can("clients.edit") && <Button variant="primary" onClick={() => refresh.mutate({})} disabled={refresh.isPending}>{refresh.isPending ? "Refreshing…" : "Refresh accounts"}</Button>}>
        <div className="space-y-3" aria-label="MCC connection">
          <ErrorBox error={refresh.error || select.error || status_.error || list.error || link.error || sync.error || allow.error} />
          {ws && !ws.manager_customer_id && <Notice tone="amber">No manager (MCC) account is selected yet. Open the <Link className="underline" to="/integrations">Google Ads card on the Integrations page</Link>, connect Google Ads and choose your manager account.</Notice>}
          {ws?.manager_customer_id && (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-slate-700">
              <span>Manager <b>{ws.manager_name || ws.manager_customer_id}</b> <span className="font-mono text-xs">({fmt(ws.manager_customer_id)})</span></span>
              <Badge tone={oauth[1]}>{oauth[0]}</Badge>
              <span>{ws.client_accounts} client account(s)</span>
              <span className="text-xs text-slate-500">{ws.accounts_discovered_at ? `last refreshed ${dt(ws.accounts_discovered_at)}` : "never refreshed"}</span>
              {ws.discovery_status === "PARTIAL" && <Badge tone="amber">partial: {ws.discovery_message}</Badge>}
              {ws.discovery_status === "FAILED" && <Badge tone="red">last refresh failed</Badge>}
              {ws.manager_source === "integration_setting" && <span className="text-xs text-slate-500">from the manager ID saved on the Google Ads integration</span>}
            </div>)}
          {ws?.discovery_status === "FAILED" && ws.discovery_message && <Notice tone="red">{ws.discovery_message}</Notice>}
          {done && (done.client_accounts_found > 0
            ? <Notice tone={done.errors?.length ? "amber" : "green"}>{done.client_accounts_found} client account(s) found{done.sub_managers_found ? ` and ${done.sub_managers_found} sub-manager account(s)` : ""}{done.errors?.length ? `; ${done.errors.length} branch(es) could not be read (${done.errors.map((e: any) => e.code).join(", ")})` : ""}. Your selection was kept.</Notice>
            : <Notice tone="amber">No client accounts were found. {done.no_clients_reason}</Notice>)}
          {!done && noClients && ws.discovery_status !== "FAILED" && <Notice tone="amber">{ws.discovery_message || "The last refresh found no client accounts below this manager."}</Notice>}
          {managers.length > 0 && (
            <details className="text-sm"><summary className="cursor-pointer text-xs font-medium text-slate-600">Manager accounts ({managers.length})</summary>
              <ul className="mt-1 divide-y divide-slate-100 rounded-lg border border-slate-200" aria-label="Google Ads manager accounts">
                {managers.map((m) => (
                  <li key={m.customer_id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
                    <div className="min-w-0"><span className="font-medium text-slate-900">{m.name || "(unnamed manager)"}</span> <span className="font-mono text-xs text-slate-500">{m.customer_id_display}</span>
                      <span className="text-xs text-slate-500">{m.customer_id === ws?.manager_customer_id ? " · selected manager" : m.parent_customer_id ? ` · sub-manager under ${m.parent_customer_id}` : ""}</span></div>
                    <div className="flex items-center gap-2"><Badge tone="blue">Manager</Badge><Badge tone={STATUS_TONE[m.status] ?? "slate"}>{m.status}</Badge></div>
                  </li>))}
              </ul>
              <div className="mt-1 text-xs text-slate-400">Manager accounts hold no campaigns and cannot be selected or linked to a client.</div>
            </details>)}
          {sel && (
            <div className="rounded-lg border border-brand-100 bg-brand-50 px-4 py-3 text-sm" aria-label="Selected account">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div><span className="text-xs font-medium text-brand-700">Working in</span><div className="font-semibold">{sel.name || "(unnamed)"} <span className="font-mono text-xs font-normal">{sel.customer_id_display ?? sel.customer_id}</span></div>
                  {!sel.selectable && <div className="text-xs text-amber-800">{sel.unavailable_reason}</div>}</div>
                {sel.client_id ? <Link to={`/clients/${sel.client_id}`}><Button>Open workspace</Button></Link> : <Link to={`/clients/new?customer_id=${sel.customer_id}`}><Button>Create a client for it</Button></Link>}
              </div>
            </div>)}
        </div>
      </Card>

      <Card title="Client accounts" flush>
        <div className="flex flex-wrap gap-2 p-4">
          <div className="w-full sm:w-64"><Input aria-label="Search accounts" placeholder="Name, customer ID or client…" value={q} onChange={reset(setQ)} /></div>
          <div className="w-full sm:w-40"><Select aria-label="Filter by status" value={status} onChange={reset(setStatus)}
            options={[{ value: "", label: "All statuses" }, { value: "ENABLED", label: "Enabled" }, { value: "SUSPENDED", label: "Suspended" }, { value: "CLOSED", label: "Closed" }, { value: "CANCELED", label: "Canceled" }]} /></div>
          <div className="w-full sm:w-44"><Select aria-label="Filter by client link" value={linked} onChange={reset(setLinked)}
            options={[{ value: "", label: "Linked or not" }, { value: "linked", label: "Linked to a client" }, { value: "unlinked", label: "Not linked" }]} /></div>
          <div className="w-full sm:w-48"><Select aria-label="Filter by monitoring" value={monitoring} onChange={reset(setMonitoring)}
            options={[{ value: "", label: "Any monitoring status" }, { value: "synced", label: "Synced" }, { value: "not_synced", label: "Not synced yet" }, { value: "sync_failed", label: "Sync failed" },
              { value: "access_denied", label: "No API access" }, { value: "auth_failed", label: "Authentication failed" }, { value: "not_eligible", label: "Not monitored" }]} /></div>
          <label className="flex items-center gap-1.5 text-sm text-slate-600"><input type="checkbox" checked={group} onChange={(e) => { setGroup(e.target.checked); setPage(0); }} /> Group by manager</label>
        </div>
        <div className={`hidden gap-3 border-y border-slate-100 bg-slate-50 px-4 py-2 text-xs font-medium text-slate-500 sm:grid ${COLS}`} aria-hidden={false}>
          {head("name", "Account")}{head("status", "Status")}{head("client", "Linked client")}{head("monitoring", "Monitoring · last sync")}<span>GA4 property</span><span>Write authorization</span>
        </div>
        {list.isLoading ? <div className="p-4"><Spinner /></div> : (
          <ul className="divide-y divide-slate-100" aria-label="Google Ads client accounts">
            {groups.map(([parent, rows]) => (
              <Fragment key={parent || "root"}>
                {group && (
                  <li className="bg-slate-50 px-4 py-1.5 text-xs font-medium text-slate-600">
                    <button type="button" aria-expanded={!collapsed[parent]} onClick={() => setCollapsed({ ...collapsed, [parent]: !collapsed[parent] })}>
                      {collapsed[parent] ? "▸" : "▾"} {managerName(parent) || "Manager"} ({fmt(parent) || "—"}) · {rows.length} account(s)</button>
                  </li>)}
                {!collapsed[parent] && rows.map(row)}
              </Fragment>))}
            {items.length === 0 && <li className="px-4 py-6 text-center text-sm text-slate-500">{q || status || linked || monitoring ? "No accounts match this search." : !ws?.manager_customer_id ? "No client accounts yet. Choose a manager account and refresh accounts."
              : !ws.accounts_discovered_at ? "Accounts have not been read yet. Use Refresh accounts." : "No client accounts below this manager."}</li>}
          </ul>)}
        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-xs text-slate-500">
          <span>{total} client account(s){pages > 1 ? ` · page ${page + 1} of ${pages}` : ""}</span>
          {pages > 1 && <div className="flex gap-2"><Button size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</Button><Button size="sm" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Next</Button></div>}
        </div>
      </Card>

      <ConfirmDialog open={!!relink} title={relink?.to ? `Move ${relink?.a.customer_id_display ?? relink?.a.customer_id} to ${nameOf(relink.to) ?? "another client"}?` : `Unlink ${relink?.a.customer_id_display ?? relink?.a.customer_id ?? ""}?`}
        tone="danger" confirmLabel={relink?.to ? "Move account" : "Unlink"}
        body={<>This account is linked to <b>{nameOf(relink?.a.client_id) ?? "a client"}</b>. Open approvals bound to it for that client are invalidated
          and must be prepared again. Monitoring continues either way. Nothing changes in Google Ads.</>}
        onCancel={() => setRelink(null)} onConfirm={() => relink && link.mutate({ id: relink.a.id, client_id: relink.to }, { onSuccess: () => setRelink(null) })} />
      <ConfirmDialog open={!!allowFor} title={`Allow writes to ${allowFor?.name || allowFor?.customer_id_display || ""}?`} tone="danger" confirmLabel="Allow writes"
        body={<>This adds the account to the write allowlist. It changes nothing in Google Ads: every change still needs its own approval, the deployment
          permit, execution mode and the Super Admin key. The reason is recorded in the activity log.</>}
        onCancel={() => setAllowFor(null)} onConfirm={() => allow.mutate({ id: allowFor.id, allowed: true, reason }, { onSuccess: () => setAllowFor(null) })}>
        <Textarea aria-label="Reason" rows={3} placeholder="Why this account may receive approved changes (20+ characters)" value={reason} onChange={(e) => setReason(e.target.value)} />
      </ConfirmDialog>
    </div>
  );
}
