import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import { Button, Card, ErrorBox, Field, Input, Notice, Select, Skeleton, Stamp, Table, Textarea, dt } from "../../components/ui";
import { adminKind } from "./adminUi";
import { useAdminAction } from "./useAdminAction";

const CATEGORIES = [{ value: "low_cost", label: "Low-cost" }, { value: "balanced", label: "Balanced" }, { value: "premium", label: "Premium" }];

function ProviderKey({ provider, onDone }: { provider: string; onDone: () => void }) {
  const a = useAdminAction();
  const [key, setKey] = useState("");
  return (
    <div className="flex flex-wrap items-end gap-2">
      <Field label={`API key for ${provider}`} hint="Write-only: it is encrypted, tested with a real request and never shown again.">
        <Input type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} />
      </Field>
      <Button variant="primary" disabled={!key || !!a.busy} onClick={() => a.run("save", async () => { await api.put(`/admin/ai/providers/${provider}`, { api_key: key }); setKey(""); onDone(); })}>Save & test</Button>
      {a.error ? <div className="w-full"><ErrorBox error={a.error} /></div> : null}
    </div>
  );
}

function ModelEditor({ model, providers, onDone }: { model: any | null; providers: any[]; onDone: () => void }) {
  const a = useAdminAction();
  const plans = useQuery({ queryKey: ["admin", "plans"], queryFn: () => api.get("/admin/plans") });
  const [f, setF] = useState(() => ({
    provider_id: model?.provider_id ?? providers[0]?.id ?? "", model: model?.model ?? "", display_name: model?.display_name ?? "", category: model?.category ?? "balanced",
    description: model?.description ?? "", use_cases: (model?.use_cases ?? []).join(", "), show_model_name: model?.show_model_name ?? false,
    is_active: model?.is_active ?? true, is_challenger: model?.is_challenger ?? false, sort_order: String(model?.sort_order ?? 0),
    input_cost_per_mtok: model?.input_cost_per_mtok ?? "", output_cost_per_mtok: model?.output_cost_per_mtok ?? "", plan_ids: (model?.plan_ids ?? []) as string[],
  }));
  const set = (k: string, v: unknown) => setF({ ...f, [k]: v });
  const provider = providers.find((p) => p.id === f.provider_id);
  const discovered = useQuery({ queryKey: ["admin", "ai", "models", f.provider_id], enabled: !model && !!provider?.key_set,
    queryFn: () => api.post(`/admin/ai/providers/${f.provider_id}/discover`) });
  const save = () => a.run("save", async () => {
    const body = { ...f, use_cases: f.use_cases.split(",").map((s: string) => s.trim()).filter(Boolean), sort_order: Number(f.sort_order) || 0 };
    await (model ? api.patch(`/admin/ai/models/${model.id}`, body) : api.post("/admin/ai/models", body));
    onDone();
  });
  return (
    <Card title={model ? `Edit ${model.display_name}` : "Add a model"} actions={<Button size="sm" variant="ghost" onClick={onDone}>Close</Button>}>
      <div className="grid gap-4 md:grid-cols-3">
        {!model && <Field label="Provider"><Select value={f.provider_id} onChange={(e) => set("provider_id", e.target.value)} options={providers.map((p) => ({ value: p.id, label: p.label }))} /></Field>}
        {!model && <Field label="Provider model id" hint={discovered.data ? `${discovered.data.models.length} models listed by the provider` : "Type it, or save a key to list models"}>
          <Input list="discovered-models" value={f.model} onChange={(e) => set("model", e.target.value)} />
          <datalist id="discovered-models">{(discovered.data?.models ?? []).filter((m: any) => !m.hidden_reason).map((m: any) => <option key={m.id} value={m.id} />)}</datalist>
        </Field>}
        <Field label="Client-facing name"><Input value={f.display_name} onChange={(e) => set("display_name", e.target.value)} /></Field>
        <Field label="Category"><Select value={f.category} onChange={(e) => set("category", e.target.value)} options={CATEGORIES} /></Field>
        <Field label="Sort order"><Input type="number" value={f.sort_order} onChange={(e) => set("sort_order", e.target.value)} /></Field>
        <Field label="Input cost (USD / 1M tokens, internal)"><Input type="number" step="0.0001" min={0} value={f.input_cost_per_mtok} onChange={(e) => set("input_cost_per_mtok", e.target.value)} /></Field>
        <Field label="Output cost (USD / 1M tokens, internal)"><Input type="number" step="0.0001" min={0} value={f.output_cost_per_mtok} onChange={(e) => set("output_cost_per_mtok", e.target.value)} /></Field>
      </div>
      <div className="mt-4 grid gap-4 md:grid-cols-2">
        <Field label="Description (shown to clients)"><Textarea rows={2} value={f.description} onChange={(e) => set("description", e.target.value)} /></Field>
        <Field label="Use cases (comma separated)"><Input value={f.use_cases} onChange={(e) => set("use_cases", e.target.value)} /></Field>
      </div>
      <div className="mt-4 flex flex-wrap gap-4 text-[13px]">
        <label className="flex items-center gap-1.5"><input type="checkbox" className="accent-ink" checked={f.is_active} onChange={(e) => set("is_active", e.target.checked)} />Active</label>
        <label className="flex items-center gap-1.5"><input type="checkbox" className="accent-ink" checked={f.show_model_name} onChange={(e) => set("show_model_name", e.target.checked)} />Show the real model name to clients</label>
        <label className="flex items-center gap-1.5"><input type="checkbox" className="accent-ink" checked={f.is_challenger} onChange={(e) => set("is_challenger", e.target.checked)} />Independent reviewer (Challenger) for all workspaces</label>
      </div>
      {!f.is_challenger && (
        <div className="mt-4 text-[13px]"><span className="eyebrow">Plans with this model</span>
          <div className="mt-1 flex flex-wrap gap-3">{(plans.data?.plans ?? []).map((p: any) => (
            <label key={p.id} className="flex items-center gap-1.5"><input type="checkbox" className="accent-ink" checked={f.plan_ids.includes(p.id)}
              onChange={(e) => set("plan_ids", e.target.checked ? [...f.plan_ids, p.id] : f.plan_ids.filter((x) => x !== p.id))} />{p.name}</label>))}</div>
          <p className="mt-1 meta">Per-plan campaign and token limits for the model are set on Plans & pricing.</p>
        </div>)}
      {a.error ? <div className="mt-3"><ErrorBox error={a.error} /></div> : null}
      <div className="mt-5"><Button variant="primary" disabled={!!a.busy} onClick={save}>{a.busy ? "Saving…" : "Save model"}</Button></div>
    </Card>
  );
}

