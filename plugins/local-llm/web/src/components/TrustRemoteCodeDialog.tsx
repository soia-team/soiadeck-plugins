import {
  Banner,
  Button,
  Dialog,
  DialogHeader,
  HStack,
  MetadataList,
  MetadataListItem,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../i18n";
import type { Model } from "../types/dto";
import { dialogStyles as styles } from "./dialogs.stylex";

export function TrustRemoteCodeDialog({
  model,
  busy,
  onCancel,
  onConfirm,
}: {
  model: Model;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const { t } = usePluginMessages();

  return (
    <Dialog
      isOpen
      onOpenChange={(open) => {
        if (!open) onCancel();
      }}
      purpose="form"
      width={560}
    >
      <VStack gap={3} xstyle={styles.dialogBody} data-testid="trust-remote-code-dialog">
        <DialogHeader
          title={t("local-llm.model-detail.trust.dialog-title")}
          subtitle={t("local-llm.model-detail.trust.dialog-subtitle", { name: model.name })}
          onOpenChange={(open) => {
            if (!open) onCancel();
          }}
        />

        <Banner
          tier="note"
          status="warning"
          title={t("local-llm.model-detail.trust.dialog-warning-title")}
          description={t("local-llm.model-detail.trust.dialog-body")}
        />

        <MetadataList tier="rows">
          <MetadataListItem label={t("local-llm.model-detail.trust.dialog-engine")}>
            {model.engine_current ?? model.engine ?? "—"}
          </MetadataListItem>
          <MetadataListItem label={t("local-llm.model-detail.trust.dialog-path")}>
            <Text type="code" xstyle={styles.path}>
              {model.path_display || model.path || "—"}
            </Text>
          </MetadataListItem>
        </MetadataList>

        {model.running && (
          <Banner tier="note" status="warning" title={t("local-llm.model-detail.trust.dialog-restart-note")} />
        )}

        <HStack gap={2} xstyle={styles.dialogActions}>
          <Button variant="ghost" onClick={onCancel} disabled={busy} data-testid="trust-remote-code-cancel">
            {t("local-llm.model-detail.trust.dialog-cancel")}
          </Button>
          <Button variant="destructive" onClick={onConfirm} disabled={busy} data-testid="trust-remote-code-confirm">
            {busy ? t("local-llm.model-detail.trust.updating") : t("local-llm.model-detail.trust.dialog-confirm")}
          </Button>
        </HStack>
      </VStack>
    </Dialog>
  );
}
