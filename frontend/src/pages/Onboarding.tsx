import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { useAction } from "../lib/hooks";
import { Badge, Button, Card, cx, ErrorBox, Field, Input, Notice, PageHeader, Select, Spinner } from "../components/ui";

const LIST_FIELDS = ["services", "selling_points", "service_areas"];
const STATUS: Record<string, [string, string]> = {
  verified: ["Verified", "green"], needs_verification: ["Needs verification", "amber"], not_found: ["Not found", "slate"],
};

function StatusPill({ status }: { status: string }) {
  const [label, tone] = STATUS[status] ?? STATUS.not_found;
  return <Badge tone={tone}>{label}</Badge>;
}

/** Where a value comes from: what the website states, an independent confirmation, an inference, the team, or nothing found. */
const PROVENANCE: Record<string, [string, string]> = {
  website_states: ["Website states", "slate"], independently_verified: ["Independently verified", "green"], inferred: ["Inference", "amber"],
  entered_by_team: ["Entered by the team", "blue"], not_found: ["Not found", "slate"], mixed: ["Mixed sources", "slate"],
};
function ProvenancePill({ p }: { p?: string }) {
  if (!p) return null;
  const [label, tone] = PROVENANCE[p] ?? [p, "slate"];
  return <Badge tone={tone}>{label}</Badge>;
}

/** The human-review summary: the detected business model with its evidence, then one line per topic with its provenance. */
function ReviewSummary({ intel }: { intel: any }) {
  const bm = intel?.business_model;
  const lines: any[] = intel?.review_summary ?? [];
  if (!bm && lines.length === 0) return null;
  return (
    <Card title="Review summary">
      {bm?.model && <p className="mb-2 text-sm text-slate-800"><b>{bm.label}</b> <Badge tone="amber">Inference · {Math.round(bm.confidence * 100)}%</Badge>
        <span className="block text-xs text-slate-500">Primary conversion: {bm.primary_conversion}. Signals: {bm.evidence}.</span></p>}
      <ul className="space-y-1.5 text-sm" aria-label="Review summary">
        {lines.filter((l) => l.topic !== "Business model").map((l) => (
          <li key={l.topic} className="flex flex-col gap-1 sm:flex-row sm:items-start sm:gap-2">
            <span className="w-36 shrink-0 font-medium text-slate-700">{l.topic}</span>
            <ProvenancePill p={l.provenance} />
            <span className="text-slate-700">{l.text}</span>
          </li>))}
      </ul>
    </Card>);
}

/** E-commerce details: products with price and source, collections, store paths (read only), policies and shipping regions. */
function StoreDetails({ intel }: { intel: any }) {
  const prods: any[] = intel?.products ?? [], cols: any[] = intel?.collections ?? [], shop = intel?.commerce ?? {};
  if (prods.length === 0 && cols.length === 0) return null;
  const money = (v: number | null, c: string) => (typeof v === "number" ? `${c === "USD" || !c ? "$" : c + " "}${v.toFixed(2)}` : "—");
  return (
    <Card title={`Store: ${prods.length} product(s), ${cols.length} collection(s)`}>
      <div className="space-y-3 text-sm">
        {cols.length > 0 && <div><span className="text-xs font-semibold text-slate-700">Collections</span>
          <ul className="mt-1 flex flex-wrap gap-1.5">{cols.map((c) => <li key={c.url}><a className="text-xs text-brand-700 hover:underline" href={c.url} target="_blank" rel="noreferrer">{c.name}</a></li>)}</ul></div>}
        {prods.length > 0 && <div className="overflow-x-auto"><table className="w-full min-w-[480px] text-left text-xs" aria-label="Products">
          <thead className="text-slate-500"><tr><th className="py-1">Product</th><th className="text-right">Price</th><th>Evidence</th></tr></thead>
          <tbody className="divide-y divide-slate-100">{prods.map((p) => <tr key={p.url + p.name}><td className="py-1"><a className="text-brand-700 hover:underline" href={p.url} target="_blank" rel="noreferrer">{p.name}</a>
            {p.description && <span className="block text-2xs text-slate-500">{p.description}</span>}</td>
            <td className="text-right">{money(p.price, p.currency)}</td><td className="text-slate-500">{p.evidence} · {Math.round(p.confidence * 100)}%</td></tr>)}</tbody></table></div>}
        {Object.keys(shop.paths ?? {}).length > 0 && <p className="text-xs text-slate-600"><b>Store paths (read only, nothing bought or submitted):</b> {Object.entries(shop.paths).map(([k, v]: any) => `${k} ${new URL(v.url).pathname}`).join(" · ")}</p>}
        {(shop.policies ?? []).length > 0 && <ul className="space-y-1 text-xs" aria-label="Policies">{shop.policies.map((p: any) => <li key={p.kind}><Badge tone="slate">{p.kind}</Badge>{" "}
          <a className="text-brand-700 hover:underline" href={p.url} target="_blank" rel="noreferrer">{p.label || p.url}</a>{p.read ? (p.summary ? ` — ${p.summary}` : "") : " — linked, not read"}</li>)}</ul>}
        <p className="text-xs text-slate-600"><b>Shipping regions:</b> {(shop.shipping_regions ?? []).length > 0
          ? shop.shipping_regions.map((r: any) => (r.excluded ? `not ${r.region}` : r.region)).join(", ") + " (as stated on the website)"
          : "not stated on the pages read — confirm before choosing campaign locations."}</p>
      </div>
    </Card>);
}

