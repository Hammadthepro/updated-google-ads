import type { ReactNode } from "react";
import { cx, DataSourceBadge, Evidence, Notice, Stamp, StatusBadge } from "./ui";

/** Flatten a state object into dotted-path leaves so two states can be diffed line by line. */
function leaves(v: any, path = "", out: Record<string, string> = {}): Record<string, string> {
  if (v && typeof v === "object") {
    const keys = Object.keys(v);
    if (!keys.length) out[path] = Array.isArray(v) ? "[]" : "{}";
    keys.forEach((k) => leaves(v[k], path ? `${path}.${k}` : k, out));
  } else if (path) out[path] = JSON.stringify(v);
  return out;
}

export type DiffLine = { kind: "add" | "del" | "ctx"; text: string };
const MAX_LINES = 40;

/** Exact change as +/− lines: only fields that differ between the current and the proposed state. */
export function diffLines(current: any, proposed: any): DiffLine[] {
  const a = leaves(current ?? {}), b = leaves(proposed ?? {});
  const lines: DiffLine[] = [];
  for (const k of new Set([...Object.keys(a), ...Object.keys(b)])) {
    if (a[k] === b[k]) continue;
    if (k in a) lines.push({ kind: "del", text: `- ${k}: ${a[k]}` });
    if (k in b) lines.push({ kind: "add", text: `+ ${k}: ${b[k]}` });
  }
  return lines.length > MAX_LINES ? [...lines.slice(0, MAX_LINES), { kind: "ctx", text: `  … ${lines.length - MAX_LINES} more` }] : lines;
}

export function PayloadDiff({ current, proposed }: { current: any; proposed: any }) {
  const lines = diffLines(current, proposed);
  return (
    <div role="region" aria-label="Payload diff" className="overflow-x-auto rounded-ctrl border border-rule bg-paper py-2.5 font-mono text-xs leading-[1.75]">
      {lines.length === 0 ? <div className="whitespace-pre px-3.5 text-muted">No field-level difference recorded; see the exact payload below.</div>
        : lines.map((l, i) => <div key={i} className={cx("whitespace-pre px-3.5", l.kind === "add" && "bg-signed-soft text-signed", l.kind === "del" && "bg-brake-soft text-brake", l.kind === "ctx" && "text-muted")}>{l.text}</div>)}
    </div>
  );
}

const SEV_TONE: Record<string, "brake" | "hold" | "run"> = { HIGH: "brake", CRITICAL: "brake", MEDIUM: "hold", LOW: "run" };

/** The approval card (design-system "Patterns — The approval card"): stamps, context, the change, exact diff, findings, evidence, action bar. */
export function ApprovalCard({ a, ctx, publishesPaused, blockedReason, actions, notices }: {
  a: any; ctx: any; publishesPaused: boolean; blockedReason?: string; actions: ReactNode; notices?: ReactNode;
}) {
  const ch = ctx.challenger;
  const objections: any[] = (ch?.objections ?? []).filter((o: any) => o.message);
  const place = ctx.geo ?? ctx.location ?? null;
  return (
    <article aria-label="Approval card" className="overflow-hidden rounded-panel border border-rule bg-sheet">
      <div className="space-y-4 px-6 pb-5 pt-5">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge value={a.status} />
          <DataSourceBadge source={a.source_type} />
          {publishesPaused && <Stamp kind="paused">Publishes paused</Stamp>}
        </div>
        <p className="meta">{[ctx.client_name, a.approval_type, place].filter(Boolean).join(" · ")}{(ctx.client_name || a.approval_type || place) && " / "}{a.id}</p>
        <h3 className="font-display text-h3 font-bold text-fg">{a.title}</h3>
        <p className="meta">Version {a.payload_version} · requested by {a.requested_by_email}</p>
        {notices}
        <div><div className="mb-2 text-[13px] font-semibold text-fg">Exact change</div><PayloadDiff current={a.current_state} proposed={a.proposed_state} /></div>
        {objections.length > 0 && (
          <div className="space-y-2" aria-label="Challenger findings at approval">
            <div className="text-[13px] font-semibold text-fg">Independent Challenger</div>
            {objections.slice(0, 5).map((o, i) => <Notice key={i} tone={SEV_TONE[String(o.severity).toUpperCase()] ?? "run"}><b>{o.severity}</b> · {o.message}</Notice>)}
          </div>)}
        {ch?.verdict && <Evidence>Challenger review of plan v{ch.reviewed_version ?? ctx.plan_version ?? 1}{ch.provider ? ` · ${ch.provider}${ch.model ? `/${ch.model}` : ""}` : ""} · payload hash {a.payload_hash.slice(0, 12)}…</Evidence>}
      </div>
      <div className="flex flex-wrap items-center justify-end gap-2 border-t border-rule bg-paper px-6 py-4" role="group" aria-label="Approval actions">
        {blockedReason && <span className="meta mr-auto" role="note">{blockedReason}</span>}
        {actions}
      </div>
    </article>
  );
}
