import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import { cents } from "../../components/saas/PlanCards";
import { Button, Card, ErrorBox, Field, Input, Select, Skeleton, Stamp, Table, Textarea } from "../../components/ui";
import { numOrNull, useAdminAction } from "./useAdminAction";

const FEATURES = ["basic_reporting", "advanced_reporting", "advanced_monitoring", "optimization", "priority_processing"];
const LIMITS: [string, string][] = [["campaigns", "Campaign builds"], ["ai_runs", "AI runs"], ["tokens", "AI tokens"], ["rate_per_minute", "AI requests / minute"]];
const str = (v: unknown) => (v === null || v === undefined ? "" : String(v));

function PlanEditor({ plan, models, onDone }: { plan: any | null; models: any[]; onDone: () => void }) {
  const a = useAdminAction();
  const [f, setF] = useState(() => ({
    code: plan?.code ?? "", name: plan?.name ?? "", description: plan?.description ?? "", highlights: (plan?.highlights ?? []).join("\n"),
    is_active: plan?.is_active ?? true, is_public: plan?.is_public ?? true, is_free: plan?.is_free ?? false, sort_order: str(plan?.sort_order ?? 0),
    currency: plan?.currency ?? "USD", price_monthly: str((plan?.price_monthly_cents ?? 0) / 100), price_yearly: str((plan?.price_yearly_cents ?? 0) / 100),
    creem_product_monthly: plan?.creem_product_monthly ?? "", creem_product_yearly: plan?.creem_product_yearly ?? "", trial_days: str(plan?.trial_days ?? 0),
    usage_period: plan?.usage_period ?? "month",
    limits: Object.fromEntries(LIMITS.map(([k]) => [k, str(plan?.limits?.[k])])) as Record<string, string>,
    features: Object.fromEntries(FEATURES.map((k) => [k, !!plan?.features?.[k]])) as Record<string, boolean>,
    access: Object.fromEntries((plan?.model_access ?? []).map((m: any) => [m.model_id, { campaign_limit: str(m.campaign_limit), token_limit: str(m.token_limit) }])) as
      Record<string, { campaign_limit: string; token_limit: string }>,
  }));
  const set = (k: string, v: unknown) => setF({ ...f, [k]: v });
  const save = () => a.run("save", async () => {
    const body = {
      ...(plan ? {} : { code: f.code }), name: f.name, description: f.description, highlights: f.highlights.split("\n").map((s: string) => s.trim()).filter(Boolean),
      is_active: f.is_active, is_public: f.is_public, is_free: f.is_free, sort_order: Number(f.sort_order) || 0, currency: f.currency.toUpperCase(),
      price_monthly_cents: Math.round(Number(f.price_monthly) * 100) || 0, price_yearly_cents: Math.round(Number(f.price_yearly) * 100) || 0,
      creem_product_monthly: f.creem_product_monthly.trim(), creem_product_yearly: f.creem_product_yearly.trim(), trial_days: Number(f.trial_days) || 0,
      usage_period: f.usage_period, limits: Object.fromEntries(Object.entries(f.limits).map(([k, v]) => [k, numOrNull(v)])), features: f.features,
      model_access: Object.entries(f.access).map(([model_id, v]) => ({ model_id, campaign_limit: numOrNull(v.campaign_limit), token_limit: numOrNull(v.token_limit) })),
    };
    await (plan ? api.patch(`/admin/plans/${plan.id}`, body) : api.post("/admin/plans", body));
    onDone();
  });
  return (
    <Card title={plan ? `Edit ${plan.name}` : "New plan"} actions={<Button size="sm" variant="ghost" onClick={onDone}>Close</Button>}>
      <div className="grid gap-4 md:grid-cols-3">
        {!plan && <Field label="Code (permanent)"><Input value={f.code} onChange={(e) => set("code", e.target.value)} /></Field>}
        <Field label="Name"><Input value={f.name} onChange={(e) => set("name", e.target.value)} /></Field>
        <Field label="Sort order"><Input type="number" value={f.sort_order} onChange={(e) => set("sort_order", e.target.value)} /></Field>
        <Field label="Currency"><Input value={f.currency} maxLength={3} onChange={(e) => set("currency", e.target.value)} /></Field>
        <Field label="Monthly price"><Input type="number" min={0} step="0.01" value={f.price_monthly} onChange={(e) => set("price_monthly", e.target.value)} /></Field>
        <Field label="Yearly price"><Input type="number" min={0} step="0.01" value={f.price_yearly} onChange={(e) => set("price_yearly", e.target.value)} /></Field>
        <Field label="Creem product (monthly)" hint="prod_… from the Creem dashboard; blank = not purchasable"><Input value={f.creem_product_monthly} onChange={(e) => set("creem_product_monthly", e.target.value)} /></Field>
        <Field label="Creem product (yearly)"><Input value={f.creem_product_yearly} onChange={(e) => set("creem_product_yearly", e.target.value)} /></Field>
        <Field label="Trial days" hint="Must match the trial on the Creem product"><Input type="number" min={0} value={f.trial_days} onChange={(e) => set("trial_days", e.target.value)} /></Field>
        <Field label="Usage resets every"><Select value={f.usage_period} onChange={(e) => set("usage_period", e.target.value)} options={[{ value: "month", label: "Month" }, { value: "year", label: "Year" }]} /></Field>
      </div>
      <div className="mt-4 grid gap-4 md:grid-cols-2">
        <Field label="Description"><Textarea rows={2} value={f.description} onChange={(e) => set("description", e.target.value)} /></Field>
        <Field label="Highlights (one per line)"><Textarea rows={3} value={f.highlights} onChange={(e) => set("highlights", e.target.value)} /></Field>
      </div>
      <div className="mt-4 flex flex-wrap gap-4 text-[13px]">
        {(["is_active", "is_public", "is_free"] as const).map((k) => (
          <label key={k} className="flex items-center gap-1.5"><input type="checkbox" className="accent-ink" checked={f[k]} onChange={(e) => set(k, e.target.checked)} />{{ is_active: "Active", is_public: "On the pricing page", is_free: "Free plan (new workspaces start here)" }[k]}</label>))}
      </div>
      <h4 className="mt-5 eyebrow">Limits per period (blank = unlimited)</h4>
      <div className="mt-1 grid gap-3 md:grid-cols-4">{LIMITS.map(([k, label]) => (
        <Field key={k} label={label}><Input type="number" min={0} value={f.limits[k]} onChange={(e) => set("limits", { ...f.limits, [k]: e.target.value })} /></Field>))}</div>
      <h4 className="mt-5 eyebrow">Features</h4>
      <div className="mt-1 flex flex-wrap gap-4 text-[13px]">{FEATURES.map((k) => (
        <label key={k} className="flex items-center gap-1.5"><input type="checkbox" className="accent-ink" checked={f.features[k]} onChange={(e) => set("features", { ...f.features, [k]: e.target.checked })} />{k.replace(/_/g, " ")}</label>))}</div>
      <h4 className="mt-5 eyebrow">AI models on this plan (per-model limits optional)</h4>
      <ul className="mt-1 space-y-1.5">{models.filter((m) => !m.is_challenger).map((m) => {
        const on = m.id in f.access;
        return (
          <li key={m.id} className="flex flex-wrap items-center gap-3 text-[13px]">
            <label className="flex w-64 items-center gap-1.5"><input type="checkbox" className="accent-ink" checked={on} onChange={(e) => {
              const next = { ...f.access };
              if (e.target.checked) next[m.id] = { campaign_limit: "", token_limit: "" }; else delete next[m.id];
              set("access", next);
            }} />{m.display_name} <Stamp kind="paused">{m.category}</Stamp></label>
            {on && <><Input aria-label="Campaign limit" placeholder="Campaign limit" type="number" min={0} value={f.access[m.id].campaign_limit}
              onChange={(e) => set("access", { ...f.access, [m.id]: { ...f.access[m.id], campaign_limit: e.target.value } })} />
              <Input aria-label="Token limit" placeholder="Token limit" type="number" min={0} value={f.access[m.id].token_limit}
                onChange={(e) => set("access", { ...f.access, [m.id]: { ...f.access[m.id], token_limit: e.target.value } })} /></>}
          </li>);
      })}</ul>
      {a.error ? <div className="mt-3"><ErrorBox error={a.error} /></div> : null}
      <div className="mt-5"><Button variant="primary" disabled={!!a.busy} onClick={save}>{a.busy ? "Saving…" : "Save plan"}</Button></div>
    </Card>
  );
}

