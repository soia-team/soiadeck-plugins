import { Fragment } from "react";
import {
  Banner,
  Button,
  Card,
  Dialog,
  DialogHeader,
  DirectoryField,
  Grid,
  HStack,
  StackItem,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import { useModelsDir } from "../hooks/use-models-dir";
import { usePluginMessages } from "../i18n";
import { planDirsSave } from "./manage-dir-save";
import { dialogStyles as styles } from "./dialogs.stylex";

const KIND_LABEL: Record<string, string> = { mlx: "MLX", gguf: "GGUF" };

const tailPath = (p: string) => {
  const seg = p.split("/").filter(Boolean);
  return seg.length <= 2 ? p : "…/" + seg.slice(-2).join("/");
};

function groupByKind(models: Array<{ name: string; kind: string; size_gb: number }>) {
  const m = new Map<string, typeof models>();
  for (const x of models) {
    const a = m.get(x.kind) ?? [];
    a.push(x);
    m.set(x.kind, a);
  }
  return [...m.entries()];
}

type ModelsDirHook = ReturnType<typeof useModelsDir>;
type DirRow = ModelsDirHook["rows"][number];

function ManageDirNotices({
  dups,
  changed,
  activeDirs,
  skippedAuto,
  msg,
  busy,
  onKeepAutoDiscovered,
  onDismissMsg,
  onReload,
}: {
  dups: ModelsDirHook["dups"];
  changed: boolean;
  activeDirs: readonly string[];
  skippedAuto: readonly string[];
  msg: ModelsDirHook["msg"];
  busy: ModelsDirHook["busy"];
  onKeepAutoDiscovered: () => void;
  onDismissMsg: () => void;
  onReload: () => void;
}) {
  const { t } = usePluginMessages();
  return (
    <>
      {dups.length > 0 && (
        <Banner
          tier="note"
          status="warning"
          title={t("local-llm.manage-dir.duplicate.title")}
          description={
            <>
              {dups.map((d) => (
                <Text as="span" display="block" key={d.name}>
                  {t("local-llm.manage-dir.duplicate.item", {
                    kept: tailPath(d.kept),
                    name: d.name,
                    skipped: tailPath(d.skipped),
                  })}
                </Text>
              ))}
              {t("local-llm.manage-dir.duplicate.body")}
            </>
          }
        />
      )}

      {changed && (
        <Text display="block" type="supporting" xstyle={styles.paragraph}>
          {t("local-llm.manage-dir.changed", {
            dirs: activeDirs.map((d) => tailPath(d)).join(" "),
          })}
        </Text>
      )}

      {skippedAuto.length > 0 && (
        <Text display="block" type="supporting" xstyle={styles.paragraph}>
          {t("local-llm.manage-dir.skipped", {
            count: skippedAuto.length,
            dirs: skippedAuto.map((d) => tailPath(d)).join(t("local-llm.common.list-separator")),
          })}
          <Button size="sm" variant="secondary" disabled={busy !== null} onClick={onKeepAutoDiscovered}>
            {t("local-llm.manage-dir.keep")}
          </Button>
          {t("local-llm.common.period")}
        </Text>
      )}

      {msg && (
        <ManageDirStatusBanner
          msg={msg}
          onDismiss={onDismissMsg}
          onReload={onReload}
          reloadLabel={t("local-llm.manage-dir.reload")}
        />
      )}
    </>
  );
}

function ManageDirCard({
  row,
  index,
  defaultPath,
  busy,
  pickDirectory,
  onChangePath,
  onProbe,
  onRemove,
}: {
  row: DirRow;
  index: number;
  defaultPath: string;
  busy: ModelsDirHook["busy"];
  pickDirectory: (() => Promise<string | null>) | null;
  onChangePath: (path: string) => void;
  onProbe: () => void;
  onRemove: () => void;
}) {
  const { t } = usePluginMessages();
  return (
    <Card
      variant="inset"
      title={<Text title={row.path}>{tailPath(row.path) || t("local-llm.manage-dir.dir.new")}</Text>}
      extra={
        row.probe === null
          ? t("local-llm.manage-dir.probe.unchecked")
          : row.probe.error
            ? t("local-llm.manage-dir.probe.unreadable")
            : t("local-llm.manage-dir.probe.count", { count: row.probe.count })
      }
    >
      <DirectoryField
        label={t("local-llm.manage-dir.dir.label")}
        value={row.path}
        disabled={busy !== null}
        placeholder={defaultPath}
        onChange={onChangePath}
        onPick={pickDirectory}
      />
      {row.probe && !row.probe.error && row.probe.count > 0 && (
        <Grid xstyle={styles.probeGrid}>
          {groupByKind(row.probe.models).map(([kind, ms]) => (
            <Fragment key={kind}>
              <Text as="span" type="supporting" color="disabled" weight="semibold">
                {KIND_LABEL[kind] ?? kind}
              </Text>
              <Text as="span">
                <Text as="span" hasTabularNumbers>
                  {ms.length}
                </Text>
                <Text as="span" color="secondary">
                  {" "}
                  {ms.map((m) => m.name).join(t("local-llm.common.list-separator"))}
                </Text>
              </Text>
            </Fragment>
          ))}
          {row.probe.truncated && (
            <>
              <StackItem as="span" />
              <Text as="span" color="disabled">
                {t("local-llm.manage-dir.probe.truncated")}
              </Text>
            </>
          )}
        </Grid>
      )}
      {row.probe?.error && (
        <Banner
          tier="note"
          status="warning"
          title={t("local-llm.manage-dir.probe.error", { error: row.probe.error })}
        />
      )}
      {row.probe && !row.probe.error && row.probe.count === 0 && (
        <Text display="block" type="supporting" xstyle={styles.paragraph}>
          {t("local-llm.manage-dir.probe.empty")}
        </Text>
      )}
      <HStack xstyle={styles.manageCardActs}>
        <Button size="sm" variant="secondary" disabled={busy !== null || !row.path.trim()} onClick={onProbe}>
          {busy === `probe:${index}` ? t("local-llm.manage-dir.checking") : t("local-llm.manage-dir.check")}
        </Button>
        <Button
          size="sm"
          variant="secondary"
          disabled={busy !== null}
          title={t("local-llm.manage-dir.remove.title")}
          onClick={onRemove}
        >
          {t("local-llm.manage-dir.remove")}
        </Button>
      </HStack>
    </Card>
  );
}

export function ManageDirDialog({
  onClose,
  pickDirectory = null,
}: {
  onClose: () => void;
  pickDirectory?: (() => Promise<string | null>) | null;
}) {
  const { t } = usePluginMessages();
  const {
    info,
    rows,
    dups,
    busy,
    msg,
    loadErr,
    plan,
    dirty,
    locked,
    changed,
    setPath,
    addRow,
    removeRow,
    resetRows,
    keepAutoDiscovered,
    probeOne,
    save,
    retryReload,
    clearMsg,
  } = useModelsDir({ t, tailPath, planSave: planDirsSave });

  const dirSource: Record<string, string> = {
    env: t("local-llm.manage-dir.source.env"),
    prefs: t("local-llm.manage-dir.source.prefs"),
    default: t("local-llm.manage-dir.source.default"),
  };

  return (
    <Dialog
      isOpen
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      purpose="form"
      width={680}
    >
      <VStack gap={3} xstyle={styles.dialogBody} data-testid="manage-dir-dialog">
        <DialogHeader
          title={t("local-llm.manage-dir.title")}
          subtitle={info ? (dirSource[info.source] ?? info.source) : t("local-llm.manage-dir.source.loading")}
          onOpenChange={(open) => {
            if (!open) onClose();
          }}
        />

        {loadErr && !info ? (
          <Banner tier="note" status="error" title={t("local-llm.manage-dir.load-error.title")} description={loadErr} />
        ) : !info ? (
          <Text display="block" type="supporting" color="disabled">
            {t("local-llm.manage-dir.loading")}
          </Text>
        ) : (
          <>
            <Text display="block" type="supporting" xstyle={styles.paragraph}>
              {t("local-llm.manage-dir.intro")}
              {locked && (
                <>
                  {" "}
                  {t("local-llm.manage-dir.intro.locked", {
                    env: info.env_name ?? "",
                    sep: info.env_sep ?? "",
                  })}
                </>
              )}
            </Text>

            <HStack xstyle={styles.manageActs}>
              <Button size="sm" variant="secondary" disabled={busy !== null} onClick={addRow}>
                {t("local-llm.manage-dir.add")}
              </Button>
              <Button variant="primary" onClick={save} disabled={busy !== null || !dirty}>
                {busy === "save" ? t("local-llm.manage-dir.saving") : t("local-llm.manage-dir.save")}
              </Button>
              <Button
                variant="secondary"
                disabled={busy !== null || rows.length === 0}
                title={t("local-llm.manage-dir.reset.title", { path: info.default })}
                onClick={resetRows}
              >
                {t("local-llm.manage-dir.reset")}
              </Button>
              <Text as="span" type="supporting" color="disabled" xstyle={styles.manageHint}>
                {t("local-llm.manage-dir.priority", { path: info.default })}
              </Text>
            </HStack>

            <ManageDirNotices
              dups={dups}
              changed={changed}
              activeDirs={info.active_dirs}
              skippedAuto={plan?.skippedAuto ?? []}
              msg={msg}
              busy={busy}
              onKeepAutoDiscovered={keepAutoDiscovered}
              onDismissMsg={clearMsg}
              onReload={retryReload}
            />

            <Grid xstyle={styles.manageCards}>
              {rows.length === 0 && (
                <Text display="block" type="supporting" color="disabled">
                  {t("local-llm.manage-dir.empty")}
                </Text>
              )}
              {rows.map((r, i) => (
                <ManageDirCard
                  key={i}
                  row={r}
                  index={i}
                  defaultPath={info.default}
                  busy={busy}
                  pickDirectory={pickDirectory}
                  onChangePath={(path) => setPath(i, path)}
                  onProbe={() => probeOne(i)}
                  onRemove={() => removeRow(i)}
                />
              ))}
            </Grid>
          </>
        )}

        <HStack gap={2} xstyle={styles.dialogActions}>
          <Button variant="ghost" onClick={onClose} data-testid="manage-dir-close">
            {t("local-llm.manage-dir.close")}
          </Button>
        </HStack>
      </VStack>
    </Dialog>
  );
}

function ManageDirStatusBanner({
  msg,
  onDismiss,
  onReload,
  reloadLabel,
}: {
  msg: { text: string; bad?: boolean; reload?: boolean };
  onDismiss: () => void;
  onReload: () => void;
  reloadLabel: string;
}) {
  return (
    <Banner
      tier="note"
      status={msg.bad ? "error" : "success"}
      title={msg.text}
      isDismissable
      onDismiss={onDismiss}
      endContent={
        msg.reload ? (
          <Button size="sm" variant="secondary" onClick={onReload}>
            {reloadLabel}
          </Button>
        ) : undefined
      }
    />
  );
}
