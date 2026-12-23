import { ErrorCodeNotice } from "@soiadeck/error-view-ts";
import { Badge, Card, CardHead, HStack, Skeleton, Text, VStack } from "@soiadeck/ui-system-ts";
import { refreshPlatformSlot, useLazyPlatformSlot } from "../../state/platform-slots";
import { usePluginMessages } from "../../i18n";
import { servicesStyles as styles } from "./services.stylex";

const refreshSettings = () => void refreshPlatformSlot("settings");

export function ServicesSection() {
  const slot = useLazyPlatformSlot("settings");
  const { t } = usePluginMessages();
  const data = slot.data;
  const title = t("local-llm.services.section");
  const subtitle = t("local-llm.services.subtitle");

  if (slot.loading && !data) {
    return (
      <Card padded={false} data-testid="services-section">
        <CardHead density="flush" icon="document" title={title} sub={subtitle} />
        <VStack gap={2} xstyle={styles.bodyPad}>
          <Skeleton w="100%" h={42} />
          <Skeleton w="100%" h={42} />
          <Skeleton w="100%" h={42} />
        </VStack>
      </Card>
    );
  }

  if (!data) {
    return (
      <Card padded={false} data-testid="services-section">
        <CardHead density="flush" icon="document" title={title} sub={subtitle} />
        <VStack gap={2} xstyle={styles.bodyPad}>
          <ErrorCodeNotice error={slot.error} onRetry={refreshSettings} />
        </VStack>
      </Card>
    );
  }

  return (
    <Card padded={false} data-testid="services-section">
      <CardHead density="flush" icon="document" title={title} sub={subtitle} />
      {slot.error && (
        <VStack gap={2} xstyle={styles.bodyPad}>
          <ErrorCodeNotice error={slot.error} onRetry={refreshSettings} />
        </VStack>
      )}
      {data.services.length === 0 ? (
        <VStack gap={2} xstyle={styles.bodyPad}>
          <Text as="div" display="block" type="supporting" color="secondary">
            {t("local-llm.services.empty")}
          </Text>
        </VStack>
      ) : (
        <VStack gap={0} minWidthZero>
          {data.services.map((s, idx) => (
            <HStack
              key={s.name}
              align="center"
              justify="between"
              gap={2.5}
              divider={idx < data.services.length - 1 ? "bottom" : undefined}
              xstyle={styles.row}
              data-testid={`service-${s.name}`}
            >
              <VStack gap={0.5} xstyle={styles.main}>
                <Text
                  as="div"
                  display="block"
                  type="supporting"
                  weight="medium"
                  xstyle={styles.truncate}
                  title={s.name}
                >
                  {s.name}
                </Text>
                <Text
                  as="div"
                  display="block"
                  type="supporting"
                  family="mono"
                  color="secondary"
                  xstyle={styles.truncate}
                >
                  {t("local-llm.services.row-meta", { engine: s.engine, port: s.port, size: s.size_gb })}
                </Text>
              </VStack>
              <Badge tier="chip" variant={s.listening ? "green" : "neutral"} xstyle={styles.badge}>
                {s.listening ? t("local-llm.services.listening") : t("local-llm.services.not-listening")}
              </Badge>
            </HStack>
          ))}
        </VStack>
      )}
    </Card>
  );
}
