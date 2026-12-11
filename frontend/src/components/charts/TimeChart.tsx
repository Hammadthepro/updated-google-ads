import { useEffect, useMemo, useRef, useState } from "react";
import type { KeyboardEvent, PointerEvent } from "react";
import { cx } from "../ui";

/** Categorical series colours: the Auto Ads Pilot series hues re-stepped to pass the dataviz palette checks
 *  (lightness band, chroma floor, colour-blind separation; validated on the sheet surface #fcfdff). Assigned in this fixed order,
 *  never cycled: a fifth series and beyond fold into "Other" (OTHER). Lime is never used: it means "signed". */
export const SERIES_COLORS = ["#305eb7", "#00a6c7", "#d27908", "#a34f9e"] as const;
export const OTHER_COLOR = "#8a919c";
const GRID = "#e6e8ec"; // a hairline one step off the sheet surface
const SURFACE = "#fcfdff";

export type Series = { key: string; name: string; values: (number | null)[]; color?: string };

const shortDate = (iso: string) => {
  const d = new Date(iso + "T00:00:00Z");
  return isNaN(d.getTime()) ? iso : d.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
};

/** 0..max rounded up to a 1/2/5 × 10^n step, 4 intervals (no 2.5 step: counts would get labels like 2.5 → "3"). */
function niceScale(max: number): { top: number; ticks: number[] } {
  if (!(max > 0)) return { top: 1, ticks: [0, 1] };
  const raw = max / 4;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? 10 * mag;
  return { top: step * 4, ticks: [0, 1, 2, 3, 4].map((i) => +(i * step).toFixed(10)) };
}

