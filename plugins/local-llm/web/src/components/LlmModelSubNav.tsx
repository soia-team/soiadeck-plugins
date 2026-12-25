import { HStack, StackItem, Tabs, Text } from "@soiadeck/ui-system-ts";
import type { TabItem } from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../i18n";
import { openLlmModelSubPage, useResolvedLlmModelTarget, type LlmModelTab } from "../hooks/use-llm-navigation";
import { llmModelSubNavStyles as s } from "./llm-model-subnav.stylex";

export interface LlmModelSubNavProps {
  readonly active: LlmModelTab;
  readonly arg: string;
  readonly onSelect?: (sub: LlmModelTab, arg: string) => void;
}

export function LlmModelSubNav({ active, arg, onSelect = openLlmModelSubPage }: LlmModelSubNavProps) {
  const { t } = usePluginMessages();
  const resolved = useResolvedLlmModelTarget(active, arg);

  const items: TabItem[] = [
    {
      value: "detail",
      label: t("local-llm.model-subnav.detail"),
      data: { "data-testid": "llm-model-subnav-detail" },
    },
    ...(resolved.canOpenChat
      ? [
          {
            value: "chat",
            label: t("local-llm.model-subnav.chat"),
            data: { "data-testid": "llm-model-subnav-chat" },
          },
        ]
      : []),
    {
      value: "logs",
      label: t("local-llm.model-subnav.logs"),
      data: { "data-testid": "llm-model-subnav-logs" },
    },
  ];

  function handleChange(next: string) {
    if (next === active) return;
    if (next === "detail") {
      onSelect("detail", resolved.detailArg);
    } else if (next === "chat") {
      onSelect("chat", resolved.chatArg);
    } else if (next === "logs") {
      onSelect("logs", resolved.logsArg);
    }
  }

  return (
    <HStack align="center" divider="bottom" minWidthZero xstyle={s.bar} data-testid="llm-model-subnav">
      <Text
        as="span"
        type="supporting"
        family="mono"
        color="secondary"
        title={resolved.titlePath || resolved.displayName}
        xstyle={s.modelName}
        data-testid="llm-model-subnav-name"
      >
        {resolved.displayName}
      </Text>
      <StackItem xstyle={s.tabsWrap}>
        <Tabs
          tier="standard"
          pattern="navigation"
          label={t("local-llm.model-subnav.label")}
          value={active}
          onChange={handleChange}
          items={items}
        />
      </StackItem>
    </HStack>
  );
}
