import { ReactNode, useEffect, useId, useRef, useState } from "react";

export function cx(...c: (string | false | null | undefined)[]) {
  return c.filter(Boolean).join(" ");
}

/* --------------------------------------------------------------------------------------------------------------- page */
export function PageHeader({ title, subtitle, actions, meta }: { title: string; subtitle?: ReactNode; actions?: ReactNode; meta?: ReactNode }) {
  return (
    <div className="mb-7 flex flex-wrap items-end justify-between gap-x-8 gap-y-3">
      <div className="min-w-0">
        <h1 className="truncate font-display text-display font-bold text-fg">{title}</h1>
        {subtitle && <p className="mt-1 max-w-3xl text-[13px] leading-5 text-muted">{subtitle}</p>}
        {meta && <div className="mt-2 flex flex-wrap items-center gap-2">{meta}</div>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

/** A titled region with no box: for content that sits directly on the canvas (lists, prose, filters). */
export function Section({ title, description, actions, children, className }: { title?: ReactNode; description?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={className}>
      {(title || actions) && (
        <header className="mb-3 flex flex-wrap items-end justify-between gap-3">
          <div className="min-w-0">
            {title && <h2 className="text-sm font-semibold text-fg">{title}</h2>}
            {description && <p className="mt-0.5 text-xs text-muted">{description}</p>}
          </div>
          {actions && <div className="flex items-center gap-2">{actions}</div>}
        </header>
      )}
      {children}
    </section>
  );
}

export function Card({ title, actions, children, className, flush, description }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; flush?: boolean; description?: ReactNode }) {
  return (
    <section className={cx("min-w-0 rounded-panel border border-rule bg-sheet", className)}>
      {(title || actions) && (
        <header className="flex min-h-[48px] flex-wrap items-center justify-between gap-x-3 gap-y-1 border-b border-rule px-5 py-3">
          <div className="min-w-0">
            <h2 className="text-sm font-semibold text-fg">{title}</h2>
            {description && <p className="text-xs text-muted">{description}</p>}
          </div>
          {actions && <div className="flex flex-wrap items-center gap-2 text-xs">{actions}</div>}
        </header>
      )}
      <div className={flush ? "" : "p-6"}>{children}</div>
    </section>
  );
}
export const Panel = Card;

/* ------------------------------------------------------------------------------------------------------------- stamps */
/** Auto Ads Pilot status stamps: a fixed set, each with a fixed colour and glyph (docs/brand design-system §03). Don't add a sixth colour.
 *  Legacy tone names are kept as aliases so callers keep working: green→signed, amber→hold, red→brake, blue→run, slate/violet→paused. */
export type StampKind = "signed" | "countersigned" | "hold" | "brake" | "run" | "paused" | "draft";
const STAMP: Record<StampKind, string> = {
  signed: "bg-signed-soft text-signed",
  countersigned: "bg-sign text-ink",
  hold: "bg-hold-soft text-hold-text",
  brake: "bg-brake-soft text-brake",
  run: "bg-run-soft text-run",
  paused: "bg-paused-soft text-paused",
  draft: "bg-transparent text-muted ring-1 ring-inset ring-rule",
};
const TONE_ALIAS: Record<string, StampKind> = { green: "signed", amber: "hold", red: "brake", blue: "run", slate: "paused", violet: "paused" };
const kindOf = (tone: string): StampKind => (tone in STAMP ? (tone as StampKind) : TONE_ALIAS[tone] ?? "paused");

function Glyph({ kind }: { kind: StampKind }) {
  if (kind === "paused") return <span aria-hidden className="inline-flex h-1.5 w-[7px] justify-between"><span className="w-0.5 bg-current" /><span className="w-0.5 bg-current" /></span>;
  return <span aria-hidden className={cx("h-1.5 w-1.5 bg-current", kind === "run" ? "animate-stamp-pulse rounded-full" : "rounded-[1px]")} />;
}

/** A mono uppercase status stamp. */
export function Stamp({ kind, children, title }: { kind: StampKind; children: ReactNode; title?: string }) {
  return (
    <span title={title} className={cx("inline-flex h-[22px] items-center gap-1.5 whitespace-nowrap rounded-stamp px-2 font-mono text-[11px] font-medium uppercase leading-none tracking-[0.04em]", STAMP[kind])}>
      <Glyph kind={kind} />{children}
    </span>
  );
}

/** Small label in a stamp colour. `dot` keeps the old API; stamps always carry their glyph. */
export function Badge({ tone = "slate", children, title }: { tone?: StampKind | "green" | "amber" | "red" | "blue" | "slate" | "violet" | string; children: ReactNode; title?: string; dot?: boolean }) {
  return <Stamp kind={kindOf(tone)} title={title}>{children}</Stamp>;
}

/** Every backend state maps to one stamp (design-system §03). */
const STATUS_STAMP: Record<string, StampKind> = {
  PENDING_APPROVAL: "hold", AWAITING_APPROVAL: "hold", AWAITING_BUDGET_DECISION: "hold", WARN: "hold", QUESTION: "hold", OPEN: "hold",
  AWAITING_WINNER: "hold", UNKNOWN: "hold", RATE_LIMITED: "hold", PARTIALLY_FEASIBLE: "hold", REVISE: "hold", MEDIUM: "hold",
  APPROVED: "countersigned",
  EXECUTED: "signed", DONE: "signed", RESOLVED: "signed", PASS: "signed", SUCCEEDED: "signed", COMPLETED: "signed", APPLIED: "signed",
  ENABLED: "signed", CONNECTED: "signed", GO: "signed", FEASIBLE: "signed", APPROVE: "signed",
  QUEUED: "run", RUNNING: "run", LIVE: "run", IN_PROGRESS: "run", PROPOSED: "run", INTERNAL: "run",
  PAUSED: "paused", AUDIT_ONLY: "paused", SHADOW: "paused", SIMULATED: "paused", EXECUTED_PAUSED: "paused", HELD: "paused", HOLD: "paused",
  INVALIDATED: "paused", EXPIRED: "paused", NOT_APPLIED: "paused", NOT_CONFIGURED: "paused", LOW: "paused",
  FAILED: "brake", EXECUTION_FAILED: "brake", VALIDATION_FAILED: "brake", FAIL: "brake", EXECUTION_BLOCKED: "brake", REJECTED: "brake",
  RECONCILE_CONFLICT: "brake", ERROR: "brake", AUTH_FAILED: "brake", UNREALISTIC: "brake", HIGH: "brake", CRITICAL: "brake", REJECT: "brake",
  DRAFT: "draft", CHANGES_REQUESTED: "draft", MIXED: "draft",
};
export const statusStamp = (v?: string | null): StampKind => (v ? STATUS_STAMP[v] ?? "paused" : "paused");
/** Legacy tone name for a status (kept for callers that colour their own elements). */
export const statusTone = (v?: string | null) => ({ signed: "green", countersigned: "green", hold: "amber", brake: "red", run: "blue", paused: "slate", draft: "slate" })[statusStamp(v)];

export function StatusBadge({ value }: { value?: string | null }) {
  if (!value) return <span className="text-muted">—</span>;
  const text = value.replace(/_/g, " ").toLowerCase();
  return <Stamp kind={statusStamp(value)} title={value}>{text.charAt(0).toUpperCase() + text.slice(1)}</Stamp>;
}

/** "Based on" evidence line: required under every AI-generated finding; names the recorded event or stored result. */
export function Evidence({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <p className={cx("flex items-baseline gap-2 font-mono text-[11.5px] text-muted", className)}>
      <span className="shrink-0 rounded-stamp border border-rule px-1.5 py-px text-[10.5px] tracking-[0.03em]">Based on</span>
      <span className="min-w-0">{children}</span>
    </p>
  );
}

/** Every result shows where its data came from. Only data retrieved from a real service is labelled LIVE. */
export function DataSourceBadge({ source }: { source?: string | null }) {
  const s = (source || "NONE").toUpperCase();
  const tone = s === "LIVE" ? "green" : s === "MIXED" ? "amber" : s === "MOCK" ? "violet" : "slate";
  const label = s === "LIVE" ? "LIVE DATA" : s === "MIXED" ? "MIXED DATA" : s === "MOCK" ? "TEST FIXTURE" : "NO DATA SOURCE";
  return <Badge tone={tone} title="Data source" dot>{label}</Badge>;
}

export type DataStatus = { state: "not_configured" | "no_account" | "no_data" | "data_available" | "historical" | "failed"; message?: string; retrieved_at?: string | null };

/** What the numbers on a screen are: current, historical (a refresh failed), missing, or blocked by a missing integration. */
export function DataStatusNotice({ status }: { status?: DataStatus | null }) {
  if (!status || status.state === "data_available") return null;
  const when = status.retrieved_at ? new Date(status.retrieved_at).toLocaleString() : "";
  switch (status.state) {
    case "not_configured":
      return <Notice tone="amber"><b>Google Ads integration is not configured.</b> Please configure and test your connection on the <a className="underline" href="/integrations">Integrations page</a>.</Notice>;
    case "no_account":
      return <Notice tone="blue">{status.message || "No Google Ads account is linked to this client yet."}</Notice>;
    case "no_data":
      return <Notice tone="blue">No Google Ads data available. {status.message}</Notice>;
    case "historical":
      return <Notice tone="amber"><b>Historical data</b> — last retrieved {when}. {status.message}</Notice>;
    default:
      return <Notice tone="red">{status.message || "Google Ads data could not be retrieved."}</Notice>;
  }
}

/* ------------------------------------------------------------------------------------------------------------ buttons */
/** Each action group gets ONE solid button. `sign` (lime) is only for countersign/approve; `primary` (ink) for everything else. */
export type ButtonVariant = "sign" | "primary" | "secondary" | "danger" | "ghost";
export const buttonCls = (variant: ButtonVariant = "secondary", size: "sm" | "md" | "lg" = "md") => cx(
  "inline-flex select-none items-center justify-center gap-2 whitespace-nowrap rounded-ctrl border font-medium leading-none transition-[background-color,border-color,transform] duration-150 active:translate-y-px disabled:cursor-not-allowed disabled:opacity-45 disabled:active:translate-y-0",
  { sm: "min-h-8 px-3 text-[13px]", md: "min-h-10 px-4 text-sm", lg: "min-h-12 px-[22px] text-base" }[size],
  {
    sign: "border-ink bg-sign font-semibold text-ink hover:bg-sign-hover",
    primary: "border-ink bg-ink text-ink-fg hover:border-ink-3 hover:bg-ink-3",
    secondary: "border-rule bg-sheet text-fg hover:border-subtle-2 hover:bg-subtle",
    danger: "border-brake bg-brake text-sheet hover:border-brake-hover hover:bg-brake-hover",
    ghost: "border-transparent bg-transparent px-2.5 text-fg hover:bg-subtle",
  }[variant]);
type BtnProps = { children: ReactNode; onClick?: () => void; variant?: ButtonVariant; disabled?: boolean; type?: "button" | "submit"; title?: string; size?: "sm" | "md" | "lg" };
export function Button({ children, onClick, variant = "secondary", disabled, type = "button", title, size = "md" }: BtnProps) {
  return (
    <button type={type} title={title} onClick={onClick} disabled={disabled} className={buttonCls(variant, size)}>
      {children}
    </button>
  );
}

/* -------------------------------------------------------------------------------------------------------------- forms */
export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="block text-sm">
      <span className="mb-1.5 block text-[13px] font-medium text-fg">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-xs leading-4 text-muted">{hint}</span>}
    </label>
  );
}

