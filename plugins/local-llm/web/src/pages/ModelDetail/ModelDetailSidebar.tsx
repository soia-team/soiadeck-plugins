import {
  Banner,
  Button,
  Card,
  CardHead,
  KeyValueList,
  SdData,
  SdGateway,
  Stack,
  Text,
  type KeyValueItem,
} from "@soiadeck/ui-system-ts";
import type { PluginT } from "../../i18n";
import type { Model } from "../../types/dto";
import { formatArchitecture } from "./model-detail-format";
import { modelDetailStyles as s } from "./model-detail.stylex";
import { ModelDetailTrustSection } from "./ModelDetailTrustSection";
import type { BindingLookup } from "./payload";

export function ModelDetailAssetsCard({ detail, t }: { detail: Model | null; t: PluginT }) {
  const fileCountText =
    detail?.files != null
      ? t("local-llm.detail.assets.files-count", { count: detail.files })
      : detail?.shards
        ? t("local-llm.model-detail.assets.shards", { count: detail.shards })
        : null;

  const items: KeyValueItem[] = [
    {
      key: "path",
      label: t("local-llm.model-detail.assets.path"),
      value: detail?.path_display ?? "—",
      mono: true,
      title: detail?.path_display ?? undefined,
    },
    {
      key: "size",
      label: t("local-llm.model-detail.assets.size"),
      value: [detail?.size, fileCountText].filter(Boolean).join(" · ") || "—",
    },
    {
      key: "format",
      label: t("local-llm.model-detail.assets.format"),
      value:
        [detail?.format, detail?.quant_bits == null ? null : `${detail.quant_bits}bit`].filter(Boolean).join(" · ") ||
        "—",
    },
    {
      key: "arch",
      label: t("local-llm.model-detail.assets.arch"),
      value: formatArchitecture(detail, t),
    },
    {
      key: "accel",
      label: t("local-llm.model-detail.assets.accel"),
      value: detail?.accel ?? "—",
    },
    {
      key: "thinking",
      label: t("local-llm.model-detail.assets.thinking"),
      value: detail?.supports_thinking
        ? t("local-llm.model-detail.assets.thinking-on")
        : t("local-llm.model-detail.assets.thinking-off"),
    },
  ];

  return (
    <Card data-testid="model-detail-assets-card">
      <CardHead icon={SdData} title={t("local-llm.model-detail.assets.title")} />
      <Stack xstyle={s.assetsCardBody}>
        <KeyValueList items={items} isLastDividerHidden />
      </Stack>
      {detail?.format_traits ? (
        <Text display="block" type="supporting" color="secondary" xstyle={s.cardNote}>
          {detail.format_traits}
        </Text>
      ) : null}
    </Card>
  );
}

function formatRouterStatus(
  detail: Model | null,
  gateway: BindingLookup,
  routerProbing: boolean,
  routerPort: number | null,
  t: PluginT,
): string {
  if (!detail?.running) {
    return t("local-llm.detail.router.stopped");
  }
  if (routerProbing) {
    return t("local-llm.detail.router.probing");
  }
  if (gateway.kind === "bound") {
    return t("local-llm.detail.router.bound", { port: gateway.port ?? routerPort ?? "—" });
  }
  if (gateway.kind === "unbound") {
    return t("local-llm.model-detail.runtime.gateway-unbound", { reason: gateway.reason ?? "—" });
  }
  if (gateway.kind === "missing") {
    return t("local-llm.model-detail.runtime.gateway-missing");
  }
  if (gateway.kind === "error") {
    return t("local-llm.model-detail.runtime.gateway-error", { message: gateway.message });
  }
  return t("local-llm.model-detail.runtime.gateway-unknown");
}

export function ModelDetailRuntimeCard({
  detail,
  gateway,
  routerProbing,
  routerPort,
  binding,
  onRebind,
  trustBusy,
  onToggleTrust,
  t,
}: {
  detail: Model | null;
  gateway: BindingLookup;
  routerProbing: boolean;
  routerPort: number | null;
  binding: boolean;
  onRebind: () => void;
  trustBusy: boolean;
  onToggleTrust: (checked: boolean) => void;
  t: PluginT;
}) {
  const rt = detail?.runtime;
  const topPort = detail?.running?.port ?? detail?.port;
  const topEngine = detail?.engine_current ?? detail?.engine;
  const routerText = formatRouterStatus(detail, gateway, routerProbing, routerPort, t);

  const items: KeyValueItem[] = [
    {
      key: "config",
      label: t("local-llm.model-detail.runtime.config"),
      value: detail?.config ?? "—",
      mono: true,
    },
    {
      key: "engine",
      label: t("local-llm.model-detail.runtime.engine"),
      value: topEngine ?? "—",
      mono: true,
    },
    {
      key: "port",
      label: t("local-llm.model-detail.runtime.port"),
      value:
        topPort == null
          ? "—"
          : `:${topPort}${detail?.running?.listening ? t("local-llm.model-detail.runtime.listening") : ""}`,
      mono: true,
    },
    {
      key: "pid",
      label: t("local-llm.model-detail.runtime.pid"),
      value: detail?.running && rt?.pid ? `pid ${rt.pid}` : t("local-llm.model-detail.state.stopped"),
      mono: Boolean(detail?.running && rt?.pid),
    },
    {
      key: "router",
      label: t("local-llm.model-detail.runtime.gateway"),
      value: routerText,
    },
  ];

  return (
    <Card data-testid="model-detail-runtime-card">
      <CardHead
        icon={SdGateway}
        title={t("local-llm.model-detail.runtime.title")}
        actions={
          <Button
            size="sm"
            variant="ghost"
            disabled={binding}
            onClick={onRebind}
            title={t("local-llm.model-detail.runtime.gateway-bind-title")}
            data-testid="model-detail-attach-router-btn"
          >
            {binding ? t("local-llm.model-detail.runtime.gateway-binding") : t("local-llm.detail.router.attach")}
          </Button>
        }
      />
      <Stack xstyle={s.assetsCardBody}>
        <KeyValueList items={items} isLastDividerHidden data-testid="model-detail-runtime-kv" />
      </Stack>
      {detail?.config_registered && detail.config_registered !== detail.config && (
        <Banner
          tier="note"
          status="warning"
          title={t("local-llm.model-detail.runtime.registry-mismatch", { name: detail.config_registered })}
        />
      )}
      <Text display="block" type="supporting" color="secondary" xstyle={s.cardNote}>
        {t("local-llm.model-detail.runtime.engines", {
          engines: detail?.engines_supported?.length ? detail.engines_supported.join(" / ") : "—",
        })}
      </Text>
      {detail && !detail.engine_expected && (
        <Banner tier="note" status="warning" title={t("local-llm.model-detail.runtime.engine-mismatch")} />
      )}
      <ModelDetailTrustSection detail={detail} busy={trustBusy} onToggle={onToggleTrust} t={t} />
    </Card>
  );
}
