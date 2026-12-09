import { Link } from "react-router-dom";
import { BRAND } from "../components/brand/Brand";
import { PublicFrame } from "./public/PublicPages";

/** Date both legal pages were last revised. Update it whenever either document changes. */
export const LEGAL_LAST_UPDATED = "December 8, 2026";

/** Facts only the owner can supply. Rendered visibly as placeholders until filled in. */
export const OPERATOR_PLACEHOLDER = "[Your full legal name or registered business name]";
export const CONTACT_PLACEHOLDER = "[Your official contact email]";

export type LegalSection = { title: string; content: string[] };

const Placeholder = ({ children }: { children: string }) => (
  <span className="rounded-ctrl border border-dashed border-border bg-surface px-1.5 py-0.5 font-mono text-[13px] text-muted">{children}</span>
);

/** Shared layout for the Privacy Policy and Terms of Service: public chrome, readable column, numbered sections. */
export function LegalDoc({ title, intro, sections, contactTitle, contactIntro }: {
  title: string; intro: string; sections: LegalSection[]; contactTitle: string; contactIntro: string;
}) {
  return (
    <PublicFrame>
      <article className="mx-auto max-w-3xl px-4 py-10 sm:px-6 sm:py-14">
        <Link to="/welcome" className="text-sm text-fg underline underline-offset-2 hover:decoration-2">← Back to home</Link>
        <header className="mb-10 mt-6 border-b border-border pb-8">
          <p className="eyebrow mb-3">{BRAND.name}</p>
          <h1 className="font-display text-[clamp(32px,5vw,48px)] font-bold leading-[1.05] tracking-[-0.03em]">{title}</h1>
          <p className="eyebrow mt-4">Last updated: {LEGAL_LAST_UPDATED}</p>
          <p className="mt-5 leading-7">{intro}</p>
          <p className="mt-4 text-sm text-muted">
            Service operator: <Placeholder>{OPERATOR_PLACEHOLDER}</Placeholder><br />
            Contact: <Placeholder>{CONTACT_PLACEHOLDER}</Placeholder>
          </p>
        </header>
        <div className="space-y-9">
          {sections.map((s, i) => (
            <section key={s.title} aria-labelledby={`sec-${i + 1}`}>
              <h2 id={`sec-${i + 1}`} className="mb-3 font-display text-xl font-semibold tracking-tight">{i + 1}. {s.title}</h2>
              <div className="space-y-3 leading-7 text-fg">{s.content.map((p, j) => <p key={j}>{p}</p>)}</div>
            </section>
          ))}
          <section className="border-t border-border pt-8" aria-labelledby="sec-contact">
            <h2 id="sec-contact" className="mb-3 font-display text-xl font-semibold tracking-tight">{sections.length + 1}. {contactTitle}</h2>
            <p className="leading-7">{contactIntro}</p>
            <p className="mt-3 font-medium"><Placeholder>{CONTACT_PLACEHOLDER}</Placeholder></p>
          </section>
        </div>
        <p className="mt-12 border-t border-border pt-6 text-sm text-muted">
          See also: {title === "Privacy Policy" ? <Link className="text-fg underline underline-offset-2" to="/terms">Terms of Service</Link> : <Link className="text-fg underline underline-offset-2" to="/privacy">Privacy Policy</Link>}
        </p>
      </article>
    </PublicFrame>
  );
}
