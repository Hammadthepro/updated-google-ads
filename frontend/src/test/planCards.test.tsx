import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Plan, PlanCards } from "../components/saas/PlanCards";

const plan = (code: string, campaigns: number, runs: number): Plan => ({
  id: code, code, name: code[0].toUpperCase() + code.slice(1), description: "", highlights: [], is_free: false, currency: "USD",
  price_monthly_cents: 39900, price_yearly_cents: 399000, trial_days: 0, usage_period: "month",
  limits: { campaigns, ai_runs: runs }, features: {}, purchasable: { month: true, year: true }, models: [],
});
const plans = [plan("business", 40, 3500)];

describe("PlanCards", () => {
  it("shows the Business limits", () => {
    render(<PlanCards plans={plans} interval="month" action={() => null} />);
    expect(screen.getByText("40 campaign builds / month")).toBeTruthy();
    expect(screen.getByText("3,500 AI runs / month")).toBeTruthy();
    expect(screen.queryByTestId("sales-card")).toBeNull();
  });

  it("adds a Contact sales card that opens the configured email", () => {
    render(<PlanCards plans={plans} interval="month" action={() => null}
      sales={{ kind: "email", href: "mailto:sales@countersign.example", label: "sales@countersign.example" }} />);
    const link = screen.getByRole("link", { name: "Contact sales" });
    expect(link.getAttribute("href")).toBe("mailto:sales@countersign.example");
    expect(link.getAttribute("target")).toBeNull();
  });

  it("opens a sales link in a new tab", () => {
    render(<PlanCards plans={plans} interval="month" action={() => null} sales={{ kind: "url", href: "https://cal.example/sales", label: "" }} />);
    const link = screen.getByRole("link", { name: "Contact sales" });
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
  });

  it("shows the card without a button until a sales contact is set", () => {
    render(<PlanCards plans={plans} interval="month" action={() => null} sales={null} />);
    expect(screen.getByTestId("sales-card")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Contact sales" })).toBeNull();
    expect(screen.getByText("Sales contact coming soon")).toBeTruthy();
  });
});
