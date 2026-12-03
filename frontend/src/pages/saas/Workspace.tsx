import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../../api/client";
import { GoogleConnections, useGoogleStatus } from "../../components/saas/GoogleConnections";
import { limitText } from "../../components/saas/PlanCards";
import { Badge, Button, Card, ErrorBox, MetricStrip, Notice, PageHeader, Skeleton, cx, dt } from "../../components/ui";
import { useAuth } from "../../lib/auth";
import { BRAND, Lockup } from "../../components/brand/Brand";

// ------------------------------------------------------------------------------------------------ model picker
type ModelRow = { id: string; name: string; category: string; category_label: string; model_name: string | null; description: string;
  use_cases: string[]; campaign_limit: number | null; campaigns_used?: number; campaigns_remaining?: number | null; available_on?: string[] };
type ModelsView = { platform: boolean; models: ModelRow[]; locked_models: ModelRow[]; selected_model_id: string | null; can_select: boolean };

const CATEGORY_TONE: Record<string, string> = { low_cost: "paused", balanced: "run", premium: "draft" };

export function ModelPicker({ compact }: { compact?: boolean }) {
  const qc = useQueryClient();
  const q = useQuery<ModelsView>({ queryKey: ["models"], queryFn: () => api.get("/models") });
  const [busy, setBusy] = useState("");
  const [error, setError] = useState<unknown>(null);
  if (q.isLoading) return <Skeleton lines={3} />;
  if (q.error) return <ErrorBox error={q.error} />;
  const v = q.data!;
  if (v.platform) return <Notice tone="run">The platform workspace uses the company AI roles configured on the Integrations page.</Notice>;
  if (!v.models.length) return <Notice tone="hold">No AI model is available on your plan yet. Contact support.</Notice>;
  const choose = async (id: string) => {
    setBusy(id);
    setError(null);
    try { await api.post("/models/select", { model_id: id }); await qc.invalidateQueries({ queryKey: ["models"] }); qc.invalidateQueries({ queryKey: ["usage"] }); }
    catch (e) { setError(e); } finally { setBusy(""); }
  };
  return (
    <div className="space-y-3">
      <div className={cx("grid gap-3", compact ? "sm:grid-cols-2" : "md:grid-cols-2 xl:grid-cols-3")}>
        {v.models.map((m) => {
          const on = m.id === v.selected_model_id;
          return (
            <div key={m.id} className={cx("rounded-panel border bg-sheet p-4", on ? "border-fg ring-1 ring-fg" : "border-rule")}>
              <div className="flex items-center justify-between gap-2">
                <span className="font-display text-[15px] font-bold tracking-[-0.02em] text-fg">{m.name}</span><Badge tone={CATEGORY_TONE[m.category] ?? "slate"}>{m.category_label}</Badge>
              </div>
              {m.model_name && <div className="meta mt-0.5">{m.model_name}</div>}
              {m.description && <p className="mt-2 text-[13px] text-fg">{m.description}</p>}
              {m.use_cases.length > 0 && <p className="mt-1 text-xs text-muted">Good for: {m.use_cases.join(", ")}</p>}
              <div className="mt-3 flex items-center justify-between text-xs text-muted">
                <span>{m.campaign_limit === null ? "Uses your plan's campaign allowance" : `${m.campaigns_used ?? 0} of ${m.campaign_limit} campaign builds used`}</span>
                {on ? <Badge tone="signed">Selected</Badge> : v.can_select &&
                  <Button size="sm" variant="secondary" disabled={!!busy} onClick={() => choose(m.id)}>{busy === m.id ? "Selecting…" : "Use this model"}</Button>}
              </div>
            </div>);
        })}
      </div>
      {v.locked_models.length > 0 && (
        <div className="text-xs text-muted">More models on other plans: {v.locked_models.map((m) => `${m.name} (${m.category_label}${m.available_on?.length ? ` · ${m.available_on.join(", ")}` : ""})`).join("; ")}.
          {" "}<Link to="/billing" className="font-medium text-fg underline underline-offset-2">Upgrade</Link></div>)}
      {error ? <ErrorBox error={error} /> : null}
    </div>
  );
}

