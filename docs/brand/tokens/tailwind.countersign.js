/** Countersign Tailwind preset (v1.0).
 *  Usage in frontend/tailwind.config.js:  presets: [require("./tailwind.countersign.js")]  (or import for ESM)
 *  Keeps the repo's existing names (slate, brand, ink, canvas) so pages don't change, and re-points them at the new tokens.
 *  `brand` now means INK (primary actions). `sign` is the lime and is only for countersign/approve + countersigned stamps. */
const c = (l, ch, h) => `oklch(${l} ${ch} ${h} / <alpha-value>)`;
module.exports = {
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
      },
      colors: {
        slate: {
          50: c(0.975, 0.004, 262), 100: c(0.955, 0.006, 262), 200: c(0.93, 0.008, 262), 300: c(0.87, 0.012, 262),
          400: c(0.72, 0.03, 262), 500: c(0.58, 0.025, 262), 600: c(0.5, 0.022, 262), 700: c(0.4, 0.026, 262),
          800: c(0.3, 0.03, 262), 900: c(0.22, 0.028, 262), 950: c(0.2, 0.03, 262),
        },
        brand: { 50: c(0.955, 0.006, 262), 100: c(0.93, 0.008, 262), 500: c(0.31, 0.032, 262), 600: c(0.2, 0.03, 262), 700: c(0.26, 0.032, 262), 800: c(0.2, 0.03, 262) },
        ink: { DEFAULT: c(0.2, 0.03, 262), raised: c(0.26, 0.032, 262), line: c(0.34, 0.03, 262), muted: c(0.72, 0.03, 262) },
        sign: { DEFAULT: c(0.92, 0.2, 124), hover: c(0.86, 0.2, 124), text: c(0.5, 0.13, 132), soft: c(0.96, 0.08, 124) },
        signed: { DEFAULT: c(0.53, 0.12, 155), soft: c(0.95, 0.04, 155) },
        hold: { DEFAULT: c(0.78, 0.15, 78), text: c(0.52, 0.11, 65), soft: c(0.96, 0.05, 85) },
        brake: { DEFAULT: c(0.57, 0.2, 27), hover: c(0.5, 0.19, 27), soft: c(0.95, 0.035, 27) },
        run: { DEFAULT: c(0.53, 0.14, 262), soft: c(0.95, 0.03, 262) },
        paused: { DEFAULT: c(0.54, 0.03, 262), soft: c(0.945, 0.008, 262) },
        series: { 1: c(0.3, 0.05, 262), 2: c(0.8, 0.19, 124), 3: c(0.58, 0.13, 240), 4: c(0.74, 0.14, 70), 5: c(0.62, 0.12, 330) },
        paper: c(0.975, 0.004, 255),
        sheet: c(0.995, 0.002, 255),
        canvas: c(0.975, 0.004, 255),
      },
      borderRadius: { DEFAULT: "4px", md: "8px", lg: "12px", xl: "12px" },
      boxShadow: {
        card: "0 1px 0 0 oklch(0.2 0.03 262 / 0.05)",
        pop: "0 18px 40px -12px oklch(0.2 0.03 262 / 0.30), 0 2px 6px -2px oklch(0.2 0.03 262 / 0.12)",
      },
      maxWidth: { content: "1320px", read: "46rem" },
    },
  },
};
