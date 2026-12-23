import {
  Banner,
  Button,
  Dialog,
  DialogBody,
  DialogFooter,
  DialogHeader,
  ErrorCode,
  HStack,
  KeyValueList,
  Text,
  type KeyValueItem,
} from "@soiadeck/ui-system-ts";
import type { EnginePlan } from "../types/dto";
import { usePluginMessages } from "../i18n";
import { localizeEngineDesc, localizePlanBlockers, localizePlanNotes } from "../lib/engine-i18n";
import { dialogStyles as styles } from "./dialogs.stylex";

export function EngineDialog({
  plan,
  busy,
  onCancel,
  onConfirm,
}: {
  plan: EnginePlan;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const { t } = usePluginMessages();
  const un = plan.action === "uninstall";

  const items: KeyValueItem[] = [];
  if (plan.desc) {
    items.push({
      key: "what",
      label: t("local-llm.engine-dialog.what"),
      value: localizeEngineDesc(plan.name, plan.desc, t),
    });
  }
  if (plan.formats.length > 0) {
    items.push({
      key: "formats",
      label: t("local-llm.engine-dialog.formats"),
      value: plan.formats.join(" / "),
    });
  }
  items.push({
    key: "method",
    label: t("local-llm.engine-dialog.method"),
    value: (
      <>
        {plan.manager === "brew" ? "Homebrew" : "pip"}
        {plan.package ? ` · ${plan.package}` : ""}
        {plan.manager === "pip" && plan.venv ? (
          <Text display="block" type="code" color="secondary" xstyle={styles.wrapCode}>
            {plan.venv}
          </Text>
        ) : null}
      </>
    ),
  });
  items.push({
    key: "command",
    label: t("local-llm.engine-dialog.command-label"),
    mono: true,
    value: (
      <Text as="span" type="code" xstyle={styles.wrapCode}>
        {plan.command}
      </Text>
    ),
  });
  localizePlanNotes(plan, t).forEach((n, index) => {
    items.push({
      key: `note-${index}`,
      label: t("local-llm.engine-dialog.note"),
      value: n,
    });
  });

  return (
    <Dialog
      tier="overlay"
      size="form"
      initialFocusRing="none"
      isOpen
      onOpenChange={(open) => {
        if (!open) onCancel();
      }}
      purpose="form"
      data-testid="engine-dialog"
    >
      <DialogHeader
        density="overlay"
        title={un ? t("local-llm.engine-dialog.title.uninstall") : t("local-llm.engine-dialog.title.install")}
        subtitle={
          plan.version
            ? t("local-llm.engine-dialog.subtitle.version", { name: plan.name, version: plan.version })
            : t("local-llm.engine-dialog.subtitle.uninstalled", { name: plan.name })
        }
        onOpenChange={(open) => {
          if (!open) onCancel();
        }}
      />

      <DialogBody>
        {localizePlanBlockers(plan, t).map((b) => (
          <ErrorCode
            key={b}
            tone="error"
            title={
              un
                ? t("local-llm.engine-dialog.blocked.uninstall_body")
                : t("local-llm.engine-dialog.blocked.install_body")
            }
            remedy={b}
            displayCode="LLM-1010"
            programCode="provider.engine.operation_blocked"
            data-testid="engine-dialog-blocker"
          />
        ))}

        <KeyValueList items={items} isLastDividerHidden data-testid="engine-dialog-kv" />

        {un && !plan.blockers.length && (
          <Banner
            tier="note"
            status="warning"
            title={t("local-llm.engine-dialog.uninstall.title")}
            description={t("local-llm.engine-dialog.uninstall.body")}
            data-testid="engine-dialog-uninstall-note"
          />
        )}
      </DialogBody>

      <DialogFooter xstyle={styles.footerWrap}>
        {plan.home ? (
          <Button
            size="sm"
            variant="ghost"
            xstyle={styles.footerLead}
            onClick={() => window.open(plan.home!, "_blank", "noopener")}
            title={plan.home}
            data-testid="engine-dialog-home"
          >
            {t("local-llm.engine-dialog.open-home")}
          </Button>
        ) : null}
        <HStack gap={2} xstyle={styles.footerActions}>
          <Button
            variant="secondary"
            size="dialog"
            onClick={onCancel}
            disabled={busy}
            data-autofocus=""
            data-testid="engine-dialog-cancel"
          >
            {t("local-llm.engine-dialog.cancel")}
          </Button>
          <Button
            variant={un ? "destructive" : "primary"}
            size="dialog"
            onClick={onConfirm}
            disabled={busy || !plan.can_proceed}
            title={plan.can_proceed ? plan.command : plan.blockers[0]}
            data-testid="engine-dialog-confirm"
          >
            {busy
              ? un
                ? t("local-llm.engine-dialog.busy.uninstall")
                : t("local-llm.engine-dialog.busy.install")
              : un
                ? t("local-llm.engine-dialog.confirm.uninstall")
                : t("local-llm.engine-dialog.confirm.install")}
          </Button>
        </HStack>
      </DialogFooter>
    </Dialog>
  );
}