function CreditPacks() {
  const q = useQuery({ queryKey: ["admin", "credit-packs"], queryFn: () => api.get("/admin/credit-packs") });
  const a = useAdminAction();
  const [n, setN] = useState({ code: "", name: "", metric: "campaigns", amount: "", price: "", creem_product_id: "" });
  return (
    <Card title="Extra usage packs">
      <Table rows={q.data?.credit_packs ?? []} columns={[{ key: "name", label: "Pack" }, { key: "metric", label: "Adds" }, { key: "amount", label: "Amount" },
        { key: "price", label: "Price", render: (r) => cents(r.price_cents, r.currency) }, { key: "creem_product_id", label: "Creem product" },
        { key: "is_active", label: "", render: (r) => <Button size="sm" variant="ghost" onClick={() => a.run(r.id, () => api.patch(`/admin/credit-packs/${r.id}`, { is_active: !r.is_active }))}>{r.is_active ? "Disable" : "Enable"}</Button> }]} />
      <div className="mt-4 flex flex-wrap items-end gap-2 border-t border-rule pt-4">
        <Input placeholder="code" value={n.code} onChange={(e) => setN({ ...n, code: e.target.value })} />
        <Input placeholder="Name" value={n.name} onChange={(e) => setN({ ...n, name: e.target.value })} />
        <Select value={n.metric} onChange={(e) => setN({ ...n, metric: e.target.value })} options={["campaigns", "ai_runs", "tokens"].map((m) => ({ value: m, label: m }))} />
        <Input placeholder="Amount" type="number" value={n.amount} onChange={(e) => setN({ ...n, amount: e.target.value })} />
        <Input placeholder="Price" type="number" step="0.01" value={n.price} onChange={(e) => setN({ ...n, price: e.target.value })} />
        <Input placeholder="Creem product id" value={n.creem_product_id} onChange={(e) => setN({ ...n, creem_product_id: e.target.value })} />
        <Button disabled={!!a.busy} onClick={() => a.run("new", () => api.post("/admin/credit-packs", { code: n.code, name: n.name, metric: n.metric, amount: Number(n.amount),
          price_cents: Math.round(Number(n.price) * 100), creem_product_id: n.creem_product_id }))}>Add pack</Button>
      </div>
      {a.error ? <div className="mt-3"><ErrorBox error={a.error} /></div> : null}
    </Card>
  );
}

