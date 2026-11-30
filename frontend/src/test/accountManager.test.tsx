import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import AccountManager from "../components/AccountManager";

vi.mock("../lib/auth", () => ({ useAuth: () => ({ can: () => true }) }));
const mon = (state: string, label: string, over: any = {}) => ({ state, label, eligible: state !== "not_eligible", reason: "", enabled: true, sync_status: "NEVER", error: "", ...over });
const ACCOUNTS = [
  { id: "g1", customer_id: "1110000001", customer_id_display: "111-000-0001", name: "Acme Plumbing", status: "ENABLED", selectable: true, currency_code: "USD", time_zone: "America/Chicago", parent_customer_id: "1000000000", level: 1, discovery_state: "ACTIVE", unavailable_reason: "",
    client_id: null, client_name: null, monitoring: mon("synced", "Synced"), last_synced_at: "2026-11-20T10:00:00Z", ga4: { property_id: null, property_name: null, association: null }, writes_allowed: false },
  { id: "g2", customer_id: "1110000002", customer_id_display: "111-000-0002", name: "Old Dental", status: "CLOSED", selectable: false, currency_code: "USD", time_zone: "America/Phoenix", parent_customer_id: "2000000000", level: 2, discovery_state: "ACTIVE", unavailable_reason: "Account is closed",
    client_id: "c1", client_name: "Dental Client", monitoring: mon("not_eligible", "Not monitored", { reason: "Account status is CLOSED in Google Ads" }), last_synced_at: null,
    ga4: { property_id: "555", property_name: "Dental GA4", association: "CONFIRMED" }, writes_allowed: true },
];
const REASON = "Manager 4433432999 has no client accounts. The only account(s) linked to it are manager account(s): Sub MCC (5484362542), with no client accounts below.";
const MANAGERS = [
  { customer_id: "4433432999", customer_id_display: "443-343-2999", name: "Root MCC", status: "ENABLED", is_manager: true, parent_customer_id: "", level: 0, selectable: false },
  { customer_id: "5484362542", customer_id_display: "548-436-2542", name: "Sub MCC", status: "ENABLED", is_manager: true, parent_customer_id: "4433432999", level: 1, selectable: false },
];
const calls: { url: string; method: string; body?: string }[] = [];

function setup(opts: { manager?: string | null; selected?: any; empty?: boolean; ga4?: any } = {}) {
  calls.length = 0;
  globalThis.fetch = vi.fn(async (url: any, init: any = {}) => {
    const u = String(url), method = init.method ?? "GET";
    calls.push({ url: u, method, body: init.body });
    const ws = { manager_customer_id: opts.manager === undefined ? "1000000000" : opts.manager, manager_name: "Agency MCC", client_accounts: 2, accounts_discovered_at: "2026-11-10T10:00:00Z", discovery_status: "OK", discovery_message: "", manager_accounts: [] as any[],
      oauth: { status: "CONNECTED", connected_account: "ads@agency.example", last_test_ok: true, last_error: "" },
      ...(opts.empty ? { manager_customer_id: "4433432999", manager_name: "Root MCC", manager_source: "integration_setting", client_accounts: 0, discovery_status: "NO_CLIENTS", discovery_message: REASON, manager_accounts: MANAGERS } : {}) };
    if (u.includes("/google-ads/status")) return new Response(JSON.stringify({ ...ws, selected: opts.selected ?? null }));
    if (u.includes("/google-ads/accounts/refresh")) return new Response(JSON.stringify(opts.empty
      ? { found: 2, client_accounts_found: 0, sub_managers_found: 1, no_clients_reason: REASON, errors: [] }
      : { found: 2, client_accounts_found: 2, sub_managers_found: 0, no_clients_reason: "", errors: [] }));
    if (u.includes("/ga4")) return new Response(JSON.stringify(method === "PUT" ? { customer_id: "1110000001", current: { property: "111" }, linked_in_ga4: true }
      : opts.ga4 ?? { status: "suggested", message: "GA4 property Acme site (111) is linked to this Google Ads account in GA4. Confirm it to use it.",
        suggested: [{ property: "111", name: "Acme site", ads_customer_ids: ["1110000001"] }], properties: [{ property: "111", name: "Acme site", ads_customer_ids: ["1110000001"] }, { property: "222", name: "Other", ads_customer_ids: [] }] }));
    if (u.includes("/google-ads/accounts")) {
      const q = new URL(u, "http://x").searchParams;
      const term = (q.get("q") ?? "").toLowerCase(), st = q.get("status") ?? "";
      const items = (opts.empty ? [] : ACCOUNTS).filter((a) => (!term || a.name.toLowerCase().includes(term) || (a.client_name ?? "").toLowerCase().includes(term)) && (!st || a.status === st));
      return new Response(JSON.stringify({ ...ws, total: items.length, items }));
    }
    if (u.includes("/google-ads/selection") && method === "PUT") return new Response(JSON.stringify({ selected: ACCOUNTS[0] }));
    if (u.endsWith("/clients")) return new Response(JSON.stringify([{ id: "c1", name: "Dental Client" }, { id: "c2", name: "Acme Client" }]));
    return new Response("{}");
  }) as any;
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter><AccountManager /></MemoryRouter></QueryClientProvider>);
}
const openRow = async (name: string) => fireEvent.click((await screen.findByText(name)).closest("button")!);

