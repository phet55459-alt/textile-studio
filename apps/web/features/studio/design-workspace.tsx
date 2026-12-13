"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { tip } from "@/components/ui/hint-layer";
import {
  AlertTriangleIcon,
  ArrowRightIcon,
  BrushIcon,
  CheckCircleIcon,
  CheckIcon,
  ChevronDownIcon,
  ChevronLeftIcon,
  EyeIcon,
  EyeOffIcon,
  LockIcon,
  PipetteIcon,
  SlidersIcon,
  WrenchIcon,
} from "@/components/ui/icons";
import { useToast } from "@/components/ui/toast";
import { useAuth } from "@/features/auth/auth-context";
import { formatByteSize } from "@/features/projects/formatters";
import { JobProTools } from "@/features/projects/job-pro-tools";
import { cn } from "@/lib/cn";
import { useDocumentTitle } from "@/lib/use-document-title";
import {
  addPaletteEntry,
  ApiClientError,
  classifyPollingError,
  discardSeparationDraft,
  getAssetPreviewUrl,
  getJob,
  getJobAnalysisState,
  getJobExportState,
  getJobSeparationState,
  getPaletteCompositePreviewUrl,
  getProcessingRun,
  getSeparationPlateMaskUrl,
  runRevisionPreflight,
  sampleArtworkPixel,
  saveSeparationRevision,
  startJobAnalysis,
  startJobSeparation,
  updatePalette,
  uploadArtworkWithProgress,
} from "@/services/api-client";
import type {
  JobAnalysisState,
  JobDetail,
  JobExportState,
  JobSeparationState,
  PaletteDetail,
  PreflightReportItem,
  ProcessingRunItem,
  SeparationPlateItem,
  SeparationSetDetail,
} from "@/types/api";

import { ArtworkDropZone } from "./artwork-drop-zone";
import { DesignStage, type StageLayer } from "./design-stage";
import { ExportStep } from "./export-step";
import { InkCountControl } from "./ink-count-control";
import { InkList, setInkColour, type PickTarget } from "./ink-list";
import { ScreenEditor } from "./screen-editor";
import {
  assessArtwork,
  describeInputReport,
  describeOptions,
  DetailControls,
  EnhancementControls,
  ResolutionControls,
  isDefaultOptions,
  isJpegAsset,
  optionsFromSettings,
  QualityList,
  useSeparationOptions,
} from "./separation-settings";

type Step = "artwork" | "colours" | "screens" | "export";

const STEPS: { id: Step; label: string; hint: string }[] = [
  {
    id: "artwork",
    label: "Artwork",
    hint: "The file every screen is made from, and how it is cleaned.",
  },
  { id: "colours", label: "Colours", hint: "Choose the inks. Each ink becomes one rotary screen." },
  { id: "screens", label: "Screens", hint: "Check each screen's film and retouch it if needed." },
  { id: "export", label: "Export", hint: "Run the print check and download files for engraving." },
];

const MIN_INKS = 2;
const MAX_INKS = 24;
/** Below this CIEDE distance two inks look identical on fabric. */
const NEAR_DUPLICATE_DE = 2;

function isActive(run: ProcessingRunItem | null | undefined): boolean {
  return Boolean(run) && (run?.status === "queued" || run?.status === "running");
}

