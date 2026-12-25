import { apiPath } from "../../api/plugin";
import { cacheLoad } from "../../cache/host";
import { platform } from "../../state/platform";

export interface LogMeta {
  size_bytes: number | null;
  mtime: number | null;
  rotated: Array<{ name: string; size_bytes: number }>;
  rotated_bytes: number;
}

export interface LogContent extends Partial<LogMeta> {
  name: string;
  content: string;
  path?: string;
}

export interface ModelLogContent extends LogContent {
  files?: string[];
  note?: string;
}

export interface LogFile {
  name: string;
  kind: "model" | "gateway" | "plugin";
  model: string | null;
  size_bytes: number | null;
  mtime: number | null;
  /** The name the platform knows this file by; null when it cannot open it. */
  tail_name: string | null;
}

export const fetchLogFileList = () =>
  cacheLoad<{ files: LogFile[]; count: number }>(["logs", "files"], apiPath("/logs"));

export const fetchModelLogs = (model: string, lines: number) =>
  cacheLoad<ModelLogContent>(["logs", "model", model, lines], apiPath("/logs/content"), { model, lines });

export const fetchLogFile = (name: string, lines: number) =>
  cacheLoad<LogContent>(["logs", "file", name, lines], apiPath("/logs/content"), { name, lines });

export const tailLogInTerminal = (name: string) => platform().requestWrite({ action: "tail-log", name });
