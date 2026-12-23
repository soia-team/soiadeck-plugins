import type { PluginHomeHost } from "@soiadeck/plugin-api-ts";
import { HStack, SegmentBar, Text, Token, VStack, formatBytes, type ChartTone } from "@soiadeck/ui-system-ts";
import type { Machine } from "@soiadeck/client-sdk-ts/types";
import { usePluginMessages } from "../i18n";
import type { Model } from "../types/dto";

const MODEL_TONES: readonly ChartTone[] = ["cyan", "purple", "pink"];

export function MemoryBar({
  machine,
  running,
  allModels,
  t,
}: {
  machine: Machine | null;
  running: Model[];
  allModels: Model[];
  t: PluginHomeHost["t"];
}) {
  const { t: tt, locale } = usePluginMessages();
  const total = machine?.mem_total_gb;
  const used = machine?.mem_used_gb;
  if (!total || used == null) return null;
  const binary = (gb: number) => formatBytes(gb * 1024 ** 3, { locale, style: "binary" });

  const seen = new Set<number>();
  const segs = running
    .map((m, i) => {
      const pid = m.runtime?.pid ?? null;
      if (pid != null) {
        if (seen.has(pid)) return null;
        seen.add(pid);
      }
      const mb = m.runtime?.rss_mb;
      const bytes = mb != null ? mb * 1024 * 1024 : m.size_bytes || 0;
      return {
        name: m.name,
        bytes,
        gb: bytes / 1024 ** 3,
        tone: MODEL_TONES[i % MODEL_TONES.length],
      };
    })
    .filter((s): s is { name: string; bytes: number; gb: number; tone: ChartTone } => Boolean(s && s.gb > 0));
  const modelGb = segs.reduce((s, x) => s + x.gb, 0);
  const otherGb = Math.max(0, used - modelGb);
  const free = total - used;

  const LOAD_FACTOR = 1.6;
  const idleSizes = allModels
    .filter((m) => !m.running)
    .map((m) => ((m.size_bytes || 0) / 1e9) * LOAD_FACTOR)
    .filter(Boolean);
  const smallestIdle = idleSizes.length ? Math.min(...idleSizes) : null;
  const fits = smallestIdle != null && free > smallestIdle;
  const freeLabel = fits
    ? t("platform.memory-bar.room-for-another-model")
    : t("platform.memory-bar.another-model-would-exceed-capacity");

  const title = t("platform.memory-bar.resident-memory-usage");
  const systemHint = tt("local-llm.models.memory-bar.system", { size: binary(otherGb) });

  return (
    <VStack gap={1.5} data-testid="local-llm-memory-bar">
      <HStack gap={2} vAlign="center" justify="between">
        <Text type="supporting">{title}</Text>
        <Text type="supporting" color="secondary" hasTabularNumbers>
          {tt("local-llm.models.memory-bar.summary", {
            used: binary(used),
            total: binary(total),
            free: binary(free),
          })}
        </Text>
      </HStack>
      <SegmentBar
        ariaLabel={title}
        total={total}
        segments={[
          ...segs.map((s, i) => ({
            value: s.gb,
            label: s.name,
            tone: s.tone,
            hint: `${s.name} ${formatBytes(s.bytes, { locale, style: "binary" })}`,
            legendLabel: `${s.name.length > 14 ? s.name.slice(0, 13) + "…" : s.name} ${formatBytes(s.bytes, { locale, style: "binary" })}`,
            hideInLegend: i >= 2,
          })),
          {
            value: otherGb,
            label: systemHint,
            tone: "track" as const,
            hint: systemHint,
            legendLabel: tt("local-llm.models.memory-bar.system-short", { size: binary(otherGb) }),
          },
        ]}
        legendEnd={
          smallestIdle != null ? <Token label={freeLabel} color={fits ? "green" : "orange"} size="sm" /> : undefined
        }
      />
    </VStack>
  );
}
