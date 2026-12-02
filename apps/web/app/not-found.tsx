import { EmptyState } from "@/components/feedback/states";
import { Badge } from "@/components/ui/badge";
import { ButtonLink } from "@/components/ui/button";
import { FolderIcon } from "@/components/ui/icons";

export default function NotFoundPage() {
  return (
    <EmptyState
      icon={<FolderIcon className="h-4 w-4" />}
      badge={
        <Badge variant="neutral" monospace>
          404
        </Badge>
      }
      title="Page not found"
      description="The requested route does not exist in this workspace."
      action={
        <ButtonLink href="/" variant="primary">
          Return to overview
        </ButtonLink>
      }
    />
  );
}
