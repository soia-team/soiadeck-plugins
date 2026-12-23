import {
  Badge,
  Button,
  Card,
  CopyValue,
  Grid,
  Heading,
  HStack,
  StackItem,
  StatusDot,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import type { BadgeProps, CopyLabels, StatusDotVariant } from "@soiadeck/ui-system-ts";
import type { RouterInfo } from "@soiadeck/client-sdk-ts/types";
import type { RouterActionKind, RouterVisualState } from "../../hooks/use-router-controller";
import { usePluginMessages } from "../../i18n";
import { routerStyles as s } from "./router.stylex";

interface StateVisual {
  readonly dot: StatusDotVariant;
  readonly badge: NonNullable<BadgeProps["variant"]>;
  readonly label: string;
}

export interface RouterHeroCardProps {
  readonly router: RouterInfo;
  readonly visualState: RouterVisualState;
  readonly busy: RouterActionKind | null;
  readonly copyLabels: CopyLabels;
  readonly onCopyFailed: (value: string) => void;
  readonly onStart: () => void;
  readonly onAskRestart: () => void;
  readonly onAskStop: () => void;
}

function compactPath(value: string): string {
  const parts = value.split("/").filter(Boolean);
  if (parts.length <= 2 || value.length <= 36) return value;
  return `…/${parts.slice(-2).join("/")}`;
}

export function RouterHeroCard({
  router,
  visualState,
  busy,
  copyLabels,
  onCopyFailed,
  onStart,
  onAskRestart,
  onAskStop,
}: RouterHeroCardProps) {
  const { t } = usePluginMessages();
  const live = visualState === "run";
  const stopped = visualState === "stop";

  const stateMap: Record<RouterVisualState, StateVisual> = {
    run: {
      dot: "success",
      badge: "green",
      label: router.pid ? t("local-llm.gateway.act.ready", { pid: router.pid }) : t("local-llm.gateway.state.running"),
    },
    stop: { dot: "neutral", badge: "neutral", label: t("local-llm.gateway.state.stopped") },
    starting: { dot: "accent", badge: "blue", label: t("local-llm.gateway.act.starting") },
    stopping: { dot: "accent", badge: "blue", label: t("local-llm.router.state.stopping") },
    err: { dot: "error", badge: "red", label: t("local-llm.router.state.unhealthy") },
    busy: { dot: "warning", badge: "orange", label: t("local-llm.router.state.unhealthy") },
    mismatch: { dot: "warning", badge: "orange", label: t("local-llm.router.state.incompatible") },
  };
  const current = stateMap[visualState];

  const runningScript = router.running
    ? (router.script_running ?? router.cmdline ?? t("local-llm.gateway.unreadable"))
    : t("local-llm.gateway.unreadable");

  const metaItems: ReadonlyArray<{ readonly key: string; readonly label: string; readonly value: string }> = [
    { key: "script", label: t("local-llm.gateway.row.script"), value: router.script },
    { key: "running", label: t("local-llm.router.meta.running"), value: runningScript },
    ...(router.log ? [{ key: "log", label: t("local-llm.gateway.row.log"), value: router.log }] : []),
  ];

  return (
    <Card variant="panel" padded={false} overflow="hidden" data-testid="router-hero-card">
      <Grid xstyle={s.heroBody}>
        <VStack gap={0} xstyle={s.heroLeft}>
          <HStack gap={2} vAlign="center">
            <Badge tier="status" variant={current.badge} data-testid="router-status-badge">
              <HStack gap={1.5} vAlign="center">
                <StatusDot variant={current.dot} isPulsing={live} label={current.label} aria-hidden="true" />
                <Text as="span" type="supporting" color="inherit">
                  {current.label}
                </Text>
              </HStack>
            </Badge>
          </HStack>

          <Heading level={3} xstyle={s.heroTitle}>
            {t("local-llm.router.hero.label")}
          </Heading>

          <HStack gap={2} vAlign="center" wrap="wrap" minWidthZero>
            <Text
              as="span"
              type="large"
              family="mono"
              weight="semibold"
              xstyle={s.heroUrl}
              data-testid="router-hero-url"
            >
              {stopped ? t("local-llm.gateway.state.stopped") : router.endpoint.base_url}
            </Text>
            {!stopped && (
              <CopyValue
                appearance="inline"
                value={router.endpoint.base_url}
                labels={copyLabels}
                onCopyFailed={onCopyFailed}
                data-testid="router-hero-copy"
              />
            )}
          </HStack>

          <Text as="p" type="supporting" color="secondary" leading="relaxed" xstyle={s.heroIntro}>
            {t("local-llm.router.hero.body")}
          </Text>
        </VStack>

        <HStack gap={2} xstyle={s.heroActions}>
          {stopped ? (
            <Button
              size="sm"
              variant="primary"
              disabled={busy !== null}
              onClick={onStart}
              data-testid="router-start-btn"
            >
              {t("local-llm.gateway.act.start")}
            </Button>
          ) : (
            <>
              <Button
                size="sm"
                variant="secondary"
                disabled={busy !== null}
                onClick={onAskRestart}
                data-testid="router-restart-btn"
              >
                {t("local-llm.gateway.act.restart")}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={busy !== null}
                onClick={onAskStop}
                data-testid="router-stop-btn"
              >
                {t("local-llm.gateway.act.stop")}
              </Button>
            </>
          )}
        </HStack>
      </Grid>

      <HStack divider="top" wrap="wrap" xstyle={s.heroMeta} data-testid="router-hero-meta">
        {metaItems.map((item) => (
          <HStack key={item.key} gap={2} align="center" wrap="wrap" minWidthZero>
            <Text as="span" type="supporting" color="secondary" flexNone>
              {item.label}
            </Text>
            <StackItem minWidthZero>
              <Text as="span" type="supporting" family="mono" weight="medium" xstyle={s.metaValue} title={item.value}>
                {compactPath(item.value)}
              </Text>
            </StackItem>
          </HStack>
        ))}
      </HStack>
    </Card>
  );
}
