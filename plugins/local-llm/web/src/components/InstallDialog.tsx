import { useMemo, useState } from "react";
import {
  Badge,
  Banner,
  Button,
  Dialog,
  DialogBody,
  DialogFooter,
  DialogHeader,
  HStack,
  KeyValueList,
  Select,
  Skeleton,
  Text,
  VStack,
  formatBytes,
  type BadgeProps,
  type KeyValueItem,
} from "@soiadeck/ui-system-ts";
import type { MarketFit, MarketMachine, MarketModel } from "../types/dto";
import { usePluginMessages } from "../i18n";
import { FIT_LABEL_KEYS, type FitToneKey } from "../i18n/fit-labels";
import { engineFit } from "./install-engine-fit";
import { dialogStyles as styles } from "./dialogs.stylex";

const FIT_BADGE_VARIANT: Record<FitToneKey, NonNullable<BadgeProps["variant"]>> = {
  "local-llm.install-dialog.fit.roomy": "green",
  "local-llm.install-dialog.fit.ok": "cyan",
  "local-llm.install-dialog.fit.tight": "orange",
  "local-llm.install-dialog.fit.over": "red",
};

type InstallDir = MarketMachine["models_dirs"][number];

function InstallDestField({
  dirs,
  dir,
  picked,
  modelId,
  machineLoading,
  machineError,
  busy,
  onChangeDir,
}: {
  dirs: InstallDir[];
  dir: string;
  picked: InstallDir | undefined;
  modelId: string;
  machineLoading: boolean;
  machineError: string | null;
  busy: boolean;
  onChangeDir: (next: string) => void;
}) {
  const { t, locale } = usePluginMessages();
  const bytesUnknown = t("local-llm.install-dialog.bytes.unknown");
  return (
    <VStack xstyle={styles.dirOptionWrap}>
      {machineLoading ? (
        <Skeleton w={180} h={16} data-testid="install-dialog-dest-skeleton" />
      ) : machineError ? (
        <Text as="span" data-testid="install-dialog-dest-error">
          {t("local-llm.install-dialog.dest.error")}
        </Text>
      ) : dirs.length > 1 ? (
        <Select
          label={t("local-llm.install-dialog.dest.label")}
          isLabelHidden
          width="100%"
          value={dir}
          isDisabled={busy}
          onChange={(next) => onChangeDir(next ?? "")}
          options={dirs.map((d) => ({
            value: d.path,
            label: t("local-llm.install-dialog.dest.option", {
              path: d.path,
              free: formatBytes(d.free_bytes, { locale, style: "compact", empty: bytesUnknown }),
              readonly: d.writable ? "" : t("local-llm.install-dialog.dest.readonly"),
            }),
            disabled: !d.writable,
          }))}
        />
      ) : dirs.length === 1 ? (
        <HStack xstyle={styles.inlineStack}>
          <Text as="span" type="code" xstyle={styles.wrapCode}>
            {dirs[0].path}
          </Text>
          <Text as="span" type="supporting" color="secondary">
            {t("local-llm.install-dialog.dest.free", {
              free: formatBytes(dirs[0].free_bytes, { locale, style: "compact", empty: bytesUnknown }),
            })}
          </Text>
        </HStack>
      ) : (
        <Text as="span" color="secondary" data-testid="install-dialog-dest-empty">
          {t("local-llm.install-dialog.dest.none")}
        </Text>
      )}
      {picked && (
        <Text display="block" type="code" color="secondary" xstyle={styles.wrapCode}>
          → {picked.path}/{modelId.split("/").pop()}
        </Text>
      )}
    </VStack>
  );
}

function InstallAfterFreeField({
  machineLoading,
  afterFreeBytes,
}: {
  machineLoading: boolean;
  afterFreeBytes: number | null;
}) {
  const { t, locale } = usePluginMessages();
  const bytesUnknown = t("local-llm.install-dialog.bytes.unknown");
  if (machineLoading) return <Skeleton w={96} h={16} />;
  if (afterFreeBytes == null) return <>{bytesUnknown}</>;
  if (afterFreeBytes < 0) {
    return (
      <Text as="span" xstyle={styles.fitDanger}>
        {t("local-llm.install-dialog.after-free.short", {
          short: formatBytes(Math.abs(afterFreeBytes), { locale, style: "compact", empty: bytesUnknown }),
        })}
      </Text>
    );
  }
  return <>{formatBytes(afterFreeBytes, { locale, style: "compact", empty: bytesUnknown })}</>;
}

function InstallMachineField({
  machineLoading,
  machineError,
  fit,
  fitKey,
}: {
  machineLoading: boolean;
  machineError: string | null;
  fit: MarketFit | null;
  fitKey: FitToneKey | null;
}) {
  const { t } = usePluginMessages();
  if (machineLoading) return <Skeleton w={120} h={16} />;
  if (machineError) return <>{t("local-llm.install-dialog.machine.error", { error: machineError })}</>;
  if (!fitKey) return <>{t("local-llm.install-dialog.machine.unknown")}</>;
  return (
    <HStack xstyle={styles.inlineStack}>
      <Badge tier="chip" variant={FIT_BADGE_VARIANT[fitKey]}>
        {t(fitKey)}
      </Badge>
      {fit?.note ? (
        <Text as="span" type="supporting" color="secondary">
          {fit.note}
        </Text>
      ) : null}
    </HStack>
  );
}

