import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const get = vi.fn((..._a: any[]) => Promise.resolve({}));
vi.mock("../api/client", () => ({ api: { get: (...a: any[]) => get(...a), post: () => Promise.resolve({}) } }));

import { TimeChart } from "../components/charts/TimeChart";
import { ago, LivePerformance } from "../components/charts/LivePerformance";

const dates = ["2026-12-09", "2026-12-10", "2026-12-11"];
const wrap = (ui: JSX.Element) => render(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>);

describe("TimeChart", () => {
  it("reads each day with the keyboard and lists every value in the table view", () => {
    render(<TimeChart title="Clicks per day" dates={dates} format={(v) => String(v)} partialLast
      series={[{ key: "c", name: "Clicks", values: [3, 7, 2] }]} />);
    const plot = screen.getByRole("img", { name: /Clicks per day/ });
    fireEvent.keyDown(plot, { key: "ArrowRight" });
    expect(screen.getByRole("status")).toHaveTextContent("9 Dec");
    expect(screen.getByRole("status")).toHaveTextContent("3");
    fireEvent.keyDown(plot, { key: "ArrowLeft" });
    fireEvent.keyDown(plot, { key: "ArrowRight" });
    fireEvent.keyDown(plot, { key: "ArrowRight" });
    expect(screen.getByRole("status")).toHaveTextContent("today, so far");
    fireEvent.click(screen.getByRole("button", { name: "Show table" }));
    const rows = screen.getAllByRole("row");
    expect(rows).toHaveLength(4);
    expect(within(rows[2]).getByText("7")).toBeInTheDocument();
  });

  it("has a legend only for two or more series, and says when there is no activity", () => {
    const { rerender } = render(<TimeChart title="One" dates={dates} format={String} series={[{ key: "a", name: "A", values: [0, 0, 0] }]} />);
    expect(screen.queryByLabelText("Legend")).not.toBeInTheDocument();
    expect(screen.getByText("No activity in this period.")).toBeInTheDocument();
    rerender(<TimeChart title="Two" dates={dates} format={String} series={[{ key: "a", name: "A", values: [1, 2, 3] }, { key: "b", name: "B", values: [3, 2, 1] }]} />);
    expect(within(screen.getByLabelText("Legend")).getAllByRole("listitem")).toHaveLength(2);
  });
});

describe("LivePerformance", () => {
  beforeEach(() => get.mockReset());

  it("charts spend separately for each currency and refreshes from the overview series", async () => {
    get.mockResolvedValue({ days: 3, dates, last_synced: new Date().toISOString(),
      totals: dates.map((d, i) => ({ date: d, clicks: i, conversions: i, impressions: 10 })),
      spend: [{ currency: "PKR", points: dates.map((d) => ({ date: d, cost: 5600 })) }, { currency: "USD", points: dates.map((d) => ({ date: d, cost: 20 })) }] });
    wrap(<LivePerformance />);
    expect(await screen.findByText("Spend per day (PKR)")).toBeInTheDocument();
    expect(screen.getByText("Spend per day (USD)")).toBeInTheDocument();
    expect(screen.getByText("Conversions per day")).toBeInTheDocument();
    expect(screen.getByText(/pulled just now/)).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith("/dashboard/series?days=30");
    fireEvent.click(screen.getByRole("button", { name: "7 days" }));
    await waitFor(() => expect(get).toHaveBeenCalledWith("/dashboard/series?days=7"));
  });

  it("for a client shows spend by campaign, folding a fifth campaign into Other", async () => {
    const camp = (n: string) => ({ campaign_id: n, name: n, currency: "USD", points: dates.map((d) => ({ date: d, cost: 1, clicks: 1, conversions: 0 })) });
    get.mockResolvedValue({ days: 3, dates, currency: "USD", last_synced: new Date().toISOString(),
      totals: dates.map((d) => ({ date: d, clicks: 1, conversions: 0, impressions: 1, cost: 5 })),
      spend: [{ currency: "USD", points: dates.map((d) => ({ date: d, cost: 5 })) }], campaigns: ["A", "B", "C", "D", "E"].map(camp) });
    wrap(<LivePerformance clientId="c1" />);
    expect(await screen.findByText("Spend per day by campaign")).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith("/monitor/c1/series?days=30");
    expect(screen.getByText("Other (1)")).toBeInTheDocument();
  });

  it("says when nothing has been pulled from Google Ads yet", async () => {
    get.mockResolvedValue({ days: 30, dates: [], totals: [], spend: [], last_synced: null });
    wrap(<LivePerformance />);
    expect(await screen.findByText(/No Google Ads data has been pulled/)).toBeInTheDocument();
  });
});

describe("ago", () => {
  it("describes how long ago data was pulled", () => {
    const now = Date.parse("2026-12-11T12:00:00Z");
    expect(ago(null)).toBe("never");
    expect(ago("2026-12-11T11:59:30Z", now)).toBe("just now");
    expect(ago("2026-12-11T11:56:00Z", now)).toBe("4 min ago");
    expect(ago("2026-12-11T09:00:00Z", now)).toBe("3 h ago");
    expect(ago("2026-12-10T11:00:00Z", now)).toBe("1 day ago");
  });
});
