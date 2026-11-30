import { useId, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { compact, usd } from "./report/DataTable";

const norm = (s: string) => String(s ?? "").trim().toLowerCase().replace(/\s+/g, " ");

/** The stored measurements of the plan's keywords (from the plan's evidence appendix; the same cached query the report uses). */
export function useKeywordEvidence(planId?: string) {
  const q = useQuery<any>({ queryKey: ["plan-appendix", planId], enabled: !!planId, queryFn: () => api.get(`/plans/${planId}/appendix`) });
  const rows: any[] = q.data?.keywords?.rows ?? [];
  const map = new Map<string, any>();
  rows.forEach((r) => map.set(norm(r.keyword), r));
  return { get: (text: string) => map.get(norm(text)), loading: q.isLoading, available: !!q.data };
}

const NR = <span className="text-slate-400">Not returned</span>;
const SCOPE: Record<string, string> = { national: " (US-wide: not demand in the targeted area)", other_area: " (another area)" };

/** One keyword with its measurements. Opens on hover, keyboard focus or click/tap (Escape closes): never hover-only. */
export function KeywordChip({ text, matchType, ev, tone }: { text: string; matchType: string; ev?: any; tone: string }) {
  const [open, setOpen] = useState(false);
  const pinned = useRef(false);
  const id = useId();
  const label = matchType === "EXACT" ? `[${text}]` : matchType === "PHRASE" ? `"${text}"` : text;
  const bid = ev?.top_of_page_bid_high ? `${usd(ev.top_of_page_bid_low) ?? "—"}–${usd(ev.top_of_page_bid_high)}` : null;
  return (
    <span className="relative inline-block" onMouseEnter={() => setOpen(true)} onMouseLeave={() => { if (!pinned.current) setOpen(false); }}>
      <button type="button" aria-describedby={open ? id : undefined} aria-expanded={open}
        className={`rounded px-1.5 py-0.5 text-xs font-medium ring-1 ring-inset focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-500 ${tone}`}
        onFocus={() => setOpen(true)} onBlur={() => { pinned.current = false; setOpen(false); }}
        onClick={() => { pinned.current = !pinned.current || !open; setOpen(pinned.current); }}
        onKeyDown={(e) => { if (e.key === "Escape") { pinned.current = false; setOpen(false); } }}>{label}</button>
      {open && (
        <span role="tooltip" id={id} className="absolute left-0 top-full z-30 mt-1 block w-72 max-w-[85vw] rounded-md border border-slate-200 bg-white p-3 text-left text-xs text-slate-700 shadow-lg">
          <span className="mb-1 block font-semibold text-slate-900">{text}</span>
          <dl className="grid grid-cols-[8.5rem_1fr] gap-x-2 gap-y-0.5">
            <dt className="text-slate-500">Match type</dt><dd>{matchType}</dd>
            <dt className="text-slate-500">Volume</dt><dd>{typeof ev?.search_volume === "number" ? `${compact(ev.search_volume)}/month` : NR}</dd>
            <dt className="text-slate-500">Historical Avg CPC</dt><dd>{typeof ev?.avg_cpc === "number" ? usd(ev.avg_cpc) : NR}</dd>
            <dt className="text-slate-500">Planning CPC</dt><dd>{typeof ev?.planning_cpc === "number"
              ? <>{usd(ev.planning_cpc)}{typeof ev?.avg_cpc !== "number" && <span className="text-slate-400"> (bid midpoint, estimate)</span>}</> : NR}</dd>
            <dt className="text-slate-500">Top-of-page bid</dt><dd>{bid ?? NR}</dd>
            <dt className="text-slate-500">Competition</dt><dd>{ev?.competition ?? NR}</dd>
            <dt className="text-slate-500">Location</dt><dd>{ev?.geo ? <>{ev.geo}{SCOPE[ev.volume_scope] ?? ""}</> : NR}</dd>
            <dt className="text-slate-500">Source</dt><dd>{ev?.metric_source ?? (ev?.providers ?? [])[0] ?? NR}{ev?.retrieved_at ? ` · ${String(ev.retrieved_at).slice(0, 10)}` : ""}</dd>
            <dt className="text-slate-500">Campaign</dt><dd>{ev?.selection_status ? String(ev.selection_status).replace(/_/g, " ") : "in the plan"}</dd>
            <dt className="text-slate-500">Forecast</dt><dd>{ev ? (ev.forecast_eligible ? "used in the budget forecast" : "not used in the forecast") : "not used in the forecast"}</dd>
            <dt className="text-slate-500">Measurement</dt><dd>{ev ? (ev.measurement_status ?? (typeof ev.search_volume === "number" ? "measured" : "unmeasured")) : "not in the stored research"}</dd>
          </dl>
          {ev?.avg_cpc_note && typeof ev?.avg_cpc !== "number" && <span className="mt-1 block text-2xs text-slate-500">{ev.avg_cpc_note}</span>}
        </span>)}
    </span>
  );
}
