import { useState } from "react";

export type Point = { date: string; value: number | null };

/** One metric over time: a single series on one axis (no legend; the title names it), 2px line, days without data drawn as gaps (never
 *  as zero), a crosshair + tooltip on hover/focus, and a table view for screen readers and exact values. */
export function TrendChart({ title, points, format, height = 140 }: { title: string; points: Point[]; format: (v: number) => string; height?: number }) {
  const [hover, setHover] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const W = 600, H = height, padL = 8, padR = 8, padT = 10, padB = 20;
  const vals = points.map((p) => p.value).filter((v): v is number => typeof v === "number");
  const hasData = vals.length > 0;
  const max = Math.max(1e-9, ...vals);
  const x = (i: number) => padL + (points.length <= 1 ? 0 : (i * (W - padL - padR)) / (points.length - 1));
  const y = (v: number) => padT + (H - padT - padB) * (1 - v / max);
  // contiguous runs of days with data become separate line segments: a missing day is a gap
  const runs: number[][] = [];
  points.forEach((p, i) => { if (typeof p.value === "number") { if (!runs.length || points[i - 1]?.value == null) runs.push([]); runs[runs.length - 1].push(i); } });
  const h = hover !== null ? points[hover] : null;
  const total = vals.reduce((a, b) => a + b, 0);
  return (
    <figure className="min-w-0 rounded-lg border border-slate-200 bg-white p-3" aria-label={title}>
      <figcaption className="mb-1 flex items-baseline justify-between gap-2 text-xs">
        <span className="font-medium text-slate-700">{title}</span>
        <span className="flex items-center gap-2 text-slate-500">{hasData ? `total ${format(total)}` : ""}
          <button type="button" className="underline" onClick={() => setTable(!table)} aria-pressed={table}>{table ? "Chart" : "Table"}</button></span>
      </figcaption>
      {!hasData ? <p className="py-6 text-center text-xs text-slate-500">No data for this period.</p> : table ? (
        <div className="max-h-48 overflow-y-auto"><table className="w-full text-xs"><caption className="sr-only">{title}</caption>
          <thead><tr className="text-slate-500"><th className="text-left font-normal">Day</th><th className="text-right font-normal">{title}</th></tr></thead>
          <tbody>{points.map((p) => <tr key={p.date}><td>{p.date}</td><td className="text-right">{p.value == null ? "no data" : format(p.value)}</td></tr>)}</tbody></table></div>
      ) : (
        <div className="relative">
          <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full text-brand-600" role="img" aria-label={`${title}: ${points.length} days, total ${format(total)}`}
            onMouseLeave={() => setHover(null)}>
            <line x1={padL} x2={W - padR} y1={H - padB} y2={H - padB} className="stroke-slate-200" strokeWidth={1} />
            <line x1={padL} x2={W - padR} y1={y(max)} y2={y(max)} className="stroke-slate-100" strokeWidth={1} />
            {runs.map((r, k) => r.length === 1
              ? <circle key={k} cx={x(r[0])} cy={y(points[r[0]].value as number)} r={3} fill="currentColor" />
              : <polyline key={k} points={r.map((i) => `${x(i)},${y(points[i].value as number)}`).join(" ")} fill="none" stroke="currentColor"
                  strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />)}
            {h && <line x1={x(hover!)} x2={x(hover!)} y1={padT} y2={H - padB} className="stroke-slate-300" strokeWidth={1} />}
            {h && typeof h.value === "number" && <circle cx={x(hover!)} cy={y(h.value)} r={4} fill="currentColor" className="stroke-white" strokeWidth={2} />}
            {points.map((p, i) => (  // hit targets wider than the mark: one per day
              <rect key={p.date} x={x(i) - (W / Math.max(points.length, 1)) / 2} y={0} width={W / Math.max(points.length, 1)} height={H} fill="transparent"
                onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)} tabIndex={-1}><title>{`${p.date}: ${p.value == null ? "no data" : format(p.value)}`}</title></rect>))}
            <text x={padL} y={H - 4} className="fill-slate-400 text-[10px]">{points[0]?.date}</text>
            <text x={W - padR} y={H - 4} textAnchor="end" className="fill-slate-400 text-[10px]">{points[points.length - 1]?.date}</text>
            <text x={W - padR} y={y(max) - 2} textAnchor="end" className="fill-slate-400 text-[10px]">{format(max)}</text>
          </svg>
          {h && <div className="pointer-events-none absolute left-2 top-1 rounded bg-white/95 px-2 py-1 text-xs text-slate-700 shadow-sm ring-1 ring-slate-200">
            {h.date}: <b>{h.value == null ? "no data" : format(h.value)}</b></div>}
        </div>
      )}
    </figure>
  );
}
