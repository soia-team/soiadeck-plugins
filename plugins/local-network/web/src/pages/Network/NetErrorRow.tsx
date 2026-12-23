import { MonitorFrame } from "@soiadeck/ui-system-ts";
import { ApiError } from "@soiadeck/client-sdk-ts";
import { splitSummary, useErrorCode } from "@soiadeck/error-view-ts";
import { useLocale } from "@soiadeck/i18n-ts";
import { asNetworkError } from "./api";
import { networkErrorText } from "./error-text";

export function NetErrorRow({ error, onRetry, testId }: { error: unknown; onRetry?: () => void; testId?: string }) {
  const failure = asNetworkError(error);
  const view = useErrorCode(failure, onRetry);
  const { locale, t } = useLocale();
  const own = networkErrorText(failure instanceof ApiError ? failure.code : undefined, locale);
  const text = own ? splitSummary(own.summary) : view;
  return (
    <MonitorFrame.ErrorRow
      code={own?.displayCode ?? view.displayCode}
      action={view.action}
      data-testid={testId ?? "error-feedback"}
    >
      {text.title}
      {own ? ` ${text.remedy || t("platform.error.display.remedy")}` : text.remedy ? ` ${text.remedy}` : ""}
    </MonitorFrame.ErrorRow>
  );
}
