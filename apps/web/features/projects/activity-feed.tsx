import Link from "next/link";

import { EmptyState } from "@/components/feedback/states";
import { Badge } from "@/components/ui/badge";
import { ClockIcon } from "@/components/ui/icons";
import { describeActivityEvent, formatTimestamp } from "@/features/projects/formatters";
import type { ActivityEventItem } from "@/types/api";

export interface ActivityTimelineProps {
  events: readonly ActivityEventItem[];
  emptyTitle?: string;
  emptyDescription?: string;
  showLinks?: boolean;
}

/** Accessible chronological feed of project and job changes backed by immutable audit events. */
export function ActivityTimeline({
  events,
  emptyTitle = "No activity recorded yet",
  emptyDescription = "Creates, edits, status transitions, and archive updates appear here automatically.",
  showLinks = true,
}: ActivityTimelineProps) {
  if (events.length === 0) {
    return (
      <EmptyState
        icon={<ClockIcon className="h-4 w-4" />}
        title={emptyTitle}
        description={emptyDescription}
      />
    );
  }

  return (
    <ol className="divide-y divide-border-subtle">
      {events.map((event) => {
        const summary = describeActivityEvent(event);
        const actorLabel = event.actor_name ?? event.actor_email ?? "Workspace system";
        return (
          <li
            key={event.id}
            className="flex flex-wrap items-start justify-between gap-3 py-3 first:pt-0 last:pb-0"
          >
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={summary.variant} dot>
                  {event.action.replaceAll("_", " ")}
                </Badge>
                {showLinks && summary.href ? (
                  <Link
                    href={summary.href}
                    className="text-sm font-medium text-ink underline-offset-4 hover:text-accent-text hover:underline"
                  >
                    {summary.title}
                  </Link>
                ) : (
                  <p className="text-sm font-medium text-ink">{summary.title}</p>
                )}
              </div>
              <p className="mt-1 text-xs text-muted">
                <span>By {actorLabel}</span>
                {summary.detail ? <span> · {summary.detail}</span> : null}
              </p>
            </div>
            <time dateTime={event.created_at} className="shrink-0 font-mono text-xs text-muted">
              {formatTimestamp(event.created_at)}
            </time>
          </li>
        );
      })}
    </ol>
  );
}
