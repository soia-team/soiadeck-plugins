import type { PluginT } from "../i18n";
import type { BaseEnvResponse, EnginePlan, EngineRow } from "../types/dto";

interface StructuredItem {
  code?: string;
  args?: Record<string, string | number>;
}

interface CodedEngineRow extends EngineRow {
  how_code?: string | null;
  how_args?: Record<string, string | number> | null;
}

interface CodedEnginePlan extends EnginePlan {
  note_items?: StructuredItem[];
  blocker_items?: StructuredItem[];
}

interface CodedAccelRow {
  name: string;
  engine: string;
  ready: boolean;
  needs: string;
  note: string;
  drafts?: string[];
}

const ENGINE_DESC_KEYS = {
  mlx_lm: "local-llm.engines.desc.mlx_lm",
  dflash: "local-llm.engines.desc.dflash",
  omlx: "local-llm.engines.desc.omlx",
  "llama.cpp": "local-llm.engines.desc.llama.cpp",
  ollama: "local-llm.engines.desc.ollama",
} as const;

const ENGINE_ALT_KEYS = {
  "llama.cpp": "local-llm.engines.alt.llama.cpp",
  ollama: "local-llm.engines.alt.ollama",
} as const;

const TOOL_WHY_KEYS = {
  brew: "local-llm.engines.tool.why.brew",
  python3: "local-llm.engines.tool.why.python3",
  git: "local-llm.engines.tool.why.git",
  curl: "local-llm.engines.tool.why.curl",
} as const;

export function localizeEngineDesc(name: string, fallback: string | null | undefined, t: PluginT): string {
  const key = ENGINE_DESC_KEYS[name as keyof typeof ENGINE_DESC_KEYS];
  return key ? t(key) : (fallback ?? "");
}

export function localizeEngineHow(engine: CodedEngineRow, t: PluginT): string | undefined {
  if (engine.how_code === "not_found") return t("local-llm.engines.how.not-found");
  if (engine.how_code === "serve_missing") {
    return t("local-llm.engines.how.serve-missing", { configs: engine.how_args?.configs ?? "" });
  }
  return engine.how ?? undefined;
}

export function localizeBaseMethod(
  method: BaseEnvResponse["methods"][number],
  base: BaseEnvResponse,
  t: PluginT,
): { name: string; note: string; impact: string } {
  const name =
    method.id === "pip"
      ? t("local-llm.engines.method.pip.name")
      : method.id === "brew"
        ? t("local-llm.engines.method.brew.name")
        : method.name;
  const impact =
    method.id === "pip"
      ? t("local-llm.engines.method.pip.impact")
      : method.id === "brew"
        ? (() => {
            const prefix =
              base.brew_prefix !== undefined
                ? base.brew_prefix
                : base.platform === "darwin" && base.is_apple_silicon === false
                  ? "/usr/local"
                  : base.platform === "darwin"
                    ? "/opt/homebrew"
                    : null;
            return prefix
              ? t("local-llm.engines.method.brew.impact-prefix", { prefix })
              : t("local-llm.engines.method.brew.impact-generic");
          })()
        : method.impact;

  if (method.id === "pip") {
    const note = base.venv.exists
      ? t("local-llm.engines.method.pip.note.ready", { path: base.venv.path })
      : base.venv.can_create
        ? t("local-llm.engines.method.pip.note.can-create")
        : t("local-llm.engines.method.pip.note.no-python");
    return { name, note, impact };
  }
  if (method.id === "brew") {
    const brewTool = base.tools.find((tool) => tool.name === "brew");
    const note = method.ready
      ? t("local-llm.engines.method.brew.note.ready", { version: brewTool?.version ?? "" })
      : t("local-llm.engines.method.brew.note.missing");
    return { name, note, impact };
  }
  return { name, note: method.note.replace(/\*\*/g, ""), impact };
}

export function localizeToolWhy(name: string, fallback: string, t: PluginT, isAppleSilicon?: boolean): string {
  if (name === "brew" && isAppleSilicon === false) {
    return t("local-llm.engines.tool.why.brew-gguf");
  }
  const key = TOOL_WHY_KEYS[name as keyof typeof TOOL_WHY_KEYS];
  return key ? t(key) : fallback;
}

export function localizeVenvSource(source: string, t: PluginT): string {
  if (source.includes("MLX_VENV") && !source.includes("mlx-env")) {
    return t("local-llm.engines.venv.source.env");
  }
  if (source.includes("mlx-env")) {
    return t("local-llm.engines.venv.source.default");
  }
  return source;
}

export function localizeVenvNote(
  note: string | null | undefined,
  created: boolean,
  path: string,
  t: PluginT,
  noteCode?: string | null,
): string {
  if (noteCode === "venv_exists") return t("local-llm.engines.venv.exists");
  if (noteCode === "venv_created") return t("local-llm.engines.venv.created-hint");
  if (!note) {
    return created ? t("local-llm.engines.venv.created", { path }) : t("local-llm.engines.venv.exists");
  }
  return created ? t("local-llm.engines.venv.created", { path }) : t("local-llm.engines.venv.exists");
}

export function localizeAccel(accel: CodedAccelRow, t: PluginT): { name: string; needs: string; note: string } {
  if (accel.engine === "dflash") {
    const drafts = Array.isArray(accel.drafts) ? accel.drafts : [];
    const note =
      drafts.length > 0
        ? t("local-llm.engines.accel.dflash.note-ready", { drafts: drafts.join(", ") })
        : t("local-llm.engines.accel.dflash.note-missing");
    return {
      name: t("local-llm.engines.accel.dflash.name"),
      needs: t("local-llm.engines.accel.dflash.needs"),
      note,
    };
  }
  if (accel.engine === "omlx") {
    return {
      name: t("local-llm.engines.accel.omlx.name"),
      needs: t("local-llm.engines.accel.omlx.needs"),
      note: t("local-llm.engines.accel.omlx.note"),
    };
  }
  return { name: accel.name, needs: accel.needs, note: accel.note };
}

