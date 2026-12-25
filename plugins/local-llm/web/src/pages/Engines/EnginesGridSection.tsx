import {
  Badge,
  Button,
  Card,
  CardHead,
  Code,
  CopyValue,
  EmptyState,
  Grid,
  HStack,
  Icon,
  IconTile,
  SdDownload,
  Text,
  VStack,
  type IconTileStatus,
} from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../../i18n";
import { localizeAccel, localizeEngineDesc, localizeEngineHow } from "../../lib/engine-i18n";
import type { AccelRow, BaseEnvResponse, EngineRow } from "../../types/dto";
import { enginesStyles as styles } from "./engines.stylex";

const ENGINE_GLYPHS: Record<string, string> = {
  mlx_lm: "M",
  dflash: "D",
  omlx: "O",
  "llama.cpp": "L",
  ollama: "Ol",
  vllm: "V",
};

const ENGINE_TILE_STATUS: Record<string, IconTileStatus> = {
  mlx_lm: "info",
  dflash: "violet",
  omlx: "pink",
  "llama.cpp": "warn",
  ollama: "ok",
  vllm: "info",
};

function engineGlyph(name: string): string {
  return ENGINE_GLYPHS[name] ?? name.slice(0, 1).toUpperCase();
}

function engineTileStatus(name: string): IconTileStatus {
  return ENGINE_TILE_STATUS[name] ?? "neutral";
}

function unknownReason(
  engine: EngineRow,
  base: BaseEnvResponse | null,
  baseError: unknown,
  t: ReturnType<typeof usePluginMessages>["t"],
): string | null {
  if (engine.installed) return null;
  if (baseError != null && !base) {
    return t("local-llm.engines.card.unknown-reason.probe");
  }
  if (!base || !engine.manager) return null;
  const method = base.methods.find((m) => m.id === engine.manager);
  if (method && !method.ready) {
    return t("local-llm.engines.card.unknown-reason.method", { method: method.name });
  }
  return null;
}

function EngineCard({
  engine,
  unknownWhy,
  planningEngine,
  onAsk,
  onRescan,
  copyLabels,
}: {
  engine: EngineRow;
  unknownWhy: string | null;
  planningEngine: string | null;
  onAsk: (name: string, action: "install" | "uninstall") => void;
  onRescan: () => void;
  copyLabels: { copy: string; copied: string };
}) {
  const { t } = usePluginMessages();
  const isPlanning = planningEngine === engine.name;
  const anyPlanning = planningEngine !== null;
  const tileStatus = engineTileStatus(engine.name);
  const methodLabel = `${engine.manager ?? "—"}${engine.package ? ` · ${engine.package}` : ""}`;

  return (
    <Card
      variant="solid"
      radius="box"
      padded={false}
      xstyle={styles.engineCard}
      data-testid={`engine-card-${engine.name}`}
    >
      <VStack xstyle={styles.engineCardBody}>
        <HStack align="center" gap={2.5} minWidthZero>
          <IconTile
            size="row"
            status={tileStatus}
            letter={engineGlyph(engine.name)}
            data-testid={`engine-glyph-${engine.name}`}
            data-engine-tone={tileStatus}
          />
          <VStack gap={0} xstyle={styles.grow}>
            <Text as="div" display="block" family="mono" weight="semibold" xstyle={styles.truncate}>
              {engine.name}
            </Text>
            <Text as="div" display="block" type="supporting" color="secondary" xstyle={styles.truncate}>
              {engine.formats.join(" / ") || "—"}
            </Text>
          </VStack>
          {unknownWhy ? (
            <Badge tier="chip" variant="orange" xstyle={styles.engineBadge}>
              {t("local-llm.engines.card.unknown-badge")}
            </Badge>
          ) : engine.installed ? (
            <Badge tier="chip" variant="green" xstyle={styles.engineBadge}>
              {engine.version ?? t("local-llm.engines.card.installed")}
            </Badge>
          ) : (
            <Badge tier="chip" variant="neutral" xstyle={styles.engineBadge}>
              {t("local-llm.engines.card.not-installed")}
            </Badge>
          )}
        </HStack>

        <Text as="p" type="supporting" color="secondary" leading="caption" xstyle={styles.engineDesc}>
          {localizeEngineDesc(engine.name, engine.desc, t)}
        </Text>

        <VStack gap={1} minWidthZero>
          <Text as="span" type="supporting" color="secondary">
            {t("local-llm.engines.card.method")}
          </Text>
          <Code radius="chip" xstyle={styles.engineCode}>
            <Text
              as="span"
              type="supporting"
              family="mono"
              color="inherit"
              title={engine.path ?? localizeEngineHow(engine, t)}
            >
              {methodLabel}
            </Text>
          </Code>
        </VStack>

        {unknownWhy && (
          <Text as="p" type="supporting" color="secondary" xstyle={styles.engineWrap}>
            {unknownWhy}
          </Text>
        )}

        <HStack gap={1.5} wrap="wrap" align="center">
          {unknownWhy ? (
            <Button size="sm" variant="ghost" onClick={onRescan}>
              {t("local-llm.engines.rescan")}
            </Button>
          ) : isPlanning ? (
            <Button size="sm" variant="ghost" disabled>
              {t("local-llm.engines.card.planning")}
            </Button>
          ) : engine.installed ? (
            <Button size="sm" variant="ghost" disabled={anyPlanning} onClick={() => onAsk(engine.name, "uninstall")}>
              {t("local-llm.engines.card.uninstall")}
            </Button>
          ) : (
            <Button
              size="sm"
              variant="primary"
              disabled={anyPlanning}
              leading={<Icon icon={SdDownload} size={14} />}
              onClick={() => onAsk(engine.name, "install")}
            >
              {t("local-llm.engines.card.install")}
            </Button>
          )}
          {engine.upgrade_command && (
            <CopyValue value={engine.upgrade_command} appearance="inline" label={copyLabels.copy} labels={copyLabels} />
          )}
        </HStack>
      </VStack>
    </Card>
  );
}

