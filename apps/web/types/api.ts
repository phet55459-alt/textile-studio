/** Shared API response, auth, RBAC, and structured error types. */

export type OrgRole =
  "owner_admin" | "designer" | "prepress_operator" | "reviewer_approver" | "viewer";

export type PermissionCode =
  | "org:dashboard:view"
  | "project:view"
  | "project:create"
  | "project:update"
  | "artwork:upload"
  | "artwork:view"
  | "analysis:run"
  | "separation:generate"
  | "plate:edit"
  | "revision:save"
  | "preflight:run"
  | "revision:submit_review"
  | "review:comment"
  | "review:decide"
  | "export:create"
  | "export:download"
  | "profile:manage"
  | "member:manage"
  | "role:manage"
  | "audit:view"
  | "org:settings:manage";

export interface HealthResponse {
  status: "ok";
  service: string;
  version: string;
  environment: string;
  timestamp: string;
}

export interface ApiErrorDetail {
  code: string;
  message: string;
  request_id?: string | null;
  details?: unknown;
}

export interface ApiErrorEnvelope {
  error: ApiErrorDetail;
}

export interface UserProfile {
  id: string;
  email: string;
  full_name: string;
  auth_provider: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface MembershipSummary {
  membership_id: string;
  organization_id: string;
  organization_name: string;
  organization_slug: string;
  organization_status: string;
  role_key: OrgRole;
  role_name: string;
  status: string;
  permissions: PermissionCode[];
}

export interface CurrentUserResponse {
  user: UserProfile;
  active_organization_id: string | null;
  active_organization: MembershipSummary | null;
  memberships: MembershipSummary[];
  allow_self_registration: boolean;
}

export interface AuthActionResponse {
  authenticated: boolean;
  session_expires_at: string;
  me: CurrentUserResponse;
}

export interface RegisterResponse {
  authenticated: boolean;
  requires_email_confirmation: boolean;
  message: string;
  me: CurrentUserResponse | null;
}

export interface ResendConfirmationResponse {
  sent: boolean;
  message: string;
}

export interface AuthPublicConfig {
  auth_provider: string;
  allow_self_registration: boolean;
}

export interface OrganizationDetail {
  id: string;
  name: string;
  slug: string;
  status: string;
  settings_json: {
    allow_self_approval?: boolean;
    ai_training_opt_in?: boolean;
    default_timezone?: string;
    workspace_notes?: string | null;
  };
  created_at: string;
  updated_at: string;
}

export interface WorkspaceOverview {
  organization: OrganizationDetail;
  role_key: OrgRole;
  permissions: PermissionCode[];
  member_count: number | null;
  recent_audit_count: number | null;
  notes: Record<string, string>;
}

export interface OrganizationMemberDetail {
  membership_id: string;
  user_id: string;
  email: string;
  full_name: string;
  role_key: OrgRole;
  role_name: string;
  status: string;
  created_at: string;
}

export interface InvitationSummary {
  id: string;
  organization_id: string;
  email: string;
  role_key: OrgRole;
  role_name: string;
  status: string;
  expires_at: string;
  created_at: string;
}

export interface InvitationCreateResponse {
  invitation: InvitationSummary;
  delivery_channel: string;
  dev_accept_token: string | null;
}

export interface InvitationPreview {
  organization_name: string;
  email: string;
  role_name: string;
  status: string;
  expires_at: string;
}

export interface AuditEventItem {
  id: string;
  organization_id: string;
  actor_user_id: string | null;
  actor_name?: string | null;
  actor_email?: string | null;
  actor_type: string;
  action: string;
  entity_type: string;
  entity_id: string | null;
  outcome: string;
  request_id: string | null;
  metadata_json: Record<string, unknown>;
  created_at: string;
}

export interface PaginatedAuditEvents {
  items: AuditEventItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  available_actions: string[];
  available_entity_types: string[];
}

export type ProjectStatus = "active" | "archived";

export type WorkflowType = "colour_layers" | "spot_channels" | "production_profile";

export type JobStatus =
  "draft" | "processing" | "needs_review" | "approved" | "exported" | "archived";

export type ProjectSortOption =
  | "updated_desc"
  | "updated_asc"
  | "name_asc"
  | "name_desc"
  | "created_desc"
  | "created_asc"
  | "job_count_desc";

export type JobSortOption =
  "updated_desc" | "updated_asc" | "name_asc" | "name_desc" | "created_desc" | "status_asc";

export interface UserSummary {
  id: string;
  full_name: string;
  email: string;
}

export interface AssigneeOption {
  user_id: string;
  full_name: string;
  email: string;
  role_key: OrgRole;
  role_name: string;
}

export interface ProjectSummary {
  id: string;
  organization_id: string;
  name: string;
  customer_reference: string | null;
  description: string | null;
  status: ProjectStatus;
  created_by_id: string | null;
  created_by: UserSummary | null;
  job_count: number;
  active_job_count: number;
  needs_review_count: number;
  approved_or_exported_count: number;
  last_job_activity_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface PaginatedProjects {
  items: ProjectSummary[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export type PreviewStatus = "pending" | "ready" | "failed" | "not_applicable";

export interface ArtworkAssetItem {
  id: string;
  organization_id: string;
  job_id: string;
  asset_type: string;
  original_filename: string;
  mime_type: string;
  file_size_bytes: number;
  width: number | null;
  height: number | null;
  pixel_count: number | null;
  colour_mode: string | null;
  has_alpha: boolean | null;
  embedded_dpi_x: number | null;
  embedded_dpi_y: number | null;
  embedded_metadata?: Record<string, unknown>;
  detected_unique_colours?: number | null;
  checksum_sha256: string;
  is_immutable: boolean;
  preview_asset_id: string | null;
  preview_status: PreviewStatus;
  preview_error: string | null;
  is_active: boolean;
  created_by_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface UploadConfig {
  allowed_formats: string[];
  allowed_extensions: string[];
  max_upload_size_mb: number;
  max_upload_size_bytes: number;
  max_image_pixels: number;
  max_image_dimension_px: number;
  thumbnail_max_size_px: number;
  limits_provisional: boolean;
}

/** How far a design has got in the Studio flow (independent of the review status). */
export type JobProgress = "new" | "colours_confirmed" | "screens_ready" | "exported";

export interface JobSummary {
  id: string;
  organization_id: string;
  project_id: string;
  project_name: string;
  project_status: ProjectStatus;
  name: string;
  customer_reference: string | null;
  workflow_type: WorkflowType;
  status: JobStatus;
  notes: string | null;
  source_asset_id: string | null;
  current_revision_id: string | null;
  created_by_id: string | null;
  assigned_to_id: string | null;
  created_by: UserSummary | null;
  assigned_to: UserSummary | null;
  asset_count: number;
  allowed_next_statuses: JobStatus[];
  /** Studio progress; null on endpoints that don't compute it. */
  progress?: JobProgress | null;
  created_at: string;
  updated_at: string;
}

export interface JobDetail extends JobSummary {
  source_asset: ArtworkAssetItem | null;
  assets: ArtworkAssetItem[];
  preserved_source_assets: ArtworkAssetItem[];
}

export interface ProjectDetail extends ProjectSummary {
  jobs: JobSummary[];
}

export interface PaginatedJobs {
  items: JobSummary[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface ActivityEventItem {
  id: string;
  organization_id: string;
  actor_user_id: string | null;
  actor_name: string | null;
  actor_email: string | null;
  actor_type: string;
  action: string;
  entity_type: string;
  entity_id: string | null;
  outcome: string;
  metadata_json: Record<string, unknown>;
  created_at: string;
}

export interface DashboardStatusCounts {
  total_projects: number;
  active_projects: number;
  archived_projects: number;
  total_jobs: number;
  jobs_by_status: Record<string, number>;
}

export interface DashboardSummary {
  counts: DashboardStatusCounts;
  recent_projects: ProjectSummary[];
  recent_jobs: JobSummary[];
  awaiting_review_jobs: JobSummary[];
  recent_activity: ActivityEventItem[];
}

export type AnalysisMode = "exact" | "quantized";

export type ExtractionStrategy = "auto" | "spot_graphic" | "photographic";

export type PlateViewMode =
  "overlay" | "film_positive" | "cutout_color" | "underbase_film" | "error_heatmap";

export type ProcessingStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

export interface AnalysisConfig {
  max_exact_colours: number;
  default_target_colours: number;
  min_target_colours: number;
  max_target_colours: number;
  default_ignore_transparent: boolean;
  alpha_threshold: number;
}

export interface ProcessingRunItem {
  id: string;
  organization_id: string;
  job_id: string;
  revision_id: string | null;
  source_asset_id: string | null;
  task_type: string;
  status: ProcessingStatus;
  algorithm_name: string;
  algorithm_version: string;
  settings_json: Record<string, unknown>;
  progress_percent: number | null;
  progress_stage: string | null;
  retry_count: number;
  error_code: string | null;
  error_message: string | null;
  created_by_id: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface PaletteEntryItem {
  id: string;
  organization_id: string;
  palette_id: string;
  entry_key: string;
  display_name: string;
  hex_value: string;
  rgb_r: number;
  rgb_g: number;
  rgb_b: number;
  pixel_count: number;
  coverage_percent: number;
  origin_mode: AnalysisMode;
  is_selected: boolean;
  is_locked: boolean;
  sort_order: number;
  hue_family?: string | null;
  cmyk?: number[] | null;
  lab_l?: number | null;
  lab_a?: number | null;
  lab_b?: number | null;
  lch_c?: number | null;
  lch_h?: number | null;
  reference_code?: string | null;
  reference_name?: string | null;
  reference_delta_e?: number | null;
  created_at: string;
  updated_at: string;
}

export interface PixelSampleItem {
  pixel_x: number;
  pixel_y: number;
  image_width: number;
  image_height: number;
  hex_value: string;
  rgb_r: number;
  rgb_g: number;
  rgb_b: number;
  cmyk?: number[] | null;
  alpha: number;
  suggested_name: string;
  hue_family: string;
  lab_l: number;
  lab_a: number;
  lab_b: number;
  lch_c?: number | null;
  lch_h?: number | null;
  reference_code?: string | null;
  reference_name?: string | null;
  reference_delta_e?: number | null;
  loupe_grid?: string[][];
  nearest_swatch_id: string | null;
  nearest_swatch_key: string | null;
  nearest_swatch_name: string | null;
  nearest_swatch_hex: string | null;
  nearest_delta_e: number | null;
}

export interface PlateMetricItem {
  plate_index: number;
  swatch_id: string;
  entry_key: string;
  display_name: string;
  hex_value: string;
  rgb_r: number;
  rgb_g: number;
  rgb_b: number;
  cmyk: number[];
  hue_family: string;
  reference_code: string;
  reference_name: string;
  reference_delta_e: number;
  is_selected: boolean;
  pixel_count: number;
  coverage_percent: number;
  island_count: number;
  speckle_count: number;
  bounding_box: number[] | null;
}

export interface QualityIssueItem {
  code: string;
  severity: "info" | "warning" | "error";
  message: string;
  recommendation?: string | null;
}

export interface CompositeValidationItem {
  is_valid: boolean;
  quality_status: "passed" | "warning" | "failed";
  active_plate_count: number;
  expected_plate_count: number | null;
  opaque_source_pixels: number;
  covered_opaque_pixels: number;
  missing_opaque_pixels: number;
  unexpected_transparent_holes: number;
  unexpected_composite_colors: number;
  invalid_alpha_pixels: number;
  plate_composite_desync_pixels: number;
  total_speckle_count: number;
  excessive_speckles: boolean;
  fractured_plate_count: number;
  mean_delta_e: number;
  p95_delta_e: number;
  max_delta_e: number;
  coverage_within_tolerance_percent: number;
  recommended_target_colours?: number | null;
  issues: QualityIssueItem[];
}

export interface PalettePlateInventoryItem {
  image_width: number;
  image_height: number;
  preview_width: number;
  preview_height: number;
  analyzed_pixels: number;
  underbase_pixel_count: number;
  underbase_coverage_percent: number;
  plates: PlateMetricItem[];
  mean_delta_e?: number;
  p95_delta_e?: number;
  coverage_within_tolerance_percent?: number;
  worst_hotspot_x_norm?: number | null;
  worst_hotspot_y_norm?: number | null;
  worst_hotspot_hex?: string | null;
  worst_hotspot_delta_e?: number | null;
  validation?: CompositeValidationItem | null;
}

export interface PaletteDetail {
  id: string;
  organization_id: string;
  job_id: string;
  revision_id: string | null;
  processing_run_id: string | null;
  source_asset_id: string | null;
  name: string;
  analysis_mode: AnalysisMode;
  algorithm_name: string;
  algorithm_version: string;
  settings_json: Record<string, unknown>;
  source_checksum_sha256: string | null;
  target_colour_count: number | null;
  ignore_transparent: boolean;
  total_pixels: number;
  analyzed_pixels: number;
  transparent_pixels: number;
  unique_colour_count: number;
  is_confirmed: boolean;
  confirmed_at: string | null;
  confirmed_by_id: string | null;
  entries: PaletteEntryItem[];
  quality_status?: "passed" | "warning" | "failed";
  mean_delta_e?: number;
  p95_delta_e?: number;
  coverage_within_tolerance_percent?: number;
  recommended_target_colours?: number | null;
  quality_warnings?: string[];
  created_at: string;
  updated_at: string;
}

export interface JobAnalysisState {
  job_id: string;
  source_asset: ArtworkAssetItem | null;
  detected_unique_colours: number | null;
  exceeds_exact_limit: boolean;
  latest_run: ProcessingRunItem | null;
  recent_runs: ProcessingRunItem[];
  latest_palette: PaletteDetail | null;
  palettes: PaletteDetail[];
  config: AnalysisConfig;
}

export type SeparationMatchingRule = "exact_rgb" | "nearest_cielab";
export type MaskRepresentation = "binary" | "grayscale";

export interface SeparationConfig {
  matching_rules: SeparationMatchingRule[];
  default_alpha_threshold: number;
  max_image_pixels: number;
  max_image_dimension_px: number;
  supported_mask_representation: MaskRepresentation;
  supported_mask_representations?: MaskRepresentation[];
  supported_min_speckle_px?: number[];
  default_min_speckle_px?: number;
  limits_provisional: boolean;
  max_brush_size_px?: number;
  max_morph_radius_px?: number;
  supported_processing_scales?: ("auto" | 1 | 2 | 3 | 4)[];
  max_working_megapixels?: number;
  enable_production_sensitive_ops?: boolean;
  snapshot_interval?: number;
}

export interface RevisionItem {
  id: string;
  organization_id: string;
  job_id: string;
  revision_number: number;
  parent_revision_id: string | null;
  source_asset_id: string | null;
  source_checksum_sha256: string | null;
  status: "draft" | "needs_review" | "approved" | "changes_requested" | "archived";
  algorithm_name: string | null;
  algorithm_version: string | null;
  settings_json: Record<string, unknown>;
  notes: string | null;
  is_locked: boolean;
  created_by_id: string | null;
  approved_by_id: string | null;
  approved_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface SeparationPlateItem {
  id: string;
  organization_id: string;
  separation_set_id: string;
  palette_entry_id: string | null;
  mask_asset_id: string | null;
  name: string;
  colour_hex: string;
  rgb_r: number;
  rgb_g: number;
  rgb_b: number;
  canvas_width: number;
  canvas_height: number;
  origin_x: number;
  origin_y: number;
  is_visible: boolean;
  sort_order: number;
  swatch_metadata_json: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface SeparationSetSummary {
  id: string;
  organization_id: string;
  job_id: string;
  revision_id: string;
  revision_number: number | null;
  revision_status: string | null;
  palette_id: string | null;
  processing_run_id: string | null;
  composite_preview_asset_id: string | null;
  canvas_width: number;
  canvas_height: number;
  origin_x: number;
  origin_y: number;
  mask_representation: "binary" | "grayscale";
  algorithm_name: string;
  algorithm_version: string;
  settings_json: Record<string, unknown>;
  plate_count: number;
  visible_plate_count: number;
  is_working_draft?: boolean;
  is_baseline?: boolean;
  has_unsaved_edits?: boolean;
  unsaved_edit_count?: number;
  can_undo?: boolean;
  can_redo?: boolean;
  baseline_revision_id?: string | null;
  validation_summary?: CompositeValidationItem | null;
  created_at: string;
  updated_at: string;
}

export interface SeparationSetDetail extends SeparationSetSummary {
  plates: SeparationPlateItem[];
}

export interface JobSeparationState {
  job_id: string;
  source_asset: ArtworkAssetItem | null;
  confirmed_palette_id: string | null;
  confirmed_palette_analysis_mode?: AnalysisMode | null;
  latest_run: ProcessingRunItem | null;
  recent_runs: ProcessingRunItem[];
  active_separation_set: SeparationSetDetail | null;
  separation_sets: SeparationSetSummary[];
  revisions: RevisionItem[];
  config: SeparationConfig;
}

export type EditOperationType =
  | "brush"
  | "erase"
  | "fill"
  | "select_region"
  | "merge_plates"
  | "split_plate"
  | "recolour_region"
  | "rename_plate"
  | "update_swatch"
  | "visibility_change"
  | "morphology"
  | "lasso"
  | "cleanup"
  | "smooth";

export interface EditOperationItem {
  id: string;
  organization_id: string;
  revision_id: string;
  plate_id: string | null;
  operation_type: EditOperationType;
  sequence_number: number;
  is_undone: boolean;
  parameters_json: Record<string, unknown>;
  snapshot_asset_id: string | null;
  created_by_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface SelectRegionResponse {
  matched: boolean;
  plate_id: string;
  seed_x: number;
  seed_y: number;
  connectivity: 4 | 8;
  pixel_count: number;
  bounding_box: {
    x: number;
    y: number;
    width: number;
    height: number;
  } | null;
  preview_png_base64: string | null;
  reason: string | null;
}

export interface MorphologyPreviewResponse {
  plate_id: string;
  operation: "dilate" | "erode" | "open" | "close";
  radius_px: number;
  pixel_count: number;
  coverage_percent: number;
  preview_png_base64: string;
}

export interface EditHistoryState {
  separation_set: SeparationSetDetail;
  operations: EditOperationItem[];
  can_undo: boolean;
  can_redo: boolean;
  has_unsaved_edits: boolean;
  unsaved_edit_count: number;
  active_sequence_number: number;
  is_working_draft: boolean;
  is_baseline: boolean;
  baseline_revision_id: string | null;
}

export interface PlateEditApplyPayload {
  plate_id?: string | null;
  operation_type:
    | "brush"
    | "erase"
    | "fill"
    | "recolour_region"
    | "merge_plates"
    | "split_plate"
    | "rename_plate"
    | "update_swatch"
    | "morphology"
    | "lasso"
    | "cleanup"
    | "smooth";
  parameters: Record<string, unknown>;
}

export type PreflightStatus = "pass" | "warning" | "error";

export interface PreflightCheckItem {
  check_id: string;
  status: PreflightStatus;
  message: string;
  plate_id: string | null;
  affected_asset: string | null;
  recommended_action: string | null;
  blocks_export: boolean;
}

export interface PreflightReportItem {
  id: string;
  organization_id: string;
  job_id: string;
  revision_id: string;
  revision_number: number | null;
  processing_run_id: string | null;
  overall_status: PreflightStatus;
  error_count: number;
  warning_count: number;
  has_blocking_errors: boolean;
  checks_json: Record<string, unknown>;
  checks: PreflightCheckItem[];
  disclaimer: string;
  report_asset_id: string | null;
  created_by_id: string | null;
  created_at: string;
  updated_at: string;
}

export type ExportFormat =
  | "png_plates"
  | "tiff_plates"
  | "psd_layered"
  | "psd_multichannel"
  | "zip_bundle"
  | "json_manifest"
  | "csv_manifest"
  | "composite_preview";

export interface ExportFormatCapabilityItem {
  format_key: string;
  label: string;
  description: string;
  enabled: boolean;
  disabled_reason: string | null;
}

export interface ExportRecordItem {
  id: string;
  organization_id: string;
  job_id: string;
  revision_id: string;
  revision_number: number | null;
  preflight_report_id: string | null;
  processing_run_id: string | null;
  export_format: ExportFormat;
  status: ProcessingStatus;
  package_asset_id: string | null;
  manifest_asset_id: string | null;
  algorithm_version: string | null;
  settings_json: Record<string, unknown>;
  warning_acknowledged: boolean;
  created_by_id: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
  progress_percent: number | null;
  progress_stage: string | null;
  error_code: string | null;
  error_message: string | null;
  retry_count: number;
  primary_filename: string | null;
  mime_type: string | null;
  file_size_bytes: number | null;
  checksum_sha256: string | null;
  deliverable_files_count: number | null;
  manifest_summary: Record<string, unknown> | null;
  download_available: boolean;
  retryable: boolean;
}

export interface ExportDownloadLinkItem {
  export_id: string;
  download_url: string;
  filename: string;
  mime_type: string;
  file_size_bytes: number;
  checksum_sha256: string;
  expires_at: string;
  expires_in_seconds: number;
}

export interface JobExportState {
  job_id: string;
  current_revision_id: string | null;
  revisions: RevisionItem[];
  active_separation_set_id: string | null;
  has_unsaved_editor_changes: boolean;
  is_working_draft: boolean;
  latest_preflight: PreflightReportItem | null;
  preflight_reports: PreflightReportItem[];
  capabilities: ExportFormatCapabilityItem[];
  exports: ExportRecordItem[];
  resolution_inputs?: ExportResolutionInputs | null;
}

/** What decides an export's pixel size (see `features/studio/export-resolution.ts`). */
export interface ExportResolutionInputs {
  revision_id: string;
  canvas_width: number;
  canvas_height: number;
  source_pixel_scale: number;
  embedded_dpi_x: number | null;
  embedded_dpi_y: number | null;
  assumed_source_dpi: number;
  max_output_megapixels: number;
  max_output_bytes?: number;
  worker_memory_mb?: number;
  psd_max_dimension_px?: number;
  export_enable_psb?: boolean;
  default_output_dpi: number;
}

export interface ExportSizeEstimate {
  output_dpi: number | null;
  native_resolution: boolean;
  source_dpi_override: number | null;
  output_width: number;
  output_height: number;
  output_dpi_x: number;
  output_dpi_y: number;
  megapixels: number;
  estimated_peak_ram_mb: number;
  estimated_file_bytes: number;
  fits_psd_v1: boolean;
  allowed: boolean;
  error_code: string | null;
  blocking_reason: string | null;
  recommendation: string | null;
}

export interface ExportSizePreview {
  revision_id: string;
  plate_count: number;
  export_format: ExportFormat;
  source_dpi_override: number | null;
  estimates: ExportSizeEstimate[];
}

export interface CreateExportPayload {
  revision_id: string;
  export_format: ExportFormat;
  preflight_report_id?: string | null;
  settings_json?: Record<string, unknown>;
  warning_acknowledged?: boolean;
  include_png_plates?: boolean;
  include_composite?: boolean;
  include_psd_layered?: boolean;
  psd_include_background?: boolean;
  /** Layered PSD also carries one named spot channel per ink (print-ready). */
  psd_spot_channels?: boolean;
  include_psd_multichannel?: boolean;
  psd_spot_solidity?: number;
  psd_spot_channel_mode?: "multichannel" | "rgb_plus_spot";
  /** PSD layers get smooth (anti-aliased) edges for viewing; spot channels stay exact. */
  psd_soft_layer_edges?: boolean;
  include_tiff_screens?: boolean;
  tiff_compression?: "group4" | "lzw" | "none";
  tiff_polarity?: "ink_black" | "ink_white";
  trap_px?: number;
  output_dpi?: number | null;
  native_resolution?: boolean;
  source_dpi_override?: number | null;
  include_json_manifest?: boolean;
  include_csv_manifest?: boolean;
  include_zip_bundle?: boolean;
  idempotency_key?: string | null;
}

export type RevisionStatus = "draft" | "in_review" | "approved" | "rejected" | "archived";

export interface RevisionPaletteSummary {
  id: string;
  name: string;
  analysis_mode: string;
  is_confirmed: boolean;
  colour_count: number;
  algorithm_version: string;
}

export interface RevisionHistoryItem {
  id: string;
  organization_id: string;
  job_id: string;
  revision_number: number;
  parent_revision_id: string | null;
  source_asset_id: string | null;
  source_filename: string | null;
  source_checksum_sha256: string | null;
  palette_id: string | null;
  separation_set_id: string | null;
  status: RevisionStatus;
  algorithm_name: string | null;
  algorithm_version: string | null;
  settings_json: Record<string, unknown>;
  change_type: string;
  change_summary: string;
  notes: string | null;
  is_locked: boolean;
  is_current: boolean;
  is_latest: boolean;
  is_working_draft: boolean;
  has_unsaved_edits: boolean;
  can_restore: boolean;
  created_by: UserSummary | null;
  approved_by: UserSummary | null;
  approved_at: string | null;
  plate_count: number;
  edit_operation_count: number;
  preflight_count: number;
  latest_preflight_status: PreflightStatus | null;
  export_count: number;
  latest_export_format: ExportFormat | null;
  latest_export_status: ProcessingStatus | null;
  created_at: string;
  updated_at: string;
}

export interface RevisionDetailResponse {
  revision: RevisionHistoryItem;
  source_asset: ArtworkAssetItem | null;
  palette: RevisionPaletteSummary | null;
  separation_set_id: string | null;
  canvas_width: number | null;
  canvas_height: number | null;
  plates: SeparationPlateItem[];
  edit_operations: EditOperationItem[];
  preflight_reports: PreflightReportItem[];
  exports: ExportRecordItem[];
  activity_events: ActivityEventItem[];
}

export interface JobRevisionsState {
  job_id: string;
  current_revision_id: string | null;
  latest_revision_id: string | null;
  has_working_draft: boolean;
  revisions: RevisionHistoryItem[];
}

export interface RevisionRestorePayload {
  notes?: string | null;
}

export interface RevisionRestoreResponse {
  restored_revision: RevisionHistoryItem;
  source_revision_id: string;
  source_revision_number: number;
  revisions_state: JobRevisionsState;
}
