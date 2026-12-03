import { useState } from "react";
import { api } from "../../api/client";
import { useAction } from "../../lib/hooks";
import { Badge, Card, ConfirmDialog, ErrorBox, Textarea } from "../../components/ui";

const MODES: { value: string; label: string; text: string }[] = [
  { value: "read_only", label: "Real account — read-only", text: "Real Google Ads data is read. No campaign write is possible in this mode. This is the default." },
  { value: "execution", label: "Validated execution", text: "Real reads plus approved, validated writes. Campaigns are created PAUSED; enabling needs a separate approval. Also needs both safety keys." },
];
export function ModePanel({ mode, canManage, googleOk }: { mode: any; canManage: boolean; googleOk: boolean }) {
  const [target, setTarget] = useState("");
  const [reason, setReason] = useState("");
  const change = useAction(() => api.put("/integrations/mode", { mode: target, reason }), [["integrations"], ["integrations-mode"], ["integrations-health"], ["integration-banner"]]);
  return (
    <Card title="Operating mode" actions={<Badge tone={mode.mode === "read_only" ? "run" : "hold"}>{mode.label}</Badge>}>
      <div className="grid gap-3 md:grid-cols-2">
        {MODES.map((m) => (
          <button key={m.value} disabled={!canManage || m.value === mode.mode} onClick={() => setTarget(m.value)} aria-pressed={m.value === mode.mode}
            className={`rounded-ctrl border p-3 text-left text-sm transition ${m.value === mode.mode ? "border-ink bg-subtle shadow-[inset_2px_0_0_theme(colors.ink.DEFAULT)]" : "border-rule hover:bg-subtle"} disabled:cursor-default`}>
            <div className="font-semibold text-fg">{m.label}{m.value === mode.mode && <span className="ml-2 meta">current</span>}</div>
            <div className="mt-1 text-muted">{m.text}</div>
          </button>
        ))}
      </div>
      <div className="mt-4 grid gap-2 text-sm sm:grid-cols-3">
        <div>Real reads: <b>{mode.real_reads ? "yes" : "no"}</b></div>
        <div>Safety key 1 (server environment): <b>{mode.write_keys.environment_enabled ? "on" : "off"}</b></div>
        <div>Safety key 2 (Super Admin authorization): <b>{mode.write_keys.super_admin_authorized ? "on" : "off"}</b></div>
      </div>
      <p className="mt-2 text-sm text-muted">Real campaign writes possible right now: <b className={mode.real_writes_possible ? "text-brake" : "text-signed"}>{mode.real_writes_possible ? "YES" : "NO"}</b>. {mode.explanation}</p>
      {!googleOk && <p className="mt-1 text-xs text-muted">Validated execution unlocks once Google Ads passes Test Connection (client account read) and is enabled.</p>}
      <ConfirmDialog open={!!target} title={`Switch to “${MODES.find((m) => m.value === target)?.label}”?`} tone={target === "execution" ? "danger" : "primary"} confirmLabel="Switch mode"
        body={MODES.find((m) => m.value === target)?.text} onCancel={() => { setTarget(""); change.reset(); }}
        onConfirm={() => change.mutate({}, { onSuccess: () => setTarget("") })}>
        <Textarea rows={2} placeholder="Reason (saved in the activity log)" value={reason} onChange={(e) => setReason(e.target.value)} />
        <div className="mt-2"><ErrorBox error={change.error} /></div>
      </ConfirmDialog>
    </Card>
  );
}
