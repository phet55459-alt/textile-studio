"use client";

import { useEffect, useId, useRef, useState, type FormEvent } from "react";

import { ErrorState } from "@/components/feedback/states";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input, Textarea } from "@/components/ui/input";
import { Select, type SelectOption } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";
import {
  ApiClientError,
  createJobInProject,
  listAssignees,
  updateJob,
} from "@/services/api-client";
import type { AssigneeOption, JobDetail, JobSummary, WorkflowType } from "@/types/api";

const WORKFLOW_OPTIONS: readonly SelectOption[] = [
  { value: "colour_layers", label: "Colour Layers" },
  { value: "spot_channels", label: "Spot Channels" },
  { value: "production_profile", label: "Production Profile" },
];

export interface JobFormDialogProps {
  open: boolean;
  onClose: () => void;
  organizationId: string;
  projectId: string;
  job?: JobSummary | null;
  onSaved: (job: JobDetail) => void;
}

/** Accessible create/edit modal dialog for production jobs within a project. */
export function JobFormDialog({
  open,
  onClose,
  organizationId,
  projectId,
  job = null,
  onSaved,
}: JobFormDialogProps) {
  const isEditing = job !== null;
  const toast = useToast();
  const headingId = useId();
  const formId = useId();
  const nameRef = useRef<HTMLInputElement>(null);

  const [name, setName] = useState("");
  const [customerRef, setCustomerRef] = useState("");
  const [workflowType, setWorkflowType] = useState<WorkflowType>("colour_layers");
  const [assignedToId, setAssignedToId] = useState<string>("");
  const [notes, setNotes] = useState("");
  const [assignees, setAssignees] = useState<AssigneeOption[]>([]);
  const [nameError, setNameError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open) {
      return;
    }
    setName(job?.name ?? "");
    setCustomerRef(job?.customer_reference ?? "");
    setWorkflowType(job?.workflow_type ?? "colour_layers");
    setAssignedToId(job?.assigned_to_id ?? "");
    setNotes(job?.notes ?? "");
    setNameError(null);
    setSubmitError(null);
    setSubmitting(false);

    let cancelled = false;
    void listAssignees(organizationId)
      .then((members) => {
        if (!cancelled) {
          setAssignees(members);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setAssignees([]);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [job, open, organizationId]);

  const assigneeOptions: SelectOption[] = [
    { value: "", label: "Unassigned" },
    ...assignees.map((member) => ({
      value: member.user_id,
      label: `${member.full_name} (${member.role_name})`,
    })),
  ];

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const cleanedName = name.trim();
    if (!cleanedName) {
      setNameError("Enter a job name.");
      nameRef.current?.focus();
      return;
    }

    setNameError(null);
    setSubmitError(null);
    setSubmitting(true);
    try {
      const payload = {
        name: cleanedName,
        customer_reference: customerRef.trim() || null,
        workflow_type: workflowType,
        assigned_to_id: assignedToId || null,
        notes: notes.trim() || null,
      };
      const saved = isEditing
        ? await updateJob(organizationId, job.id, payload)
        : await createJobInProject(organizationId, projectId, payload);

      toast.success(isEditing ? `Updated job "${saved.name}".` : `Created job "${saved.name}".`);
      onSaved(saved);
      onClose();
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Unable to save job. Please retry.";
      setSubmitError(msg);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      dismissible={!submitting}
      title={<span id={headingId}>{isEditing ? "Edit job" : "New production job"}</span>}
      description={
        isEditing
          ? "Update workflow profile, operator assignment, or prepress notes."
          : "Initialize a draft production job with Revision 1 ready for upcoming artwork upload."
      }
    >
      <form
        id={formId}
        noValidate
        aria-labelledby={headingId}
        onSubmit={handleSubmit}
        className="space-y-4"
      >
        {submitError && <ErrorState compact message={submitError} />}

        <Input
          ref={nameRef}
          name="name"
          label="Job name"
          placeholder="e.g. Emerald Paisley Scarf 90x90"
          maxLength={200}
          required
          value={name}
          error={nameError}
          onChange={(e) => {
            setName(e.target.value);
            if (nameError) {
              setNameError(null);
            }
          }}
        />

        <div className="grid gap-4 sm:grid-cols-2">
          <Input
            name="customer_reference"
            label="Job / SKU code"
            placeholder="e.g. JOB-2026-101"
            maxLength={120}
            autoCorrect="off"
            autoCapitalize="none"
            spellCheck={false}
            value={customerRef}
            onChange={(e) => setCustomerRef(e.target.value)}
          />

          <Select
            name="workflow_type"
            label="Workflow type"
            options={WORKFLOW_OPTIONS}
            value={workflowType}
            onChange={(e) => setWorkflowType(e.target.value as WorkflowType)}
          />
        </div>

        <Select
          name="assigned_to_id"
          label="Assignee"
          options={assigneeOptions}
          value={assignedToId}
          onChange={(e) => setAssignedToId(e.target.value)}
        />

        <Textarea
          name="notes"
          label="Prepress notes"
          placeholder="Screen mesh targets, repeat instructions, or colour notes..."
          maxLength={2000}
          rows={3}
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
        />

        <div className="-mx-5 -mb-4 flex flex-wrap items-center justify-end gap-2 border-t border-border-subtle bg-subtle px-5 py-3">
          <Button variant="outline" onClick={onClose} disabled={submitting}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" loading={submitting}>
            {isEditing ? "Save changes" : "Create job"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
