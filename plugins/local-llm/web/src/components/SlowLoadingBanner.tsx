import { useEffect, useState } from "react";
import { Banner, Button } from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../i18n";

export const SLOW_LOADING_MS = 5_000;

export function useSlowLoading(loading: boolean, delayMs = SLOW_LOADING_MS, resetKey = 0): boolean {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!loading) return undefined;
    const timer = window.setTimeout(() => setSlow(true), delayMs);
    return () => {
      window.clearTimeout(timer);
      setSlow(false);
    };
  }, [loading, delayMs, resetKey]);
  return loading && slow;
}

export function SlowLoadingBanner({
  loading,
  onRetry,
  delayMs = SLOW_LOADING_MS,
  testId = "slow-loading-banner",
}: {
  loading: boolean;
  onRetry: () => void;
  delayMs?: number;
  testId?: string;
}) {
  const { t } = usePluginMessages();
  const [attempt, setAttempt] = useState(0);
  const slow = useSlowLoading(loading, delayMs, attempt);
  if (!slow) return null;
  return (
    <Banner
      tier="note"
      status="warning"
      title={t("local-llm.common.loading-slow.title")}
      description={t("local-llm.common.loading-slow.description")}
      endContent={
        <Button
          size="sm"
          variant="primary"
          onClick={() => {
            setAttempt((count) => count + 1);
            onRetry();
          }}
          data-testid={`${testId}-retry`}
        >
          {t("local-llm.common.loading-slow.retry")}
        </Button>
      }
      data-testid={testId}
    />
  );
}
