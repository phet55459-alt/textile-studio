"use client";

import { useEffect } from "react";

const APP = "Textile Studio";

/**
 * Sets the browser tab title to "<title> · Textile Studio" for pages whose name is only known
 * on the client (a design, a collection). Static pages use route `metadata` instead. The old
 * title is not restored on unmount: Next applies the next route's metadata title itself, and
 * restoring here could overwrite it.
 */
export function useDocumentTitle(title: string | null | undefined): void {
  useEffect(() => {
    document.title = title ? `${title} · ${APP}` : APP;
  }, [title]);
}
