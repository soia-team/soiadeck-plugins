import {
  Badge,
  Banner,
  Button,
  Card,
  CardHead,
  DirectoryField,
  Grid,
  HStack,
  Icon,
  IconTile,
  InlineLabel,
  KeyValueList,
  SdClose,
  SdCube,
  Skeleton,
  StackItem,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import type { KeyValueItem } from "@soiadeck/ui-system-ts";
import { ErrorCodeNotice } from "@soiadeck/error-view-ts";
import { usePluginMessages } from "../../i18n";
import type { BaseEnvResponse, EnginesResponse } from "../../types/dto";
import { localizeBaseMethod, localizeToolWhy, localizeVenvSource } from "../../lib/engine-i18n";
import { enginesStyles as styles } from "./engines.stylex";

interface VenvConfirmProps {
  path: string;
  busy: boolean;
  pickDirectory: (() => Promise<string | null>) | null;
  onPathChange: (value: string) => void;
  onCreate: () => void;
  onCancel: () => void;
}

function VenvConfirm({ path, busy, pickDirectory, onPathChange, onCreate, onCancel }: VenvConfirmProps) {
  const { t } = usePluginMessages();
  return (
    <VStack surface="quiet" gap={2} xstyle={styles.venvConfirm} data-testid="engines-venv-confirm">
      <StackItem xstyle={styles.venvField}>
        <DirectoryField
          label={t("local-llm.engines.venv.confirm.label")}
          value={path}
          disabled={busy}
          onChange={onPathChange}
          onPick={pickDirectory}
        />
      </StackItem>
      <HStack gap={2} wrap="wrap" align="center">
        <Button size="sm" variant="primary" disabled={busy || !path.trim()} onClick={onCreate}>
          {busy ? t("local-llm.engines.venv.confirm.creating") : t("local-llm.engines.venv.confirm.submit")}
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={onCancel}>
          {t("local-llm.engines.venv.confirm.cancel")}
        </Button>
      </HStack>
    </VStack>
  );
}

function BaseEnvCard({
  base,
  baseLoading,
  baseError,
  onRescan,
}: {
  base: BaseEnvResponse | null;
  baseLoading: boolean;
  baseError: unknown;
  onRescan: () => void;
}) {
  const { t } = usePluginMessages();
  return (
    <Card data-testid="engines-base">
      <CardHead icon="layers" title={t("local-llm.engines.base.title")} sub={t("local-llm.engines.base.subtitle")} />
      {baseLoading && !base ? (
        <VStack gap={2}>
          <Skeleton w="100%" h={74} />
          <Skeleton w="100%" h={74} />
          <Skeleton w="70%" h={16} />
        </VStack>
      ) : base ? (
        <VStack gap={2.5} minWidthZero>
          {base.ready_methods.length === 0 && (
            <Banner tier="note" status="warning" title={t("local-llm.engines.base.summary.none")} />
          )}
          {base.methods.map((m) => {
            const loc = localizeBaseMethod(m, base, t);
            return (
              <VStack surface="quiet" gap={1} xstyle={styles.envCard} key={m.id}>
                <HStack align="center" justify="between" gap={2}>
                  <Text as="span" type="label" weight="semibold">
                    {loc.name}
                  </Text>
                  <Badge tier="status" dot variant={m.ready ? "green" : "orange"}>
                    {m.ready ? t("local-llm.engines.method.ready") : t("local-llm.engines.method.missing")}
                  </Badge>
                </HStack>
                <Text as="div" display="block" type="supporting" color="secondary" xstyle={styles.engineWrap}>
                  {loc.note}
                </Text>
                <Text as="div" display="block" type="supporting" color="secondary" xstyle={styles.engineWrap}>
                  {t("local-llm.engines.method.covers", {
                    covers: m.covers.join(t("local-llm.gateway.list-separator")) || "—",
                    impact: loc.impact,
                  })}
                </Text>
              </VStack>
            );
          })}
          <HStack gap={3} wrap="wrap" align="center">
            {base.tools.map((tool) => (
              <InlineLabel
                key={tool.name}
                tone={tool.installed ? "ok" : "bad"}
                icon={tool.installed ? <Icon name="check" size={14} /> : <Icon icon={SdClose} size={14} />}
              >
                <Text
                  as="span"
                  type="supporting"
                  color="inherit"
                  title={
                    tool.installed
                      ? (tool.version ?? tool.path ?? undefined)
                      : localizeToolWhy(tool.name, tool.why, t, base.is_apple_silicon)
                  }
                >
                  {tool.name}
                </Text>
              </InlineLabel>
            ))}
          </HStack>
        </VStack>
      ) : (
        <VStack gap={2} minWidthZero>
          <Banner
            tier="note"
            status="warning"
            title={t("local-llm.engines.base.probe-failed.title")}
            description={t("local-llm.engines.base.probe-failed.body")}
          />
          {baseError != null && (
            <HStack gap={2} align="center">
              <Button size="sm" variant="secondary" onClick={onRescan}>
                {t("local-llm.engines.rescan")}
              </Button>
            </HStack>
          )}
        </VStack>
      )}
    </Card>
  );
}

function PythonEnvCard({
  venv,
  base,
  baseError,
  venvConfirm,
  venvPath,
  venvBusy,
  venvMsg,
  venvError,
  pickDirectory,
  onStartCreate,
  onPathChange,
  onCreate,
  onCancelCreate,
  onDismissMsg,
}: {
  venv: EnginesResponse["venv"];
  base: BaseEnvResponse | null;
  baseError: unknown;
  venvConfirm: boolean;
  venvPath: string;
  venvBusy: boolean;
  venvMsg: { text: string; bad?: boolean } | null;
  venvError: unknown;
  pickDirectory: (() => Promise<string | null>) | null;
  onStartCreate: () => void;
  onPathChange: (value: string) => void;
  onCreate: () => void;
  onCancelCreate: () => void;
  onDismissMsg: () => void;
}) {
  const { t } = usePluginMessages();
  const packages = base?.venv.packages ?? [];
  const half = Math.ceil(packages.length / 2);
  const leftPackages: KeyValueItem[] = packages
    .slice(0, half)
    .map((p) => ({ key: p.name, label: p.name, value: p.version, mono: true }));
  const rightPackages: KeyValueItem[] = packages
    .slice(half)
    .map((p) => ({ key: p.name, label: p.name, value: p.version, mono: true }));

  const probeUnknown = baseError != null && !base;
  const tileStatus = probeUnknown || !venv.exists ? "warn" : "ok";
  const badgeVariant = probeUnknown || !venv.exists ? "orange" : "green";
  const statusLabel = probeUnknown
    ? t("local-llm.engines.venv.status.unknown")
    : venv.exists
      ? t("local-llm.engines.venv.status.ready")
      : t("local-llm.engines.venv.status.missing");

  const venvSource = localizeVenvSource(venv.source, t);
  const metaLine = !venv.exists
    ? t("local-llm.engines.venv.meta.missing", { source: venvSource })
    : packages.length > 0
      ? t("local-llm.engines.venv.meta.source-packages", { source: venvSource, count: packages.length })
      : t("local-llm.engines.venv.meta.source", { source: venvSource });

  return (
    <Card data-testid="engines-venv">
      <CardHead icon={SdCube} title={t("local-llm.engines.venv.label")} sub={t("local-llm.engines.venv.subtitle")} />
      <VStack gap={3} minWidthZero>
        <HStack align="center" gap={3} minWidthZero>
          <IconTile icon={SdCube} size="sm" status={tileStatus} />
          <VStack gap={0.5} xstyle={styles.grow}>
            <Text as="div" display="block" type="code" xstyle={styles.engineWrap} title={venv.path}>
              {venv.path}
            </Text>
            <Text as="div" display="block" type="supporting" color="secondary" xstyle={styles.engineWrap}>
              {metaLine}
            </Text>
          </VStack>
          <Badge tier="status" dot variant={badgeVariant} xstyle={styles.engineBadge}>
            {statusLabel}
          </Badge>
        </HStack>

        {!venv.exists && !venvConfirm && (
          <HStack align="center" gap={2}>
            <Button
              size="sm"
              variant="secondary"
              disabled={venvBusy || !base || !base.venv.can_create}
              title={
                !base
                  ? t("local-llm.engines.venv.create.checking")
                  : !base.venv.can_create
                    ? t("local-llm.engines.venv.create.blocked")
                    : undefined
              }
              onClick={onStartCreate}
            >
              {t("local-llm.engines.venv.create")}
            </Button>
          </HStack>
        )}

        {!venv.exists && venvConfirm && (
          <VenvConfirm
            path={venvPath}
            busy={venvBusy}
            pickDirectory={pickDirectory}
            onPathChange={onPathChange}
            onCreate={onCreate}
            onCancel={onCancelCreate}
          />
        )}

        {venv.exists && packages.length > 0 && (
          <Grid xstyle={styles.venvPackages} data-testid="engines-venv-packages">
            <KeyValueList items={leftPackages} isLastDividerHidden />
            {rightPackages.length > 0 && <KeyValueList items={rightPackages} isLastDividerHidden />}
          </Grid>
        )}

        {venvMsg && (
          <Banner
            tier="note"
            status={venvMsg.bad ? "error" : "success"}
            title={venvMsg.text}
            isDismissable
            onDismiss={onDismissMsg}
          />
        )}
        {venvError != null && <ErrorCodeNotice error={venvError} />}

        <Text as="div" display="block" type="supporting" color="secondary" leading="caption">
          {t("local-llm.engines.venv.confirm.hint")}
        </Text>
      </VStack>
    </Card>
  );
}

export interface BaseEnvSectionProps {
  venv: EnginesResponse["venv"];
  showVenv?: boolean;
  base: BaseEnvResponse | null;
  baseLoading: boolean;
  baseError: unknown;
  venvConfirm: boolean;
  venvPath: string;
  venvBusy: boolean;
  venvMsg: { text: string; bad?: boolean } | null;
  venvError: unknown;
  pickDirectory: (() => Promise<string | null>) | null;
  onRescan: () => void;
  onStartCreate: () => void;
  onPathChange: (value: string) => void;
  onCreate: () => void;
  onCancelCreate: () => void;
  onDismissVenvMsg: () => void;
}

export function BaseEnvSection(props: BaseEnvSectionProps) {
  const showVenv = props.showVenv !== false;
  if (!showVenv) {
    return (
      <BaseEnvCard
        base={props.base}
        baseLoading={props.baseLoading}
        baseError={props.baseError}
        onRescan={props.onRescan}
      />
    );
  }
  return (
    <Grid xstyle={styles.twoCol}>
      <BaseEnvCard
        base={props.base}
        baseLoading={props.baseLoading}
        baseError={props.baseError}
        onRescan={props.onRescan}
      />
      <PythonEnvCard
        venv={props.venv}
        base={props.base}
        baseError={props.baseError}
        venvConfirm={props.venvConfirm}
        venvPath={props.venvPath}
        venvBusy={props.venvBusy}
        venvMsg={props.venvMsg}
        venvError={props.venvError}
        pickDirectory={props.pickDirectory}
        onStartCreate={props.onStartCreate}
        onPathChange={props.onPathChange}
        onCreate={props.onCreate}
        onCancelCreate={props.onCancelCreate}
        onDismissMsg={props.onDismissVenvMsg}
      />
    </Grid>
  );
}
