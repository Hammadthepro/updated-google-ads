import { Link } from "react-router-dom";
import { useAuth } from "../lib/auth";
import { Icon } from "../components/icons";
import { PageHeader } from "../components/ui";

type Entry = { to: string; label: string; icon: string; text: string; perm?: string; platform?: boolean; admin?: boolean };
const WORKSPACE: Entry[] = [
  { to: "/integrations/google", label: "Google connections", icon: "globe", text: "Connect Google Ads, Analytics and Search Console." },
  { to: "/ai-model", label: "AI model & usage", icon: "layers", text: "Choose the AI model and see what it has used." },
  { to: "/billing", label: "Billing", icon: "key", text: "Your plan, usage limits and invoices." },
  { to: "/users", label: "Users & roles", icon: "users", text: "Invite people and decide what each can do.", perm: "users.manage" },
  { to: "/activity", label: "Activity log", icon: "activity", text: "Who asked for, approved and ran every change." },
  { to: "/account", label: "Account settings", icon: "settings", text: "Your name, email and password." },
];
const PLATFORM: Entry[] = [
  { to: "/admin", label: "Admin", icon: "shield", text: "Workspaces, plans and platform health.", admin: true },
  { to: "/integrations", label: "Integrations", icon: "integrations", text: "Provider keys and Google Ads API access.", platform: true },
  { to: "/settings", label: "Platform settings", icon: "settings", text: "Company-wide configuration.", perm: "settings.view", platform: true },
];

function Tile({ e }: { e: Entry }) {
  return (
    <li>
      <Link to={e.to} className="group flex h-full items-start gap-3 rounded-panel border border-rule bg-sheet p-4 transition-colors hover:border-fg hover:bg-subtle">
        <span aria-hidden className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-ctrl bg-subtle text-fg"><Icon name={e.icon} className="h-4 w-4" /></span>
        <span className="min-w-0"><span className="block text-sm font-semibold text-fg">{e.label}</span><span className="mt-0.5 block text-xs leading-5 text-muted">{e.text}</span></span>
      </Link>
    </li>
  );
}

/** One place for everything that is configuration rather than day-to-day work. */
export default function WorkspaceHub() {
  const { can, me } = useAuth();
  const ok = (e: Entry) => (!e.perm || can(e.perm)) && (!e.platform || !!me?.workspace.is_platform) && (!e.admin || !!me?.is_platform_admin);
  const platform = PLATFORM.filter(ok);
  return (
    <div className="space-y-8">
      <PageHeader title="Settings" subtitle="Connections, billing, people and the activity record." />
      <ul aria-label="Workspace settings" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{WORKSPACE.filter(ok).map((e) => <Tile key={e.to} e={e} />)}</ul>
      {platform.length > 0 && (
        <section><h2 className="mb-3 text-sm font-semibold text-fg">Platform</h2>
          <ul aria-label="Platform settings" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{platform.map((e) => <Tile key={e.to} e={e} />)}</ul></section>)}
    </div>
  );
}
