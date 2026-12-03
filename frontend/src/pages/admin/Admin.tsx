import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import { cents } from "../../components/saas/PlanCards";
import { Badge, Card, ErrorBox, KV, MetricStrip, Notice, PageHeader, Skeleton, Tabs } from "../../components/ui";
import { AdminAI } from "./AdminAI";
import { AdminAuditLog, AdminBilling, AdminReports } from "./AdminBilling";
import { AdminPlans } from "./AdminPlans";
import { AdminUsers, AdminWorkspaces } from "./AdminWorkspaces";

function Overview() {
  const q = useQuery({ queryKey: ["admin", "overview"], queryFn: () => api.get("/admin/overview") });
  const cfg = useQuery({ queryKey: ["admin", "config"], queryFn: () => api.get("/admin/config") });
  if (q.isLoading) return <Skeleton lines={6} />;
  if (q.error) return <ErrorBox error={q.error} />;
  const o = q.data;
  const pay = o.payments;
  return (
    <div className="space-y-6">
      <MetricStrip items={[
        { label: "Workspaces", value: o.workspaces }, { label: "Users", value: o.users, sub: `${o.new_users_7d} new in 7 days` },
        { label: "Revenue this month", value: o.revenue_this_month.map((r: any) => cents(r.amount_cents, r.currency)).join(" · ") || cents(0) },
        { label: "AI cost this month (est.)", value: `$${o.ai_cost_this_month_usd.toFixed(2)}` },
      ]} />
      {o.failed_billing_events > 0 && <Notice tone="red">{o.failed_billing_events} billing webhook event(s) failed. See Billing → Webhook events.</Notice>}
      <Card title="Subscriptions by status">
        <div className="flex flex-wrap gap-2">{Object.entries(o.subscriptions_by_status).map(([k, v]) => <Badge key={k}>{k}: {String(v)}</Badge>)}</div>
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
