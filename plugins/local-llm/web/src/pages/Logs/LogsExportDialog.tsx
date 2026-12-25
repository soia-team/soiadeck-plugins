import {
  ActionConfirmDialog,
  Banner,
  Icon,
  MetadataList,
  MetadataListItem,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import type { TFunction } from "./log-parser";

export interface LogsExportDialogProps {
  isOpen: boolean;
  fileName: string;
  rowCount: number;
  onOpenChange: (open: boolean) => void;
  onConfirm: () => void;
  t: TFunction;
}

export function LogsExportDialog({ isOpen, fileName, rowCount, onOpenChange, onConfirm, t }: LogsExportDialogProps) {
  const safeName = (fileName || "log").replace(/[^A-Za-z0-9._-]/g, "_");
  return (
    <ActionConfirmDialog
      isOpen={isOpen}
      onOpenChange={onOpenChange}
      title={t("local-llm.logs.export.title")}
      subtitle={t("local-llm.logs.export.subtitle")}
      icon={<Icon name="fileLog" size={18} aria-hidden="true" />}
      confirmLabel={t("local-llm.logs.export.confirm")}
      cancelLabel={t("local-llm.logs.export.cancel")}
      onConfirm={onConfirm}
      data-testid="logs-export-dialog"
    >
      <VStack gap={3}>
        <MetadataList tier="rows">
          <MetadataListItem label={t("local-llm.logs.export.field-file")}>
            <Text type="code">{t("local-llm.logs.download.name", { name: safeName, lines: rowCount })}</Text>
          </MetadataListItem>
          <MetadataListItem label={t("local-llm.logs.export.field-rows")}>
            {t("local-llm.logs.export.rows-value", { count: rowCount })}
          </MetadataListItem>
          <MetadataListItem label={t("local-llm.logs.export.field-redaction")}>
            {t("local-llm.logs.export.redaction-value")}
          </MetadataListItem>
        </MetadataList>
        <Banner tier="note" status="info" title={t("local-llm.logs.export.notice")} />
      </VStack>
    </ActionConfirmDialog>
  );
}
