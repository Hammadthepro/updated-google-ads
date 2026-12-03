import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import { checkAuthorizationUrl } from "../../lib/oauth";
import { Button, ErrorBox, Notice, Select, Skeleton, Stamp, type StampKind } from "../ui";

type Product = { provider: string; label: string; selects: string; help: string; state: string; connected: boolean; selected: string;
  error: string; reauthorize: boolean; last_checked_at: string | null; scopes: string[] };
type Status = { oauth_client_configured: boolean; products: Product[]; sign_in_import?: { imported: string[]; auto_selected: string[] } };
type Option = { value: string; label: string; kind: string; selectable: boolean; note?: string };

const STATE: Record<string, [string, StampKind]> = {
  not_connected: ["Not connected", "paused"], needs_selection: ["Choose an item", "hold"], connected: ["Connected", "signed"], error: ["Needs attention", "brake"],
};

export const useGoogleStatus = () => useQuery<Status>({ queryKey: ["google-connect"], queryFn: () => api.get("/connect/google") });

async function startConnect(provider: string) {
  const out = await api.post<{ authorization_url: string }>(provider === "all" ? "/connect/google/all/start" : `/connect/google/${provider}/connect/start`);
  const ok = checkAuthorizationUrl(out.authorization_url);
  if (!ok.ok) throw new Error(ok.reason);
  window.location.assign(ok.url);
}

function Picker({ product, onDone }: { product: Product; onDone: () => void }) {
  const opts = useQuery<{ items: Option[]; error?: { detail: string } | null }>({
    queryKey: ["google-options", product.provider], queryFn: () => api.get(`/connect/google/${product.provider}/options`) });
  const [value, setValue] = useState(product.selected);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  if (opts.isLoading) return <Skeleton lines={1} />;
  if (opts.error) return <ErrorBox error={opts.error} />;
  const items = (opts.data?.items ?? []).filter((i) => i.selectable);
  if (!items.length) return <Notice tone="hold">No {product.selects} is available to the connected Google user{opts.data?.error ? `: ${opts.data.error.detail}` : "."}</Notice>;
  const save = async () => {
    setBusy(true);
    setError(null);
    try { await api.post(`/connect/google/${product.provider}/select`, { value }); onDone(); } catch (e) { setError(e); } finally { setBusy(false); }
  };
  return (
    <div className="flex flex-wrap items-end gap-2">
      <div className="min-w-[16rem] flex-1">
        <Select aria-label={`Choose the ${product.selects}`} value={value} onChange={(e) => setValue(e.target.value)}
          options={[{ value: "", label: `Choose the ${product.selects}…` }, ...items.map((i) => ({ value: i.value, label: i.kind ? `${i.label} · ${i.kind}` : i.label }))]} />
      </div>
      <Button variant="primary" disabled={!value || busy} onClick={save}>{busy ? "Saving…" : "Use this"}</Button>
      {error ? <div className="w-full"><ErrorBox error={error} /></div> : null}
    </div>
  );
}

function ProductRow({ p, canManage, refresh }: { p: Product; canManage: boolean; refresh: () => void }) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [picking, setPicking] = useState(false);
  const act = async (what: string, fn: () => Promise<unknown>) => {
    setBusy(what);
    setError(null);
    try { await fn(); refresh(); } catch (e) { setError(e); } finally { setBusy(""); }
  };
  const [label, tone] = STATE[p.state] ?? [p.state, "paused" as StampKind];
  return (
    <li className="py-4 first:pt-0">
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2"><span className="font-display text-[15px] font-bold tracking-[-0.02em] text-fg">{p.label}</span><Stamp kind={tone}>{label}</Stamp></div>
          <p className="mt-0.5 text-xs text-muted">{p.selected ? <>Using <span className="font-mono text-fg">{p.selected}</span></> : p.help}</p>
        </div>
        {canManage && (
          <div className="flex gap-2">
            {!p.connected && <Button variant="secondary" disabled={!!busy} onClick={() => act("connect", () => startConnect(p.provider))}>Connect</Button>}
            {p.connected && <Button disabled={!!busy} onClick={() => setPicking(!picking)}>{p.selected ? "Change" : "Choose"}</Button>}
            {p.connected && <Button disabled={!!busy} onClick={() => act("connect", () => startConnect(p.provider))}>Reconnect</Button>}
            {p.connected && <Button variant="ghost" disabled={!!busy} onClick={() => act("disconnect", () => api.post(`/connect/google/${p.provider}/disconnect`))}>Disconnect</Button>}
          </div>)}
      </div>
      {p.error && <div className="mt-2"><Notice tone="brake">{p.reauthorize ? "Google access expired or was revoked. Reconnect to continue. " : ""}{p.error}</Notice></div>}
      {canManage && p.connected && (picking || p.state === "needs_selection") && (
        <div className="mt-3"><Picker product={p} onDone={() => { setPicking(false); refresh(); }} /></div>)}
      {error ? <div className="mt-2"><ErrorBox error={error} /></div> : null}
    </li>
  );
}

function ConnectAll({ refresh }: { refresh: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const go = async () => {
    setBusy(true);
    setError(null);
    try { await startConnect("all"); refresh(); } catch (e) { setError(e); setBusy(false); }
  };
  return (
    <div className="mb-4 flex flex-wrap items-center gap-3 rounded-panel border border-rule bg-subtle p-4">
      <p className="min-w-[14rem] flex-1 text-[13px] text-fg">Connect Google once for Google Ads, Analytics (read-only) and Search Console (read-only). You can untick any of them on Google's screen.</p>
      <Button variant="primary" disabled={busy} onClick={go}>Connect Google</Button>
      {error ? <div className="w-full"><ErrorBox error={error} /></div> : null}
    </div>
  );
}

/** Google Ads, GA4 and Search Console for this workspace: one Google consent for all three, or connect each on its own. */
export function GoogleConnections({ canManage }: { canManage: boolean }) {
  const qc = useQueryClient();
  const q = useGoogleStatus();
  const refresh = () => { qc.invalidateQueries({ queryKey: ["google-connect"] }); qc.invalidateQueries({ queryKey: ["me"] }); };
  if (q.isLoading) return <Skeleton lines={4} />;
  if (q.error) return <ErrorBox error={q.error} />;
  const data = q.data!;
  const imp = data.sign_in_import;
  const names = (ids: string[]) => data.products.filter((p) => ids.includes(p.provider)).map((p) => p.label).join(", ");
  const nothing = data.products.every((p) => !p.connected);
  return (
    <div>
      {imp?.imported?.length ? <div className="mb-3"><Notice tone="signed">Connected from your Google sign-in: {names(imp.imported)}.
        {imp.auto_selected?.length ? ` Selected automatically: ${names(imp.auto_selected)}.` : ""}</Notice></div> : null}
      {data.oauth_client_configured && canManage && nothing && <ConnectAll refresh={refresh} />}
      {!data.oauth_client_configured && <div className="mb-3"><Notice tone="hold">Google connections are not available yet: the platform's Google OAuth client is not configured. Contact support.</Notice></div>}
      <ul className="divide-y divide-rule">{data.products.map((p) => <ProductRow key={p.provider} p={p} canManage={canManage && data.oauth_client_configured} refresh={refresh} />)}</ul>
      <p className="meta mt-3">Connect Google asks for the Google Ads API, Analytics (read-only) and Search Console (read-only); each product can also be connected on its own.
        Disconnecting forgets the token here; you can also remove access at myaccount.google.com/permissions.</p>
    </div>
  );
}
