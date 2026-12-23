import { MetricCard } from "@soiadeck/ui-system-ts";
import type { NetMetric, NetMetricKey } from "./net-metrics";

export function NetMetricGrid({ metrics, onOpen }: { metrics: NetMetric[]; onOpen: (key: NetMetricKey) => void }) {
  return (
    <>
      {metrics.map((m) => (
        <MetricCard
          key={m.key}
          data-testid="net-now-card"
          data-metric={m.key}
          label={m.label}
          icon={m.icon}
          tone={m.tone}
          sub={m.sub}
          value={m.value}
          unit={m.unit}
          tail={m.tail}
          badge={m.badge}
          stats={m.stats}
          points={m.points}
          onOpen={() => onOpen(m.key)}
        />
      ))}
    </>
  );
}
