import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { useAction } from "../lib/hooks";
import { ResearchAppendix } from "./ResearchAppendix";
import { Badge, Button, Card, dt, EmptyState, ErrorBox, Field, Input, money, Select, Spinner, StatusBadge, Textarea } from "./ui";

export function DiffView({ diff, empty = "No difference from the AI-consolidated original." }: { diff: any; empty?: string }) {
  if (!diff) return null;
  if (!diff.changed) return <EmptyState message={empty} />;
  return (
    <div className="space-y-3 text-sm">
      {diff.campaign.map((c: any) => <div key={c.field}><b>{c.field.replace(/_/g, " ")}</b>: <del className="text-brake">{String(c.from)}</del> → <ins className="text-signed no-underline">{String(c.to)}</ins></div>)}
      {diff.ad_groups.map((g: any) => (
        <div key={g.name} className="rounded border border-rule p-3">
          <div className="font-medium">{g.name} {g.status !== "CHANGED" && <Badge tone={g.status === "ADDED" ? "green" : "red"}>{g.status}</Badge>}</div>
          {g.keywords_added?.map((k: string) => <div key={k} className="text-signed">+ keyword {k}</div>)}
          {g.keywords_removed?.map((k: string) => <div key={k} className="text-brake">− keyword {k}</div>)}
          {g.headlines_added?.map((k: string) => <div key={k} className="text-signed">+ headline “{k}”</div>)}
          {g.headlines_removed?.map((k: string) => <div key={k} className="text-brake">− headline “{k}”</div>)}
          {g.descriptions_changed && <div className="text-hold-text">~ descriptions changed</div>}
          {g.landing_page && <div className="text-hold-text">~ landing page {g.landing_page.from} → {g.landing_page.to}</div>}
        </div>
      ))}
      {diff.negatives.added.map((n: string) => <div key={n} className="text-signed">+ negative “{n}”</div>)}
      {diff.negatives.removed.map((n: string) => <div key={n} className="text-brake">− negative “{n}”</div>)}
    </div>
  );
}

type Edit = Record<string, any>;
const describe = (e: Edit, cur: string) => ({
  rename_campaign: `Rename campaign to “${e.value}”`, set_bidding: `Bidding → ${e.value}`, set_budget: `Monthly budget → ${money(Number(e.monthly_budget), cur)}`,
  add_keyword: `Add [${e.match_type}] “${e.text}” to ${e.ad_group}`, remove_keyword: `Remove [${e.match_type}] “${e.text}” from ${e.ad_group}`,
  add_negative: `Add negative “${e.text}”`, remove_negative: `Remove negative “${e.text}”`, set_landing_page: `Landing page of ${e.ad_group} → ${e.url}`,
  remove_ad_group: `Remove ad group ${e.ad_group}`, edit_ad: `Rewrite ad in ${e.ad_group}`,
} as Record<string, string>)[e.op] ?? e.op;