function InstallEngineField({
  machineLoading,
  machineError,
  need,
  engUnknown,
  engMissing,
}: {
  machineLoading: boolean;
  machineError: string | null;
  need: string;
  engUnknown: boolean;
  engMissing: boolean;
}) {
  const { t } = usePluginMessages();
  if (machineLoading) return <Skeleton w={140} h={16} />;
  if (machineError) return <>{t("local-llm.install-dialog.engine.error")}</>;
  if (engUnknown) return <>{t("local-llm.install-dialog.engine.unknown", { need })}</>;
  if (engMissing) return <>{t("local-llm.install-dialog.engine.missing", { need })}</>;
  return <>{t("local-llm.install-dialog.engine.ready", { need })}</>;
}

function InstallDialogBanners({
  notEnough,
  over,
  estimated,
  sizeBytes,
  freeBytes,
}: {
  notEnough: boolean;
  over: boolean;
  estimated: boolean;
  sizeBytes: number | null | undefined;
  freeBytes: number | null | undefined;
}) {
  const { t, locale } = usePluginMessages();
  const bytesUnknown = t("local-llm.install-dialog.bytes.unknown");
  return (
    <>
      {notEnough && (
        <Banner
          tier="note"
          status="warning"
          title={t("local-llm.install-dialog.space.title")}
          description={t("local-llm.install-dialog.space.body", {
            need: formatBytes(Math.round((sizeBytes ?? 0) * 1.1), {
              locale,
              style: "compact",
              empty: bytesUnknown,
            }),
            free: formatBytes(freeBytes, { locale, style: "compact", empty: bytesUnknown }),
          })}
          data-testid="install-dialog-space-banner"
        />
      )}

      {over && (
        <Banner
          tier="note"
          status="error"
          title={t(estimated ? "local-llm.install-dialog.over.memory-notice" : "local-llm.install-dialog.over.title")}
          description={t("local-llm.install-dialog.over.body")}
          data-testid="install-dialog-over-banner"
        />
      )}
    </>
  );
}

type PluginT = ReturnType<typeof usePluginMessages>["t"];

function buildInstallItems({
  t,
  model,
  machine,
  dirs,
  dir,
  picked,
  machineLoading,
  machineError,
  busy,
  afterFreeBytes,
  fitKey,
  onChangeDir,
}: {
  t: PluginT;
  model: MarketModel;
  machine: MarketMachine | null;
  dirs: InstallDir[];
  dir: string;
  picked: InstallDir | undefined;
  machineLoading: boolean;
  machineError: string | null;
  busy: boolean;
  afterFreeBytes: number | null;
  fitKey: FitToneKey | null;
  onChangeDir: (next: string) => void;
}): KeyValueItem[] {
  const fit = model.machine_fit;
  const eng = engineFit(machine, model.format);
  const dlText =
    machine?.downloader === "aria2c"
      ? t("local-llm.install-dialog.download.aria2c")
      : machine?.downloader === "urllib"
        ? t("local-llm.install-dialog.download.urllib")
        : t("local-llm.install-dialog.download.auto");
  const sources = Array.isArray(model.sources) ? model.sources : [];
  const sourceLabel = sources.includes("hf")
    ? `HuggingFace · huggingface.co/${model.id}`
    : `${t("local-llm.install-dialog.source.modelscope")} · modelscope.cn/${model.id}`;

  const items: KeyValueItem[] = [
    {
      key: "model-id",
      label: t("local-llm.install-dialog.model_id"),
      mono: true,
      value: (
        <Text as="span" type="code" xstyle={styles.wrapCode}>
          {model.id}
        </Text>
      ),
    },
    {
      key: "source",
      label: t("local-llm.install-dialog.source"),
      value: (
        <Text as="span" xstyle={styles.wrapCode}>
          {sourceLabel}
        </Text>
      ),
    },
    {
      key: "dest",
      label: t("local-llm.install-dialog.dest"),
      value: (
        <InstallDestField
          dirs={dirs}
          dir={dir}
          picked={picked}
          modelId={model.id}
          machineLoading={machineLoading}
          machineError={machineError}
          busy={busy}
          onChangeDir={onChangeDir}
        />
      ),
    },
    {
      key: "size",
      label: t("local-llm.install-dialog.size"),
      value:
        model.size_bytes == null ? (
          t("local-llm.install-dialog.size.unknown")
        ) : (
          <>
            {model.size_human}
            {` · ${model.format || t("local-llm.install-dialog.size.format-unknown")}${model.quant_bits ? ` · ${model.quant_bits}bit` : ""}`}
          </>
        ),
    },
    {
      key: "after-free",
      label: t("local-llm.install-dialog.after_free"),
      value: <InstallAfterFreeField machineLoading={machineLoading} afterFreeBytes={afterFreeBytes} />,
    },
    {
      key: "license",
      label: t("local-llm.install-dialog.license"),
      value: model.license || t("local-llm.market.unknown"),
    },
    {
      key: "machine",
      label: t("local-llm.install-dialog.machine"),
      value: (
        <InstallMachineField machineLoading={machineLoading} machineError={machineError} fit={fit} fitKey={fitKey} />
      ),
    },
  ];

  if (eng.need) {
    items.push({
      key: "engine",
      label: t("local-llm.install-dialog.engine"),
      value: (
        <InstallEngineField
          machineLoading={machineLoading}
          machineError={machineError}
          need={eng.need}
          engUnknown={eng.installed === null && !machineLoading && !machineError}
          engMissing={eng.installed === false}
        />
      ),
    });
  }

  items.push({
    key: "download",
    label: t("local-llm.install-dialog.download"),
    value: t("local-llm.install-dialog.download.body", {
      text: dlText,
      source: sources.includes("hf") ? "HuggingFace" : t("local-llm.install-dialog.source.modelscope"),
    }),
  });

  return items;
}

