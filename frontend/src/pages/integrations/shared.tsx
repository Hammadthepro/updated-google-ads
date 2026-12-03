import { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import { Badge, Button, cx, dt, Notice } from "../../components/ui";

export const LABEL_TONE: Record<string, string> = {
  Connected: "green", "Connection failed": "red", "Rate limited": "amber", "Configured, not tested": "blue", "Not tested": "blue", "Not configured": "slate", Disabled: "slate",
  Configured: "blue", "Blocked by dependency": "amber", "Requires approval": "amber", Testing: "blue",
  "Verified by signing in": "green", "Not verified — sign in with Google to verify": "slate",
  // why a test failed (backend integration_errors categories); never green
  "Invalid credentials": "red", "Authentication failed": "red", "Permission denied": "red", "API access not enabled": "amber",
  "Provider unavailable": "amber", "Connection test failed": "red", "Credentials unreadable": "red", "Partly connected": "amber",
};
/** Labels that mean the last real test failed (all counted under "Connection failed" in the health strip, except Rate limited). */
export const FAILURE_LABELS = ["Connection failed", "Invalid credentials", "Authentication failed", "Permission denied", "API access not enabled",
  "Provider unavailable", "Connection test failed", "Credentials unreadable"];
export const bucket = (label: string) => (FAILURE_LABELS.includes(label) ? "Connection failed" : label);

/** Why the integration is not working: the category, what the provider said and what to do. */
export function FailureNotice({ failure }: { failure?: { code: string; label: string; detail?: string; action?: string } | null }) {
  if (!failure) return null;
  return (
    <div className="mt-3" role="alert"><Notice tone={failure.code === "rate_limited" || failure.code === "provider_unavailable" || failure.code === "api_not_enabled" ? "amber" : "red"}>
      <b>{failure.label}.</b> {failure.detail}
      {failure.action && <div className="mt-1 text-xs">{failure.action}</div>}
    </Notice></div>
  );
}
export const SOURCE_TONE: Record<string, string> = { saved: "green", environment: "blue", default: "slate", missing: "red" };
export const SOURCE_LABEL: Record<string, string> = { saved: "saved here", environment: "from deployment (.env)", default: "default", missing: "missing" };
export const SUB_TONE: Record<string, string> = { PASSED: "green", FAILED: "red", SKIPPED: "slate", NOT_TESTED: "amber" };
export const SUB_LABEL: Record<string, string> = { PASSED: "Passed", FAILED: "Failed", SKIPPED: "Skipped", NOT_TESTED: "Not tested" };
export const NOT_CHAT = /whisper|orpheus|prompt-guard|safeguard|tts|guard|embed/i;

/** Two pills: is it configured, and is it connected. Connected is shown ONLY after a real successful request. */
export function StatusPills({ item }: { item: any }) {
  const d = item.display;
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      <Badge tone={d.config === "Not configured" ? "slate" : "green"} title="Are all required settings present (from .env or saved here)?">{d.config}</Badge>
      {d.label !== "Not configured" && <Badge tone={LABEL_TONE[d.label] ?? "slate"} title={d.testable ? "Connection status from the last REAL request" : "There is no automatic test: only a real sign-in proves it, and that is not a health check"}>{d.label}</Badge>}
      {item.deployment_managed && <Badge tone="slate" title="Set by whoever deploys the application; cannot be edited on this page">Deployment-managed</Badge>}
    </span>
  );
}

export const yesNo = (v: boolean | null | undefined, yes: string, no: string) => (v === true ? yes : v === false ? no : "not determined");

/** What the last test really established. A test without credentials is never run, so it never appears here as a test. */
export function TestFacts({ item }: { item: any }) {
  const t = item.test;
  if (!item.display?.testable) return null;
  if (!t) return <p className="mt-2 text-xs text-muted">Never tested{item.missing?.length ? " — add the missing settings first; a test needs them" : ""}.</p>;
  return (
    <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-0.5 text-xs text-muted sm:grid-cols-3" aria-label="Last test">
      <div><dt className="inline text-muted">Last test </dt><dd className="inline">{dt(t.at || item.last_test_at)}</dd></div>
      <div><dt className="inline text-muted">Last success </dt><dd className="inline">{item.last_success_at ? dt(item.last_success_at) : "never"}</dd></div>
      <div><dt className="inline text-muted">Credentials </dt><dd className="inline">{t.credentials_present ? "present" : "missing"}</dd></div>
      <div><dt className="inline text-muted">Provider contacted </dt><dd className="inline">{t.contacted ? "yes" : "no"}</dd></div>
      <div><dt className="inline text-muted">Authentication </dt><dd className="inline">{yesNo(t.authenticated, "succeeded", "failed")}</dd></div>
      <div><dt className="inline text-muted">Capability </dt><dd className="inline">{yesNo(t.capability_available, "available", "not available")}</dd></div>
      {t.failure_reason && <div className="col-span-full text-brake">Failure: {t.failure_reason}</div>}
    </dl>
  );
}

