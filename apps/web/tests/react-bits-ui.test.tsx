import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  BlurText,
  CountUp,
  DotGrid,
  ShinyText,
  SpotlightCard,
  StatusMark,
  WorkflowStepper,
} from "@/components/react-bits";

describe("React Bits adapted UI components & dark studio integration", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders SpotlightCard with dark theme tokens and arbitrary children", () => {
    render(
      <SpotlightCard spotlightColor="#3979D8" data-testid="kpi-spotlight">
        <p>Active Projects</p>
      </SpotlightCard>
    );

    const card = screen.getByTestId("kpi-spotlight");
    expect(card).toHaveTextContent("Active Projects");
    expect(card.style.getPropertyValue("--spotlight-card-surface")).toBe("var(--ts-bg-surface)");
  });

  it("renders StatusMark across queued, running, done, and failed task states", () => {
    const { rerender } = render(<StatusMark status="running" progress={0.45} label="Separating" />);
    expect(screen.getByText(/In progress, 45%/)).toBeInTheDocument();
    expect(screen.getByText("Separating")).toBeInTheDocument();

    rerender(<StatusMark status="done" label="Export ready" />);
    expect(screen.getByText(/Completed:/)).toBeInTheDocument();

    rerender(<StatusMark status="failed" label="Export failed" />);
    expect(screen.getByText(/Failed:/)).toBeInTheDocument();
  });

  it("renders CountUp with accessible final value and honours prefers-reduced-motion", () => {
    const origMatchMedia = window.matchMedia;
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: (query: string) => ({
        matches: query.includes("prefers-reduced-motion"),
        media: query,
        onchange: null,
        addListener: () => {},
        removeListener: () => {},
        addEventListener: () => {},
        removeEventListener: () => {},
        dispatchEvent: () => false,
      }),
    });

    try {
      render(<CountUp to={42} trigger="load" />);
      expect(screen.getByText("42", { selector: ".sr-only" })).toBeInTheDocument();
    } finally {
      Object.defineProperty(window, "matchMedia", { writable: true, value: origMatchMedia });
    }
  });

  it("renders DotGrid safely with CSS dot fallback when WebGL2 is unavailable", () => {
    const { container } = render(<DotGrid baseColor="#273449" activeColor="#3979D8" />);
    const root = container.firstElementChild as HTMLElement;
    expect(root).toHaveAttribute("aria-hidden", "true");
    expect(root.querySelector("canvas")).toBeNull();
    expect(root.style.backgroundImage).toContain("radial-gradient");
  });

  it("renders BlurText as semantic heading and ShinyText eyebrow safely", () => {
    render(
      <div>
        <ShinyText trigger="hover">INDUSTRIAL STUDIO</ShinyText>
        <BlurText as="h1" text="Textile Studio Workspace" trigger="load" />
      </div>
    );

    expect(screen.getByText("INDUSTRIAL STUDIO")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Textile Studio Workspace" })).toBeInTheDocument();
  });

  it("renders WorkflowStepper with semantic aria-current on the active stage", () => {
    render(
      <WorkflowStepper
        steps={[
          { id: "intake", label: "Source Intake", detail: "800×600", status: "complete" },
          { id: "palette", label: "Colour Palette", detail: "Indexed", status: "complete" },
          { id: "separate", label: "Plate Separation", detail: "Editing", status: "active" },
          { id: "review", label: "QC Review", detail: "Approval gate", status: "upcoming" },
          { id: "export", label: "Deliverables", detail: "PSD / ZIP", status: "upcoming" },
        ]}
      />
    );

    const nav = screen.getByRole("navigation", { name: "Prepress pipeline stages" });
    expect(nav).toBeInTheDocument();
    const items = screen.getAllByRole("listitem");
    expect(items).toHaveLength(5);
    expect(items[2]).toHaveAttribute("aria-current", "step");
    expect(items[0]).not.toHaveAttribute("aria-current");
  });
});