describe("Account management view", () => {
  it("shows the MCC connection header: manager, ID, OAuth status, count and last refresh", async () => {
    setup();
    const header = await screen.findByLabelText("MCC connection");
    await waitFor(() => expect(header).toHaveTextContent("Agency MCC"));
    expect(header).toHaveTextContent("100-000-0000");
    expect(header).toHaveTextContent("OAuth connected");
    expect(header).toHaveTextContent("2 client account(s)");
    expect(header).toHaveTextContent("last refreshed");
  });

  it("lists every account once with status, optional client link, monitoring, last sync, GA4 and write authorization", async () => {
    setup();
    const list = await screen.findByRole("list", { name: "Google Ads client accounts" });
    await within(list).findByText("Acme Plumbing");
    expect(within(list).getAllByRole("listitem")).toHaveLength(2);
    expect(list).toHaveTextContent("111-000-0001");
    expect(list).toHaveTextContent("No client linked (optional)");
    expect(list).toHaveTextContent("Client: Dental Client");
    expect(list).toHaveTextContent("Synced");
    expect(list).toHaveTextContent("Not monitored");
    expect(list).toHaveTextContent("GA4 Dental GA4");
    expect(list).toHaveTextContent("GA4 not associated");
    expect(list).toHaveTextContent("Writes allowed");
    expect(list).toHaveTextContent("Read-only");
    expect(list).toHaveTextContent("Account is closed");
    expect(screen.queryByRole("table")).toBeNull();  // stacked rows on small screens: no wide table that scrolls horizontally
  });

  it("searches, filters, sorts and pages through the backend", async () => {
    setup();
    await screen.findByText("Acme Plumbing");
    fireEvent.change(screen.getByLabelText("Search accounts"), { target: { value: "dental client" } });
    await waitFor(() => expect(screen.queryByText("Acme Plumbing")).toBeNull());
    expect(await screen.findByText("Old Dental")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Filter by client link"), { target: { value: "unlinked" } });
    fireEvent.change(screen.getByLabelText("Filter by monitoring"), { target: { value: "sync_failed" } });
    fireEvent.click(screen.getByLabelText("Sort by Linked client"));
    fireEvent.click(screen.getByLabelText("Sort by Linked client"));
    await waitFor(() => expect(calls.some((c) => c.url.includes("linked=unlinked") && c.url.includes("monitoring=sync_failed") && c.url.includes("sort=client") && c.url.includes("direction=desc") && c.url.includes("limit=25"))).toBe(true));
    fireEvent.change(screen.getByLabelText("Search accounts"), { target: { value: "zzz" } });
    expect(await screen.findByText("No accounts match this search.")).toBeInTheDocument();
  });

  it("groups accounts under their manager and collapses a group", async () => {
    setup();
    await screen.findByText("Acme Plumbing");
    fireEvent.click(screen.getByLabelText("Group by manager"));
    const toggle = await screen.findByRole("button", { name: /200-000-0000/ });
    await waitFor(() => expect(calls.some((c) => c.url.includes("sort=hierarchy"))).toBe(true));
    fireEvent.click(toggle);
    expect(screen.queryByText("Old Dental")).toBeNull();
    expect(screen.getByText("Acme Plumbing")).toBeInTheDocument();
  });

  it("stores the selection in the backend using the 10-digit API format", async () => {
    setup();
    await openRow("Acme Plumbing");
    fireEvent.click(await screen.findByRole("button", { name: "Select" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url.endsWith("/google-ads/selection"))).toBe(true));
    expect(JSON.parse(calls.find((c) => c.method === "PUT")!.body!)).toEqual({ customer_id: "1110000001" });
  });

  it("does not offer selection for an unusable account", async () => {
    setup();
    await openRow("Old Dental");
    expect(await screen.findByRole("button", { name: "Select" })).toBeDisabled();
  });

  it("links an account to a client optionally and keeps write authorization separate", async () => {
    setup();
    await openRow("Acme Plumbing");
    const details = await screen.findByLabelText("Details of 111-000-0001");
    expect(details).toHaveTextContent("monitoring does not need it");
    expect(details).toHaveTextContent("Write authorization (separate from monitoring and linking)");
    await waitFor(() => expect(within(details).getByLabelText(/Change the client linked to/)).toHaveTextContent("Acme Client"));
    fireEvent.change(within(details).getByLabelText(/Change the client linked to/), { target: { value: "c2" } });
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/ads-accounts/g1/link") && c.body!.includes("c2"))).toBe(true));
    expect(calls.some((c) => c.url.includes("write-allowlist"))).toBe(false);
  });

  it("finds the GA4 property from the verified Ads link and confirms it", async () => {
    setup();
    await openRow("Acme Plumbing");
    fireEvent.click(await screen.findByRole("button", { name: "Find GA4 property" }));
    expect(await screen.findByText(/is linked to this Google Ads account in GA4/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("GA4 property to use"), { target: { value: "111" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm property" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.url.endsWith("/google-ads/accounts/1110000001/ga4") && c.body === JSON.stringify({ property_id: "111" }))).toBe(true));
  });

  it("says GA4 is not connected instead of guessing", async () => {
    setup({ ga4: { status: "not_connected", message: "GA4 not connected: connect Google Analytics.", suggested: [], properties: [] } });
    await openRow("Acme Plumbing");
    fireEvent.click(await screen.findByRole("button", { name: "Find GA4 property" }));
    expect(await screen.findByText(/GA4 not connected/)).toBeInTheDocument();
    expect(screen.queryByLabelText("GA4 property to use")).toBeNull();
  });

  it("refreshes accounts and says the selection was kept", async () => {
    setup({ selected: ACCOUNTS[0] });
    fireEvent.click(await screen.findByRole("button", { name: "Refresh accounts" }));
    expect(await screen.findByText(/2 client account\(s\) found/)).toBeInTheDocument();
    expect(screen.getByText(/Your selection was kept/)).toBeInTheDocument();
    expect(screen.getByLabelText("Selected account")).toHaveTextContent("Acme Plumbing");
  });

  it("recognises a manager saved on the integration instead of saying none is selected", async () => {
    setup({ empty: true });
    expect(await screen.findByText(/from the manager ID saved on the Google Ads integration/)).toBeInTheDocument();
    expect(screen.queryByText(/No manager \(MCC\) account is selected yet/)).toBeNull();
  });

  it("lists manager accounts separately and never offers them for selection", async () => {
    setup({ empty: true });
    const list = await screen.findByLabelText("Google Ads manager accounts");
    expect(list).toHaveTextContent("Root MCC");
    expect(list).toHaveTextContent("selected manager");
    expect(list).toHaveTextContent("sub-manager under 4433432999");
    expect(screen.getByLabelText("Google Ads client accounts")).not.toHaveTextContent("Sub MCC");
    expect(screen.queryByRole("button", { name: "Select" })).toBeNull();
  });

  it("shows the stored reason for zero client accounts on load, and no false success after a refresh", async () => {
    setup({ empty: true });
    expect(await screen.findByText(REASON)).toBeInTheDocument();
    expect(screen.getByText("No client accounts below this manager.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Refresh accounts" }));
    expect(await screen.findByText(/No client accounts were found\./)).toBeInTheDocument();
    expect(screen.queryByText(/Your selection was kept/)).toBeNull();
  });

  it("tells the user to choose a manager first when none is selected", async () => {
    setup({ manager: null });
    expect(await screen.findByText(/No manager \(MCC\) account is selected yet/)).toBeInTheDocument();
  });
});
