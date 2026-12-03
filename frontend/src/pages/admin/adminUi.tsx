import { ReactNode, useId, useState } from "react";
import { Button, Input, Stamp, StampKind, cx, useDialogKeys } from "../../components/ui";

/** Platform-admin status words (workspace, subscription, webhook, provider) -> the one stamp each maps to (design-system §03). */
const KIND: Record<string, StampKind> = {
  active: "signed", paid: "signed", processed: "signed", connected: "signed",
  past_due: "hold", received: "hold", untested: "hold", scheduled_cancel: "hold",
  trialing: "run",
  failed: "brake", suspended: "brake", unpaid: "brake",
  ignored: "paused", canceled: "paused", free: "paused", expired: "paused", inactive: "paused",
};
export const adminKind = (v?: string | null): StampKind => KIND[(v ?? "").toLowerCase()] ?? "paused";

export function AdminStatus({ value, label }: { value?: string | null; label?: string }) {
  if (!value) return <span className="text-muted">—</span>;
  const text = (label ?? value).replace(/_/g, " ").toLowerCase();
  return <Stamp kind={adminKind(value)} title={value}>{text.charAt(0).toUpperCase() + text.slice(1)}</Stamp>;
}

/** Kit chips: `rounded-full bg-subtle`, pressed = ink. */
export function FilterChips({ label, value, options, onChange }: { label: string; value: string; options: { value: string; label: string }[]; onChange: (v: string) => void }) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap gap-1.5">
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={value === o.value} onClick={() => onChange(o.value)}
          className={cx("inline-flex h-7 items-center rounded-full px-3 text-xs font-medium transition-colors",
            value === o.value ? "bg-ink text-ink-fg" : "bg-subtle text-fg hover:bg-subtle-2")}>{o.label}</button>))}
    </div>
  );
}

/** Search + chips row that sits on top of a panel's table, hairline below. */
export function Toolbar({ children }: { children: ReactNode }) {
  return <div className="flex flex-wrap items-center gap-3 border-b border-rule px-4 py-3">{children}</div>;
}

/** Role pill from the prototype: subtle, ink for Super Admin. */
export function RoleChip({ role, label }: { role: string; label: string }) {
  return <span className={cx("inline-flex h-6 items-center whitespace-nowrap rounded-full border px-2.5 text-xs",
    role === "SUPER_ADMIN" ? "border-ink bg-ink text-ink-fg" : role === "ADMIN" ? "border-rule bg-subtle-2" : "border-rule bg-subtle")}>{label}</span>;
}

/** Label/value rows for a narrow drawer. */
export function DrawerRows({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[110px_minmax(0,1fr)] gap-x-3 gap-y-2.5 text-[13px]">
      {items.map(([k, v]) => <div key={k} className="contents"><dt className="text-muted">{k}</dt><dd className="min-w-0 break-words text-fg">{v}</dd></div>)}
    </dl>
  );
}

/** Danger zone from the prototype: brake-tinted box with a heading, an explanation and one danger action. */
export function DangerZone({ title, text, children }: { title: string; text: string; children: ReactNode }) {
  return (
    <div className="rounded-ctrl border border-brake-soft bg-brake-soft/50 p-3.5">
      <h4 className="text-[13px] font-semibold text-brake">{title}</h4>
      <p className="mb-3 mt-1 text-[12.5px] leading-5 text-muted">{text}</p>
      {children}
    </div>
  );
}

/** Destructive admin actions are confirmed by typing the target's name (kit rule). Same shell as the shared ConfirmDialog, but its
 *  confirm button stays disabled until the typed text matches, which the shared dialog cannot do. */
export function TypedConfirmDialog({ open, title, body, name, confirmLabel, onConfirm, onCancel, children }: {
  open: boolean; title: string; body?: ReactNode; name: string; confirmLabel: string; onConfirm: () => void; onCancel: () => void; children?: ReactNode;
}) {
  const id = useId();
  const [typed, setTyped] = useState("");
  const cancel = () => { setTyped(""); onCancel(); };
  const ref = useDialogKeys(open, cancel);
  if (!open) return null;
  const ok = typed.trim() === name;
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-ink/45 p-0 backdrop-blur-[1px] sm:items-center sm:p-4" role="dialog" aria-modal="true" aria-labelledby={id}
      onMouseDown={(e) => { if (e.target === e.currentTarget) cancel(); }}>
      <div ref={ref} className="w-full max-w-lg animate-dialog-in rounded-t-panel bg-sheet shadow-pop sm:rounded-panel">
        <div className="border-t-[3px] border-brake px-5 pt-5 sm:rounded-t-panel">
          <h3 id={id} className="font-display text-xl font-bold text-fg">{title}</h3>
          {body && <div className="mt-2 text-[13px] leading-5 text-muted">{body}</div>}
          {children && <div className="mt-3">{children}</div>}
          <label className="mt-4 block text-sm">
            <span className="mb-1.5 block text-[13px] font-medium text-fg">Type <b className="font-mono">{name}</b> to confirm</span>
            <Input autoComplete="off" value={typed} onChange={(e) => setTyped(e.target.value)} />
          </label>
        </div>
        <div className="mt-5 flex justify-end gap-2 rounded-b-panel border-t border-rule bg-subtle/60 px-5 py-3">
          <Button variant="ghost" onClick={cancel}>Cancel</Button>
          <Button variant="danger" disabled={!ok} onClick={() => { setTyped(""); onConfirm(); }}>{confirmLabel}</Button>
        </div>
      </div>
    </div>
  );
}
