"use client";

import { ErrorState } from "@/components/feedback/states";
import { ButtonLink } from "@/components/ui/button";

export default function GlobalError({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <ErrorState
      title="Something went wrong"
      message="The workspace encountered an unexpected client error. You can retry loading this view or return to the overview page."
      onRetry={reset}
      retryLabel="Try again"
      actions={
        <ButtonLink href="/" variant="outline" size="sm">
          Return to overview
        </ButtonLink>
      }
    />
  );
}
