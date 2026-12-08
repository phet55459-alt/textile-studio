import {
  createJobInProject,
  createProject,
  listProjects,
  startJobAnalysis,
  uploadArtworkWithProgress,
} from "@/services/api-client";

/** Collection that holds designs started straight from the Studio drop zone. */
export const DEFAULT_COLLECTION_NAME = "My Designs";

export type QuickCreateStage = "preparing" | "uploading" | "analysing";

/** "paisley_border-v2.jpg" -> "Paisley border v2" */
export function designNameFromFile(filename: string): string {
  const base = filename.replace(/\.[^.]+$/, "");
  const words = base
    .replace(/[_\-.]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (!words) {
    return "Untitled design";
  }
  const name = words.charAt(0).toUpperCase() + words.slice(1);
  return name.length > 120 ? name.slice(0, 120).trimEnd() : name;
}

/** Find (or create once) the default collection, so a design never needs a project first. */
export async function ensureDefaultCollection(organizationId: string): Promise<string> {
  const found = await listProjects(organizationId, {
    q: DEFAULT_COLLECTION_NAME,
    page_size: 50,
  });
  const hit = found.items.find(
    (p) => p.name === DEFAULT_COLLECTION_NAME && p.status !== "archived"
  );
  if (hit) {
    return hit.id;
  }
  const created = await createProject(organizationId, {
    name: DEFAULT_COLLECTION_NAME,
    description: "Designs added from the Studio.",
  });
  return created.id;
}

export interface CreateDesignOptions {
  organizationId: string;
  file: File;
  collectionId?: string | null;
  onStage?: (stage: QuickCreateStage) => void;
  onProgress?: (percent: number | null) => void;
  signal?: AbortSignal;
}

/**
 * One step from a file to a design: put it in a collection, create the design, upload the
 * artwork and start automatic colour detection. Returns the new design (job) id.
 */
export async function createDesignFromFile({
  organizationId,
  file,
  collectionId,
  onStage,
  onProgress,
  signal,
}: CreateDesignOptions): Promise<string> {
  onStage?.("preparing");
  const projectId = collectionId ?? (await ensureDefaultCollection(organizationId));
  const job = await createJobInProject(organizationId, projectId, {
    name: designNameFromFile(file.name),
  });
  onStage?.("uploading");
  await uploadArtworkWithProgress({
    organizationId,
    jobId: job.id,
    file,
    onProgress,
    signal,
  });
  onStage?.("analysing");
  try {
    await startJobAnalysis(organizationId, job.id, {
      mode: "quantized",
      auto_colour_count: true,
      target_colour_count: null,
    });
  } catch {
    // The design page offers "Find colours" again if this did not start.
  }
  return job.id;
}
