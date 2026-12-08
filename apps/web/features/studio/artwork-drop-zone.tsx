"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";

import { UploadIcon } from "@/components/ui/icons";
import { cn } from "@/lib/cn";
import { getUploadConfig } from "@/services/api-client";
import type { UploadConfig } from "@/types/api";

const FALLBACK_EXTS = [".png", ".jpg", ".jpeg"];

export interface ArtworkDropZoneProps {
  onFile: (file: File) => void;
  disabled?: boolean;
  /** Replaces the idle content (e.g. upload progress). */
  busyContent?: ReactNode;
  size?: "hero" | "compact";
  title?: string;
  className?: string;
}

function validate(file: File, config: UploadConfig | null): string | null {
  const exts = config?.allowed_extensions?.length ? config.allowed_extensions : FALLBACK_EXTS;
  const lower = file.name.toLowerCase();
  if (!exts.some((ext) => lower.endsWith(ext.toLowerCase()))) {
    return `That file type isn't supported yet. Use ${exts.map((e) => e.replace(".", "").toUpperCase()).join(", ")}.`;
  }
  const maxBytes = config?.max_upload_size_bytes ?? 50 * 1024 * 1024;
  if (file.size > maxBytes) {
    return `That file is larger than ${config?.max_upload_size_mb ?? 50} MB.`;
  }
  return null;
}

/** Big, friendly drop target: drag artwork in, or click to browse. */
export function ArtworkDropZone({
  onFile,
  disabled = false,
  busyContent,
  size = "hero",
  title = "Drop your artwork here",
  className,
}: ArtworkDropZoneProps) {
  const inputId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [config, setConfig] = useState<UploadConfig | null>(null);
  const dragDepth = useRef(0);

  useEffect(() => {
    let alive = true;
    getUploadConfig()
      .then((cfg) => {
        if (alive) {
          setConfig(cfg);
        }
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  function accept(file: File | undefined) {
    if (!file || disabled) {
      return;
    }
    const problem = validate(file, config);
    setError(problem);
    if (!problem) {
      onFile(file);
    }
  }

  const exts = config?.allowed_extensions?.length ? config.allowed_extensions : FALLBACK_EXTS;
  const hero = size === "hero";

  return (
    <div className={className}>
      <label
        htmlFor={inputId}
        data-dragging={dragging ? "true" : "false"}
        aria-disabled={disabled}
        onDragEnter={(e) => {
          e.preventDefault();
          dragDepth.current += 1;
          if (!disabled) {
            setDragging(true);
          }
        }}
        onDragOver={(e) => {
          e.preventDefault();
          e.dataTransfer.dropEffect = disabled ? "none" : "copy";
        }}
        onDragLeave={() => {
          dragDepth.current = Math.max(0, dragDepth.current - 1);
          if (dragDepth.current === 0) {
            setDragging(false);
          }
        }}
        onDrop={(e) => {
          e.preventDefault();
          dragDepth.current = 0;
          setDragging(false);
          accept(e.dataTransfer.files?.[0]);
        }}
        className={cn(
          "ts-dropzone flex w-full cursor-pointer flex-col items-center justify-center text-center",
          hero
            ? "min-h-[17rem] gap-4 px-6 py-10 sm:min-h-[19rem]"
            : "min-h-[12rem] gap-3 px-5 py-8",
          disabled && "cursor-default"
        )}
      >
        {busyContent ?? (
          <>
            <span
              aria-hidden="true"
              className={cn(
                "inline-flex items-center justify-center rounded-2xl bg-accent-soft text-accent-text",
                hero ? "h-14 w-14" : "h-11 w-11"
              )}
            >
              <UploadIcon className={hero ? "h-6 w-6" : "h-5 w-5"} />
            </span>
            <span className="space-y-1.5">
              <span
                className={cn(
                  "block font-semibold tracking-tight text-ink",
                  hero ? "text-xl sm:text-2xl" : "text-base"
                )}
              >
                {title}
              </span>
              <span className="block text-sm text-muted">
                or{" "}
                <span className="font-medium text-accent-text underline-offset-4 hover:underline">
                  browse your files
                </span>
                {" · "}
                {exts.map((e) => e.replace(".", "").toUpperCase()).join(", ")} up to{" "}
                {config?.max_upload_size_mb ?? 50} MB
              </span>
            </span>
          </>
        )}
        <input
          ref={inputRef}
          id={inputId}
          type="file"
          className="sr-only"
          accept={exts.join(",")}
          disabled={disabled}
          onChange={(e) => {
            accept(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
      </label>
      {error && (
        <p role="alert" className="mt-2 text-sm text-status-dangerText">
          {error}
        </p>
      )}
    </div>
  );
}
