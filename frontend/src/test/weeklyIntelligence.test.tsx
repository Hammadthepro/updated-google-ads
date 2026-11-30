import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { ReportingPreferences, WeeklyIntelligence } from "../components/WeeklyIntelligence";

vi.mock("../lib/auth", () => ({ useAuth: () => ({ can: () => true }) }));
const json = (b: any, status = 200) => new Response(JSON.stringify(b), { status, headers: { "content-type": "application/json" } });
const mount = (n: React.ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter>{n}</MemoryRouter></QueryClientProvider>);

const W = (over: any = {}) => ({
  period: { start: "2026-11-16", end: "2026-11-22" }, data_quality: { complete: true, issues: [], retrieved_at: "2026-11-23T06:20:00Z", days_covered: 7 },
  campaign_status: { ENABLED: 2, PAUSED: 1, REMOVED: 0 },
  executive_summary: { headline: "Below goal: 2 conversions against a goal of 5 (40%).", lines: ["Below goal: 2 conversions against a goal of 5 (40%).", "Spend $360.00 for 30 clicks."] },
  goal: { weekly_goal: 5, actual_conversions: 2, achievement_rate: 0.4, status: "under_goal", previous_weeks: [4, 5, 3, 6] },
  spend_and_pacing: { week_spend: 360, month_to_date_spend: 700, month: "November 2026", monthly_budget_cap: 1500, expected_to_date: 1100, projected_month_spend: 954.55, pacing_ratio: 0.636, status: "under", days_elapsed: 22, days_in_month: 30 },
  week: { clicks: 30, conversions: 2, cost: 360 }, impression_share: { search_impression_share: 0.4, lost_to_budget: 0.35, lost_to_rank: 0.1 },
  top_keywords: [{ keyword: "drain cleaning", ad_group: "Drain", match_type: "PHRASE", clicks: 12, cost: 90, conversions: 2, cost_per_conversion: 45, ctr: 0.08 }],
  underperforming_keywords: [{ keyword: "plumber salary", ad_group: "Drain", match_type: "PHRASE", clicks: 9, cost: 80, conversions: 0, cost_per_conversion: null, ctr: 0.05, reason: "no conversions" }],
  ad_groups: [{ ad_group: "Drain", status: "ENABLED", clicks: 30, cost: 360, conversions: 2, cvr: 0.0667, cost_per_conversion: 180 }],
  conversion_performance: { conversions: 2, cost_per_conversion: 180, target_cost_per_conversion: 70, target_source: "client setting", conversion_rate: 0.0667, baseline_conversion_rate: 0.1,
    tracking_audited: true, tracking_issues: [], note: "Conversions are Google Ads conversions. GA4 events are not added to them, so nothing is counted twice." },
  problems: [{ key: "TRAFFIC", type: "confirmed", finding: "Traffic was too low for the goal: 30 clicks, about 50 needed", evidence: ["goal 5 ÷ 10.0% ≈ 50 clicks"] },
    { key: "CVR_CAUSE", type: "hypothesis", finding: "Possible causes: a landing-page or form problem", evidence: ["Check the form"] }],
  approval_status_and_history: { proposed: [{ id: "r1", title: "Pause keyword “plumber salary” in Drain (no conversions)", status: "OPEN", category: "PAUSE_KEYWORD",
    evidence: { current_performance: { clicks: 9, cost: 80, conversions: 0 }, evidence: ["no conversions"], proposed_change: "Pause “plumber salary”", expected_impact: "Saves about $80/week",
      uncertainty: "One week of data", risks: "May convert later", requires_authorization: "Approval, then execution with Google Ads writes enabled" } }],
    decided: [{ title: "Add negative 'jobs'", status: "REJECTED", reason: "Client hires", at: "2026-11-20T10:00:00Z", defer_until: null }], approvals: [], changes_in_period: [] },
  ...over });

