import type { BadgeVariant } from "@/components/ui/badge";
import type { ActivityEventItem, JobStatus, ProjectStatus, WorkflowType } from "@/types/api";

export const PROJECT_STATUS_META: Record<ProjectStatus, { label: string; variant: BadgeVariant }> =
  {
    active: { label: "Active", variant: "success" },
    archived: { label: "Archived", variant: "neutral" },
  };

export const JOB_STATUS_META: Record<JobStatus, { label: string; variant: BadgeVariant }> = {
  draft: { label: "Draft", variant: "neutral" },
  processing: { label: "Processing", variant: "info" },
  needs_review: { label: "Needs Review", variant: "warning" },
  approved: { label: "Approved", variant: "success" },
  exported: { label: "Exported", variant: "accent" },
  archived: { label: "Archived", variant: "neutral" },
};

export const JOB_STATUS_ORDER: readonly JobStatus[] = [
  "draft",
  "processing",
  "needs_review",
  "approved",
  "exported",
  "archived",
];

export const WORKFLOW_TYPE_META: Record<WorkflowType, { label: string }> = {
  colour_layers: { label: "Colour Layers" },
  spot_channels: { label: "Spot Channels" },
  production_profile: { label: "Production Profile" },
};

export function formatJobStatusLabel(status: string): string {
  const meta = JOB_STATUS_META[status as JobStatus];
  return meta ? meta.label : status;
}

export function formatWorkflowLabel(workflow: string): string {
  const meta = WORKFLOW_TYPE_META[workflow as WorkflowType];
  return meta ? meta.label : workflow;
}

export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) {
    return "—";
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return "—";
  }
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

export function formatByteSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) {
    return "0 B";
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  const kb = bytes / 1024;
  if (kb < 1024) {
    return `${kb.toFixed(1)} KB`;
  }
  return `${(kb / 1024).toFixed(2)} MB`;
}

export interface ActivitySummary {
  title: string;
  detail: string | null;
  variant: BadgeVariant;
  href: string | null;
}

function readMetaString(meta: Record<string, unknown>, key: string): string | null {
  const val = meta[key];
  return typeof val === "string" && val.trim() ? val.trim() : null;
}

