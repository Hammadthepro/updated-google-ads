import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import { Badge, Spinner } from "../ui";

/** What each corrected finding category changed, in plain words (only categories that actually occurred are listed). */
const CHANGE: Record<string, string> = {
  MISSING_EXCLUSION: "Negative keywords added", IRRELEVANT_KEYWORD: "Keyword relevance improved", WEAK_INTENT: "Keyword relevance improved",
  KEYWORD_OVERLAP: "Keyword overlap resolved", LANDING_PAGE: "Landing pages corrected", AD_MESSAGING: "Ad text revised",
  UNSUPPORTED_CLAIM: "Unsupported ad claims removed", POLICY: "Ad policy issues corrected", OTHER: "Campaign details corrected",
};

/** The AI optimization stage in one compact block: every figure comes from the stored outcome of the automatic Challenger cycle and the
 *  latest technical validation. The individual findings are in the technical audit trail, not here. */
export function OptimizationSummary({ taskId }: { taskId: string }) {
  const q = useQuery<any>({ queryKey: ["challenger", taskId], queryFn: () => api.get(`/tasks/${taskId}/challenger`) });
  if (q.isLoading) return <Spinner />;
  const d = q.data;
  if (!d) return null;
  const rec = d.auto_improvement;
  const v = d.validation;
  const applied = (rec?.rounds ?? []).flatMap((r: any) => r.applied ?? []);
  const changes: string[] = Array.from(new Set<string>(applied.map((a: any) => CHANGE[a.category] ?? "Campaign details corrected")));
  const technical = (rec?.rounds ?? []).reduce((n: number, r: any) => n + (r.technical ?? []).length, 0);
  const unresolved: any[] = rec?.unresolved ?? [];
  const readiness: any[] = rec?.readiness_warnings ?? [];
  const policyRemoved: any[] = (d.policy_repairs ?? []).flatMap((r: any) => r.removed ?? []);
  const policyKept: any[] = (d.policy_repairs ?? []).at(-1)?.kept_blockers ?? [];
  const complete = !!rec && (v ? v.passed : true);
  return (
    <section aria-label="AI optimization summary" className="rounded-lg border border-slate-200 bg-white px-5 py-4">
      <h2 className="flex flex-wrap items-center gap-2 text-[13px] font-semibold text-slate-900">
        {rec ? (complete ? "AI optimization complete" : "AI optimization finished — review needed") : d.performed === false ? "AI review not performed" : "AI optimization not recorded"}
        <Badge tone={complete ? "green" : rec ? "amber" : "slate"}>{complete ? "final campaign ready for review" : rec ? "see below" : "—"}</Badge>
      </h2>
      {!rec && <p className="mt-1 text-xs text-slate-500">{d.performed === false ? `The independent review did not run: ${d.reason || "no reviewer available"}. The plan was validated as drafted.`
        : "This version predates automatic optimization; run the build again to optimize it."}</p>}
      {rec && <ul className="mt-2 space-y-1 text-sm text-slate-700" aria-label="Optimization outcome">
        <li><b>{rec.applied}</b> issue(s) corrected automatically{technical ? <> and <b>{technical}</b> technical correction(s) to Google Ads limits</> : null}</li>
        <li><b>{rec.rejected}</b> inaccurate suggestion(s) rejected</li>
        {changes.map((c) => <li key={c}>{c}</li>)}
        <li>Negative-keyword conflicts checked after every change</li>
        {policyRemoved.length > 0 && <li>{policyRemoved.length} keyword(s) removed because Google Ads policy rejected them ({policyRemoved.map((r) => `“${r.keyword}”`).join(", ")}); details in the audit trail</li>}
        {v && <li>Technical validation: {v.passed ? "passed" : <span className="text-rose-700">{v.errors} blocker(s) — {v.codes.join(", ")}</span>}</li>}
        <li className="text-slate-500">Reviewed version v{rec.reviewed_version}; {rec.reviews} review(s), at most {rec.max_rounds} rounds</li>
      </ul>}
      {readiness.length > 0 && <p className="mt-2 text-xs text-slate-600" aria-label="Measurement readiness"><b>Measurement readiness:</b> {readiness.map((r) => r.message).join(" · ")}</p>}
      {policyKept.length > 0 && <p className="mt-2 text-xs text-rose-700" aria-label="Policy blockers"><b>Google Ads policy blocker:</b> {policyKept.map((k) => k.reason).join(" · ")}</p>}
      {(policyRemoved.length > 0 || policyKept.length > 0) && <details className="mt-2 text-xs"><summary className="cursor-pointer text-slate-600">Google Ads policy details (technical audit)</summary>
        <ul className="mt-1 space-y-1" aria-label="Policy details">{[...policyRemoved, ...policyKept].map((r: any, i: number) => <li key={i}>
          “{r.keyword}”{r.ad_group ? ` in ${r.ad_group}` : ""}{r.match_types_removed ? ` (${r.match_types_removed.join(", ")} removed)` : ""}: {r.policy?.external_policy_name ?? "policy"}
          {r.policy?.external_policy_description ? ` — ${r.policy.external_policy_description}` : ""}{r.policy?.policy_key?.policy_name ? ` · key ${r.policy.policy_key.policy_name}${r.policy.policy_key.violating_text ? ` (“${r.policy.policy_key.violating_text}”)` : ""}` : ""}
          {r.policy ? (r.policy.is_exemptible ? " · exemptible (an authorized person may request it; not requested automatically)" : " · not exemptible") : ""}
          {r.operations ? ` · operations ${r.operations.join(", ")}` : ""}</li>)}</ul></details>}
      {unresolved.length > 0 && <div className="mt-2">
        <div className="text-xs font-semibold text-slate-700">Open points for your final review</div>
        <ul className="mt-1 space-y-0.5 text-xs text-slate-600">{unresolved.map((u) => <li key={u.key}>{u.message} <span className="text-slate-400">— {u.reason}</span></li>)}</ul>
      </div>}
    </section>);
}
