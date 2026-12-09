import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../../api/client";
import { cents, Interval, IntervalToggle, PlanCards } from "../../components/saas/PlanCards";
import { Badge, Button, Card, ConfirmDialog, ErrorBox, Field, Input, KV, Notice, PageHeader, Skeleton, Table, dt } from "../../components/ui";
import { authClient } from "../../lib/authClient";
import { ROLE_LABEL, useAuth } from "../../lib/auth";
import { usePublicPlans } from "../public/PublicPages";

/** Runs an action, then refreshes billing + account data. */
function useBillingAction() {
  const qc = useQueryClient();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState<unknown>(null);
  const run = async (key: string, fn: () => Promise<any>) => {
    setBusy(key);
    setError(null);
    try {
      const out = await fn();
      const url = out?.checkout_url ?? out?.url;
      if (url) { window.location.assign(url); return; }
      await Promise.all([qc.invalidateQueries({ queryKey: ["billing"] }), qc.invalidateQueries({ queryKey: ["me"] }), qc.invalidateQueries({ queryKey: ["usage"] })]);
    } catch (e) { setError(e); } finally { setBusy(""); }
  };
  return { busy, error, run };
}

const STATUS_TONE: Record<string, string> = { active: "signed", trialing: "run", free: "paused", past_due: "hold", scheduled_cancel: "hold",
  unpaid: "brake", canceled: "brake", expired: "brake", paused: "hold" };

