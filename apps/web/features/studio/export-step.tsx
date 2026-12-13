"use client";

import { useCallback, useEffect, useRef, useState, type MouseEvent } from "react";

import { Button, buttonClassName } from "@/components/ui/button";
import { tip } from "@/components/ui/hint-layer";
import {
  AlertTriangleIcon,
  CheckCircleIcon,
  DownloadIcon,
  FileIcon,
  LayersIcon,
} from "@/components/ui/icons";
import { useToast } from "@/components/ui/toast";
import { formatByteSize } from "@/features/projects/formatters";
import { cn } from "@/lib/cn";
import {
  ApiClientError,
  classifyPollingError,
  createExportDownloadLink,
  createRevisionExport,
  getExportDetail,
  resolveApiUrl,
} from "@/services/api-client";
import type {
  CreateExportPayload,
  ExportRecordItem,
  JobExportState,
  PreflightCheckItem,
  PreflightReportItem,
} from "@/types/api";

import { formatRelativeTime } from "./design-card";
import {
  EXPORT_STAGE_TEXT,
  LARGE_OUTPUT_MP,
  formatPrintSize,
  planOutput,
  type OutputPlan,
} from "./export-resolution";

export type ExportPreset = "photoshop" | "engraving" | "package";

const PRESETS: {
  id: ExportPreset;
  title: string;
  detail: string;
  icon: "layers" | "file" | "box";
}[] = [
  {
    id: "photoshop",
    title: "Photoshop file",
    detail: "One layer and one spot channel per ink. Opens print-ready in Photoshop.",
    icon: "layers",
  },
  {
    id: "engraving",
    title: "Engraving screens",
    detail: "A 1-bit TIFF for every screen (CCITT G4), ready for the engraver.",
    icon: "file",
  },
  {
    id: "package",
    title: "Everything",
    detail: "PSD, TIFF screens, PNG plates, preview and manifest in one ZIP.",
    icon: "box",
  },
];

const DPI_OPTIONS: { id: string; label: string; hint: string }[] = [
  {
    id: "300",
    label: "300 dpi",
    hint: "The standard for rotary engraving. Smooth edges and manageable file sizes.",
  },
  {
    id: "600",
    label: "600 dpi",
    hint: "For very fine lines and small text, or when your engraver asks for it. Files are about 4× larger.",
  },
  {
    id: "1200",
    label: "1200 dpi",
    hint: "Laser-engraver quality for hairline detail. Files are about 16× larger and slower to make.",
  },
  {
    id: "native",
    label: "Original",
    hint: "Keeps the screens' own pixel size with no resampling, e.g. when your RIP scales the files itself.",
  },
];

function dpiHelp(dpi: string): string {
  if (dpi === "native") {
    return "Screens keep their own pixel size. Your RIP or engraver sets the print resolution.";
  }
  if (dpi === "300") {
    return "300 dpi suits most rotary engravers. Choose 600 or 1200 only for very fine line work.";
  }
  return `Every screen is redrawn at ${dpi} dpi from its smooth outline, not just enlarged.`;
}

function trapHint(t: number, dpi: string): string {
  if (t === 0) {
    return "Screens meet edge to edge with no overlap. Best on well-registered machines.";
  }
  const width =
    dpi === "native" ? `${t} px` : `${t} px (about ${((t / Number(dpi)) * 25.4).toFixed(2)} mm)`;
  return `Lighter inks spread ${width} under darker ones to hide small registration shifts.`;
}

const TRAP_OPTIONS = [0, 1, 2, 3];

/** Real resolution of the artwork, when the file doesn't say (or says it wrongly). */
const SOURCE_DPI_CHOICES = ["file", "72", "150", "200", "300", "custom"] as const;
type SourceDpiChoice = (typeof SOURCE_DPI_CHOICES)[number];

/** Exports that finish this soon after the click download by themselves. */
const AUTO_DOWNLOAD_WITHIN_MS = 45_000;

