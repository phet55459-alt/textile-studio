"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  ChevronDownIcon,
  LockIcon,
  PipetteIcon,
  PlusIcon,
  TrashIcon,
  UnlockIcon,
} from "@/components/ui/icons";
import { useToast } from "@/components/ui/toast";
import { tip } from "@/components/ui/hint-layer";
import { cn } from "@/lib/cn";
import {
  ApiClientError,
  mergePaletteEntries,
  removePaletteEntry,
  updatePaletteEntry,
} from "@/services/api-client";
import type { PaletteDetail, PaletteEntryItem } from "@/types/api";

export type PickTarget = { mode: "add" } | { mode: "replace"; entryId: string };

const HEX_RE = /^#?[0-9a-f]{6}$/i;

/** Compact text-field styling shared by the ink editor controls (mirrors components/ui/input). */
const FIELD =
  "block rounded-md border bg-canvas/70 px-2.5 text-ink placeholder:text-muted/80 disabled:cursor-not-allowed disabled:bg-subtle disabled:text-muted";

function normHex(v: string): string {
  const h = v.trim().replace(/^#?/, "#").toUpperCase();
  return h;
}

function errorText(err: unknown, fallback: string): string {
  return err instanceof ApiClientError ? err.message : fallback;
}

/**
 * Set an ink to an exact colour and lock it, so later automatic refinement keeps it. The server
 * only lets an unlocked ink change colour, so a locked ink is unlocked in the same step first.
 */
export async function setInkColour(
  organizationId: string,
  paletteId: string,
  entry: Pick<PaletteEntryItem, "id" | "is_locked">,
  hex: string
): Promise<PaletteDetail> {
  if (!entry.is_locked) {
    return updatePaletteEntry(organizationId, paletteId, entry.id, {
      hex_value: hex,
      is_locked: true,
    });
  }
  await updatePaletteEntry(organizationId, paletteId, entry.id, {
    hex_value: hex,
    is_locked: false,
  });
  return updatePaletteEntry(organizationId, paletteId, entry.id, { is_locked: true });
}

function InkEditor({
  entry,
  others,
  disabled,
  picking,
  onSave,
  onColour,
  onPick,
  onMerge,
  onRemove,
}: Readonly<{
  entry: PaletteEntryItem;
  others: PaletteEntryItem[];
  disabled: boolean;
  picking: boolean;
  onSave: (patch: { display_name?: string; is_locked?: boolean }) => Promise<void>;
  onColour: (hex: string) => Promise<void>;
  onPick: () => void;
  onMerge: (targetId: string) => Promise<void>;
  onRemove: () => Promise<void>;
}>) {
  const [name, setName] = useState(entry.display_name);
  const [hex, setHex] = useState(entry.hex_value.toUpperCase());
  const [mergeTarget, setMergeTarget] = useState("");

  useEffect(() => {
    setName(entry.display_name);
    setHex(entry.hex_value.toUpperCase());
  }, [entry.display_name, entry.hex_value]);

  const hexValid = HEX_RE.test(hex);
  const hexChanged = hexValid && normHex(hex) !== entry.hex_value.toUpperCase();
  const nameChanged = name.trim().length > 0 && name.trim() !== entry.display_name;

  return (
    <div className="space-y-3 rounded-xl border border-border-subtle bg-subtle/50 p-3">
      <div className="grid grid-cols-[1fr_auto] gap-2">
        <label className="space-y-1">
          <span className="text-[11px] font-medium text-muted">Name</span>
          <input
            value={name}
            disabled={disabled}
            maxLength={64}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && nameChanged) {
                void onSave({ display_name: name.trim() });
              }
            }}
            onBlur={() => {
              if (nameChanged) void onSave({ display_name: name.trim() });
            }}
            className={cn(FIELD, "h-9 w-full border-border text-sm focus:border-accent-text")}
            aria-label="Ink name"
          />
        </label>
        <label className="space-y-1">
          <span className="text-[11px] font-medium text-muted">Colour</span>
          <span className="flex items-center gap-1.5">
            <input
              type="color"
              value={hexValid ? normHex(hex) : entry.hex_value}
              disabled={disabled}
              onChange={(e) => setHex(e.target.value.toUpperCase())}
              className="h-9 w-9 cursor-pointer rounded-md border border-border bg-surface p-0.5"
              aria-label="Choose colour"
              {...tip("Open a colour picker")}
            />
            <input
              value={hex}
              disabled={disabled}
              maxLength={7}
              spellCheck={false}
              onChange={(e) => setHex(e.target.value.toUpperCase())}
              onKeyDown={(e) => {
                if (e.key === "Enter" && hexChanged) {
                  void onColour(normHex(hex));
                }
              }}
              className={cn(
                FIELD,
                "h-9 w-24 font-mono text-sm",
                hexValid ? "border-border focus:border-accent-text" : "border-status-dangerSolid"
              )}
              aria-label="Hex colour"
              aria-invalid={!hexValid}
              {...tip("Type an exact ink colour, e.g. #8A1C2B, then press Enter")}
            />
          </span>
        </label>
      </div>
      {hexChanged && (
        <div className="flex items-center gap-2 text-xs">
          <span
            className="h-4 w-8 rounded ring-1 ring-black/10"
            style={{ backgroundColor: entry.hex_value }}
          />
          <span className="text-muted">→</span>
          <span
            className="h-4 w-8 rounded ring-1 ring-black/10"
            style={{ backgroundColor: normHex(hex) }}
          />
          <Button
            size="sm"
            variant="primary"
            className="ml-auto"
            onClick={() => void onColour(normHex(hex))}
            {...tip("Set this ink to the new colour and lock it")}
          >
            Use this colour
          </Button>
        </div>
      )}
      <div className="flex flex-wrap gap-1.5">
        <Button
          size="sm"
          variant={picking ? "primary" : "outline"}
          disabled={disabled}
          leftIcon={<PipetteIcon className="h-3.5 w-3.5" />}
          onClick={onPick}
          {...tip("Click a spot in the artwork to use its exact colour for this ink")}
        >
          {picking ? "Click the artwork…" : "Pick from artwork"}
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={disabled}
          leftIcon={
            entry.is_locked ? (
              <UnlockIcon className="h-3.5 w-3.5" />
            ) : (
              <LockIcon className="h-3.5 w-3.5" />
            )
          }
          onClick={() => void onSave({ is_locked: !entry.is_locked })}
          {...tip(
            entry.is_locked
              ? "Let automatic colour refinement adjust this ink again"
              : "Keep this exact colour; automatic refinement won't change it"
          )}
        >
          {entry.is_locked ? "Unlock colour" : "Lock colour"}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          disabled={disabled}
          leftIcon={<TrashIcon className="h-3.5 w-3.5" />}
          onClick={() => void onRemove()}
          {...tip("Delete this ink. Its areas go to the closest remaining ink.")}
        >
          Remove
        </Button>
      </div>
      {others.length > 0 && (
        <div className="flex items-center gap-2">
          <select
            value={mergeTarget}
            disabled={disabled}
            onChange={(e) => setMergeTarget(e.target.value)}
            className="ts-select min-h-[36px] min-w-0 flex-1 rounded-md border border-border bg-surface px-2 text-xs text-ink"
            aria-label="Merge into another ink"
            {...tip("Pick an ink to combine this one with: both print as one screen")}
          >
            <option value="">Merge into another ink…</option>
            {others.map((o) => (
              <option key={o.id} value={o.id}>
                {o.display_name} ({o.hex_value.toUpperCase()})
              </option>
            ))}
          </select>
          <Button
            size="sm"
            variant="outline"
            disabled={disabled || !mergeTarget}
            onClick={() => void onMerge(mergeTarget)}
            {...tip("Combine the two inks into the one you picked")}
          >
            Merge
          </Button>
        </div>
      )}
      {entry.is_locked && (
        <p className="text-[11px] leading-relaxed text-muted">
          Locked colours are used exactly as set; automatic colour refinement leaves them alone.
        </p>
      )}
    </div>
  );
}