export function Billing() {
  const [params, setParams] = useSearchParams();
  const b = useQuery({ queryKey: ["billing"], queryFn: () => api.get("/billing") });
  const history = useQuery({ queryKey: ["billing", "history"], queryFn: () => api.get("/billing/history") });
  const plans = usePublicPlans();
  const [interval, setInterval] = useState<Interval>("month");
  const [confirmCancel, setConfirmCancel] = useState(false);
  const act = useBillingAction();

  // Back from Creem's checkout: ask the server to read the result from Creem (the redirect itself proves nothing).
  useEffect(() => {
    if (params.get("checkout") !== "return") return;
    act.run("refresh", () => api.post("/billing/refresh"));
    params.delete("checkout");
    setParams(params, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (b.isLoading) return <Skeleton lines={8} />;
  if (b.error) return <ErrorBox error={b.error} />;
  const d = b.data;
  if (d.platform) return <><PageHeader title="Billing" /><Notice tone="run">The platform workspace is not billed.</Notice></>;
  const sub = d.subscription;
  const paid = sub?.provider === "creem" && !["canceled", "expired"].includes(sub?.status);
  return (
    <div className="space-y-6">
      <PageHeader title="Billing" subtitle="Your plan, payments and invoices. Payments are processed by Creem; plans change only after Creem confirms the payment." />
      {!d.payments.configured && <Notice tone="hold">Online payments are not configured yet, so plans cannot be purchased. Contact support.</Notice>}
      {d.payments.mode === "test" && <Notice tone="hold">Payments are in <b>test mode</b> (Creem sandbox): no real charges are made.</Notice>}
      {d.checkout_pending && <Notice tone="run">We are waiting for Creem to confirm your payment. This page updates when it does. <button className="font-medium underline underline-offset-2" onClick={() => act.run("refresh", () => api.post("/billing/refresh"))}>Check now</button></Notice>}
      {act.error ? <ErrorBox error={act.error} /> : null}
      <Card title="Current plan" actions={d.can_manage && d.has_customer ? <Button disabled={!!act.busy} onClick={() => act.run("portal", () => api.post("/billing/portal"))}>Invoices & payment method</Button> : undefined}>
        <KV items={[
          ["Plan", <span key="p" className="font-display text-[17px] font-bold tracking-[-0.02em]">{d.plan?.name ?? "None"}</span>],
          ["Status", <Badge key="s" tone={STATUS_TONE[d.status] ?? "slate"}>{d.status.replace("_", " ")}</Badge>],
          ["Billing", sub?.interval && sub.interval !== "none" ? (sub.interval === "month" ? "Monthly" : "Yearly") : "—"],
          ["Current period ends", dt(sub?.current_period_end)],
          ...(sub?.cancel_at_period_end ? [["Cancellation", `Ends on ${dt(sub.current_period_end)}; then the free plan applies`] as [string, string]] : []),
        ]} />
        {d.status === "past_due" && <div className="mt-3"><Notice tone="hold">Your last payment failed. Creem will retry; update your payment method to keep your plan.</Notice></div>}
        {d.can_manage && paid && (
          <div className="mt-4 flex gap-2">
            {sub.cancel_at_period_end
              ? <Button variant="primary" disabled={!!act.busy} onClick={() => act.run("resume", () => api.post("/billing/resume"))}>Keep my subscription</Button>
              : <Button variant="ghost" disabled={!!act.busy} onClick={() => setConfirmCancel(true)}>Cancel subscription</Button>}
          </div>)}
      </Card>
      <Card title="Plans" actions={<IntervalToggle value={interval} onChange={setInterval} />}>
        {plans.data ? <PlanCards plans={plans.data.plans} interval={interval} currentPlanId={d.plan?.id} sales={plans.data.sales_contact ?? null} action={(p) => {
          if (p.id === d.plan?.id && (p.is_free || sub?.interval === interval)) return <div className="text-center text-xs text-muted">Your current plan</div>;
          if (p.is_free) return paid ? <div className="text-center text-xs text-muted">Cancel to return to Free</div> : null;
          if (!d.can_manage) return <div className="text-center text-xs text-muted">Ask a workspace admin</div>;
          if (!p.purchasable[interval] || !d.payments.configured) return <div className="text-center text-xs text-muted">Not available yet</div>;
          return <Button variant="primary" disabled={!!act.busy} onClick={() => act.run(p.id, () => api.post(paid ? "/billing/change-plan" : "/billing/checkout", { plan_id: p.id, interval }))}>
            {act.busy === p.id ? "Opening…" : paid ? "Switch to this plan" : "Subscribe"}</Button>;
        }} /> : <Skeleton lines={4} />}
        {paid && <p className="meta mt-3">Switching plans is prorated by Creem and charged immediately.</p>}
      </Card>
      {d.credit_packs.length > 0 && (
        <Card title="Extra usage" description="One-off packs added to this period's allowance.">
          <div className="flex flex-wrap gap-3">{d.credit_packs.map((p: any) => (
            <div key={p.id} className="rounded-panel border border-rule bg-sheet p-3 text-[13px]">
              <div className="font-display font-bold tracking-[-0.02em]">{p.name}</div><div className="num text-muted">+{p.amount.toLocaleString()} {p.metric.replace("_", " ")} · {cents(p.price_cents, p.currency)}</div>
              {d.can_manage && <div className="mt-2"><Button size="sm" disabled={!p.purchasable || !!act.busy || !d.payments.configured}
                onClick={() => act.run(p.id, () => api.post("/billing/credits/checkout", { pack_id: p.id }))}>Buy</Button></div>}
            </div>))}</div>
        </Card>)}
      <Card title="Payment history" flush>
        <Table columns={[{ key: "paid_at", label: "Date", render: (r: any) => dt(r.paid_at) }, { key: "description", label: "Description" },
          { key: "amount", label: "Amount", render: (r: any) => cents(r.amount_cents, r.currency) },
          { key: "status", label: "Status", render: (r: any) => <Badge tone={r.status === "paid" ? "signed" : "hold"}>{r.status.replace("_", " ")}</Badge> }]}
          rows={history.data?.payments ?? []} empty="No payments yet." />
      </Card>
      <ConfirmDialog open={confirmCancel} title="Cancel the subscription?" tone="danger" confirmLabel="Cancel at period end"
        body={`Your plan stays active until ${dt(sub?.current_period_end)}. After that the workspace returns to the free plan; nothing is deleted.`}
        onCancel={() => setConfirmCancel(false)} onConfirm={() => { setConfirmCancel(false); act.run("cancel", () => api.post("/billing/cancel")); }} />
    </div>
  );
}

// ------------------------------------------------------------------------------------------------ account settings
export function AccountSettings() {
  const { me, refresh, can } = useAuth();
  const [name, setName] = useState(me?.user.name ?? "");
  const [ws, setWs] = useState(me?.workspace.name ?? "");
  const [pw, setPw] = useState({ current: "", next: "" });
  const [msg, setMsg] = useState("");
  const [error, setError] = useState<unknown>(null);
  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setError(null);
    setMsg("");
    try { await fn(); setMsg(ok); refresh(); } catch (e) { setError(e); }
  };
  if (!me) return <Skeleton lines={6} />;
  return (
    <div className="max-w-2xl space-y-6">
      <PageHeader title="Account settings" />
      {msg && <Notice tone="signed">{msg}</Notice>}
      {error ? <ErrorBox error={error} /> : null}
      <Card title="Profile">
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); run(() => api.patch("/account/profile", { name }), "Profile saved."); }}>
          <KV items={[["Email", me.user.email], ["Role", ROLE_LABEL[me.user.role] ?? me.user.role], ["Email confirmed", me.user.email_verified ? "Yes" : "No"]]} />
          <Field label="Name"><Input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} /></Field>
          <Button type="submit" variant="primary">Save</Button>
        </form>
      </Card>
      {!me.workspace.is_platform && can("billing.manage") && (
        <Card title="Workspace">
          <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); run(() => api.patch("/account/workspace", { name: ws }), "Workspace renamed."); }}>
            <Field label="Workspace name"><Input value={ws} maxLength={200} onChange={(e) => setWs(e.target.value)} /></Field>
            <Button type="submit">Rename</Button>
          </form>
        </Card>)}
      <Card title="Password" description="Changing it signs out your other sessions. If you signed up with Google, set a password with 'Forgot password' on the sign-in page.">
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); run(async () => { await authClient.changePassword(pw.current, pw.next); setPw({ current: "", next: "" }); }, "Password changed; other sessions were signed out."); }}>
          <Field label="Current password"><Input type="password" autoComplete="current-password" required value={pw.current} onChange={(e) => setPw({ ...pw, current: e.target.value })} /></Field>
          <Field label="New password" hint="At least 8 characters."><Input type="password" autoComplete="new-password" required minLength={8} maxLength={128} value={pw.next} onChange={(e) => setPw({ ...pw, next: e.target.value })} /></Field>
          <Button type="submit">Change password</Button>
        </form>
      </Card>
      <Card title="Sessions">
        <Button onClick={() => run(() => authClient.revokeOtherSessions(), "Signed out of every other device.")}>Sign out of other devices</Button>
      </Card>
      <p className="text-2xs text-muted">
        <Link className="underline underline-offset-2 hover:decoration-2" to="/terms">Terms of Service</Link> · <Link className="underline underline-offset-2 hover:decoration-2" to="/privacy">Privacy Policy</Link>
      </p>
    </div>
  );
}
