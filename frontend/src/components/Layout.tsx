import { useEffect, useState } from "react";
import { ErrorBoundary } from "./ErrorBoundary";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { Me, ROLE_LABEL, useAuth } from "../lib/auth";
import { Lockup, Mark } from "./brand/Brand";
import { Icon } from "./icons";
import { SECTIONS } from "./SectionTabs";
import { cx } from "./ui";

type Item = { to: string; label: string; icon: string; perm?: string; platform?: boolean; admin?: boolean };
/** Product areas, not workflow steps. The agent is the home; everything else is a view onto the same shared record. */
const NAV: { group: string; items: Item[] }[] = [
  { group: "Workspace", items: [{ to: "/", label: "Agent", icon: "agent" }, { to: "/overview", label: "Overview", icon: "overview" }] },
  { group: "Clients", items: [{ to: "/clients", label: "Clients", icon: "clients" }, { to: "/accounts", label: "Google Ads accounts", icon: "accounts" }] },
  { group: "Campaigns", items: [{ to: "/planner", label: "Campaign plans", icon: "campaigns" }, { to: "/tasks", label: "Work queue", icon: "work" },
    { to: "/approvals", label: "Approvals", icon: "approvals" }] },
  { group: "Intelligence", items: [{ to: "/audits", label: "Research & audits", icon: "research" }, { to: "/monitor", label: "Monitoring", icon: "monitoring" },
    { to: "/weekly", label: "Reports", icon: "reports" }, { to: "/experiments", label: "Experiments", icon: "experiments" }, { to: "/learning", label: "Playbook", icon: "playbook" }] },
  { group: "Account", items: [{ to: "/integrations/google", label: "Google connections", icon: "globe" }, { to: "/ai-model", label: "AI model & usage", icon: "layers" },
    { to: "/billing", label: "Billing", icon: "key" }, { to: "/users", label: "Users & roles", icon: "users", perm: "users.manage" }, { to: "/activity", label: "Activity log", icon: "activity" }] },
  { group: "Platform", items: [{ to: "/admin", label: "Admin", icon: "shield", admin: true }, { to: "/integrations", label: "Integrations", icon: "integrations", platform: true },
    { to: "/settings", label: "Settings", icon: "settings", perm: "settings.view", platform: true }] },
];

/** The default menu: seven everyday places. `match` lists every path prefix that belongs to the entry, so sub-pages keep it highlighted. */
type Simple = { to: string; label: string; icon: string; match: string[]; badge?: boolean; admin?: boolean };
const prefixes = (k: keyof typeof SECTIONS) => SECTIONS[k].tabs.map((t) => t.to);
const SIMPLE: Simple[] = [
  { to: "/", label: "Home", icon: "agent", match: ["/", "/overview"] },
  { to: "/clients", label: "Clients", icon: "clients", match: [...prefixes("clients"), "/audit-reports", "/businesses"] },
  { to: "/planner", label: "Campaigns", icon: "campaigns", match: prefixes("campaigns") },
  { to: "/approvals", label: "Approvals", icon: "approvals", match: ["/approvals"], badge: true },
  { to: "/monitor", label: "Results", icon: "monitoring", match: prefixes("results") },
  { to: "/workspace", label: "Settings", icon: "settings", match: ["/workspace", "/integrations", "/ai-model", "/billing", "/users", "/activity", "/account", "/settings"] },
  { to: "/admin", label: "Admin", icon: "shield", match: ["/admin"], admin: true },
];
export const onPath = (path: string, match: string[]) => match.some((m) => (m === "/" ? path === "/" : path === m || path.startsWith(m + "/")));