/**
 * Run a deliberate removal or merge on an ink. The server refuses both while an ink is locked,
 * so a locked ink is unlocked first, and locked again if the action itself fails.
 */
async function withUnlocked(
  organizationId: string,
  paletteId: string,
  entry: Pick<PaletteEntryItem, "id" | "is_locked">,
  action: () => Promise<PaletteDetail>
): Promise<PaletteDetail> {
  if (!entry.is_locked) {
    return action();
  }
  await updatePaletteEntry(organizationId, paletteId, entry.id, { is_locked: false });
  try {
    return await action();
  } catch (err) {
    await updatePaletteEntry(organizationId, paletteId, entry.id, { is_locked: true }).catch(
      () => undefined
    );
    throw err;
  }
}

export function InkList({
  organizationId,
  palette,
  canEdit,
  busy,
  pickTarget,
  onRequestPick,
  onPaletteChange,
}: Readonly<{
  organizationId: string;
  palette: PaletteDetail;
  canEdit: boolean;
  busy: boolean;
  pickTarget: PickTarget | null;
  onRequestPick: (t: PickTarget | null) => void;
  onPaletteChange: (p: PaletteDetail) => void;
}>) {
  const toast = useToast();
  const [openId, setOpenId] = useState<string | null>(null);
  const [working, setWorking] = useState<string | null>(null);
  const entries = [...palette.entries].sort((a, b) => a.sort_order - b.sort_order);
  const disabled = !canEdit || busy || working !== null;

  async function run(entryId: string, fn: () => Promise<PaletteDetail>, fallback: string) {
    setWorking(entryId);
    try {
      onPaletteChange(await fn());
    } catch (err) {
      toast.error(errorText(err, fallback));
    } finally {
      setWorking(null);
    }
  }

  return (
    <div className="space-y-2">
      <ul className="space-y-1">
        {entries.map((entry) => {
          const open = openId === entry.id;
          return (
            <li
              key={entry.id}
              className={cn(
                "rounded-xl transition-colors",
                open && "bg-surface ring-1 ring-border"
              )}
            >
              <div
                className={cn(
                  "flex items-center gap-3 rounded-xl px-2 py-2 hover:bg-subtle",
                  !entry.is_selected && "opacity-55"
                )}
              >
                <button
                  type="button"
                  onClick={() => setOpenId(open ? null : entry.id)}
                  aria-expanded={open}
                  aria-label={`Edit ${entry.display_name}`}
                  {...tip("Rename, recolour, lock, merge or remove this ink", { side: "left" })}
                  className="flex min-w-0 flex-1 items-center gap-3 text-left"
                >
                  <span
                    className="ts-colour-swatch relative h-9 w-9 shrink-0 rounded-lg shadow-panel ring-1 ring-black/10"
                    style={{ backgroundColor: entry.hex_value }}
                    aria-hidden="true"
                  >
                    {entry.is_locked && (
                      <span className="absolute -bottom-1 -right-1 inline-flex h-4 w-4 items-center justify-center rounded-full bg-surface text-ink shadow-panel ring-1 ring-black/10">
                        <LockIcon className="h-2.5 w-2.5" />
                      </span>
                    )}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="ts-truncate block text-sm font-medium text-ink">
                      {entry.display_name}
                    </span>
                    <span className="flex items-center gap-2 text-xs text-muted">
                      <span className="font-mono">{entry.hex_value.toUpperCase()}</span>
                      <span>·</span>
                      <span className="tabular-nums">
                        {entry.coverage_percent < 0.1 ? "<0.1" : entry.coverage_percent.toFixed(1)}%
                      </span>
                      {entry.reference_code && (
                        <>
                          <span>·</span>
                          <span className="ts-truncate">{entry.reference_code}</span>
                        </>
                      )}
                    </span>
                  </span>
                  <ChevronDownIcon
                    className={cn(
                      "h-4 w-4 shrink-0 text-muted transition-transform",
                      open && "rotate-180"
                    )}
                  />
                </button>
                <input
                  type="checkbox"
                  className="ts-checkbox h-4 w-4"
                  checked={entry.is_selected}
                  disabled={disabled}
                  onChange={() =>
                    void run(
                      entry.id,
                      () =>
                        updatePaletteEntry(organizationId, palette.id, entry.id, {
                          is_selected: !entry.is_selected,
                        }),
                      "Couldn't update that colour."
                    )
                  }
                  aria-label={`Use ${entry.display_name} as a screen`}
                  {...tip(
                    entry.is_selected
                      ? "Printed as a screen. Untick to leave it out; its areas go to the closest remaining ink."
                      : "Left out. Tick to print this ink as its own screen."
                  )}
                />
              </div>
              {open && (
                <div className="px-2 pb-2">
                  <InkEditor
                    entry={entry}
                    others={entries.filter((e) => e.id !== entry.id)}
                    disabled={disabled}
                    picking={pickTarget?.mode === "replace" && pickTarget.entryId === entry.id}
                    onPick={() =>
                      onRequestPick(
                        pickTarget?.mode === "replace" && pickTarget.entryId === entry.id
                          ? null
                          : { mode: "replace", entryId: entry.id }
                      )
                    }
                    onSave={(patch) =>
                      run(
                        entry.id,
                        () => updatePaletteEntry(organizationId, palette.id, entry.id, patch),
                        "Couldn't save that change."
                      )
                    }
                    onColour={(hexValue) =>
                      run(
                        entry.id,
                        () => setInkColour(organizationId, palette.id, entry, hexValue),
                        "Couldn't change that colour."
                      )
                    }
                    onMerge={(targetId) =>
                      run(
                        entry.id,
                        () =>
                          withUnlocked(organizationId, palette.id, entry, () =>
                            mergePaletteEntries(organizationId, palette.id, {
                              entry_ids: [entry.id, targetId],
                              target_entry_id: targetId,
                              confirm: true,
                            })
                          ),
                        "Couldn't merge those inks."
                      ).then(() => setOpenId(null))
                    }
                    onRemove={() =>
                      run(
                        entry.id,
                        () =>
                          withUnlocked(organizationId, palette.id, entry, () =>
                            removePaletteEntry(organizationId, palette.id, entry.id)
                          ),
                        "Couldn't remove that ink."
                      ).then(() => setOpenId(null))
                    }
                  />
                </div>
              )}
            </li>
          );
        })}
      </ul>
      {canEdit && (
        <button
          type="button"
          disabled={busy}
          onClick={() => onRequestPick(pickTarget?.mode === "add" ? null : { mode: "add" })}
          {...tip("Missed a colour? Click it in the artwork to add it as a new, locked ink.", {
            side: "top",
          })}
          className={cn(
            "flex w-full items-center gap-3 rounded-xl border border-dashed px-3 py-2.5 text-left text-sm font-medium transition-colors disabled:opacity-50",
            pickTarget?.mode === "add"
              ? "border-accent bg-accent-soft text-accent-text"
              : "border-border text-ink-secondary hover:border-border-strong hover:bg-subtle"
          )}
        >
          {pickTarget?.mode === "add" ? (
            <PipetteIcon className="h-4 w-4" />
          ) : (
            <PlusIcon className="h-4 w-4" />
          )}
          {pickTarget?.mode === "add"
            ? "Click a colour in the artwork… (Esc to cancel)"
            : "Add an ink from the artwork"}
        </button>
      )}
    </div>
  );
}