function prettyStage(stage: string | null | undefined): string {
  if (!stage) {
    return "";
  }
  const s = stage.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

function errorText(err: unknown, fallback: string): string {
  return err instanceof ApiClientError ? err.message : fallback;
}

function plateCoverage(plate: SeparationPlateItem): number | null {
  const v = plate.swatch_metadata_json?.coverage_percent;
  return typeof v === "number" ? v : null;
}

function SectionTitle({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <h3 className="mb-3 text-[11px] font-semibold uppercase tracking-[0.08em] text-muted">
      {children}
    </h3>
  );
}

/** Whether the palette's ink count was chosen automatically rather than typed by the user. */
function isAutoCount(p: PaletteDetail): boolean {
  const settings = p.settings_json ?? {};
  return settings.auto_colour_count === true || settings.mode === "exact";
}

function matchQuality(p: PaletteDetail): { label: string; tone: "good" | "ok" | "check" } | null {
  if (!p.quality_status) {
    return null;
  }
  if (p.quality_status === "passed") {
    return { label: "Excellent colour match", tone: "good" };
  }
  if (p.quality_status === "warning") {
    return { label: "Good colour match", tone: "ok" };
  }
  return { label: "Some colours need a look", tone: "check" };
}

/* ------------------------------------------------------------------------------------- */

function Stepper({
  current,
  done,
  reachable,
  onSelect,
}: Readonly<{
  current: Step;
  done: Record<Step, boolean>;
  reachable: Record<Step, boolean>;
  onSelect: (s: Step) => void;
}>) {
  return (
    <ol className="flex items-center gap-1" aria-label="Steps">
      {STEPS.map((s, i) => {
        const isCurrent = s.id === current;
        const isDone = done[s.id] && !isCurrent;
        return (
          <li key={s.id} className="flex items-center gap-1">
            {i > 0 && <span aria-hidden="true" className="h-px w-4 bg-border sm:w-6" />}
            <button
              type="button"
              disabled={!reachable[s.id]}
              aria-current={isCurrent ? "step" : undefined}
              aria-label={s.label}
              onClick={() => onSelect(s.id)}
              {...tip(reachable[s.id] ? s.hint : `${s.hint} Finish the earlier steps first.`, {
                title: `${i + 1}. ${s.label}`,
                side: "bottom",
              })}
              className={cn(
                "inline-flex min-h-[36px] items-center gap-2 rounded-full px-2.5 text-[13px] font-medium transition-colors disabled:cursor-default",
                isCurrent
                  ? "bg-ink text-white"
                  : isDone
                    ? "text-ink hover:bg-subtle"
                    : "text-muted enabled:hover:bg-subtle"
              )}
            >
              <span
                aria-hidden="true"
                className={cn(
                  "inline-flex h-5 w-5 items-center justify-center rounded-full text-[11px] font-semibold",
                  isCurrent
                    ? "bg-white/20 text-white"
                    : isDone
                      ? "bg-accent-soft text-accent-text"
                      : "border border-border text-muted"
                )}
              >
                {isDone ? <CheckIcon className="h-3 w-3" /> : i + 1}
              </span>
              <span className={isCurrent ? "inline" : "hidden sm:inline"}>{s.label}</span>
            </button>
          </li>
        );
      })}
    </ol>
  );
}

function PanelHeading({
  title,
  sub,
  children,
}: Readonly<{ title: ReactNode; sub?: ReactNode; children?: ReactNode }>) {
  return (
    <div className="mb-5 space-y-1">
      <div className="flex items-start justify-between gap-3">
        <h2 className="text-xl font-semibold tracking-tight text-ink">{title}</h2>
        {children}
      </div>
      {sub && <p className="text-sm leading-relaxed text-muted">{sub}</p>}
    </div>
  );
}

function ProgressBlock({
  title,
  run,
  hint,
}: Readonly<{ title: string; run: ProcessingRunItem | null; hint?: string }>) {
  return (
    <div
      className="space-y-3 rounded-xl border border-border-subtle bg-subtle/60 p-4"
      aria-live="polite"
    >
      <div className="flex items-center gap-2.5">
        <span
          aria-hidden="true"
          className="h-4 w-4 animate-spin rounded-full border-2 border-accent-soft border-t-accent"
        />
        <p className="text-sm font-semibold text-ink">{title}</p>
      </div>
      <progress
        className="ts-progress"
        max={100}
        value={run?.progress_percent ?? undefined}
        aria-label={title}
      />
      <p className="text-xs text-muted">
        {prettyStage(run?.progress_stage) || hint || "Starting…"}
      </p>
    </div>
  );
}

function SwatchSkeleton() {
  return (
    <ul className="space-y-2">
      {Array.from({ length: 6 }, (_, i) => (
        <li key={i} className="flex items-center gap-3 p-2">
          <span className="ts-shimmer h-9 w-9 rounded-lg" />
          <span className="flex-1 space-y-1.5">
            <span className="ts-shimmer block h-3 w-1/2 rounded" />
            <span className="ts-shimmer block h-2.5 w-1/4 rounded" />
          </span>
        </li>
      ))}
    </ul>
  );
}

/* ------------------------------------------------------------------------------------- */

export function DesignWorkspace({ jobId }: Readonly<{ jobId: string }>) {
  const toast = useToast();
  const { activeOrganization, workspaceRevision, hasPermission } = useAuth();
  const orgId = activeOrganization?.organization_id ?? null;

  const canUpload = hasPermission("artwork:upload");
  const canView = hasPermission("artwork:view");
  const canAnalyze = hasPermission("analysis:run");
  const canSeparate = hasPermission("separation:generate");
  const canPreflight = hasPermission("preflight:run");
  const canExport = hasPermission("export:create");
  const canDownload = hasPermission("export:download");
  const canEditPlates = hasPermission("plate:edit");

  const [job, setJob] = useState<JobDetail | null>(null);
  useDocumentTitle(job?.name ?? "Design");
  const [analysis, setAnalysis] = useState<JobAnalysisState | null>(null);
  const [separation, setSeparation] = useState<JobSeparationState | null>(null);
  const [exportState, setExportState] = useState<JobExportState | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [step, setStep] = useState<Step | null>(null);
  const [runProgress, setRunProgress] = useState<ProcessingRunItem | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const [busy, setBusy] = useState<null | "upload" | "analyse" | "separate">(null);
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [hidden, setHidden] = useState<Set<string>>(() => new Set());
  const [solo, setSolo] = useState<string | null>(null);
  const [colourView, setColourView] = useState<"original" | "simulated">("original");
  const [preflight, setPreflight] = useState<PreflightReportItem | null>(null);
  const [preflightRunning, setPreflightRunning] = useState(false);
  const [pro, setPro] = useState(false);
  const [pickTarget, setPickTarget] = useState<PickTarget | null>(null);
  const [sampling, setSampling] = useState(false);
  const [editing, setEditing] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [draftBusy, setDraftBusy] = useState<null | "save" | "discard">(null);
  const autoStarted = useRef(false);

  const refresh = useCallback(async () => {
    if (!orgId || !jobId) {
      return;
    }
    try {
      const [j, a, s] = await Promise.all([
        getJob(orgId, jobId),
        getJobAnalysisState(orgId, jobId).catch(() => null),
        getJobSeparationState(orgId, jobId).catch(() => null),
      ]);
      setJob(j);
      setAnalysis(a);
      setSeparation(s);
      setLoadError(null);
    } catch (err) {
      setLoadError(errorText(err, "We couldn't open this design."));
    }
  }, [jobId, orgId]);

  useEffect(() => {
    if (workspaceRevision < 0) {
      return;
    }
    void refresh();
  }, [refresh, workspaceRevision]);

  const palette = analysis?.latest_palette ?? null;
  const sepSet = separation?.active_separation_set ?? null;
  const hasArtwork = Boolean(job?.source_asset);
  const analysing = isActive(analysis?.latest_run);
  const separating = isActive(separation?.latest_run);
  const activeRun = separating
    ? (separation?.latest_run ?? null)
    : analysing
      ? (analysis?.latest_run ?? null)
      : null;
  const activeKind: "separation" | "analysis" | null = separating
    ? "separation"
    : analysing
      ? "analysis"
      : null;

  const savedSettings = sepSet?.settings_json ?? null;
  const savedOptions = useMemo(() => optionsFromSettings(savedSettings), [savedSettings]);
  const sepOptions = useSeparationOptions(jobId, savedOptions);
  const isDraft = Boolean(sepSet?.is_working_draft || sepSet?.has_unsaved_edits);
  const draftEdits = sepSet?.unsaved_edit_count ?? 0;

  const autoStep: Step = !hasArtwork ? "artwork" : sepSet ? "screens" : "colours";
  const current: Step = step ?? autoStep;
  const reachable: Record<Step, boolean> = {
    artwork: true,
    colours: hasArtwork,
    screens: Boolean(sepSet),
    export: Boolean(sepSet),
  };
  const done: Record<Step, boolean> = {
    artwork: hasArtwork,
    colours: Boolean(sepSet),
    screens: Boolean(sepSet),
    export: false,
  };

  // Poll the running analysis / separation, then reload everything when it finishes.
  useEffect(() => {
    if (!orgId || !activeRun) {
      setRunProgress(null);
      setRunError(null);
      return;
    }
    setRunError(null);
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    let consecutiveErrors = 0;
    const kind = activeKind;
    const tick = async () => {
      try {
        const run = await getProcessingRun(orgId, activeRun.id);
        if (!alive) {
          return;
        }
        consecutiveErrors = 0;
        setRunError(null);
        setRunProgress(run);
        if (!isActive(run)) {
          await refresh();
          if (run.status === "failed") {
            toast.error(run.error_message ?? "Processing failed. Try again.");
          } else if (run.status === "succeeded" && kind === "separation") {
            setStep("screens");
          }
          return;
        }
        timer = setTimeout(() => void tick(), 1000);
      } catch (err) {
        if (!alive) {
          return;
        }
        consecutiveErrors += 1;
        const classified = classifyPollingError(err);
        if (classified.terminal || consecutiveErrors >= 5) {
          setRunError(classified.message);
          toast.error(classified.message);
          return;
        }
        timer = setTimeout(() => void tick(), Math.min(4000, 1000 * consecutiveErrors));
      }
    };
    timer = setTimeout(() => void tick(), 600);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orgId, activeRun?.id]);

  // Artwork preview is generated in the background right after upload.
  const previewPending = job?.source_asset?.preview_status === "pending";
  useEffect(() => {
    if (!orgId || !previewPending) {
      return;
    }
    let failures = 0;
    const timer = setInterval(() => {
      void getJob(orgId, jobId)
        .then((nextJob) => {
          failures = 0;
          setJob(nextJob);
        })
        .catch((err) => {
          failures += 1;
          if (classifyPollingError(err).terminal || failures >= 5) {
            clearInterval(timer);
          }
        });
    }, 1500);
    return () => clearInterval(timer);
  }, [jobId, orgId, previewPending]);

  // Eyedropper mode belongs to the Colours step; Esc leaves it.
  useEffect(() => {
    if (current !== "colours") {
      setPickTarget(null);
    }
    if (current !== "screens") {
      setEditing(false);
    }
  }, [current]);

  useEffect(() => {
    if (!pickTarget) {
      return;
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setPickTarget(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pickTarget]);

  const runAnalysis = useCallback(
    async (count: number | "auto") => {
      if (!orgId) {
        return;
      }
      setBusy("analyse");
      setRunError(null);
      try {
        await startJobAnalysis(orgId, jobId, {
          mode: "quantized",
          auto_colour_count: count === "auto",
          target_colour_count: count === "auto" ? null : count,
        });
        await refresh();
      } catch (err) {
        toast.error(errorText(err, "Couldn't start colour detection."));
      } finally {
        setBusy(null);
      }
    },
    [jobId, orgId, refresh, toast]
  );

  // Near-zero clicks: find the inks as soon as artwork is there.
  useEffect(() => {
    if (!job || !analysis || autoStarted.current || !canAnalyze) {
      return;
    }
    if (!job.source_asset || analysis.latest_palette || analysing) {
      return;
    }
    if (analysis.recent_runs.length > 0) {
      return;
    }
    autoStarted.current = true;
    void runAnalysis("auto");
  }, [analysis, analysing, canAnalyze, job, runAnalysis]);

  // Screens / export: load exports and make sure a print check exists that is newer than the
  // screens themselves (saving retouching keeps the revision but changes its screens). Drafts
  // can't be exported, so they are only checked once saved.
  const needsExportState = Boolean(sepSet) && (current === "screens" || current === "export");
  const revisionId = sepSet?.revision_id ?? null;
  const screensUpdatedAt = sepSet?.updated_at ?? null;
  const checkable = needsExportState && !isDraft && !editing;
  const loadExportState = useCallback(async () => {
    if (!orgId) {
      return null;
    }
    const st = await getJobExportState(orgId, jobId).catch(() => null);
    setExportState(st);
    return st;
  }, [jobId, orgId]);

  const runPreflight = useCallback(async (): Promise<PreflightReportItem | null> => {
    if (!orgId || !revisionId || !canPreflight) {
      return null;
    }
    setPreflightRunning(true);
    try {
      const report = await runRevisionPreflight(orgId, jobId, revisionId);
      setPreflight(report);
      return report;
    } catch {
      // Export still works; the server re-checks.
      return null;
    } finally {
      setPreflightRunning(false);
    }
  }, [canPreflight, jobId, orgId, revisionId]);

  useEffect(() => {
    if (!orgId || !checkable || !revisionId) {
      return;
    }
    let alive = true;
    void (async () => {
      const st = await loadExportState();
      if (!alive) {
        return;
      }
      const latest = st?.latest_preflight ?? null;
      const fresh =
        latest !== null &&
        latest.revision_id === revisionId &&
        (!screensUpdatedAt || Date.parse(latest.created_at) >= Date.parse(screensUpdatedAt));
      if (fresh) {
        setPreflight(latest);
        return;
      }
      setPreflight(null);
      if (alive) {
        await runPreflight();
      }
    })();
    return () => {
      alive = false;
    };
  }, [checkable, loadExportState, orgId, revisionId, runPreflight, screensUpdatedAt]);

  async function handleUpload(file: File) {
    if (!orgId) {
      return;
    }
    setBusy("upload");
    setUploadPct(null);
    try {
      const updated = await uploadArtworkWithProgress({
        organizationId: orgId,
        jobId,
        file,
        onProgress: setUploadPct,
      });
      setJob(updated);
      autoStarted.current = true;
      await startJobAnalysis(orgId, jobId, {
        mode: "quantized",
        auto_colour_count: true,
        target_colour_count: null,
      }).catch(() => undefined);
      await refresh();
      setStep("colours");
    } catch (err) {
      toast.error(errorText(err, "Upload failed."));
    } finally {
      setBusy(null);
    }
  }

  function applyPalette(next: PaletteDetail) {
    setAnalysis((prev) => (prev ? { ...prev, latest_palette: next } : prev));
  }

  function applySet(next: SeparationSetDetail) {
    setSeparation((prev) => (prev ? { ...prev, active_separation_set: next } : prev));
  }

  // Eyedropper: read the exact artwork colour under the click and add it / set an ink to it.
  async function handlePick(xNorm: number, yNorm: number) {
    const target = pickTarget;
    const asset = job?.source_asset;
    if (!orgId || !palette || !asset || !target || sampling) {
      return;
    }
    setSampling(true);
    try {
      const sample = await sampleArtworkPixel(orgId, jobId, asset.id, {
        x_norm: xNorm,
        y_norm: yNorm,
        palette_id: palette.id,
      });
      if (sample.alpha < 128) {
        toast.info("That spot is transparent. Click a coloured area of the artwork.");
        return;
      }
      const hex = sample.hex_value.toUpperCase();
      // Inks closer than this print as the same colour: a second screen would only split noise.
      const nearest = sample.nearest_swatch_id
        ? palette.entries.find((e) => e.id === sample.nearest_swatch_id)
        : undefined;
      const duplicateOf =
        palette.entries.find((e) => e.hex_value.toUpperCase() === hex) ??
        (nearest && (sample.nearest_delta_e ?? Infinity) < NEAR_DUPLICATE_DE ? nearest : undefined);
      if (target.mode === "add") {
        if (duplicateOf) {
          toast.info(
            `That colour is already printed by ${duplicateOf.display_name}. To change that ink's colour, open it and use "Pick from artwork".`
          );
          setPickTarget(null);
          return;
        }
        const before = new Set(palette.entries.map((e) => e.id));
        const next = await addPaletteEntry(orgId, jobId, palette.id, {
          hex_value: hex,
          rgb_r: sample.rgb_r,
          rgb_g: sample.rgb_g,
          rgb_b: sample.rgb_b,
          display_name: sample.suggested_name,
          is_locked: true,
        });
        applyPalette(next);
        const added = next.entries.find((e) => !before.has(e.id));
        toast.success(`${added?.display_name ?? sample.suggested_name} (${hex}) added as an ink.`);
      } else {
        const entry = palette.entries.find((e) => e.id === target.entryId);
        if (!entry) {
          setPickTarget(null);
          return;
        }
        if (duplicateOf && duplicateOf.id !== entry.id) {
          // Keep the eyedropper armed: the click most likely landed on the wrong colour.
          toast.info(
            `That colour belongs to ${duplicateOf.display_name}. Click the colour that ${entry.display_name} should print.`
          );
          return;
        }
        applyPalette(await setInkColour(orgId, palette.id, entry, hex));
        toast.success(`${entry.display_name} is now exactly ${hex}.`);
      }
      setPickTarget(null);
    } catch (err) {
      toast.error(errorText(err, "Couldn't read that colour."));
    } finally {
      setSampling(false);
    }
  }

  async function saveDraft(): Promise<boolean> {
    if (!orgId || !sepSet) {
      return false;
    }
    setDraftBusy("save");
    try {
      const hist = await saveSeparationRevision(orgId, jobId, sepSet.id, {
        notes: "Retouched in the Studio editor",
      });
      applySet(hist.separation_set);
      setPreflight(null);
      void refresh();
      toast.success("Retouching saved as a new revision.");
      return true;
    } catch (err) {
      toast.error(errorText(err, "Couldn't save your edits."));
      return false;
    } finally {
      setDraftBusy(null);
    }
  }

  async function discardDraft() {
    if (!orgId || !sepSet) {
      return;
    }
    setDraftBusy("discard");
    try {
      setSeparation(await discardSeparationDraft(orgId, jobId, sepSet.id));
      setPreflight(null);
      toast.info("Retouching discarded. Back to the last saved screens.");
    } catch (err) {
      toast.error(errorText(err, "Couldn't discard the draft."));
    } finally {
      setDraftBusy(null);
    }
  }

  async function separate() {
    if (!orgId || !palette) {
      return;
    }
    if (
      sepSet?.has_unsaved_edits &&
      !window.confirm(
        "Separating again starts from fresh screens and drops your unsaved retouching. Continue?"
      )
    ) {
      return;
    }
    setBusy("separate");
    setRunError(null);
    setPickTarget(null);
    try {
      if (!palette.is_confirmed) {
        const confirmed = await updatePalette(orgId, palette.id, { is_confirmed: true });
        applyPalette(confirmed);
      }
      const o = sepOptions.options;
      await startJobSeparation(orgId, jobId, {
        denoise: o.denoise,
        jpeg_repair: o.jpeg_repair,
        smoothing: o.smoothing,
        detail_recovery: o.detail_recovery,
        min_speckle_px: o.min_speckle_px,
        processing_scale: o.processing_scale,
      });
      setEditing(false);
      setHidden(new Set());
      setSolo(null);
      setPreflight(null);
      await refresh();
    } catch (err) {
      toast.error(errorText(err, "Couldn't start the separation."));
    } finally {
      setBusy(null);
    }
  }

  const plates = useMemo(
    () => [...(sepSet?.plates ?? [])].sort((a, b) => a.sort_order - b.sort_order),
    [sepSet]
  );

  /* ---------------------------------- render ---------------------------------- */

  if (pro) {
    return (
      <div className="mx-auto w-full max-w-6xl space-y-4 px-4 py-6 sm:px-8">
        <Button
          variant="ghost"
          size="sm"
          leftIcon={<ChevronLeftIcon className="h-4 w-4" />}
          onClick={() => {
            setPro(false);
            void refresh();
          }}
        >
          Back to the simple view
        </Button>
        <JobProTools />
      </div>
    );
  }

  if (loadError) {
    return (
      <div className="mx-auto max-w-md px-6 py-24 text-center">
        <p className="text-lg font-semibold text-ink">This design couldn&apos;t be opened</p>
        <p className="mt-2 text-sm text-muted">{loadError}</p>
        <div className="mt-6 flex justify-center gap-2">
          <Button variant="outline" onClick={() => void refresh()}>
            Try again
          </Button>
          <Link
            href="/designs"
            className="inline-flex min-h-[44px] items-center rounded-md px-4 text-sm font-medium text-accent-text hover:underline"
          >
            All designs
          </Link>
        </div>
      </div>
    );
  }

  if (!job || !orgId) {
    return (
      <div className="flex h-[calc(100dvh-3.5rem)] flex-1 items-center justify-center lg:h-dvh">
        <span
          aria-label="Loading design"
          role="status"
          className="h-6 w-6 animate-spin rounded-full border-2 border-accent-soft border-t-accent"
        />
      </div>
    );
  }

  const src = job.source_asset;
  const width = sepSet?.canvas_width ?? src?.width ?? 1;
  const height = sepSet?.canvas_height ?? src?.height ?? 1;
  const sourceLayer: StageLayer | null =
    src && canView && src.preview_status === "ready"
      ? { key: `src:${src.id}`, url: getAssetPreviewUrl(orgId, job.id, src.id) }
      : null;
  const selectedEntries = (palette?.entries ?? []).filter((e) => e.is_selected);
  const inputReport =
    sepSet && src && sepSet.settings_json?.source_asset_id === src.id
      ? ((sepSet.settings_json?.input_report as Record<string, unknown> | null | undefined) ?? null)
      : null;
  const processingNote = describeInputReport(inputReport);
  const paletteMatchesScreens =
    Boolean(sepSet) &&
    Boolean(palette) &&
    sepSet?.palette_id === palette?.id &&
    palette?.is_confirmed;

  let layers: StageLayer[] = [];
  let stageCaption: ReactNode = null;
  if (current === "screens" || current === "export") {
    if (sepSet && solo) {
      const plate = plates.find((p) => p.id === solo);
      if (plate) {
        layers = [
          {
            key: `film:${plate.id}:${plate.mask_asset_id ?? ""}`,
            url: getSeparationPlateMaskUrl(
              orgId,
              job.id,
              sepSet.id,
              plate.id,
              "mask",
              plate.mask_asset_id
            ),
            film: true,
          },
        ];
        stageCaption = (
          <div className="flex items-center gap-2 rounded-full border border-border bg-surface/95 py-1 pl-1 pr-1 shadow-panel backdrop-blur">
            <span
              className="ts-colour-swatch h-6 w-6 rounded-full ring-1 ring-black/10"
              style={{ backgroundColor: plate.colour_hex }}
            />
            <span className="pr-1 text-xs font-medium text-ink">{plate.name} · screen film</span>
            <button
              type="button"
              onClick={() => setSolo(null)}
              {...tip("Back to all screens overlaid in their ink colours.")}
              className="rounded-full bg-subtle px-2.5 py-1 text-xs font-medium text-ink-secondary hover:bg-border-subtle"
            >
              Show all
            </button>
          </div>
        );
      }
    } else if (sepSet) {
      layers = plates.map((p) => ({
        key: `tint:${p.id}:${p.mask_asset_id ?? ""}`,
        url: getSeparationPlateMaskUrl(orgId, job.id, sepSet.id, p.id, "tinted", p.mask_asset_id),
        hidden: hidden.has(p.id),
      }));
    }
  } else if (current === "colours") {
    if (colourView === "simulated" && palette && !pickTarget) {
      layers = [
        {
          key: `sim:${palette.id}:${palette.updated_at}`,
          url: `${getPaletteCompositePreviewUrl(orgId, job.id, palette.id)}&v=${encodeURIComponent(palette.updated_at)}`,
        },
      ];
    } else if (sourceLayer) {
      layers = [sourceLayer];
    }
    if (palette && pickTarget) {
      const replacing =
        pickTarget.mode === "replace"
          ? palette.entries.find((e) => e.id === pickTarget.entryId)
          : undefined;
      stageCaption = (
        <div
          role="status"
          className="flex items-center gap-2 rounded-full border border-accent-border bg-surface/95 py-1 pl-3 pr-1 shadow-panel backdrop-blur"
        >
          {sampling ? (
            <span
              aria-hidden="true"
              className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-accent-soft border-t-accent"
            />
          ) : (
            <PipetteIcon className="h-4 w-4 text-accent-text" />
          )}
          <span className="text-xs font-medium text-ink">
            {sampling
              ? "Reading the colour…"
              : replacing
                ? `Click the exact colour for ${replacing.display_name}`
                : "Click a colour to add it as an ink"}
            <span className="hidden text-muted sm:inline"> · zoom in for fine lines</span>
          </span>
          <button
            type="button"
            onClick={() => setPickTarget(null)}
            {...tip("Stop picking without changing any ink.", { kbd: "Esc" })}
            className="rounded-full bg-subtle px-2.5 py-1 text-xs font-medium text-ink-secondary hover:bg-border-subtle"
          >
            Cancel
          </button>
        </div>
      );
    } else if (palette) {
      stageCaption = (
        <div
          role="radiogroup"
          aria-label="Preview"
          className="flex rounded-full border border-border bg-surface/95 p-1 shadow-panel backdrop-blur"
        >
          {(
            [
              ["original", "Original", "Your artwork exactly as uploaded."],
              [
                "simulated",
                `In ${selectedEntries.length} inks`,
                "How the print will look using only the inks switched on below.",
              ],
            ] as const
          ).map(([id, label, hint]) => (
            <button
              key={id}
              type="button"
              role="radio"
              aria-checked={colourView === id}
              onClick={() => setColourView(id)}
              {...tip(hint, { title: label })}
              className={cn(
                "rounded-full px-3 py-1.5 text-xs font-medium transition-colors",
                colourView === id ? "bg-ink text-white" : "text-ink-secondary hover:bg-subtle"
              )}
            >
              {label}
            </button>
          ))}
        </div>
      );
    }
  } else if (sourceLayer) {
    layers = [sourceLayer];
  }

  /* ------------------------------- side panel ------------------------------- */

  let panel: ReactNode = null;
  let footer: ReactNode = null;

  if (current === "artwork") {
    if (!src) {
      panel = (
        <>
          <PanelHeading
            title="Start with your artwork"
            sub="Drop the file on the canvas. We'll find the inks automatically."
          />
          <ul className="space-y-3 text-sm text-ink-secondary">
            {[
              "Use the original file: PNG is best, a high-quality JPEG works too.",
              "Any size. Screens are rendered at 300 dpi for engraving.",
              "Flat colour artwork, outlines and fine lines are all handled.",
            ].map((t) => (
              <li key={t} className="flex gap-2.5">
                <CheckCircleIcon className="mt-0.5 h-4 w-4 shrink-0 text-accent-text" />
                <span>{t}</span>
              </li>
            ))}
          </ul>
        </>
      );
    } else {
      const dpi = src.embedded_dpi_x ? Math.round(src.embedded_dpi_x) : null;
      panel = (
        <>
          <PanelHeading title="Artwork" sub="This is the file every screen is made from." />
          <dl className="divide-y divide-border-subtle rounded-xl border border-border-subtle text-sm">
            {[
              ["File", src.original_filename],
              ["Size", `${src.width ?? "?"} × ${src.height ?? "?"} px`],
              ["Resolution", dpi ? `${dpi} dpi` : "Not stored in file (72 dpi assumed)"],
              [
                "Print size",
                src.width && src.height
                  ? `${((src.width / (dpi ?? 72)) * 25.4).toFixed(0)} × ${((src.height / (dpi ?? 72)) * 25.4).toFixed(0)} mm`
                  : "—",
              ],
              ["File size", formatByteSize(src.file_size_bytes)],
            ].map(([k, v]) => (
              <div key={k} className="flex justify-between gap-4 px-3.5 py-2.5">
                <dt className="text-muted">{k}</dt>
                <dd className="ts-truncate text-right font-medium text-ink">{v}</dd>
              </div>
            ))}
          </dl>
          <section className="mt-7">
            <SectionTitle>Print readiness</SectionTitle>
            <QualityList items={assessArtwork(src, inputReport)} />
          </section>
          <section className="mt-7">
            <SectionTitle>Image enhancement</SectionTitle>
            <p className="-mt-1 mb-4 text-xs leading-relaxed text-muted">
              Cleans the file before separating. Your original is never changed. Auto suits most
              artwork.
            </p>
            <EnhancementControls
              options={sepOptions.options}
              onChange={sepOptions.update}
              isJpeg={isJpegAsset(src)}
              disabled={!canSeparate || separating}
            />
          </section>
        </>
      );
      footer = (
        <Button
          variant="primary"
          fullWidth
          rightIcon={<ArrowRightIcon className="h-4 w-4" />}
          onClick={() => setStep("colours")}
          className="min-h-[48px] text-[15px]"
          {...tip("Detect the inks in this artwork.")}
        >
          Continue to colours
        </Button>
      );
    }
  } else if (current === "colours") {
    const quality = palette ? matchQuality(palette) : null;
    if (!palette || analysing || busy === "analyse") {
      const failedRunMsg =
        !analysing && busy !== "analyse" && analysis?.latest_run?.status === "failed"
          ? (analysis.latest_run.error_message ?? "Colour detection failed. Try again.")
          : null;
      const shownRunError = runError ?? failedRunMsg;
      panel = (
        <>
          <PanelHeading
            title="Finding your inks"
            sub="Every distinct ink in the artwork is detected, including thin outlines and small accents."
          />
          {shownRunError ? (
            <div
              role="alert"
              className="mb-4 space-y-3 rounded-xl border border-status-dangerBorder bg-status-dangerBg p-4"
            >
              <p className="flex items-start gap-2 text-sm font-medium text-status-dangerText">
                <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{shownRunError}</span>
              </p>
              <div className="flex flex-wrap gap-2">
                {canAnalyze && (
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={busy !== null}
                    onClick={() => void runAnalysis("auto")}
                  >
                    Retry detection
                  </Button>
                )}
                <Button size="sm" variant="outline" onClick={() => void refresh()}>
                  Check status
                </Button>
              </div>
            </div>
          ) : null}
          {!runError && (analysing || busy === "analyse") ? (
            <ProgressBlock title="Analysing colours" run={runProgress} hint="Reading the artwork" />
          ) : canAnalyze ? (
            <InkCountControl
              count={null}
              auto
              min={MIN_INKS}
              max={MAX_INKS}
              busy={busy !== null}
              onDetect={(n) => void runAnalysis(n)}
            />
          ) : (
            <p className="text-sm text-muted">Colours haven&apos;t been detected yet.</p>
          )}
          <div className="mt-6">
            <SwatchSkeleton />
          </div>
        </>
      );
    } else {
      const count = selectedEntries.length;
      panel = (
        <>
          <PanelHeading
            title={`${count} ink${count === 1 ? "" : "s"}`}
            sub="One rotary screen per ink. Switch off any colour you don't want as its own screen."
          />
          {quality && (
            <p
              className={cn(
                "-mt-2 mb-5 inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium",
                quality.tone === "good" && "bg-status-successBg text-status-successText",
                quality.tone === "ok" && "bg-status-infoBg text-status-infoText",
                quality.tone === "check" && "bg-status-warningBg text-status-warningText"
              )}
            >
              {quality.tone === "check" ? (
                <AlertTriangleIcon className="h-3.5 w-3.5" />
              ) : (
                <CheckCircleIcon className="h-3.5 w-3.5" />
              )}
              {quality.label}
              {typeof palette.mean_delta_e === "number" && (
                <span className="opacity-75">· ΔE {palette.mean_delta_e.toFixed(1)}</span>
              )}
            </p>
          )}

          {canAnalyze && (
            <InkCountControl
              count={palette.entries.length}
              auto={isAutoCount(palette)}
              min={MIN_INKS}
              max={MAX_INKS}
              busy={busy !== null || sampling || separating}
              onDetect={(n) => void runAnalysis(n)}
            />
          )}

          <InkList
            organizationId={orgId}
            palette={palette}
            canEdit={canAnalyze}
            busy={busy !== null || sampling || separating}
            pickTarget={pickTarget}
            onRequestPick={(t) => setPickTarget(t && canView ? t : null)}
            onPaletteChange={applyPalette}
          />

          <div className="mt-6 rounded-xl border border-border-subtle">
            <button
              type="button"
              aria-expanded={showSettings}
              onClick={() => setShowSettings((v) => !v)}
              {...tip(
                showSettings
                  ? "Hide the settings."
                  : "Resolution, smallest detail, edge smoothing and cleanup. Auto suits most files."
              )}
              className="flex w-full items-center gap-3 rounded-xl px-3.5 py-3 text-left hover:bg-subtle/60"
            >
              <SlidersIcon className="h-4 w-4 shrink-0 text-ink-secondary" />
              <span className="min-w-0 flex-1">
                <span className="block text-sm font-semibold text-ink">Separation settings</span>
                <span className="ts-truncate block text-xs text-muted">
                  {describeOptions(sepOptions.options)}
                </span>
              </span>
              <ChevronDownIcon
                className={cn(
                  "h-4 w-4 shrink-0 text-muted transition-transform",
                  showSettings && "rotate-180"
                )}
              />
            </button>
            {showSettings && (
              <div className="space-y-5 border-t border-border-subtle px-3.5 py-4">
                <ResolutionControls
                  options={sepOptions.options}
                  onChange={sepOptions.update}
                  artwork={
                    src?.width && src?.height
                      ? { width: src.width, height: src.height, dpi: src.embedded_dpi_x }
                      : null
                  }
                  disabled={!canSeparate || separating || busy !== null}
                />
                <DetailControls
                  options={sepOptions.options}
                  onChange={sepOptions.update}
                  disabled={!canSeparate || separating || busy !== null}
                />
                <div className="border-t border-border-subtle pt-4">
                  <EnhancementControls
                    options={sepOptions.options}
                    onChange={sepOptions.update}
                    isJpeg={src ? isJpegAsset(src) : false}
                    disabled={!canSeparate || separating || busy !== null}
                  />
                </div>
                {!isDefaultOptions(sepOptions.options) && (
                  <button
                    type="button"
                    onClick={sepOptions.reset}
                    {...tip("Go back to the automatic settings tuned to this file.")}
                    className="text-xs font-medium text-accent-text hover:underline"
                  >
                    Reset to automatic
                  </button>
                )}
              </div>
            )}
          </div>
        </>
      );
      const failedSepMsg =
        !separating &&
        busy !== "separate" &&
        separation?.latest_run?.status === "failed" &&
        !paletteMatchesScreens
          ? (separation.latest_run.error_message ?? "Screen separation failed. Try again.")
          : null;
      const shownFooterErr = separating ? runError : (runError ?? failedSepMsg);
      footer =
        !runError && (separating || busy === "separate") ? (
          <ProgressBlock
            title="Separating screens"
            run={runProgress}
            hint="Assigning every pixel to one ink"
          />
        ) : paletteMatchesScreens && !sepOptions.changedSinceRun ? (
          <div className="space-y-2">
            <Button
              variant="primary"
              fullWidth
              rightIcon={<ArrowRightIcon className="h-4 w-4" />}
              onClick={() => setStep("screens")}
              className="min-h-[48px] text-[15px]"
              {...tip("Your screens are up to date with these inks and settings.")}
            >
              View screens
            </Button>
            {canSeparate && (
              <Button
                variant="ghost"
                size="sm"
                fullWidth
                onClick={() => void separate()}
                {...tip("Make the screens again from scratch. Saved retouching stays in history.")}
              >
                Separate again
              </Button>
            )}
          </div>
        ) : (
          <div className="space-y-2">
            {shownFooterErr && (
              <p
                role="alert"
                className="rounded-lg border border-status-dangerBorder bg-status-dangerBg px-3 py-2 text-xs text-status-dangerText"
              >
                {shownFooterErr}
              </p>
            )}
            <Button
              variant="primary"
              fullWidth
              disabled={!canSeparate || count === 0}
              onClick={() => void separate()}
              rightIcon={<ArrowRightIcon className="h-4 w-4" />}
              className="min-h-[48px] text-[15px]"
              {...tip(
                count === 0
                  ? "Switch on at least one ink first."
                  : `Make ${count} screen${count === 1 ? "" : "s"}: every pixel is given to exactly one ink.`
              )}
            >
              {paletteMatchesScreens
                ? "Separate again with these settings"
                : "Looks good — separate screens"}
            </Button>
            {paletteMatchesScreens ? (
              <Button
                variant="ghost"
                size="sm"
                fullWidth
                onClick={() => setStep("screens")}
                {...tip("Ignore the changed settings and go back to the screens you already have.")}
              >
                Keep the current screens
              </Button>
            ) : (
              <p className="text-center text-xs text-muted">Takes a few seconds.</p>
            )}
          </div>
        );
    }
  } else if (current === "screens" && sepSet) {
    const warnings = (preflight?.checks ?? []).filter((c) => c.status !== "pass");
    panel = (
      <>
        <PanelHeading
          title={`${plates.length} screens`}
          sub="Every pixel belongs to exactly one screen, so screens never overlap or leave gaps. Click a screen to see its film."
        />
        {isDraft && (
          <div
            role="status"
            className="mb-4 space-y-2.5 rounded-xl border border-status-warningBorder bg-status-warningBg p-3.5"
          >
            <p className="flex items-center gap-2 text-sm font-semibold text-status-warningText">
              <AlertTriangleIcon className="h-4 w-4" />
              {draftEdits > 0
                ? `${draftEdits} unsaved retouch edit${draftEdits === 1 ? "" : "s"}`
                : "Retouch draft open"}
            </p>
            <p className="text-xs leading-relaxed text-ink-secondary">
              Save the edits as a new revision before exporting, or discard them to go back to the
              last saved screens.
            </p>
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                variant="primary"
                loading={draftBusy === "save"}
                disabled={draftBusy !== null}
                onClick={() => void saveDraft()}
                {...tip("Save the retouching as a new revision. Earlier revisions are kept.")}
              >
                Save edits
              </Button>
              {canEditPlates && (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={draftBusy !== null}
                  onClick={() => setEditing(true)}
                  {...tip("Reopen the retouch editor where you left off.")}
                >
                  Keep editing
                </Button>
              )}
              <Button
                size="sm"
                variant="ghost"
                loading={draftBusy === "discard"}
                disabled={draftBusy !== null}
                onClick={() => void discardDraft()}
                {...tip("Throw away the unsaved edits and go back to the last saved screens.")}
              >
                Discard
              </Button>
            </div>
          </div>
        )}
        {canEditPlates && !isDraft && (
          <Button
            variant="outline"
            fullWidth
            leftIcon={<BrushIcon className="h-4 w-4" />}
            onClick={() => setEditing(true)}
            className="mb-4 min-h-[44px] justify-start"
            {...tip(
              "Paint, erase, fill or clean specks on any screen. Nothing is saved until you choose to."
            )}
          >
            Retouch screens
            <span className="ml-auto text-xs font-normal text-muted">
              paint · erase · fill · clean
            </span>
          </Button>
        )}
        <div className="mb-4" aria-live="polite">
          {preflightRunning ? (
            <p className="flex items-center gap-2 text-sm text-muted">
              <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-border border-t-accent" />
              Running print check…
            </p>
          ) : preflight ? (
            preflight.has_blocking_errors ? (
              <p className="flex items-center gap-2 text-sm font-medium text-status-dangerText">
                <AlertTriangleIcon className="h-4 w-4" />
                Print check found problems to fix
              </p>
            ) : warnings.length > 0 ? (
              <p className="flex items-center gap-2 text-sm font-medium text-status-warningText">
                <AlertTriangleIcon className="h-4 w-4" />
                Print check: {warnings.length} note{warnings.length === 1 ? "" : "s"} (see Export)
              </p>
            ) : (
              <p className="flex items-center gap-2 text-sm font-medium text-status-successText">
                <CheckCircleIcon className="h-4 w-4" />
                Print check passed
              </p>
            )
          ) : null}
          {processingNote && (
            <p className="mt-1.5 text-xs text-muted">Prepared with: {processingNote}</p>
          )}
        </div>
        <ul className="space-y-1">
          {plates.map((plate, i) => {
            const isHidden = hidden.has(plate.id);
            const isSolo = solo === plate.id;
            const cov = plateCoverage(plate);
            return (
              <li
                key={plate.id}
                className={cn(
                  "flex items-center gap-1 rounded-xl transition-colors",
                  isSolo ? "bg-accent-soft ring-1 ring-accent-border" : "hover:bg-subtle"
                )}
              >
                <button
                  type="button"
                  onClick={() => setSolo(isSolo ? null : plate.id)}
                  aria-pressed={isSolo}
                  {...tip(
                    isSolo
                      ? "Back to all screens."
                      : "Show this screen's film on its own. Black is where ink prints."
                  )}
                  className="flex min-w-0 flex-1 items-center gap-3 rounded-xl px-2 py-2 text-left"
                >
                  <span className="w-4 text-right text-xs tabular-nums text-muted">{i + 1}</span>
                  <span
                    className={cn(
                      "ts-colour-swatch h-9 w-9 shrink-0 rounded-lg shadow-panel ring-1 ring-black/10",
                      isHidden && "opacity-30"
                    )}
                    style={{ backgroundColor: plate.colour_hex }}
                    aria-hidden="true"
                  />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5">
                      <span className="ts-truncate text-sm font-medium text-ink">{plate.name}</span>
                      {plate.swatch_metadata_json?.locked === true && (
                        <LockIcon className="h-3 w-3 shrink-0 text-muted" aria-label="Locked" />
                      )}
                    </span>
                    <span className="text-xs text-muted">
                      <span className="font-mono">{plate.colour_hex.toUpperCase()}</span>
                      {cov !== null && (
                        <span className="tabular-nums">
                          {" "}
                          · {cov < 0.1 ? "<0.1" : cov.toFixed(1)}%
                        </span>
                      )}
                    </span>
                  </span>
                </button>
                <button
                  type="button"
                  aria-label={isHidden ? `Show ${plate.name}` : `Hide ${plate.name}`}
                  aria-pressed={!isHidden}
                  {...tip(
                    isHidden
                      ? `Show ${plate.name} in the preview.`
                      : `Hide ${plate.name} in the preview. The screen itself doesn't change.`
                  )}
                  onClick={() => {
                    setSolo(null);
                    setHidden((prev) => {
                      const next = new Set(prev);
                      if (next.has(plate.id)) {
                        next.delete(plate.id);
                      } else {
                        next.add(plate.id);
                      }
                      return next;
                    });
                  }}
                  className="mr-1 inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-surface hover:text-ink"
                >
                  {isHidden ? <EyeOffIcon className="h-4 w-4" /> : <EyeIcon className="h-4 w-4" />}
                </button>
              </li>
            );
          })}
        </ul>
      </>
    );
    footer = (
      <Button
        variant="primary"
        fullWidth
        rightIcon={<ArrowRightIcon className="h-4 w-4" />}
        loading={draftBusy === "save"}
        disabled={draftBusy !== null}
        onClick={() => {
          if (!isDraft) {
            setStep("export");
            return;
          }
          void saveDraft().then((ok) => ok && setStep("export"));
        }}
        className="min-h-[48px] text-[15px]"
        {...tip(
          isDraft
            ? "Save the retouching as a new revision, then go to export."
            : "Check the screens for print problems and download them."
        )}
      >
        {isDraft ? "Save edits & continue" : "Continue to export"}
      </Button>
    );
  } else if (current === "export" && sepSet) {
    panel = (
      <>
        <PanelHeading
          title="Export"
          sub={`${plates.length} screens, rendered at full production resolution.`}
        />
        {isDraft ? (
          <div className="space-y-3 rounded-xl border border-status-warningBorder bg-status-warningBg p-4">
            <p className="flex items-center gap-2 text-sm font-semibold text-status-warningText">
              <AlertTriangleIcon className="h-4 w-4" />
              Save your retouching first
            </p>
            <p className="text-xs leading-relaxed text-ink-secondary">
              Files are exported from saved revisions, so what goes to engraving always matches what
              was approved.
            </p>
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                variant="primary"
                loading={draftBusy === "save"}
                disabled={draftBusy !== null}
                onClick={() => void saveDraft()}
              >
                Save edits
              </Button>
              {canEditPlates && (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={draftBusy !== null}
                  onClick={() => {
                    setStep("screens");
                    setEditing(true);
                  }}
                  {...tip("Go back to the retouch editor to review the edits.")}
                >
                  Open the editor
                </Button>
              )}
            </div>
          </div>
        ) : (
          <ExportStep
            organizationId={orgId}
            jobId={job.id}
            revisionId={sepSet.revision_id}
            exportState={exportState}
            preflight={preflight}
            preflightRunning={preflightRunning}
            canExport={canExport}
            canDownload={canDownload}
            onExported={() => void loadExportState()}
            onRefreshPreflight={runPreflight}
          />
        )}
      </>
    );
  }

  const showDropOnStage = current === "artwork" && !src;
  const showEditor = editing && current === "screens" && Boolean(sepSet) && canEditPlates;

  return (
    <div className="flex h-[calc(100dvh-3.5rem)] min-h-0 flex-none flex-col overflow-hidden lg:h-dvh">
      <div className="flex items-center gap-3 border-b border-border-subtle bg-surface px-3 py-2 sm:px-4">
        <Link
          href="/designs"
          aria-label="All designs"
          {...tip("Back to all designs. Your work is saved.", { side: "bottom" })}
          className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-ink-secondary hover:bg-subtle"
        >
          <ChevronLeftIcon className="h-4 w-4" />
        </Link>
        <div className="min-w-0 flex-1 lg:flex-none lg:basis-64">
          <h1 className="ts-truncate text-[15px] font-semibold text-ink">{job.name}</h1>
          <p className="ts-truncate text-xs text-muted">
            {job.project_name}
            {src?.width && src?.height ? ` · ${src.width} × ${src.height} px` : ""}
          </p>
        </div>
        <div className="hidden flex-1 justify-center md:flex">
          <Stepper current={current} done={done} reachable={reachable} onSelect={setStep} />
        </div>
        <Button
          variant="ghost"
          size="sm"
          leftIcon={<WrenchIcon className="h-3.5 w-3.5" />}
          onClick={() => setPro(true)}
          className="shrink-0"
          aria-label="Pro tools"
          {...tip(
            "Advanced plate tools: review and approval, exact separation, revision history and the activity log.",
            { title: "Pro tools", side: "bottom" }
          )}
        >
          <span className="hidden sm:inline">Pro tools</span>
        </Button>
      </div>
      <div className="flex justify-center border-b border-border-subtle bg-surface px-3 py-1.5 md:hidden">
        <Stepper current={current} done={done} reachable={reachable} onSelect={setStep} />
      </div>

      {showEditor && sepSet ? (
        <div className="flex min-h-0 flex-1 flex-col">
          <ScreenEditor
            organizationId={orgId}
            jobId={job.id}
            sourceAssetId={src && canView ? src.id : null}
            separationSet={sepSet}
            canEdit={canEditPlates}
            maxBrushPx={separation?.config?.max_brush_size_px ?? 256}
            maxMorphPx={separation?.config?.max_morph_radius_px ?? 5}
            onSetChanged={applySet}
            onSaved={(next) => {
              applySet(next);
              setPreflight(null);
              void refresh();
            }}
            onDraftDiscarded={(state) => {
              setSeparation(state);
              setPreflight(null);
            }}
            onClose={() => setEditing(false)}
          />
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
          <div className="flex min-h-[45vh] min-w-0 flex-1 flex-col lg:min-h-0">
            {showDropOnStage ? (
              <div className="ts-stage flex flex-1 items-center justify-center p-6 sm:p-10">
                <ArtworkDropZone
                  className="w-full max-w-2xl"
                  onFile={(f) => void handleUpload(f)}
                  disabled={!canUpload || busy === "upload"}
                  busyContent={
                    busy === "upload" ? (
                      <div
                        className="flex w-full max-w-sm flex-col items-center gap-4"
                        aria-live="polite"
                      >
                        <p className="text-lg font-semibold text-ink">Uploading artwork…</p>
                        <progress
                          className="ts-progress"
                          max={100}
                          value={uploadPct ?? undefined}
                          aria-label="Upload progress"
                        />
                      </div>
                    ) : undefined
                  }
                />
              </div>
            ) : (
              <DesignStage
                width={width}
                height={height}
                layers={layers}
                loading={previewPending || (layers.length === 0 && hasArtwork)}
                caption={stageCaption}
                onPick={
                  current === "colours" && pickTarget ? (x, y) => void handlePick(x, y) : undefined
                }
              />
            )}
          </div>
          <aside className="flex w-full shrink-0 flex-col border-t border-border-subtle bg-surface lg:w-[400px] lg:border-l lg:border-t-0">
            <div key={current} className="ts-fade-up min-h-0 flex-1 overflow-y-auto px-5 py-6">
              {panel}
            </div>
            {footer && <div className="border-t border-border-subtle p-4">{footer}</div>}
          </aside>
        </div>
      )}
    </div>
  );
}
