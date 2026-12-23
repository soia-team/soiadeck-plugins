import { type ReactNode, useMemo, useRef, useState } from "react";
import { ApiError } from "@soiadeck/client-sdk-ts";
import { ErrorCodeNotice } from "@soiadeck/error-view-ts";
import {
  Badge,
  Banner,
  Button,
  Card,
  CardHead,
  Grid,
  HStack,
  Skeleton,
  StackItem,
  StatusDot,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
  Text,
  TextInput,
  VisuallyHidden,
  VStack,
  tokenPixel,
  tokenProportional,
} from "@soiadeck/ui-system-ts";
import { spacingVars } from "@soiadeck/ui-system-ts/tokens.stylex";
import type { PortOccupant, PortRole, SettingsResponse } from "@soiadeck/client-sdk-ts/types";
import { refreshPlatformSlot, useLazyPlatformSlot } from "../../state/platform-slots";
import { usePluginMessages } from "../../i18n";
import {
  localizePortOwner,
  localizePortPurpose,
  localizePortRoleLabel,
  localizePortSource,
  localizePortState,
} from "../../lib/engine-i18n";
import { fetchSettingsPorts, savePorts } from "./api";
import { enginesStyles } from "./engines.stylex";
import { portsStyles as styles } from "./ports.stylex";

type PortSortKey = "port" | "purpose" | "owner" | "state";
type PortSortState = { key: PortSortKey; dir: "ascending" | "descending" } | null;

const refreshSettings = () => void refreshPlatformSlot("settings");

function initDrafts(roles: PortRole[]): Record<string, string> {
  return Object.fromEntries(roles.map((r) => [r.role, String(r.value)]));
}

function sortOccupants(occupants: PortOccupant[], sort: PortSortState): PortOccupant[] {
  const rows = [...occupants];
  if (!sort) return rows;
  const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
  return rows.sort((a, b) => {
    const x = a[sort.key];
    const y = b[sort.key];
    const order =
      typeof x === "number" && typeof y === "number" ? x - y : collator.compare(String(x ?? ""), String(y ?? ""));
    if (order === 0) return 0;
    return sort.dir === "ascending" ? order : -order;
  });
}

function nextSort(current: PortSortState, key: PortSortKey): PortSortState {
  if (!current || current.key !== key) return { key, dir: "ascending" };
  if (current.dir === "ascending") return { key, dir: "descending" };
  return null;
}

function srcWithHead(src: string) {
  const i = src.indexOf(" ");
  if (i < 0) {
    return (
      <Text as="span" color="accent" weight="bold">
        {src}
      </Text>
    );
  }
  return (
    <>
      <Text as="span" color="accent" weight="bold">
        {src.slice(0, i)}
      </Text>
      {src.slice(i)}
    </>
  );
}

function SortableHeaderCell({
  sortKey,
  label,
  sort,
  onToggle,
}: {
  sortKey: PortSortKey;
  label: string;
  sort: PortSortState;
  onToggle: (key: PortSortKey) => void;
}) {
  const { t } = usePluginMessages();
  const active = sort?.key === sortKey;
  const arrow = !active ? "" : sort.dir === "ascending" ? " ↑" : " ↓";
  return (
    <TableHeaderCell scope="col" aria-sort={active ? sort.dir : "none"} xstyle={styles.headerCellCompact}>
      <Button
        size="xs"
        variant="text"
        aria-label={t("local-llm.ports.table.sort-aria", { column: label })}
        xstyle={styles.sortButton}
        onClick={() => onToggle(sortKey)}
      >
        <Text as="span" type="supporting" color="inherit">
          {label}
          {arrow}
        </Text>
      </Button>
    </TableHeaderCell>
  );
}

const PORTS_TABLE_COLUMNS = [
  tokenPixel(spacingVars["--spacing-8"]),
  tokenPixel(`calc(${spacingVars["--spacing-12"]} + ${spacingVars["--spacing-7"]})`),
  tokenProportional(1.15, { minWidth: `calc(${spacingVars["--spacing-12"]} + ${spacingVars["--spacing-10"]})` }),
  tokenProportional(1, { minWidth: `calc(${spacingVars["--spacing-12"]} + ${spacingVars["--spacing-9"]})` }),
  tokenPixel(`calc(${spacingVars["--spacing-12"]} + ${spacingVars["--spacing-6"]})`),
  tokenProportional(1.6, {
    minWidth: `calc(${spacingVars["--spacing-12"]} + ${spacingVars["--spacing-12"]} + ${spacingVars["--spacing-6"]})`,
  }),
] as const;

