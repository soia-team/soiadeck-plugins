import { Banner, ErrorCode, HStack, StatusDot, Switch, Text, VStack } from "@soiadeck/ui-system-ts";
import type { PluginT } from "../../i18n";
import type { MessageKey } from "../../i18n/generated/messages.js";
import type { Model } from "../../types/dto";
import { stamp } from "./model-detail-format";
import { modelDetailStyles as s } from "./model-detail.stylex";

const UNSUPPORTED_REASON_KEY: Record<string, MessageKey> = {
  shared_omlx_process: "local-llm.model-detail.trust.reason-omlx",
  draft_paired_engine: "local-llm.model-detail.trust.reason-draft",
};

function formatAuditTime(raw: string | number | null | undefined): string {
  if (typeof raw === "number" && Number.isFinite(raw)) {
    return stamp(raw > 1e12 ? raw / 1000 : raw);
  }
  if (typeof raw === "string" && raw.trim()) {
    const parsed = Date.parse(raw);
    if (!Number.isNaN(parsed)) {
      return stamp(parsed / 1000);
    }
    return raw;
  }
  return "—";
}

export function ModelDetailTrustSection({
  detail,
  busy,
  onToggle,
  t,
}: {
  detail: Model | null;
  busy: boolean;
  onToggle: (checked: boolean) => void;
  t: PluginT;
}) {
  if (!detail) return null;
  const enabled = Boolean(detail.trust_remote_code);
  const supported = detail.trust_remote_code_supported !== false;
  const unsupportedKey =
    (detail.trust_remote_code_unsupported_reason &&
      UNSUPPORTED_REASON_KEY[detail.trust_remote_code_unsupported_reason]) ||
    "local-llm.model-detail.trust.reason-unsupported";
  const audit = detail.trust_remote_code_audit;
  const lastEvent = audit?.last_event ?? null;

  return (
    <VStack gap={2} divider="top" xstyle={s.trustSection} data-testid="model-trust-remote-code-section">
      <HStack gap={2} xstyle={s.trustRow}>
        <VStack gap={0}>
          <Text as="span" type="supporting" weight="semibold">
            {t("local-llm.model-detail.trust.label")}
          </Text>
          <HStack gap={2} xstyle={s.trustState}>
            <StatusDot
              variant={enabled ? "warning" : "neutral"}
              label={t(enabled ? "local-llm.model-detail.trust.enabled" : "local-llm.model-detail.trust.disabled")}
            />
            <Text as="span" type="supporting" color={enabled ? "warning" : "secondary"}>
              {t(enabled ? "local-llm.model-detail.trust.enabled" : "local-llm.model-detail.trust.disabled")}
            </Text>
          </HStack>
        </VStack>
        <Switch
          value={enabled}
          isDisabled={busy || !supported}
          label={t("local-llm.model-detail.trust.switch-aria", { name: detail.name })}
          isLabelHidden
          onChange={(checked) => onToggle(checked)}
          data-testid="model-trust-remote-code-switch"
        />
      </HStack>

      <Text display="block" type="supporting" color="secondary">
        {t("local-llm.model-detail.trust.hint")}
      </Text>

      {!supported && <Banner tier="note" status="warning" title={t(unsupportedKey)} />}

      {detail.custom_code_detected && (
        <Banner
          tier="note"
          status="warning"
          title={t(
            enabled
              ? "local-llm.model-detail.trust.custom-code-enabled"
              : "local-llm.model-detail.trust.custom-code-blocked",
          )}
        />
      )}

      {audit && !audit.available ? (
        <ErrorCode
          tone="error"
          title={t("local-llm.model-detail.trust.audit-unavailable")}
          remedy={t("local-llm.model-detail.trust.hint")}
          displayCode="SD-1057"
          programCode="storage.control_unavailable"
        />
      ) : (
        <Text
          display="block"
          type="supporting"
          color="secondary"
          xstyle={s.trustAudit}
          data-testid="model-trust-audit-summary"
        >
          {lastEvent
            ? t("local-llm.model-detail.trust.audit-entry", {
                action: lastEvent.action ?? "—",
                outcome: lastEvent.outcome ?? "—",
                time: formatAuditTime(lastEvent.recorded_at),
              })
            : t("local-llm.model-detail.trust.audit-empty")}
        </Text>
      )}
    </VStack>
  );
}
