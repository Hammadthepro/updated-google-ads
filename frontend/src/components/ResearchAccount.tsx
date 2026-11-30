import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { useAuth } from "../lib/auth";
import { useAction } from "../lib/hooks";
import { Badge, Button, Card, ErrorBox, Input, Notice, Select, Spinner } from "./ui";

const fmt = (id?: string | null) => (id ? id.replace(/(\d{3})(\d{3})(\d{4})/, "$1-$2-$3") : "");
const SOURCE: Record<string, string> = { client_link: "the client's linked Google Ads account", saved_association: "the account the team chose for this business",
  workspace_research_customer: "the workspace's fallback research account", selected_for_this_request: "chosen for one request" };

/** Which Google Ads account Keyword Planner research for this business runs under (resolved automatically; the team chooses only when needed). */
export function ResearchAccount({ businessId }: { businessId: string }) {
  const { can } = useAuth();
  const q = useQuery<any>({ queryKey: ["research-customer", businessId], queryFn: () => api.get(`/businesses/${businessId}/research-customer`) });
  const [manual, setManual] = useState("");
  const [override, setOverride] = useState(false);
  const save = useAction((v: { customer_id: string; confirm_override?: boolean }) => api.put(`/businesses/${businessId}/research-customer`, v), [["research-customer", businessId]]);
  if (q.isLoading) return <Spinner label="Resolving the research account…" />;
  if (q.error) return <ErrorBox error={q.error} />;
  const r = q.data;
  const canSet = can("tasks.run");
  return (
    <Card title="Keyword research account">
      {r.status === "resolved" ? (
        <p className="text-sm text-slate-700">Keyword Planner research runs under <b>{r.account?.name || fmt(r.customer_id)}</b> ({fmt(r.customer_id)}), {SOURCE[r.source] ?? r.source}
          {r.login_customer_id ? <>, with manager {fmt(r.login_customer_id)} as login customer</> : null}. <Badge tone="green">Automatic</Badge></p>
      ) : <Notice tone={r.status === "ambiguous" ? "amber" : "blue"}>{r.message}</Notice>}
      {canSet && r.status === "ambiguous" && r.candidates?.length > 0 && (
        <div className="mt-3 max-w-md"><Select aria-label="Research account" value="" onChange={(e) => e.target.value && save.mutate({ customer_id: e.target.value })}
          options={[{ value: "", label: "Choose the account…" }, ...r.candidates.map((c: any) => ({ value: c.customer_id, label: `${c.name || "Account"} (${fmt(c.customer_id)})` }))]} /></div>)}
      {canSet && r.status !== "ambiguous" && (
        <details className="mt-3 text-sm"><summary className="cursor-pointer text-slate-600">Use a different account for this business</summary>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <Input aria-label="Google Ads customer ID" placeholder="123-456-7890" value={manual} onChange={(e) => setManual(e.target.value)} className="w-44" />
            <label className="flex items-center gap-1 text-xs text-slate-600"><input type="checkbox" checked={override} onChange={(e) => setOverride(e.target.checked)} />
              Confirm: use it even though it is not linked to this client</label>
            <Button size="sm" disabled={!manual || save.isPending} onClick={() => save.mutate({ customer_id: manual, confirm_override: override })}>Save</Button>
          </div></details>)}
      <div className="mt-2"><ErrorBox error={save.error} /></div>
      <p className="mt-2 text-xs text-slate-500">Choosing an account does not grant Keyword Planner access; that depends on the Google Ads API access level. Without it, research uses DataForSEO and says so.</p>
    </Card>
  );
}
