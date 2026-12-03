import { ReactNode } from "react";
import { Link } from "react-router-dom";

export function Mark({ className = "h-7 w-7" }: { className?: string }) {
  return (
    <svg aria-hidden viewBox="0 0 24 24" className={className}>
      <rect width="24" height="24" rx="6" fill="#136977" />
      <path d="M6 8.5h7M6 12h4.5" stroke="#d3e9ec" strokeWidth="1.8" strokeLinecap="round" />
      <path d="M6 17.2l4-2.6 3 1.6 5-5" stroke="#fff" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" fill="none" />
    </svg>
  );
}

const POINTS: [string, string][] = [
  ["Approval first", "Nothing changes in Google Ads without an approval."],
  ["Evidence shown", "Every figure says where it came from: live, historical or unavailable."],
  ["Writes off by default", "Real Google Ads writes need two separate keys to be turned on."],
];

/** The two-column frame of every sign-in / sign-up / recovery page. */
export function AuthShell({ title, subtitle, children, footer }: { title: string; subtitle?: ReactNode; children: ReactNode; footer?: ReactNode }) {
  return (
    <div className="grid min-h-screen bg-canvas lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <aside className="relative hidden flex-col justify-between overflow-hidden bg-ink px-12 py-10 text-slate-200 lg:flex">
        <Link to="/welcome" className="flex items-center gap-2.5">
          <Mark />
          <span className="text-sm font-semibold text-white">Ads Agent</span>
        </Link>
        <div className="max-w-md">
          <p className="text-display font-semibold text-white">Research, plan and run Google Search campaigns with a human on every change.</p>
          <dl className="mt-10 space-y-5 text-[13px]">
            {POINTS.map(([t, d]) => (
              <div key={t} className="border-l border-ink-line pl-4"><dt className="font-medium text-white">{t}</dt><dd className="mt-0.5 text-ink-muted">{d}</dd></div>))}
          </dl>
        </div>
        <p className="text-2xs text-ink-muted">Signing in never grants access to your Google Ads, Analytics or Search Console — those are connected separately.</p>
      </aside>
      <div className="flex items-center justify-center px-4 py-12">
        <div className="w-full max-w-[400px]">
          <div className="mb-8">
            <h1 className="text-title font-semibold text-slate-900">{title}</h1>
            {subtitle && <p className="mt-1 text-[13px] text-slate-500">{subtitle}</p>}
          </div>
          <div className="rounded-xl border border-slate-200 bg-white p-6">{children}</div>
          {footer && <div className="mt-4 text-center text-[13px] text-slate-600">{footer}</div>}
        </div>
      </div>
    </div>
  );
}

export function GoogleButton({ onClick, disabled, label = "Continue with Google" }: { onClick: () => void; disabled?: boolean; label?: string }) {
  return (
    <button type="button" onClick={onClick} disabled={disabled}
      className="flex w-full items-center justify-center gap-2 rounded-md border border-slate-300 bg-white px-3 py-2 text-[13px] font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-60">
      <svg aria-hidden viewBox="0 0 48 48" className="h-4 w-4"><path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.3-.4-3.5z" /><path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" /><path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" /><path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.3-.4-3.5z" /></svg>
      {label}
    </button>
  );
}

export function Divider({ label = "or" }: { label?: string }) {
  return (
    <div className="my-4 flex items-center gap-3 text-2xs uppercase tracking-wide text-slate-400">
      <span className="h-px flex-1 bg-slate-200" />{label}<span className="h-px flex-1 bg-slate-200" />
    </div>
  );
}
