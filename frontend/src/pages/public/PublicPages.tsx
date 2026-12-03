import { ReactNode, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { Mark } from "../../components/saas/AuthShell";
import { Interval, IntervalToggle, Plan, PlanCards } from "../../components/saas/PlanCards";
import { ErrorBox, Skeleton } from "../../components/ui";
import { useAuth } from "../../lib/auth";

function PublicFrame({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  return (
    <div className="min-h-screen bg-canvas">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex h-14 max-w-6xl items-center gap-6 px-4 sm:px-6">
          <Link to="/welcome" className="flex items-center gap-2"><Mark className="h-6 w-6" /><span className="text-sm font-semibold text-slate-900">Ads Agent</span></Link>
          <nav className="flex flex-1 items-center gap-5 text-[13px] text-slate-600">
            <Link to="/pricing" className="hover:text-slate-900">Pricing</Link>
          </nav>
          {user ? <Link to="/" className="rounded-md bg-brand-600 px-3 py-1.5 text-[13px] font-medium text-white hover:bg-brand-700">Open the app</Link> : (
            <div className="flex items-center gap-3 text-[13px]">
              <Link to="/login" className="text-slate-700 hover:text-slate-900">Sign in</Link>
              <Link to="/signup" className="rounded-md bg-brand-600 px-3 py-1.5 font-medium text-white hover:bg-brand-700">Start free</Link>
            </div>)}
        </div>
      </header>
      <main>{children}</main>
      <footer className="border-t border-slate-200 py-8 text-center text-2xs text-slate-500">Ads Agent · Google Ads campaigns researched, planned and run with a human approval on every change.</footer>
    </div>
  );
}

const STEPS: [string, string][] = [
  ["Research", "Website, competitors, keywords and conversion tracking are audited first, with every figure's source shown."],
  ["Plan", "An AI drafts the campaign; an independent AI reviewer challenges it; you compare versions and approve."],
  ["Publish safely", "Campaigns are created paused, read back and verified. Nothing changes in Google Ads without approval."],
  ["Monitor & improve", "Daily monitoring, an emergency brake, weekly reports and optimization proposals you decide on."],
];

export function Landing() {
  return (
    <PublicFrame>
      <section className="mx-auto max-w-6xl px-4 pb-16 pt-20 sm:px-6">
        <p className="text-xs font-medium uppercase tracking-wide text-brand-700">Google Ads AI agent</p>
        <h1 className="mt-3 max-w-3xl text-4xl font-semibold leading-tight text-slate-900">Search campaigns built from evidence, approved by you, published paused.</h1>
        <p className="mt-4 max-w-2xl text-base text-slate-600">Connect Google Ads, Analytics and Search Console when you are ready. The agent researches your market, drafts the campaign,
          has it reviewed by a second AI and waits for your approval before anything reaches your account.</p>
        <div className="mt-8 flex flex-wrap gap-3">
          <Link to="/signup" className="rounded-md bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-700">Start free</Link>
          <Link to="/pricing" className="rounded-md px-4 py-2 text-sm font-medium text-slate-700 ring-1 ring-inset ring-slate-300 hover:bg-white">See pricing</Link>
        </div>
      </section>
      <section className="border-t border-slate-200 bg-white">
        <div className="mx-auto grid max-w-6xl gap-6 px-4 py-14 sm:grid-cols-2 sm:px-6 lg:grid-cols-4">
          {STEPS.map(([t, d], i) => (
            <div key={t}>
              <div className="text-2xs font-medium text-brand-700">Step {i + 1}</div>
              <h2 className="mt-1 text-sm font-semibold text-slate-900">{t}</h2>
              <p className="mt-1 text-[13px] text-slate-600">{d}</p>
            </div>))}
        </div>
      </section>
    </PublicFrame>
  );
}

export const usePublicPlans = () => useQuery<{ plans: Plan[] }>({ queryKey: ["public-plans"], queryFn: () => api.get("/public/plans"), staleTime: 60_000 });

export function Pricing() {
  const [interval, setInterval] = useState<Interval>("month");
  const q = usePublicPlans();
  return (
    <PublicFrame>
      <section className="mx-auto max-w-6xl px-4 py-14 sm:px-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold text-slate-900">Pricing</h1>
            <p className="mt-1 text-[13px] text-slate-600">Every plan includes the full safety workflow: approvals, paused-first publishing and read-back. Prices are billed by Creem.</p>
          </div>
          <IntervalToggle value={interval} onChange={setInterval} />
        </div>
        <div className="mt-8">
          {q.isLoading && <Skeleton lines={6} />}
          {q.error ? <ErrorBox error={q.error} /> : null}
          {q.data && <PlanCards plans={q.data.plans} interval={interval} action={(p) => (
            <Link to={`/signup?plan=${p.code}`} className="block rounded-md bg-brand-600 px-3 py-2 text-center text-[13px] font-medium text-white hover:bg-brand-700">
              {p.is_free ? "Start free" : "Start free, upgrade inside"}
            </Link>)} />}
        </div>
      </section>
    </PublicFrame>
  );
}