describe("Weekly campaign intelligence", () => {
  it("shows the ten sections with goal, pacing, keyword tables and confirmed findings separate from hypotheses", () => {
    mount(<WeeklyIntelligence w={W()} />);
    for (let n = 1; n <= 10; n++) expect(screen.getByText(new RegExp(`^${n}\\. `))).toBeInTheDocument();
    expect(screen.getByText("Below goal")).toBeInTheDocument();
    expect(screen.getByText("Pacing under the cap")).toBeInTheDocument();
    expect(screen.getByText("40%")).toBeInTheDocument();
    expect(screen.getByText("Confirmed")).toBeInTheDocument();
    expect(screen.getByText("Hypothesis")).toBeInTheDocument();
    expect(screen.getByText(/GA4 events are not added/)).toBeInTheDocument();
    expect(screen.getByText("plumber salary")).toBeInTheDocument();
  });

  it("flags incomplete data and an analysis error instead of hiding them", () => {
    const { unmount } = mount(<WeeklyIntelligence w={W({ data_quality: { complete: false, issues: ["Google Ads data covers 5 of the 7 days of this week."], retrieved_at: null, days_covered: 5 } })} />);
    expect(screen.getByText(/covers 5 of the 7 days/)).toBeInTheDocument();
    unmount();
    mount(<WeeklyIntelligence w={{ error: "KeyError: x" }} />);
    expect(screen.getByText(/could not be built: KeyError/)).toBeInTheDocument();
  });

  it("approves, rejects (with a reason) and defers proposals; approving only requests approval", async () => {
    const posts: any[] = [];
    globalThis.fetch = vi.fn(async (u: any, init?: any) => { posts.push([String(u), JSON.parse(init.body)]); return json({ status: "PROPOSED", approval_id: "a9", note: "An approval request was created. Nothing is changed in Google Ads until it is approved and executed with writes enabled." }); }) as any;
    const done = vi.fn();
    mount(<WeeklyIntelligence w={W()} onChanged={done} />);
    const item = screen.getByRole("listitem", { name: /Proposal: Pause keyword/ });
    expect(within(item).getByText(/Saves about \$80\/week/)).toBeInTheDocument();
    expect(within(item).getByText(/writes enabled/)).toBeInTheDocument();
    fireEvent.click(within(item).getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(posts[0]).toEqual(["/api/v1/recommendations/r1/decision", { decision: "approve" }]));
    expect(await within(item).findByText(/Nothing is changed in Google Ads/)).toBeInTheDocument();
    fireEvent.click(within(item).getByRole("button", { name: "Reject…" }));
    fireEvent.change(screen.getByLabelText("Reason for rejecting"), { target: { value: "Seasonal term" } });
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(posts[1][1]).toEqual({ decision: "reject", reason: "Seasonal term" }));
    fireEvent.click(within(item).getByRole("button", { name: "Defer…" }));
    fireEvent.change(screen.getByLabelText("Defer for days"), { target: { value: "21" } });
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Defer" }));
    await waitFor(() => expect(posts[2][1]).toEqual({ decision: "defer", reason: "", defer_days: 21 }));
    expect(done).toHaveBeenCalled();
  });
});

describe("Reporting preferences", () => {
  it("shows the current week and saves day, timezone, goal, cap, target and email", async () => {
    const puts: any[] = [];
    const prefs = { report_weekday: 0, report_weekday_label: "Monday", report_timezone: "America/New_York", timezone_source: "Google Ads account timezone",
      weekly_conversion_goal: 5, monthly_budget_cap: 1500, target_cost_per_conversion: null, derived_target_cost_per_conversion: 69.04,
      email_weekly_report: false, email_available: false, email_note: "Email is off for this client.", current_week: { start: "2026-11-16", end: "2026-11-22", report_date: "2026-11-23" } };
    globalThis.fetch = vi.fn(async (_u: any, init?: any) => { if (init?.method === "PUT") { puts.push(JSON.parse(init.body)); return json(prefs); } return json(prefs); }) as any;
    mount(<ReportingPreferences clientId="k1" />);
    fireEvent.click(await screen.findByText("Reporting preferences"));
    expect(screen.getByText(/2026-11-16 – 2026-11-22/)).toBeInTheDocument();
    expect(screen.getByText(/cap ÷ goal ≈ \$69.04/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Reporting day"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("Timezone"), { target: { value: "America/Chicago" } });
    fireEvent.change(screen.getByLabelText("Target cost per conversion"), { target: { value: "70" } });
    fireEvent.click(screen.getByLabelText("Email the report"));
    fireEvent.click(screen.getByRole("button", { name: "Save preferences" }));
    await waitFor(() => expect(puts[0]).toMatchObject({ report_weekday: 2, report_timezone: "America/Chicago", target_cost_per_conversion: "70", email_weekly_report: true, monthly_budget_cap: 1500 }));
  });
});