export function AdminPlans() {
  const plans = useQuery({ queryKey: ["admin", "plans"], queryFn: () => api.get("/admin/plans") });
  const ai = useQuery({ queryKey: ["admin", "ai"], queryFn: () => api.get("/admin/ai") });
  const [editing, setEditing] = useState<any | null | undefined>(undefined);
  if (plans.isLoading) return <Skeleton lines={6} />;
  if (plans.error) return <ErrorBox error={plans.error} />;
  return (
    <div className="space-y-4">
      {editing !== undefined && <PlanEditor key={editing?.id ?? "new"} plan={editing} models={ai.data?.models ?? []} onDone={() => setEditing(undefined)} />}
      <Card title="Plans" actions={<Button size="sm" variant="primary" onClick={() => setEditing(null)}>New plan</Button>}>
        <Table onRowClick={(r) => setEditing(r)} rows={plans.data.plans} columns={[
          { key: "name", label: "Plan" }, { key: "monthly", label: "Monthly", render: (r) => r.is_free ? "Free" : cents(r.price_monthly_cents, r.currency) },
          { key: "yearly", label: "Yearly", render: (r) => r.is_free ? "—" : cents(r.price_yearly_cents, r.currency) },
          { key: "campaigns", label: "Campaigns", render: (r) => r.limits.campaigns ?? "∞" }, { key: "models", label: "Models", render: (r) => r.model_access.length },
          { key: "buyable", label: "Purchasable", render: (r) => r.is_free ? "—" : `${r.purchasable.month ? "M" : "–"}/${r.purchasable.year ? "Y" : "–"}` },
          { key: "state", label: "", render: (r) => <>{!r.is_active && <Stamp kind="paused">inactive</Stamp>}{!r.is_public && <Stamp kind="draft">hidden</Stamp>}</> }]} />
      </Card>
      <CreditPacks />
    </div>
  );
}
