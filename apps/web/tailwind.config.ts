import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
    "./features/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        canvas: "var(--ts-bg-canvas)",
        surface: "var(--ts-bg-surface)",
        subtle: "var(--ts-bg-subtle)",
        elevated: "var(--ts-bg-elevated)",
        ink: {
          DEFAULT: "var(--ts-text-ink)",
          secondary: "var(--ts-text-secondary)",
        },
        muted: "var(--ts-text-muted)",
        accent: {
          DEFAULT: "var(--ts-accent)",
          solid: "var(--ts-accent-solid)",
          hover: "var(--ts-accent-hover)",
          text: "var(--ts-accent-text)",
          soft: "var(--ts-accent-soft)",
          border: "var(--ts-accent-border)",
        },
        border: {
          DEFAULT: "var(--ts-border)",
          subtle: "var(--ts-border-subtle)",
          strong: "var(--ts-border-strong)",
        },
        status: {
          successBg: "var(--ts-success-bg)",
          successBorder: "var(--ts-success-border)",
          successText: "var(--ts-success-text)",
          warningBg: "var(--ts-warning-bg)",
          warningBorder: "var(--ts-warning-border)",
          warningText: "var(--ts-warning-text)",
          dangerBg: "var(--ts-danger-bg)",
          dangerBorder: "var(--ts-danger-border)",
          dangerText: "var(--ts-danger-text)",
          dangerSolid: "var(--ts-danger-solid)",
          infoBg: "var(--ts-info-bg)",
          infoBorder: "var(--ts-info-border)",
          infoText: "var(--ts-info-text)",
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
        panel: "var(--ts-shadow-panel)",
        overlay: "var(--ts-shadow-overlay)",
      },
    },
  },
  plugins: [],
};

export default config;
