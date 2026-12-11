/** Auto Ads Pilot identity: names and the logo, drawn exactly as in docs/brand/assets/logo (pause bar that turns into a tick). */
import { cx } from "../ui";

export const BRAND = {
  name: "Auto Ads Pilot",
  descriptor: "Google Ads agent · every change countersigned",
  tagline: "Nothing goes live unsigned.",
} as const;

type Tone = "ink" | "lime" | "onInk";
const TILE: Record<Tone, { tile: string; bar: string; tick: string }> = {
  ink: { tile: "#0e1624", bar: "#f5f7f9", tick: "#c9fa4d" },          // default mark on paper
  lime: { tile: "#c9fa4d", bar: "#0e1624", tick: "#0e1624" },         // mark on dark surfaces / lockup-paper
  onInk: { tile: "oklch(0.26 0.032 262)", bar: "oklch(0.975 0.004 255)", tick: "oklch(0.92 0.2 124)" }, // sidebar / hero (ink-2 tile)
};

/** The mark. Decorative by default; pass `title` when it is the only thing naming the product. */
export function Mark({ tone = "ink", className = "h-7 w-7", title }: { tone?: Tone; className?: string; title?: string }) {
  const t = TILE[tone];
  return (
    <svg viewBox="0 0 64 64" className={cx("shrink-0", className)} role={title ? "img" : undefined} aria-hidden={title ? undefined : true}
      aria-label={title}>
      <rect width="64" height="64" rx="16" fill={t.tile} />
      <rect x="17" y="17" width="9" height="30" rx="4.5" fill={t.bar} />
      <path d="M38.5 21.5V42.5L49.5 31" fill="none" stroke={t.tick} strokeWidth="9" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** Mark + lowercase wordmark set in Bricolage, as the kit's `.brand` lockup. */
export function Lockup({ tone = "ink", size = "md", className }: { tone?: Tone; size?: "sm" | "md" | "lg"; className?: string }) {
  const s = { sm: ["h-6 w-6", "text-[17px]"], md: ["h-[30px] w-[30px]", "text-[21px]"], lg: ["h-10 w-10", "text-[28px]"] }[size];
  return (
    <span className={cx("inline-flex items-center gap-2.5 font-display font-[720] leading-none tracking-[-0.03em]", s[1], className)}>
      <Mark tone={tone} className={s[0]} />
      Auto Ads Pilot
    </span>
  );
}
