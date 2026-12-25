export interface DirRowPlanInput {
  path: string;
  origin: string | null;
}

export interface DirsSavePlan {
  save: string[];
  skippedAuto: string[];
}

function normalized(paths: string[]): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const raw of paths) {
    const p = raw.trim();
    if (!p || seen.has(p)) continue;
    seen.add(p);
    out.push(p);
  }
  return out;
}

export function planDirsSave(
  rows: DirRowPlanInput[],
  originDirs: string[],
  defaultDir: string,
  sourceIsDefault: boolean,
): DirsSavePlan {
  const current = normalized(rows.map((r) => r.path));
  if (!sourceIsDefault) {
    return { save: current, skippedAuto: [] };
  }
  const claimed = new Set(rows.map((r) => r.origin).filter((p): p is string => !!p));
  const removed = originDirs.some((p) => !claimed.has(p));
  if (removed) {
    return { save: current, skippedAuto: [] };
  }
  const save = normalized(
    rows.filter((r) => r.origin === null || r.origin !== r.path || r.path.trim() === defaultDir).map((r) => r.path),
  );
  const skippedAuto = current.filter((p) => !save.includes(p));
  return { save, skippedAuto };
}