function PortsTableCard({
  occupants,
  roles,
  busy,
  canSave,
  error,
  onReload,
  onSave,
}: {
  occupants: PortOccupant[];
  roles: PortRole[];
  busy: boolean;
  canSave: boolean;
  error: unknown;
  onReload: () => void;
  onSave: () => void;
}) {
  const { t } = usePluginMessages();
  const [sort, setSort] = useState<PortSortState>(null);
  const rows = useMemo(() => sortOccupants(occupants, sort), [occupants, sort]);
  const lockedByPort = useMemo(() => {
    const map = new Map<number, string>();
    for (const r of roles) {
      if (!r.editable) map.set(r.value, r.env_var);
    }
    return map;
  }, [roles]);

  return (
    <Card padded={false} footerVariant="tfoot" footer={t("local-llm.ports.tfoot")} data-testid="ports-card">
      <CardHead
        density="flush"
        wrapActions
        icon="plug"
        title={t("local-llm.ports.section")}
        actions={
          <HStack align="center" gap={1.5}>
            <Button size="sm" variant="ghost" disabled={busy} onClick={onReload}>
              {t("local-llm.ports.reload")}
            </Button>
            <Button size="sm" variant={canSave ? "primary" : "secondary"} disabled={!canSave || busy} onClick={onSave}>
              {busy ? t("local-llm.ports.saving") : t("local-llm.ports.save")}
            </Button>
          </HStack>
        }
      />
      {error != null && (
        <VStack gap={2} xstyle={styles.bodyPad}>
          <ErrorCodeNotice error={error} onRetry={refreshSettings} />
        </VStack>
      )}
      {rows.length === 0 ? (
        <VStack gap={2} xstyle={styles.bodyPad}>
          <Text as="div" display="block" type="supporting" color="secondary">
            {t("local-llm.ports.table.empty")}
          </Text>
        </VStack>
      ) : (
        <Table
          rowSize="tight"
          scroll="x"
          textOverflow="truncate"
          columnWidths={PORTS_TABLE_COLUMNS}
          xstyle={styles.portsTable}
          data-testid="ports-table"
        >
          <TableHeader>
            <TableRow isHeaderRow>
              <TableHeaderCell scope="col" xstyle={styles.dotColHeader}>
                <VisuallyHidden>{t("local-llm.ports.table.ours")}</VisuallyHidden>
              </TableHeaderCell>
              <SortableHeaderCell
                sortKey="port"
                label={t("local-llm.ports.table.port")}
                sort={sort}
                onToggle={(k) => setSort((s) => nextSort(s, k))}
              />
              <SortableHeaderCell
                sortKey="purpose"
                label={t("local-llm.ports.table.purpose")}
                sort={sort}
                onToggle={(k) => setSort((s) => nextSort(s, k))}
              />
              <SortableHeaderCell
                sortKey="owner"
                label={t("local-llm.ports.table.owner")}
                sort={sort}
                onToggle={(k) => setSort((s) => nextSort(s, k))}
              />
              <SortableHeaderCell
                sortKey="state"
                label={t("local-llm.ports.table.state")}
                sort={sort}
                onToggle={(k) => setSort((s) => nextSort(s, k))}
              />
              <TableHeaderCell scope="col" xstyle={styles.headerEnd}>
                {t("local-llm.ports.table.process")}
              </TableHeaderCell>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((row) => {
              const lockEnv = lockedByPort.get(row.port);
              const listening = row.pids.length > 0;
              const ownerLabel = localizePortOwner(row.purpose, row.owner, t);
              const purposeLabel = localizePortPurpose(row.purpose, row.owner, t);
              const stateLabel = localizePortState(listening, t);
              return (
                <TableRow key={row.port}>
                  <TableCell xstyle={styles.phoneDotCell}>
                    <StatusDot
                      variant={row.ours ? "accent" : "neutral"}
                      label={row.ours ? t("local-llm.ports.table.ours") : ownerLabel}
                    />
                  </TableCell>
                  <TableCell xstyle={styles.phoneAutoCell}>
                    <Badge tier="outline" variant="neutral">
                      <Text
                        as="span"
                        type="supporting"
                        family="mono"
                        hasTabularNumbers
                        title={lockEnv ? t("local-llm.ports.locked", { env: lockEnv }) : undefined}
                      >
                        {row.port}
                      </Text>
                    </Badge>
                  </TableCell>
                  <TableCell xstyle={styles.phonePurposeCell}>
                    <Text as="span" type="supporting" maxLines={1} hasTruncateTooltip title={purposeLabel}>
                      {purposeLabel}
                    </Text>
                  </TableCell>
                  <TableCell xstyle={styles.phoneAutoCell}>
                    <Text
                      as="span"
                      type="supporting"
                      color="secondary"
                      maxLines={1}
                      hasTruncateTooltip
                      title={ownerLabel}
                    >
                      {ownerLabel}
                    </Text>
                  </TableCell>
                  <TableCell xstyle={styles.phoneAutoCell}>
                    <Badge tier="chip" variant={listening ? "green" : "neutral"}>
                      {stateLabel}
                    </Badge>
                  </TableCell>
                  <TableCell align="end" xstyle={styles.processCell}>
                    <Text
                      as="span"
                      type="supporting"
                      family="mono"
                      color="secondary"
                      maxLines={1}
                      hasTruncateTooltip
                      justify="end"
                      title={row.process}
                    >
                      {row.process}
                    </Text>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      )}
    </Card>
  );
}

function PortsRolesCard({
  roles,
  degraded,
  drafts,
  busy,
  canSave,
  hasInvalid,
  msg,
  onDraftChange,
  onSave,
  onReload,
  onDismissMsg,
}: {
  roles: PortRole[];
  degraded: boolean;
  drafts: Record<string, string>;
  busy: boolean;
  canSave: boolean;
  hasInvalid: boolean;
  msg: { ok: boolean; text: string; reload?: boolean } | null;
  onDraftChange: (role: string, value: string) => void;
  onSave: () => void;
  onReload: () => void;
  onDismissMsg: () => void;
}) {
  const { t } = usePluginMessages();
  return (
    <Card data-testid="ports-roles-card">
      <CardHead
        icon="plug"
        title={t("local-llm.ports.roles.title")}
        sub={t("local-llm.ports.priority")}
        wrapActions
        actions={
          <HStack align="center" gap={1.5}>
            <Button size="sm" variant="ghost" disabled={busy} onClick={onReload}>
              {t("local-llm.ports.reload")}
            </Button>
            <Button size="sm" variant="primary" disabled={!canSave || busy} onClick={onSave}>
              {busy ? t("local-llm.ports.saving") : t("local-llm.ports.save")}
            </Button>
          </HStack>
        }
      />

      <VStack gap={3} minWidthZero>
        <Grid xstyle={styles.rolesGrid}>
          {roles.map((r) => {
            const locked = !r.editable;
            const roleLabel = localizePortRoleLabel(r.role, r.label, t);
            const roleSource = localizePortSource(r, degraded, t);
            return (
              <VStack
                key={r.role}
                surface="quiet"
                dimmed={locked}
                gap={2}
                xstyle={styles.roleCard}
                data-testid={`port-role-${r.role}`}
              >
                <HStack align="center" justify="between" gap={2} wrap="wrap">
                  <VStack gap={0.5} xstyle={styles.roleMeta}>
                    <HStack align="center" gap={2} wrap="wrap">
                      <Text as="span" weight="semibold">
                        {roleLabel}
                      </Text>
                      <Text as="span" type="supporting" family="mono" color="secondary">
                        {r.role}
                      </Text>
                      <Text as="span" type="supporting" family="mono" hasTabularNumbers weight="semibold">
                        :{r.value}
                      </Text>
                    </HStack>
                    {(r.listening || r.is_self) && (
                      <HStack align="center" gap={1.5} wrap="wrap">
                        {r.listening && (
                          <Badge tier="chip" variant="green">
                            {t("local-llm.ports.listening")}
                          </Badge>
                        )}
                        {r.is_self && (
                          <Badge tier="chip" variant="blue">
                            {t("local-llm.ports.self")}
                          </Badge>
                        )}
                      </HStack>
                    )}
                  </VStack>
                  <StackItem xstyle={styles.roleInputWrap}>
                    <TextInput
                      tier="port"
                      label={roleLabel}
                      value={drafts[r.role] ?? String(r.value)}
                      disabled={locked || busy}
                      title={locked ? t("local-llm.ports.locked", { env: r.env_var }) : undefined}
                      onChange={(e) => onDraftChange(r.role, e.target.value)}
                    />
                  </StackItem>
                </HStack>
                <Text as="div" display="block" type="supporting" color="secondary" xstyle={styles.roleSource}>
                  {srcWithHead(roleSource)}
                </Text>
              </VStack>
            );
          })}
        </Grid>

        {hasInvalid && <Banner tier="note" status="warning" title={t("local-llm.ports.invalid")} />}
        {msg && !msg.ok && !msg.reload && <ErrorCodeNotice error={msg.text} />}
        {msg && msg.ok && (
          <Banner tier="note" status="success" title={msg.text} isDismissable onDismiss={onDismissMsg} />
        )}
        {msg && msg.reload && <Banner tier="note" status="warning" title={msg.text} />}
      </VStack>
    </Card>
  );
}

function PortsLoadedBand({ data, error, services }: { data: SettingsResponse; error: unknown; services: ReactNode }) {
  const { t } = usePluginMessages();
  const [snapshotRoles, setSnapshotRoles] = useState<PortRole[]>(() => data.ports.roles);
  const [baseVersion, setBaseVersion] = useState<number | null>(() => data.ports.version);
  const [snapshotDegraded, setSnapshotDegraded] = useState(() => !!data.ports.degraded);
  const [drafts, setDrafts] = useState<Record<string, string>>(() => initDrafts(data.ports.roles));
  const commandRef = useRef<{ key: string; signature: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string; reload?: boolean } | null>(null);

  const parsed = new Map<string, number | null>();
  const changed: PortRole[] = [];
  for (const r of snapshotRoles) {
    const raw = drafts[r.role];
    const n = Number(raw);
    parsed.set(r.role, Number.isInteger(n) && n >= 1024 && n <= 65535 ? n : null);
    if (raw !== String(r.value)) changed.push(r);
  }
  const invalid = changed.filter((r) => parsed.get(r.role) === null);
  const pending = changed.filter((r) => parsed.get(r.role) !== null);
  const canSave = pending.length > 0 && invalid.length === 0;

  async function reload() {
    setBusy(true);
    try {
      const current = await fetchSettingsPorts();
      setSnapshotRoles(current.ports.roles);
      setBaseVersion(current.ports.version);
      setSnapshotDegraded(!!current.ports.degraded);
      setDrafts(initDrafts(current.ports.roles));
      commandRef.current = null;
      setMsg(null);
      refreshSettings();
    } catch (e) {
      setMsg({ ok: false, text: t("local-llm.ports.reload.failed", { error: (e as Error).message }) });
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    const body: Record<string, number> = {};
    for (const r of pending) body[r.role] = parsed.get(r.role)!;
    const signature = JSON.stringify(body);
    setBusy(true);
    setMsg(null);
    try {
      if (snapshotDegraded || baseVersion === null) throw new ApiError(t("local-llm.ports.unavailable"));
      let command = commandRef.current;
      if (!command || command.signature !== signature) {
        command = { key: crypto.randomUUID(), signature };
        commandRef.current = command;
      }
      await savePorts(body, baseVersion, command.key);
      const current = await fetchSettingsPorts();
      setSnapshotRoles(current.ports.roles);
      setBaseVersion(current.ports.version);
      setSnapshotDegraded(!!current.ports.degraded);
      setDrafts(initDrafts(current.ports.roles));
      commandRef.current = null;
      refreshSettings();
      setMsg({ ok: true, text: t("local-llm.ports.saved") });
    } catch (e) {
      if (e instanceof ApiError && e.code === "conflict.expected_version") {
        commandRef.current = null;
        setMsg({ ok: false, text: t("local-llm.ports.conflict"), reload: true });
      } else {
        setMsg({ ok: false, text: (e as Error).message });
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Grid xstyle={enginesStyles.twoCol}>
        <PortsTableCard
          occupants={data.ports.ports}
          roles={snapshotRoles}
          busy={busy}
          canSave={canSave}
          error={error}
          onReload={() => void reload()}
          onSave={() => void save()}
        />
        {services}
      </Grid>
      <PortsRolesCard
        roles={snapshotRoles}
        degraded={snapshotDegraded}
        drafts={drafts}
        busy={busy}
        canSave={canSave}
        hasInvalid={invalid.length > 0}
        msg={msg}
        onDraftChange={(role, value) => {
          commandRef.current = null;
          setDrafts((prev) => ({ ...prev, [role]: value }));
        }}
        onSave={() => void save()}
        onReload={() => void reload()}
        onDismissMsg={() => setMsg(null)}
      />
    </>
  );
}

export function PortsBand({ services }: { services: ReactNode }) {
  const slot = useLazyPlatformSlot("settings");
  const { t } = usePluginMessages();
  const data = slot.data;

  if (slot.loading && !data) {
    return (
      <Grid xstyle={enginesStyles.twoCol}>
        <Card padded={false} data-testid="ports-card">
          <CardHead density="flush" icon="plug" title={t("local-llm.ports.section")} />
          <VStack gap={2} xstyle={styles.bodyPad}>
            <Skeleton w="100%" h={42} />
            <Skeleton w="100%" h={42} />
            <Skeleton w="100%" h={42} />
          </VStack>
        </Card>
        {services}
      </Grid>
    );
  }

  if (!data) {
    return (
      <Grid xstyle={enginesStyles.twoCol}>
        <Card padded={false} data-testid="ports-card">
          <CardHead density="flush" icon="plug" title={t("local-llm.ports.section")} />
          <VStack gap={2} xstyle={styles.bodyPad}>
            <ErrorCodeNotice error={slot.error} onRetry={refreshSettings} />
          </VStack>
        </Card>
        {services}
      </Grid>
    );
  }

  return <PortsLoadedBand data={data} error={slot.error} services={services} />;
}