export function PlanEditor({ approvalId, draft, scope, cur = "USD" }: { approvalId: string; draft: any; scope: string; cur?: string }) {
  const nav = useNavigate();
  const groups: any[] = ((scope === "CAMPAIGN" ? draft?.ad_groups : [draft]) ?? []).filter(Boolean);
  const [queue, setQueue] = useState<Edit[]>([]);
  const [note, setNote] = useState("");
  const [kind, setKind] = useState("add_keyword");
  const [f, setF] = useState<Edit>({ ad_group: groups[0]?.name, match_type: "PHRASE" });
  const submit = useAction(() => api.post(`/approvals/${approvalId}/plan-edit`, { edits: queue, note }), [["approvals"]]);
  const set = (k: string, v: any) => setF({ ...f, [k]: v });
  const group = groups.find((g) => g.name === f.ad_group) ?? groups[0];
  const ad = group?.ads?.[0];
  const kinds = [
    { value: "add_keyword", label: "Add keyword" }, { value: "remove_keyword", label: "Remove keyword" },
    { value: "add_negative", label: "Add negative keyword" }, { value: "remove_negative", label: "Remove negative keyword" },
    { value: "edit_ad", label: "Rewrite the ad" }, { value: "set_landing_page", label: "Change landing page" },
    ...(scope === "CAMPAIGN" ? [{ value: "rename_campaign", label: "Rename campaign" }, { value: "set_bidding", label: "Change bidding" }, { value: "remove_ad_group", label: "Remove ad group" }] : []),
    { value: "set_budget", label: "Change monthly budget" },
  ];
  const add = () => {
    const e: Edit = { op: kind };
    if (["add_keyword", "remove_keyword"].includes(kind)) Object.assign(e, { ad_group: f.ad_group, text: f.text, match_type: f.match_type });
    if (["add_negative", "remove_negative"].includes(kind)) e.text = f.text;
    if (kind === "rename_campaign" || kind === "set_bidding") e.value = f.value;
    if (kind === "set_budget") e.monthly_budget = Number(f.monthly_budget);
    if (kind === "set_landing_page") Object.assign(e, { ad_group: f.ad_group, url: f.url });
    if (kind === "remove_ad_group") e.ad_group = f.ad_group;
    if (kind === "edit_ad") Object.assign(e, { ad_group: f.ad_group, index: 0, headlines: (f.headlines ?? ad?.headlines.join("\n") ?? "").split("\n"), descriptions: (f.descriptions ?? ad?.descriptions.join("\n") ?? "").split("\n") });
    setQueue([...queue, e]);
    setF({ ...f, text: "" });
  };
  const needsGroup = ["add_keyword", "remove_keyword", "set_landing_page", "edit_ad", "remove_ad_group"].includes(kind);
  return (
    <div className="space-y-3">
      <div className="grid gap-3 md:grid-cols-4">
        <Field label="Edit"><Select value={kind} onChange={(e) => setKind(e.target.value)} options={kinds} /></Field>
        {needsGroup && scope === "CAMPAIGN" && <Field label="Ad group"><Select value={f.ad_group} onChange={(e) => set("ad_group", e.target.value)} options={groups.map((g) => ({ value: g.name, label: g.name }))} /></Field>}
        {["add_keyword", "remove_keyword", "add_negative", "remove_negative"].includes(kind) && <Field label="Text"><Input value={f.text ?? ""} onChange={(e) => set("text", e.target.value)} /></Field>}
        {["add_keyword", "remove_keyword"].includes(kind) && <Field label="Match type" hint="Broad match is not allowed in main ad groups"><Select value={f.match_type} onChange={(e) => set("match_type", e.target.value)} options={[{ value: "PHRASE", label: "Phrase" }, { value: "EXACT", label: "Exact" }]} /></Field>}
        {kind === "rename_campaign" && <Field label="New name"><Input value={f.value ?? ""} onChange={(e) => set("value", e.target.value)} /></Field>}
        {kind === "set_bidding" && <Field label="Bidding"><Select value={f.value ?? "MAXIMIZE_CONVERSIONS"} onChange={(e) => set("value", e.target.value)} options={[{ value: "MAXIMIZE_CONVERSIONS", label: "Maximize conversions" }, { value: "MAXIMIZE_CLICKS", label: "Maximize clicks (RED override only)" }]} /></Field>}
        {kind === "set_budget" && <Field label={`Monthly budget (${cur})`}><Input type="number" value={f.monthly_budget ?? ""} onChange={(e) => set("monthly_budget", e.target.value)} /></Field>}
        {kind === "set_landing_page" && <Field label="URL"><Input value={f.url ?? group?.landing_page ?? ""} onChange={(e) => set("url", e.target.value)} /></Field>}
      </div>
      {kind === "edit_ad" && (
        <div className="grid gap-3 md:grid-cols-2">
          <Field label="Headlines (one per line, max 30 characters each)"><Textarea rows={7} value={f.headlines ?? ad?.headlines.join("\n") ?? ""} onChange={(e) => set("headlines", e.target.value)} /></Field>
          <Field label="Descriptions (one per line, max 90 characters each)"><Textarea rows={7} value={f.descriptions ?? ad?.descriptions.join("\n") ?? ""} onChange={(e) => set("descriptions", e.target.value)} /></Field>
        </div>
      )}
      <Button onClick={add}>Add to pending edits</Button>
      {queue.length > 0 && (
        <div className="rounded-lg border border-rule p-3">
          <div className="mb-1 text-sm font-semibold">Pending edits ({queue.length})</div>
          <ul className="space-y-1 text-sm">{queue.map((e, i) => <li key={i} className="flex justify-between gap-3"><span>{describe(e, cur)}</span><button className="text-xs text-brake" onClick={() => setQueue(queue.filter((_, j) => j !== i))}>remove</button></li>)}</ul>
          <div className="mt-3"><Field label="Why (saved with the version)"><Input value={note} onChange={(e) => setNote(e.target.value)} /></Field></div>
          <div className="mt-3 flex items-center gap-3">
            <Button variant="primary" disabled={submit.isPending} onClick={() => submit.mutate({}, { onSuccess: (r: any) => nav(`/approvals/${r.approval_id}`) })}>{submit.isPending ? "Saving…" : "Save as new version"}</Button>
            <span className="text-xs text-muted">Creates a new plan version, rebuilds and re-validates the exact payload, and requires a fresh approval. Nothing is sent to Google Ads.</span>
          </div>
        </div>
      )}
      <ErrorBox error={submit.error} />
    </div>
  );
}

