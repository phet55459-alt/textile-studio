"use client";

import { ProtectedGate } from "@/components/protected-gate";
import { AuditLogPanel } from "@/features/settings/audit-log-panel";

export default function AuditSettingsPage() {
  return (
    <ProtectedGate requiredPermission="audit:view">
      <AuditLogPanel />
    </ProtectedGate>
  );
}
