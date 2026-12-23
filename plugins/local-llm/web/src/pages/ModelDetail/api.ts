import { apiPath } from "../../api/plugin";
import { cacheLoad } from "../../cache/host";
import { platform } from "../../state/platform";
import type { Model } from "../../types/dto";
import type { ModelHistoryResponse } from "./types";

export const fetchModelDetail = (name: string, force: boolean) =>
  cacheLoad<Model>(
    ["models", "detail", name, force ? "refresh" : "read"],
    apiPath("/models/detail"),
    force ? { name, refresh: 1 } : { name },
  );

const MACHINE_SPAN_S = 14 * 24 * 60 * 60;
const MACHINE_POINT_LIMIT = 288;

/** The whole-machine GPU curve is the platform's; without it only that curve is left empty. */
async function withMachineGpu(history: ModelHistoryResponse): Promise<ModelHistoryResponse> {
  if (!("from_ts" in history) || !(history.bucket_seconds > 0)) return history;
  const to = history.to_ts;
  const from = Math.max(history.from_ts, to - MACHINE_SPAN_S);
  if (to - from < 60) return history;
  const points = Math.min(MACHINE_POINT_LIMIT, Math.ceil((to - from) / history.bucket_seconds));
  try {
    const range = { from: Math.floor(from * 1000), to: Math.floor(to * 1000), points };
    const machine = (await platform().readMachineHistory(range)) as unknown as {
      points: Array<{ ts: number; gpu_pct: number | null }>;
    };
    const series = machine.points.map((point) => ({
      ts: Math.floor(point.ts / 1000),
      gpu_avg: point.gpu_pct,
      gpu_peak: null,
      n: 1,
    }));
    return { ...history, gpu_series: series };
  } catch {
    return history;
  }
}

export const fetchModelHistory = async (name: string, hours: number) =>
  withMachineGpu(
    await cacheLoad<ModelHistoryResponse>(["models", "history", name, hours], apiPath("/history/model"), {
      model: name,
      hours,
    }),
  );
