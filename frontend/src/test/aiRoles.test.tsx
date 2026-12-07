import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { useState } from "react";
import { AIRoleRows, useAIRoles } from "../components/AIRoles";

function Harness({ canManage }: { canManage: boolean }) {
  const q = useAIRoles();
  const [opened, setOpened] = useState(new Set(["ai_main", "ai_usage"]));
  const toggle = (k: string) => setOpened((o) => { const n = new Set(o); n.has(k) ? n.delete(k) : n.add(k); return n; });
  return q.data ? <AIRoleRows data={q.data} canManage={canManage} opened={opened} toggle={toggle} /> : null;
}

const json = (body: any, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const providers = [{ key: "openrouter", label: "OpenRouter", key_hint: "sk-or-…", api_features: ["JSON mode"], console: "https://openrouter.ai/keys", discovery: true }];
const role = (over: any = {}) => ({
  role: "main", provider: "openrouter", provider_label: "OpenRouter", model: "qwen/qwen3-32b:free", enabled: true, status: "CONNECTED", source: "configured",
  key: { present: true, source: "saved", fingerprint: "f1f2f3f4f5f6", unreadable: false }, model_meta: {}, models_error: "",
  last_test: { at: null, ok: null, steps: [], error: "", error_kind: "" }, pricing: {}, updated_at: "2026-11-13T10:00:00Z",
  ...over,
});
const overview = (main: any) => ({ roles: { main }, providers, migrated_now: [] });

function mount(canManage = true) {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter><Harness canManage={canManage} /></MemoryRouter></QueryClientProvider>);
}