/** Where a route lives in the product, for the header trail. Detail pages name their parent list. */
const TRAIL: [RegExp, string, string?][] = [
  [/^\/overview/, "Overview"], [/^\/clients\/new/, "New client", "/clients"], [/^\/clients\/[^/]+\/edit/, "Edit client", "/clients"], [/^\/clients\/./, "Client", "/clients"], [/^\/clients/, "Clients"],
  [/^\/audit-reports\//, "Client audit", "/audits"], [/^\/businesses\/./, "Business", "/businesses"], [/^\/businesses/, "Businesses"], [/^\/accounts/, "Google Ads accounts"],
  [/^\/tasks\/./, "Task", "/tasks"], [/^\/tasks/, "Work queue"], [/^\/audits\/./, "Audit", "/audits"], [/^\/audits/, "Research & audits"],
  [/^\/planner\/./, "Plan", "/planner"], [/^\/planner/, "Campaign plans"], [/^\/approvals\/./, "Approval", "/approvals"], [/^\/approvals/, "Approvals"],
  [/^\/monitor/, "Monitoring"], [/^\/weekly/, "Reports"], [/^\/experiments/, "Experiments"], [/^\/learning/, "Playbook"], [/^\/users/, "Users & roles"],
  [/^\/integrations\/google/, "Google connections"], [/^\/integrations/, "Integrations"], [/^\/settings/, "Settings"], [/^\/activity/, "Activity log"], [/^\/workspace/, "Settings"],
  [/^\/ai-model/, "AI model & usage"], [/^\/billing/, "Billing"], [/^\/account/, "Account settings"], [/^\/admin/, "Admin"],
];
const PARENT_LABEL: Record<string, string> = { "/clients": "Clients", "/audits": "Research & audits", "/businesses": "Businesses", "/tasks": "Work queue",
  "/planner": "Campaign plans", "/approvals": "Approvals" };
const groupOf = (path: string) => NAV.find((g) => g.items.some((i) => i.to !== "/" && path.startsWith(i.to)))?.group;
/** Workspace admin pages vs the company's own configuration: tenants never see the latter. */
function visible(i: Item, can: (p: string) => boolean, me: Me | null) {
  return (!i.perm || can(i.perm)) && (!i.platform || !!me?.workspace.is_platform) && (!i.admin || !!me?.is_platform_admin);
}

function Trail() {
  const { pathname } = useLocation();
  if (pathname === "/") return <span className="text-[13px] font-semibold text-fg">Home</span>;
  const hit = TRAIL.find(([re]) => re.test(pathname));
  if (!hit) return null;
  const [, label, parent] = hit;
  const group0 = groupOf(parent ?? pathname);
  const platformPath = /^\/(admin|settings|integrations(?!\/google))/.test(pathname);  // /integrations/google is a workspace's own page
  const group = platformPath ? "Platform" : group0 && group0 !== (parent ? PARENT_LABEL[parent] : label) ? group0 : undefined;
  return (
    <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5 text-[13px]">
      {group && <span className="hidden text-muted sm:inline">{group}</span>}
      {group && <span aria-hidden className="hidden text-rule sm:inline">/</span>}
      {parent && <><Link to={parent} className="truncate text-muted hover:text-fg">{PARENT_LABEL[parent]}</Link><span aria-hidden className="shrink-0 text-rule">/</span></>}
      <span className="truncate font-semibold text-fg" aria-current="page">{label}</span>
    </nav>
  );
}

/** Write protection, stated once and quietly. It turns amber only when writes are actually possible. */
export function SafetyBanner() {
  const { me } = useAuth();
  const { data } = useQuery({ queryKey: ["integration-banner"], queryFn: () => api.get("/integrations/mode"), staleTime: 30_000, enabled: !!me?.workspace.is_platform });
  if (!data) return null;
  const writes = !!data.real_writes_possible;
  const missing = [!data.write_keys?.environment_enabled && "deployment permit", data.mode !== "execution" && "execution mode",
    !data.write_keys?.super_admin_authorized && "Super Admin key"].filter(Boolean) as string[];
  return (
    <NavLink to="/integrations#writes" role="status" title={writes ? data.label : `Workspace keys missing: ${missing.join(", ") || "none"}. Each account also needs a tested connection and the write allowlist.`}
      className={cx("inline-flex h-7 items-center gap-2 rounded-stamp px-2.5 font-mono text-[11.5px] font-medium ring-1 ring-inset transition-colors",
        writes ? "bg-hold-soft text-hold-text ring-hold hover:bg-hold-soft" : "bg-sheet text-muted ring-rule hover:text-fg hover:ring-subtle-2")}>
      <span aria-hidden className={cx("h-1.5 w-1.5 rounded-full", writes ? "bg-hold" : "bg-paused")} />
      <span className="hidden sm:inline">{writes ? "Writes possible with approval" : "Google Ads writes off · see what is missing"}</span>
      <span className="sm:hidden">{writes ? "Writes possible" : "Writes off"}</span>
    </NavLink>
  );
}

function SelectedAccountChip({ rail }: { rail?: boolean }) {
  const { data } = useQuery({ queryKey: ["gads-selection"], queryFn: () => api.get("/google-ads/selection"), staleTime: 15_000, retry: false });
  const s = data?.selected;
  if (rail) return (
    <NavLink to="/accounts" title={s ? `Google Ads account: ${s.name || s.customer_id}` : "Google Ads account: none selected"}
      className="relative mx-auto mb-2 flex h-9 w-9 items-center justify-center rounded-md text-ink-muted hover:bg-ink-3 hover:text-ink-fg">
      <Icon name="accounts" /><span className="sr-only">Switch Google Ads account</span>
      {s && <span aria-hidden className="absolute right-1.5 top-1.5 h-1.5 w-1.5 rounded-full bg-signed" />}
    </NavLink>);
  return (
    <NavLink to="/accounts" title="Switch Google Ads account"
      className="group mx-3 mb-3 block rounded-ctrl border border-ink-line bg-ink-2 px-3 py-2 text-xs transition-colors hover:border-ink-muted">
      <div className="flex items-center justify-between text-2xs text-ink-muted"><span>Google Ads account</span><span className="opacity-0 transition-opacity group-hover:opacity-100">Switch</span></div>
      <div className="mt-0.5 flex items-center gap-1.5 truncate font-medium text-ink-fg">
        <span aria-hidden className={cx("h-1.5 w-1.5 shrink-0 rounded-full", s ? "bg-signed" : "bg-ink-muted")} />
        <span className="truncate">{s ? (s.name || s.customer_id) : "None selected"}</span>
      </div>
      {s && <div className="pl-3 font-mono text-2xs text-ink-muted">{s.customer_id_display ?? s.customer_id}</div>}
    </NavLink>
  );
}

/** Items waiting for the signed-in person. Shares its cache key with the Approvals page default filter. */
function usePendingApprovals() {
  const q = useQuery({ queryKey: ["approvals", "PENDING_APPROVAL"], queryFn: () => api.get("/approvals?status=PENDING_APPROVAL"), staleTime: 30_000, refetchInterval: 60_000, retry: false });
  return Array.isArray(q.data) ? q.data.length : 0;
}

const itemClass = (isActive: boolean, rail?: boolean) => cx("group relative flex items-center rounded-ctrl text-[13px] transition-colors",
  rail ? "h-9 justify-center" : "h-9 gap-2.5 px-2.5", isActive ? "bg-ink-3 font-medium text-ink-fg" : "text-ink-muted hover:bg-ink-2 hover:text-ink-fg");

function SimpleNav({ onNavigate, rail }: { onNavigate?: () => void; rail?: boolean }) {
  const { me } = useAuth();
  const { pathname } = useLocation();
  const pending = usePendingApprovals();
  return (
    <ul className="space-y-px">
      {SIMPLE.filter((i) => !i.admin || !!me?.is_platform_admin).map((n) => {
        const isActive = onPath(pathname, n.match);
        const count = n.badge ? pending : 0;
        return (
          <li key={n.to}>
            <Link to={n.to} onClick={onNavigate} title={rail ? n.label : undefined} aria-current={isActive ? "page" : undefined} className={itemClass(isActive, rail)}>
              <Icon name={n.icon} className={cx("h-4 w-4 shrink-0", isActive ? "text-sign" : "text-ink-muted group-hover:text-ink-fg")} />
              <span className={rail ? "sr-only" : "flex-1 truncate"}>{n.label}</span>
              {count > 0 && (rail
                ? <><span aria-hidden className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full bg-sign" /><span className="sr-only">{count} waiting</span></>
                : <span data-testid="approvals-badge" aria-label={`${count} waiting for you`} className="ml-auto rounded-stamp bg-sign px-1.5 font-mono text-[11px] font-medium leading-5 text-ink">{count > 99 ? "99+" : count}</span>)}
            </Link>
          </li>);
      })}
    </ul>
  );
}

function AdvancedSwitch({ on, onChange, rail }: { on: boolean; onChange: (v: boolean) => void; rail?: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label="Show advanced menu" onClick={() => onChange(!on)} title={rail ? "Show advanced menu" : undefined}
      className={cx("flex w-full items-center rounded-ctrl text-xs text-ink-muted transition-colors hover:bg-ink-2 hover:text-ink-fg", rail ? "h-9 justify-center" : "h-9 justify-between gap-2 px-2.5")}>
      {rail ? <Icon name="layers" className={cx("h-4 w-4", on && "text-sign")} /> : (<>
        <span>Show advanced menu</span>
        <span aria-hidden className={cx("relative h-4 w-7 shrink-0 rounded-full transition-colors", on ? "bg-sign" : "bg-ink-3")}>
          <span className={cx("absolute top-0.5 h-3 w-3 rounded-full bg-ink-fg transition-all", on ? "left-3.5 !bg-ink" : "left-0.5")} /></span></>)}
    </button>
  );
}

function Nav({ onNavigate, rail, advanced, onAdvanced }: { onNavigate?: () => void; rail?: boolean; advanced: boolean; onAdvanced: (v: boolean) => void }) {
  const { can, me } = useAuth();
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <nav aria-label="Main" className={cx("pane-scroll flex-1 overflow-y-auto py-3", rail ? "px-2" : "px-3")}>
        {!advanced ? <SimpleNav onNavigate={onNavigate} rail={rail} /> : NAV.map((g, gi) => {
          const items = g.items.filter((i) => visible(i, can, me));
          if (!items.length) return null;
          return (
            <div key={g.group} className={gi ? (rail ? "mt-3 border-t border-ink-line pt-3" : "mt-5") : ""}>
              {!rail && <div className="eyebrow px-2.5 pb-1.5 !text-ink-muted">{g.group}</div>}
              <ul className="space-y-px">
                {items.map((n) => (
                  <li key={n.to}>
                    <NavLink to={n.to} end={n.to === "/"} onClick={onNavigate} title={rail ? n.label : undefined}
                      className={({ isActive }) => itemClass(isActive, rail)}>
                      {({ isActive }) => (<>
                        <Icon name={n.icon} className={cx("h-4 w-4 shrink-0", isActive ? "text-sign" : "text-ink-muted group-hover:text-ink-fg")} />
                        <span className={rail ? "sr-only" : "truncate"}>{n.label}</span>
                      </>)}
                    </NavLink>
                  </li>))}
              </ul>
            </div>);
        })}
      </nav>
      <div className={cx("shrink-0 pb-2", rail ? "px-2" : "px-3")}><AdvancedSwitch on={advanced} onChange={onAdvanced} rail={rail} /></div>
    </div>
  );
}

