import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { clientOptions, useClients } from "../lib/hooks";
import AccountManager from "../components/AccountManager";
import { Badge, Card, DataSourceBadge, money, Notice, PageHeader, Select, Spinner, StatusBadge, Table } from "../components/ui";
import { SectionTabs } from "../components/SectionTabs";

export default function Accounts() {
  const clients = useClients();
  const [clientId, setClientId] = useState("");
  const structure = useQuery({ queryKey: ["structure", clientId], enabled: !!clientId, queryFn: () => api.get(`/clients/${clientId}/structure`) });
  return (
    <div className="space-y-6">
      <SectionTabs section="clients" />
      <PageHeader title="Google Ads accounts" subtitle="Every advertiser account discovered below your manager (MCC), in one place. Selecting, linking, monitoring or associating GA4 never changes anything in Google Ads."
        />
      <Notice tone="blue">Accounts come from your connected Google Ads login (configure it on the <a className="underline" href="/integrations">Integrations page</a>). The app stays read-only until real writes are explicitly authorized.</Notice>
      <AccountManager />
      <Card title="Account structure" actions={<div className="w-64"><Select value={clientId} onChange={(e) => setClientId(e.target.value)} options={[{ value: "", label: "Choose a client…" }, ...clientOptions(clients.data)]} /></div>}>
        {!clientId ? <Notice>Choose a client to see campaigns → ad groups → ads and keywords.</Notice> : structure.isLoading ? <Spinner /> : (
          <div className="space-y-4">
            <div className="flex justify-end"><DataSourceBadge source={structure.data?.source} /></div>
            {(structure.data?.campaigns ?? []).map((c: any) => (
              <details key={c.id} className="rounded-lg border border-rule">
                <summary className="flex cursor-pointer flex-wrap items-center gap-2 px-4 py-2.5 text-sm">
                  <span className="font-medium">{c.name}</span><StatusBadge value={c.status} /><Badge>{c.campaign_type}</Badge>
                  {c.read_only && <Badge tone="amber">read-only in V1</Badge>}
                  <span className="text-xs text-muted">{money(c.daily_budget, clients.data?.find((x: any) => x.id === clientId)?.currency)}/day · {c.bidding_strategy}</span>
                </summary>
                <div className="space-y-3 border-t border-rule p-4">
                  {c.ad_groups.length === 0 && <div className="text-sm text-muted">No ad groups (or not readable for this campaign type).</div>}
                  {c.ad_groups.map((g: any) => (
                    <div key={g.id} className="rounded-md bg-subtle p-3">
                      <div className="mb-2 flex items-center gap-2 text-sm font-medium">{g.name} <StatusBadge value={g.status} /></div>
                      <div className="mb-2 flex flex-wrap gap-1">{g.keywords.map((k: any) => <Badge key={k.id} tone={k.match_type === "EXACT" ? "blue" : "slate"}>{k.match_type === "EXACT" ? `[${k.text}]` : `"${k.text}"`}</Badge>)}</div>
                      {g.ads.map((a: any) => (
                        <div key={a.id} className="mb-1 rounded border border-rule bg-sheet p-2 text-xs">
                          <div className="flex items-center gap-2"><StatusBadge value={a.status} /><span className="text-muted">{a.final_url}</span></div>
                          <div className="mt-1 text-brand-700">{a.headlines.slice(0, 3).join(" | ")}</div>
                          <div className="text-muted">{a.descriptions[0]}</div>
                        </div>
                      ))}
                    </div>
                  ))}
                  {c.negatives.length > 0 && <div className="text-xs text-muted">Negatives: {c.negatives.map((n: any) => n.text).join(", ")}</div>}
                </div>
              </details>
            ))}
            <div>
              <div className="mb-1 text-sm font-medium">Conversion actions</div>
              <Table rows={structure.data?.conversion_actions ?? []} columns={[{ key: "name", label: "Name" }, { key: "type", label: "Type" },
                { key: "counting_type", label: "Counting" }, { key: "primary", label: "Primary" }, { key: "call_min_seconds", label: "Min call (s)" }]} />
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}
