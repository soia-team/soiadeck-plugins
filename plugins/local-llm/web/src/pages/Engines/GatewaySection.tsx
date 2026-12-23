import { Fragment, useState } from "react";
import { rebindRouter, routerAction } from "@soiadeck/client-sdk-ts/router-actions";
import { freshKey, hostActionMessage } from "@soiadeck/client-sdk-ts/host-action";
import { ErrorCodeNotice } from "@soiadeck/error-view-ts";
import {
  Badge,
  Banner,
  Button,
  Card,
  CardHead,
  Code,
  CopyValue,
  Divider,
  Grid,
  HStack,
  KeyValueList,
  Skeleton,
  StatusDot,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import type { KeyValueItem } from "@soiadeck/ui-system-ts";
import type { RouterBindings, RouterInfo } from "@soiadeck/client-sdk-ts/types";
import { refreshPlatformSlot, useLazyPlatformSlot } from "../../state/platform-slots";
import { usePluginMessages } from "../../i18n";
import {
  localizeGatewayActionNote,
  localizeGatewayApiKeyNote,
  localizeGatewayBindReason,
  localizeGatewayError,
} from "../../lib/engine-i18n";
import { gatewayStyles as styles } from "./gateway.stylex";

const refreshRouter = () => void refreshPlatformSlot("router");
const refreshSettings = () => void refreshPlatformSlot("settings");

function GatewayStatusCol({ router }: { router: RouterInfo }) {
  const { t } = usePluginMessages();
  const state = !router.running
    ? { label: t("local-llm.gateway.state.stopped"), variant: "neutral" as const }
    : router.healthy === false
      ? { label: t("local-llm.gateway.state.unhealthy"), variant: "red" as const }
      : router.compatible === false
        ? { label: t("local-llm.gateway.state.incompatible"), variant: "red" as const }
        : { label: t("local-llm.gateway.state.running"), variant: "green" as const };

  const items: KeyValueItem[] = [
    { key: "port", label: t("local-llm.gateway.row.current"), value: `:${router.port}`, mono: true },
    { key: "script", label: t("local-llm.gateway.row.script"), value: router.script, mono: true, title: router.script },
  ];
  if (router.running) {
    const runningValue = router.script_running ?? router.cmdline ?? t("local-llm.gateway.unreadable");
    items.push({
      key: "running",
      label: t("local-llm.gateway.row.running-script"),
      value: runningValue,
      mono: true,
      title: router.script_running ?? router.cmdline ?? undefined,
    });
  }
  if (router.log) {
    items.push({
      key: "log",
      label: t("local-llm.gateway.row.log"),
      value: router.log,
      mono: true,
      title: router.log,
    });
  }

  return (
    <VStack gap={2} xstyle={styles.col}>
      <HStack align="center" gap={2} wrap="wrap">
        <Badge tier="status" dot variant={state.variant}>
          {state.label}
        </Badge>
        {router.pid ? (
          <Text as="span" type="supporting" family="mono" color="secondary">
            {t("local-llm.gateway.row.pid", { pid: router.pid })}
          </Text>
        ) : null}
        <Text as="span" type="supporting" family="mono" color="secondary">
          {t("local-llm.gateway.row.port", { port: router.port })}
        </Text>
      </HStack>

      <KeyValueList items={items} isLastDividerHidden />

      {router.running && router.stale && (
        <Banner
          tier="note"
          status="warning"
          title={t("local-llm.gateway.warn.stale.title", { port: router.port })}
          description={t("local-llm.gateway.warn.stale.body")}
        />
      )}
      {router.running && router.compatible === false && (
        <Banner
          tier="note"
          status="warning"
          title={t("local-llm.gateway.warn.incompatible.title")}
          description={t("local-llm.gateway.warn.incompatible.body")}
        />
      )}
      {router.running && router.from_repo === false && (
        <Banner
          tier="note"
          status="warning"
          title={t("local-llm.gateway.warn.foreign.title", { port: router.port })}
          description={
            <>
              {router.script_running ? (
                <>{t("local-llm.gateway.warn.foreign.running-in", { path: router.script_running })} </>
              ) : null}
              {t("local-llm.gateway.warn.foreign.body")}
            </>
          }
        />
      )}
    </VStack>
  );
}

function GatewayEndpointsCol({ router }: { router: RouterInfo }) {
  const { t } = usePluginMessages();
  const copyLabels = { copy: t("local-llm.gateway.copy"), copied: t("local-llm.gateway.copied") };
  const copyFailed = (value: string) => {
    window.prompt(t("local-llm.gateway.copy.failed"), value);
  };
  const effortValue = `reasoning_effort: ${router.endpoint.effort_levels.join(" | ")}`;
  const rows = [
    {
      key: "base",
      label: "Base URL",
      value: router.endpoint.base_url,
      note: t("local-llm.gateway.endpoint.base-url.note"),
    },
    {
      key: "models",
      label: t("local-llm.gateway.endpoint.models"),
      value: router.endpoint.curl,
      note: t("local-llm.gateway.endpoint.models.note"),
    },
    {
      key: "health",
      label: t("local-llm.gateway.endpoint.health"),
      value: router.endpoint.health_curl,
      note: t("local-llm.gateway.endpoint.health.note"),
    },
    {
      key: "token",
      label: t("local-llm.gateway.endpoint.token-file"),
      value: router.endpoint.token_file,
      note: t("local-llm.gateway.endpoint.token.note"),
    },
    {
      key: "effort",
      label: t("local-llm.gateway.endpoint.effort"),
      value: effortValue,
      note: localizeGatewayApiKeyNote(
        router.endpoint.api_key_note,
        (router.endpoint as { api_key_note_code?: string | null }).api_key_note_code,
        t,
      ),
    },
  ];

  return (
    <VStack gap={1.5} xstyle={styles.col}>
      <Text as="div" display="block" type="supporting" weight="semibold" color="secondary">
        {t("local-llm.gateway.endpoints.label")}
      </Text>
      <VStack gap={0} minWidthZero>
        {rows.map((row, idx) => (
          <Fragment key={row.key}>
            <HStack align="center" gap={2} xstyle={styles.endpointRow}>
              <Text as="span" type="supporting" color="secondary" xstyle={styles.endpointKey}>
                {row.label}
              </Text>
              <Code radius="chip" xstyle={styles.endpointCode}>
                <Text as="span" type="supporting" family="mono" color="inherit" title={row.value}>
                  {row.value}
                </Text>
              </Code>
              {row.note ? (
                <Text as="span" type="supporting" color="secondary" xstyle={styles.endpointNote} title={row.note}>
                  {row.note}
                </Text>
              ) : null}
              <CopyValue
                value={row.value}
                appearance="inline"
                labels={copyLabels}
                onCopyFailed={copyFailed}
                xstyle={styles.pushEnd}
              />
            </HStack>
            {idx < rows.length - 1 && <Divider tone="soft" lineStyle="dashed" />}
          </Fragment>
        ))}
      </VStack>
    </VStack>
  );
}

function GatewayBindingsCol({
  router,
  bindings,
  binding,
  onRebind,
}: {
  router: RouterInfo;
  bindings: RouterBindings | null | undefined;
  binding: boolean;
  onRebind: () => void;
}) {
  const { t } = usePluginMessages();
  const count = bindings?.bound_count ?? router.upstreams.model_count ?? 0;

  return (
    <VStack gap={1.5} xstyle={styles.col}>
      <HStack align="center" justify="between" gap={2}>
        <Text as="span" type="supporting" weight="semibold" color="secondary">
          {t("local-llm.gateway.bindings.label", { count })}
        </Text>
        <Button
          size="sm"
          variant="ghost"
          disabled={binding}
          onClick={onRebind}
          title={t("local-llm.gateway.bind.rebind.title")}
        >
          {binding ? t("local-llm.gateway.bind.rebinding") : t("local-llm.gateway.bind.rebind")}
        </Button>
      </HStack>

      {!bindings ? (
        router.upstreams.error ? (
          <ErrorCodeNotice
            error={localizeGatewayError(
              router.upstreams.error,
              (router.upstreams as { error_code?: string | null }).error_code,
              t,
            )}
          />
        ) : (
          <VStack gap={0} minWidthZero>
            {router.upstreams.scan_ports.map((port, idx) => {
              const models = router.upstreams.alive[String(port)] ?? [];
              const active = models.length > 0;
              return (
                <Fragment key={port}>
                  <HStack align="center" gap={2} xstyle={styles.bindRow}>
                    <StatusDot
                      variant={active ? "success" : "neutral"}
                      label={active ? t("local-llm.gateway.bind.bound") : t("local-llm.gateway.bind.unbound")}
                    />
                    <Text as="span" type="supporting" family="mono" xstyle={styles.bindName}>
                      {active
                        ? models.map((m) => m.split("/").pop()).join(t("local-llm.gateway.list-separator"))
                        : t("local-llm.gateway.upstreams.none")}
                    </Text>
                    <Text as="span" type="supporting" family="mono" color="secondary">
                      :{port}
                    </Text>
                    <Badge tier="chip" variant={active ? "green" : "neutral"}>
                      {active ? t("local-llm.gateway.bind.bound") : t("local-llm.gateway.bind.unbound")}
                    </Badge>
                  </HStack>
                  {idx < router.upstreams.scan_ports.length - 1 && <Divider tone="soft" lineStyle="dashed" />}
                </Fragment>
              );
            })}
            <Text as="div" display="block" type="supporting" color="secondary" xstyle={styles.wrapText}>
              {t("local-llm.gateway.bind.hint")}
            </Text>
          </VStack>
        )
      ) : bindings.error && bindings.rows.length === 0 ? (
        <ErrorCodeNotice
          error={localizeGatewayError(bindings.error, (bindings as { error_code?: string | null }).error_code, t)}
        />
      ) : (
        <VStack gap={0} minWidthZero>
          {bindings.rows.length === 0 ? (
            <Text as="div" display="block" type="supporting" color="secondary">
              {t("local-llm.gateway.bind.empty")}
            </Text>
          ) : (
            bindings.rows.map((x, i) => (
              <Fragment key={`${x.config ?? x.model ?? "row"}-${x.port ?? i}`}>
                <HStack align="center" gap={2} xstyle={styles.bindRow}>
                  <StatusDot
                    variant={x.bound ? "success" : "neutral"}
                    label={
                      x.bound
                        ? t("local-llm.gateway.bind.bound")
                        : x.config
                          ? t("local-llm.gateway.bind.unbound")
                          : t("local-llm.gateway.bind.foreign")
                    }
                  />
                  <Text
                    as="span"
                    type="supporting"
                    family="mono"
                    weight={x.config ? "semibold" : "normal"}
                    color={x.config ? undefined : "secondary"}
                    xstyle={styles.bindName}
                    title={x.config ?? x.model ?? undefined}
                  >
                    {x.config ?? x.model?.split("/").pop() ?? "?"}
                  </Text>
                  <Text as="span" type="supporting" family="mono" color="secondary">
                    {x.port != null ? `:${x.port}` : "—"}
                  </Text>
                  <Badge tier="chip" variant={x.bound ? "green" : "neutral"}>
                    {x.config
                      ? x.bound
                        ? t("local-llm.gateway.bind.bound")
                        : (localizeGatewayBindReason(
                            x.reason,
                            (x as { reason_code?: string | null }).reason_code,
                            (x as { reason_args?: Record<string, string | number> | null }).reason_args,
                            t,
                          ) ?? t("local-llm.gateway.bind.unbound"))
                      : (localizeGatewayBindReason(
                          x.reason,
                          (x as { reason_code?: string | null }).reason_code,
                          (x as { reason_args?: Record<string, string | number> | null }).reason_args,
                          t,
                        ) ?? t("local-llm.gateway.bind.foreign"))}
                  </Badge>
                </HStack>
                {i < bindings.rows.length - 1 && <Divider tone="soft" lineStyle="dashed" />}
              </Fragment>
            ))
          )}
          <Text as="div" display="block" type="supporting" color="secondary" xstyle={styles.wrapText}>
            {t("local-llm.gateway.bind.note", {
              ports: bindings.scan_ports.join(t("local-llm.gateway.list-separator")) || "—",
              source: bindings.scan_source ? t("local-llm.gateway.bind.source", { source: bindings.scan_source }) : "",
            })}
          </Text>
        </VStack>
      )}
    </VStack>
  );
}

function GatewayHeaderActions({
  running,
  busy,
  confirm,
  onStart,
  onConfirm,
  onCancelConfirm,
  onAct,
}: {
  running: boolean;
  busy: string | null;
  confirm: "restart" | "stop" | null;
  onStart: () => void;
  onConfirm: (action: "restart" | "stop") => void;
  onCancelConfirm: () => void;
  onAct: (action: "restart" | "stop") => void;
}) {
  const { t } = usePluginMessages();
  if (!running) {
    return (
      <Button size="sm" variant="primary" disabled={Boolean(busy)} onClick={onStart}>
        {busy === "start" ? t("local-llm.gateway.act.starting") : t("local-llm.gateway.act.start")}
      </Button>
    );
  }
  if (confirm) {
    return (
      <HStack align="center" gap={1.5} wrap="wrap">
        <Text as="span" type="supporting" color="secondary">
          {confirm === "stop" ? t("local-llm.gateway.act.confirm-stop") : t("local-llm.gateway.act.confirm-restart")}
        </Text>
        <Button size="sm" variant="destructive" disabled={Boolean(busy)} onClick={() => onAct(confirm)}>
          {busy
            ? t("local-llm.gateway.act.working")
            : confirm === "stop"
              ? t("local-llm.gateway.act.confirm-stop-action")
              : t("local-llm.gateway.act.confirm-restart-action")}
        </Button>
        <Button size="sm" variant="ghost" onClick={onCancelConfirm}>
          {t("local-llm.gateway.act.cancel")}
        </Button>
      </HStack>
    );
  }
  return (
    <HStack align="center" gap={1.5}>
      <Button size="sm" variant="secondary" disabled={Boolean(busy)} onClick={() => onConfirm("restart")}>
        {t("local-llm.gateway.act.restart")}
      </Button>
      <Button size="sm" variant="ghost" disabled={Boolean(busy)} onClick={() => onConfirm("stop")}>
        {t("local-llm.gateway.act.stop")}
      </Button>
    </HStack>
  );
}

export function GatewaySection() {
  const { t } = usePluginMessages();
  const slot = useLazyPlatformSlot("router");
  const r = slot.data as RouterInfo | null;
  const [busy, setBusy] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<"restart" | "stop" | null>(null);
  const [msg, setMsg] = useState<{ text: string; bad?: boolean } | null>(null);
  const [bind, setBind] = useState<RouterBindings | null>(null);
  const [binding, setBinding] = useState(false);

  async function rebind() {
    setBinding(true);
    try {
      const res = await rebindRouter();
      setBind(res.bindings ?? null);
    } catch (e) {
      setBind({
        rows: [],
        bound_count: 0,
        scan_ports: [],
        scan_source: null,
        router_running: false,
        error: (e as Error).message,
      });
    } finally {
      setBinding(false);
    }
  }

  async function act(action: "start" | "stop" | "restart") {
    setBusy(action);
    setConfirm(null);
    setMsg({
      text: action === "stop" ? t("local-llm.gateway.act.stopping-msg") : t("local-llm.gateway.act.starting-msg"),
    });
    try {
      const d = await routerAction(action, r?.runtime_generation, freshKey());
      setMsg({
        text:
          localizeGatewayActionNote(d.note, (d as { note_code?: string | null }).note_code, t) ??
          (action === "stop"
            ? t("local-llm.gateway.act.stopped")
            : t("local-llm.gateway.act.ready", { pid: d.pid ?? "?" })),
      });
    } catch (e) {
      setMsg({ text: hostActionMessage(e, (e as Error).message) ?? "", bad: true });
    } finally {
      refreshRouter();
      refreshSettings();
      setBusy(null);
    }
  }

  if (slot.loading && !r) {
    return (
      <Card data-testid="gateway-section">
        <CardHead icon="gateway" title={t("local-llm.gateway.section")} sub={t("local-llm.gateway.subtitle")} />
        <Grid xstyle={styles.columns}>
          <Skeleton w="100%" h={140} />
          <Skeleton w="100%" h={140} />
          <Skeleton w="100%" h={140} />
        </Grid>
      </Card>
    );
  }

  if (!r) {
    return (
      <Card data-testid="gateway-section">
        <CardHead icon="gateway" title={t("local-llm.gateway.section")} sub={t("local-llm.gateway.subtitle")} />
        <ErrorCodeNotice error={slot.error} onRetry={refreshRouter} />
      </Card>
    );
  }

  return (
    <Card data-testid="gateway-section">
      <CardHead
        icon="gateway"
        title={t("local-llm.gateway.section")}
        sub={t("local-llm.gateway.subtitle")}
        wrapActions
        actions={
          <GatewayHeaderActions
            running={r.running}
            busy={busy}
            confirm={confirm}
            onStart={() => void act("start")}
            onConfirm={setConfirm}
            onCancelConfirm={() => setConfirm(null)}
            onAct={(action) => void act(action)}
          />
        }
      />

      <VStack gap={3} minWidthZero>
        {slot.error && <ErrorCodeNotice error={slot.error} onRetry={refreshRouter} />}
        {msg?.bad ? (
          <ErrorCodeNotice error={msg.text} />
        ) : (
          msg && (
            <Banner
              tier="note"
              status="success"
              title={msg.text}
              isDismissable
              onDismiss={() => setMsg(null)}
              data-testid="gateway-act-msg"
            />
          )
        )}

        <Grid xstyle={styles.columns}>
          <GatewayStatusCol router={r} />
          <GatewayEndpointsCol router={r} />
          <GatewayBindingsCol
            router={r}
            bindings={bind ?? r.bindings}
            binding={binding}
            onRebind={() => void rebind()}
          />
        </Grid>
      </VStack>
    </Card>
  );
}
