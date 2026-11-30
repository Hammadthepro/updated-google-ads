import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import Monitor from "../pages/Monitor";

vi.mock("../lib/auth", () => ({ useAuth: () => ({ can: () => true }) }));
const json = (b: any, status = 200) => new Response(JSON.stringify(b), { status, headers: { "content-type": "application/json" } });
const mount = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter><Monitor /></MemoryRouter></QueryClientProvider>);

const row = (i: number, over: any = {}) => ({ id: `a${i}`, customer_id: `70000000${String(i).padStart(2, "0")}`, name: `Advertiser ${i}`, status: "ENABLED", level: 1, currency: "USD",
  time_zone: "America/New_York", client_id: null, client_name: null, eligible: true, not_eligible_reason: "", sync_status: "OK", sync_status_label: "Synced", sync_error: "",
  last_synced_at: "2026-11-23T06:20:00Z", metrics: { cost: 100, clicks: 20, impressions: 400, conversions: 2 }, state: "ok", ...over });
const overview = (over: any = {}) => ({ period: { start: "2026-10-24", end: "2026-11-22", days: 30 }, last_refresh: "2026-11-23T06:20:00Z",
  counts: { discovered: 23, managers: 2, eligible: 22, synced: 20, failed: 2, never_synced: 0, linked: 0, with_metrics: 19 },
  totals_by_currency: [{ currency: "USD", accounts: 19, cost: 1900, clicks: 380, impressions: 7600, conversions: 38 }, { currency: "EUR", accounts: 1, cost: 20, clicks: 10, impressions: 100, conversions: 1 }],
  mixed_currencies: true, attribution_note: "Conversions are Google Ads conversions as reported per account.",
  manager: { customer_id: "7000000000", name: "Agency MCC" }, accounts: [row(1), row(2, { state: "access_denied", sync_status: "ACCESS_DENIED", sync_error: "No access", metrics: null }),
    row(3, { state: "not_eligible", eligible: false, not_eligible_reason: "Account status is CANCELED in Google Ads", metrics: null })],
  page: 1, per_page: 25, total: 3, state: "partial_failure", ...over });