function Brand({ rail, onToggle }: { rail?: boolean; onToggle?: () => void }) {
  return (
    <div className={cx("flex h-[52px] shrink-0 items-center border-b border-ink-line", rail ? "justify-center px-2" : "gap-2.5 px-4")}>
      {rail ? <Mark tone="onInk" className="h-7 w-7" title="Countersign" /> : <Link to="/" aria-label="Countersign home" className="min-w-0 flex-1 text-ink-fg"><Lockup tone="onInk" size="sm" /></Link>}
      {onToggle && !rail && (
        <button type="button" onClick={onToggle} className="rounded p-1 text-ink-muted hover:bg-ink-3 hover:text-ink-fg" aria-label="Collapse sidebar" title="Collapse sidebar">
          <Icon name="collapse" className="h-4 w-4" />
        </button>)}
    </div>
  );
}

function UserBox({ rail }: { rail?: boolean }) {
  const { user, me, logout } = useAuth();
  if (!user) return null;
  const initials = (user.name || user.email).slice(0, 2).toUpperCase();
  if (rail) return (
    <div className="flex flex-col items-center gap-1 border-t border-ink-line py-3">
      <div aria-hidden title={`${user.name || user.email} · ${ROLE_LABEL[user.role]}`} className="flex h-7 w-7 items-center justify-center rounded-full bg-ink-3 font-mono text-2xs font-medium text-ink-fg">{initials}</div>
      <button onClick={logout} className="rounded px-1 py-0.5 text-2xs text-ink-muted hover:text-ink-fg">Sign out</button>
    </div>);
  return (
    <div className="flex items-center gap-2.5 border-t border-ink-line px-4 py-3">
      <div aria-hidden className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-ink-3 font-mono text-2xs font-medium text-ink-fg">{initials}</div>
      <Link to="/account" title="Account settings" className="min-w-0 flex-1 rounded hover:opacity-90">
        <div className="truncate text-xs font-medium text-ink-fg">{user.name || user.email}</div>
        <div className="truncate text-2xs text-ink-muted">{ROLE_LABEL[user.role]}{me?.plan ? ` · ${me.plan.name}` : ""}</div>
      </Link>
      <button onClick={logout} className="rounded px-1.5 py-1 text-2xs text-ink-muted hover:bg-ink-3 hover:text-ink-fg">Sign out</button>
    </div>
  );
}

