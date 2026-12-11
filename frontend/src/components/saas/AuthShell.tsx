import { ReactNode } from "react";
import { Link } from "react-router-dom";
import { BRAND, Lockup, Mark } from "../brand/Brand";

export { Mark };

const POINTS: [string, string][] = [
  ["Approval first", "Nothing changes in Google Ads without an approval."],
  ["Evidence shown", "Every figure says where it came from: live, historical or unavailable."],
  ["Writes off by default", "Real Google Ads writes need two separate keys to be turned on."],
];

/** The Auto Ads Pilot split layout: ink brand side, paper form side. Used by every sign-in / sign-up / recovery page. */
export function AuthShell({ title, subtitle, children, footer }: { title: string; subtitle?: ReactNode; children: ReactNode; footer?: ReactNode }) {
  return (
    <div className="grid min-h-screen bg-paper lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <aside className="on-ink hidden flex-col justify-between px-12 py-10 lg:flex">
        <Link to="/welcome" aria-label={`${BRAND.name} home`}><Lockup tone="onInk" /></Link>
        <div className="max-w-md">
          <p className="eyebrow !text-ink-muted">{BRAND.descriptor}</p>
          <h2 className="mt-4 font-display text-display font-bold tracking-tight text-ink-fg">{BRAND.tagline}</h2>
          <dl className="mt-10 space-y-5 text-[13px]">
            {POINTS.map(([t, d]) => (
              <div key={t} className="border-l border-ink-line pl-4"><dt className="font-medium text-ink-fg">{t}</dt><dd className="mt-0.5 text-ink-muted">{d}</dd></div>))}
          </dl>
        </div>
        <p className="meta !text-ink-muted">Continue with Google asks once for your Google Ads, Analytics (read-only) and Search Console (read-only), so your workspace is set up right away. You can untick any of them. Nothing changes in Google Ads without your countersignature.</p>
      </aside>
      <div className="flex items-center justify-center px-4 py-12">
        <div className="w-full max-w-[400px]">
          <Link to="/welcome" className="mb-8 inline-block lg:hidden" aria-label={`${BRAND.name} home`}><Lockup /></Link>
          <div className="mb-8">
            <h1 className="font-display text-title font-bold tracking-tight text-fg">{title}</h1>
            {subtitle && <p className="mt-1 text-[13px] text-muted">{subtitle}</p>}
          </div>
          <div className="rounded-panel border border-rule bg-sheet p-6">{children}</div>
          {footer && <div className="mt-4 text-center text-[13px] text-muted">{footer}</div>}
        </div>
      </div>
    </div>
  );
}

export function GoogleButton({ onClick, disabled, label = "Continue with Google" }: { onClick: () => void; disabled?: boolean; label?: string }) {
  return (
    <button type="button" onClick={onClick} disabled={disabled}
      className="flex w-full items-center justify-center gap-2 rounded-ctrl border border-rule bg-sheet px-3 py-2 text-sm font-medium text-fg hover:border-subtle-2 hover:bg-subtle disabled:opacity-45">
      <svg aria-hidden viewBox="0 0 48 48" className="h-4 w-4"><path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.3-.4-3.5z" /><path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" /><path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" /><path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.3-.4-3.5z" /></svg>
      {label}
    </button>
  );
}

export function Divider({ label = "or" }: { label?: string }) {
  return (
    <div className="my-4 flex items-center gap-3 eyebrow">
      <span className="h-px flex-1 bg-rule" />{label}<span className="h-px flex-1 bg-rule" />
    </div>
  );
}
