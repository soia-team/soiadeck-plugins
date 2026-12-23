import { post } from "@soiadeck/client-sdk-ts";
import type { StatusResponse } from "@soiadeck/client-sdk-ts/types";
import { cacheLoad } from "../../cache/host";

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

export const fetchLogFileList = () => cacheLoad<StatusResponse>(["logs", "status"], "/api/status");

export const fetchModelLogs = (model: string, lines: number) =>
  cacheLoad<ModelLogContent>(["logs", "model", model, lines], "/api/logs", { model, lines });

export const fetchLogFile = (name: string, lines: number) =>
  cacheLoad<LogContent>(["logs", "file", name, lines], "/api/logs", { name, lines });

export const tailLogInTerminal = (name: string, headers: Record<string, string>) =>
  post<void>(`/api/tail-log?name=${encodeURIComponent(name)}`, undefined, headers);