const RAIL_KEY = "gaa.sidebar.rail";
function readRail() { try { return window.localStorage.getItem(RAIL_KEY) === "1"; } catch { return false; } }

const advancedKey = (userId?: string) => `gaa.nav.advanced.${userId ?? "anon"}`;
function readAdvanced(userId?: string) { try { return window.localStorage.getItem(advancedKey(userId)) === "1"; } catch { return false; } }

export default function Layout() {
  const { user } = useAuth();
  const [advanced, setAdvancedState] = useState(() => readAdvanced(user?.id));
  useEffect(() => setAdvancedState(readAdvanced(user?.id)), [user?.id]);
  const setAdvanced = (v: boolean) => { setAdvancedState(v); try { window.localStorage.setItem(advancedKey(user?.id), v ? "1" : "0"); } catch { /* storage unavailable: keep in memory */ } };
  const [open, setOpen] = useState(false);
  const [rail, setRail] = useState(readRail);
  const loc = useLocation();
  useEffect(() => setOpen(false), [loc.pathname]);
  useEffect(() => { try { window.localStorage.setItem(RAIL_KEY, rail ? "1" : "0"); } catch { /* storage unavailable: keep in memory */ } }, [rail]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const wide = loc.pathname === "/";  // the agent workspace uses the full width
  return (
    <div className="flex min-h-screen bg-paper">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-sheet focus:px-3 focus:py-2 focus:text-sm">Skip to content</a>
      <aside className={cx("sticky top-0 hidden h-screen shrink-0 flex-col bg-ink text-ink-fg transition-[width] duration-200 lg:flex", rail ? "w-[60px]" : "w-[236px]")}>
        <Brand rail={rail} onToggle={() => setRail(true)} />
        <Nav rail={rail} advanced={advanced} onAdvanced={setAdvanced} />
        {rail && (
          <button type="button" onClick={() => setRail(false)} className="mx-auto mb-2 flex h-8 w-8 items-center justify-center rounded-md text-ink-muted hover:bg-ink-3 hover:text-ink-fg" aria-label="Expand sidebar" title="Expand sidebar">
            <Icon name="expand" />
          </button>)}
        <SelectedAccountChip rail={rail} /><UserBox rail={rail} />
      </aside>
      {open && (
        <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true" aria-label="Navigation">
          <div className="absolute inset-0 bg-ink/50" onClick={() => setOpen(false)} />
          <aside className="absolute inset-y-0 left-0 flex w-[272px] animate-fade-in flex-col bg-ink text-ink-fg shadow-pop">
            <Brand /><Nav onNavigate={() => setOpen(false)} advanced={advanced} onAdvanced={setAdvanced} /><SelectedAccountChip /><UserBox />
          </aside>
        </div>)}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 shrink-0 items-center gap-3 border-b border-rule bg-sheet px-4 sm:px-6">
          <button className="-ml-1.5 rounded-md p-1.5 text-muted hover:bg-subtle lg:hidden" aria-label="Open navigation" aria-expanded={open} onClick={() => setOpen(true)}><Icon name="menu" /></button>
          <div className="min-w-0 flex-1"><Trail /></div>
          <div className="shrink-0"><SafetyBanner /></div>
        </header>
        <main id="main" className={cx("w-full flex-1", wide ? "" : "mx-auto max-w-content px-4 pb-16 pt-7 sm:px-6")}><ErrorBoundary label="This page" resetKey={loc.pathname}><Outlet /></ErrorBoundary></main>
      </div>
    </div>
  );
}
