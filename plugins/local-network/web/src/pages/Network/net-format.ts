import type { usePluginMessages } from "../../i18n";

export const fmtRate = (k: number | null | undefined) =>
  k == null
    ? "–"
    : k >= 1000
      ? `${(k / 1000).toFixed(k >= 10000 ? 0 : 1)} Mbps`
      : `${k.toFixed(k >= 100 ? 0 : 1)} kbps`;

export const splitRate = (k: number | null | undefined): [string, string] => {
  if (k == null) return ["–", ""];
  return k >= 1000 ? [(k / 1000).toFixed(k >= 10000 ? 0 : 1), "Mbps"] : [k.toFixed(k >= 100 ? 0 : 1), "kbps"];
};

export const fmtBytes = (b: number | null | undefined) => {
  if (b == null || b <= 0) return "—";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let v = b;
  while (v >= 1024 && i < u.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v.toFixed(i === 0 ? 0 : v >= 100 ? 0 : 1)} ${u[i]}`;
};

export const splitBytes = (b: number): [string, string] => {
  const s = fmtBytes(b);
  if (s === "—") return ["—", ""];
  const [n, unit] = s.split(" ");
  return [n, unit];
};

export const kbToKBs = (k: number | null | undefined) =>
  k == null ? "–" : k / 8 >= 1000 ? `${(k / 8000).toFixed(1)} MB/s` : `${(k / 8).toFixed(1)} KB/s`;

export const clock = (ts: number) => {
  const d = new Date(ts * 1000);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
};

export const pickTicks = <T>(points: T[], label: (p: T) => string, every = 5) =>
  points
    .filter((_, i, a) => a.length > 2 && (i === 0 || i === a.length - 1 || i % Math.ceil(a.length / every) === 0))
    .map(label);

type Translate = ReturnType<typeof usePluginMessages>["t"];

export function jitterVerdict(
  h: { latency_jitter_ms: number | null; latency_avg_ms: number | null },
  t: Translate,
): { label: string; cls: "ok" | "warn" | "bad" | "na"; why: string } {
  const j = h.latency_jitter_ms;
  const a = h.latency_avg_ms;
  if (j == null || a == null || a <= 0) {
    return {
      label: t("local-network.network.verdict.no_sample"),
      cls: "na",
      why: t("local-network.network.verdict.no_sample_why"),
    };
  }
  const r = j / a;
  const why = t("local-network.network.verdict.why", { jitter: j, avg: a, percent: (r * 100).toFixed(0) });
  if (r <= 0.1) return { label: t("local-network.network.verdict.stable"), cls: "ok", why };
  if (r <= 0.25) return { label: t("local-network.network.verdict.occasional"), cls: "warn", why };
  return { label: t("local-network.network.verdict.volatile"), cls: "bad", why };
}

export function ageNote(epoch: number, t: Translate) {
  const days = Math.floor((Date.now() / 1000 - epoch) / 86400);
  if (days < 180) return "";
  return t("local-network.network.apps.geo_age", { years: (days / 365).toFixed(1) });
}
