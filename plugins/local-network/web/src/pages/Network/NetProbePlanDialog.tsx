import { ActionConfirmDialog, KeyValueList, Text } from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../../i18n";
import { PROBE_TARGETS } from "./labels";
import { networkStyles as styles } from "./network.stylex";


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
  const count = PROBE_TARGETS.length;
  const abroadCount = PROBE_TARGETS.filter((item) => item.abroad).length;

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
        items={PROBE_TARGETS.map((item) => ({
          key: item.url,
          label: t(item.nameKey),
          value: item.url,
          mono: true,
        }))}
      />
    </ActionConfirmDialog>
  );
}
