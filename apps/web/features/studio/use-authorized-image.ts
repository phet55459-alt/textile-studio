"use client";

import { useEffect, useRef, useState } from "react";

import { fetchAuthorizedAssetBlobUrl } from "@/services/api-client";

export interface AuthorizedImageState {
  src: string | null;
  loading: boolean;
  error: string | null;
}

/**
 * Load a private image (artwork preview, screen mask, composite) with the session cookie and
 * expose it as an object URL that is revoked when the URL changes or the component unmounts.
 *
 * With `keepPrevious`, the last image stays on screen until its replacement has loaded, so an
 * edited screen swaps in place instead of blinking out while the new mask downloads.
 */
export function useAuthorizedImage(
  url: string | null,
  options?: Readonly<{ keepPrevious?: boolean }>
): AuthorizedImageState {
  const keepPrevious = Boolean(options?.keepPrevious);
  const [state, setState] = useState<AuthorizedImageState>({
    src: null,
    loading: Boolean(url),
    error: null,
  });
  const shownRef = useRef<string | null>(null);

  useEffect(() => {
    if (!url) {
      setState({ src: null, loading: false, error: null });
      return;
    }
    const controller = new AbortController();
    let created: string | null = null;
    setState((prev) =>
      keepPrevious && prev.src
        ? { ...prev, loading: true, error: null }
        : { src: null, loading: true, error: null }
    );
    fetchAuthorizedAssetBlobUrl(url, controller.signal)
      .then((blobUrl) => {
        created = blobUrl;
        const previous = shownRef.current;
        shownRef.current = blobUrl;
        setState({ src: blobUrl, loading: false, error: null });
        if (keepPrevious && previous && previous !== blobUrl) {
          // the old image is no longer referenced once React commits the new src
          setTimeout(() => URL.revokeObjectURL(previous), 1000);
        }
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        setState((prev) => ({
          src: keepPrevious ? prev.src : null,
          loading: false,
          error: err instanceof Error ? err.message : "Image unavailable",
        }));
      });
    return () => {
      controller.abort();
      if (created && !keepPrevious) {
        URL.revokeObjectURL(created);
      }
    };
  }, [keepPrevious, url]);

  useEffect(
    () => () => {
      if (keepPrevious && shownRef.current) {
        URL.revokeObjectURL(shownRef.current);
        shownRef.current = null;
      }
    },
    [keepPrevious]
  );

  return state;
}