/** Group of controls (checkboxes, badges) — a fieldset, so each control keeps its own accessible name. */
export function FieldGroup({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <fieldset className="block text-sm">
      <legend className="mb-1.5 block text-[13px] font-medium text-fg">{label}</legend>
      {children}
      {hint && <span className="mt-1 block text-xs text-slate-500">{hint}</span>}
    </fieldset>
  );
}

/** Inputs: label above, focus darkens the border to ink and adds a lime halo; errors are brake red. */
export const inputCls = "block min-h-10 w-full rounded-ctrl border border-rule bg-sheet px-3 py-2 text-sm leading-5 text-fg transition-[border-color,box-shadow] placeholder:text-muted hover:border-subtle-2 focus:border-fg focus:shadow-halo focus:outline-none focus-visible:outline-none disabled:cursor-not-allowed disabled:bg-subtle disabled:text-muted aria-[invalid=true]:border-brake aria-[invalid=true]:shadow-[0_0_0_3px_oklch(0.95_0.035_27)]";

export function Input(props: React.InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} className={cx(inputCls, props.className)} />;
}
export function Textarea(props: React.TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea {...props} className={cx(inputCls, "font-[inherit]", props.className)} />;
}
export function Select({ options, ...props }: React.SelectHTMLAttributes<HTMLSelectElement> & { options: { value: string; label: string }[] }) {
  return (
    <select {...props} className={cx(inputCls, "appearance-none bg-[length:16px] bg-[right_0.5rem_center] bg-no-repeat pr-8", props.className)}
      style={{ backgroundImage: "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16' fill='none' stroke='%235c6470' stroke-width='1.4' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M5 6.5l3 3 3-3'/%3E%3C/svg%3E\")", ...props.style }}>
      {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
    </select>
  );
}

/* ------------------------------------------------------------------------------------------------------------- tables */
export function Table({ columns, rows, empty = "Nothing here yet.", onRowClick }: {
  columns: { key: string; label: string; render?: (row: any) => ReactNode; className?: string }[];
  rows: any[]; empty?: string; onRowClick?: (row: any) => void;
}) {
  // tables live inside a panel already: the empty message sits in it, without a second box
  if (!rows?.length) return <p className="py-7 text-center text-[13px] leading-5 text-muted">{empty}</p>;
  return (
    <div className="-mx-5 overflow-x-auto">
      <table className="min-w-full text-[13px]">
        <thead>
          <tr className="border-b border-rule">
            {columns.map((c) => <th key={c.key} scope="col" className={cx("whitespace-nowrap px-5 py-2.5 text-left font-mono text-[11px] font-medium uppercase tracking-[0.04em] text-muted", c.className)}>{c.label}</th>)}
          </tr>
        </thead>
        <tbody className="divide-y divide-rule">
          {rows.map((r, i) => (
            <tr key={r.id ?? i} onClick={onRowClick ? () => onRowClick(r) : undefined} tabIndex={onRowClick ? 0 : undefined}
              onKeyDown={onRowClick ? (e) => { if (e.key === "Enter") onRowClick(r); } : undefined}
              className={cx("transition-colors", onRowClick ? "cursor-pointer hover:bg-subtle focus-visible:bg-subtle focus-visible:shadow-[inset_2px_0_0_theme(colors.ink.DEFAULT)]" : "hover:bg-subtle/60")}>
              {columns.map((c) => <td key={c.key} className={cx("px-5 py-3 align-top text-fg", c.className)}>{c.render ? c.render(r) : fmt(r[c.key])}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function fmt(v: unknown): ReactNode {
  if (v === null || v === undefined || v === "") return <span className="text-muted">—</span>;
  if (typeof v === "boolean") return v ? "Yes" : "No";
  if (typeof v === "number") return <span className="tabular">{Number.isInteger(v) ? v.toLocaleString() : v.toLocaleString(undefined, { maximumFractionDigits: 2 })}</span>;
  if (typeof v === "object") return <code className="font-mono text-xs">{JSON.stringify(v)}</code>;
  return String(v);
}
export const money = (v?: number | null, currency: string | null = "USD") => {
  if (v === null || v === undefined) return "—";
  const c = (currency || "USD").toUpperCase();
  try { return new Intl.NumberFormat(undefined, { style: "currency", currency: c, maximumFractionDigits: 2 }).format(v); }
  catch { return `${c} ${v.toLocaleString(undefined, { maximumFractionDigits: 2 })}`; }
};
export const pct = (v?: number | null) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(1)}%`);
export const dt = (v?: string | null) => (v ? new Date(v).toLocaleString() : "—");
/** Short relative time for lists ("4 min ago", "Yesterday"); the absolute time stays in the title attribute. */
export function since(v?: string | null): string {
  if (!v) return "—";
  const s = Math.round((Date.now() - new Date(v).getTime()) / 1000);
  if (Number.isNaN(s)) return "—";
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  if (s < 172800) return "yesterday";
  return new Date(v).toLocaleDateString(undefined, { month: "short", day: "numeric", year: s > 300 * 86400 ? "numeric" : undefined });
}

/* ------------------------------------------------------------------------------------------------------ feedback/state */
export function EmptyState({ message, title, action }: { message: string; title?: string; action?: ReactNode }) {
  return (
    <div className="rounded-panel border border-dashed border-rule px-4 py-8 text-center">
      {title && <div className="text-sm font-medium text-fg">{title}</div>}
      <div className={cx("mx-auto max-w-md text-[13px] text-muted", title && "mt-0.5")}>{message}</div>
      {action && <div className="mt-3 flex justify-center">{action}</div>}
    </div>
  );
}

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null;
  const msg = (error as any)?.message ?? String(error);
  const reasons: string[] = (error as any)?.details?.reasons ?? [];
  const errs: any[] = (error as any)?.details?.errors ?? [];
  const notConfigured = (error as any)?.code === "integration_not_configured";
  return (
    <div role="alert" className={cx("rounded-ctrl px-3.5 py-3 text-[13px] leading-5 text-fg", notConfigured ? "bg-hold-soft" : "bg-brake-soft")}>
      <div className="font-medium">{msg}</div>
      {notConfigured && <a className="mt-1 inline-block underline" href="/integrations">Open the Integrations page</a>}
      {reasons.length > 0 && <ul className="mt-1 list-disc pl-5">{reasons.map((r) => <li key={r}>{r}</li>)}</ul>}
      {errs.length > 0 && <ul className="mt-1 list-disc pl-5">{errs.slice(0, 6).map((e, i) => <li key={i}>{e.msg ?? JSON.stringify(e)}</li>)}</ul>}
    </div>
  );
}

/** Notices are tinted panels in a stamp tone (hold / brake / run / signed); legacy tone names map onto them. */
export function Notice({ tone = "blue", children }: { tone?: "blue" | "amber" | "violet" | "green" | "red" | "hold" | "brake" | "run" | "signed"; children: ReactNode }) {
  const t = { blue: "bg-run-soft", run: "bg-run-soft", amber: "bg-hold-soft", hold: "bg-hold-soft", violet: "bg-subtle", green: "bg-signed-soft",
    signed: "bg-signed-soft", red: "bg-brake-soft", brake: "bg-brake-soft" }[tone];
  const bar = { blue: "bg-run", run: "bg-run", amber: "bg-hold-text", hold: "bg-hold-text", violet: "bg-paused", green: "bg-signed", signed: "bg-signed",
    red: "bg-brake", brake: "bg-brake" }[tone];
  return (
    <div className={cx("flex gap-2.5 rounded-ctrl px-3.5 py-3 text-[13px] leading-5 text-fg", t)}>
      <span aria-hidden className={cx("mt-[7px] h-1.5 w-1.5 shrink-0 rounded-[1px]", bar)} />
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

export function Spinner({ label = "Loading…" }: { label?: string }) {
  return (
    <div role="status" className="flex items-center gap-2 py-6 text-[13px] text-muted">
      <span aria-hidden className="h-3.5 w-3.5 animate-spin rounded-full border-[1.5px] border-rule border-t-ink" />
      {label}
    </div>
  );
}

/** Placeholder lines while a page loads; announces itself once, not per line. */
export function Skeleton({ lines = 4, className }: { lines?: number; className?: string }) {
  return (
    <div role="status" aria-label="Loading" className={cx("space-y-2.5 py-2", className)}>
      {Array.from({ length: lines }).map((_, i) => <div key={i} className="skeleton h-3.5" style={{ width: `${92 - ((i * 17) % 40)}%` }} />)}
    </div>
  );
}

/* -------------------------------------------------------------------------------------------------------------- stats */
export function Stat({ label, value, sub }: { label: string; value: ReactNode; sub?: ReactNode }) {
  return (
    <div className="min-w-0 rounded-panel border border-rule bg-sheet px-5 py-4">
      <div className="eyebrow truncate">{label}</div>
      <div className="num mt-1.5 font-display text-[26px] font-bold leading-none tracking-[-0.025em] text-fg">{value}</div>
      {sub && <div className="meta mt-1.5 truncate">{sub}</div>}
    </div>
  );
}

/** One divided strip of figures. Reads as a single instrument panel rather than a row of separate boxes. */
export function MetricStrip({ items, className }: { items: { label: string; value: ReactNode; sub?: ReactNode; emphasis?: boolean }[]; className?: string }) {
  return (
    <dl className={cx("grid overflow-hidden rounded-panel border border-rule bg-sheet", className)}
      style={{ gridTemplateColumns: `repeat(auto-fit, minmax(${items.length > 4 ? 150 : 180}px, 1fr))` }}>
      {items.map((m) => (
        <div key={m.label} className="-ml-px -mt-px min-w-0 border-l border-t border-rule px-5 py-4">
          <dt className="eyebrow truncate">{m.label}</dt>
          <dd className={cx("num mt-1.5 font-display font-bold leading-none tracking-[-0.025em] text-fg", m.emphasis ? "text-[34px]" : "text-[26px]")}>{m.value}</dd>
          {m.sub && <dd className="meta mt-1.5 truncate">{m.sub}</dd>}
        </div>))}
    </dl>
  );
}

export function JsonBlock({ value, maxHeight = 360 }: { value: unknown; maxHeight?: number }) {
  return <pre className="pane-scroll-dark overflow-auto rounded-panel bg-ink p-3.5 font-mono text-xs leading-relaxed text-ink-fg" style={{ maxHeight }}>{JSON.stringify(value, null, 2)}</pre>;
}

/* -------------------------------------------------------------------------------------------------------------- tabs */
export function Tabs({ tabs }: { tabs: { key: string; label: string; content: ReactNode }[] }) {
  const [active, setActive] = useState(tabs[0]?.key);
  return (
    <div>
      <div role="tablist" className="pane-scroll mb-5 flex gap-1 overflow-x-auto border-b border-rule">
        {tabs.map((t) => (
          <button key={t.key} type="button" role="tab" onClick={() => setActive(t.key)} aria-selected={active === t.key}
            className={cx("-mb-px whitespace-nowrap border-b-2 px-3 py-2.5 text-[13px] font-medium transition-colors",
              active === t.key ? "border-fg text-fg" : "border-transparent text-muted hover:rounded-t-ctrl hover:bg-subtle hover:text-fg")}>
            {t.label}
          </button>
        ))}
      </div>
      <div role="tabpanel">{tabs.find((t) => t.key === active)?.content}</div>
    </div>
  );
}

/* ------------------------------------------------------------------------------------------------------------ dialogs */
/** Closes on Escape and returns focus to whatever opened it. */
export function useDialogKeys(open: boolean, onClose: () => void) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const prev = document.activeElement as HTMLElement | null;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } };
    window.addEventListener("keydown", onKey);
    const first = ref.current?.querySelector<HTMLElement>("[data-autofocus], input, select, textarea, button");
    first?.focus?.();
    return () => { window.removeEventListener("keydown", onKey); prev?.focus?.(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  return ref;
}

export function ConfirmDialog({ open, title, body, confirmLabel = "Confirm", tone = "primary", onConfirm, onCancel, children, busy = false, busyLabel = "Working…" }: {
  open: boolean; title: string; body?: ReactNode; confirmLabel?: string; tone?: "primary" | "danger" | "sign"; onConfirm: () => void; onCancel: () => void; children?: ReactNode;
  /** While the action runs the confirm button is disabled, so a slow request can't be sent twice. */
  busy?: boolean; busyLabel?: string;
}) {
  const id = useId();
  const ref = useDialogKeys(open, onCancel);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-ink/45 p-0 backdrop-blur-[1px] sm:items-center sm:p-4" role="dialog" aria-modal="true" aria-labelledby={id}
      onMouseDown={(e) => { if (e.target === e.currentTarget) onCancel(); }}>
      <div ref={ref} className="w-full max-w-lg animate-dialog-in rounded-t-panel bg-sheet shadow-pop sm:rounded-panel">
        <div className={cx("px-5 pt-5", tone === "danger" && "border-t-[3px] border-brake sm:rounded-t-panel")}>
          <h3 id={id} className="font-display text-xl font-bold text-fg">{title}</h3>
          {body && <div className="mt-2 text-[13px] leading-5 text-muted">{body}</div>}
          {children && <div className="mt-3">{children}</div>}
        </div>
        <div className="mt-5 flex justify-end gap-2 rounded-b-panel border-t border-rule bg-subtle/60 px-5 py-3">
          <Button variant="ghost" onClick={onCancel}>Cancel</Button>
          <Button variant={tone} onClick={busy ? undefined : onConfirm} disabled={busy}>{busy ? busyLabel : confirmLabel}</Button>
        </div>
      </div>
    </div>
  );
}

export function KV({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-1 gap-x-8 text-[13px] sm:grid-cols-2">
      {items.map(([k, v]) => (
        <div key={k} className="flex items-baseline justify-between gap-4 border-b border-rule py-2">
          <dt className="shrink-0 text-muted">{k}</dt>
          <dd className="min-w-0 break-words text-right font-medium text-fg">{v}</dd>
        </div>
      ))}
    </dl>
  );
}
