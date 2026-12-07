import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { useAction } from "../lib/hooks";
import { checkAuthorizationUrl } from "../lib/oauth";
import { Badge, Button, dt, ErrorBox, Notice, Select } from "./ui";

const fmt = (id?: string | null) => (id ? id.replace(/(\d{3})(\d{3})(\d{4})/, "$1-$2-$3") : "");
export const KP_STATUS: Record<string, [string, string]> = {
  available: ["Available", "green"], restricted: ["Restricted", "amber"], failed: ["Failed", "red"], not_tested: ["Not tested", "blue"],
  unavailable: ["Google Ads not connected", "slate"],
};
const GA4_STATE: Record<string, [string, string]> = {
  linked: ["Linked (verified in GA4)", "green"], confirmed: ["Chosen by the team", "green"], ambiguous: ["Choose once", "amber"],
  no_match: ["No matching property", "slate"], not_connected: ["GA4 not connected", "slate"], not_discovered: ["Not discovered yet", "blue"],
  scope_missing: ["Analytics scope missing", "red"], api_disabled: ["Admin API disabled", "red"], error: ["Discovery failed", "red"],
};
const KEYS = [["kp-capability"], ["integrations"]];

export function useKeywordPlanner() {
  return useQuery<any>({ queryKey: ["kp-capability"], queryFn: () => api.get("/google-ads/keyword-planner") });
}
export function useGa4Coverage() {
  return useQuery<any>({ queryKey: ["ga4-coverage"], queryFn: () => api.get("/google-ads/ga4/coverage") });
}

/** Keyword Planner is a capability of the existing Google Ads (MCC) connection: no separate credentials, no customer ID to type. */
export function KeywordPlannerPanel({ canManage }: { canManage: boolean }) {
  const q = useKeywordPlanner();
  const test = useAction(() => api.post("/google-ads/keyword-planner/test", {}), KEYS);
  const clear = useAction(() => api.put("/integrations/keyword_planner", { settings: { research_customer_id: "" }, secrets: {} }), KEYS);
  const d = test.data ?? q.data;
  if (!d) return <ErrorBox error={q.error} />;
  const [label, tone] = KP_STATUS[d.status] ?? [d.status, "slate"];
  const adv = d.advertiser ?? {};
  return (
    <div className="mt-4 space-y-2 border-t border-rule pt-4" aria-label="Keyword Planner capability">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-sm font-semibold text-fg">Keyword Planner <Badge tone={tone}>{label}</Badge></div>
        {canManage && <Button size="sm" disabled={test.isPending || adv.status !== "resolved"} onClick={() => test.mutate({})}>{test.isPending ? "Testing…" : "Test Keyword Planner"}</Button>}
      </div>
      <p className="text-xs text-muted">Uses this Google Ads connection and its manager hierarchy. Research runs under each client's own advertiser account automatically; nothing has to be entered per client.</p>
      <p className="text-sm text-fg">{adv.customer_id ? <>Tests access for <b>{adv.account?.name || fmt(adv.customer_id)}</b> ({fmt(adv.customer_id)}{adv.login_customer_id ? `, via manager ${fmt(adv.login_customer_id)}` : ""}) — {adv.basis}.</> : adv.message}</p>
      {d.reason && <Notice tone={d.status === "available" ? "green" : d.status === "restricted" ? "amber" : d.status === "failed" ? "red" : "blue"}>{d.reason}</Notice>}
      {d.tested_other_account && <p className="text-xs text-hold-text">The last test ran under {fmt(d.tested?.customer_id)}; test again for this advertiser.</p>}
      {d.tested_at && <p className="text-xs text-muted">Last tested {dt(d.tested_at)}{d.tested?.customer_id ? ` under ${fmt(d.tested.customer_id)}` : ""}.</p>}
      {d.fallback_research_customer_id && (
        <p className="text-xs text-muted">A fallback research account {fmt(d.fallback_research_customer_id)} is saved from earlier setup. It is used only for clients without their own account, and only if it is a discovered, active advertiser.
          {canManage && <Button size="sm" variant="ghost" onClick={() => clear.mutate({})}>Remove fallback</Button>}</p>)}
      <ErrorBox error={test.error || clear.error} />
    </div>
  );
}

