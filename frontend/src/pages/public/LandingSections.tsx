import { Link } from "react-router-dom";
import { buttonCls, Evidence, Stamp, StampKind } from "../../components/ui";
import { BRAND } from "../../components/brand/Brand";
import { cents, Plan } from "../../components/saas/PlanCards";

const wrap = "mx-auto w-full max-w-6xl px-4 sm:px-6";
const secHead = (eyebrow: string, title: string, lead?: string) => (
  <div className="mb-12 grid items-end gap-6 md:grid-cols-2 md:gap-12">
    <div><p className="eyebrow mb-4">{eyebrow}</p><h2 className="font-display text-h2 font-bold tracking-tight">{title}</h2></div>
    {lead && <p className="text-lead text-muted md:justify-self-end">{lead}</p>}
  </div>
);

/** Illustrative approval request — labelled as an example, not customer data. */
function ApprovalPreview() {
  return (
    <div>
      <p className="eyebrow mb-3 !text-ink-muted">Product preview · approval request</p>
      <article aria-label="Example approval request" className="overflow-hidden rounded-panel bg-sheet text-[13px] text-fg shadow-pop">
        <div className="flex items-start justify-between gap-3 border-b border-rule px-5 pb-3.5 pt-[18px]">
          <div>
            <h3 className="font-display text-[19px] font-bold leading-tight tracking-tight">Add 6 keywords to “Emergency plumbing”</h3>
            <p className="meta mt-1">APR-0412 · Sample client · Search campaign</p>
          </div>
          <Stamp kind="hold">Pending</Stamp>
        </div>
        <div className="grid gap-3.5 px-5 py-4">
          <div>
            <div className="mb-2 flex items-center justify-between"><span className="eyebrow">Exact payload</span><Stamp kind="draft">Add_keywords</Stamp></div>
            <div className="overflow-hidden rounded-ctrl border border-rule font-mono text-xs">
              {[["[emergency plumber near me]", "EXACT"], ["\"24 hour plumber\"", "PHRASE"], ["\"burst pipe repair\"", "PHRASE"]].map(([k, m]) => (
                <div key={k} className="grid grid-cols-[20px_minmax(0,1fr)_auto] items-center gap-2 border-t border-rule px-3 py-2 first:border-t-0">
                  <span className="font-medium text-signed">+</span><span>{k}</span><span className="text-[11px] text-muted">{m}</span>
                </div>))}
              <div className="grid grid-cols-[20px_minmax(0,1fr)_auto] gap-2 border-t border-rule px-3 py-2 text-[11px] text-muted"><span>…</span><span>3 more terms</span><span /></div>
            </div>
          </div>
          <div className="grid gap-1 rounded-ctrl bg-hold-soft px-3 py-2.5">
            <b className="text-[13px] font-semibold">Validation: overlap with an existing ad group</b>
            <Evidence>keyword_discovery · seed “plumber”</Evidence>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2"><Evidence>website audit · 14 pages read</Evidence><Stamp kind="paused">Publishes paused</Stamp></div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-rule bg-paper px-5 py-3.5">
          <span className="text-xs text-muted">Requested by a campaign manager</span>
          <button className={buttonCls("secondary", "sm")} disabled aria-disabled="true">Awaiting your signature</button>
        </div>
      </article>
    </div>
  );
}

export function Hero({ signedIn }: { signedIn: boolean }) {
  return (
    <section className="on-ink py-[clamp(64px,9vw,112px)]">
      <div className={`${wrap} grid items-center gap-[clamp(40px,6vw,80px)] lg:grid-cols-[1.08fr_1fr]`}>
        <div>
          <p className="eyebrow mb-5 !text-ink-muted">{BRAND.descriptor}</p>
          <h1 className="font-display text-[clamp(44px,5.6vw,80px)] font-bold leading-[1.02] tracking-[-0.035em]">
            Nothing goes live <span className="mark-sign">unsigned.</span></h1>
          <p className="mt-6 max-w-xl text-lead text-ink-muted">The agent researches your market, drafts the campaign and checks it against fixed rules. Then it waits for your
            signature before anything reaches your Google Ads account.</p>
          <div className="mt-8 flex flex-wrap gap-3">
            <Link to={signedIn ? "/" : "/signup"} className={buttonCls("sign", "lg")}>{signedIn ? "Open the app" : "Start free"}</Link>
            <a href="#gates" className={buttonCls("secondary", "lg")}>See how a change is signed</a>
          </div>
          <p className="meta mt-6 !text-ink-muted">Connect Google Ads, Analytics and Search Console when you're ready.</p>
        </div>
        <ApprovalPreview />
      </div>
    </section>
  );
}

const GATES: [string, string, string, string, StampKind, string][] = [
  ["01", "Research", "Research", "Website, competitors, keywords and conversion tracking are audited first, with every figure's source shown.", "run", "Running"],
  ["02", "Draft", "Draft & validate", "An AI drafts the campaign. Deterministic checks validate it against Google Ads limits, and you compare it with your own plan.", "draft", "Draft"],
  ["03", "Sign", "Countersign", "You approve the exact payload before anything is sent to Google Ads.", "hold", "Pending approval"],
  ["04", "Publish", "Publish paused", "Campaigns are created paused, read back from Google Ads and verified before anyone turns them on.", "paused", "Paused"],
];

