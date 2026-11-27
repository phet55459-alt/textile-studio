export default function GlobalLoading() {
  return (
    <div
      role="status"
      aria-live="polite"
      className="rounded-lg border border-border bg-surface p-6 text-sm text-muted"
    >
      Loading Textile Studio workspace...
    </div>
  );
}
