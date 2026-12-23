import { ActionConfirmDialog, KeyValueList, Text } from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../../i18n";
import { networkStyles as styles } from "./network.stylex";

const PLAN_TARGETS = [
  { nameKey: "local-network.network.probe.target_baidu", url: "https://www.baidu.com", abroad: false },
  { nameKey: "local-network.network.probe.target_aliyun", url: "https://www.aliyun.com", abroad: false },
  { nameKey: "local-network.network.probe.target_cloudflare", url: "https://1.1.1.1", abroad: true },
  { nameKey: "local-network.network.probe.target_github", url: "https://api.github.com", abroad: true },
  { nameKey: "local-network.network.probe.target_anthropic", url: "https://api.anthropic.com", abroad: true },
  { nameKey: "local-network.network.probe.target_google", url: "https://www.google.com", abroad: true },
] as const;

const KB_PER_TARGET = 2;

export function NetProbePlanDialog({
  isOpen,
  onOpenChange,
  probing,
  onConfirm,
}: {
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  probing: boolean;
  onConfirm: () => void;
}) {
  const { t } = usePluginMessages();
  const count = PLAN_TARGETS.length;
  const abroadCount = PLAN_TARGETS.filter((item) => item.abroad).length;

  return (
    <ActionConfirmDialog
      isOpen={isOpen}
      onOpenChange={onOpenChange}
      size="wide"
      title={t("local-network.network.probe.now")}
      subtitle={t("local-network.network.probe.plan_subtitle")}
      cancelLabel={t("local-network.network.probe.plan_cancel")}
      confirmLabel={t("local-network.network.probe.plan_confirm")}
      pending={probing}
      onConfirm={onConfirm}
      data-testid="net-probe-plan-dialog"
    >
      <KeyValueList
        data-testid="net-probe-plan-summary"
        isLastDividerHidden
        items={[
          {
            key: "requests",
            label: t("local-network.network.probe.plan_k_requests"),
            value: t("local-network.network.probe.plan_v_requests", { count }),
          },
          {
            key: "traffic",
            label: t("local-network.network.probe.plan_k_traffic"),
            value: t("local-network.network.probe.plan_v_traffic", {
              kb: count * KB_PER_TARGET,
              abroad: abroadCount,
            }),
          },
          {
            key: "timeout",
            label: t("local-network.network.probe.plan_k_timeout"),
            value: t("local-network.network.probe.plan_v_timeout"),
          },
          {
            key: "effect",
            label: t("local-network.network.probe.plan_k_effect"),
            value: t("local-network.network.probe.plan_v_effect"),
          },
        ]}
      />
      <Text as="div" type="supporting" weight="semibold" color="secondary" xstyle={styles.planSectionHeading}>
        {t("local-network.network.probe.plan_targets")}
      </Text>
      <KeyValueList
        data-testid="net-probe-plan-targets"
        isLastDividerHidden
        items={PLAN_TARGETS.map((item) => ({
          key: item.url,
          label: t(item.nameKey),
          value: item.url,
          mono: true,
        }))}
      />
    </ActionConfirmDialog>
  );
}
