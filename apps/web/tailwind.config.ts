import type { Config } from "tailwindcss";

/**
 * Theme colours live in CSS variables (light/dark/high-contrast themes swap them). Wrapping them
 * in color-mix lets Tailwind's opacity modifiers work on them: `bg-surface/95` and friends would
 * otherwise generate no CSS at all. Without a modifier the colour is unchanged (100%).
 */
function withAlpha(variable: string): string {
  return `color-mix(in srgb, var(${variable}) calc(<alpha-value> * 100%), transparent)`;
}

const config: Config = {
  content: [
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
    "./features/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        canvas: withAlpha("--ts-bg-canvas"),
        surface: withAlpha("--ts-bg-surface"),
        subtle: withAlpha("--ts-bg-subtle"),
        elevated: withAlpha("--ts-bg-elevated"),
        ink: {
          DEFAULT: withAlpha("--ts-text-ink"),
          secondary: withAlpha("--ts-text-secondary"),
        },
        muted: withAlpha("--ts-text-muted"),
        accent: {
          DEFAULT: withAlpha("--ts-accent"),
          solid: withAlpha("--ts-accent-solid"),
          hover: withAlpha("--ts-accent-hover"),
          text: withAlpha("--ts-accent-text"),
          soft: withAlpha("--ts-accent-soft"),
          border: withAlpha("--ts-accent-border"),
        },
        border: {
          DEFAULT: withAlpha("--ts-border"),
          subtle: withAlpha("--ts-border-subtle"),
          strong: withAlpha("--ts-border-strong"),
        },
        status: {
          successBg: withAlpha("--ts-success-bg"),
          successBorder: withAlpha("--ts-success-border"),
          successText: withAlpha("--ts-success-text"),
          warningBg: withAlpha("--ts-warning-bg"),
          warningBorder: withAlpha("--ts-warning-border"),
          warningText: withAlpha("--ts-warning-text"),
          dangerBg: withAlpha("--ts-danger-bg"),
          dangerBorder: withAlpha("--ts-danger-border"),
          dangerText: withAlpha("--ts-danger-text"),
          dangerSolid: withAlpha("--ts-danger-solid"),
          infoBg: withAlpha("--ts-info-bg"),
          infoBorder: withAlpha("--ts-info-border"),
          infoText: withAlpha("--ts-info-text"),
        },
      },
      fontFamily: {
        sans: [
          "Inter",
          "ui-sans-serif",
          "system-ui",
          "-apple-system",
          "BlinkMacSystemFont",
          "Segoe UI",
          "Roboto",
          "sans-serif",
        ],
        mono: ["ui-monospace", "SFMono-Regular", "Menlo", "Monaco", "Consolas", "monospace"],
      },
      borderRadius: {
        sm: "var(--ts-radius-sm)",
        md: "var(--ts-radius-md)",
        lg: "var(--ts-radius-lg)",
      },
      boxShadow: {
        lift: "var(--ts-shadow-lift)",
        panel: "var(--ts-shadow-panel)",
        overlay: "var(--ts-shadow-overlay)",
      },
    },
  },
  plugins: [],
};

export default config;
