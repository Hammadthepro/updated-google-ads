import { NavLink } from "react-router-dom";
import { cx } from "./ui";

/** The simple menu has few entries; the pages that used to be separate entries live as tabs inside their section. */
export const SECTIONS = {
  clients: { label: "Clients", tabs: [{ to: "/clients", label: "Clients" }, { to: "/accounts", label: "Google Ads accounts" }, { to: "/audits", label: "Research & audits" }] },
  campaigns: { label: "Campaigns", tabs: [{ to: "/planner", label: "Campaign plans" }, { to: "/tasks", label: "Work queue" }] },
  results: { label: "Results", tabs: [{ to: "/monitor", label: "Monitoring" }, { to: "/weekly", label: "Reports" }, { to: "/experiments", label: "Experiments" }, { to: "/learning", label: "Playbook" }] },
} as const;
export type SectionKey = keyof typeof SECTIONS;

/** Route links styled as tabs; the current page's tab is marked with aria-current. */
export function SectionTabs({ section }: { section: SectionKey }) {
  const s = SECTIONS[section];
  return (
    <nav aria-label={`${s.label} sections`} className="pane-scroll mb-5 flex gap-1 overflow-x-auto border-b border-rule">
      {s.tabs.map((t) => (
        <NavLink key={t.to} to={t.to}
          className={({ isActive }) => cx("-mb-px whitespace-nowrap border-b-2 px-3 py-2.5 text-[13px] font-medium transition-colors",
            isActive ? "border-fg text-fg" : "border-transparent text-muted hover:rounded-t-ctrl hover:bg-subtle hover:text-fg")}>
          {t.label}
        </NavLink>))}
    </nav>
  );
}
