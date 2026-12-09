import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";

const post = vi.fn((..._a: any[]) => Promise.resolve({}));
vi.mock("../api/client", () => ({ api: {
  get: () => Promise.resolve([{ task_id: "t1", status: "INSUFFICIENT_DATA", summary: { forecast_status: "unavailable", monthly_budget: 1500, post_draft: {} } }]),
  post: (...a: any[]) => post(...a) } }));
vi.mock("../lib/auth", () => ({ useAuth: () => ({ can: () => true, me: { workspace: {} } }) }));

import { BudgetDecision } from "../pages/Tasks";

const mount = () => render(<QueryClientProvider client={new QueryClient()}><MemoryRouter><BudgetDecision task={{ id: "t1", business_id: "b1" }} /></MemoryRouter></QueryClientProvider>);

describe("budget decision without a measured forecast", () => {
  it("starts with the budget already agreed on the client and sends it", async () => {
    mount();
    const box = await screen.findByLabelText("Client's monthly budget");
    expect(box).toHaveValue(1500);
    fireEvent.click(screen.getByRole("button", { name: "Use this budget and continue" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/tasks/t1/budget-decision", expect.objectContaining({ decision: "ADJUST", monthly_budget: 1500 })));
  });

  it("lets the team clear the box without it snapping back", async () => {
    mount();
    const box = await screen.findByLabelText("Client's monthly budget");
    fireEvent.change(box, { target: { value: "" } });
    expect(box).toHaveValue(null);
    expect(screen.getByRole("button", { name: "Use this budget and continue" })).toBeDisabled();
  });
});