/** Signed download links last a few minutes; stop using one this long before it lapses. */
const LINK_MARGIN_S = 45;

interface SignedLink {
  url: string;
  filename: string;
  /** Client clock time until which the link is safe to hand to the browser. */
  freshUntil: number;
}

function formatElapsed(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function sizeLine(plan: OutputPlan): string {
  return `${plan.width.toLocaleString("en-US")} × ${plan.height.toLocaleString("en-US")} px · ${
    plan.megapixels >= 10 ? plan.megapixels.toFixed(0) : plan.megapixels.toFixed(1)
  } MP · prints at ${formatPrintSize(plan.widthMm, plan.heightMm)}`;
}

const PRESET_HINTS: Record<ExportPreset, string> = {
  photoshop:
    "A single PSD: each ink is a smooth-edged layer plus a spot channel holding the exact screen, at the resolution you choose below.",
  engraving:
    "A ZIP with one black-and-white TIFF per screen (black = ink), a colour preview and a screen list.",
  package: "Every file type in one ZIP. Handy for archiving or sending to a new supplier.",
};

export function buildExportPayload(
  preset: ExportPreset,
  revisionId: string,
  dpi: string,
  trapPx: number,
  preflight: PreflightReportItem | null,
  sourceDpiOverride: number | null = null
): CreateExportPayload {
  const resolution = dpi === "native" ? { native_resolution: true } : { output_dpi: Number(dpi) };
  const common = {
    revision_id: revisionId,
    preflight_report_id: preflight?.id ?? null,
    warning_acknowledged: true,
    trap_px: trapPx,
    ...resolution,
    ...(sourceDpiOverride !== null ? { source_dpi_override: sourceDpiOverride } : {}),
  };
  if (preset === "photoshop") {
    return {
      ...common,
      export_format: "psd_layered",
      include_psd_layered: true,
      psd_spot_channels: true,
      include_png_plates: false,
      include_composite: false,
      include_json_manifest: false,
      include_csv_manifest: false,
      include_zip_bundle: false,
    };
  }
  if (preset === "engraving") {
    return {
      ...common,
      export_format: "zip_bundle",
      include_tiff_screens: true,
      tiff_compression: "group4",
      tiff_polarity: "ink_black",
      include_png_plates: false,
      include_composite: true,
      include_psd_layered: false,
      include_json_manifest: true,
      include_csv_manifest: true,
      include_zip_bundle: true,
    };
  }
  return {
    ...common,
    export_format: "zip_bundle",
    include_tiff_screens: true,
    tiff_compression: "group4",
    tiff_polarity: "ink_black",
    include_psd_layered: true,
    psd_spot_channels: true,
    include_png_plates: true,
    include_composite: true,
    include_json_manifest: true,
    include_csv_manifest: true,
    include_zip_bundle: true,
  };
}

function PresetIcon({ kind }: Readonly<{ kind: "layers" | "file" | "box" }>) {
  if (kind === "layers") {
    return <LayersIcon className="h-5 w-5" />;
  }
  if (kind === "file") {
    return <FileIcon className="h-5 w-5" />;
  }
  return <DownloadIcon className="h-5 w-5" />;
}

function Segmented<T extends string | number>({
  label,
  value,
  options,
  onChange,
}: Readonly<{
  label: string;
  value: T;
  options: { id: T; label: string; hint?: string }[];
  onChange: (v: T) => void;
}>) {
  return (
    <div role="radiogroup" aria-label={label} className="flex rounded-lg bg-subtle p-1">
      {options.map((o) => (
        <button
          key={String(o.id)}
          type="button"
          role="radio"
          aria-checked={value === o.id}
          onClick={() => onChange(o.id)}
          {...(o.hint ? tip(o.hint, { title: o.label }) : {})}
          className={cn(
            "min-h-[34px] flex-1 rounded-md px-2 text-xs font-medium transition-colors",
            value === o.id
              ? "bg-surface text-ink shadow-panel ring-1 ring-border-subtle"
              : "text-muted hover:text-ink"
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

// Some checks are reported once per screen, so check_id alone is not unique.
function checkKey(c: PreflightCheckItem, index: number): string {
  return `${c.check_id}:${c.plate_id ?? c.affected_asset ?? ""}:${index}`;
}

function presetLabel(exp: ExportRecordItem): string {
  if (exp.export_format === "psd_layered") {
    return "Photoshop file";
  }
  const s = exp.settings_json ?? {};
  if (s.include_psd_layered && s.include_tiff_screens) {
    return "Everything (ZIP)";
  }
  if (s.include_tiff_screens) {
    return "Engraving screens (ZIP)";
  }
  return exp.export_format.replace(/_/g, " ");
}

export interface ExportStepProps {
  organizationId: string;
  jobId: string;
  revisionId: string;
  exportState: JobExportState | null;
  preflight: PreflightReportItem | null;
  preflightRunning: boolean;
  canExport: boolean;
  canDownload: boolean;
  onExported: () => void;
  /** Re-run the print check when the server says the last one is older than the screens. */
  onRefreshPreflight?: () => Promise<PreflightReportItem | null>;
}

/** Pick a preset, press one button, download. Resolution and trapping are one tap away. */
export function ExportStep({
  organizationId,
  jobId,
  revisionId,
  exportState,
  preflight,
  preflightRunning,
  canExport,
  canDownload,
  onExported,
  onRefreshPreflight,
}: ExportStepProps) {
  const toast = useToast();
  const [preset, setPreset] = useState<ExportPreset>("photoshop");
  const [dpi, setDpi] = useState("300");
  const [trap, setTrap] = useState(0);
  const [sourceChoice, setSourceChoice] = useState<SourceDpiChoice>("file");
  const [customDpi, setCustomDpi] = useState("300");
  const [current, setCurrent] = useState<ExportRecordItem | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  // Signed links per export. The ready file's Download is a real link to one of these, so the
  // browser treats the click as the user's own download and never blocks it.
  const [links, setLinks] = useState<Record<string, SignedLink>>({});
  const [now, setNow] = useState(() => Date.now());
  const pollRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pollingIdRef = useRef<string | null>(null);
  const requestedAtRef = useRef<number | null>(null);
  const linksRef = useRef<Record<string, SignedLink>>({});
  const signingRef = useRef<Record<string, Promise<SignedLink>>>({});
  // Browsers let a page start one download by itself; later ones need a click.
  const downloadedRef = useRef(false);

  useEffect(
    () => () => {
      pollingIdRef.current = null;
      if (pollRef.current) {
        clearTimeout(pollRef.current);
      }
    },
    []
  );

  const freshLink = useCallback((exportId: string): SignedLink | null => {
    const signed = linksRef.current[exportId];
    return signed && signed.freshUntil > Date.now() ? signed : null;
  }, []);

  /** Ask the server for a new signed link; one request per export at a time. */
  const signLink = useCallback(
    (exportId: string): Promise<SignedLink> => {
      const pending = signingRef.current[exportId];
      if (pending) {
        return pending;
      }
      const request = createExportDownloadLink(organizationId, exportId)
        .then((res) => {
          const life = Math.max(15, (res.expires_in_seconds || 300) - LINK_MARGIN_S);
          const signed: SignedLink = {
            url: resolveApiUrl(res.download_url),
            filename: res.filename,
            freshUntil: Date.now() + life * 1000,
          };
          linksRef.current = { ...linksRef.current, [exportId]: signed };
          setLinks(linksRef.current);
          return signed;
        })
        .finally(() => {
          delete signingRef.current[exportId];
        });
      signingRef.current[exportId] = request;
      return request;
    },
    [organizationId]
  );

  /** Start a download from code: a quick export finishing, or a link that had lapsed. */
  const download = useCallback(
    async (exp: ExportRecordItem) => {
      setDownloadingId(exp.id);
      try {
        const signed = freshLink(exp.id) ?? (await signLink(exp.id));
        downloadedRef.current = true;
        const anchor = document.createElement("a");
        anchor.href = signed.url;
        anchor.download = signed.filename;
        anchor.rel = "noopener noreferrer";
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
      } catch (err) {
        toast.error(err instanceof ApiClientError ? err.message : "Couldn't start the download.");
      } finally {
        setDownloadingId(null);
      }
    },
    [freshLink, signLink, toast]
  );

  /** A click on a Download link: the browser follows a fresh link itself. */
  const onDownloadLinkClick = useCallback(
    (event: MouseEvent<HTMLAnchorElement>, exp: ExportRecordItem) => {
      if (freshLink(exp.id)) {
        downloadedRef.current = true;
        return;
      }
      // The link lapsed (say the laptop slept): get a new one first.
      event.preventDefault();
      void download(exp);
    },
    [download, freshLink]
  );

  const finish = useCallback(
    (detail: ExportRecordItem) => {
      pollingIdRef.current = null;
      onExported();
      if (detail.status !== "succeeded") {
        return;
      }
      const quick =
        requestedAtRef.current !== null &&
        Date.now() - requestedAtRef.current < AUTO_DOWNLOAD_WITHIN_MS;
      requestedAtRef.current = null;
      if (canDownload && detail.download_available && quick && !downloadedRef.current) {
        void download(detail);
      } else if (canDownload && detail.download_available) {
        // Browsers block a download that starts long after the click, or a second one the
        // page starts by itself. Say it's ready: the Download link always works.
        toast.success(`${detail.primary_filename ?? "Your file"} is ready. Click Download.`);
      }
    },
    [canDownload, download, onExported, toast]
  );

  /** Follow one export until it finishes; following another one stops the first. */
  const follow = useCallback(
    (exportId: string) => {
      if (pollingIdRef.current === exportId) {
        return;
      }
      pollingIdRef.current = exportId;
      setPollError(null);
      if (pollRef.current) {
        clearTimeout(pollRef.current);
      }
      let consecutiveErrors = 0;
      const tick = () => {
        const delayMs = consecutiveErrors > 0 ? Math.min(4000, 1200 * consecutiveErrors) : 1200;
        pollRef.current = setTimeout(async () => {
          if (pollingIdRef.current !== exportId) {
            return;
          }
          try {
            const detail = await getExportDetail(organizationId, exportId);
            if (pollingIdRef.current !== exportId) {
              return;
            }
            consecutiveErrors = 0;
            setPollError(null);
            setCurrent(detail);
            if (
              detail.status === "succeeded" ||
              detail.status === "failed" ||
              detail.status === "cancelled"
            ) {
              finish(detail);
              return;
            }
          } catch (err) {
            if (pollingIdRef.current !== exportId) {
              return;
            }
            consecutiveErrors += 1;
            const classified = classifyPollingError(err);
            if (classified.terminal || consecutiveErrors >= 5) {
              pollingIdRef.current = null;
              setPollError(classified.message);
              toast.error(classified.message);
              return;
            }
          }
          tick();
        }, delayMs);
      };
      tick();
    },
    [finish, organizationId, toast]
  );

  // An export still being made when this panel opens (after a reload, or from another tab)
  // is picked up again instead of being forgotten -- and the button stays "Exporting…".
  useEffect(() => {
    if (pollingIdRef.current) {
      return;
    }
    const live = (exportState?.exports ?? []).find(
      (e) => (e.status === "queued" || e.status === "running") && e.revision_id === revisionId
    );
    if (live) {
      setCurrent(live);
      follow(live.id);
    }
  }, [exportState, follow, revisionId]);

  const running =
    current !== null && !pollError && (current.status === "queued" || current.status === "running");

  // Keep a fresh signed link behind the ready file's Download button.
  const readyId =
    current?.status === "succeeded" && canDownload && current.download_available
      ? current.id
      : null;
  useEffect(() => {
    if (!readyId) {
      return;
    }
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const renew = async () => {
      try {
        const signed = freshLink(readyId) ?? (await signLink(readyId));
        if (alive) {
          timer = setTimeout(() => void renew(), Math.max(5_000, signed.freshUntil - Date.now()));
        }
      } catch {
        if (alive) {
          timer = setTimeout(() => void renew(), 30_000);
        }
      }
    };
    void renew();
    return () => {
      alive = false;
      if (timer) {
        clearTimeout(timer);
      }
    };
  }, [freshLink, readyId, signLink]);
  useEffect(() => {
    if (!running) {
      return;
    }
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [running]);

  const inputs =
    exportState?.resolution_inputs && exportState.resolution_inputs.revision_id === revisionId
      ? exportState.resolution_inputs
      : null;
  const fileDpi = inputs?.embedded_dpi_x || inputs?.embedded_dpi_y || null;
  const overrideDpi =
    sourceChoice === "file"
      ? null
      : sourceChoice === "custom"
        ? Number(customDpi) >= 10 && Number(customDpi) <= 2540
          ? Number(customDpi)
          : null
        : Number(sourceChoice);
  const customInvalid =
    sourceChoice === "custom" && (overrideDpi === null || !Number.isFinite(overrideDpi));
  const plan = inputs
    ? planOutput(inputs, dpi === "native" ? null : Number(dpi), overrideDpi)
    : null;

  async function handleExport() {
    setSubmitting(true);
    try {
      let created: ExportRecordItem;
      try {
        created = await createRevisionExport(
          organizationId,
          jobId,
          buildExportPayload(preset, revisionId, dpi, trap, preflight, overrideDpi)
        );
      } catch (err) {
        const stale =
          err instanceof ApiClientError &&
          (err.code === "PREFLIGHT_STALE" || err.code === "PREFLIGHT_REQUIRED");
        const fresh = stale && onRefreshPreflight ? await onRefreshPreflight() : null;
        if (!fresh || fresh.has_blocking_errors) {
          throw err;
        }
        // The screens changed after the last print check: re-checked, so export once more.
        created = await createRevisionExport(
          organizationId,
          jobId,
          buildExportPayload(preset, revisionId, dpi, trap, fresh, overrideDpi)
        );
      }
      requestedAtRef.current = Date.now();
      setNow(Date.now());
      setPollError(null);
      setCurrent(created);
      if (created.status === "succeeded" || created.status === "failed") {
        finish(created);
      } else {
        follow(created.id);
      }
    } catch (err) {
      toast.error(err instanceof ApiClientError ? err.message : "Couldn't start the export.");
    } finally {
      setSubmitting(false);
    }
  }

  const blocking = preflight?.has_blocking_errors ?? false;
  const warnings = (preflight?.checks ?? []).filter((c) => c.status !== "pass");
  const recent = (exportState?.exports ?? []).filter((e) => e.status === "succeeded").slice(0, 4);
  const presetTitle = PRESETS.find((p) => p.id === preset)?.title ?? "files";
  const actionLabel =
    preset === "photoshop"
      ? "Export Photoshop file"
      : preset === "engraving"
        ? "Export engraving screens"
        : "Export everything";
  const tooLarge = plan !== null && !plan.ok;
  const exportHint = !canExport
    ? "Your role can view designs but not export them. Ask an admin for access."
    : blocking
      ? "Fix the print check problems above first."
      : preflightRunning
        ? "Waiting for the print check to finish."
        : running
          ? "An export is already being prepared."
          : tooLarge
            ? "This resolution is too large to make. Set the artwork's resolution or choose a lower dpi."
            : customInvalid
              ? "Enter the artwork resolution (10 to 2540 dpi)."
              : `Render ${presetTitle.toLowerCase()} and download it when ready.`;
  const runningLabel = current?.export_format === "psd_layered" ? "Photoshop file" : presetTitle;
  const stageText = current?.progress_stage
    ? (EXPORT_STAGE_TEXT[current.progress_stage] ?? "Working…")
    : "Working…";
  const elapsed = current ? now - new Date(current.created_at).getTime() : 0;
  const readyLink = readyId ? links[readyId] : undefined;
  const readySize = current?.file_size_bytes ? ` (${formatByteSize(current.file_size_bytes)})` : "";

  return (
    <div className="space-y-6">
      <fieldset className="space-y-2.5">
        <legend className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted">
          What do you need?
        </legend>
        {PRESETS.map((p) => {
          const selected = preset === p.id;
          return (
            <label
              key={p.id}
              {...tip(PRESET_HINTS[p.id], { side: "left" })}
              className={cn(
                "flex cursor-pointer items-start gap-3 rounded-xl border bg-surface p-3.5 transition-colors",
                selected
                  ? "border-accent ring-2 ring-accent-soft"
                  : "border-border hover:border-border-strong"
              )}
            >
              <input
                type="radio"
                name="export-preset"
                value={p.id}
                checked={selected}
                onChange={() => setPreset(p.id)}
                className="sr-only"
              />
              <span
                aria-hidden="true"
                className={cn(
                  "mt-0.5 inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg",
                  selected ? "bg-accent-soft text-accent-text" : "bg-subtle text-ink-secondary"
                )}
              >
                <PresetIcon kind={p.icon} />
              </span>
              <span className="min-w-0">
                <span className="flex items-center gap-2 text-sm font-semibold text-ink">
                  {p.title}
                  {p.id === "photoshop" && (
                    <span className="rounded-full bg-accent-soft px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-accent-text">
                      Recommended
                    </span>
                  )}
                </span>
                <span className="mt-0.5 block text-xs leading-relaxed text-muted">{p.detail}</span>
              </span>
            </label>
          );
        })}
      </fieldset>

      <div className="space-y-4">
        <div className="space-y-2">
          <p className="text-xs font-semibold uppercase tracking-wider text-muted">Resolution</p>
          <Segmented
            label="Output resolution"
            value={dpi}
            options={DPI_OPTIONS}
            onChange={setDpi}
          />
          <p className="text-xs leading-relaxed text-muted">{dpiHelp(dpi)}</p>
          {plan && (
            <div
              className={cn(
                "space-y-2 rounded-xl border p-3 text-xs leading-relaxed",
                tooLarge
                  ? "border-status-dangerBorder bg-status-dangerBg text-status-dangerText"
                  : plan.origin === "assumed" || plan.megapixels >= LARGE_OUTPUT_MP
                    ? "border-status-warningBorder bg-status-warningBg text-status-warningText"
                    : "border-border-subtle bg-subtle/50 text-ink-secondary"
              )}
              data-testid="export-size"
            >
              <p className="font-medium text-ink">
                Output: <span className="tabular-nums">{sizeLine(plan)}</span>
              </p>
              {tooLarge ? (
                <p>{plan.message}</p>
              ) : plan.origin === "assumed" ? (
                <p>
                  This artwork has no resolution saved in it, so it is treated as{" "}
                  {inputs?.assumed_source_dpi ?? 72} dpi and prints at{" "}
                  {formatPrintSize(plan.widthMm, plan.heightMm)}. If the design is meant to print
                  smaller, set its real resolution below.
                </p>
              ) : plan.origin === "assumed_production" ? (
                <p>
                  This artwork has no resolution saved in it. At {dpi} dpi it is treated as already
                  at print resolution, so its pixels are kept as they are.
                </p>
              ) : null}
              {!tooLarge && plan.megapixels >= LARGE_OUTPUT_MP && (
                <p>
                  Large file: this can take a few minutes. You can keep working; the file is ready
                  to download here when it is done.
                </p>
              )}
              <label className="flex flex-wrap items-center gap-2 pt-0.5">
                <span className="font-medium text-ink-secondary">Artwork resolution</span>
                <select
                  value={sourceChoice}
                  onChange={(e) => setSourceChoice(e.target.value as SourceDpiChoice)}
                  aria-label="Artwork resolution"
                  className="ts-select h-8 rounded-md border border-border bg-surface pl-2 pr-7 text-xs text-ink"
                  {...tip(
                    "The resolution the artwork was drawn at. It sets the print size: pixels ÷ dpi. Exports are drawn at the output resolution above for that print size."
                  )}
                >
                  {SOURCE_DPI_CHOICES.map((c) => (
                    <option key={c} value={c}>
                      {c === "file"
                        ? fileDpi
                          ? `From the file (${Math.round(fileDpi)} dpi)`
                          : `Not set (${inputs?.assumed_source_dpi ?? 72} dpi assumed)`
                        : c === "custom"
                          ? "Other…"
                          : `${c} dpi`}
                    </option>
                  ))}
                </select>
                {sourceChoice === "custom" && (
                  <input
                    type="number"
                    min={10}
                    max={2540}
                    step={1}
                    value={customDpi}
                    onChange={(e) => setCustomDpi(e.target.value)}
                    aria-label="Artwork resolution in dpi"
                    aria-invalid={customInvalid || undefined}
                    className="h-8 w-20 rounded-md border border-border bg-surface px-2 text-xs tabular-nums text-ink"
                  />
                )}
              </label>
            </div>
          )}
        </div>
        <div className="space-y-2">
          <p className="text-xs font-semibold uppercase tracking-wider text-muted">Trapping</p>
          <Segmented
            label="Trapping"
            value={trap}
            options={TRAP_OPTIONS.map((t) => ({
              id: t,
              label: t === 0 ? "Off" : `${t} px`,
              hint: trapHint(t, dpi),
            }))}
            onChange={setTrap}
          />
          <p className="text-xs leading-relaxed text-muted">
            Lighter inks spread under darker ones so no bare fabric shows if screens shift.
          </p>
        </div>
      </div>

      <div aria-live="polite">
        {preflightRunning ? (
          <p className="flex items-center gap-2 text-sm text-muted">
            <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-border border-t-accent" />
            Checking the screens for print…
          </p>
        ) : preflight ? (
          blocking ? (
            <div className="rounded-xl border border-status-dangerBorder bg-status-dangerBg p-3 text-sm text-status-dangerText">
              <p className="font-semibold">Fix these before exporting</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-5 text-xs">
                {warnings
                  .filter((c) => c.blocks_export)
                  .map((c, i) => (
                    <li key={checkKey(c, i)}>{c.message}</li>
                  ))}
              </ul>
            </div>
          ) : warnings.length > 0 ? (
            <details className="rounded-xl border border-status-warningBorder bg-status-warningBg p-3 text-sm text-status-warningText">
              <summary className="cursor-pointer font-medium">
                <AlertTriangleIcon className="mr-1.5 inline h-4 w-4 align-[-3px]" />
                Print check: {warnings.length} note{warnings.length === 1 ? "" : "s"}
              </summary>
              <ul className="mt-2 space-y-1.5 text-xs">
                {warnings.map((c, i) => (
                  <li key={checkKey(c, i)}>
                    {c.message}
                    {c.recommended_action ? (
                      <span className="block opacity-80">{c.recommended_action}</span>
                    ) : null}
                  </li>
                ))}
              </ul>
            </details>
          ) : (
            <p className="flex items-center gap-2 text-sm font-medium text-status-successText">
              <CheckCircleIcon className="h-4 w-4" />
              Print check passed
            </p>
          )
        ) : null}
      </div>

      {/* Pinned to the bottom of the scrolling panel: the main action and its outcome never hide below the fold. */}
      <div className="sticky -bottom-6 z-10 -mx-5 space-y-3 border-t border-border-subtle bg-surface px-5 pb-6 pt-4 shadow-[0_-10px_16px_-14px_rgba(23,23,31,0.25)]">
        {pollError && (
          <div
            role="alert"
            className="space-y-2 rounded-xl border border-status-dangerBorder bg-status-dangerBg p-3"
          >
            <p className="text-sm text-status-dangerText">{pollError}</p>
          </div>
        )}

        {current && (running || current.status === "failed") && (
          <div
            className="space-y-2 rounded-xl border border-border bg-subtle/60 p-3"
            aria-live="polite"
          >
            {running ? (
              <>
                <p className="flex items-baseline justify-between gap-2 text-sm font-medium text-ink">
                  <span>Preparing: {runningLabel}</span>
                  <span className="tabular-nums text-xs text-muted">
                    {current.progress_percent ?? 0}% · {formatElapsed(elapsed)}
                  </span>
                </p>
                <progress
                  className="ts-progress"
                  max={100}
                  value={current.progress_percent ?? undefined}
                  aria-label="Export progress"
                />
                <p className="text-xs text-muted">{stageText}</p>
              </>
            ) : (
              <p className="text-sm text-status-dangerText">
                {current.error_message ?? "The export failed. Try again."}
              </p>
            )}
          </div>
        )}

        {current?.status === "succeeded" && (
          <div className="space-y-2 rounded-xl border border-status-successBorder bg-status-successBg p-3">
            <div className="min-w-0">
              <p className="text-sm font-semibold text-status-successText">Ready to download</p>
              <p className="ts-truncate text-xs text-ink-secondary">
                {current.primary_filename}
                {current.file_size_bytes ? ` · ${formatByteSize(current.file_size_bytes)}` : ""}
              </p>
            </div>
            {canDownload && readyLink && downloadingId !== current.id ? (
              <a
                href={readyLink.url}
                download={readyLink.filename}
                rel="noopener noreferrer"
                onClick={(e) => onDownloadLinkClick(e, current)}
                className={buttonClassName({ variant: "primary", fullWidth: true })}
                {...tip(`Save ${readyLink.filename} to your computer.`)}
              >
                <DownloadIcon className="h-4 w-4" />
                Download{readySize}
              </a>
            ) : canDownload ? (
              <Button
                variant="primary"
                fullWidth
                loading={downloadingId === current.id}
                leftIcon={<DownloadIcon className="h-4 w-4" />}
                onClick={() => void download(current)}
                {...tip("Save the file to your computer.")}
              >
                Download{readySize}
              </Button>
            ) : (
              <p className="text-xs text-ink-secondary">
                Your role can&apos;t download files. Ask an admin for access.
              </p>
            )}
          </div>
        )}
        <Button
          variant={current?.status === "succeeded" ? "outline" : "primary"}
          fullWidth
          disabled={
            !canExport || blocking || running || preflightRunning || tooLarge || customInvalid
          }
          loading={submitting}
          leftIcon={<DownloadIcon className="h-4 w-4" />}
          onClick={() => void handleExport()}
          className="min-h-[48px] text-[15px]"
          {...tip(exportHint)}
        >
          {running ? "Exporting…" : actionLabel}
        </Button>
      </div>

      {recent.length > 0 && (
        <div className="space-y-2 border-t border-border-subtle pt-5">
          <p className="text-xs font-semibold uppercase tracking-wider text-muted">
            Earlier exports
          </p>
          <ul className="space-y-1">
            {recent.map((exp) => (
              <li
                key={exp.id}
                className="flex items-center justify-between gap-3 rounded-lg px-2 py-1.5 hover:bg-subtle"
              >
                <span className="min-w-0">
                  <span className="ts-truncate block text-sm text-ink">{presetLabel(exp)}</span>
                  <span className="block text-xs text-muted">
                    {formatRelativeTime(exp.completed_at ?? exp.created_at)}
                    {exp.file_size_bytes ? ` · ${formatByteSize(exp.file_size_bytes)}` : ""}
                  </span>
                </span>
                {canDownload && exp.download_available && (
                  <Button
                    size="icon"
                    variant="ghost"
                    aria-label={`Download ${presetLabel(exp)}`}
                    {...tip(`Download ${presetLabel(exp)} again.`)}
                    loading={downloadingId === exp.id}
                    onClick={() => void download(exp)}
                  >
                    <DownloadIcon className="h-4 w-4" />
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
