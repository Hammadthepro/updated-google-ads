import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { Ga4Coverage } from "../components/GoogleCapabilities";

const json = (b: any) => new Response(JSON.stringify(b), { headers: { "content-type": "application/json" } });
const COV = { connected: true, discovered_at: "2026-11-23T10:00:00Z", properties: 3, discovery_status: "ok", counts: { linked: 1, ambiguous: 1, no_match: 1 },
  accounts: [
    { customer_id: "1110000001", name: "Northside", state: "linked", reason: "verified Google Ads link in GA4", property: { property: "111", name: "Northside site" }, candidates: [] },
    { customer_id: "1110000002", name: "Brightsmile", state: "ambiguous", reason: "2 properties are linked", property: null, candidates: [{ property: "222", name: "Main" }, { property: "333", name: "Promo" }] },
    { customer_id: "1110000003", name: "Summit", state: "no_match", reason: "No property visible to the connected Google user is linked to this account", property: null, candidates: [] }] };

describe("GA4 coverage", () => {
  it("lists every account's GA4 state, asks once only when ambiguous, and never asks for a property ID", async () => {
    const calls: [string, string, any][] = [];
    globalThis.fetch = vi.fn(async (u: any, init: any = {}) => { calls.push([String(u), init.method ?? "GET", init.body]); return json(COV); }) as any;
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter><Ga4Coverage canManage connected /></MemoryRouter></QueryClientProvider>);
    expect(await screen.findByText(/3 propert\(ies\) found/)).toBeInTheDocument();
    expect(screen.getByText(/2 account\(s\) need a one-time choice or more GA4 permissions/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show 3 account(s)" }));
    expect(screen.getByText("Linked (verified in GA4)")).toBeInTheDocument();
    expect(screen.getByText(/No property visible to the connected Google user/)).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).toBeNull();
    fireEvent.change(screen.getByLabelText("GA4 property for 1110000002"), { target: { value: "333" } });
    await waitFor(() => expect(calls.some(([u, m, b]) => u.endsWith("/google-ads/accounts/1110000002/ga4") && m === "PUT" && String(b).includes("333"))).toBe(true));
    fireEvent.click(screen.getByRole("button", { name: "Discover properties" }));
    await waitFor(() => expect(calls.some(([u, m]) => u.endsWith("/google-ads/ga4/discover") && m === "POST")).toBe(true));
  });
});
