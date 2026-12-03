import { Badge, dt } from "../../components/ui";
import { Row } from "./shared";

export const num = (v: any) => (typeof v === "number" ? v.toLocaleString() : "not stated by SerpApi");

export function ProviderFacts({ item }: { item: any }) {
  const i = item.info || {};
  if (item.provider === "serpapi") {
    const a = i.account;
    const u = i.usage_30d?.serpapi;
    return (
      <dl className="mt-3" aria-label="SerpApi account">
        <Row label="API key">{item.secrets.api_key?.saved ? <>Configured <span className="font-normal text-muted">(••••••••, {item.secrets.api_key.source})</span></> : <span className="text-brake">Not configured</span>}</Row>
        {a ? (<>
          <Row label="Plan">{a.plan_name || "not stated by SerpApi"}{a.account_status ? ` · ${a.account_status}` : ""}</Row>
          <Row label="Monthly search allowance">{num(a.searches_per_month)}</Row>
          <Row label="Searches used this month">{num(a.this_month_usage)}</Row>
          <Row label="Searches left">{num(a.total_searches_left)}{typeof a.extra_credits === "number" && a.extra_credits > 0 ? ` (incl. ${a.extra_credits.toLocaleString()} extra credits)` : ""}</Row>
          <Row label="Hourly limit">{num(a.account_rate_limit_per_hour)}{typeof a.this_hour_searches === "number" ? ` · ${a.this_hour_searches} used this hour` : ""}</Row>
          <Row label="Account checked">{dt(a.checked_at)} <span className="font-normal text-muted">(Account API — no search credit used)</span></Row>
        </>) : <Row label="Plan and quota"><span className="text-muted">Not read yet: run Test Connection (uses the free Account API).</span></Row>}
        {u && <Row label="Usage, 30 days (this app)">{u.requests_sent} search(es) sent · {u.served_from_cache} served from cache{u.failed ? ` · ${u.failed} failed` : ""}
          {u.last_error && <div className="text-2xs text-hold-text">Last failure: {u.last_error.kind} — {u.last_error.message}</div>}</Row>}
        {i.last_live_search && <Row label="Last live search test">“{i.last_live_search.query}” · {i.last_live_search.organic} organic, {i.last_live_search.ads} sponsored · {dt(i.last_live_search.at)}</Row>}
        <Row label="Engines">{(i.engines ?? []).join(" · ")}</Row>
        <Row label="Last successful connection test">{item.last_success_at ? dt(item.last_success_at) : "Never"}</Row>
        <p className="mt-2 text-xs text-muted">{i.never}</p>
      </dl>);
  }
  if (item.provider === "dataforseo") {
    const a = i.account;
    const u = i.usage_30d?.dataforseo;
    const saved = (k: string) => item.secrets[k]?.saved;
    return (
      <dl className="mt-3" aria-label="DataForSEO account">
        <Row label="API Login">{saved("login") ? <>Configured <span className="font-normal text-muted">(hidden)</span></> : <span className="text-brake">Not configured</span>}</Row>
        <Row label="API Password">{saved("password") ? <>Configured <span className="font-normal text-muted">(••••••••)</span></> : <span className="text-brake">Not configured</span>}</Row>
        {i.research_block && (
          <div role="alert" className="mb-2 rounded-ctrl bg-brake-soft px-3 py-2 text-xs text-brake">
            <b>{({ account_verification_required: "Account verification required", insufficient_funds: "Insufficient balance", auth_failure: "Credentials rejected",
              quota_exceeded: "Cost limit reached" } as Record<string, string>)[i.research_block.kind] ?? "Research blocked"}:</b> {i.research_block.message || "DataForSEO refused research requests."}
            <div className="mt-0.5 text-brake">Keyword metrics and competitor overlap will not be measured until this is resolved. The login may still be accepted.</div>
          </div>)}
        {a ? (<>
          {a.login_accepted && <Row label="Sign-in">Accepted <span className="font-normal text-muted">(User Data API)</span></Row>}
          {"research_ready" in a && <Row label="Research access">{a.research_ready ? "Ready (Keywords Data API answered)" : <span className="text-brake">Blocked</span>}</Row>}
          <Row label="Account balance">{typeof a.balance === "number" ? `$${a.balance.toFixed(2)}` : "not stated by DataForSEO"}</Row>
          <Row label="Account checked">{dt(a.checked_at)} <span className="font-normal text-muted">(User Data API — not charged)</span></Row>
        </>) : <Row label="Balance"><span className="text-muted">Not read yet: run Test Connection (uses the free User Data API).</span></Row>}
        {u && <Row label="Usage, 30 days (this app)">{u.requests_sent} request(s) sent · {u.served_from_cache} served from cache{u.cost_units ? ` · $${u.cost_units.toFixed(4)} reported cost` : ""}{u.failed ? ` · ${u.failed} failed` : ""}
          {u.last_error && <div className="text-2xs text-hold-text">Last failure: {u.last_error.kind} — {u.last_error.message}</div>}</Row>}
        <Row label="Endpoints">{(i.endpoints ?? []).join(" · ")}</Row>
        <Row label="Last successful connection test">{item.last_success_at ? dt(item.last_success_at) : "Never"}</Row>
        <p className="mt-2 text-xs text-muted">{i.never}</p>
      </dl>);
  }
  if (i.usage_30d) {
    const rows = Object.entries(i.usage_30d as Record<string, any>);
    return (
      <dl className="mt-3">
        {rows.map(([name, u]) => (
          <Row key={name} label={rows.length > 1 ? `Usage, 30 days (${name.replace("suggest_", "")})` : "Usage, 30 days"}>
            {u.requests_sent} request(s) sent · {u.served_from_cache} served from cache{u.failed ? ` · ${u.failed} failed` : ""}
            {u.cost_units ? ` · ${u.cost_units} credit(s)` : ""}
            {u.last_error && <div className="text-2xs text-hold-text">Last failure: {u.last_error.kind} — {u.last_error.message}</div>}
          </Row>))}
      </dl>);
  }
  if (item.provider === "google_ads") {
    const a = i.api_access || {};
    return (
      <dl className="mt-3">
        <Row label="Configuration">{item.missing.length ? <span className="text-brake">Missing: {item.missing.join(", ")}</span> : "OAuth client ID, secret and refresh token present"}</Row>
        <Row label="Developer token"><span className="text-muted">Not required — Google sunset developer tokens on 2026-09-09</span></Row>
        <Row label="Google Cloud project">{i.cloud_project_number ? <>#{i.cloud_project_number} · <a className="text-fg underline" href={i.console_url} target="_blank" rel="noreferrer">API overview</a></> : "—"}</Row>
        <Row label="Google Ads API access">{a.api_enabled === true ? "Enabled for the project" : a.api_enabled === false ? <span className="text-brake">Not enabled</span> : "Not tested"} · level: <b>{a.level === "production" ? "Production (Explorer/Basic/Standard)" : a.level === "test" ? "Test only" : a.level === "test-or-higher" ? "Test account read (production not proven)" : a.level ?? "unknown"}</b></Row>
        <Row label="Manager account (MCC)">{i.manager_id_set ? "Chosen — see “Choose manager account” below" : <span className="text-hold-text">Not chosen yet</span>}</Row>
        <Row label="Enabled managers found">{(i.managers ?? []).filter((m: any) => m.status === "ENABLED").length ? (i.managers as any[]).filter((m: any) => m.status === "ENABLED").map((m: any) => `${m.name || m.customer_id} (${m.customer_id})`).join(", ") : <span className="text-hold-text">none found in the last test</span>}</Row>
        <Row label="Accounts this Google user can reach directly">{(item.discovered?.accessible_customers ?? []).length ? (item.discovered.accessible_customers as string[]).join(", ") : "—"}</Row>
        <Row label="Last successful connection test">{item.last_success_at ? dt(item.last_success_at) : "Never"}</Row>
        {a.basis && <p className="mt-2 text-xs text-muted">{a.basis}</p>}
      </dl>
    );
  }
  if (item.provider === "groq") {
    return (
      <dl className="mt-3">
        <Row label="API key">{item.secrets.api_key?.saved ? <>Configured <span className="font-normal text-muted">(••••••••, {item.secrets.api_key.source})</span></> : <span className="text-brake">Not configured</span>}</Row>
        <Row label="Primary model">{i.primary_model || <span className="text-brake">not set</span>}</Row>
        <Row label="Challenger model">{i.challenger_model || <span className="text-hold-text">not set — falls back to the primary model</span>}</Row>
        {i.rate_limits && Object.keys(i.rate_limits).length > 0 && <Row label="Groq plan limit (tokens / minute)">{Object.entries(i.rate_limits).map(([m, l]: any) => `${m}: ${l.tokens_per_minute?.toLocaleString()}`).join(" · ")}
          {Math.min(...Object.values(i.rate_limits).map((l: any) => l.tokens_per_minute || 1e9)) < 20000 && <div className="text-xs font-normal text-hold-text">Low limit: long campaign drafts can exceed it. The app then reports the rate limit and falls back to a single draft; a higher Groq tier removes this.</div>}</Row>}
        <Row label="Used by the application now">{i.active_in_app ? <Badge tone="green">Groq is active</Badge> : <Badge tone="slate">Not configured — AI features report this instead of running</Badge>}</Row>
        <Row label="Last successful connection test">{item.last_success_at ? dt(item.last_success_at) : "Never"}</Row>
      </dl>
    );
  }
  if (item.readonly) {
    return <dl className="mt-3">{Object.entries(i).map(([k, v]) => <Row key={k} label={k.replace(/_/g, " ")}>{typeof v === "boolean" ? (v ? "yes" : "no") : Array.isArray(v) ? (v.join(", ") || "—") : String(v ?? "—")}</Row>)}
      <Row label="Configuration">{item.missing.length ? <span className="text-brake">Missing: {item.missing.join(", ")}</span> : "Present"}</Row></dl>;
  }
  return (
    <dl className="mt-3">
      <Row label="Configuration">{item.missing.length ? <span className="text-brake">Missing: {item.missing.join(", ")}</span> : "All required settings present"}</Row>
      <Row label="Connected account">{item.connected_account || "—"}</Row>
      <Row label="Last successful connection test">{item.last_success_at ? dt(item.last_success_at) : "Never"}</Row>
    </dl>
  );
}