export function EnginesGridSection({
  engines,
  accels,
  base,
  baseError,
  planningEngine,
  onAsk,
  onRefresh,
  onRescan,
}: {
  engines: EngineRow[];
  accels: AccelRow[];
  base: BaseEnvResponse | null;
  baseError: unknown;
  planningEngine: string | null;
  onAsk: (name: string, action: "install" | "uninstall") => void;
  onRefresh: () => void;
  onRescan: () => void;
}) {
  const { t } = usePluginMessages();
  const copyLabels = { copy: t("local-llm.engines.card.copy-command"), copied: t("local-llm.engines.card.copied") };

  return (
    <>
      <Card>
        <CardHead
          icon="engine"
          title={t("local-llm.engines.section.title")}
          sub={t("local-llm.engines.section.subtitle")}
        />
        {engines.length === 0 ? (
          <EmptyState
            iconTile
            icon={<Icon name="engine" size="lg" />}
            title={t("local-llm.engines.empty.title")}
            description={t("local-llm.engines.empty.description")}
            actions={
              <Button size="md" variant="primary" onClick={onRefresh} data-testid="engines-empty-refresh">
                {t("local-llm.engines.empty.action")}
              </Button>
            }
            data-testid="engines-empty"
          />
        ) : (
          <Grid xstyle={styles.engineGrid}>
            {engines.map((e) => (
              <EngineCard
                key={e.name}
                engine={e}
                unknownWhy={unknownReason(e, base, baseError, t)}
                planningEngine={planningEngine}
                onAsk={onAsk}
                onRescan={onRescan}
                copyLabels={copyLabels}
              />
            ))}
          </Grid>
        )}
      </Card>

      {accels.length > 0 && (
        <Grid xstyle={accels.length >= 3 ? styles.accelGrid3 : styles.accelGrid2}>
          {accels.map((a) => {
            const loc = localizeAccel(a, t);
            return (
              <Card key={a.name} data-testid={`accel-card-${a.name}`}>
                <VStack gap={2.5} minWidthZero>
                  <HStack align="center" gap={3} minWidthZero>
                    <IconTile icon="pluginBolt" size="sm" status={a.ready ? "info" : "warn"} />
                    <VStack gap={0.5} xstyle={styles.grow}>
                      <HStack align="center" gap={2} wrap="wrap">
                        <Text as="span" type="label" weight="semibold">
                          {loc.name}
                        </Text>
                        <Badge tier="chip" variant={a.ready ? "green" : "orange"}>
                          {a.ready ? t("local-llm.engines.accel.ready") : t("local-llm.engines.accel.missing")}
                        </Badge>
                      </HStack>
                      <Text as="div" display="block" type="supporting" color="secondary">
                        {t("local-llm.engines.accel.needs-line", { needs: loc.needs })}
                      </Text>
                    </VStack>
                  </HStack>
                  <Text as="p" type="supporting" color="secondary" leading="relaxed">
                    {loc.note}
                  </Text>
                </VStack>
              </Card>
            );
          })}
        </Grid>
      )}
    </>
  );
}