function Source({ r }: { r: any }) {
  if (!r?.source) return null;
  return (
    <span className="text-2xs text-slate-500">
      {r.source_url ? <a className="text-brand-700 hover:underline" href={r.source_url} target="_blank" rel="noreferrer">{r.source}</a> : r.source}
    </span>
  );
}

/** One list field (services, selling points, service areas): each item with its own source and status; remove or add items. */
function ListEditor({ label, items, onChange }: { label: string; items: any[]; onChange: (values: string[]) => void }) {
  const [add, setAdd] = useState("");
  const values = items.map((i) => i.value);
  return (
    <div className="space-y-2">
      <ul className="flex flex-wrap gap-1.5" aria-label={label}>
        {items.map((i) => (
          <li key={i.value} className="flex items-center gap-1.5 rounded-md border border-slate-200 bg-white px-2 py-1 text-xs">
            <span className="text-slate-900">{i.value}</span>
            {(i.group || i.kind || i.type) && <span className="text-2xs text-slate-500">{i.group ?? (i.kind ? String(i.kind).replace(/_/g, " ") : `${i.type}${i.role ? ` · ${String(i.role).replace(/_/g, " ")}` : ""}`)}</span>}
            <StatusPill status={i.status} />
            {i.provenance === "inferred" && <Badge tone="amber">Inference</Badge>}
            <span className="max-w-[200px] truncate text-2xs text-slate-400" title={i.source}>{i.source}</span>
            <button type="button" aria-label={`Remove ${i.value}`} className="ml-0.5 text-slate-400 hover:text-red-600" onClick={() => onChange(values.filter((v) => v !== i.value))}>×</button>
          </li>))}
        {items.length === 0 && <li className="text-xs text-slate-400">None found.</li>}
      </ul>
      <div className="flex gap-2">
        <Input aria-label={`Add to ${label}`} value={add} placeholder="Add…" onChange={(e) => setAdd(e.target.value)} className="max-w-xs"
          onKeyDown={(e) => { if (e.key === "Enter" && add.trim()) { e.preventDefault(); onChange([...values, add.trim()]); setAdd(""); } }} />
        <Button size="sm" disabled={!add.trim()} onClick={() => { onChange([...values, add.trim()]); setAdd(""); }}>Add</Button>
      </div>
    </div>
  );
}

/** What the research found but did not propose: rejected menu items, all classified claims, conflicts, other places and forms. */
function ResearchDetails({ intel }: { intel: any }) {
  if (!intel) return null;
  const otherPlaces = (intel.geography ?? []).filter((g: any) => !["business_location", "service_area"].includes(g.role) || !["city", "zip", "neighborhood"].includes(g.type));
  return (
    <Card title="What the research found but did not propose">
      <div className="space-y-3 text-sm">
        {intel.conflicts?.length > 0 && <Notice tone="amber"><b>Contradictions on the website:</b> {intel.conflicts.map((c: any) => c.message).join(" ")}</Notice>}
        <details><summary className="cursor-pointer text-slate-700">Other places mentioned ({otherPlaces.length}) — not proposed as campaign targets</summary>
          <ul className="mt-2 flex flex-wrap gap-1.5">{otherPlaces.map((g: any) => <li key={g.key}><Badge tone="slate">{g.label} · {g.type} · {String(g.role).replace(/_/g, " ")}</Badge></li>)}</ul></details>
        <details><summary className="cursor-pointer text-slate-700">Menu items not treated as services ({intel.rejected_services?.length ?? 0})</summary>
          <ul className="mt-2 flex flex-wrap gap-1.5">{(intel.rejected_services ?? []).map((r: any) => <li key={r.label}><Badge tone="slate">{r.label} — {r.reason}</Badge></li>)}</ul></details>
        <details><summary className="cursor-pointer text-slate-700">All claims found ({intel.claims?.length ?? 0}) — none is independently verified</summary>
          <ul className="mt-2 space-y-1">{(intel.claims ?? []).map((c: any) => <li key={c.text} className="text-xs"><Badge tone={c.verification === "unverified_claim" ? "amber" : "slate"}>{String(c.kind).replace(/_/g, " ")}</Badge> {c.text}</li>)}</ul></details>
        <details><summary className="cursor-pointer text-slate-700">Forms found ({intel.forms?.length ?? 0}) — never submitted</summary>
          <ul className="mt-2 space-y-1 text-xs">{(intel.forms ?? []).map((f: any, i: number) => <li key={i}><Badge tone={f.is_conversion ? "green" : "slate"}>{f.type_label ?? f.purpose} · {Math.round(f.confidence * 100)}%</Badge> {f.page} ({f.fields.join(", ")}){f.also_on ? ` · also on ${f.also_on} other page(s)` : ""}</li>)}</ul></details>
      </div>
    </Card>);
}

