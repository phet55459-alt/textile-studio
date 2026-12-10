import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { InkCountControl } from "@/features/studio/ink-count-control";

function setup(over: Partial<Parameters<typeof InkCountControl>[0]> = {}) {
  const onDetect = vi.fn();
  const utils = render(
    <InkCountControl count={9} auto min={2} max={24} busy={false} onDetect={onDetect} {...over} />
  );
  return { onDetect, ...utils };
}

describe("InkCountControl", () => {
  it("describes an automatic result and hides the number box until Set number is chosen", () => {
    setup();
    expect(screen.getByRole("radio", { name: /auto/i })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByText("Auto found 9 inks.")).toBeInTheDocument();
    expect(screen.queryByRole("spinbutton")).not.toBeInTheDocument();
  });

  it("lets the user type an exact number and separates only on Enter or the button", () => {
    const { onDetect } = setup();
    fireEvent.click(screen.getByRole("radio", { name: /set number/i }));
    const input = screen.getByRole("spinbutton");
    fireEvent.change(input, { target: { value: "12" } });
    // Typing alone never starts a new detection.
    expect(onDetect).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Separate 12" })).toBeEnabled();

    fireEvent.submit(input.closest("form")!);
    expect(onDetect).toHaveBeenCalledWith(12);

    onDetect.mockClear();
    fireEvent.change(input, { target: { value: "6" } });
    fireEvent.click(screen.getByRole("button", { name: "Separate 6" }));
    expect(onDetect).toHaveBeenCalledWith(6);
  });

  it("steps the typed number with minus and plus, clamped to the allowed range", () => {
    setup({ count: 23, auto: false });
    const input = screen.getByRole("spinbutton");
    expect(input).toHaveValue(23);
    fireEvent.click(screen.getByRole("button", { name: /one screen more/i }));
    expect(input).toHaveValue(24);
    expect(screen.getByRole("button", { name: /one screen more/i })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: /one screen fewer/i }));
    fireEvent.click(screen.getByRole("button", { name: /one screen fewer/i }));
    expect(input).toHaveValue(22);
  });

  it("rejects numbers outside the range or with decimals", () => {
    const { onDetect } = setup({ count: 8, auto: false });
    const input = screen.getByRole("spinbutton");
    for (const bad of ["1", "25", "7.5", ""]) {
      fireEvent.change(input, { target: { value: bad } });
      expect(input).toHaveAttribute("aria-invalid", "true");
      expect(screen.getByText("Enter a whole number from 2 to 24.")).toBeInTheDocument();
      fireEvent.submit(input.closest("form")!);
    }
    expect(onDetect).not.toHaveBeenCalled();
  });

  it("marks a user-chosen result and does not re-run the same number", () => {
    const { onDetect } = setup({ count: 10, auto: false });
    expect(screen.getByRole("radio", { name: /set number/i })).toHaveAttribute(
      "aria-checked",
      "true"
    );
    expect(screen.getByText("Separated into exactly 10 inks, as you set.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Separate 10" })).toBeDisabled();
    fireEvent.submit(screen.getByRole("spinbutton").closest("form")!);
    expect(onDetect).not.toHaveBeenCalled();
  });

  it("returns to the automatic count when Auto is chosen after a typed number", () => {
    const { onDetect } = setup({ count: 10, auto: false });
    fireEvent.click(screen.getByRole("radio", { name: /auto/i }));
    expect(onDetect).toHaveBeenCalledWith("auto");
  });

  it("before the first detection offers Find all colours or an exact number", () => {
    const { onDetect } = setup({ count: null, auto: true });
    fireEvent.click(screen.getByRole("radio", { name: /auto/i }));
    expect(onDetect).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /find all colours/i }));
    expect(onDetect).toHaveBeenCalledWith("auto");

    onDetect.mockClear();
    fireEvent.click(screen.getByRole("radio", { name: /set number/i }));
    fireEvent.change(screen.getByRole("spinbutton"), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: "Separate 5" }));
    expect(onDetect).toHaveBeenCalledWith(5);
  });

  it("drops the invalid-number warning when the user goes back to Auto", () => {
    setup({ count: null, auto: true });
    fireEvent.click(screen.getByRole("radio", { name: /set number/i }));
    fireEvent.change(screen.getByRole("spinbutton"), { target: { value: "1" } });
    expect(screen.getByText("Enter a whole number from 2 to 24.")).toHaveClass(
      "text-status-dangerText"
    );
    fireEvent.click(screen.getByRole("radio", { name: /auto/i }));
    const status = screen.getByText(/Auto finds every distinct ink/);
    expect(status).not.toHaveClass("text-status-dangerText");
    expect(screen.getByRole("button", { name: /find all colours/i })).toBeEnabled();
  });

  it("locks every control while a detection is running", () => {
    setup({ count: 7, auto: false, busy: true });
    expect(screen.getByRole("spinbutton")).toBeDisabled();
    expect(screen.getByRole("radio", { name: /auto/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Separate 7" })).toBeDisabled();
  });
});
