import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ToastProvider } from "@/components/ui/toast";
import { AuthProvider } from "@/features/auth/auth-context";
import { ArtworkPanel } from "@/features/projects/artwork-panel";
import type { ArtworkAssetItem, JobDetail, PermissionCode } from "@/types/api";

const UPLOAD_CONFIG = {
  allowed_formats: ["png", "jpeg"],
  allowed_extensions: [".png", ".jpg", ".jpeg"],
  max_upload_size_mb: 50,
  max_upload_size_bytes: 52428800,
  max_image_pixels: 100000000,
  max_image_dimension_px: 20000,
  thumbnail_max_size_px: 640,
  limits_provisional: true,
};

function makeAsset(overrides: Partial<ArtworkAssetItem> = {}): ArtworkAssetItem {
  return {
    id: "asset-1",
    organization_id: "org-1",
    job_id: "job-1",
    asset_type: "source_original",
    original_filename: "scarf_floral.png",
    mime_type: "image/png",
    file_size_bytes: 24576,
    width: 1024,
    height: 768,
    pixel_count: 786432,
    colour_mode: "RGBA",
    has_alpha: true,
    embedded_dpi_x: 300,
    embedded_dpi_y: 300,
    checksum_sha256: "a".repeat(64),
    is_immutable: true,
    preview_asset_id: "prev-1",
    preview_status: "ready",
    preview_error: null,
    is_active: true,
    created_by_id: "u-1",
    created_at: "2026-11-28T11:00:00Z",
    updated_at: "2026-11-28T11:00:00Z",
    ...overrides,
  };
}

function makeJob(overrides: Partial<JobDetail> = {}): JobDetail {
  return {
    id: "job-1",
    organization_id: "org-1",
    project_id: "proj-1",
    project_name: "Silk Collection",
    project_status: "active",
    name: "Paisley Master",
    customer_reference: "JOB-55",
    workflow_type: "colour_layers",
    status: "draft",
    notes: null,
    source_asset_id: null,
    current_revision_id: "rev-1",
    created_by_id: "u-1",
    assigned_to_id: null,
    created_by: { id: "u-1", full_name: "Asha Mehta", email: "asha@test.local" },
    assigned_to: null,
    asset_count: 0,
    allowed_next_statuses: ["processing", "needs_review", "archived"],
    created_at: "2026-11-28T10:00:00Z",
    updated_at: "2026-11-28T10:00:00Z",
    source_asset: null,
    assets: [],
    preserved_source_assets: [],
    ...overrides,
  };
}

interface XhrUploadHandler {
  onSend: (xhr: MockXMLHttpRequest, url: string, body: FormData | null) => void;
}

class MockXMLHttpRequest {
  withCredentials = false;
  status = 200;
  responseText = "";
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;
  upload: { onprogress: ((e: ProgressEvent<EventTarget>) => void) | null } = {
    onprogress: null,
  };
  private url = "";
  private headers = new Map<string, string>();
  private aborted = false;

  static handler: XhrUploadHandler = {
    onSend: () => undefined,
  };

  open(_method: string, url: string) {
    this.url = url;
  }

  setRequestHeader(name: string, value: string) {
    this.headers.set(name, value);
  }

  abort() {
    this.aborted = true;
    this.onabort?.();
  }

  send(body: FormData | null) {
    if (!this.aborted) {
      MockXMLHttpRequest.handler.onSend(this, this.url, body);
    }
  }
}

