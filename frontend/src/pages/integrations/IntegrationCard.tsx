import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import { Ga4Coverage, KeywordPlannerPanel } from "../../components/GoogleCapabilities";
import { useAction } from "../../lib/hooks";
import { checkAuthorizationUrl } from "../../lib/oauth";
import { Badge, Button, ConfirmDialog, cx, dt, ErrorBox, Field, Input, Notice, Select, since } from "../../components/ui";
import { ProviderFacts } from "./ProviderFacts";
import { DependencyList, DOT_TONE, FailureNotice, LABEL_TONE, NOT_CHAT, SOURCE_LABEL, SOURCE_TONE, StatusPills, SubtestRows, StepList, TestFacts, useOptions } from "./shared";

function ManagerPicker({ canManage }: { canManage: boolean }) {
  const status = useQuery({ queryKey: ["gads-status"], queryFn: () => api.get("/google-ads/status") });
  const [load, setLoad] = useState(false);
  const managers = useQuery({ queryKey: ["gads-managers"], enabled: load, retry: false, queryFn: () => api.get("/google-ads/managers") });
  const KEYS = [["gads-status"], ["gads-accounts"], ["gads-managers"], ["integrations"], ["gads-selection"]];
  const choose = useAction((customer_id: string) => api.put("/google-ads/manager", { customer_id }), KEYS);
  const refresh = useAction(() => api.post("/google-ads/accounts/refresh"), KEYS);
  const st = status.data;
  return (
    <div className="mt-4 space-y-3 border-t border-rule pt-4" aria-label="Manager account">
      <div className="text-sm font-semibold text-fg">Manager account (MCC) and client accounts</div>
      <p className="text-xs text-muted">Connect with OAuth above, choose the manager account, then the app lists every client account below it. No customer IDs go in .env.</p>
      {st?.manager_customer_id && <div className="text-sm">Selected manager: <b>{st.manager_name || st.manager_customer_id}</b> <span className="font-mono text-xs">({st.manager_customer_id})</span> · {st.client_accounts} client account(s){st.accounts_discovered_at ? ` · refreshed ${dt(st.accounts_discovered_at)}` : " · not refreshed yet"}</div>}
      {canManage && <div className="flex flex-wrap gap-2">
        <Button size="sm" onClick={() => setLoad(true)} disabled={managers.isFetching}>{managers.isFetching ? "Loading…" : "Choose manager account"}</Button>
        {st?.manager_customer_id && <Button size="sm" variant="primary" onClick={() => refresh.mutate({})} disabled={refresh.isPending}>{refresh.isPending ? "Discovering…" : "Discover client accounts"}</Button>}
      </div>}
      <ErrorBox error={managers.error || choose.error || refresh.error} />
      {refresh.data && (refresh.data.client_accounts_found > 0
        ? <Notice tone={refresh.data.errors?.length ? "amber" : "green"}>{refresh.data.client_accounts_found} client account(s) found. <a className="underline" href="/accounts">Open the account selector</a>.</Notice>
        : <Notice tone="hold">No client accounts were found. {refresh.data.no_clients_reason}</Notice>)}
      {managers.data && (
        <ul className="divide-y divide-rule rounded-ctrl border border-rule" aria-label="Accessible accounts">
          {managers.data.candidates.map((m: any) => (
            <li key={m.customer_id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm">
              <div><span className="font-medium">{m.descriptive_name || "(no name)"}</span> <span className="font-mono text-xs text-muted">{m.customer_id_display}</span>
                <div className="text-xs text-muted">{m.is_manager ? "Manager (MCC)" : m.is_manager === false ? "Client account" : "Unknown"} · {m.status}{m.test_account ? " · test account" : ""}{m.note ? ` · ${m.note}` : ""}</div></div>
              {m.selected ? <Badge tone="blue">selected</Badge> : <Button size="sm" disabled={!m.selectable || choose.isPending} onClick={() => choose.mutate(m.customer_id)}>Use as manager</Button>}
            </li>
          ))}
          {managers.data.candidates.length === 0 && <li className="px-3 py-3 text-sm text-muted">This Google user cannot reach any Google Ads account.</li>}
        </ul>
      )}
    </div>
  );
}

const DEPLOY_HELP: Record<string, string[]> = {
  google_login: ["Google sign-in uses the same Web OAuth client as the Google connections: enter its client ID and secret once, in the Google Ads card.",
                 "Add <app URL>/api/auth/callback/google to that client's authorized redirect URIs (see the setup checklist at the top of this page).",
                 "GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET in the environment are only a fallback when no client is saved here.", "Verified by signing in: no connection test can prove it."],
  database: ["Set DATABASE_URL in the deployment environment (for Supabase use the Session Pooler URL with ?sslmode=require).",
             "The URL and password are never shown. Test Connection checks the database this process is really connected to."],
  redis: ["Set REDIS_URL in the deployment environment. Start the worker and beat services so scheduled and background jobs run.",
          "The URL is never shown. Test Connection checks the broker queue and whether a worker answers."],
};


function SmtpTestEmail() {
  const [to, setTo] = useState("");
  const send = useAction(() => api.post("/integrations/smtp/test-email", { to }), []);
  return (
    <div className="mt-3 flex flex-wrap items-end gap-2" aria-label="Send a test email">
      <div className="w-64"><Field label="Send a test email to" hint="Sends ONE real message; nothing is sent unless you press the button."><Input type="email" value={to} placeholder="you@example.com" onChange={(e) => setTo(e.target.value)} /></Field></div>
      <Button disabled={!to || send.isPending} onClick={() => send.mutate({})}>{send.isPending ? "Sending…" : "Send test email"}</Button>
      {send.data && (send.data.sent ? <span className="text-sm text-signed">Sent to {send.data.to}</span> : <span className="text-sm text-brake">Not sent: {send.data.error}</span>)}
      <ErrorBox error={send.error} />
    </div>
  );
}

export type QuickTest = { run: (provider: string) => void; busy: string | null };

/** One provider as an accordion item. The panel stays mounted when collapsed (hidden and inert), so a half-typed draft is kept
 *  and every control still exists for the page; it is simply out of the way until the provider is opened. */
export function IntegrationCard({ item, canManage, resultOf, open, onToggle, quickTest }: { item: any; canManage: boolean; resultOf?: any; open: boolean; onToggle: () => void; quickTest?: QuickTest }) {
  const inv = [["integrations"], ["integrations-mode"], ["integrations-health"], ["integration-banner"]];
  const [settings, setSettings] = useState<Record<string, string>>({});
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [confirm, setConfirm] = useState<"" | "disconnect" | "enable" | "disable">("");
  const [oauthProblem, setOauthProblem] = useState("");
  const save = useAction(() => api.put(`/integrations/${item.provider}`, { settings, secrets }), inv);
  const test = useAction((target: string) => api.post(`/integrations/${item.provider}/test?target=${target}`), inv);
  const enable = useAction((enabled: boolean) => api.post(`/integrations/${item.provider}/enable`, { enabled }), inv);
  const disconnect = useAction(() => api.post(`/integrations/${item.provider}/disconnect`), inv);
  const oauth = useAction(() => api.post("/integrations/google/start", { providers: item.provider === "google_ads" ? ["google_ads"] : [item.provider] }));
  const err = save.error || test.error || enable.error || disconnect.error || oauth.error;
  const steps = test.data?.steps ?? resultOf?.steps ?? item.last_test_steps;
  const dirty = Object.keys(settings).length > 0 || Object.values(secrets).some(Boolean);
  const hasFields = !item.readonly && Object.keys(item.settings).length + Object.keys(item.secrets).length > 0;
  const testable = item.display.testable;
  const chatModels = ((item.discovered?.models as string[]) ?? []).filter((m) => !NOT_CHAT.test(m));
  const d = item.display;
  const pickable = item.provider === "claude" && !item.missing.length;  // GA4 properties are discovered per Google Ads account below
  const [discover, setDiscover] = useState(false);
  const opts = useOptions(item.provider, discover && pickable);
  const choices: Record<string, { value: string; label: string }[]> = {
    property_id: (opts.data?.properties ?? []).map((p: any) => ({ value: p.property, label: `${p.name || p.property} (${p.property}) — ${p.account}` })),
    model: item.provider === "claude" ? (opts.data?.models ?? item.info?.models ?? []).map((m: string) => ({ value: m, label: m })) : [],
    security: item.provider === "smtp" ? [{ value: "starttls", label: "STARTTLS (port 587)" }, { value: "ssl", label: "SSL/TLS (port 465)" }, { value: "none", label: "None (not recommended)" }] : [],
  };
  const unsaved = Object.entries(settings).some(([k, v]) => v !== (item.settings[k]?.value ?? "")) || Object.values(secrets).some(Boolean);
  const p = item.provider;
  const testing = quickTest?.busy === p;
  return (
    <section id={`card-${p}`} className="scroll-mt-20" aria-labelledby={`h-${p}`}>
      <div className={cx("flex items-center gap-3 px-4 py-3 transition-colors sm:px-5", open ? "bg-subtle shadow-[inset_2px_0_0_theme(colors.ink.DEFAULT)]" : "hover:bg-subtle/60")}>
        <button type="button" onClick={onToggle} aria-expanded={open} aria-controls={`panel-${p}`} className="flex min-w-0 flex-1 items-center gap-3 rounded text-left">
          <svg aria-hidden viewBox="0 0 16 16" className={cx("h-3.5 w-3.5 shrink-0 text-muted transition-transform", open && "rotate-90")} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><path d="M6 3.5l4.5 4.5-4.5 4.5" /></svg>
          <span aria-hidden className={cx("h-2 w-2 shrink-0 rounded-full", DOT_TONE[LABEL_TONE[d.label] ?? "slate"] ?? "bg-paused")} />
          <span className="min-w-0">
            <span id={`h-${p}`} className="block truncate text-[13px] font-semibold text-fg">{item.label}</span>
            <span className="block truncate text-xs text-muted"><span className="md:hidden">{d.label}{open ? "" : " · "}</span>{!open && item.description}</span>
          </span>
        </button>
        <div className="hidden shrink-0 items-center gap-1.5 md:flex"><StatusPills item={item} />{item.enabled && <Badge tone="green">Enabled in app</Badge>}</div>
        <span className="hidden w-24 shrink-0 text-right text-2xs text-muted lg:block" title={item.last_test_at ? dt(item.last_test_at) : undefined}>{d.testable ? (item.last_test_at ? `tested ${since(item.last_test_at)}` : "never tested") : "sign-in only"}</span>
        {quickTest && canManage && testable && !open && (
          <Button size="sm" disabled={testing} onClick={() => quickTest.run(p)}>{testing ? "Testing…" : "Test Connection"}</Button>)}
      </div>
      <div id={`panel-${p}`} role="region" aria-labelledby={`h-${p}`} className={cx("grid transition-[grid-template-rows] duration-200 ease-out", open ? "grid-rows-[1fr]" : "grid-rows-[0fr]")}
        {...(open ? {} : { inert: "" as any, "aria-hidden": true })}>
      <div className="min-h-0 overflow-hidden"><div className="border-t border-rule px-4 pb-5 pt-3 sm:px-5 sm:pl-[52px]">
      <p className="text-[13px] leading-5 text-muted">{item.description}</p>
      <TestFacts item={item} />
      {d.failure && d.failure.code !== "credentials_unreadable" ? <FailureNotice failure={d.failure} />
        : item.last_error && d.label === "Connection failed" && <div className="mt-3"><Notice tone="brake"><b>Last error:</b> {item.last_error}</Notice></div>}
      {item.credentials_unreadable && <div className="mt-3"><Notice tone="brake"><b>Saved credentials cannot be decrypted.</b> TOKEN_ENCRYPTION_KEY has changed since they were saved, so they are treated as missing. Re-enter them (or restore the previous key).</Notice></div>}
      {item.deployment_managed && (
        <div className="mt-3"><Notice tone="run"><b>Deployment-managed.</b> This is infrastructure configuration set by whoever deploys the app; it is not editable here and its values are never shown.
          <ul className="mt-1 list-disc pl-5">{(DEPLOY_HELP[item.provider] ?? []).map((t) => <li key={t}>{t}</li>)}</ul></Notice></div>)}
      {<DependencyList item={item} />}
      {item.provider === "ga4" && <div className="mt-3"><Notice tone="run">Needs the <b>Google Analytics Admin API</b> and the <b>Analytics Data API</b> enabled in your Cloud project, the analytics.readonly scope (use “Connect with Google” here) and Viewer access to the property. GA4 data is never mixed into Ads conversion counts.</Notice></div>}
      {item.provider === "places" && <div className="mt-3"><Notice tone="run">Enable <b>Places API (New)</b> and billing in the key's Google Cloud project, and restrict the key to that API.</Notice></div>}
      {item.provider === "claude" && item.info?.usage && <p className="mt-3 text-xs text-muted">Last {item.info.usage.window_days} days: {item.info.usage.runs} runs, {item.info.usage.tokens_in.toLocaleString()} tokens in / {item.info.usage.tokens_out.toLocaleString()} out. {item.info.usage.cost_note} {item.info.independent}</p>}
      {item.provider === "crawler" && <ul className="mt-3 list-disc pl-5 text-xs text-muted">{(item.info?.guarantees ?? []).map((g: string) => <li key={g}>{g}</li>)}</ul>}
      {<ProviderFacts item={item} />}
      {<SubtestRows item={item} busy={test.isPending} canManage={canManage} run={(t) => test.mutate(t)} />}
      {item.provider === "google_ads" && !item.missing.length && <ManagerPicker canManage={canManage} />}
      {item.provider === "google_ads" && <KeywordPlannerPanel canManage={canManage} />}
      {item.provider === "ga4" && <Ga4Coverage canManage={canManage} connected={!item.missing.length} />}
      {hasFields && (
        <div className="mt-4 space-y-3 border-t border-rule pt-4">
          <div className="grid gap-3 md:grid-cols-2">
            {Object.entries(item.settings).filter(([k]) => !(item.provider === "ga4" && k === "property_id")).map(([k, f]: any) => {
              const val = settings[k] ?? f.value ?? "";
              const changed = settings[k] !== undefined && settings[k] !== (f.value ?? "");
              const options = choices[k] ?? [];
              return (
              <Field key={k} label={`${f.label}${f.required ? " *" : ""}`}
                hint={<span className="inline-flex flex-wrap items-center gap-1"><Badge tone={SOURCE_TONE[f.source] ?? "slate"}>{SOURCE_LABEL[f.source] ?? f.source}</Badge>
                  {changed && <Badge tone="amber">unsaved change</Badge>}{f.source === "missing" && f.required && <span className="text-brake">required</span>}</span>}>
                {options.length > 0 ? (
                  <Select aria-label={f.label} value={val} disabled={!canManage} onChange={(e) => setSettings({ ...settings, [k]: e.target.value })}
                    options={[{ value: "", label: "Choose…" }, ...(options.some((o) => o.value === val) || !val ? options : [{ value: val, label: `${val} (current)` }, ...options])]} />
                ) : (
                  <Input list={item.provider === "groq" && (k === "model" || k === "challenger_model") ? "groq-models" : undefined} value={val} disabled={!canManage} autoComplete="off" onChange={(e) => setSettings({ ...settings, [k]: e.target.value })} />
                )}
              </Field>); })}
            {Object.entries(item.secrets).map(([k, f]: any) => (
              <Field key={k} label={`${f.label}${f.required ? " *" : ""}`} hint={f.saved ? `${f.source === "environment" ? "Provided by the deployment (.env)" : "Saved here (encrypted)"} · ••••••••${f.fingerprint ? ` · fingerprint ${f.fingerprint}…` : ""} — leave blank to keep` : <span className="text-brake">{f.required ? "Missing — paste it, write-only: never shown after saving" : "Optional · write-only: never shown after saving"}</span>}>
                <Input type="password" autoComplete="new-password" disabled={!canManage} value={secrets[k] ?? ""} placeholder={f.saved ? "•••••••• configured" : "Paste value"} onChange={(e) => setSecrets({ ...secrets, [k]: e.target.value })} />
              </Field>
            ))}
          </div>
          {item.provider === "groq" && <datalist id="groq-models">{chatModels.map((m) => <option key={m} value={m} />)}</datalist>}
          {item.provider === "groq" && chatModels.length > 0 && <p className="text-xs text-muted">Chat models your key can use: {chatModels.join(", ")}</p>}
          {item.docs && <a className="text-xs text-fg underline" href={item.docs} target="_blank" rel="noreferrer">Official documentation</a>}
        </div>
      )}
      {canManage && (
        <div className="mt-4 flex flex-wrap items-center gap-2">
          {hasFields && <Button disabled={!dirty || save.isPending} onClick={() => save.mutate({}, { onSuccess: () => { setSecrets({}); setSettings({}); } })}>{save.isPending ? "Saving…" : "Save"}</Button>}
          {hasFields && unsaved && <><Badge tone="amber">Unsaved changes — not saved on the server yet</Badge><Button variant="ghost" onClick={() => { setSecrets({}); setSettings({}); }}>Discard</Button></>}
          {hasFields && !unsaved && save.isSuccess && <span className="text-xs text-signed">Saved. Run Test Connection to verify.</span>}
          {pickable && <Button disabled={opts.isFetching} onClick={() => setDiscover(true)}>{opts.isFetching ? "Discovering…" : item.provider === "claude" ? "Load models" : item.provider === "ga4" ? "Discover properties" : "Discover accounts & locations"}</Button>}
          {testable && <Button variant="primary" disabled={test.isPending} onClick={() => test.mutate("all")}>{test.isPending ? "Testing…" : "Test Connection"}</Button>}
          {item.oauth && <Button disabled={oauth.isPending} title="Opens Google's consent screen" onClick={() => { setOauthProblem(""); oauth.mutate({}, { onSuccess: (r: any) => { const c = checkAuthorizationUrl(r?.authorization_url); if (c.ok) window.location.assign(c.url); else setOauthProblem(c.reason); } }); }}>Connect with Google</Button>}
          {!item.readonly && d.label === "Connected" && !item.enabled && <Button onClick={() => setConfirm("enable")}>Enable in app</Button>}
          {!item.readonly && item.enabled && <Button onClick={() => setConfirm("disable")}>Disable</Button>}
          {!item.readonly && (item.status !== "NOT_CONNECTED" || Object.values(item.secrets).some((s: any) => s.saved && s.source === "saved")) && <Button variant="ghost" onClick={() => setConfirm("disconnect")}>Disconnect</Button>}
        </div>
      )}
      <div className="mt-2"><ErrorBox error={err || opts.error} /></div>
      {oauthProblem && <div className="mt-2"><Notice tone="brake"><b>Google sign-in was not started.</b> {oauthProblem} Nothing was sent to Google.</Notice></div>}
      {opts.data && !opts.data.ok && opts.data.error && <div className="mt-2"><Notice tone="hold"><b>{opts.data.error.step}:</b> {opts.data.error.detail} {opts.data.error.hint}</Notice></div>}
      {item.provider === "smtp" && canManage && <SmtpTestEmail />}
      {<StepList steps={steps} />}
      {item.last_test_at && <p className="mt-2 text-xs text-muted">Last test {dt(item.last_test_at)} — every step is a real request; nothing is marked Connected unless all required steps pass.</p>}
      <ConfirmDialog open={confirm === "enable"} title={`Enable ${item.label}?`} confirmLabel="Enable" body={item.provider === "groq" ? "The application will use Groq for AI drafting and critique. Google Ads is not touched." : "Enabling lets the app use this integration. It does not by itself allow any Google Ads write."}
        onCancel={() => setConfirm("")} onConfirm={() => enable.mutate(true, { onSettled: () => setConfirm("") })} />
      <ConfirmDialog open={confirm === "disable"} title={`Disable ${item.label}?`} confirmLabel="Disable" body={item.provider === "google_ads" ? "Google Ads features report “not configured” until you enable it again, and the operating mode returns to read-only." : "Features that need this integration report “not configured” until you enable it again. Nothing is simulated in its place."}
        onCancel={() => setConfirm("")} onConfirm={() => enable.mutate(false, { onSettled: () => setConfirm("") })} />
      <ConfirmDialog open={confirm === "disconnect"} title={`Disconnect ${item.label}?`} tone="danger" confirmLabel="Disconnect" body="Credentials saved on this page and discovered data are deleted. Values from .env are not changed."
        onCancel={() => setConfirm("")} onConfirm={() => disconnect.mutate({}, { onSettled: () => setConfirm("") })} />
      </div></div>
      </div>
    </section>
  );
}
