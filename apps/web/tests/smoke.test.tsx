import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import HomePage from "@/app/page";
import { ApiClientError, getBackendHealth } from "@/services/api-client";

describe("Phase 1 frontend foundation smoke tests", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders home page and displays connected backend health", async () => {
    const mockFetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          status: "ok",
          service: "Textile Studio API",
          version: "0.1.0",
          environment: "test",
          timestamp: "2026-11-27T00:00:00+00:00",
        }),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }
      )
    );

    render(<HomePage />);

    expect(screen.getByRole("heading", { name: "Textile Studio Foundation" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Inspect route placeholders" })).toHaveAttribute(
      "href",
      "/dashboard"
    );

    await waitFor(() => {
      expect(screen.getByText(/Online \(ok\)/)).toBeInTheDocument();
    });
    expect(mockFetch).toHaveBeenCalledTimes(1);
  });

  it("renders recoverable error state when backend is unavailable", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("Failed to fetch"));

    render(<HomePage />);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("NETWORK_ERROR");
    });
    expect(screen.getByRole("button", { name: "Refresh status" })).toBeEnabled();
  });

  it("parses structured backend error envelopes cleanly", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          error: {
            code: "SERVICE_UNAVAILABLE",
            message: "Database check failed.",
            request_id: "req-1",
          },
        }),
        {
          status: 503,
          headers: { "Content-Type": "application/json" },
        }
      )
    );

    await expect(getBackendHealth()).rejects.toMatchObject({
      name: "ApiClientError",
      statusCode: 503,
      code: "SERVICE_UNAVAILABLE",
      requestId: "req-1",
    });
  });
});