export function AdminAI() {
  const q = useQuery({ queryKey: ["admin", "ai"], queryFn: () => api.get("/admin/ai") });
  const a = useAdminAction();
  const [newProvider, setNewProvider] = useState("");
  const [editing, setEditing] = useState<any | null | undefined>(undefined);
  if (q.isLoading) return <Skeleton lines={6} />;
  if (q.error) return <ErrorBox error={q.error} />;
  const d = q.data;
  const refresh = () => q.refetch();
  return (
    <div className="space-y-4">
      <Notice tone="run">Clients never enter keys. They see each active model's name, category, description and use cases; real model ids only where enabled; never costs or providers.</Notice>
      {a.error ? <ErrorBox error={a.error} /> : null}
      <Card title="Providers">
        <Table rows={d.providers} columns={[{ key: "label", label: "Provider" },
          { key: "status", label: "Key", render: (r) => r.key_set ? <Stamp kind={adminKind(r.status)}>{r.status} · …{r.key_fingerprint.slice(-4)}</Stamp> : <Stamp kind="paused">no key</Stamp> },
          { key: "last_test_at", label: "Tested", render: (r) => dt(r.last_test_at) }, { key: "last_error", label: "Last error" },
          { key: "actions", label: "", render: (r) => <div className="flex gap-1">
            <Button size="sm" disabled={!!a.busy || !r.key_set} onClick={() => a.run(r.id, () => api.post(`/admin/ai/providers/${r.id}/test`))}>Test</Button>
            <Button size="sm" variant={r.enabled ? "ghost" : "secondary"} disabled={!!a.busy} onClick={() => a.run(r.id, () => api.put(`/admin/ai/providers/${r.provider}`, { enabled: !r.enabled }))}>{r.enabled ? "Disable" : "Enable"}</Button>
            <Button size="sm" variant="ghost" onClick={() => setNewProvider(r.provider)}>Replace key</Button></div> }]} />
        <div className="mt-4 border-t border-rule pt-4">
          {newProvider ? <ProviderKey provider={newProvider} onDone={() => { setNewProvider(""); refresh(); }} /> : (
            <div className="flex items-end gap-2">
              <Select aria-label="Add a provider" value="" onChange={(e) => setNewProvider(e.target.value)}
                options={[{ value: "", label: "Add a provider…" }, ...d.available_providers.map((p: any) => ({ value: p.provider, label: p.label }))]} />
            </div>)}
        </div>
      </Card>
      {editing !== undefined && <ModelEditor key={editing?.id ?? "new"} model={editing} providers={d.providers} onDone={() => { setEditing(undefined); refresh(); }} />}
      <Card title="Model catalogue" actions={<Button size="sm" variant="primary" disabled={!d.providers.length} onClick={() => setEditing(null)}>Add model</Button>}>
        <Table onRowClick={(r) => setEditing(r)} rows={d.models} empty="No models yet: add a provider key, then add models." columns={[
          { key: "display_name", label: "Name" }, { key: "model", label: "Provider model", render: (r) => <code className="font-mono text-xs">{r.model}</code> },
          { key: "category", label: "Category" }, { key: "plans", label: "Plans", render: (r) => r.is_challenger ? <Stamp kind="run">reviewer</Stamp> : r.plan_ids.length },
          { key: "cost", label: "Cost in/out per 1M", render: (r) => r.input_cost_per_mtok === null ? "—" : `$${r.input_cost_per_mtok} / $${r.output_cost_per_mtok}` },
          { key: "is_active", label: "Active", render: (r) => <Stamp kind={r.is_active ? "signed" : "paused"}>{r.is_active ? "active" : "off"}</Stamp> }]} />
      </Card>
    </div>
  );
}
