import { ReactNode, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useLocation } from "react-router-dom";
import { api } from "../../api/client";
import { BRAND, Lockup } from "../../components/brand/Brand";
import { Interval, IntervalToggle, PlanCards, PlansResponse } from "../../components/saas/PlanCards";
import { buttonCls, ErrorBox, Skeleton } from "../../components/ui";
import { useAuth } from "../../lib/auth";
import { FinalCta, Gates, Hero, PricingTeaser, Safety } from "./LandingSections";

const NAV: [string, string][] = [["Product", "/welcome#gates"], ["Safety", "/welcome#safety"], ["Pricing", "/pricing"]];
const navLink = "rounded-ctrl px-3 py-2 text-sm text-ink-muted hover:bg-ink-2 hover:text-ink-fg";

/** Shared public chrome: ink header with the lockup, paper body, ink footer. */
export function PublicFrame({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const { hash } = useLocation();
  useEffect(() => { if (hash) document.getElementById(hash.slice(1))?.scrollIntoView(); }, [hash]);
  return (
    <div className="min-h-screen bg-paper text-fg">
      <header className="on-ink sticky top-0 z-20 border-b border-ink-line">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between gap-6 px-4 sm:px-6">
          <Link to="/welcome" aria-label={`${BRAND.name} home`}><Lockup tone="onInk" /></Link>
          <nav aria-label="Primary" className="hidden flex-1 gap-1 md:flex">{NAV.map(([l, to]) => <Link key={l} to={to} className={navLink}>{l}</Link>)}</nav>
          {user ? <Link to="/" className={buttonCls("secondary", "sm")}>Open the app</Link> : (
            <div className="flex items-center gap-2">
              <Link to="/login" className={navLink}>Sign in</Link>
              <Link to="/signup" className={buttonCls("secondary", "sm")}>Create account</Link>
            </div>)}
        </div>
      </header>
      <main id="content">{children}</main>
      <footer className="on-ink border-t border-ink-line py-10 text-[13px]">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-4 sm:px-6">
          <span className="text-ink-muted">© 2026 {BRAND.name} · {BRAND.tagline}</span>
          <span className="flex flex-wrap gap-x-5 gap-y-2">
            {NAV.map(([l, to]) => <Link key={l} to={to} className="text-ink-muted hover:text-ink-fg">{l}</Link>)}
            <Link to="/privacy" className="text-ink-muted hover:text-ink-fg">Privacy</Link>
            <Link to="/terms" className="text-ink-muted hover:text-ink-fg">Terms</Link>
            {!user && <Link to="/login" className="text-ink-muted hover:text-ink-fg">Sign in</Link>}
          </span>
        </div>
      </footer>
    </div>
  );
}

export const usePublicPlans = () => useQuery<PlansResponse>({ queryKey: ["public-plans"], queryFn: () => api.get("/public/plans"), staleTime: 60_000 });

export function Landing() {
  const { user } = useAuth();
  const q = usePublicPlans();
  return (
    <PublicFrame>
      <Hero signedIn={!!user} />
      <Gates />
      <Safety />
      <PricingTeaser plans={q.data?.plans} />
      <FinalCta signedIn={!!user} />
    </PublicFrame>
  );
}

export function Pricing() {
  const [interval, setInterval] = useState<Interval>("month");
  const q = usePublicPlans();
  return (
    <PublicFrame>
      <section className="mx-auto max-w-6xl px-4 py-14 sm:px-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="eyebrow mb-3">Pricing</p>
            <h1 className="font-display text-h1 font-bold tracking-tight">Every plan, the full safety workflow.</h1>
            <p className="mt-2 max-w-xl text-[13px] text-muted">Every plan includes approvals, paused-first publishing and read-back. Prices are billed by Creem.</p>
          </div>
          <IntervalToggle value={interval} onChange={setInterval} />
        </div>
        <div className="mt-8">
          {q.isLoading && <Skeleton lines={6} />}
          {q.error ? <ErrorBox error={q.error} /> : null}
          {q.data && <PlanCards plans={q.data.plans} interval={interval} sales={q.data.sales_contact ?? null} action={(p) => (
            <Link to={`/signup?plan=${p.code}`} className={buttonCls(p.is_free ? "secondary" : "primary")}>
              {p.is_free ? "Start free" : `Choose ${p.name}`}
            </Link>)} />}
          {q.data && <p className="mt-4 text-[13px] text-muted">Every account starts on Free. Paid plans are activated from Billing after you sign up.</p>}
        </div>
      </section>
    </PublicFrame>
  );
}
