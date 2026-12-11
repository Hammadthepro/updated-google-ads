import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import { Card, cx, money, Skeleton } from "../ui";
import { OTHER_COLOR, SERIES_COLORS, TimeChart } from "./TimeChart";
import type { Series } from "./TimeChart";

const RANGES = [7, 30, 90] as const;
const REFRESH_MS = 60_000;

/** "just now", "4 min ago", "3 h ago", "2 days ago" */
export function ago(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "never";
  const s = Math.max(0, (now - new Date(iso).getTime()) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  const d = Math.floor(s / 86400);
  return `${d} day${d === 1 ? "" : "s"} ago`;
}

const count = (v: number) => Math.round(v).toLocaleString("en-US");
const conv = (v: number) => (v >= 10 || Number.isInteger(v) ? Math.round(v).toLocaleString("en-US") : v.toFixed(1));
const trim = (s: string) => s.replace(/(\.\d*?)0+(?=\D*$)/, "$1").replace(/\.(?=\D*$)/, "");  // "PKR 2.50" → "PKR 2.5", "$5.00" → "$5"
const compactMoney = (cur: string) => (v: number) => (v >= 1000 ? `${trim(money(v / 1000, cur))}k` : trim(money(v, cur)));

/**
 * Daily spend, clicks and conversions from the stored Google Ads snapshots, refreshed on screen every minute.
 * Without `clientId`: every client the user can see (spend shown per currency, never added across currencies).
 * With `clientId`: that client, plus spend by campaign.
 */
export function LivePerformance({ clientId }: { clientId?: string }) {
  const [days, setDays] = useState<(typeof RANGES)[number]>(30);
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick((n) => n + 1), 30_000); return () => clearInterval(t); }, []);  // keeps "x min ago" current
  const url = clientId ? `/monitor/${clientId}/series?days=${days}` : `/dashboard/series?days=${days}`;
  const q = useQuery<any>({ queryKey: ["live-series", clientId ?? "all", days], queryFn: () => api.get(url),
    refetchInterval: REFRESH_MS, refetchIntervalInBackground: false });
  const d = q.data;
  const dates: string[] = d?.dates ?? [];
  const totals: any[] = d?.totals ?? [];
  const pick = (k: string) => totals.map((t) => (typeof t[k] === "number" ? t[k] : null));
  const scope = clientId ? "this client" : "all clients";

  const campaignSeries = (): { cur: string; series: Series[] } | null => {
    const camps: any[] = d?.campaigns ?? [];
    if (!clientId || camps.length < 2) return null;
    const cur = d.currency ?? camps[0].currency;
    const same = camps.filter((c) => c.currency === cur);
    const top = same.slice(0, SERIES_COLORS.length);
    const rest = same.slice(SERIES_COLORS.length);
    const series: Series[] = top.map((c) => ({ key: c.campaign_id ?? c.name, name: c.name, values: c.points.map((p: any) => p.cost) }));
    if (rest.length) series.push({ key: "other", name: `Other (${rest.length})`, color: OTHER_COLOR,
      values: dates.map((_, i) => +rest.reduce((a, c) => a + (c.points[i]?.cost ?? 0), 0).toFixed(2)) });
    return { cur, series };
  };
  const byCampaign = d ? campaignSeries() : null;

  return (
    <Card title="Live performance" description={<>Daily results for {scope} from Google Ads · today is partial until the day ends</>}
      actions={<>
        <span className="inline-flex items-center gap-1.5 text-muted" title={d?.last_synced ? new Date(d.last_synced).toLocaleString() : undefined}>
          <span aria-hidden className={cx("inline-block h-1.5 w-1.5 rounded-full", q.isFetching ? "bg-run" : "bg-signed")} />
          {d ? <>Google Ads data pulled {ago(d.last_synced)} · refreshes every minute</> : "Loading…"}
        </span>
        <div role="group" aria-label="Date range" className="inline-flex rounded-ctrl border border-rule p-0.5">
          {RANGES.map((r) => <button key={r} type="button" aria-pressed={days === r} onClick={() => setDays(r)}
            className={cx("rounded px-2 py-0.5 font-medium", days === r ? "bg-ink text-ink-fg" : "text-muted hover:text-fg")}>{r} days</button>)}
        </div></>}>
      {q.isLoading || !d ? <Skeleton lines={5} /> : !d.last_synced ? (
        <p className="text-sm text-muted">No Google Ads data has been pulled for {scope} yet. Charts appear after the first sync
          (daily at 06:17, or with “Sync now” on a client).</p>
      ) : (
        <div className="grid gap-x-8 gap-y-8 lg:grid-cols-2">
          {(d.spend as any[]).map((s) => <TimeChart key={s.currency} title={d.spend.length > 1 ? `Spend per day (${s.currency})` : "Spend per day"}
            caption={d.spend.length > 1 ? `Accounts billed in ${s.currency}; other currencies are charted separately` : `In ${s.currency}`}
            dates={dates} kind="line" partialLast format={compactMoney(s.currency)}
            series={[{ key: s.currency, name: `Spend (${s.currency})`, values: s.points.map((p: any) => p.cost) }]} />)}
          {d.spend.length === 0 && <TimeChart title="Spend per day" dates={dates} kind="line" format={count} series={[{ key: "none", name: "Spend", values: dates.map(() => 0) }]} />}
          <TimeChart title="Conversions per day" caption="Leads recorded by Google Ads (calls and forms); recent days can still rise"
            dates={dates} kind="bar" partialLast format={conv} series={[{ key: "conversions", name: "Conversions", values: pick("conversions") }]} />
          <TimeChart title="Clicks per day" dates={dates} kind="line" partialLast format={count}
            series={[{ key: "clicks", name: "Clicks", values: pick("clicks") }]} />
          {byCampaign && <TimeChart title="Spend per day by campaign" caption={`In ${byCampaign.cur}; the four largest campaigns, the rest as Other`}
            dates={dates} kind="line" partialLast format={compactMoney(byCampaign.cur)} series={byCampaign.series} />}
        </div>
      )}
    </Card>
  );
}