describe("AI roles", () => {
  afterEach(() => { localStorage.clear(); sessionStorage.clear(); });

  it("shows only the Main AI card with OpenRouter as the single provider", async () => {
    globalThis.fetch = vi.fn(async (u: any) => String(u).includes("/ai/usage") ? json({ models: [], tasks: [], totals: {} }) : json(overview(role()))) as any;
    mount();
    const main = await screen.findByRole("region", { name: "Main AI settings" });
    expect(screen.queryByRole("region", { name: /Challenger/ })).toBeNull();
    expect(screen.getAllByText("Connected").length).toBeGreaterThan(0);  // row status pill
    expect(screen.getAllByText("Enabled in app").length).toBe(1);
    expect(within(main).getByText(/Saved · fingerprint f1f2f3f4f5f6/)).toBeInTheDocument();
    const options = within(main).getAllByRole("option").map((o) => o.textContent);
    expect(options).toEqual(expect.arrayContaining(["OpenRouter"]));
    expect(options.join(" ")).not.toMatch(/Groq|OpenAI|Anthropic|Claude|Gemini/);
    expect(await screen.findByText("No AI requests in this period.")).toBeInTheDocument();
  });

  it("sends a typed key once, never keeps it in the browser, and shows the real test result", async () => {
    const calls: { url: string; body: any }[] = [];
    let saved = role({ status: "UNTESTED", key: { present: true, source: "saved", fingerprint: "a1b2c3d4e5f6", unreadable: false } });
    globalThis.fetch = vi.fn(async (u: any, init?: any) => {
      const url = String(u);
      const body = init?.body ? JSON.parse(init.body) : null;
      calls.push({ url, body });
      if (url.endsWith("/ai/roles/main/test")) return json({ ok: false, recorded: false, error: { kind: "auth_failure", message: "OpenRouter rejected the API key" },
        steps: [{ name: "API key", ok: false, detail: "OpenRouter rejected the API key", error_kind: "auth_failure" }] });
      if (url.endsWith("/ai/roles/main") && init?.method === "PUT") { saved = { ...saved, updated_at: "2026-11-13T11:00:00Z" }; return json(saved); }
      if (url.includes("/ai/usage")) return json({ models: [], tasks: [], totals: {} });
      return json(overview(saved));
    }) as any;
    mount();
    const main = await screen.findByRole("region", { name: "Main AI settings" });
    expect(within(main).getByText(/Saved · fingerprint a1b2c3d4e5f6/)).toBeInTheDocument();
    const keyInput = within(main).getByLabelText(/API key/) as HTMLInputElement;
    expect(keyInput.type).toBe("password");
    fireEvent.change(keyInput, { target: { value: "sk-new-secret-key-123456" } });
    fireEvent.click(within(main).getByRole("button", { name: "Test connection" }));
    expect(await within(main).findByText(/Connection test failed · API key rejected/)).toBeInTheDocument();
    expect(within(main).getByText(/unsaved values; the saved status is unchanged/)).toBeInTheDocument();
    fireEvent.click(within(main).getByRole("button", { name: "Save configuration" }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/ai/roles/main") && c.body?.api_key === "sk-new-secret-key-123456")).toBe(true));
    await waitFor(() => expect((within(main).getByLabelText(/API key/) as HTMLInputElement).value).toBe(""));
    const stored = JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage });
    expect(stored).not.toContain("sk-new-secret");
  });

  it("tells a discovery failure apart and still allows a manual model id", async () => {
    globalThis.fetch = vi.fn(async (u: any) => {
      const url = String(u);
      if (url.endsWith("/models")) return json({ models: [], hidden: [], manual_entry: true, error: { kind: "outage", message: "OpenRouter is unavailable (HTTP 503)", hint: "The provider is unavailable right now." } });
      if (url.includes("/ai/usage")) return json({ models: [{ role: "main", provider: "OpenRouter", model: "gpt-x", requests: 3, failed: 1, input_tokens: 1200, output_tokens: 300, total_tokens: 1500,
        avg_latency_ms: 2100, cost_usd: null, cost_note: "no price known", errors: { rate_limited: 1 } }], tasks: [], totals: {} });
      return json(overview(role({ model: "gpt-x" })));
    }) as any;
    mount();
    const main = await screen.findByRole("region", { name: "Main AI settings" });
    fireEvent.click(within(main).getByRole("button", { name: "Load models" }));
    expect(await within(main).findByText(/Provider unavailable:/)).toBeInTheDocument();
    expect(within(main).getByPlaceholderText(/Model id, exactly as the provider names it/)).toBeInTheDocument();
    const usage = await screen.findByRole("region", { name: "AI usage table" });
    expect(within(usage).getByText("unknown")).toBeInTheDocument();
    expect(within(usage).getByText("Rate limited ×1")).toBeInTheDocument();
  });

  it("is read-only for people who cannot manage integrations", async () => {
    globalThis.fetch = vi.fn(async () => json(overview(role()))) as any;
    mount(false);
    const main = await screen.findByRole("region", { name: "Main AI settings" });
    expect(within(main).queryByRole("button", { name: "Save configuration" })).toBeNull();
    expect(screen.queryByText("AI usage")).toBeNull();
    expect(screen.queryByRole("button", { name: "Test Connection" })).toBeNull();
  });

  it("saves token caps as numbers, shows provider limits separately, and breaks usage down by client", async () => {
    const puts: any[] = [];
    const main = role({ caps: {}, cap_fields: { max_input_tokens: "Max input tokens per request", max_output_tokens: "Max output tokens per request",
      max_total_tokens: "Max total tokens per request", task_budget_tokens: "Token budget per task", client_daily_tokens: "Tokens per client per day",
      client_monthly_tokens: "Tokens per client per month" }, provider_limits: { context_window: 131072, max_output: 32768 } });
    globalThis.fetch = vi.fn(async (u: any, init?: any) => {
      const url = String(u);
      if (url.includes("/ai/usage")) return json({ models: [{ role: "main", provider: "openrouter", model: "m", requests: 3, failed: 0, input_tokens: 900, output_tokens: 300, total_tokens: 1200, errors: {} }],
        tasks: [], totals: {}, clients: [{ client: "ABC Home & Commercial Services", requests: 3, failed: 0, input_tokens: 900, output_tokens: 300, by_role: { main: 1000 } }],
        daily: [], monthly: [], note: "Tokens as reported by each provider." });
      if (url.includes("/budget")) return json({ role: "main", caps: { client_daily_tokens: 250000 }, day: "2026-11-15", clients: [] });
      if (init?.method === "PUT") { puts.push(JSON.parse(init.body)); return json(main); }
      return json(overview(main));
    }) as any;
    mount();
    const region = await screen.findByRole("region", { name: "Main AI settings" });
    const section = within(region).getByRole("region", { name: "Main AI token limits" });  // visible without expanding anything
    expect(within(section).getByText(/Application limits · set here, enforced before sending/)).toBeInTheDocument();
    const limits = within(region).getByLabelText("Provider limits");
    expect(within(limits).getByText("131,072 tokens")).toBeInTheDocument();
    expect(within(limits).getByText("32,768 tokens")).toBeInTheDocument();
    fireEvent.change(within(region).getByLabelText(/^Tokens per client per day/), { target: { value: "250,000" } });
    fireEvent.click(within(region).getByRole("button", { name: "Save configuration" }));
    await waitFor(() => expect(puts.length).toBe(1));
    expect(puts[0].caps).toEqual({ client_daily_tokens: "250000" });
    const byClient = await screen.findByRole("table", { name: "Usage clients" });
    expect(within(byClient).getByText("ABC Home & Commercial Services")).toBeInTheDocument();
    expect(within(byClient).getByText("1,200")).toBeInTheDocument();
  });

  it("offers an optional light model from the loaded model list and saves it with the configuration", async () => {
    const puts: any[] = [];
    const main = role({ model: "big/model", light_model: "" });
    globalThis.fetch = vi.fn(async (u: any, init?: any) => {
      const url = String(u);
      if (url.endsWith("/models")) return json({ models: [{ id: "big/model" }, { id: "small/model" }], hidden: [], error: null, fetched_at: "2026-11-13T10:00:00Z", cached: false });
      if (url.includes("/ai/usage")) return json({ models: [], tasks: [], totals: {} });
      if (init?.method === "PUT") { puts.push(JSON.parse(init.body)); return json({ ...main, light_model: "small/model" }); }
      return json(overview(main));
    }) as any;
    mount();
    const region = await screen.findByRole("region", { name: "Main AI settings" });
    const light = within(region).getByLabelText(/Light model/) as HTMLSelectElement;
    expect(within(region).getByText(/Used for simple tasks \(keyword labels, summaries, ad text fixes\)\. Harder tasks stay on the main model\./)).toBeInTheDocument();
    expect(within(light).getByRole("option", { name: "None — the main model does everything" })).toBeInTheDocument();
    fireEvent.click(within(region).getByRole("button", { name: "Load models" }));
    await within(light).findByRole("option", { name: "small/model" });
    fireEvent.change(light, { target: { value: "small/model" } });
    fireEvent.click(within(region).getByRole("button", { name: "Save configuration" }));
    await waitFor(() => expect(puts.length).toBe(1));
    expect(puts[0].light_model).toBe("small/model");
  });

  it("shows a saved light model in the card summary", async () => {
    globalThis.fetch = vi.fn(async (u: any) => String(u).includes("/ai/usage") ? json({ models: [], tasks: [], totals: {} }) : json(overview(role({ light_model: "small/model" })))) as any;
    mount();
    const region = await screen.findByRole("region", { name: "Main AI settings" });
    expect((within(region).getByLabelText(/Light model/) as HTMLSelectElement).value).toBe("small/model");
    fireEvent.click(screen.getAllByRole("button", { expanded: true }).find((b) => b.getAttribute("aria-controls") === "panel-ai_main")!);  // collapse: the summary line appears
    expect(await screen.findByText(/light: small\/model/)).toBeInTheDocument();
  });
});
