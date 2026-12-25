import {
  Divider,
  HStack,
  Icon,
  IconButton,
  List,
  ListItem,
  SdClose,
  SdPlus,
  StackItem,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../../i18n";
import { sessionTitle, whenLabel, type Session } from "./chat-format";
import { chatStyles } from "./chat.stylex";

export function ChatSessionsCard({
  sessions,
  curId,
  busy,
  realTok,
  hasCompletedTurns,
  onSelect,
  onNewSession,
  onClose,
  inDrawer = false,
}: {
  sessions: Session[];
  curId: number;
  busy: boolean;
  realTok: boolean;
  hasCompletedTurns: boolean;
  onSelect: (id: number) => void;
  onNewSession: () => void;
  onClose?: () => void;
  inDrawer?: boolean;
}) {
  const { t } = usePluginMessages();
  const showMissingUsage = !realTok && hasCompletedTurns;

  return (
    <VStack gap={0} xstyle={inDrawer ? chatStyles.drawerBody : chatStyles.sessionsRailBody}>
      <HStack gap={1.5} vAlign="center" flexNone xstyle={chatStyles.sessionsHead}>
        <Text type="body" weight="semibold" color="primary">
          {t("local-llm.chat.sessions.title")}
        </Text>
        <Text type="supporting" color="secondary" xstyle={chatStyles.num}>
          {sessions.length}
        </Text>
        <StackItem xstyle={chatStyles.grow} />
        <IconButton
          size="ghost-ic"
          variant="ghost"
          icon={<Icon icon={SdPlus} size={14} />}
          label={t("local-llm.chat.action.new-session")}
          disabled={busy}
          onClick={onNewSession}
          data-testid="chat-sessions-new"
        />
        {inDrawer && onClose && (
          <IconButton
            size="ghost-ic"
            variant="ghost"
            icon={<Icon icon={SdClose} size={14} />}
            label={t("local-llm.chat.action.back-short")}
            onClick={onClose}
            data-testid="chat-sessions-drawer-close"
          />
        )}
      </HStack>

      <Text as="div" display="block" type="supporting" color="secondary" xstyle={chatStyles.sessionsNote}>
        {t("local-llm.chat.sessions.note")}
      </Text>

      <VStack gap={0} xstyle={chatStyles.sessionsList}>
        <List tier="rows">
          {sessions.map((s) => {
            const turns = s.msgs.filter((m) => m.role === "user").length;
            const generatingSuffix = busy && s.id === curId ? ` · ${t("local-llm.chat.sessions.generating")}` : "";
            return (
              <ListItem
                key={s.id}
                label={sessionTitle(s, t)}
                description={`${whenLabel(s.createdAt, t)} · ${t("local-llm.chat.sessions.turns", { count: turns })}${generatingSuffix}`}
                isSelected={s.id === curId}
                isDisabled={busy && s.id !== curId}
                onClick={() => {
                  if (!busy) onSelect(s.id);
                }}
                data-testid="chat-session"
              />
            );
          })}
        </List>
      </VStack>

      <StackItem flexNone xstyle={chatStyles.sessionsFoot}>
        <Divider />
        <VStack gap={0.5} xstyle={chatStyles.sessionsFootInner}>
          {showMissingUsage ? (
            <>
              <Text as="div" display="block" type="supporting" weight="semibold" color="warning">
                {t("local-llm.chat.sessions.usage-missing-lead")}
              </Text>
              <Text as="div" display="block" type="supporting" color="secondary">
                {t("local-llm.chat.speed.shards-note-lead")}
                {t("local-llm.chat.speed.shards-note-strong")}
                {t("local-llm.chat.speed.shards-note-tail")}
              </Text>
            </>
          ) : (
            <Text as="div" display="block" type="supporting" color="secondary">
              {t("local-llm.chat.sessions.usage-exact-note")}
            </Text>
          )}
        </VStack>
      </StackItem>
    </VStack>
  );
}
