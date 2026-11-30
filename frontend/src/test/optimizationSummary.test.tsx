import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { OptimizationSummary } from "../components/campaignBuild/OptimizationSummary";
import { ChallengerFindings } from "../components/campaignBuild/ChallengerFindings";

vi.mock("../lib/auth", () => ({ useAuth: () => ({ can: () => true }) }));
const wrap = (el: JSX.Element) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter>{el}</MemoryRouter></QueryClientProvider>);
const DATA = {
  performed: true, verdict: "REVISE", plan_version: 3, history: [], agreements: [], limitations: [], review_history: [], reviewed_plan_version: 3, approval_status: "PENDING_APPROVAL", advisory_note: "",
  validation: { passed: true, errors: 0, codes: [], warnings: 1 },
  auto_improvement: { applied: 7, rejected: 3, technical: 2, reviews: 2, max_rounds: 2, reviewed_version: 3, unresolved: [],
    rounds: [{ round: 1, applied: [{ category: "IRRELEVANT_KEYWORD" }, { category: "MISSING_EXCLUSION" }, { category: "AD_MESSAGING" }], rejected: [], technical: ["a", "b"] }] },
  findings: [{ key: "k1", category: "BUDGET", severity: "HIGH", message: "Raise the budget", suggestion: "Raise to $3,600", status: "open", edits: [], changes: [] }],
};

describe("AI optimization summary", () => {
  it("summarises the stored outcome: corrections, rejections, key changes and validation", async () => {
    globalThis.fetch = vi.fn(async () => new Response(JSON.stringify(DATA))) as any;
    wrap(<OptimizationSummary taskId="t1" />);
    const s = await screen.findByLabelText("AI optimization summary");
    expect(s).toHaveTextContent("AI optimization complete");
    expect(s).toHaveTextContent("7 issue(s) corrected automatically and 2 technical correction(s)");
    expect(s).toHaveTextContent("3 inaccurate suggestion(s) rejected");
    expect(s).toHaveTextContent("Keyword relevance improved");
    expect(s).toHaveTextContent("Negative keywords added");
    expect(s).toHaveTextContent("Ad text revised");
    expect(s).toHaveTextContent("Technical validation: passed");
    expect(screen.queryByRole("button")).toBeNull();
  });
  it("reports validation blockers and an incomplete optimization honestly", async () => {
    globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({ ...DATA, validation: { passed: false, errors: 1, codes: ["LANDING_PAGE"], warnings: 0 } }))) as any;
    wrap(<OptimizationSummary taskId="t1" />);
    const s = await screen.findByLabelText("AI optimization summary");
    expect(s).toHaveTextContent("review needed");
    expect(s).toHaveTextContent("1 blocker(s) — LANDING_PAGE");
  });
  it("the audit trail lists findings without any accept / reject / defer / revise controls", async () => {
    globalThis.fetch = vi.fn(async () => new Response(JSON.stringify(DATA))) as any;
    wrap(<ChallengerFindings taskId="t1" audit />);
    expect(await screen.findByLabelText("Concern: Raise the budget")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Accept|Reject|Defer|Ask Main AI|Re-run Challenger/ })).toBeNull();
  });
});

describe("Policy repairs and readiness in the summary", () => {
  it("lists keywords removed for a Google policy with Google's details, and measurement readiness as a fact", async () => {
    const data = { ...DATA, auto_improvement: { ...DATA.auto_improvement, readiness_warnings: [{ key: "m", category: "MEASUREMENT", message: "No conversion tracking is configured" }] },
      policy_repairs: [{ round: 1, kept_blockers: [], removed: [{ keyword: "emergency dental extractions near me", ad_group: "Emergency Dental", match_types_removed: ["EXACT", "PHRASE"],
        operations: [79, 80], policy: { external_policy_name: "Healthcare and medicines", external_policy_description: "Restricted healthcare content", is_exemptible: true,
          policy_key: { policy_name: "HEALTHCARE_RESTRICTED", violating_text: "emergency dental extractions" } } }] }] };
    globalThis.fetch = vi.fn(async () => new Response(JSON.stringify(data))) as any;
    wrap(<OptimizationSummary taskId="t1" />);
    const s = await screen.findByLabelText("AI optimization summary");
    expect(s).toHaveTextContent("1 keyword(s) removed because Google Ads policy rejected them (“emergency dental extractions near me”)");
    expect(screen.getByLabelText("Measurement readiness")).toHaveTextContent("No conversion tracking is configured");
    const det = screen.getByLabelText("Policy details");
    expect(det).toHaveTextContent("Healthcare and medicines — Restricted healthcare content");
    expect(det).toHaveTextContent("key HEALTHCARE_RESTRICTED (“emergency dental extractions”)");
    expect(det).toHaveTextContent("exemptible (an authorized person may request it; not requested automatically)");
    expect(det).toHaveTextContent("operations 79, 80");
    expect(det.closest("details")).not.toHaveAttribute("open");  // technical audit, collapsed
  });
});