// ------------------------------------------------------------------------------------------------ usage
type Metric = { used: number; limit: number | null; remaining: number | null; extra: number };
type UsageView = { plan: { name: string } | null; status: string; unlimited: boolean;
  usage: { period: string; period_start: string; period_end: string; metrics: Record<string, Metric>; rate_per_minute: number | null } };

const METRIC_LABEL: Record<string, string> = { campaigns: "Campaign builds", ai_runs: "AI runs", tokens: "AI tokens" };

function Meter({ label, m }: { label: string; m: Metric }) {
  const pct = m.limit ? Math.min(100, Math.round((m.used / m.limit) * 100)) : 0;
  return (
    <div>
      <div className="flex items-baseline justify-between text-[13px]"><span className="font-medium text-fg">{label}</span>
        <span className="num text-xs text-muted">{m.used.toLocaleString()} / {m.limit === null ? "unlimited" : m.limit.toLocaleString()}</span></div>
      <div className="mt-1.5 h-1.5 overflow-hidden rounded-stamp bg-subtle-2" role="meter" aria-valuenow={m.used} aria-valuemin={0} aria-valuemax={m.limit ?? undefined} aria-label={label}>
        <div className={cx("h-full rounded-stamp", m.limit !== null && m.used > m.limit ? "bg-brake" : pct >= 80 ? "bg-hold" : "bg-ink")} style={{ width: `${m.limit === null ? 0 : pct}%` }} />
      </div>
      <div className="meta mt-1">{m.remaining === null ? "No limit on your plan" : `${m.remaining.toLocaleString()} left`}{m.extra ? ` · includes ${m.extra.toLocaleString()} extra purchased` : ""}</div>
    </div>
  );
}

export function UsagePanel() {
  const q = useQuery<UsageView>({ queryKey: ["usage"], queryFn: () => api.get("/account/usage") });
  if (q.isLoading) return <Skeleton lines={3} />;
  if (q.error) return <ErrorBox error={q.error} />;
  const u = q.data!;
  if (u.unlimited) return <Notice tone="run">The platform workspace has no plan limits.</Notice>;
  return (
    <div className="space-y-4">
      <MetricStrip items={[{ label: "Plan", value: u.plan?.name ?? "No plan", sub: `${dt(u.usage.period_start)} – ${dt(u.usage.period_end)}` },
        ...Object.entries(u.usage.metrics).map(([k, m]) => ({ label: METRIC_LABEL[k] ?? k, value: m.used.toLocaleString(), sub: m.limit === null ? "unlimited" : `of ${m.limit.toLocaleString()}` }))]} />
      {Object.entries(u.usage.metrics).map(([k, m]) => <Meter key={k} label={METRIC_LABEL[k] ?? k} m={m} />)}
      {u.usage.rate_per_minute ? <div className="meta">Up to {limitText(u.usage.rate_per_minute, "AI requests")} per minute.</div> : null}
    </div>
  );
}

export function ModelsAndUsage() {
  return (
    <div className="space-y-6">
      <PageHeader title="AI model & usage" subtitle="Choose the AI model that drafts your campaigns and see what is left of your plan this period." />
      <Card title="Usage this period"><UsagePanel /></Card>
      <Card title="AI model" description="The independent reviewer model is managed by the platform."><ModelPicker /></Card>
    </div>
  );
}

// ------------------------------------------------------------------------------------------------ Google integrations page
export function GoogleIntegrationsPage() {
  const [params] = useSearchParams();
  const { can } = useAuth();
  const oauth = params.get("oauth");
  return (
    <div className="space-y-6">
      <PageHeader title="Google connections" subtitle="Connect your own Google Ads, Analytics 4 and Search Console. Each is optional and can be changed any time." />
      {oauth === "connected" && <Notice tone="signed">Connected. Now choose which {params.get("provider") === "google_ads" ? "account" : params.get("provider") === "ga4" ? "property" : "site"} to use.</Notice>}
      {oauth === "failed" && <Notice tone="brake">The Google connection did not complete: {params.get("reason") || "unknown reason"}.</Notice>}
      <Card><GoogleConnections canManage={can("google.connect")} /></Card>
    </div>
  );
}

