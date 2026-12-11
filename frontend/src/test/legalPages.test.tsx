import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import App from "../App";

let signedIn = false;
vi.mock("../lib/auth", () => ({
  AuthProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  useAuth: () => ({ user: signedIn ? { id: "u1" } : null, me: signedIn ? { workspace: { is_platform: true }, onboarding: {}, user: {} } : null, loading: false, can: () => true, refresh: () => {} }),
}));

const at = (path: string) =>
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter initialEntries={[path]}><App /></MemoryRouter></QueryClientProvider>);

beforeEach(() => {
  signedIn = false;
  globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({}), { status: 200, headers: { "content-type": "application/json" } })) as any;
});

describe("legal pages", () => {
  it.each([["/privacy", "Privacy Policy"], ["/terms", "Terms of Service"]])("serves %s publicly with a date, a way home and the Auto Ads Pilot name", async (path, title) => {
    at(path);
    expect(await screen.findByRole("heading", { level: 1, name: title })).toBeInTheDocument();
    expect(screen.getByText(/Last updated: /)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Back to home/ })).toHaveAttribute("href", "/welcome");
    expect(screen.getAllByText("Auto Ads Pilot").length).toBeGreaterThan(0);
    expect(document.body.textContent).not.toMatch(/Google Ads AI Agent/);
  });

  it("is reachable when signed in too", async () => {
    signedIn = true;
    at("/privacy");
    expect(await screen.findByRole("heading", { level: 1, name: "Privacy Policy" })).toBeInTheDocument();
  });

  it("states what the app does with data", async () => {
    at("/privacy");
    await screen.findByRole("heading", { level: 1, name: "Privacy Policy" });
    for (const word of [/OpenRouter/, /PostgreSQL/, /Google Analytics 4/, /crawls/, /approved it/]) expect(document.body.textContent).toMatch(word);
  });

  it("links both pages from the landing footer", async () => {
    at("/welcome");
    expect(await screen.findByRole("link", { name: "Privacy" })).toHaveAttribute("href", "/privacy");
    expect(screen.getByRole("link", { name: "Terms" })).toHaveAttribute("href", "/terms");
  });

  it("links both pages from the sign-up consent line and the sign-in footer", async () => {
    const { unmount } = at("/signup");
    expect(await screen.findByRole("link", { name: "Terms of Service" })).toHaveAttribute("href", "/terms");
    expect(screen.getByRole("link", { name: "Privacy Policy" })).toHaveAttribute("href", "/privacy");
    unmount();
    at("/login");
    expect(await screen.findByRole("link", { name: "Terms" })).toHaveAttribute("href", "/terms");
    expect(screen.getByRole("link", { name: "Privacy" })).toHaveAttribute("href", "/privacy");
  });
});
