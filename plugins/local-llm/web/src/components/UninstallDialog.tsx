import {
  Banner,
  Button,
  Dialog,
  DialogHeader,
  ErrorCode,
  HStack,
  MetadataList,
  MetadataListItem,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import type { MarketLocal } from "../types/dto";
import { usePluginMessages } from "../i18n";
import { dialogStyles as styles } from "./dialogs.stylex";

export function UninstallDialog({
  local,
  busy,
  onCancel,
  onConfirm,
}: {
  local: MarketLocal;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const { t } = usePluginMessages();
  const state = local.state ?? (local.running ? "running" : "stopped");
  const blocked = state !== "stopped" || !local.path;
  const stateText =
    local.blocked_reason ??
    (
      {
        checking: t("local-llm.uninstall-dialog.state.checking"),
        running: t("local-llm.uninstall-dialog.state.running"),
        loading: t("local-llm.uninstall-dialog.state.running"),
        referenced: t("local-llm.uninstall-dialog.state.referenced"),
        downloading: t("local-llm.uninstall-dialog.state.downloading"),
        unknown: t("local-llm.uninstall-dialog.state.unknown"),
      } as Record<string, string>
    )[state];

  return (
    <Dialog
      isOpen
      onOpenChange={(open) => {
        if (!open) onCancel();
      }}
      purpose="form"
      width={620}
    >
      <VStack gap={3} xstyle={styles.dialogBody} data-testid="uninstall-dialog">
        <DialogHeader
          title={t("local-llm.uninstall-dialog.title")}
          subtitle={local.name}
          onOpenChange={(open) => {
            if (!open) onCancel();
          }}
        />

        <MetadataList tier="rows">
          <MetadataListItem label={t("local-llm.uninstall-dialog.target")}>
            <Text type="code" xstyle={styles.path}>
              {local.path ?? t("local-llm.uninstall-dialog.path-unknown")}
            </Text>
            <Text display="block" type="supporting" color="disabled">
              {t("local-llm.uninstall-dialog.files", {
                files: local.files,
                size: local.size_human ?? t("local-llm.uninstall-dialog.size-unknown"),
              })}
            </Text>
          </MetadataListItem>

          {blocked && (
            <MetadataListItem label={t("local-llm.uninstall-dialog.state")}>
              {stateText ?? t("local-llm.uninstall-dialog.state.blocked")}
            </MetadataListItem>
          )}
        </MetadataList>

        {blocked && (
          <ErrorCode
            tone="warning"
            title={t("local-llm.uninstall-dialog.blocked-title")}
            remedy={stateText ?? t("local-llm.uninstall-dialog.state.blocked")}
            displayCode="LLM-1020"
            programCode="provider.model.uninstall_blocked"
            data-testid="uninstall-dialog-blocked"
          />
        )}

        <Banner
          tier="note"
          status="error"
          title={t("local-llm.uninstall-dialog.danger.title")}
          description={t("local-llm.uninstall-dialog.danger.body")}
        />

        <HStack gap={2} xstyle={styles.dialogActions}>
          <Button variant="ghost" onClick={onCancel} disabled={busy} data-testid="uninstall-dialog-cancel">
            {t("local-llm.uninstall-dialog.cancel")}
          </Button>
          <Button
            variant="destructive"
            onClick={onConfirm}
            disabled={busy || blocked}
            title={
              blocked
                ? (stateText ?? t("local-llm.uninstall-dialog.state.blocked"))
                : t("local-llm.uninstall-dialog.delete-title", { path: local.path ?? "" })
            }
            data-testid="uninstall-dialog-confirm"
          >
            {busy ? t("local-llm.uninstall-dialog.busy") : t("local-llm.uninstall-dialog.confirm")}
          </Button>
        </HStack>
      </VStack>
    </Dialog>
  );
}
