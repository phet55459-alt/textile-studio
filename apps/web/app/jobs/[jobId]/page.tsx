"use client";

import { useParams } from "next/navigation";

import { ProtectedGate } from "@/components/protected-gate";
import { DesignWorkspace } from "@/features/studio/design-workspace";

export default function JobDetailPage() {
  const params = useParams<{ jobId: string }>();
  const jobId = typeof params.jobId === "string" ? params.jobId : "";
  return (
    <ProtectedGate requiredPermission="project:view">
      <DesignWorkspace jobId={jobId} />
    </ProtectedGate>
  );
}
