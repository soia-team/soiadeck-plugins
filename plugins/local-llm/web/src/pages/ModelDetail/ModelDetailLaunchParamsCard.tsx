import { useState } from "react";
import {
  Badge,
  Button,
  Card,
  CardHead,
  KeyValueList,
  SdSliders,
  Text,
  VStack,
  type KeyValueItem,
} from "@soiadeck/ui-system-ts";
import type { PluginT } from "../../i18n";
import type { Model } from "../../types/dto";
import { modelDetailStyles as s } from "./model-detail.stylex";

/** Read-only launch parameters section derived from verified model and engine metadata. */
export function ModelDetailLaunchParamsCard({ detail, t }: { detail: Model | null; t: PluginT }) {
  const [moreOpen, setMoreOpen] = useState(false);
  if (!detail) return null;

  const engine = detail.engine_current ?? detail.engine ?? "";
  const isOmlx = engine === "omlx";
  const isMlxLm = engine === "mlx_lm" || engine === "mlx";
  const maxCtxText = detail.max_ctx_human || (detail.ctx_max != null ? detail.ctx_max.toLocaleString() : null);

  const primaryItems: KeyValueItem[] = [];
  if (isOmlx) {
    primaryItems.push({
      key: "disk-cache",
      label: t("local-llm.model-detail.launch-params.disk-cache"),
      value: (
        <VStack gap={0.5} minWidthZero>
          <Text type="body" weight="semibold">
            {t("local-llm.model-detail.launch-params.disk-cache-auto")}
          </Text>
          <Text type="supporting" color="secondary">
            {t("local-llm.model-detail.launch-params.disk-cache-desc")}
          </Text>
        </VStack>
      ),
    });
  }

  primaryItems.push({
    key: "max-ctx",
    label: t("local-llm.model-detail.launch-params.max-ctx"),
    value: (
      <VStack gap={0.5} minWidthZero>
        <Text type="body" weight="semibold" hasTabularNumbers>
          {maxCtxText ?? t("local-llm.model-detail.launch-params.max-ctx-unknown")}
        </Text>
        <Text type="supporting" color="secondary">
          {maxCtxText
            ? t("local-llm.model-detail.launch-params.max-ctx-source")
            : t("local-llm.model-detail.launch-params.max-ctx-unknown-desc")}
        </Text>
      </VStack>
    ),
  });

  const extraItems: KeyValueItem[] = [];
  if (isMlxLm) {
    extraItems.push({
      key: "decode-concurrency",
      label: t("local-llm.model-detail.launch-params.decode-concurrency"),
      value: (
        <VStack gap={0.5} minWidthZero>
          <Text type="body" weight="semibold" hasTabularNumbers>
            8
          </Text>
          <Text type="supporting" color="secondary">
            {t("local-llm.model-detail.launch-params.decode-concurrency-desc")}
          </Text>
        </VStack>
      ),
    });
  }
  if (detail.layers != null && detail.layers > 0) {
    extraItems.push({
      key: "layers",
      label: t("local-llm.model-detail.launch-params.layers"),
      value: (
        <VStack gap={0.5} minWidthZero>
          <Text type="body" weight="semibold" hasTabularNumbers>
            {t("local-llm.model-detail.launch-params.layers-value", { count: detail.layers })}
          </Text>
          <Text type="supporting" color="secondary">
            {t("local-llm.model-detail.launch-params.layers-desc")}
          </Text>
        </VStack>
      ),
    });
  }
  if (engine) {
    extraItems.push({
      key: "engine",
      label: t("local-llm.model-detail.launch-params.engine"),
      value: (
        <VStack gap={0.5} minWidthZero>
          <Text type="code" weight="semibold">
            {engine}
          </Text>
          <Text type="supporting" color="secondary">
            {t("local-llm.model-detail.launch-params.engine-desc")}
          </Text>
        </VStack>
      ),
    });
  }
  const port = detail.running?.port ?? detail.port;
  if (port != null) {
    extraItems.push({
      key: "port",
      label: t("local-llm.model-detail.launch-params.port"),
      value: (
        <VStack gap={0.5} minWidthZero>
          <Text type="code" weight="semibold" hasTabularNumbers>
            {`:${port}`}
          </Text>
          <Text type="supporting" color="secondary">
            {t("local-llm.model-detail.launch-params.port-desc")}
          </Text>
        </VStack>
      ),
    });
  }

  return (
    <Card data-testid="model-detail-launch-params-card">
      <CardHead
        icon={SdSliders}
        title={t("local-llm.model-detail.launch-params.title")}
        actions={
          <Badge tier="chip" variant="neutral" data-testid="model-detail-launch-params-badge">
            {t("local-llm.model-detail.launch-params.readonly-badge")}
          </Badge>
        }
      />
      <VStack xstyle={s.launchParamsBody}>
        <KeyValueList items={primaryItems} isLastDividerHidden={!moreOpen || extraItems.length === 0} />
        {extraItems.length > 0 && (
          <>
            <Button
              size="sm"
              variant="quiet"
              aria-expanded={moreOpen}
              onClick={() => setMoreOpen((open) => !open)}
              xstyle={s.launchParamsToggle}
              data-testid="model-detail-launch-params-toggle"
            >
              {t(
                moreOpen
                  ? "local-llm.model-detail.launch-params.less"
                  : "local-llm.model-detail.launch-params.more",
              )}
            </Button>
            {moreOpen && (
              <KeyValueList items={extraItems} isLastDividerHidden data-testid="model-detail-launch-params-more" />
            )}
          </>
        )}
      </VStack>
    </Card>
  );
}