/** Convert a sanitized audit event into concise UI timeline copy and target link. */
export function describeActivityEvent(event: ActivityEventItem): ActivitySummary {
  const meta = event.metadata_json ?? {};
  const projectName = readMetaString(meta, "project_name");
  const jobName = readMetaString(meta, "job_name");
  const fromStatus = readMetaString(meta, "from_status");
  const toStatus = readMetaString(meta, "to_status");
  const reason = readMetaString(meta, "reason");
  const changedFieldsRaw = meta["changed_fields"];
  const changedFields = Array.isArray(changedFieldsRaw)
    ? changedFieldsRaw.filter((f): f is string => typeof f === "string")
    : [];

  let href: string | null = null;
  if (event.entity_type === "project" && event.entity_id && event.action !== "project_deleted") {
    href = `/projects/${event.entity_id}`;
  } else if (event.entity_type === "job" && event.entity_id && event.action !== "job_deleted") {
    href = `/jobs/${event.entity_id}`;
  }

  switch (event.action) {
    case "project_created":
      return {
        title: `Created project ${projectName ? `"${projectName}"` : ""}`.trim(),
        detail: readMetaString(meta, "customer_reference")
          ? `Ref ${readMetaString(meta, "customer_reference")}`
          : null,
        variant: "success",
        href,
      };
    case "project_updated":
      return {
        title: `Updated project ${projectName ? `"${projectName}"` : ""}`.trim(),
        detail: changedFields.length > 0 ? `Updated ${changedFields.join(", ")}` : null,
        variant: "info",
        href,
      };
    case "project_archived":
      return {
        title: `Archived project ${projectName ? `"${projectName}"` : ""}`.trim(),
        detail: null,
        variant: "neutral",
        href,
      };
    case "project_restored":
      return {
        title: `Restored project ${projectName ? `"${projectName}"` : ""}`.trim(),
        detail: "Returned to Active",
        variant: "success",
        href,
      };
    case "project_deleted":
      return {
        title: `Deleted project ${projectName ? `"${projectName}"` : ""}`.trim(),
        detail: null,
        variant: "danger",
        href: null,
      };
    case "job_created":
      return {
        title: `Created job ${jobName ? `"${jobName}"` : ""}`.trim(),
        detail: projectName ? `In ${projectName}` : null,
        variant: "success",
        href,
      };
    case "job_updated":
      return {
        title: `Updated job ${jobName ? `"${jobName}"` : ""}`.trim(),
        detail: changedFields.length > 0 ? `Updated ${changedFields.join(", ")}` : null,
        variant: "info",
        href,
      };
    case "job_status_changed": {
      const transition =
        fromStatus && toStatus
          ? `${formatJobStatusLabel(fromStatus)} → ${formatJobStatusLabel(toStatus)}`
          : null;
      return {
        title: `Moved job ${jobName ? `"${jobName}"` : ""} status`.trim(),
        detail: [transition, reason].filter(Boolean).join(" — ") || null,
        variant: toStatus
          ? (JOB_STATUS_META[toStatus as JobStatus]?.variant ?? "accent")
          : "accent",
        href,
      };
    }
    case "job_deleted":
      return {
        title: `Deleted job ${jobName ? `"${jobName}"` : ""}`.trim(),
        detail: projectName ? `Removed from ${projectName}` : null,
        variant: "danger",
        href: null,
      };
    case "artwork_uploaded":
      return {
        title: `Uploaded source artwork ${readMetaString(meta, "original_filename") ?? ""}`.trim(),
        detail: jobName ? `On ${jobName}` : null,
        variant: "success",
        href,
      };
    case "artwork_replaced":
      return {
        title: `Replaced source artwork with ${readMetaString(meta, "original_filename") ?? "new file"}`,
        detail: "Previous original preserved",
        variant: "accent",
        href,
      };
    case "artwork_removed":
      return {
        title:
          `Removed active source artwork ${readMetaString(meta, "original_filename") ?? ""}`.trim(),
        detail: "Original preserved in job history",
        variant: "warning",
        href,
      };
    case "artwork_preview_regenerated":
      return {
        title: "Regenerated artwork preview thumbnail",
        detail: readMetaString(meta, "preview_status")
          ? `Status: ${readMetaString(meta, "preview_status")}`
          : null,
        variant: "info",
        href,
      };
    case "analysis_started":
      return {
        title: "Started colour analysis",
        detail: readMetaString(meta, "analysis_mode")
          ? `Mode: ${readMetaString(meta, "analysis_mode")}`
          : null,
        variant: "info",
        href,
      };
    case "analysis_succeeded":
      return {
        title: "Completed colour analysis",
        detail:
          typeof meta["swatch_count"] === "number"
            ? `${meta["swatch_count"]} swatch(es) extracted`
            : null,
        variant: "success",
        href,
      };
    case "analysis_failed":
      return {
        title: "Colour analysis failed",
        detail: readMetaString(meta, "error_message"),
        variant: "danger",
        href,
      };
    case "palette_updated":
      return {
        title: "Updated palette swatches",
        detail: readMetaString(meta, "palette_name"),
        variant: "accent",
        href,
      };
    case "palette_merged":
      return {
        title: "Merged palette colours",
        detail:
          typeof meta["merged_count"] === "number"
            ? `Combined ${meta["merged_count"]} swatches`
            : null,
        variant: "accent",
        href,
      };
    case "separation_started":
      return {
        title: "Started colour separation",
        detail: readMetaString(meta, "matching_rule")
          ? `Rule: ${readMetaString(meta, "matching_rule")}`
          : null,
        variant: "info",
        href,
      };
    case "separation_succeeded":
      return {
        title: "Generated aligned separation plates",
        detail:
          typeof meta["plate_count"] === "number"
            ? `${meta["plate_count"]} plates · Rev #${String(meta["revision_number"] ?? "?")}`
            : null,
        variant: "success",
        href,
      };
    case "separation_failed":
      return {
        title: "Colour separation failed",
        detail: readMetaString(meta, "error_message"),
        variant: "danger",
        href,
      };
    case "separation_cancelled":
      return {
        title: "Cancelled separation run",
        detail: null,
        variant: "warning",
        href,
      };
    case "plate_updated":
      return {
        title: `Updated plate ${readMetaString(meta, "plate_name") ?? ""}`.trim(),
        detail:
          typeof meta["is_visible"] === "boolean"
            ? meta["is_visible"]
              ? "Visible in composite"
              : "Hidden in composite"
            : null,
        variant: "accent",
        href,
      };
    case "plate_edited":
      return {
        title: readMetaString(meta, "summary") ?? "Edited separation plate",
        detail:
          typeof meta["sequence_number"] === "number" ? `Op #${meta["sequence_number"]}` : null,
        variant: "accent",
        href,
      };
    case "edit_undone":
      return {
        title: "Undid plate edit",
        detail: null,
        variant: "neutral",
        href,
      };
    case "edit_redone":
      return {
        title: "Redid plate edit",
        detail: null,
        variant: "neutral",
        href,
      };
    case "revision_saved":
      return {
        title: `Saved plate revision #${String(meta["revision_number"] ?? "?")}`,
        detail: readMetaString(meta, "notes"),
        variant: "success",
        href,
      };
    case "revision_restored":
      return {
        title: `Restored Rev #${String(meta["restored_from_revision_number"] ?? "?")} as Rev #${String(meta["revision_number"] ?? "?")}`,
        detail: readMetaString(meta, "change_summary"),
        variant: "accent",
        href,
      };
    case "revision_discarded":
      return {
        title: "Discarded working edit draft",
        detail: null,
        variant: "warning",
        href,
      };
    case "preflight_run":
      return {
        title: `Ran preflight on Rev #${String(meta["revision_number"] ?? "?")}`,
        detail: readMetaString(meta, "overall_status")
          ? `Status: ${readMetaString(meta, "overall_status")?.toUpperCase()} (${String(meta["error_count"] ?? 0)} errors, ${String(meta["warning_count"] ?? 0)} warnings)`
          : null,
        variant:
          meta["overall_status"] === "error"
            ? "danger"
            : meta["overall_status"] === "warning"
              ? "warning"
              : "success",
        href,
      };
    case "export_created":
      return {
        title: "Queued production export deliverables",
        detail:
          typeof meta["revision_number"] === "number"
            ? `Rev #${meta["revision_number"]} (${readMetaString(meta, "export_format") ?? "package"})`
            : readMetaString(meta, "export_format"),
        variant: "accent",
        href,
      };
    case "export_downloaded":
      return {
        title: "Downloaded export package",
        detail: null,
        variant: "success",
        href,
      };
    default:
      return {
        title: event.action.replaceAll("_", " "),
        detail: projectName ?? jobName,
        variant: "neutral",
        href,
      };
  }
}