export function InstallDialog({
  model,
  machine,
  machineLoading,
  machineError,
  busy,
  onCancel,
  onConfirm,
}: {
  model: MarketModel;
  machine: MarketMachine | null;
  machineLoading: boolean;
  machineError: string | null;
  busy: boolean;
  onCancel: () => void;
  onConfirm: (dir: string) => void;
}) {
  const { t } = usePluginMessages();
  const dirs = useMemo(() => machine?.models_dirs ?? [], [machine]);
  const [selectedDir, setDir] = useState<string>("");
  const dir = selectedDir || (dirs.find((d) => d.writable) ?? dirs[0])?.path || "";

  const fit = model.machine_fit;
  const fitKey = fit ? FIT_LABEL_KEYS[fit.label] : null;
  const over = fitKey === "local-llm.install-dialog.fit.over";
  const picked = dirs.find((d) => d.path === dir);
  const notEnough =
    model.size_bytes != null && picked?.free_bytes != null && picked.free_bytes < model.size_bytes * 1.1;
  const afterFreeBytes =
    model.size_bytes != null && picked?.free_bytes != null ? picked.free_bytes - model.size_bytes : null;
  const canContinueWithoutMachine = Boolean(machineError);
  const canConfirm =
    !busy && (canContinueWithoutMachine ? true : dirs.length > 0 && Boolean(dir) && Boolean(picked?.writable));

  const unknownItems: string[] = [];
  if (model.size_bytes == null) unknownItems.push(t("local-llm.install-dialog.unknown.size"));
  if (machineError) unknownItems.push(t("local-llm.install-dialog.unknown.machine"));
  unknownItems.push(t("local-llm.install-dialog.unknown.hash"));

  const items = buildInstallItems({
    t,
    model,
    machine,
    dirs,
    dir,
    picked,
    machineLoading,
    machineError,
    busy,
    afterFreeBytes,
    fitKey,
    onChangeDir: setDir,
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
      data-testid="install-dialog"
    >
      <DialogHeader
        density="overlay"
        title={t("local-llm.install-dialog.title")}
        subtitle={model.id}
        onOpenChange={(open) => {
          if (!open) onCancel();
        }}
      />

      <DialogBody>
        <KeyValueList items={items} isLastDividerHidden data-testid="install-dialog-kv" />

        <VStack xstyle={styles.unknownList} data-testid="install-dialog-unknowns">
          <Text as="div" type="supporting" weight="semibold" color="secondary" xstyle={styles.sectionHeading}>
            {t("local-llm.install-dialog.unknown.title")}
          </Text>
          {unknownItems.map((item) => (
            <Text as="p" type="supporting" color="secondary" xstyle={styles.paragraph} key={item}>
              {item}
            </Text>
          ))}
        </VStack>

        <InstallDialogBanners
          notEnough={notEnough}
          over={over}
          estimated={Boolean(machine && (machine.memory_kind === "estimated" || machine.is_apple_silicon === false))}
          sizeBytes={model.size_bytes}
          freeBytes={picked?.free_bytes}
        />
      </DialogBody>

      <DialogFooter>
        <Button
          variant="secondary"
          size="dialog"
          onClick={onCancel}
          disabled={busy}
          data-autofocus=""
          data-testid="install-dialog-cancel"
        >
          {t("local-llm.install-dialog.cancel")}
        </Button>
        <Button
          variant={over ? "destructive" : "primary"}
          size="dialog"
          onClick={() => onConfirm(dir)}
          disabled={!canConfirm}
          title={canContinueWithoutMachine ? t("local-llm.install-dialog.machine-missing.title") : undefined}
          data-testid="install-dialog-confirm"
        >
          {busy ? t("local-llm.install-dialog.busy") : t("local-llm.install-dialog.confirm")}
        </Button>
      </DialogFooter>
    </Dialog>
  );
}