export function StepList({ steps }: { steps: any[] }) {
  if (!steps?.length) return null;
  return (
    <ol className="mt-3 space-y-1.5 text-sm" aria-label="Connection test steps">
      {steps.map((s, i) => (
        <li key={i} className="flex gap-2">
          <span className={cx("mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px] font-bold",
            s.status === "PASSED" ? "bg-signed-soft text-signed" : s.status === "FAILED" ? "bg-brake-soft text-brake" : "bg-paused-soft text-paused")}>
            {s.status === "PASSED" ? "✓" : s.status === "FAILED" ? "✕" : "–"}</span>
          <div className="min-w-0">
            <div className="font-medium text-fg">{s.name} <span className="text-xs font-normal text-muted">{s.status}</span></div>
            {s.detail && <div className="break-words text-muted">{s.detail}</div>}
            {s.hint && <div className="break-words text-hold-text">What to do: {s.hint}</div>}
          </div>
        </li>
      ))}
    </ol>
  );
}

export function Row({ label, children }: { label: string; children: ReactNode }) {
  return <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1 border-b border-rule py-2 text-sm"><dt className="text-muted">{label}</dt><dd className="max-w-[70%] text-right font-medium text-fg">{children}</dd></div>;
}

export function SubtestRows({ item, run, canManage, busy }: { item: any; run: (target: string) => void; canManage: boolean; busy: boolean }) {
  if (!item.subtests?.length) return null;
  return (
    <div className="mt-3" aria-label="Individual checks">
      <div className="mb-1.5 text-xs font-medium text-muted">Individual checks</div>
      <ul className="divide-y divide-rule rounded-ctrl border border-rule">
        {item.subtests.map((t: any) => {
          const target = Object.keys(item.targets || {}).find((k) => k === t.key);
          return (
            <li key={t.key} className="flex flex-wrap items-start justify-between gap-2 px-3 py-2 text-sm">
              <div className="min-w-0 flex-1">
                <span className="font-medium text-fg">{t.label}</span> <Badge tone={SUB_TONE[t.status] ?? "slate"}>{SUB_LABEL[t.status] ?? t.status}</Badge>
                {t.detail && <div className="break-words text-muted">{t.detail}</div>}
                {t.hint && <div className="break-words text-hold-text">What to do: {t.hint}</div>}
                <div className="text-xs text-muted">{t.last_success_at ? `Last success ${dt(t.last_success_at)}` : "Never succeeded"}{t.at ? ` · last run ${dt(t.at)}` : ""}</div>
              </div>
              {target && canManage && <Button size="sm" disabled={busy} onClick={() => run(target)}>{item.targets[target]}</Button>}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export function DependencyList({ item }: { item: any }) {
  if (!item.dependencies?.length) return null;
  return (
    <div className="mt-3" aria-label="Dependencies">
      <div className="mb-1.5 text-xs font-medium text-muted">Depends on</div>
      <ul className="divide-y divide-rule rounded-ctrl border border-rule text-sm">
        {item.dependencies.map((d: any) => (
          <li key={d.key} className="flex flex-wrap items-start justify-between gap-2 px-3 py-2">
            <div><span className={d.ok ? "text-signed" : "text-brake"}>{d.ok ? "✓" : "✗"}</span> <span className="font-medium">{d.label}</span>
              <div className="text-xs text-muted">{d.detail}</div></div>
            {!d.ok && d.action && <a className="text-xs text-fg underline" href={`#card-${d.action}`}>Go to {d.action.replace(/_/g, " ")}</a>}
          </li>))}
      </ul>
    </div>
  );
}

/** Live, read-only discovery of the choices a user must pick (GA4 properties, Claude models). */
export function useOptions(provider: string, enabled: boolean) {
  return useQuery({ queryKey: ["integration-options", provider], enabled, retry: false, staleTime: 60_000, queryFn: () => api.get(`/integrations/${provider}/options`) });
}
export const DOT_TONE: Record<string, string> = { green: "bg-signed", red: "bg-brake", amber: "bg-hold", blue: "bg-run", slate: "bg-paused", violet: "bg-paused" };