/** Website-first onboarding: one field (the website), research, then a review where every field is editable with its source and status. */
export function Onboarding() {
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const qc = useQueryClient();
  const id = params.get("id") ?? "";
  const [website, setWebsite] = useState("");
  const [draft, setDraft] = useState<Record<string, any>>({});
  const [mode, setMode] = useState("AREAS");
  const [weekly, setWeekly] = useState("");
  const [onlyAttention, setOnlyAttention] = useState(false);
  const start = useAction((w: string) => api.post<any>("/onboarding", { website: w }), []);
  const q = useQuery<any>({ queryKey: ["onboarding", id], enabled: !!id, queryFn: () => api.get(`/onboarding/${id}`),
    refetchInterval: (x: any) => (x.state.data?.status === "RESEARCHING" ? 1500 : false) });
  const save = useAction((fields: any) => api.put<any>(`/onboarding/${id}/fields`, { fields }), []);
  const confirm = useAction((body: any) => api.post<any>(`/onboarding/${id}/confirm`, body), []);
  useEffect(() => { setDraft({}); }, [id]);
  const s = q.data;
  const fieldErrors: Record<string, string> = (confirm.error as any)?.details?.fields ?? {};

  if (!id) {
    return (
      <div className="mx-auto max-w-2xl space-y-6">
        <PageHeader title="New client" subtitle="Enter the client's website. The agent reads it and prepares the profile for you to check." />
        <Card>
          <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); start.mutate(website, { onSuccess: (r: any) => setParams({ id: r.id }) }); }}>
            <Field label="Website URL" hint="The only required field. Everything else is researched and then reviewed by you.">
              <Input aria-label="Website URL" autoFocus value={website} placeholder="business.com" onChange={(e) => setWebsite(e.target.value)} />
            </Field>
            <ErrorBox error={start.error} />
            <div className="flex items-center gap-3">
              <Button variant="primary" type="submit" disabled={!website.trim() || start.isPending}>{start.isPending ? "Starting…" : "Research website"}</Button>
              <Link className="text-sm text-slate-500 hover:text-slate-800" to="/clients/new/manual">Enter all details manually instead</Link>
            </div>
          </form>
        </Card>
      </div>);
  }
  if (q.isLoading || !s) return q.error ? <ErrorBox error={q.error} /> : <Spinner />;
  if (s.status === "RESEARCHING") return <div className="mx-auto max-w-2xl space-y-4"><PageHeader title="Researching the website" subtitle={s.website_url} /><Spinner label="Reading the website and checking public sources…" /></div>;

  const value = (k: string) => (k in draft ? draft[k] : LIST_FIELDS.includes(k) ? (s.fields[k]?.items ?? []).map((i: any) => i.value) : s.fields[k]?.value ?? "");
  const items = (k: string) => {
    const known = Object.fromEntries((s.fields[k]?.items ?? []).map((i: any) => [i.value, i]));
    return (value(k) as string[]).map((v) => known[v] ?? { value: v, status: "verified", source: "Added by you (not saved yet)" });
  };
  const confirmed = s.status === "CONFIRMED";
  const rows = (s.order as string[]).filter((k) => !onlyAttention || (s.fields[k]?.status ?? "not_found") !== "verified" || fieldErrors[k]);
  const dirty = Object.keys(draft).length > 0;
  return (
    <div className="space-y-6">
      <PageHeader title="Review the researched profile" subtitle={<>{s.website_url} · {s.summary.verified} verified · {s.summary.needs_verification} need verification · {s.summary.not_found} not found</>}
        actions={<Link to="/clients/new/manual"><Button size="sm" variant="ghost">Manual form</Button></Link>} />
      {s.error && <Notice tone="amber">The research stopped early: {s.error}. Fill in the missing fields below.</Notice>}
      {(s.research?.notes ?? []).map((n: string) => <Notice key={n} tone="blue">{n}</Notice>)}
      <Notice tone="amber">Nothing is assumed: a lead form, thank-you page, tag or tracking is only listed when it was found. Check every “Needs verification” value before confirming.</Notice>
      <ReviewSummary intel={s.research?.intelligence} />
      {confirmed && <Notice tone="green">Confirmed. <Link className="font-medium underline" to={`/clients/${s.client_id}`}>Open the client</Link></Notice>}
      <label className="flex items-center gap-2 text-sm text-slate-600"><input type="checkbox" checked={onlyAttention} onChange={(e) => setOnlyAttention(e.target.checked)} />Show only fields that need attention</label>
      <Card flush>
        <div className="overflow-x-auto"><table className="w-full min-w-[640px] text-left text-sm" aria-label="Researched fields">
          <thead className="border-b border-slate-200 text-xs text-slate-500"><tr><th className="px-4 py-2 font-medium">Field</th><th className="px-4 py-2 font-medium">Value</th><th className="px-4 py-2 font-medium">Status and source</th></tr></thead>
          <tbody className="divide-y divide-slate-100">
            {rows.map((k) => {
              const r = s.fields[k] ?? {};
              return (
                <tr key={k} className={cx("align-top", fieldErrors[k] && "bg-red-50/50")}>
                  <th scope="row" className="w-48 px-4 py-3 text-[13px] font-medium text-slate-800">{s.labels[k]}</th>
                  <td className="px-4 py-3">
                    {LIST_FIELDS.includes(k)
                      ? <ListEditor label={s.labels[k]} items={items(k)} onChange={(v) => setDraft({ ...draft, [k]: v })} />
                      : <Input aria-label={s.labels[k]} value={value(k) ?? ""} disabled={confirmed || k === "website"} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })} />}
                    {fieldErrors[k] && <p className="mt-1 text-xs text-red-700">{fieldErrors[k]}</p>}
                    {r.note && <p className="mt-1 text-xs text-slate-500">{r.note}</p>}
                    {r.removed?.length > 0 && <p className="mt-1 text-2xs text-slate-400">Removed: {r.removed.join(", ")}</p>}
                  </td>
                  <td className="w-72 px-4 py-3"><div className="flex flex-col gap-1"><StatusPill status={r.status ?? "not_found"} /><ProvenancePill p={r.provenance} />{r.edited && <Badge tone="blue">Edited by the team</Badge>}<Source r={r} />
                    {typeof r.confidence === "number" && r.value != null && <span className="text-2xs text-slate-500">Machine confidence {Math.round(r.confidence * 100)}%{r.method ? ` · ${String(r.method).replace(/_/g, " ")}` : ""}</span>}
                    {r.conflicts?.length > 0 && <span className="text-2xs text-amber-700">Also found: {r.conflicts.join(", ")}</span>}</div></td>
                </tr>);
            })}
          </tbody>
        </table></div>
      </Card>
      <StoreDetails intel={s.research?.intelligence} />
      <ResearchDetails intel={s.research?.intelligence} />
      {!confirmed && (
        <Card title="Confirm the profile">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Location targeting" hint="Campaigns target the verified cities and ZIP codes; a radius only if you choose it.">
              <Select aria-label="Location targeting" value={mode} onChange={(e) => setMode(e.target.value)} options={[{ value: "AREAS", label: "Service areas (cities and ZIP codes)" }, { value: "RADIUS", label: "Radius around the business" }]} />
            </Field>
            <Field label="Weekly conversion goal (optional)"><Input aria-label="Weekly conversion goal" type="number" min={0} value={weekly} onChange={(e) => setWeekly(e.target.value)} /></Field>
          </div>
          <ErrorBox error={save.error || confirm.error} />
          <div className="mt-4 flex flex-wrap gap-2">
            <Button disabled={!dirty || save.isPending} onClick={() => save.mutate(draft, { onSuccess: (d: any) => { qc.setQueryData(["onboarding", id], d); setDraft({}); } })}>Save changes</Button>
            <Button variant="primary" disabled={confirm.isPending} onClick={() => confirm.mutate({ fields: dirty ? draft : undefined, targeting_mode: mode, weekly_conversion_target: weekly || undefined },
              { onSuccess: (r: any) => nav(`/clients/${r.client_id}?created=1${r.audit_report_id ? `&report=${r.audit_report_id}` : ""}`) })}>
              {confirm.isPending ? "Creating…" : "Confirm profile and create client"}</Button>
          </div>
          <p className="mt-2 text-xs text-slate-500">Your confirmation is recorded per field, with where each value came from. The profile is reused for audits, research, campaigns and monitoring.</p>
        </Card>)}
    </div>
  );
}
