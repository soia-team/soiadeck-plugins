import type { MarketMachine } from "../types/dto";

export function neededEngine(fmt: string | null): string | null {
  const f = (fmt || "").toUpperCase();
  if (f === "MLX") return "mlx_lm";
  if (f === "GGUF") return "llama.cpp";
  return null;
}

export interface EngineFit {
  need: string | null;
  installed: boolean | null;
}

export function engineFit(machine: MarketMachine | null | undefined, format: string | null): EngineFit {
  const need = neededEngine(format);
  if (!need) return { need: null, installed: null };
  if (!machine || !Array.isArray(machine.engines)) return { need, installed: null };
  const row = machine.engines.find((e) => e?.name === need);
  return { need, installed: row ? Boolean(row.installed) : false };
}