// ------------------------------------------------------------------------------------------------ onboarding wizard
export function GetStarted() {
  const { me, can, refresh } = useAuth();
  const nav = useNavigate();
  const [params] = useSearchParams();
  const [step, setStep] = useState(params.get("oauth") ? 1 : 0);
  const [error, setError] = useState<unknown>(null);
  const google = useGoogleStatus();
  const allReady = !!google.data?.products.length && google.data.products.every((x) => x.connected && x.selected);
  const finish = async (skip: boolean) => {
    try { await api.post("/account/onboarding", skip ? { skip: true } : { complete: true }); await refresh(); nav("/", { replace: true }); } catch (e) { setError(e); }
  };
  const steps = ["Welcome", "Connect Google", "Choose your AI model"];
  return (
    <div className="min-h-screen bg-paper">
      <header className="border-b border-rule bg-sheet">
        <div className="mx-auto flex h-14 max-w-3xl items-center justify-between px-6">
          <Lockup size="sm" />
          <span className="meta hidden sm:inline">{BRAND.tagline}</span>
        </div>
      </header>
      <div className="mx-auto max-w-3xl space-y-6 px-6 py-10">
        <div>
          <span className="eyebrow">Onboarding</span>
          <h1 className="mt-2 font-display text-h1 font-bold tracking-[-0.03em] text-fg">Set up your workspace</h1>
          <ol className="mt-3 flex flex-wrap gap-4 text-xs">{steps.map((s, i) => (
            <li key={s} className={cx("flex items-center gap-1.5", i === step ? "font-medium text-fg" : "text-muted")}>
              <span className={cx("flex h-5 w-5 items-center justify-center rounded-stamp font-mono text-2xs", i <= step ? "bg-ink text-ink-fg" : "bg-subtle-2 text-muted")}>{i + 1}</span>{s}</li>))}</ol>
        </div>
        {step === 0 && (
          <Card title={`Welcome${me?.user.name ? `, ${me.user.name.split(" ")[0]}` : ""}`}>
            <p className="text-[13px] text-fg">Your workspace <b>{me?.workspace.name}</b> is on the <b>{me?.plan?.name ?? "free"}</b> plan. In two short steps you can connect
              your Google products and pick the AI model. Both are optional; you can do them later from the sidebar.</p>
            <div className="mt-4 flex gap-2"><Button variant="primary" onClick={() => setStep(1)}>Get started</Button><Button variant="ghost" onClick={() => finish(true)}>Skip setup</Button></div>
          </Card>)}
        {step === 1 && (
          <Card title="Connect Google (optional)" description={allReady ? "Everything from your Google sign-in is connected and selected." : "Connect Google once for Google Ads, Analytics and Search Console, or only the products you want the agent to use."}>
            {params.get("oauth") === "failed" && <div className="mb-3"><Notice tone="brake">The Google connection did not complete: {params.get("reason")}</Notice></div>}
            <GoogleConnections canManage={can("google.connect")} />
            <div className="mt-4 flex gap-2"><Button variant="primary" onClick={() => setStep(2)}>Continue</Button>{!allReady && <Button variant="ghost" onClick={() => setStep(2)}>Do this later</Button>}</div>
          </Card>)}
        {step === 2 && (
          <Card title="Choose your AI model">
            <ModelPicker compact />
            <div className="mt-4 flex gap-2"><Button variant="primary" onClick={() => finish(false)}>Finish</Button><Button variant="ghost" onClick={() => setStep(1)}>Back</Button></div>
          </Card>)}
        {error ? <ErrorBox error={error} /> : null}
      </div>
    </div>
  );
}