export function localizePlanNotes(plan: CodedEnginePlan, t: PluginT): string[] {
  if (Array.isArray(plan.note_items) && plan.note_items.length > 0) {
    return plan.note_items
      .map((item) => {
        if (item.code === "venv_missing") {
          return t("local-llm.engine-dialog.note.venv-missing", { venv: item.args?.venv ?? plan.venv });
        }
        if (item.code === "uninstall_keep_models") {
          return t("local-llm.engine-dialog.note.uninstall-keep-models");
        }
        if (item.code === "brew_orphans") {
          return t("local-llm.engine-dialog.note.brew-orphans", { orphans: item.args?.orphans ?? "" });
        }
        return "";
      })
      .filter(Boolean);
  }
  return plan.notes.map((n) => n.replace(/\*\*/g, ""));
}

export function localizePlanBlockers(plan: CodedEnginePlan, t: PluginT): string[] {
  if (Array.isArray(plan.blocker_items) && plan.blocker_items.length > 0) {
    return plan.blocker_items
      .map((item) => {
        if (item.code === "no_brew") {
          const altKey = ENGINE_ALT_KEYS[plan.name as keyof typeof ENGINE_ALT_KEYS];
          const altText = altKey ? `${t(altKey)} ` : "";
          return t("local-llm.engine-dialog.blocker.no-brew", { alt: altText });
        }
        if (item.code === "in_use") {
          return t("local-llm.engine-dialog.blocker.in-use", { configs: item.args?.configs ?? "" });
        }
        if (item.code === "brew_collateral") {
          return t("local-llm.engine-dialog.blocker.brew-collateral", { hits: item.args?.hits ?? "" });
        }
        return "";
      })
      .filter(Boolean);
  }
  return plan.blockers;
}

export function localizeGatewayApiKeyNote(
  note: string | null | undefined,
  noteCode: string | null | undefined,
  t: PluginT,
): string | undefined {
  if (noteCode === "local_token_file") return t("local-llm.gateway.endpoint.api-key.note");
  if (!note) return undefined;
  if (note.includes("token_file")) return t("local-llm.gateway.endpoint.api-key.note");
  return note;
}

export function localizeGatewayBindReason(
  reason: string | null | undefined,
  reasonCode: string | null | undefined,
  reasonArgs: Record<string, string | number> | null | undefined,
  t: PluginT,
): string | null {
  if (reasonCode === "router_stopped") return t("local-llm.gateway.bind.reason.router-stopped");
  if (reasonCode === "model_stopped") return t("local-llm.gateway.bind.reason.model-stopped");
  if (reasonCode === "port_out_of_range") {
    return t("local-llm.gateway.bind.reason.port-out-of-range", { port: reasonArgs?.port ?? "" });
  }
  if (reasonCode === "model_unrecognized") return t("local-llm.gateway.bind.reason.model-unrecognized");
  if (reasonCode === "foreign_service") return t("local-llm.gateway.bind.reason.foreign-service");
  return reason ?? null;
}

export function localizeGatewayActionNote(
  note: string | null | undefined,
  noteCode: string | null | undefined,
  t: PluginT,
): string | null {
  if (noteCode === "already_running") return t("local-llm.gateway.act.already-running");
  if (noteCode === "already_stopped") return t("local-llm.gateway.act.already-stopped");
  return note ?? null;
}

export function localizeGatewayError(error: string, errorCode: string | null | undefined, t: PluginT): string {
  if (errorCode === "router_stopped") return t("local-llm.gateway.error.router-stopped");
  if (errorCode === "mismatch") return t("local-llm.gateway.error.mismatch");
  if (errorCode === "token_unavailable") return t("local-llm.gateway.error.token-unavailable");
  if (errorCode === "bad_health_json") return t("local-llm.gateway.error.bad-health-json");
  return error;
}

export function localizePortPurpose(purpose: string, owner: string, t: PluginT): string {
  if (purpose === "console") return t("local-llm.ports.purpose.console");
  if (purpose === "desktop") return t("local-llm.ports.purpose.desktop");
  if (purpose === "router") return t("local-llm.ports.purpose.router");
  if (!owner) return t("local-llm.ports.purpose.unassigned");
  return purpose;
}

export function localizePortOwner(purpose: string, owner: string, t: PluginT): string {
  if (purpose === "console") return t("local-llm.ports.owner.console");
  if (purpose === "desktop") return t("local-llm.ports.owner.desktop");
  if (purpose === "router") return t("local-llm.ports.owner.router");
  return owner;
}

export function localizePortState(listening: boolean, t: PluginT): string {
  return listening ? t("local-llm.ports.state.occupied") : t("local-llm.ports.state.free");
}

export function localizePortRoleLabel(role: string, fallback: string, t: PluginT): string {
  if (role === "console") return t("local-llm.ports.role.console");
  if (role === "desktop") return t("local-llm.ports.role.desktop");
  if (role === "router") return t("local-llm.ports.role.router");
  return fallback;
}

export function localizePortSource(
  role: { editable: boolean; env_var: string; source: string; value: number; default: number },
  degraded: boolean,
  t: PluginT,
): string {
  if (degraded) return t("local-llm.ports.source.unavailable");
  if (!role.editable && role.env_var) return t("local-llm.ports.source.env", { env: role.env_var });
  if (role.source.includes("ports.json")) return t("local-llm.ports.source.db-imported");
  if (role.value !== role.default) return t("local-llm.ports.source.db");
  return t("local-llm.ports.source.default");
}
