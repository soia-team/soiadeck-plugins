import { MonitorFrame } from "@soiadeck/ui-system-ts";
import { useErrorCode } from "@soiadeck/error-view-ts";
import { asNetworkError } from "./api";

export function NetErrorRow({ error, onRetry, testId }: { error: unknown; onRetry?: () => void; testId?: string }) {
  const view = useErrorCode(asNetworkError(error), onRetry);
  return (
    <MonitorFrame.ErrorRow code={view.displayCode} action={view.action} data-testid={testId ?? "error-feedback"}>
      {view.title}
      {view.remedy ? ` ${view.remedy}` : ""}
    </MonitorFrame.ErrorRow>
  );
}