/** Every version of this plan (immutable), a comparison of the current version with any earlier one, and restore: an earlier version
 *  becomes a NEW version that is re-validated and needs a fresh approval. */
function Versions({ planId, approvalId, versions, canRestore }: { planId: string; approvalId: string; versions: any[]; canRestore: boolean }) {
  const nav = useNavigate();
  const [against, setAgainst] = useState("");
  const cmp = useQuery({ queryKey: ["plan-diff", planId, against], enabled: !!against, queryFn: () => api.get(`/plans/${planId}/diff?against=${against}`) });
  const restore = useAction((id: string) => api.post(`/approvals/${approvalId}/restore-version`, { plan_id: id }), [["plan-versions", planId], ["approvals"]]);
  const label = (v: any) => v.change_summary || (v.version === 1 ? "AI-consolidated original" : "");
  return (
    <Card title="Versions">
      <ul aria-label="Plan versions" className="space-y-1.5 text-sm">{versions.map((v: any) => (
        <li key={v.id} className="flex flex-wrap items-center gap-2">
          <Badge tone={v.is_current ? "blue" : "slate"}>v{v.version}{v.is_current ? " · current" : ""}</Badge><StatusBadge value={v.status} />
          <span className="min-w-0 flex-1 break-words">{label(v)}</span><span className="text-xs text-muted">{dt(v.created_at)}</span>
          {!v.is_current && <Button size="sm" onClick={() => setAgainst(v.id)} disabled={against === v.id}>Compare</Button>}
          {!v.is_current && canRestore && (
            <Button size="sm" disabled={restore.isPending} onClick={() => {
              if (window.confirm(`Restore version ${v.version} as a new version? It is re-validated and needs a new approval; the current approval is superseded.`))
                restore.mutate(v.id, { onSuccess: (r: any) => nav(`/approvals/${r.approval_id}`) });
            }}>Restore</Button>)}
        </li>))}</ul>
      {against && (
        <div className="mt-3 border-t border-rule pt-3">
          <div className="mb-2 text-xs text-muted">Changes from v{versions.find((v) => v.id === against)?.version} to the current version</div>
          {cmp.isLoading ? <Spinner /> : <DiffView diff={cmp.data} empty="These two versions are identical." />}
        </div>)}
      <ErrorBox error={restore.error || cmp.error} />
    </Card>
  );
}

export function PlanReview({ planId, approvalId, canEdit, editable, currency = "USD" }: { planId: string; approvalId: string; canEdit: boolean; editable: boolean; currency?: string }) {
  const plan = useQuery({ queryKey: ["plan", planId], queryFn: () => api.get(`/plans/${planId}`) });
  const diff = useQuery({ queryKey: ["plan-diff", planId], queryFn: () => api.get(`/plans/${planId}/diff`) });
  const versions = useQuery({ queryKey: ["plan-versions", planId], queryFn: () => api.get(`/plans/${planId}/versions`) });
  if (plan.isLoading || !plan.data) return <Spinner />;
  const p = plan.data;
  return (
    <div className="space-y-5">
      <Card title={<span>Original AI plan → current version {p.version}</span>}><DiffView diff={diff.data} /></Card>
      {(versions.data?.length ?? 0) > 1 && <Versions planId={planId} approvalId={approvalId} versions={versions.data} canRestore={canEdit && editable} />}
      {canEdit && editable ? <Card title={<span id="edit">Edit this plan</span>}><PlanEditor approvalId={approvalId} draft={p.draft} scope={p.scope} cur={currency} /></Card>
        : <p className="text-xs text-muted">Only open approvals can be edited. <Link className="text-fg" to="/approvals">Back to approvals</Link></p>}
      <ResearchAppendix planId={planId} draft={p.draft} currency={currency} adGroups={<p className="text-xs text-muted">The ad groups and ads of this version are shown with the approval above.</p>} />
    </div>
  );
}
