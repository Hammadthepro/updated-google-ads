import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { BudgetBreakdown } from "../components/BudgetBreakdown";
import { DraftView } from "../pages/Planner";
import { ApprovalDetail } from "../pages/Approvals";

vi.mock("../lib/auth", () => ({ useAuth: () => ({ can: () => true }) }));
const json = (b: any) => new Response(JSON.stringify(b), { headers: { "content-type": "application/json" } });
const wrap = (el: JSX.Element) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter>{el}</MemoryRouter></QueryClientProvider>);

const APPENDIX = { keywords: { rows: [
  { keyword: "ai ml development services", search_volume: 210, avg_cpc: 21.15, planning_cpc: 21.15, top_of_page_bid_low: 12.76, top_of_page_bid_high: 35.18,
    competition: "HIGH", geo: "United States", metric_source: "google_keyword_planner", retrieved_at: "2026-11-24T07:59:19", measurement_status: "measured" },
  { keyword: "machine learning consulting", search_volume: 90, avg_cpc: null, planning_cpc: 8.5, top_of_page_bid_low: 4, top_of_page_bid_high: 13,
    avg_cpc_note: "Not returned: Google gave no historical average CPC for this keyword (it was requested)", competition: "MEDIUM", geo: "United States",
    metric_source: "google_keyword_planner", measurement_status: "measured" }] }, settings: { location: { label: "New York, NY" }, ad_schedule: { label: "All days, all hours (default)" } } };
const DRAFT = { campaign_name: "Software Pro — AI", ad_groups: [{ name: "AI Development", landing_page: "https://sdp.example/ai", ads: [],
  keywords: [{ text: "ai ml development services", match_type: "EXACT" }, { text: "machine learning consulting", match_type: "PHRASE" }, { text: "ai partner", match_type: "PHRASE" }] }] };

describe("Keyword evidence in the final campaign", () => {
  it("shows the stored volume, historical CPC, bids, location and source on hover, focus or click — and 'Not returned' when missing", async () => {
    globalThis.fetch = vi.fn(async () => json(APPENDIX)) as any;
    wrap(<DraftView draft={DRAFT} planId="p1" />);
    const kw = await screen.findByRole("button", { name: "[ai ml development services]" });
    fireEvent.mouseEnter(kw.parentElement!);
    let tip = await screen.findByRole("tooltip");
    expect(tip).toHaveTextContent("210/month");
    expect(tip).toHaveTextContent("Historical Avg CPC$21.15");
    expect(tip).toHaveTextContent("$12.76–$35.18");
    expect(tip).toHaveTextContent("United States");
    expect(tip).toHaveTextContent("google_keyword_planner · 2026-11-24");
    fireEvent.mouseLeave(kw.parentElement!);
    const second = screen.getByRole("button", { name: "\"machine learning consulting\"" });
    fireEvent.focus(second);  // keyboard
    tip = screen.getByRole("tooltip");
    expect(tip).toHaveTextContent("Historical Avg CPCNot returned");
    expect(tip).toHaveTextContent("bid midpoint, estimate");
    fireEvent.blur(second);
    fireEvent.click(screen.getByRole("button", { name: "\"ai partner\"" }));  // tap: a keyword without stored research
    expect(screen.getByRole("tooltip")).toHaveTextContent("VolumeNot returned");
    expect(screen.getByRole("tooltip")).not.toHaveTextContent("$0");
  });
});

describe("Budget analysis: within the team's budget, and the higher budget only as an option", () => {
  it("shows the plan within $1,500, the diagnosis, the prioritised option and an optional $3,600 the team must accept", async () => {
    const accept = vi.fn();
    globalThis.fetch = vi.fn(async () => json({ forecast_status: "available", forecast_headline: "Forecast from measured keyword data", recommended_monthly_budget: 3600,
      current_budget: 1500, average_cpc: 12.4, average_cpc_basis: "x", calculation_version: "budget-2026-11-24.3", recomputed_from: "stored research",
      reconciliation: { same: true, note: "The workflow's stored analysis and this recomputation agree." },
      breakdown: { formulas: [], scenarios: {}, ad_groups: [], keywords: [],
        within_budget: { monthly_budget: 1500, leads_per_week: { low: 1.7, base: 2.9, high: 4.6 }, groups: [{ ad_group: "AI Development", allocated: 1050, spendable: 1050, planning_cpc: 14.2, clicks: 74, leads: { base: 2.1 } }],
          diagnosis: ["The target of 7 leads/week needs about 434 clicks/month at the 7% base conversion rate; $1,500/month buys about 121 at the $12.40 average planning CPC."],
          prioritised: { groups: [{ ad_group: "Cloud & DevOps", spend: 900, clicks: 95, leads_base: 1.5 }], leads_per_week_base: 3.4, unspent: 0, note: "Funds the cheapest clicks first." } },
        higher_budget: { monthly_budget: 3600, requires_team_approval: true, leads_per_week: { low: 4.1, base: 7, high: 11 }, difference_leads_per_week: { low: 2.4, base: 4.1, high: 6.4 },
          groups: [], why: "$3,600/month buys about 290 clicks/month instead of 121.", note: "Optional scenario." } } })) as any;
    wrap(<BudgetBreakdown taskId="t1" defaultOpen onAcceptHigher={accept} />);
    const w = await screen.findByLabelText("Within your current budget");
    expect(w).toHaveTextContent("$1,500.00/month (kept unless the team changes it)");
    expect(w).toHaveTextContent("1.7 / 2.9 / 4.6");
    expect(w).toHaveTextContent("needs about 434 clicks/month");
    expect(w).toHaveTextContent("Prioritised option");
    const h = screen.getByLabelText("Optional higher-budget scenario");
    expect(h).toHaveTextContent("needs the team's approval");
    expect(h).toHaveTextContent("+4.1");
    fireEvent.click(within(h).getByRole("button"));
    expect(accept).toHaveBeenCalledWith(3600);
    expect(screen.getByLabelText("Reconciliation")).toHaveTextContent("agree");
  });
});

