import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import { cents } from "../../components/saas/PlanCards";
import { Card, ErrorBox, KV, MetricStrip, Notice, PageHeader, Skeleton, Tabs } from "../../components/ui";
import { AdminAI } from "./AdminAI";
import { AdminAuditLog, AdminBilling, AdminReports } from "./AdminBilling";
import { AdminPlans } from "./AdminPlans";
import { AdminUsers, AdminWorkspaces } from "./AdminWorkspaces";
import { AdminStatus } from "./adminUi";

/** Platform numbers from /admin/overview only: nothing is derived beyond what the endpoint already returns. */
function PlatformMetrics() {
  const q = useQuery({ queryKey: ["admin", "overview"], queryFn: () => api.get("/admin/overview") });
  if (q.isLoading) return <Skeleton lines={2} />;
  if (q.error) return <ErrorBox error={q.error} />;
  const o = q.data;
  const by = (s: string) => o.subscriptions_by_status?.[s] ?? 0;
  return (
    <MetricStrip items={[
      { label: "Workspaces", value: o.workspaces, sub: "all tenants" },
      { label: "Users", value: o.users, sub: `${o.new_users_7d} new in 7 days` },
      { label: "Trialing", value: by("trialing"), sub: "subscriptions" },
      { label: "Past due", value: by("past_due"), sub: "payment failed" },
      { label: "Revenue this month", value: o.revenue_this_month.map((r: any) => cents(r.amount_cents, r.currency)).join(" · ") || cents(0) },
      { label: "AI cost this month (est.)", value: `$${o.ai_cost_this_month_usd.toFixed(2)}` },
    ]} />
  );
}

function Overview() {
  const q = useQuery({ queryKey: ["admin", "overview"], queryFn: () => api.get("/admin/overview") });
  const cfg = useQuery({ queryKey: ["admin", "config"], queryFn: () => api.get("/admin/config") });
  if (q.isLoading) return <Skeleton lines={6} />;
  if (q.error) return <ErrorBox error={q.error} />;
  const o = q.data;
  const pay = o.payments;
  return (
    <div className="space-y-6">
      {o.failed_billing_events > 0 && <Notice tone="brake">{o.failed_billing_events} billing webhook event(s) failed. See Billing → Webhook events.</Notice>}
      <Card title="Subscriptions by status">
        <div className="flex flex-wrap gap-x-5 gap-y-2">{Object.entries(o.subscriptions_by_status).map(([k, v]) => (
          <span key={k} className="inline-flex items-center gap-2"><AdminStatus value={k} /><span className="num text-[13px] text-fg">{String(v)}</span></span>))}</div>
      </Card>
      <Card title="Payments (Creem)">
        <KV items={[["Configured", pay.configured ? "Yes" : "No — set CREEM_API_KEY and CREEM_WEBHOOK_SECRET"], ["Mode", pay.mode],
          ["API", pay.api_base || "—"], ["Webhook URL (paste into Creem)", <code key="w" className="font-mono text-xs">{pay.webhook_url}</code>]]} />
      </Card>
      {cfg.data && (
        <Card title="Deployment">
          <KV items={[["Environment", cfg.data.app_env], ["App URL", cfg.data.app_url], ["Google sign-in", cfg.data.google_sign_in ? "Configured" : "Not configured"]]} />
        </Card>)}
    </div>
  );
}

export default function Admin() {
  return (
    <div className="space-y-6">
      <PageHeader title="Platform admin" subtitle="Every workspace, user, plan, payment and AI model. Keys and secrets are write-only and never shown." />
      <PlatformMetrics />
      <Tabs tabs={[
        { key: "overview", label: "Overview", content: <Overview /> },
        { key: "workspaces", label: "Workspaces", content: <AdminWorkspaces /> },
        { key: "users", label: "Users", content: <AdminUsers /> },
        { key: "plans", label: "Plans & pricing", content: <AdminPlans /> },
        { key: "ai", label: "AI models", content: <AdminAI /> },
        { key: "billing", label: "Billing", content: <AdminBilling /> },
        { key: "reports", label: "Usage & revenue", content: <AdminReports /> },
        { key: "audit", label: "Audit log", content: <AdminAuditLog /> },
      ]} />
    </div>
  );
}
