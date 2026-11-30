import { fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BudgetBreakdown } from "../components/BudgetBreakdown";

const json = (b: any) => new Response(JSON.stringify(b), { headers: { "content-type": "application/json" } });
const DATA = {
  forecast_status: "available", forecast_headline: "Forecast from measured keyword data", recommended_monthly_budget: 4500, recommended_daily_budget: 148.03,
  current_budget: 1500, average_cpc: 4.2, average_cpc_basis: "measured CPC of the selected keywords (weighted by searches)", recomputed_from: "stored keyword research and plan (no provider called)",
  breakdown: {
    formulas: ["Forecast clicks (per keyword) = monthly searches × addressable share (5%)", "Leads = clicks bought × conversion rate (low / base / high assumption)"],
    scenarios: { low: { planning_cpc: 5.04, conversion_rate: 0.03, budget_for_target: 5100, leads_per_week_at_recommended: 6.2, leads_per_week_at_current: 2.1 },
      base: { planning_cpc: 4.2, conversion_rate: 0.06, budget_for_target: 2130, leads_per_week_at_recommended: 14.8, leads_per_week_at_current: 4.9 } },
    vs_current: { explanation: "At $1,500/month and an average planning CPC of $4.20, about 357 clicks/month are bought" },
    assumptions: { addressable_share: { basis: "assumption (setting budget.expected_ctr)" } },
    ad_groups: [{ ad_group: "Kitchen Cabinets", keywords_in_model: 2, selected_keywords: 3, search_demand: 2180, planning_cpc_range: [3.1, 4.0], expected_clicks_available: 109,
      allocation_percent: 71.4, allocation_basis: "expected spend potential", allocated_budget: 3213, expected_leads: { low: 24, base: 48, high: 80 }, expected_cpl: { low: 40, base: 67, high: 134 }, confidence: "medium", limitations: [] }],
    keywords: [{ keyword: "kitchen cabinets anaheim", ad_group: "Kitchen Cabinets", match_types: ["EXACT"], avg_monthly_searches: 880, competition: "HIGH", low_top_of_page_bid: 2, high_top_of_page_bid: 6,
      historical_avg_cpc: null, historical_note: "no account history for this keyword", planning_cpc: 4, planning_cpc_derivation: "midpoint of the Keyword Planner top-of-page bid range; NOT an observed average CPC",
      geo: "Anaheim", language: "en", forecast_clicks: 44, spend_contribution: 176, included: true, metric_source: "keyword_planner", retrieved_at: "2026-11-20" },
      { keyword: "cabinet refacing near me", ad_group: "Cabinet Refacing", match_types: ["PHRASE"], avg_monthly_searches: null, planning_cpc: null, included: false, excluded_reason: "no measured search volume" }],
  },
};

it("explains the recommendation: formulas, scenarios, per ad group and per keyword, and why vs the current budget", async () => {
  globalThis.fetch = vi.fn(async () => json(DATA)) as any;
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><BudgetBreakdown taskId="t1" /></QueryClientProvider>);
  fireEvent.click(screen.getByRole("button", { name: "Show the budget calculation" }));
  const sec = await screen.findByLabelText("Budget calculation breakdown");
  expect(sec).toHaveTextContent("$4,500.00");
  expect(sec).toHaveTextContent("How the forecast is reached: At $1,500/month");
  expect(within(sec).getByLabelText("Formulas")).toHaveTextContent("Leads = clicks bought");
  expect(within(sec).getByRole("table", { name: "Scenarios" })).toHaveTextContent("$5,100.00");
  expect(within(sec).getByRole("table", { name: "Budget by ad group" })).toHaveTextContent("71.4%");
  const kw = within(sec).getByRole("table", { name: "Budget by keyword" });
  expect(kw).toHaveTextContent("$2.00–$6.00");
  expect(kw).toHaveTextContent("not measured");
  expect(sec).toHaveTextContent("never shown as an observed average CPC");
});

it("shows which selected keywords have measurement coverage and keeps US-wide volumes out of the local demand", async () => {
  const d = { ...DATA, forecast_status: "unavailable", forecast_headline: "Forecast unavailable — research incomplete", recommended_monthly_budget: null,
    explanation: "0 of the 21 selected keywords has a usable CPC or bid estimate", coverage: { selected: 21, measured_volume: 0, measured_cpc: 0, measured_share: 0, national_only: 9,
      keywords: [{ keyword: "kitchen cabinets anaheim", volume_scope: "national" }] },
    national_context: { keywords: 9, monthly_searches: 12000, note: "never counted as demand in the targeted area." } };
  globalThis.fetch = vi.fn(async () => json(d)) as any;
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><BudgetBreakdown taskId="t1" /></QueryClientProvider>);
  fireEvent.click(screen.getByRole("button", { name: "Show the budget calculation" }));
  const sec = await screen.findByLabelText("Budget calculation breakdown");
  expect(within(sec).getByLabelText("Measurement coverage")).toHaveTextContent("0 of 21 selected keywords have a usable CPC");
  expect(sec).toHaveTextContent("Wider-area volumes kept separate");
  expect(within(sec).getByRole("table", { name: "Budget by keyword" })).toHaveTextContent("US-wide (context only)");
  expect(sec).toHaveTextContent("Forecast unavailable");
});
