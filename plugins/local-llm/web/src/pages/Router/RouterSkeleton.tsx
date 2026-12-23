import { Card, Divider, Grid, HStack, Skeleton, StackItem, VStack } from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../../i18n";
import { routerStyles as s } from "./router.stylex";

const ROW_COUNT = 4;

export function RouterSkeleton() {
  const { t } = usePluginMessages();
  const labelH = "calc(var(--text-label-size) * 1.4286)";
  const supportingH = "calc(var(--text-supporting-size) * 1.4167)";
  const connLineH = "calc(var(--text-supporting-size) * 1.5)";
  const largeH = "calc(var(--text-large-size) * 1.3)";

  return (
    <VStack
      xstyle={s.stack}
      role="status"
      aria-busy="true"
      aria-label={t("local-llm.router.loading.aria")}
      data-testid="llm-router-skeleton"
    >
      <Card variant="panel" padded={false} overflow="hidden">
        <Grid xstyle={s.heroBody}>
          <VStack gap={0} xstyle={s.heroLeft}>
            <Skeleton w="calc(var(--spacing-10) * 3)" h="var(--size-status-chip)" radius="rounded" />
            <StackItem xstyle={s.heroTitle}>
              <Skeleton w="calc(var(--spacing-10) * 4)" h={largeH} radius={2} />
            </StackItem>
            <Skeleton w="calc(var(--spacing-10) * 6)" h="var(--size-element-sm)" radius={2} />
            <StackItem xstyle={s.heroIntro}>
              <VStack gap={1.5}>
                <Skeleton w="92%" h={supportingH} radius={2} />
                <Skeleton w="68%" h={supportingH} radius={2} />
              </VStack>
            </StackItem>
          </VStack>
          <HStack gap={2} xstyle={s.heroActions}>
            <Skeleton w="calc(var(--spacing-10) + var(--spacing-4))" h="var(--size-element-sm)" radius={2} />
            <Skeleton w="calc(var(--spacing-10) + var(--spacing-4))" h="var(--size-element-sm)" radius={2} />
          </HStack>
        </Grid>
        <HStack divider="top" wrap="wrap" xstyle={s.heroMeta}>
          <Skeleton w="calc(var(--spacing-10) * 6)" h={supportingH} radius={2} />
          <Skeleton w="calc(var(--spacing-10) * 4)" h={supportingH} radius={2} />
          <Skeleton w="calc(var(--spacing-10) * 6)" h={supportingH} radius={2} />
        </HStack>
      </Card>

      <Card variant="solid" padding={0} xstyle={s.card} contentXstyle={s.cardContent}>
        <HStack gap={2.5} vAlign="center" wrap="wrap" xstyle={s.cardHead}>
          <Skeleton w="calc(var(--spacing-10) * 2)" h={labelH} radius={2} />
          <Skeleton w="calc(var(--spacing-10) * 7)" h={supportingH} radius={2} />
          <StackItem xstyle={s.pushEnd}>
            <Skeleton w="calc(var(--spacing-10) * 2)" h="var(--size-element-sm)" radius={2} />
          </StackItem>
        </HStack>
        <Grid xstyle={s.flowGrid}>
          <Card variant="solid" radius="box" padding={0} xstyle={s.nodeBox} contentXstyle={s.nodeContent}>
            <Skeleton w="calc(var(--spacing-10) + var(--spacing-4))" h={supportingH} radius={2} />
            <Skeleton w="calc(var(--spacing-10) * 4)" h={supportingH} radius={2} />
          </Card>
          <StackItem xstyle={s.wireWrap} aria-hidden="true">
            <Divider lineStyle="dashed" xstyle={s.wireHorizontal} />
            <Divider lineStyle="dashed" orientation="vertical" xstyle={s.wireVertical} />
          </StackItem>
          <Card variant="band" radius="box" padding={0} xstyle={s.nodeBox} contentXstyle={s.nodeContent}>
            <Skeleton w="calc(var(--spacing-10) + var(--spacing-4))" h={supportingH} radius={2} />
            <Skeleton w="calc(var(--spacing-10) + var(--spacing-5))" h={labelH} radius={2} />
          </Card>
          <StackItem xstyle={s.wireWrap} aria-hidden="true">
            <Divider lineStyle="dashed" xstyle={s.wireHorizontal} />
            <Divider lineStyle="dashed" orientation="vertical" xstyle={s.wireVertical} />
          </StackItem>
          <VStack gap={1} minWidthZero>
            {Array.from({ length: ROW_COUNT }, (_, index) => (
              <Card key={index} variant="hash" padding={0} xstyle={s.modelRow}>
                <Grid xstyle={s.modelRowGrid}>
                  <Skeleton w="var(--size-status-dot)" h="var(--size-status-dot)" radius="rounded" />
                  <Skeleton w="46%" h={supportingH} radius={2} />
                  <Skeleton w="var(--spacing-11)" h={supportingH} radius={2} />
                  <Skeleton w="calc(var(--spacing-10) + var(--spacing-5))" h={supportingH} radius={2} />
                </Grid>
              </Card>
            ))}
          </VStack>
        </Grid>
        <VStack gap={0.75} minWidthZero>
          <Skeleton w="92%" h={supportingH} radius={2} />
          <Skeleton w="54%" h={supportingH} radius={2} />
        </VStack>
      </Card>

      <Grid xstyle={s.bottomGrid}>
        <Card variant="solid" padding={0} xstyle={s.card} contentXstyle={s.cardContent}>
          <HStack gap={2.5} vAlign="center" xstyle={s.cardHead}>
            <Skeleton w="calc(var(--spacing-10) * 2)" h={labelH} radius={2} />
            <StackItem xstyle={s.pushEnd}>
              <Skeleton w="calc(var(--spacing-10) * 2)" h="var(--size-badge-chip)" radius="rounded" />
            </StackItem>
          </HStack>
          <VStack gap={0} minWidthZero>
            {Array.from({ length: ROW_COUNT }, (_, index) => (
              <VStack key={index} gap={0} divider="top" xstyle={s.connRow}>
                <Grid xstyle={s.connRowGrid}>
                  <VStack gap={0.5} xstyle={s.connLabel}>
                    <Skeleton w="45%" h={connLineH} radius={2} />
                    <Skeleton w="78%" h={connLineH} radius={2} />
                  </VStack>
                  <Skeleton w="85%" h="var(--size-element-sm)" radius={2} />
                  <Skeleton w="calc(var(--spacing-10) + var(--spacing-3))" h="var(--size-element-sm)" radius={2} />
                </Grid>
              </VStack>
            ))}
          </VStack>
        </Card>

        <Card variant="solid" padding={0} xstyle={s.card} contentXstyle={s.cardContent}>
          <HStack gap={2.5} vAlign="center" xstyle={s.cardHead}>
            <Skeleton w="calc(var(--spacing-10) * 2)" h={labelH} radius={2} />
            <Skeleton w="calc(var(--spacing-10) * 3)" h={supportingH} radius={2} />
          </HStack>
          <Skeleton w="calc(var(--spacing-10) * 4)" h="var(--size-element-sm)" radius={2} />
          <VStack gap={1.5} minWidthZero>
            <HStack surface="note" justify="between" vAlign="center" xstyle={s.effortMapRow}>
              <Skeleton w="24%" h={supportingH} radius={2} />
              <Skeleton w="44%" h={supportingH} radius={2} />
            </HStack>
            <HStack surface="note" justify="between" vAlign="center" xstyle={s.effortMapRow}>
              <Skeleton w="24%" h={supportingH} radius={2} />
              <Skeleton w="48%" h={supportingH} radius={2} />
            </HStack>
          </VStack>
          <Skeleton w="64%" h="var(--size-badge-chip)" radius={2} />
          <VStack gap={1}>
            <Skeleton w="90%" h={supportingH} radius={2} />
            <Skeleton w="62%" h={supportingH} radius={2} />
          </VStack>
        </Card>
      </Grid>
    </VStack>
  );
}