describe("Final campaign review", () => {
  it("leads with readiness and the final campaign, lists applied Challenger improvements, and keeps the audit trail collapsed", async () => {
    const a = { id: "a1", task_id: "t1", title: "Build campaign", status: "PENDING_APPROVAL", payload_version: 3, payload_hash: "h".repeat(64), requested_by_email: "x@y.z",
      created_at: "2026-11-24T10:00:00Z", current_state: {}, proposed_state: {}, payload: { operations: [{}], internal: { monthly_budget: 1500 } }, risks: [], events: [],
      approval_type: "CREATE", validation: { passed: true, errors: [], warnings: [] }, technical_blockers: [],
      context: { plan_id: "p3", plan_version: 3, draft: DRAFT, challenger: { verdict: "REVISE", objections: [], auto_improvement: {
        applied: 1, rejected: 1, technical: 1, reviews: 2, max_rounds: 2, reviewed_version: 3, policy: "Justified corrections are applied automatically.",
        unresolved: [{ key: "u1", category: "BUDGET", message: "Budget too low", reason: "budget changes need the team's authorization" }],
        rounds: [{ round: 1, applied: [{ message: "Learners will click", changes: ["Added negative keyword 'course'"] }],
          rejected: [{ verdict: "false_positive", message: "EXACT and PHRASE duplicate", reason: "these match types coexist" }],
          technical: ["Display path2 “machine-learning-services” → “machine” (the final URL is unchanged)"] }] } } } };
    const chal = { performed: true, findings: [], auto_improvement: a.context.challenger.auto_improvement, validation: { passed: true, errors: 0, codes: [], warnings: 0 } };
    globalThis.fetch = vi.fn(async (u: any) => json(String(u).includes("/appendix") ? APPENDIX : String(u).includes("budget-breakdown") ? { breakdown: {} }
      : String(u).includes("/challenger") ? chal : a)) as any;
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={["/approvals/a1"]}><Routes><Route path="/approvals/:id" element={<ApprovalDetail />} /></Routes></MemoryRouter></QueryClientProvider>);
    const ready = await screen.findByLabelText("Approval readiness");
    expect(ready).toHaveTextContent("Ready for your review");
    expect(ready).toHaveTextContent("1 Challenger improvement(s) applied");
    expect(ready).toHaveTextContent("$1,500/month (only the team changes it)");
    const titles = screen.getAllByText(/^(Final campaign and approval readiness|Final ad groups, keywords, ads and landing pages|Budget and forecast calculation|Targeting, schedule and conversion tracking|Applied AI improvements|Remaining blockers|Approval)$/).map((e) => (e.textContent ?? "").replace(/^\d+/, ""));
    expect(titles).toEqual(["Final campaign and approval readiness", "Final ad groups, keywords, ads and landing pages", "Budget and forecast calculation",
      "Targeting, schedule and conversion tracking", "Applied AI improvements", "Remaining blockers", "Approval"]);
    const sum = await screen.findByLabelText("AI optimization summary");
    expect(sum).toHaveTextContent("AI optimization complete");
    expect(sum).toHaveTextContent("1 issue(s) corrected automatically and 1 technical correction(s)");
    expect(sum).toHaveTextContent("1 inaccurate suggestion(s) rejected");
    expect(sum).toHaveTextContent("Technical validation: passed");
    expect(screen.queryByRole("button", { name: /^Accept|Reject…|Defer…|Ask Main AI to revise/ })).toBeNull();  // no per-finding decisions
    expect(screen.getByLabelText("Applied improvements")).toHaveTextContent("Added negative keyword 'course'");  // detail in the audit trail
    expect(screen.getByLabelText("Technical corrections")).toHaveTextContent("final URL is unchanged");
    expect(screen.getByText(/Budget too low/)).toBeInTheDocument();  // advisory, for the team
    await waitFor(() => expect(screen.getByText("All days, all hours (default)")).toBeInTheDocument());
    expect(screen.getByText(/Technical audit: original draft/).closest("details")).not.toHaveAttribute("open");
    expect(screen.getByRole("button", { name: "Approve this version" })).toBeInTheDocument();
  });
});
