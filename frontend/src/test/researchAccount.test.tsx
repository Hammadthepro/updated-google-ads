import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ResearchAccount } from "../components/ResearchAccount";

vi.mock("../lib/auth", () => ({ useAuth: () => ({ can: () => true }) }));
const json = (b: any, status = 200) => new Response(JSON.stringify(b), { status, headers: { "content-type": "application/json" } });
const mount = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ResearchAccount businessId="b1" /></QueryClientProvider>);

describe("Keyword research account", () => {
  it("shows the account resolved automatically with its manager login", async () => {
    globalThis.fetch = vi.fn(async () => json({ status: "resolved", customer_id: "8800000001", login_customer_id: "1000000000", source: "client_link",
      account: { customer_id: "8800000001", name: "Acme Ads" }, candidates: [] })) as any;
    mount();
    expect(await screen.findByText("Acme Ads")).toBeInTheDocument();
    expect(screen.getByText(/client's linked Google Ads account/)).toHaveTextContent("manager 100-000-0000 as login customer");
  });

  it("lets the team choose when several accounts match, and saves the choice", async () => {
    const calls: any[] = [];
    globalThis.fetch = vi.fn(async (u: any, init?: any) => {
      calls.push([String(u), init?.method ?? "GET", init?.body]);
      return json({ status: "ambiguous", customer_id: null, message: "2 Google Ads accounts are linked to this client. Choose one.",
        candidates: [{ customer_id: "8800000001", name: "A" }, { customer_id: "8800000002", name: "B" }] });
    }) as any;
    mount();
    expect(await screen.findByText(/Choose one/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Research account"), { target: { value: "8800000002" } });
    await waitFor(() => expect(calls.some(([u, m, b]) => u.endsWith("/businesses/b1/research-customer") && m === "PUT" && String(b).includes("8800000002"))).toBe(true));
  });
});