export function Gates() {
  return (
    <section id="gates" className="scroll-mt-16 py-[clamp(64px,8vw,112px)]">
      <div className={wrap}>
        {secHead("How a change goes live", "Four gates. No shortcuts between them.",
          "Every campaign, edit and budget change goes through the same sequence. You can see which gate it's at and what it was based on.")}
        <ol className="m-0 grid list-none gap-y-8 border-t-2 border-fg p-0 sm:grid-cols-2 lg:grid-cols-4">
          {GATES.map(([n, small, title, body, kind, label]) => (
            <li key={n} className="pr-6 pt-6 lg:pl-6 lg:first:pl-0 lg:[&:not(:first-child)]:border-l lg:[&:not(:first-child)]:border-rule">
              <div className="font-display text-[56px] font-bold leading-none tracking-[-0.04em]">{n}<small className="eyebrow ml-1.5 align-top !text-[11px]">{small}</small></div>
              <h3 className="mt-5 font-display text-h3 font-bold tracking-tight">{title}</h3>
              <p className="mt-2 text-[15px] text-muted">{body}</p>
              <div className="mt-5"><Stamp kind={kind}>{label}</Stamp></div>
            </li>))}
        </ol>
      </div>
    </section>
  );
}

const RULES: [string, string, string][] = [
  ["R-01", "Change your account without approval", "Nothing changes in Google Ads without a signed approval."],
  ["R-02", "Publish a campaign live", "New campaigns are created paused. Each one is read back from Google Ads and verified before anyone turns it on."],
  ["R-03", "Write to Google Ads by default", "Real Google Ads writes need two separate keys to be turned on, so a fresh workspace can only read."],
  ["R-04", "Show you made-up data", "If Google Ads, Places or PageSpeed isn't connected, the screen says so instead of filling the gap."],
];

export function Safety() {
  return (
    <section id="safety" className="scroll-mt-16 border-y border-rule bg-sheet py-[clamp(64px,8vw,112px)]">
      <div className={`${wrap} grid items-start gap-[clamp(40px,6vw,96px)] lg:grid-cols-[0.8fr_1.2fr]`}>
        <div>
          <p className="eyebrow mb-4">Safety, by construction</p>
          <h2 className="font-display text-h2 font-bold tracking-tight">What it will never do.</h2>
          <p className="mt-5 text-lead text-muted">These rules are built into the workflow, so a setting can't quietly switch them off.</p>
        </div>
        <ul className="m-0 list-none border-t border-fg p-0">
          {RULES.map(([id, h, p]) => (
            <li key={id} className="grid grid-cols-[56px_minmax(0,1fr)] gap-4 border-b border-rule py-5">
              <span className="meta pt-1">{id}</span>
              <div><h3 className="text-[17px] font-semibold">{h}</h3><p className="mt-1 text-[15px] text-muted">{p}</p></div>
            </li>))}
        </ul>
      </div>
    </section>
  );
}

/** Pricing teaser driven by the live public plans — no hardcoded prices. */
export function PricingTeaser({ plans }: { plans?: Plan[] }) {
  return (
    <section id="pricing" className="scroll-mt-16 py-[clamp(64px,8vw,112px)]">
      <div className={wrap}>
        {secHead("Pricing", "Start free. Upgrade when it earns it.", "Every plan includes the full safety workflow: approvals, paused-first publishing and read-back.")}
        {plans && plans.length > 0 && (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {plans.map((p) => (
              <div key={p.id} className="rounded-panel border border-rule bg-sheet p-5">
                <p className="eyebrow !text-fg">{p.name}</p>
                <p className="mt-3 font-display text-[34px] font-bold leading-none tracking-tight">
                  {p.is_free ? "Free" : cents(p.price_monthly_cents, p.currency)}{!p.is_free && <span className="meta"> / month</span>}</p>
                <p className="mt-3 text-[13px] text-muted">{p.description}</p>
              </div>))}
          </div>)}
        <Link to="/pricing" className={`${buttonCls("primary", "md")} mt-8`}>Compare plans</Link>
      </div>
    </section>
  );
}

export function FinalCta({ signedIn }: { signedIn: boolean }) {
  return (
    <section className="on-ink py-[clamp(64px,8vw,112px)] text-center">
      <div className={wrap}>
        <h2 className="mx-auto max-w-[16ch] font-display text-h1 font-bold tracking-tight">Put a second signature on every change.</h2>
        <p className="mx-auto mb-8 mt-5 max-w-xl text-lead text-ink-muted">Every plan includes the full safety workflow: approvals, paused-first publishing and read-back.</p>
        <Link to={signedIn ? "/" : "/signup"} className={buttonCls("sign", "lg")}>{signedIn ? "Open the app" : "Start free"}</Link>
        <p className="mt-5 text-sm text-ink-muted"><Link to="/pricing" className="text-ink-fg underline underline-offset-[3px] hover:decoration-2">See plans</Link> · billed per workspace</p>
      </div>
    </section>
  );
}
