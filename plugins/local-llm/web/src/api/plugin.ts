import { ApiError, createRequestId, describeError, get, REQUEST_ID_HEADER } from "@soiadeck/client-sdk-ts";

const PLUGIN_API = "/api/plugins/local-llm";
const POLL_MS = 2_000;
const SEND_TIMEOUT_MS = 240_000;

export const apiPath = (path: string): string => `${PLUGIN_API}${path}`;

export interface OperationError {
  code: string;
  message_key?: string;
  details?: Record<string, unknown>;
}

export interface OperationProgress {
  percent: number | null;
  bytes_done: number | null;
  bytes_total: number | null;
  files_done: number | null;
  files_total: number | null;
  speed_bps: number | null;
  eta_seconds: number | null;
}

export interface Operation<R = unknown> {
  operation_id: string;
  kind: string;
  subject: string | null;
  state: "queued" | "running" | "succeeded" | "failed" | "interrupted";
  progress: OperationProgress | null;
  created_at: number | null;
  started_at: number | null;
  finished_at: number | null;
  result: R | null;
  error: OperationError | null;
}

export interface OperationAccepted {
  operation_id: string;
  state: string;
  replayed?: boolean;
}

/** A task that ended without success; `code` and `details` are what the pages translate. */
export class OperationFailed<R = unknown> extends ApiError {
  readonly operation: Operation<R>;

  constructor(operation: Operation<R>) {
    const code = operation.error?.code ?? "operation.failed";
    super(code, undefined, code, operation.error?.details, { message_key: operation.error?.message_key });
    this.name = "OperationFailed";
    this.operation = operation;
  }
}

/** The shared parser keeps only its own detail fields; these pages need every one the plugin sends. */
function pluginError(body: unknown, status: number): ApiError {
  const parsed = describeError(body, `HTTP ${status}`);
  const details = (body as { error?: { details?: Record<string, unknown> } } | null)?.error?.details;
  return new ApiError(parsed.message, status, parsed.code, details, parsed);
}

/** Every write takes a JSON object, `{}` when it has no arguments. */
export async function send<T>(
  path: string,
  body: Record<string, unknown> = {},
  headers: Record<string, string> = {},
): Promise<T> {
  const response = await fetch(apiPath(path), {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      [REQUEST_ID_HEADER]: createRequestId(),
      ...headers,
    },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(SEND_TIMEOUT_MS),
  });
  const data = (await response.json().catch(() => null)) as unknown;
  if (!response.ok) throw pluginError(data, response.status);
  return data as T;
}

const pause = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

export interface OperationPollOptions<R = unknown> {
  pollMs?: number;
  isCancelled?: () => boolean;
  onProgress?: (operation: Operation<R>) => void;
}

export class OperationPollingCancelled extends Error {
  constructor() {
    super("Operation polling cancelled");
    this.name = "OperationPollingCancelled";
  }
}

export async function listActiveOperations(): Promise<{ operations: Operation[]; count: number }> {
  return get<{ operations: Operation[]; count: number }>(apiPath("/operations?active=1&limit=50"));
}

export async function awaitOperation<R>(
  operationId: string,
  onProgressOrOptions?: ((operation: Operation<R>) => void) | OperationPollOptions<R>,
): Promise<Operation<R>> {
  const options: OperationPollOptions<R> =
    typeof onProgressOrOptions === "function" ? { onProgress: onProgressOrOptions } : (onProgressOrOptions ?? {});
  const pollMs = options.pollMs ?? POLL_MS;
  for (;;) {
    if (options.isCancelled?.()) throw new OperationPollingCancelled();
    const operation = await get<Operation<R>>(apiPath(`/operations/${operationId}`));
    if (options.isCancelled?.()) throw new OperationPollingCancelled();
    if (operation.state === "succeeded") return operation;
    if (operation.state === "failed" || operation.state === "interrupted") throw new OperationFailed(operation);
    options.onProgress?.(operation);
    await pause(pollMs);
  }
}

/** Starts a long task and waits for its result, which has the shape the old direct reply had. */
export async function runOperation<R>(
  path: string,
  body: Record<string, unknown>,
  headers: Record<string, string>,
): Promise<R> {
  const accepted = await send<OperationAccepted>(path, body, headers);
  const operation = await awaitOperation<R>(accepted.operation_id);
  return operation.result as R;
}
