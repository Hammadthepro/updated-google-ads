import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const post = vi.fn((..._a: any[]) => Promise.resolve({}));
vi.mock("../api/client", () => ({ api: { get: () => Promise.resolve({}), post: (...a: any[]) => post(...a) } }));
vi.mock("../lib/auth", () => ({ useAuth: () => ({ can: () => true, me: { workspace: {} } }) }));

import { CurrencyReview } from "../components/CurrencyReview";
import { money } from "../components/ui";

const mount = (review: any) => render(<QueryClientProvider client={new QueryClient()}><CurrencyReview review={review} businessId="b1" /></QueryClientProvider>);
const rated = { from: "USD", to: "PKR", amount: 1500, proposed: 420000, rate: 280, as_of: "2026-12-11", source: "open.er-api.com" };

describe("money", () => {
  it("formats in the given currency", () => {
    const pkr = money(420000, "PKR");
    expect(pkr).toContain("420,000");
    expect(/PKR|Rs/.test(pkr)).toBe(true);
    expect(/\$5\.00/.test(money(5, "USD"))).toBe(true);
    expect(money(null, "PKR")).toBe("—");
  });
  it("falls back for an unknown code", () => { expect(money(5, "ZZ")).toContain("5"); });
});

describe("CurrencyReview", () => {
  beforeEach(() => post.mockClear());

  it("explains the conversion and posts the edited amount", async () => {
    mount(rated);
    expect(screen.getByText(/uses PKR/)).toBeInTheDocument();
    expect(screen.getByText(/1 USD = 280 PKR/)).toBeInTheDocument();
    const box = screen.getByLabelText("Monthly budget (PKR)");
    expect(box).toHaveValue(420000);
    fireEvent.change(box, { target: { value: "400000" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm budget in PKR" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/businesses/b1/budget-currency", { monthly_budget: 400000 }));
  });

  it("without a rate starts empty and needs a positive number", () => {
    mount({ ...rated, proposed: null, rate: null, as_of: null, source: null });
    expect(screen.getByText(/exchange rate isn't available/)).toBeInTheDocument();
    const box = screen.getByLabelText("Monthly budget (PKR)");
    const btn = screen.getByRole("button", { name: "Confirm budget in PKR" });
    expect(box).toHaveValue(null);
    expect(btn).toBeDisabled();
    fireEvent.change(box, { target: { value: "0" } });
    expect(btn).toBeDisabled();
    fireEvent.change(box, { target: { value: "350000" } });
    expect(btn).toBeEnabled();
  });

  it("a task's own figure is confirmed on the task", async () => {
    render(<QueryClientProvider client={new QueryClient()}><CurrencyReview review={{ ...rated, kind: "task", field: "monthly_budget" }} taskId="t1" /></QueryClientProvider>);
    fireEvent.click(screen.getByRole("button", { name: "Confirm budget in PKR" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/tasks/t1/budget-currency", { monthly_budget: 420000 }));
  });

  it("a business review posts to the business it names", async () => {
    render(<QueryClientProvider client={new QueryClient()}><CurrencyReview review={{ ...rated, kind: "business", business_id: "b9" }} businessId="b1" /></QueryClientProvider>);
    fireEvent.click(screen.getByRole("button", { name: "Confirm budget in PKR" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/businesses/b9/budget-currency", { monthly_budget: 420000 }));
  });
});
