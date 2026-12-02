"use client";

import { useEffect, useId, useRef, useState, type FormEvent } from "react";

import { ErrorState } from "@/components/feedback/states";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input, Textarea } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { ApiClientError, createProject, updateProject } from "@/services/api-client";
import type { ProjectSummary } from "@/types/api";

export interface ProjectFormDialogProps {
  open: boolean;
  onClose: () => void;
  organizationId: string;
  project?: ProjectSummary | null;
  onSaved: (project: ProjectSummary) => void;
}

/** Accessible create/edit modal dialog for organization projects. */
export function ProjectFormDialog({
  open,
  onClose,
  organizationId,
  project = null,
  onSaved,
}: ProjectFormDialogProps) {
  const isEditing = project !== null;
  const toast = useToast();
  const headingId = useId();
  const formId = useId();
  const nameRef = useRef<HTMLInputElement>(null);

  const [name, setName] = useState("");
  const [customerRef, setCustomerRef] = useState("");
  const [description, setDescription] = useState("");
  const [nameError, setNameError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open) {
      return;
    }
    setName(project?.name ?? "");
    setCustomerRef(project?.customer_reference ?? "");
    setDescription(project?.description ?? "");
    setNameError(null);
    setSubmitError(null);
    setSubmitting(false);
  }, [open, project]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const cleanedName = name.trim();
    if (!cleanedName) {
      setNameError("Enter a project name.");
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
        description: description.trim() || null,
      };
      const saved = isEditing
        ? await updateProject(organizationId, project.id, payload)
        : await createProject(organizationId, payload);

      toast.success(
        isEditing ? `Updated project "${saved.name}".` : `Created project "${saved.name}".`
      );
      onSaved(saved);
      onClose();
    } catch (err) {
      const msg =
        err instanceof ApiClientError
          ? err.message
          : "Unable to save project details. Please retry.";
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
      title={<span id={headingId}>{isEditing ? "Edit project" : "Create project"}</span>}
      description={
        isEditing
          ? "Update customer reference, title, and production brief for this project."
          : "Group related textile prepress jobs under one production collection or client brief."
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
          label="Project name"
          placeholder="e.g. Spring Resort Silk Scarf Collection"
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

        <Input
          name="customer_reference"
          label="Customer / buyer reference"
          placeholder="e.g. PO-4418-SCARF"
          maxLength={120}
          autoCorrect="off"
          autoCapitalize="none"
          spellCheck={false}
          value={customerRef}
          onChange={(e) => setCustomerRef(e.target.value)}
        />

        <Textarea
          name="description"
          label="Notes / production brief"
          placeholder="Optional fabric, repeat, or buyer specifications..."
          maxLength={2000}
          rows={3}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />

        <div className="-mx-5 -mb-4 flex flex-wrap items-center justify-end gap-2 border-t border-border-subtle bg-subtle px-5 py-3">
          <Button variant="outline" onClick={onClose} disabled={submitting}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" loading={submitting}>
            {isEditing ? "Save changes" : "Create project"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
