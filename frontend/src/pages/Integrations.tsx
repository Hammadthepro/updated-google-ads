import { useState } from "react";
import { WriteReadiness } from "../components/WriteReadiness";
import { IntegrationsOverview } from "../components/GoogleCapabilities";
import { AIRoleRows, ROLE_DOT, ROLE_LABEL, useAIRoles } from "../components/AIRoles";
import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { useAuth } from "../lib/auth";
import { useAction } from "../lib/hooks";
import { Button, cx, ErrorBox, MetricStrip, Notice, PageHeader, Spinner } from "../components/ui";
import { IntegrationCard } from "./integrations/IntegrationCard";
import { GoogleSetupChecklist } from "./integrations/GoogleSetupChecklist";
import { ModePanel } from "./integrations/ModePanel";
import { bucket, DOT_TONE, FAILURE_LABELS, LABEL_TONE } from "./integrations/shared";

export { FailureNotice, FAILURE_LABELS, StatusPills, TestFacts } from "./integrations/shared";
export { ModePanel } from "./integrations/ModePanel";

const GROUPS: [string, string][] = [["Google", "Google"], ["AI", "AI models"], ["Research", "Web search & research"], ["Website research", "Website research"], ["System", "System"]];
export default function Integrations() {
  const { can } = useAuth();
  const [params] = useSearchParams();
  const q = useQuery({ queryKey: ["integrations"], queryFn: () => api.get("/integrations") });
  const inv = [["integrations"], ["integrations-mode"], ["integrations-health"], ["integration-banner"]];
  const test = useAction((p: string) => api.post(`/integrations/${p}/test`), inv);
  const [busy, setBusy] = useState("");
  // Which providers are open. Starts with the one named in the address (#card-…, or the providers just authorised with Google).
  const [opened, setOpened] = useState<Set<string>>(() => new Set([
    ...(typeof window !== "undefined" && window.location.hash.startsWith("#card-") ? [window.location.hash.slice(6)] : []),
    ...((params.get("providers") ?? "").split(",").filter(Boolean))]));
  const toggle = (p: string) => setOpened((o) => { const n = new Set(o); n.has(p) ? n.delete(p) : n.add(p); return n; });
  const reveal = (p: string) => { setOpened((o) => new Set(o).add(p)); requestAnimationFrame(() => document.getElementById(`card-${p}`)?.scrollIntoView({ behavior: "smooth", block: "start" })); };
  const testAll = useAction(() => api.post("/integrations/test-all"), [["integrations"], ["integrations-mode"], ["integration-banner"], ["ai-roles"]]);
  const ai = useAIRoles();
  if (q.isLoading || !q.data) return <Spinner />;
  const all: any[] = q.data.integrations;
  const items = all.filter((i) => i.provider !== "keyword_planner");  // a capability of Google Ads, shown inside its card
  const roleList: any[] = ai.data?.roles ? [ai.data.roles.main, ai.data.roles.challenger] : [];
  const counts = [...items.map((i) => bucket(i.display.label)), ...roleList.map((r) => ROLE_LABEL[r.status] ?? "Not configured")]
    .reduce((a: any, l: string) => ({ ...a, [l]: (a[l] ?? 0) + 1 }), {});
  const canManage = can("integrations.manage");
  const googleOk = !!items.find((i) => i.provider === "google_ads")?.last_test_ok;
  const results: Record<string, any> = Object.fromEntries((testAll.data?.results ?? []).map((r: any) => [r.provider, r]));
  const needsAttention = (i: any) => [...FAILURE_LABELS, "Blocked by dependency", "Requires approval", "Partly connected"].includes(i.display.label);
  return (
    <div className="space-y-6">
      <PageHeader title="Integrations" subtitle="Credentials come from .env or are saved here (encrypted, write-only). Connected appears only after a real request succeeds."
        actions={canManage && <Button disabled={testAll.isPending} onClick={() => testAll.mutate({})}>{testAll.isPending ? "Testing all…" : "Test all connections"}</Button>} />
      {params.get("oauth") === "connected" && <Notice tone="signed">Google authorization saved for: {params.get("providers")}. Now run Test Connection.</Notice>}
      {params.get("oauth") === "failed" && <Notice tone="brake">Google authorization failed ({params.get("reason")}). Nothing was saved.</Notice>}
      <ErrorBox error={testAll.error} />
      <IntegrationsOverview items={all} canManage={canManage} reveal={reveal} />
      <div aria-label="Integration health">
        <MetricStrip items={["Connected", "Partly connected", "Connection failed", "Rate limited", "Configured, not tested", "Blocked by dependency", "Requires approval", "Not configured"].map((s) => ({ label: s,
          value: <span className={(counts[s] ?? 0) && s === "Connected" ? "text-signed" : (counts[s] ?? 0) && s === "Connection failed" ? "text-brake" : ""}>{counts[s] ?? 0}</span> }))} />
      </div>
      {canManage && (String(q.data.redirect_uri).includes("/api/v1/integrations/google/callback")
        ? <Notice tone="run">Google OAuth redirect URI sent to Google (source: {q.data.redirect_uri_source}) — it must be listed under “Authorised redirect URIs” of your OAuth client, character for character: <code className="break-all font-mono text-xs">{q.data.redirect_uri}</code></Notice>
        : <Notice tone="hold">GOOGLE_ADS_REDIRECT_URI points outside this app (<code className="break-all font-mono text-xs">{q.data.redirect_uri}</code>, e.g. the OAuth Playground). A refresh token obtained there works, so you do not need “Connect with Google”. To use that button, register <code>&lt;app origin&gt;/api/v1/integrations/google/callback</code> and set it as the redirect URI.</Notice>)}
      {canManage && <GoogleSetupChecklist integrationsRedirectUri={String(q.data.redirect_uri)} />}
      <div className="grid gap-8 xl:grid-cols-[208px_minmax(0,1fr)]">
        <nav aria-label="Providers" className="hidden xl:block">
          <div className="sticky top-[76px] space-y-5 text-[13px]">
            {GROUPS.map(([g, title]) => {
              const list = items.filter((i) => i.group === g);
              if (g === "AI") return (
                <div key={g}>
                  <div className="eyebrow mb-1.5 px-2">{title}</div>
                  <ul className="space-y-px">{roleList.map((r) => { const k = `ai_${r.role}`; return (
                    <li key={k}><a href={`#card-${k}`} onClick={(e) => { e.preventDefault(); reveal(k); history.replaceState(null, "", `#card-${k}`); }}
                      aria-current={opened.has(k) ? "true" : undefined}
                      className={cx("flex items-center gap-2 rounded-ctrl px-2 py-1 transition-colors", opened.has(k) ? "bg-subtle font-medium text-fg shadow-[inset_2px_0_0_theme(colors.ink.DEFAULT)]" : "text-fg hover:bg-subtle hover:text-fg")}>
                      <span aria-hidden className={cx("h-1.5 w-1.5 shrink-0 rounded-full", ROLE_DOT[r.status] ?? "bg-paused")} />
                      <span className="truncate">{r.label}</span></a></li>); })}</ul>
                </div>);
              if (!list.length) return null;
              return (
                <div key={g}>
                  <div className="eyebrow mb-1.5 px-2">{title}</div>
                  <ul className="space-y-px">{list.map((i) => (
                    <li key={i.provider}><a href={`#card-${i.provider}`} onClick={(e) => { e.preventDefault(); reveal(i.provider); history.replaceState(null, "", `#card-${i.provider}`); }}
                      aria-current={opened.has(i.provider) ? "true" : undefined}
                      className={cx("flex items-center gap-2 rounded-ctrl px-2 py-1 transition-colors", opened.has(i.provider) ? "bg-subtle font-medium text-fg shadow-[inset_2px_0_0_theme(colors.ink.DEFAULT)]" : "text-fg hover:bg-subtle hover:text-fg")}>
                      <span aria-hidden className={cx("h-1.5 w-1.5 shrink-0 rounded-full", DOT_TONE[LABEL_TONE[i.display.label] ?? "slate"] ?? "bg-paused")} />
                      <span className="truncate">{i.label}</span></a></li>))}</ul>
                </div>);
            })}
          </div>
        </nav>
        <div className="min-w-0 space-y-7">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-muted">{items.length} providers · {items.filter(needsAttention).length} need attention · open one to see its settings, checks and actions.</p>
            <div className="flex gap-1">
              <Button size="sm" variant="ghost" onClick={() => setOpened(new Set(items.map((i) => i.provider)))}>Expand all</Button>
              <Button size="sm" variant="ghost" onClick={() => setOpened(new Set())}>Collapse all</Button>
            </div>
          </div>
          <ErrorBox error={test.error} />
          {test.data && <Notice tone={test.data.connected ? "green" : "amber"}><b>{test.data.integration?.label ?? test.data.provider ?? "Connection test"}:</b> {test.data.connected ? "Connected — real request succeeded." : `Not connected — ${(test.data.steps?.find((s: any) => s.status === "FAILED")?.detail) ?? "open it for the step-by-step result"}`}</Notice>}
          {GROUPS.map(([g, title]) => {
            const list = items.filter((i) => i.group === g);
            if (g === "AI") return (
              <section key={g} aria-label={title}>
                <div className="mb-2 flex items-baseline justify-between gap-3">
                  <h2 className="font-display text-lg font-bold tracking-[-0.015em] text-fg">{title}</h2>
                  <span className="meta">{roleList.filter((r) => r.status === "CONNECTED").length} of {roleList.length} connected</span>
                </div>
                <p className="mb-2 text-xs leading-5 text-muted">The Main AI does the agent's AI work; the Challenger AI independently reviews its important outputs. Choose any supported provider and model for each. Keys are encrypted on the server and never shown again after saving.</p>
                {ai.data?.independence?.note && <div className="mb-2"><Notice tone="hold">{ai.data.independence.note}</Notice></div>}
                <ErrorBox error={ai.error} />
                {ai.data?.roles && <div className="divide-y divide-rule overflow-hidden rounded-panel border border-rule bg-sheet">
                  <AIRoleRows data={ai.data} canManage={canManage} opened={opened} toggle={toggle} />
                </div>}
              </section>);
            if (!list.length) return null;
            return (
              <section key={g} aria-label={title}>
                <div className="mb-2 flex items-baseline justify-between gap-3">
                  <h2 className="font-display text-lg font-bold tracking-[-0.015em] text-fg">{title}</h2>
                  <span className="meta">{list.filter((i) => i.display.label === "Connected").length} of {list.length} connected</span>
                </div>
                {g === "System" && <p className="mb-2 text-xs leading-5 text-muted">System integrations are managed by a Super Admin. Items marked <b>Deployment-managed</b> are set by whoever deploys the application (they hold infrastructure secrets) and are never editable here.</p>}
                <div className="divide-y divide-rule overflow-hidden rounded-panel border border-rule bg-sheet">
                  {list.map((i) => <IntegrationCard key={i.provider} item={i} canManage={canManage} resultOf={results[i.provider]} open={opened.has(i.provider)} onToggle={() => toggle(i.provider)}
                    quickTest={{ busy: test.isPending ? busy : null, run: (p) => { setBusy(p); test.mutate(p); } }} />)}
                </div>
              </section>);
          })}
        </div>
      </div>
      <ModePanel mode={q.data.mode} canManage={canManage} googleOk={googleOk} />
      <WriteReadiness />
    </div>
  );
}
