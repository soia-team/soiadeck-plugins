import { formatBytes } from "@soiadeck/ui-system-ts";
import type { MarketModel, MarketQuantized, MarketSourceId } from "../../types/dto";
import type { MarketModelDetailWithAccess } from "./model";

function splitRepoId(id: string): { author: string; name: string } {
  const slash = id.indexOf("/");
  if (slash <= 0) return { author: "", name: id };
  return { author: id.slice(0, slash), name: id.slice(slash + 1) };
}

function inferFormat(tags: readonly string[]): string | null {
  const lowered = tags.map((tag) => tag.toLowerCase());
  if (lowered.includes("mlx")) return "MLX";
  if (lowered.includes("gguf")) return "GGUF";
  return null;
}

function inferQuantBits(id: string): number | null {
  const bitMatch = /(\d{1,2})\s*-?\s*bit/i.exec(id);
  if (bitMatch) {
    const bits = Number(bitMatch[1]);
    if (bits >= 1 && bits <= 32) return bits;
  }
  const ggufMatch = /(?:^|[^a-z0-9])i?q([1-8])_[0-9a-z]+(?:$|[^a-z0-9])/i.exec(id);
  return ggufMatch ? Number(ggufMatch[1]) : null;
}

function enginesForFormat(format: string | null): string[] {
  if (format === "MLX") return ["mlx_lm"];
  if (format === "GGUF") return ["llama.cpp"];
  return [];
}

/** Adapt a detail response into the InstallDialog model shape using only real response fields. */
export function detailToInstallModel(
  det: MarketModelDetailWithAccess,
  source: MarketSourceId,
  locale: string,
): MarketModel {
  const { author, name } = splitRepoId(det.id);
  const format = inferFormat(det.tags ?? []);
  const sizeBytes = det.total_bytes ?? det.weight_bytes ?? null;
  return {
    id: det.id,
    author,
    name,
    downloads: null,
    likes: null,
    last_modified: det.last_modified,
    format,
    quant_bits: inferQuantBits(det.id),
    size_bytes: sizeBytes,
    size_human: sizeBytes != null ? formatBytes(sizeBytes, { locale, style: "compact" }) : null,
    size_basis: det.size_basis,
    gated: det.gated,
    private: det.private ?? null,
    license: det.license ?? null,
    moe: false,
    engines: enginesForFormat(format),
    sources: [source],
    installed: Boolean(det.local),
    machine_fit: det.machine_fit,
  };
}

/** Adapt a quantized variant row into the InstallDialog model shape. */
export function quantizedToInstallModel(
  det: MarketModelDetailWithAccess,
  row: MarketQuantized,
  source: MarketSourceId,
): MarketModel {
  const { author, name } = splitRepoId(row.id);
  return {
    id: row.id,
    author,
    name,
    downloads: row.downloads,
    likes: null,
    last_modified: det.last_modified,
    format: row.format,
    quant_bits: row.quant_bits,
    size_bytes: row.size_bytes,
    size_human: row.size_human,
    size_basis: row.size_bytes != null ? "blobs" : "unknown",
    gated: det.gated,
    private: det.private ?? null,
    license: det.license ?? null,
    moe: false,
    engines: enginesForFormat(row.format),
    sources: [source],
    installed: row.installed,
    machine_fit: row.machine_fit,
  };
}