describe("Phase 6 Artwork Upload, Validation, Preview, and Asset Lifecycle", () => {
  const OriginalXHR = globalThis.XMLHttpRequest;
  const origCreateObjUrl = URL.createObjectURL;
  const origRevokeObjUrl = URL.revokeObjectURL;

  beforeEach(() => {
    URL.createObjectURL = vi.fn(() => "blob:mock-preview");
    URL.revokeObjectURL = vi.fn();
    globalThis.XMLHttpRequest = MockXMLHttpRequest as unknown as typeof XMLHttpRequest;
  });

  afterEach(() => {
    cleanup();
    globalThis.XMLHttpRequest = OriginalXHR;
    URL.createObjectURL = origCreateObjUrl;
    URL.revokeObjectURL = origRevokeObjUrl;
    vi.restoreAllMocks();
  });

  it("uploads valid file with progress, supports cancel, shows metadata & preview, and retries failed server error", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/v1/artwork/config")) {
        return new Response(JSON.stringify(UPLOAD_CONFIG), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/preview")) {
        return new Response(new Uint8Array([137, 80, 78, 71]), {
          status: 200,
          headers: { "Content-Type": "image/png" },
        });
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });

    const onJobUpdated = vi.fn();
    let jobState = makeJob();

    // First test: progress + cancel in flight
    MockXMLHttpRequest.handler = {
      onSend: (xhr) => {
        xhr.upload.onprogress?.({
          lengthComputable: true,
          loaded: 45,
          total: 100,
        } as ProgressEvent<EventTarget>);
      },
    };

    const { rerender } = render(
      <ToastProvider>
        <ArtworkPanel
          organizationId="org-1"
          job={jobState}
          canUpload={true}
          canView={true}
          onJobUpdated={onJobUpdated}
        />
      </ToastProvider>
    );

    const fileInput = await screen.findByLabelText("Choose artwork image file");
    const badFile = new File(["gif"], "animation.gif", { type: "image/gif" });
    fireEvent.change(fileInput, { target: { files: [badFile] } });
    expect(await screen.findByText(/Unsupported file extension "\.gif"/)).toBeInTheDocument();

    const validFile = new File([new Uint8Array([137, 80, 78, 71])], "scarf_floral.png", {
      type: "image/png",
    });
    fireEvent.change(fileInput, { target: { files: [validFile] } });
    expect(await screen.findByText(/Uploading scarf_floral\.png… 45%/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel upload" }));
    const toastRegion = await screen.findByRole("region", { name: "Notifications" });
    expect(within(toastRegion).getByText("Artwork upload cancelled.")).toBeInTheDocument();

    // Second test: server rejects once, then retry succeeds
    let rejectOnce = true;
    MockXMLHttpRequest.handler = {
      onSend: (xhr) => {
        if (rejectOnce) {
          rejectOnce = false;
          xhr.status = 400;
          xhr.responseText = JSON.stringify({
            error: {
              code: "EXTENSION_SIGNATURE_MISMATCH",
              message: "File extension does not match its signature.",
            },
          });
          xhr.onload?.();
          return;
        }
        const uploadedAsset = makeAsset();
        xhr.status = 201;
        xhr.responseText = JSON.stringify(
          makeJob({
            source_asset_id: uploadedAsset.id,
            asset_count: 1,
            source_asset: uploadedAsset,
            assets: [uploadedAsset],
          })
        );
        xhr.onload?.();
      },
    };

    fireEvent.change(fileInput, { target: { files: [validFile] } });
    const alertBox = await screen.findByRole("alert");
    expect(
      within(alertBox).getByText("File extension does not match its signature.")
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Retry upload" }));
    await waitFor(() => {
      expect(onJobUpdated).toHaveBeenCalledTimes(1);
    });

    const uploadedAsset = makeAsset();
    jobState = makeJob({
      source_asset_id: uploadedAsset.id,
      asset_count: 1,
      source_asset: uploadedAsset,
      assets: [uploadedAsset],
    });
    rerender(
      <ToastProvider>
        <ArtworkPanel
          organizationId="org-1"
          job={jobState}
          canUpload={true}
          canView={true}
          onJobUpdated={onJobUpdated}
        />
      </ToastProvider>
    );

    expect(screen.getByText("1024 × 768 px")).toBeInTheDocument();
    expect(screen.getByText((786432).toLocaleString())).toBeInTheDocument();
    expect(screen.getByText("RGBA · Alpha")).toBeInTheDocument();
    expect(screen.getByText("300 DPI")).toBeInTheDocument();
    expect(await screen.findByAltText("Derived preview of scarf_floral.png")).toBeInTheDocument();
  });

  it("supports preview failure recovery, replace/remove confirmation, and hides upload from read-only roles", async () => {
    const failedAsset = makeAsset({
      preview_status: "failed",
      preview_asset_id: null,
      preview_error: "Preview thumbnail failed cleanly.",
    });
    const prevOriginal = makeAsset({
      id: "asset-0",
      original_filename: "older_draft.png",
      is_active: false,
      checksum_sha256: "b".repeat(64),
    });

    const fetchCalls: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      fetchCalls.push(`${method} ${url}`);

      if (url.endsWith("/api/v1/artwork/config")) {
        return new Response(JSON.stringify(UPLOAD_CONFIG), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/retry-preview") && method === "POST") {
        const recovered = makeAsset({ preview_status: "ready" });
        return new Response(
          JSON.stringify(
            makeJob({
              source_asset_id: recovered.id,
              asset_count: 1,
              source_asset: recovered,
              assets: [recovered],
            })
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith(`/assets/${failedAsset.id}`) && method === "DELETE") {
        return new Response(
          JSON.stringify(
            makeJob({
              source_asset_id: null,
              asset_count: 0,
              source_asset: null,
              assets: [],
              preserved_source_assets: [failedAsset, prevOriginal],
            })
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/preview")) {
        return new Response(new Uint8Array([137, 80, 78, 71]), {
          status: 200,
          headers: { "Content-Type": "image/png" },
        });
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });

    const onJobUpdated = vi.fn();
    const { rerender } = render(
      <ToastProvider>
        <ArtworkPanel
          organizationId="org-1"
          job={makeJob({
            source_asset_id: failedAsset.id,
            asset_count: 1,
            source_asset: failedAsset,
            assets: [failedAsset],
            preserved_source_assets: [prevOriginal],
          })}
          canUpload={true}
          canView={true}
          onJobUpdated={onJobUpdated}
        />
      </ToastProvider>
    );

    expect(screen.getByText("Preview generation failed")).toBeInTheDocument();
    expect(screen.getByText("Preserved Previous Source Originals (1)")).toBeInTheDocument();
    expect(screen.getByText("None embedded")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Retry preview" }));
    await waitFor(() => {
      expect(fetchCalls.some((c) => c.endsWith("/retry-preview"))).toBe(true);
    });

    // Trigger Remove with confirmation dialog
    fireEvent.click(screen.getByRole("button", { name: "Remove from job" }));
    expect(await screen.findByText("Remove artwork from active job?")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove artwork" }));
    await waitFor(() => {
      expect(fetchCalls.some((c) => c.startsWith("DELETE "))).toBe(true);
    });

    // Read-only role cannot see Upload, Replace, or Remove controls
    rerender(
      <ToastProvider>
        <ArtworkPanel
          organizationId="org-1"
          job={makeJob({
            source_asset_id: failedAsset.id,
            asset_count: 1,
            source_asset: failedAsset,
            assets: [failedAsset],
          })}
          canUpload={false}
          canView={true}
          onJobUpdated={onJobUpdated}
        />
      </ToastProvider>
    );
    expect(screen.queryByRole("button", { name: "Replace artwork" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove from job" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Download original/i })).toBeInTheDocument();

    // Verify safe EXIF / ICC embedded metadata summary displays when present
    rerender(
      <ToastProvider>
        <ArtworkPanel
          organizationId="org-1"
          job={makeJob({
            source_asset_id: failedAsset.id,
            asset_count: 1,
            source_asset: makeAsset({
              id: "asset-exif",
              embedded_metadata: {
                has_icc_profile: true,
                icc_profile_description: "sRGB IEC61966-2.1",
                exif: { Orientation: 6, Software: "Adobe Photoshop" },
              },
            }),
            assets: [],
          })}
          canUpload={false}
          canView={true}
          onJobUpdated={onJobUpdated}
        />
      </ToastProvider>
    );
    expect(
      screen.getByText(
        /ICC \(sRGB IEC61966-2\.1\) · EXIF Orientation 6 · Software: Adobe Photoshop/
      )
    ).toBeInTheDocument();

    // Ensure AuthProvider / PermissionCode import keeps clean type usage
    const _perm: PermissionCode = "artwork:upload";
    expect(_perm).toBe("artwork:upload");
    expect(AuthProvider).toBeDefined();
  });

  it("opens replace confirmation when dragging and dropping a new image over an existing artwork", async () => {
    const existing = makeAsset({ id: "asset-existing", original_filename: "old_floral.jpg" });
    const replacement = makeAsset({
      id: "asset-new",
      original_filename: "new_chintz.jpg",
      mime_type: "image/jpeg",
    });
    const replacedUrls: string[] = [];

    MockXMLHttpRequest.handler = {
      onSend: (xhr, url) => {
        replacedUrls.push(url);
        xhr.status = 201;
        xhr.responseText = JSON.stringify(
          makeJob({
            source_asset_id: replacement.id,
            asset_count: 1,
            source_asset: replacement,
            assets: [replacement],
            preserved_source_assets: [existing],
          })
        );
        xhr.onload?.();
      },
    };

    vi.spyOn(global, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/artwork/config")) {
        return new Response(JSON.stringify(UPLOAD_CONFIG), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/preview")) {
        return new Response(new Uint8Array([137, 80, 78, 71]), {
          status: 200,
          headers: { "Content-Type": "image/png" },
        });
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });

    const onJobUpdated = vi.fn();
    render(
      <ToastProvider>
        <ArtworkPanel
          organizationId="org-1"
          job={makeJob({
            source_asset_id: existing.id,
            asset_count: 1,
            source_asset: existing,
            assets: [existing],
          })}
          canUpload={true}
          canView={true}
          onJobUpdated={onJobUpdated}
        />
      </ToastProvider>
    );

    const dropRegion = screen.getByRole("button", { name: "Replace artwork" }).closest(".grid");
    expect(dropRegion).not.toBeNull();
    const newFile = new File([new Uint8Array([0xff, 0xd8, 0xff])], "new_chintz.jpg", {
      type: "image/jpeg",
    });
    fireEvent.drop(dropRegion!, { dataTransfer: { files: [newFile] } });

    expect(await screen.findByText("Replace active source artwork?")).toBeInTheDocument();
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Replace artwork" }));

    await waitFor(() => {
      expect(replacedUrls).toHaveLength(1);
      expect(replacedUrls[0]).toContain("?replace=true");
    });
    expect(onJobUpdated).toHaveBeenCalledTimes(1);
  });
});
