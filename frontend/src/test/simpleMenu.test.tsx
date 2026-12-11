import { render, screen, fireEvent, within, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import Layout from "../components/Layout";
import WorkspaceHub from "../pages/WorkspaceHub";
import { SectionTabs } from "../components/SectionTabs";

let auth: any;
vi.mock("../lib/auth", () => ({ ROLE_LABEL: { owner: "Owner" }, useAuth: () => auth }));
const mkAuth = (o: { id?: string; platform?: boolean; admin?: boolean; perms?: string[] } = {}) => ({
  user: { id: o.id ?? "u1", email: "a@b.co", name: "Ann", role: "owner" }, logout: vi.fn(),
  me: { user: { id: o.id ?? "u1" }, workspace: { is_platform: !!o.platform }, is_platform_admin: !!o.admin, plan: null },
  can: (p: string) => (o.perms ?? ["users.manage", "settings.view"]).includes(p) });

function mount(path: string, element: JSX.Element = <div>page</div>) {
  globalThis.fetch = vi.fn(async (u: any) => new Response(JSON.stringify(String(u).includes("/approvals") ? [{ id: "a" }, { id: "b" }, { id: "c" }] : {}))) as any;
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter initialEntries={[path]}>
    <Routes><Route element={<Layout />}><Route path="*" element={element} /></Route></Routes></MemoryRouter></QueryClientProvider>);
}
const main = () => within(screen.getByRole("navigation", { name: "Main" }));

beforeEach(() => { auth = mkAuth(); window.localStorage.clear(); });

describe("Simple menu", () => {
  it("shows only the everyday entries by default", () => {
    mount("/");
    const labels = main().getAllByRole("link").map((a) => a.textContent?.replace(/\d+$/, "").trim());
    expect(labels).toEqual(["Home", "Clients", "Campaigns", "Approvals", "Results", "Settings"]);
    expect(main().queryByText("Work queue")).toBeNull();
  });
  it("shows Admin only to platform staff", () => {
    auth = mkAuth({ admin: true, platform: true });
    mount("/");
    expect(main().getByRole("link", { name: "Admin" })).toBeInTheDocument();
  });
  it("badges Approvals with the number waiting", async () => {
    mount("/");
    expect(await screen.findByTestId("approvals-badge")).toHaveTextContent("3");
  });
  it("highlights the section for sub-pages", () => {
    mount("/tasks/123");
    expect(main().getByRole("link", { name: "Campaigns" })).toHaveAttribute("aria-current", "page");
    expect(main().getByRole("link", { name: "Home" })).not.toHaveAttribute("aria-current");
  });
  it.each([["/weekly", "Results"], ["/accounts", "Clients"], ["/billing", "Settings"], ["/overview", "Home"], ["/approvals/9", "Approvals"]])("%s highlights %s", (path, label) => {
    mount(path);
    expect(main().getByRole("link", { name: new RegExp(`^${label}`) })).toHaveAttribute("aria-current", "page");
  });
  it("restores the full grouped menu with the advanced switch and remembers it per user", () => {
    const first = mount("/");
    const sw = screen.getByRole("switch", { name: "Show advanced menu" });
    expect(sw).toHaveAttribute("aria-checked", "false");
    fireEvent.click(sw);
    expect(screen.getByRole("switch", { name: "Show advanced menu" })).toHaveAttribute("aria-checked", "true");
    for (const l of ["Overview", "Google Ads accounts", "Campaign plans", "Work queue", "Research & audits", "Monitoring", "Reports", "Experiments", "Playbook", "Activity log"]) expect(main().getByText(l)).toBeInTheDocument();
    expect(main().queryByText("Agent")).not.toBeInTheDocument();  // the agent chat was removed
    expect(window.localStorage.getItem("gaa.nav.advanced.u1")).toBe("1");
    first.unmount();
    mount("/");
    expect(main().getByText("Work queue")).toBeInTheDocument();
    first.unmount?.();
    auth = mkAuth({ id: "u2" });
    document.body.innerHTML = "";
    mount("/");
    expect(screen.getByRole("switch", { name: "Show advanced menu" })).toHaveAttribute("aria-checked", "false");
  });
  it("works in the mobile drawer", async () => {
    mount("/");
    fireEvent.click(screen.getByRole("button", { name: "Open navigation" }));
    const dialog = screen.getByRole("dialog", { name: "Navigation" });
    expect(within(dialog).getByRole("link", { name: "Campaigns" })).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("link", { name: "Results" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Navigation" })).toBeNull());
  });
});

describe("SectionTabs", () => {
  it("marks the current tab", () => {
    render(<MemoryRouter initialEntries={["/weekly"]}><SectionTabs section="results" /></MemoryRouter>);
    expect(screen.getByRole("link", { name: "Reports" })).toHaveAttribute("aria-current", "page");
    expect(screen.getAllByRole("link").map((a) => a.textContent)).toEqual(["Monitoring", "Reports", "Experiments", "Playbook"]);
  });
});

describe("Settings hub", () => {
  const hub = () => render(<MemoryRouter><WorkspaceHub /></MemoryRouter>);
  it("links to every workspace setting", () => {
    hub();
    const links = Object.fromEntries(screen.getAllByRole("link").map((a) => [a.textContent?.split(/(?<=[a-z])(?=[A-Z])/)[0] ?? "", a.getAttribute("href")]));
    for (const href of ["/integrations/google", "/ai-model", "/billing", "/users", "/activity", "/account"]) expect(Object.values(links)).toContain(href);
    expect(Object.values(links)).not.toContain("/admin");
    expect(Object.values(links)).not.toContain("/settings");
  });
  it("adds the platform pages for platform staff", () => {
    auth = mkAuth({ admin: true, platform: true });
    hub();
    const hrefs = screen.getAllByRole("link").map((a) => a.getAttribute("href"));
    expect(hrefs).toEqual(expect.arrayContaining(["/admin", "/integrations", "/settings"]));
  });
});
