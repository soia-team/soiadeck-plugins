import { ErrorCodeNotice } from "@soiadeck/error-view-ts";
import {
  Button,
  Card,
  Divider,
  EmptyState,
  Grid,
  HStack,
  SdRefresh,
  Spinner,
  StackItem,
  StatusDot,
  statusToneStyle,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import type { StatusDotVariant, StatusWordTone } from "@soiadeck/ui-system-ts";
import type { RouterBindings, RouterInfo } from "@soiadeck/client-sdk-ts/types";
import type { RouterVisualState } from "../../hooks/use-router-controller";
import { usePluginMessages } from "../../i18n";
import { routerStyles as s } from "./router.stylex";

type ModelRowKind = "in" | "out" | "cfg";

interface TopologyModelRow {
  readonly key: string;
  readonly name: string;
  readonly port: string;
  readonly kind: ModelRowKind;
  readonly statusLabel: string;
  readonly dot: StatusDotVariant;
  readonly tone: StatusWordTone;
}

export interface RouterModelsCardProps {
  readonly router: RouterInfo;
  readonly visualState?: RouterVisualState;
  readonly bindings: RouterBindings | null;
  readonly binding: boolean;
  readonly bindError: unknown;
  readonly onRebind: () => void;
}

function FlowWire({ isActive }: { readonly isActive: boolean }) {
  const wireMotion = isActive ? "sweep" : "none";
  return (
    <StackItem
      xstyle={s.wireWrap}
      aria-hidden="true"
      data-testid="router-flow-wire"
      data-flow-active={isActive ? "true" : "false"}
    >
      <Divider
        lineStyle="dashed"
        motion={wireMotion}
        xstyle={s.wireHorizontal}
        data-testid="router-flow-wire-horizontal"
      />
      <Divider
        lineStyle="dashed"
        orientation="vertical"
        motion={wireMotion}
        xstyle={s.wireVertical}
        data-testid="router-flow-wire-vertical"
      />
    </StackItem>
  );
}

export function RouterModelsCard({
  router,
  visualState,
  bindings,
  binding,
  bindError,
  onRebind,
}: RouterModelsCardProps) {
  const { t } = usePluginMessages();

  const rows: TopologyModelRow[] = bindings
    ? bindings.rows.map((row, index) => {
        const kind: ModelRowKind = row.config ? (row.bound ? "in" : "out") : "cfg";
        const statusLabel = row.config
          ? row.bound
            ? t("local-llm.gateway.bind.bound")
            : (row.reason ?? t("local-llm.router.models.unbound"))
          : (row.reason ?? t("local-llm.router.models.external"));
        return {
          key: `${row.config ?? row.model ?? "row"}-${row.port ?? index}`,
          name: row.config ?? row.model?.split("/").pop() ?? "?",
          port: row.port != null ? `:${row.port}` : "—",
          kind,
          statusLabel,
          dot: kind === "in" ? "success" : kind === "out" ? "warning" : "neutral",
          tone: kind === "in" ? "ok" : kind === "out" ? "warn" : "neutral",
        };
      })
    : Object.entries(router.upstreams.alive ?? {}).flatMap(([port, models]) =>
        models.map((model, index) => ({
          key: `${port}-${model}-${index}`,
          name: model.split("/").pop() ?? model,
          port: `:${port}`,
          kind: "in" as const,
          statusLabel: t("local-llm.gateway.bind.bound"),
          dot: "success" as const,
          tone: "ok" as const,
        })),
      );

  const boundCount = bindings ? bindings.bound_count : (router.upstreams.model_count ?? rows.length);
  const scanPorts = bindings?.scan_ports?.length ? bindings.scan_ports : router.upstreams.scan_ports;
  const formattedPorts = scanPorts.map((port) => `:${port}`).join(t("local-llm.gateway.list-separator")) || "—";
  const scanSource = bindings?.scan_source ? t("local-llm.gateway.bind.source", { source: bindings.scan_source }) : "";

  const upstreamError =
    bindError ??
    (bindings?.error && !rows.length ? bindings.error : null) ??
    (router.upstreams.error && !rows.length ? router.upstreams.error : null);

  const routerLive = visualState
    ? visualState === "run"
    : router.running && router.healthy !== false && router.compatible !== false;
  const hasActiveModel = rows.some((row) => row.kind === "in");
  const isFlowActive = routerLive && !binding && !upstreamError && hasActiveModel;

  return (
    <Card variant="solid" padding={0} xstyle={s.card} contentXstyle={s.cardContent} data-testid="router-models-card">
      <HStack gap={2.5} vAlign="center" wrap="wrap" xstyle={s.cardHead}>
        <Text as="span" type="label" weight="bold">
          {t("local-llm.router.models.title")}
        </Text>
        <Text as="span" type="supporting" color="secondary" data-testid="router-models-meta">
          {t("local-llm.router.models.meta", { count: boundCount })}
        </Text>
        <StackItem xstyle={s.pushEnd}>
          <Button
            size="sm"
            variant="ghost"
            leading={<SdRefresh size={14} />}
            disabled={binding}
            onClick={onRebind}
            title={t("local-llm.gateway.bind.rebind.title")}
            data-testid="router-rebind-btn"
          >
            {binding ? t("local-llm.router.models.rescanning") : t("local-llm.gateway.bind.rebind")}
          </Button>
        </StackItem>
      </HStack>

      <Grid xstyle={s.flowGrid} data-testid="router-topology">
        <Card variant="solid" radius="box" padding={0} xstyle={s.nodeBox} contentXstyle={s.nodeContent}>
          <Text as="span" type="supporting" color="secondary">
            {t("local-llm.router.flow.client")}
          </Text>
          <Text as="span" type="supporting" weight="bold">
            {t("local-llm.router.flow.client-examples")}
          </Text>
        </Card>

        <FlowWire isActive={isFlowActive} />

        <Card variant="band" radius="box" padding={0} xstyle={s.nodeBox} contentXstyle={s.nodeContent}>
          <Text as="span" type="supporting" color="secondary">
            {t("local-llm.gateway.section")}
          </Text>
          <Text as="span" type="label" family="mono" weight="bold" color="accent" data-testid="router-topology-port">
            {`:${router.port}`}
          </Text>
        </Card>

        <FlowWire isActive={isFlowActive} />

        <VStack gap={1} minWidthZero data-testid="router-models-list">
          {binding ? (
            <HStack gap={2} vAlign="center" hAlign="center" xstyle={s.rescanningRow} data-testid="router-rescanning">
              <Spinner size="sm" />
              <Text as="span" type="supporting" color="secondary">
                {t("local-llm.router.models.rescanning-detail")}
              </Text>
            </HStack>
          ) : upstreamError ? (
            <ErrorCodeNotice error={upstreamError} onRetry={onRebind} />
          ) : rows.length === 0 ? (
            <EmptyState
              isCompact
              title={t("local-llm.router.models.empty.title")}
              description={t("local-llm.router.models.empty.desc")}
              data-testid="router-models-empty"
            />
          ) : (
            rows.map((row) => (
              <Card key={row.key} variant="hash" padding={0} xstyle={s.modelRow} data-testid="router-model-row">
                <Grid dimmed={row.kind !== "in"} xstyle={s.modelRowGrid}>
                  <StatusDot variant={row.dot} label={row.statusLabel} aria-hidden="true" />
                  <Text as="span" type="supporting" weight="bold" xstyle={s.modelName} title={row.name}>
                    {row.name}
                  </Text>
                  <Text as="span" type="supporting" family="mono" color="secondary" flexNone>
                    {row.port}
                  </Text>
                  <Text as="span" type="supporting" xstyle={[s.modelStatus, statusToneStyle(row.tone)]}>
                    {row.statusLabel}
                  </Text>
                </Grid>
              </Card>
            ))
          )}
        </VStack>
      </Grid>

      <Text
        as="p"
        type="supporting"
        color="secondary"
        leading="hint"
        xstyle={s.cardHint}
        data-testid="router-scan-note"
      >
        {t("local-llm.router.models.note", { ports: formattedPorts, source: scanSource })}
      </Text>
    </Card>
  );
}
