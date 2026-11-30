import { fireEvent, render, screen } from "@testing-library/react";
import { BudgetRecommendation } from "../components/BudgetRecommendation";

const rec = (over: any = {}) => ({ stage: "post_draft", provisional: false, provisional_reasons: [], confidence: "medium", capped_by_limit: false,
  explanation: "These are the 2 keywords selected for this campaign; 2 have measured search volume (1,500 searches/month). Based on these inputs, the recommended budget is $350/month ($11.51/day).",
  recommended_monthly_budget: 350, recommended_daily_budget: 11.51, coverage: { selected: 2, measured_volume: 1, measured_cpc: 1 }, monthly_searches: 1500,
  click_opportunity: { low: 45, expected: 75, high: 120 }, average_cpc: 4.33, average_cpc_basis: "measured CPC of the selected keywords",
  conversion_rate_assumption: { low: 0.04, expected: 0.08, high: 0.12, basis: "planning assumption" },
  estimates: { weekly_conversions: { low: 0.7, expected: 1.5, high: 2.2 }, cost_per_conversion: { low: 40, expected: 54, high: 81 } },
  target_cost_per_conversion: null, budget_limit: null, notes: [], sources: ["dataforseo:google_ads_search_volume"], retrieved: ["2026-11-20"],
  disclaimer: "Estimates from measured keyword data and stated assumptions. Conversions are not guaranteed.",
  keywords: [{ keyword: "drain cleaning", ad_group: "Drain", match_types: ["PHRASE"], avg_monthly_searches: 1500, cpc: 4.33, cpc_basis: "measured_cpc", competition: "HIGH", metric_source: "dataforseo", retrieved_at: "2026-11-20", measured: true },
    { keyword: "drain unclog", ad_group: "Drain", match_types: ["EXACT"], avg_monthly_searches: null, cpc: null, cpc_basis: "not_measured", competition: null, metric_source: "not measured", retrieved_at: null, measured: false }], ...over });

describe("Budget recommendation after drafting", () => {
  it("explains the recommendation, shows keyword-level metrics and never invents unmeasured values", () => {
    render(<BudgetRecommendation rec={rec()} currentMonthly={350} />);
    expect(screen.getByText(/recommended budget is \$350\/month/)).toBeInTheDocument();
    expect(screen.getByText("$11.51")).toBeInTheDocument();
    expect(screen.getByText(/0.7 – 2.2 \(expected 1.5\)/)).toBeInTheDocument();
    expect(screen.getByText(/Conversions are not guaranteed/)).toBeInTheDocument();
    fireEvent.click(screen.getByText(/Keyword-level volume and CPC/));
    expect(screen.getByText("drain unclog")).toBeInTheDocument();
    expect(screen.getAllByText("not measured").length).toBeGreaterThanOrEqual(2);
  });
  it("labels a provisional recommendation and lets the team accept or change the budget", () => {
    const set = vi.fn();
    render(<BudgetRecommendation rec={rec({ provisional: true, confidence: "low", provisional_reasons: ["Only 1 of 5 selected keywords have measured search volume."] })}
      currentMonthly={500} canEdit onSetBudget={set} />);
    expect(screen.getByText("Provisional")).toBeInTheDocument();
    expect(screen.getByText(/Only 1 of 5 selected keywords/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Use the recommended \$350\/month/ }));
    expect(set).toHaveBeenCalledWith(350);
    fireEvent.change(screen.getByLabelText("New monthly budget"), { target: { value: "900" } });
    fireEvent.click(screen.getByRole("button", { name: "Set budget (new version)" }));
    expect(set).toHaveBeenCalledWith(900);
  });
});
