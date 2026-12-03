import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { GoogleConnections } from "../components/saas/GoogleConnections";

const prod = (provider: string, label: string, over: any = {}) => ({ provider, label, selects: "item", help: "h", state: "not_connected", connected: false, selected: "", error: "", reauthorize: false, last_checked_at: null, scopes: [], ...over });
const json = (b: any) => new Response(JSON.stringify(b), { status: 200, headers: { "content-type": "application/json" } });
const mount = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><GoogleConnections canManage /></QueryClientProvider>);

describe("GoogleConnections", () => {
  it("offers one Connect Google button that starts the all-products flow", async () => {
    const posts: string[] = [];
    globalThis.fetch = vi.fn(async (u: any, init?: any) => {
      if (init?.method === "POST") { posts.push(String(u)); return json({ authorization_url: "https://evil.example/x" }); }
      return json({ oauth_client_configured: true, products: [prod("google_ads", "Google Ads"), prod("ga4", "Analytics"), prod("search_console", "Search Console")] });
    }) as any;
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Connect Google" }));
    await waitFor(() => expect(posts).toEqual(["/api/v1/connect/google/all/start"]));
    expect(await screen.findByText(/does not point at Google/)).toBeInTheDocument();
  });

  it("shows what was imported from the Google sign-in", async () => {
    globalThis.fetch = vi.fn(async () => json({ oauth_client_configured: true, sign_in_import: { imported: ["google_ads", "ga4"], auto_selected: ["ga4"] },
      products: [prod("google_ads", "Google Ads", { connected: true, state: "needs_selection" }), prod("ga4", "Analytics", { connected: true, state: "connected", selected: "p1" }), prod("search_console", "Search Console")] })) as any;
    mount();
    expect(await screen.findByText(/Connected from your Google sign-in: Google Ads, Analytics\./)).toBeInTheDocument();
    expect(screen.getByText(/Selected automatically: Analytics/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Connect Google" })).toBeNull();
  });
});