/** GA4: authorise once, discover every property and its Google Ads links, associate per account; choose only when ambiguous. */
export function Ga4Coverage({ canManage, connected }: { canManage: boolean; connected: boolean }) {
  const q = useGa4Coverage();
  const discover = useAction(() => api.post("/google-ads/ga4/discover", {}), [["ga4-coverage"], ["gads-accounts"]]);
  const choose = useAction(({ cid, pid }: any) => api.put(`/google-ads/accounts/${cid}/ga4`, { property_id: pid }), [["ga4-coverage"], ["gads-accounts"]]);
  const [show, setShow] = useState(false);
  const d = discover.data ?? q.data;
  const rows: any[] = d?.accounts ?? [];
  const need = rows.filter((r) => ["ambiguous", "no_match", "scope_missing", "error"].includes(r.state));
  return (
    <div className="mt-4 space-y-2 border-t border-rule pt-4" aria-label="GA4 properties by Google Ads account">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-sm font-semibold text-fg">GA4 properties by Google Ads account</div>
        {canManage && connected && <Button size="sm" disabled={discover.isPending} onClick={() => discover.mutate({})}>{discover.isPending ? "Discovering…" : "Discover properties"}</Button>}
      </div>
      <p className="text-xs text-muted">Authorise once. A property is associated automatically when GA4 itself links it to the Google Ads account; you choose only when several match. GA4 is optional: Google Ads research and campaigns work without it.</p>
      <ErrorBox error={q.error || discover.error || choose.error} />
      {d && d.discovery_message && <Notice tone="hold">{d.discovery_message}</Notice>}
      {d && (
        <p className="text-sm text-fg">{d.discovered_at ? `${d.properties} ${d.properties === 1 ? "property" : "properties"} found ${dt(d.discovered_at)}` : connected ? "Not discovered yet." : "GA4 not connected."}
          {" "}{Object.entries(d.counts ?? {}).map(([k, v]) => `${v} ${(GA4_STATE[k]?.[0] ?? k).toLowerCase()}`).join(" · ")}</p>)}
      {need.length > 0 && <p className="text-xs text-hold-text">{need.length} account(s) need a one-time choice or more GA4 permissions.</p>}
      {rows.length > 0 && <Button size="sm" variant="ghost" onClick={() => setShow(!show)} aria-expanded={show}>{show ? "Hide accounts" : `Show ${rows.length} account(s)`}</Button>}
      {show && (
        <ul className="divide-y divide-rule rounded-ctrl border border-rule" aria-label="GA4 coverage">
          {rows.map((r) => {
            const [label, tone] = GA4_STATE[r.state] ?? [r.state, "slate"];
            return (
              <li key={r.customer_id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm">
                <div className="min-w-0"><div className="truncate font-medium">{r.name || fmt(r.customer_id)} <span className="font-mono text-xs text-muted">{fmt(r.customer_id)}</span></div>
                  <div className="text-xs text-muted">{r.property ? `${r.property.name || r.property.property} (${r.property.property})` : r.reason}</div></div>
                <div className="flex items-center gap-2"><Badge tone={tone}>{label}</Badge>
                  {canManage && r.state === "ambiguous" && <div className="w-56"><Select aria-label={`GA4 property for ${r.customer_id}`} value="" onChange={(e) => e.target.value && choose.mutate({ cid: r.customer_id, pid: e.target.value })}
                    options={[{ value: "", label: "Choose once…" }, ...r.candidates.map((c: any) => ({ value: c.property, label: `${c.name} (${c.property})` }))]} /></div>}</div>
              </li>);
          })}
        </ul>)}
    </div>
  );
}

/** The four Google-side integrations in one table, each status read from the backend. */
export function IntegrationsOverview({ items, canManage, reveal }: { items: any[]; canManage: boolean; reveal: (p: string) => void }) {
  const status = useQuery<any>({ queryKey: ["gads-status"], queryFn: () => api.get("/google-ads/status") });
  const kp = useKeywordPlanner();
  const ga4 = useGa4Coverage();
  const testKp = useAction(() => api.post("/google-ads/keyword-planner/test", {}), KEYS);
  const discover = useAction(() => api.post("/google-ads/ga4/discover", {}), [["ga4-coverage"]]);
  const connectGa4 = useAction(() => api.post("/integrations/google/start", { providers: ["ga4"] }));
  const [problem, setProblem] = useState("");
  const by = (p: string) => items.find((i) => i.provider === p);
  const ads = by("google_ads"), d4s = by("dataforseo");
  const st = status.data;
  const k = testKp.data ?? kp.data;
  const g = discover.data ?? ga4.data;
  const [kpLabel, kpTone] = KP_STATUS[k?.status] ?? ["Loading…", "slate"];
  const rows = [
    { name: "Google Ads MCC", status: ads?.display?.label ?? "Not configured", tone: ads?.display?.label === "Connected" ? "green" : "amber",
      detail: st?.manager_customer_id ? `${st.manager_name || "Manager"} (${fmt(st.manager_customer_id)}) · ${st.client_accounts} client account(s)${st.accounts_discovered_at ? ` · refreshed ${dt(st.accounts_discovered_at)}` : ""}` : "No manager selected",
      action: <><Button size="sm" variant="ghost" onClick={() => reveal("google_ads")}>Manage</Button><Link to="/accounts"><Button size="sm" variant="ghost">Refresh accounts</Button></Link></> },
    { name: "Keyword Planner", status: kpLabel, tone: kpTone, detail: k ? `${k.advertiser?.customer_id ? `for ${fmt(k.advertiser.customer_id)} · ` : ""}${k.reason || "derived from the Google Ads connection"}` : "",
      action: canManage && <Button size="sm" disabled={testKp.isPending || k?.advertiser?.status !== "resolved"} onClick={() => testKp.mutate({})}>{testKp.isPending ? "Testing…" : "Test access"}</Button> },
    { name: "Google Analytics 4", status: g?.connected ? (g.discovery_status && g.discovery_status !== "ok" ? (GA4_STATE[g.discovery_status]?.[0] ?? "Blocked") : "Connected") : "Not connected",
      tone: g?.connected ? (g.discovery_status && g.discovery_status !== "ok" ? "red" : "green") : "slate",
      detail: g?.connected && g.discovery_status && g.discovery_status !== "ok" ? `${g.discovery_message} (GA4 only: Google Ads work is not blocked.)` : g?.connected ? (g.discovered_at ? `${g.properties} ${g.properties === 1 ? "property" : "properties"} · ${Object.entries(g.counts ?? {}).map(([s, n]) => `${n} ${(GA4_STATE[s]?.[0] ?? s).toLowerCase()}`).join(" · ")}` : "Connected. Not yet matched to Google Ads accounts: run Discover properties.") : "Optional. Authorise once to match properties to Google Ads accounts.",
      action: canManage && (g?.connected
        ? <Button size="sm" disabled={discover.isPending} onClick={() => discover.mutate({})}>{discover.isPending ? "Discovering…" : "Discover properties"}</Button>
        : <Button size="sm" disabled={connectGa4.isPending} onClick={() => { setProblem(""); connectGa4.mutate({}, { onSuccess: (r: any) => { const c = checkAuthorizationUrl(r?.authorization_url); if (c.ok) window.location.assign(c.url); else setProblem(c.reason); } }); }}>Connect once</Button>) },
    { name: "DataForSEO", status: d4s?.display?.label ?? "Not configured", tone: d4s?.display?.label === "Connected" ? "green" : d4s?.display?.label === "Connection failed" ? "red" : "slate",
      detail: d4s?.display?.detail ?? d4s?.last_error ?? "", action: <Button size="sm" variant="ghost" onClick={() => reveal("dataforseo")}>Manage</Button> },
  ];
  return (
    <section aria-label="Google integrations overview" className="rounded-panel border border-rule bg-sheet">
      <ul className="divide-y divide-rule">
        {rows.map((r) => (
          <li key={r.name} className="grid grid-cols-1 gap-1 px-4 py-3 text-sm sm:grid-cols-[minmax(0,10rem)_minmax(0,9rem)_minmax(0,1fr)_auto] sm:items-center sm:gap-3">
            <span className="font-medium text-fg">{r.name}</span>
            <span><Badge tone={r.tone}>{r.status}</Badge></span>
            <span className="min-w-0 text-xs text-muted">{r.detail}</span>
            <span className="flex flex-wrap gap-1">{r.action}</span>
          </li>))}
      </ul>
      <div className="px-4 pb-3"><ErrorBox error={testKp.error || discover.error || connectGa4.error || status.error || kp.error || ga4.error} />
        {problem && <Notice tone="brake"><b>Google sign-in was not started.</b> {problem}</Notice>}</div>
    </section>
  );
}
