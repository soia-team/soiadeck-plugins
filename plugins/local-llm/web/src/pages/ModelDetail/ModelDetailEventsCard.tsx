import { Banner, Card, CardHead, EmptyState, HStack, SdClock, Stack, StatusDot, Text } from "@soiadeck/ui-system-ts";
import type { PluginT } from "../../i18n";
import { LEVEL_VARIANT, stamp } from "./model-detail-format";
import { modelDetailStyles as s } from "./model-detail.stylex";
import type { ModelEvent } from "./types";

export function ModelDetailEventsCard({
  histNotice,
  events,
  t,
}: {
  histNotice: string | null;
  events: ModelEvent[];
  t: PluginT;
}) {
  return (
    <Card padded={false} data-testid="model-detail-events-card">
      <CardHead
        density="flush"
        icon={SdClock}
        title={t("local-llm.model-detail.events.title")}
        sub={
          histNotice
            ? t("local-llm.model-detail.history.unavailable")
            : events.length > 0
              ? t("local-llm.model-detail.events.count", { count: events.length })
              : undefined
        }
      />
      {histNotice ? (
        <Stack padding={4}>
          <Banner tier="note" status="warning" title={histNotice} />
        </Stack>
      ) : events.length === 0 ? (
        <EmptyState
          isCompact
          icon={<SdClock size={20} />}
          title={t("local-llm.model-detail.events.empty")}
          data-testid="model-detail-events-empty"
        />
      ) : (
        <Stack xstyle={s.eventList} data-testid="model-detail-events-list">
          {events.map((ev, idx) => (
            <HStack key={`${ev.ts}-${ev.kind}-${idx}`} xstyle={s.eventRow} data-testid="model-detail-event-row">
              <Text as="span" type="code" color="secondary" hasTabularNumbers xstyle={s.eventTime}>
                {stamp(ev.ts)}
              </Text>
              <StatusDot
                variant={LEVEL_VARIANT[ev.level] ?? "neutral"}
                label={t("local-llm.model-detail.events.level", { level: ev.level })}
              />
              <Text as="span" type="supporting" weight="semibold" xstyle={s.eventName}>
                {ev.name}
              </Text>
              <Text as="span" type="supporting" color="secondary" xstyle={s.eventNote}>
                {ev.note}
              </Text>
            </HStack>
          ))}
        </Stack>
      )}
    </Card>
  );
}