describe("Monitoring page", () => {
  it("shows all MCC accounts without any internal client, with per-account status, currency totals and failures", async () => {
    globalThis.fetch = vi.fn(async () => json(overview())) as any;
    mount();
    expect(await screen.findByText("Advertiser 1")).toBeInTheDocument();
    expect(screen.getAllByText("No client linked").length).toBe(3);
    const list = screen.getByRole("list", { name: "Advertiser accounts" });
    expect(list).toHaveTextContent("No API access");
    expect(list).toHaveTextContent("Not monitored");
    expect(screen.getByText(/Some accounts could not be synced; the others are shown/)).toBeInTheDocument();
    expect(screen.getByText(/never added together/)).toBeInTheDocument();
    expect(screen.getByText("EUR")).toBeInTheDocument();
  });

  it("never stays on loading: an API error is shown", async () => {
    globalThis.fetch = vi.fn(async () => json({ error: { code: "auth_failure", message: "Google Ads authentication failed: reconnect" } }, 502)) as any;
    mount();
    expect(await screen.findByText(/Google Ads authentication failed/)).toBeInTheDocument();
  });

  it("explains when no accounts were discovered", async () => {
    globalThis.fetch = vi.fn(async () => json(overview({ accounts: [], total: 0, state: "no_accounts", counts: { discovered: 0, managers: 0, eligible: 0, synced: 0, failed: 0, never_synced: 0, linked: 0, with_metrics: 0 }, totals_by_currency: [] }))) as any;
    mount();
    expect(await screen.findByText(/No Google Ads accounts have been discovered/)).toBeInTheDocument();
  });

  it("searches and filters accounts through the API", async () => {
    const urls: string[] = [];
    globalThis.fetch = vi.fn(async (u: any) => { urls.push(String(u)); return json(overview()); }) as any;
    mount();
    await screen.findByText("Advertiser 1");
    fireEvent.change(screen.getByLabelText("Search accounts"), { target: { value: "dental" } });
    fireEvent.change(screen.getByLabelText("Filter accounts"), { target: { value: "unlinked" } });
    await waitFor(() => expect(urls.some((u) => u.includes("q=dental") && u.includes("state=unlinked"))).toBe(true));
  });

  it("the client view shows an explanation instead of spinning when there are no clients", async () => {
    globalThis.fetch = vi.fn(async (u: any) => String(u).endsWith("/clients") ? json([]) : json(overview())) as any;
    mount();
    fireEvent.click(await screen.findByRole("tab", { name: "By client" }));
    expect(await screen.findByText(/No internal clients yet/)).toBeInTheDocument();
  });

  it("shows agency KPIs per currency against the previous period, with charts and a date range", async () => {
    const urls: string[] = [];
    const series = Array.from({ length: 7 }, (_, i) => ({ date: `2026-11-1${i}`, has_data: i !== 3, cost: i === 3 ? null : 100 + i, conversions: i === 3 ? null : 2, clicks: 10, impressions: 100, conversion_value: null }));
    const kp = { currency: "USD", accounts: 19, impressions: 7600, clicks: 380, cost: 1900, conversions: 38, conversion_value: null, ctr: 0.05, avg_cpc: 5, cpa: 50,
      previous: { cost: 1000 }, change: { cost: 0.9, clicks: 0.1, conversions: -0.2, cpa: 0.5, conversion_value: null } };
    globalThis.fetch = vi.fn(async (u: any) => { urls.push(String(u)); return json(overview({ kpis_by_currency: [kp], series_by_currency: { USD: series },
      campaigns: { active: 12, paused: 4, other: 0 }, attention: [{ customer_id: "7000000002", name: "Advertiser 2", reason: "No API access: No access" }] })); }) as any;
    mount();
    const agency = await screen.findByLabelText("Agency performance");
    expect(agency).toHaveTextContent("1,900.00 USD");
    expect(agency).toHaveTextContent("▲ 90% vs previous period");
    expect(agency).toHaveTextContent("12 active · 4 paused");
    expect(screen.getByLabelText("Accounts requiring attention")).toHaveTextContent("Advertiser 2");
    expect(screen.getByLabelText("Spend per day (USD)")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Date range"), { target: { value: "90" } });
    await waitFor(() => expect(urls.some((u) => u.includes("days=90"))).toBe(true));
  });

  it("an advertiser's dashboard shows KPIs, alerts, pacing, tracking, campaigns and an empty state", async () => {
    const detail = { customer_id: "7000000001", name: "Advertiser 1", currency: "USD", time_zone: "America/New_York", eligible: true, sync_status: "OK", sync_error: "",
      kpis: { impressions: 1000, clicks: 50, cost: 250, conversions: 5, conversion_value: null, ctr: 0.05, avg_cpc: 5, cpa: 50 }, change: { cost: 0.1, cpa: -0.2 },
      series: [{ date: "2026-11-20", has_data: true, cost: 250, conversions: 5, clicks: 50 }], campaigns: [{ id: "c1", name: "Search - Brand", status: "PAUSED", type: "SEARCH",
        daily_budget: 20, has_data: true, cost: 250, clicks: 50, ctr: 0.05, avg_cpc: 5, conversions: 5, cpa: 50 }], campaign_counts: { total: 1, active: 0, paused: 1 },
      empty_state: "no_active_campaigns", pacing: { expected_to_date: 0, daily_budget_total: 0 }, tracking: { status: "none", enabled: 0 },
      alerts: [{ level: "amber", text: "No enabled primary conversion action: conversions and CPA cannot be measured." }],
      period: { start: "2026-10-25", end: "2026-11-23", previous: { start: "2026-09-25", end: "2026-10-24" } }, last_synced_at: null };
    globalThis.fetch = vi.fn(async (u: any) => json(String(u).includes("/monitor/accounts/7000000001") ? detail : overview())) as any;
    mount();
    fireEvent.click((await screen.findByText("Advertiser 1")).closest("button")!);
    const perf = await screen.findByLabelText("Account performance");
    expect(within(perf).getByLabelText("Alerts")).toHaveTextContent("No enabled primary conversion action");
    expect(perf).toHaveTextContent("No campaign is active");
    expect(within(perf).getByLabelText("KPI summary")).toHaveTextContent("250.00 USD");
    expect(within(perf).getByLabelText("Budget pacing")).toHaveTextContent("No enabled campaign budget to pace against");
    expect(within(perf).getByRole("table", { name: "Campaigns of the account" })).toHaveTextContent("Paused");
  });

  it("a failed sync shows Google's error and the failing request, never 'no campaigns', and keeps older data marked stale", async () => {
    const failed = { customer_id: "7000000002", name: "Napollo Verified", currency: "USD", time_zone: "America/New_York", eligible: true, sync_status: "FAILED",
      sync_status_label: "Sync failed", sync_error: "campaigns (list_campaigns): Google Ads rejected the request: query_error.UNRECOGNIZED_FIELD — Unrecognized field",
      kpis: null, change: {}, series: [], campaigns: [], campaign_counts: { total: 0, active: 0, paused: 0 }, empty_state: "sync_failed", stale: false,
      pacing: { expected_to_date: 0, daily_budget_total: 0 }, tracking: { status: "none", enabled: 0 }, alerts: [],
      period: { start: "2026-10-25", end: "2026-11-23", previous: { start: "2026-09-25", end: "2026-10-24" } }, last_synced_at: null,
      sync_trace: { status: "FAILED", operations: [{ operation: "customer (get_customer)", status: "ok" }, { operation: "campaigns (list_campaigns)", status: "failed", error: "Unrecognized field" }],
        failed_operation: { operation: "campaigns (list_campaigns)", code: "UNRECOGNIZED_FIELD", request_id: "REQ-123", customer_id: "7000000002", login_customer_id: "7000000000",
          resource: "campaign", query: "SELECT campaign.foo FROM campaign", google_errors: [{ code: "query_error.UNRECOGNIZED_FIELD", message: "Unrecognized field", field_path: "" }] } } };
    globalThis.fetch = vi.fn(async (u: any) => json(String(u).includes("/monitor/accounts/7000000001") ? failed : overview())) as any;
    mount();
    fireEvent.click((await screen.findByText("Advertiser 1")).closest("button")!);
    const perf = await screen.findByLabelText("Account performance");
    expect(perf).not.toHaveTextContent("This account has no campaigns");
    expect(perf).toHaveTextContent("The sync failed before any campaign or metric was stored");
    const req = within(perf).getByLabelText("Failed request");
    expect(req).toHaveTextContent("UNRECOGNIZED_FIELD");
    expect(req).toHaveTextContent("REQ-123");
    expect(req).toHaveTextContent("SELECT campaign.foo FROM campaign");
    expect(req).toHaveTextContent("7000000002 / 7000000000");
  });

  it("older data after a failed sync is shown as stale, not current", async () => {
    const stale = { customer_id: "7000000001", name: "FMD", currency: "USD", time_zone: "America/Los_Angeles", eligible: true, sync_status: "FAILED", sync_status_label: "Sync failed",
      sync_error: "campaign metrics (get_metrics CAMPAIGN): timeout", kpis: { impressions: 10, clicks: 2, cost: 9, conversions: 0, ctr: 0.2, avg_cpc: 4.5, cpa: null }, change: {},
      series: [], campaigns: [], campaign_counts: { total: 2, active: 2, paused: 0 }, empty_state: null, stale: true, data_as_of: "2026-11-22T06:00:00Z",
      pacing: { expected_to_date: 0, daily_budget_total: 0 }, tracking: { status: "none", enabled: 0 }, alerts: [],
      period: { start: "2026-10-25", end: "2026-11-23", previous: { start: "2026-09-25", end: "2026-10-24" } }, last_synced_at: "2026-11-22T06:00:00Z", sync_trace: null };
    globalThis.fetch = vi.fn(async (u: any) => json(String(u).includes("/monitor/accounts/7000000001") ? stale : overview())) as any;
    mount();
    fireEvent.click((await screen.findByText("Advertiser 1")).closest("button")!);
    const perf = await screen.findByLabelText("Account performance");
    expect(perf).toHaveTextContent("The latest sync failed. The figures below are the last successfully stored data");
  });
});
