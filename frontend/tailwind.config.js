/** @type {import('tailwindcss').Config} */
// Auto Ads Pilot design system v1.0 (docs/brand/tokens/tailwind.countersign.js). Existing names (slate, brand, ink, canvas) are
// re-pointed at the new tokens: `brand` now means INK (primary actions); `sign` is signal lime and is ONLY for the
// countersign/approve action, the countersigned stamp, the highlighter phrase and the logo tick. Status colours are the five stamps.
const c = (l, ch, h) => `oklch(${l} ${ch} ${h} / <alpha-value>)`;
const ink = c(0.2, 0.03, 262);
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        display: ["Bricolage Grotesque", "Arial Narrow", "system-ui", "sans-serif"],
        sans: ["IBM Plex Sans", "ui-sans-serif", "system-ui", "-apple-system", "Segoe UI", "sans-serif"],
        mono: ["IBM Plex Mono", "ui-monospace", "SFMono-Regular", "Menlo", "monospace"],
      },
      fontSize: {
        "2xs": ["0.6875rem", { lineHeight: "1rem" }],
        title: ["1.375rem", { lineHeight: "1.75rem", letterSpacing: "-0.02em" }],
        display: ["1.625rem", { lineHeight: "1.9rem", letterSpacing: "-0.025em" }],
        h3: ["22px", { lineHeight: "1.25", letterSpacing: "-0.015em" }],
        h2: ["clamp(30px, 3.6vw, 44px)", { lineHeight: "1.08", letterSpacing: "-0.025em" }],
        h1: ["clamp(40px, 5vw, 64px)", { lineHeight: "1.02", letterSpacing: "-0.03em" }],
        hero: ["clamp(48px, 7vw, 92px)", { lineHeight: "0.98", letterSpacing: "-0.035em" }],
        lead: ["19px", { lineHeight: "1.55" }],
      },
      colors: {
        slate: {
          50: c(0.975, 0.004, 262), 100: c(0.955, 0.006, 262), 200: c(0.93, 0.008, 262), 300: c(0.87, 0.012, 262),
          400: c(0.72, 0.03, 262), 500: c(0.58, 0.025, 262), 600: c(0.5, 0.022, 262), 700: c(0.4, 0.026, 262),
          800: c(0.3, 0.03, 262), 900: c(0.22, 0.028, 262), 950: c(0.2, 0.03, 262),
        },
        brand: { 50: c(0.955, 0.006, 262), 100: c(0.93, 0.008, 262), 200: c(0.9, 0.008, 262), 300: c(0.72, 0.03, 262),
          400: c(0.5, 0.022, 262), 500: c(0.31, 0.032, 262), 600: ink, 700: c(0.26, 0.032, 262), 800: ink, 900: ink },
        ink: { DEFAULT: ink, 2: c(0.26, 0.032, 262), 3: c(0.31, 0.032, 262), raised: c(0.26, 0.032, 262), line: c(0.34, 0.03, 262),
          muted: c(0.72, 0.03, 262), fg: c(0.975, 0.004, 255) },
        fg: c(0.22, 0.028, 262),
        muted: c(0.5, 0.022, 262),
        rule: c(0.9, 0.008, 262),
        subtle: { DEFAULT: c(0.955, 0.006, 262), 2: c(0.93, 0.008, 262) },
        sign: { DEFAULT: c(0.92, 0.2, 124), hover: c(0.86, 0.2, 124), text: c(0.5, 0.13, 132), soft: c(0.96, 0.08, 124) },
        signed: { DEFAULT: c(0.53, 0.12, 155), soft: c(0.95, 0.04, 155) },
        hold: { DEFAULT: c(0.78, 0.15, 78), text: c(0.52, 0.11, 65), soft: c(0.96, 0.05, 85) },
        brake: { DEFAULT: c(0.57, 0.2, 27), hover: c(0.5, 0.19, 27), soft: c(0.95, 0.035, 27) },
        run: { DEFAULT: c(0.53, 0.14, 262), soft: c(0.95, 0.03, 262) },
        paused: { DEFAULT: c(0.54, 0.03, 262), soft: c(0.945, 0.008, 262) },
        series: { 1: c(0.3, 0.05, 262), 2: c(0.8, 0.19, 124), 3: c(0.58, 0.13, 240), 4: c(0.74, 0.14, 70), 5: c(0.62, 0.12, 330) },
        // legacy "Ink & Petrol" names, re-pointed at Auto Ads Pilot roles until every page uses the new names
        saffron: { 50: c(0.96, 0.05, 85), 500: c(0.74, 0.14, 70), 700: c(0.52, 0.11, 65) },
        plum: { 50: c(0.945, 0.008, 262), 500: c(0.62, 0.12, 330), 700: c(0.54, 0.03, 262) },
        paper: c(0.975, 0.004, 255),
        sheet: c(0.995, 0.002, 255),
        canvas: c(0.975, 0.004, 255),
      },
      borderRadius: { DEFAULT: "4px", stamp: "4px", ctrl: "8px", panel: "12px", md: "8px", lg: "12px", xl: "12px" },
      boxShadow: {
        card: "0 1px 0 0 oklch(0.2 0.03 262 / 0.05)",
        pop: "0 18px 40px -12px oklch(0.2 0.03 262 / 0.30), 0 2px 6px -2px oklch(0.2 0.03 262 / 0.12)",
        inset: "inset 0 0 0 1px oklch(0.2 0.03 262 / 0.06)",
        halo: "0 0 0 3px oklch(0.92 0.2 124 / 0.34)",
      },
      keyframes: {
        "fade-in": { from: { opacity: "0", transform: "translateY(2px)" }, to: { opacity: "1", transform: "none" } },
        "dialog-in": { from: { opacity: "0", transform: "translateY(6px) scale(0.985)" }, to: { opacity: "1", transform: "none" } },
        shimmer: { "0%": { backgroundPosition: "-200% 0" }, "100%": { backgroundPosition: "200% 0" } },
        pulse: { "0%, 100%": { opacity: "1" }, "50%": { opacity: ".35" } },
      },
      animation: {
        "fade-in": "fade-in 160ms ease-out",
        "dialog-in": "dialog-in 180ms cubic-bezier(.2,.8,.2,1)",
        shimmer: "shimmer 1.6s linear infinite",
        "stamp-pulse": "pulse 1.4s ease-in-out infinite",
      },
      maxWidth: { content: "1320px", read: "46rem", container: "1200px" },
    },
  },
  plugins: [],
};