function useWidth<T extends HTMLElement>(fallback = 640) {
  const ref = useRef<T>(null);
  const [w, setW] = useState(fallback);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([e]) => e.contentRect.width > 0 && setW(Math.round(e.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w] as const;
}

/**
 * A daily time chart: one measure, one y-axis (never two). `kind="bar"` for counts per day, `"line"` for trends and for several
 * series. Hover or arrow keys move a crosshair; the tooltip lists every series on that day. A table view holds every value.
 */
export function TimeChart({ title, caption, dates, series, kind = "line", format, height = 180, partialLast = false }: {
  title: string; caption?: string; dates: string[]; series: Series[]; kind?: "line" | "bar";
  format: (v: number) => string; height?: number; partialLast?: boolean;
}) {
  const [wrapRef, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const colored = series.map((s, i) => ({ ...s, color: s.color ?? SERIES_COLORS[i] ?? OTHER_COLOR }));
  const max = Math.max(0, ...colored.flatMap((s) => s.values.map((v) => v ?? 0)));
  const { top, ticks } = niceScale(max);
  const empty = !colored.some((s) => s.values.some((v) => (v ?? 0) > 0));

  const pad = { l: 56, r: 12, t: 8, b: 24 };
  const W = Math.max(width, 240), H = height;
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  const n = dates.length;
  const x = (i: number) => pad.l + (n <= 1 ? iw / 2 : kind === "bar" ? (i + 0.5) * (iw / n) : (i / (n - 1)) * iw);
  const y = (v: number) => pad.t + ih - (v / top) * ih;
  const xTicks = useMemo(() => {
    const want = Math.min(n, Math.max(2, Math.floor(iw / 90)));
    const step = Math.max(1, Math.round((n - 1) / (want - 1)));
    const out: number[] = [];
    for (let i = 0; i < n; i += step) out.push(i);
    if (n && out[out.length - 1] !== n - 1 && (n - 1 - out[out.length - 1]) * (iw / n) > 40) out.push(n - 1);
    return out;
  }, [n, iw]);

  const pick = (e: PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    const i = kind === "bar" ? Math.floor(((px - pad.l) / iw) * n) : Math.round(((px - pad.l) / iw) * (n - 1));
    setHover(Math.min(n - 1, Math.max(0, i)));
  };
  const onKey = (e: KeyboardEvent<SVGSVGElement>) => {
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault();
      setHover((h) => Math.min(n - 1, Math.max(0, (h ?? (e.key === "ArrowRight" ? -1 : n)) + (e.key === "ArrowRight" ? 1 : -1))));
    }
    if (e.key === "Escape") setHover(null);
  };
  const barW = Math.max(2, iw / Math.max(n, 1) - 2); // a 2px surface gap between adjacent bars
  const dayLabel = (i: number) => shortDate(dates[i]) + (partialLast && i === n - 1 ? " (today, so far)" : "");

  return (
    <figure className="min-w-0" data-testid={`chart-${title}`}>
      <figcaption className="mb-2 flex items-baseline justify-between gap-3">
        <span className="min-w-0">
          <span className="block text-sm font-semibold text-fg">{title}</span>
          {caption && <span className="block text-xs text-muted">{caption}</span>}
        </span>
        <button type="button" onClick={() => setTable((t) => !t)} aria-pressed={table}
          className="shrink-0 text-xs font-medium text-muted hover:text-fg">{table ? "Show chart" : "Show table"}</button>
      </figcaption>
      {colored.length >= 2 && !table && (
        <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted" aria-label="Legend">
          {colored.map((s) => <li key={s.key} className="flex items-center gap-1.5"><span aria-hidden className="inline-block h-0.5 w-3.5 rounded" style={{ background: s.color }} />{s.name}</li>)}
        </ul>)}
      {table ? (
        <div className="max-h-64 overflow-auto rounded-ctrl border border-rule">
          <table className="w-full text-xs">
            <thead className="sticky top-0 bg-subtle text-muted"><tr><th className="px-3 py-1.5 text-left font-medium">Day</th>
              {colored.map((s) => <th key={s.key} className="px-3 py-1.5 text-right font-medium">{s.name}</th>)}</tr></thead>
            <tbody>{dates.map((d, i) => <tr key={d} className="border-t border-rule"><td className="px-3 py-1 text-fg">{dayLabel(i)}</td>
              {colored.map((s) => <td key={s.key} className="tabular px-3 py-1 text-right text-fg">{s.values[i] == null ? "—" : format(s.values[i] as number)}</td>)}</tr>)}</tbody>
          </table>
        </div>
      ) : (
        <div ref={wrapRef} className="relative">
          <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" tabIndex={0}
            aria-label={`${title}. ${empty ? "No activity in this period." : `Use the left and right arrow keys to read each day, or show the table.`}`}
            onPointerMove={pick} onPointerLeave={() => setHover(null)} onKeyDown={onKey} onBlur={() => setHover(null)}
            className="block h-auto touch-none rounded outline-none focus-visible:ring-2 focus-visible:ring-run/40">
            {ticks.map((t) => <g key={t}>
              <line x1={pad.l} x2={W - pad.r} y1={y(t)} y2={y(t)} stroke={GRID} strokeWidth={1} />
              <text x={pad.l - 8} y={y(t)} dy="0.32em" textAnchor="end" className="fill-muted tabular" fontSize={11}>{format(t)}</text>
            </g>)}
            {xTicks.map((i) => <text key={i} x={x(i)} y={H - 6} textAnchor={i === 0 && kind === "line" ? "start" : i === n - 1 && kind === "line" ? "end" : "middle"}
              className="fill-muted" fontSize={11}>{shortDate(dates[i])}</text>)}
            {kind === "bar" ? colored.slice(0, 1).map((s) => s.values.map((v, i) => {
              const val = v ?? 0;
              if (val <= 0) return null;
              const h = Math.max(1, ih - (y(val) - pad.t)), bx = x(i) - barW / 2, by = y(val), r = Math.min(4, barW / 2, h);
              // rounded data-end (top), square at the baseline
              const d = `M${bx},${by + h} V${by + r} Q${bx},${by} ${bx + r},${by} H${bx + barW - r} Q${bx + barW},${by} ${bx + barW},${by + r} V${by + h} Z`;
              return <path key={i} d={d} fill={s.color} opacity={hover == null || hover === i ? (partialLast && i === n - 1 ? 0.55 : 1) : 0.45} />;
            })) : colored.map((s) => {
              let d = "", pen = false;  // a missing day breaks the line instead of drawing through it
              s.values.forEach((v, i) => { if (v == null) { pen = false; return; } d += `${pen ? "L" : "M"}${x(i)},${y(v)} `; pen = true; });
              return <path key={s.key} d={d} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />;
            })}
            {kind === "line" && hover != null && <line x1={x(hover)} x2={x(hover)} y1={pad.t} y2={pad.t + ih} stroke="#5c6470" strokeWidth={1} />}
            {kind === "line" && hover != null && colored.map((s) => s.values[hover] == null ? null :
              <circle key={s.key} cx={x(hover)} cy={y(s.values[hover] as number)} r={4} fill={s.color} stroke={SURFACE} strokeWidth={2} />)}
          </svg>
          {empty && <p className="pointer-events-none absolute inset-0 flex items-center justify-center text-xs text-muted">No activity in this period.</p>}
          {hover != null && !empty && (
            <div role="status" className="pointer-events-none absolute top-0 z-10 min-w-[140px] rounded-ctrl border border-rule bg-sheet px-3 py-2 text-xs shadow-pop"
              style={{ left: Math.min(Math.max(x(hover) / W * 100, 0), 100) + "%", transform: `translateX(${x(hover) / W > 0.6 ? "calc(-100% - 10px)" : "10px"})` }}>
              <div className="mb-1 text-muted">{dayLabel(hover)}</div>
              {colored.map((s) => <div key={s.key} className="flex items-center gap-2">
                <span aria-hidden className="inline-block h-0.5 w-3 rounded" style={{ background: s.color }} />
                <strong className="tabular font-semibold text-fg">{s.values[hover] == null ? "—" : format(s.values[hover] as number)}</strong>
                <span className={cx("text-muted", colored.length === 1 && "sr-only")}>{s.name}</span></div>)}
            </div>)}
        </div>
      )}
    </figure>
  );
}
