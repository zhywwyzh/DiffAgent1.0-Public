import {
  IAgentScopeRuntimeWebUISession,
  IAgentScopeRuntimeWebUISessionAPI,
  IAgentScopeRuntimeWebUIMessage,
} from "@agentscope-ai/chat";
import type { IAgentScopeRuntimeResponse } from "@agentscope-ai/chat/lib/AgentScopeRuntimeWebUI/core/AgentScopeRuntime/types";
import { message } from "antd";
import i18n from "../../../i18n";
import api, { type ChatSpec, type Message } from "../../../api";

interface CustomWindow extends Window {
  currentChatId?: string;
  currentSessionId?: string;
  currentUserId?: string;
  currentChannel?: string;
  pendingSessionMeta?: Record<string, unknown>;
  currentPlanExecuting?: boolean;
}

declare const window: CustomWindow;

// ---------------------------------------------------------------------------
// Local helper types
// ---------------------------------------------------------------------------

/** A single item inside a message's content array. */
interface ContentItem {
  type: string;
  text?: string;
  [key: string]: unknown;
}

/** A backend message after role-normalisation (output of toOutputMessage). */
interface OutputMessage extends Omit<Message, "role"> {
  role: string;
  metadata: null;
  sequence_number?: number;
}

/**
 * Extended session carrying extra fields that the library type does not define
 * but our backend / window globals require.
 */
interface ExtendedSession extends IAgentScopeRuntimeWebUISession {
  sessionId: string;
  userId: string;
  channel: string;
  meta: Record<string, unknown>;
}

interface SessionChangeDetail {
  chatId: string;
  sessionId: string;
  userId: string;
  channel: string;
  meta: Record<string, unknown>;
}

export interface SessionMessagesUpdateDetail {
  chatId: string;
  sessionId: string;
  messages: IAgentScopeRuntimeWebUIMessage[];
}

interface PersistedActiveSession {
  chatId?: string;
  sessionId?: string;
  userId?: string;
  channel?: string;
}

type ApprovalStatus = "pending" | "confirmed" | "modified" | "cancelled";
export const SESSION_MESSAGES_UPDATED_EVENT =
  "copaw:chat-session-messages-updated";
const RESOLVED_APPROVAL_STATUSES = new Set<ApprovalStatus>([
  "confirmed",
  "modified",
  "cancelled",
]);
const TERMINAL_RESPONSE_STATUSES = new Set([
  "completed",
  "failed",
  "canceled",
  "cancelled",
  "rejected",
]);
const TRANSIENT_MESSAGE_COMPARE_IGNORED_KEYS = new Set([
  "id",
  "history",
  "msgStatus",
  "created_at",
  "completed_at",
  "sequence_number",
]);

// ---------------------------------------------------------------------------
// Message conversion: backend flat messages → card-based UI format
// ---------------------------------------------------------------------------

function generateId(): string {
  return `${Date.now()}-${Math.random().toString(36).substr(2, 9)}`;
}

function stableStringifyComparableValue(
  value: unknown,
  ignoredKeys: Set<string> = TRANSIENT_MESSAGE_COMPARE_IGNORED_KEYS,
): string {
  if (value === null || value === undefined) {
    return String(value);
  }
  if (
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  ) {
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return `[${value
      .map((item) => stableStringifyComparableValue(item, ignoredKeys))
      .join(",")}]`;
  }
  if (typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>)
      .filter(([key]) => !ignoredKeys.has(key))
      .sort(([left], [right]) => left.localeCompare(right))
      .map(
        ([key, nestedValue]) =>
          `${JSON.stringify(key)}:${stableStringifyComparableValue(
            nestedValue,
            ignoredKeys,
          )}`,
      );
    return `{${entries.join(",")}}`;
  }
  return JSON.stringify(String(value));
}

function buildComparableMessageSignature(
  message: IAgentScopeRuntimeWebUIMessage,
): string {
  return stableStringifyComparableValue(message);
}

function extractApprovalPayloadFromContent(
  content: unknown,
): Record<string, unknown> | null {
  if (!Array.isArray(content)) {
    return null;
  }

  for (const item of content as Array<{
    type?: string;
    data?: Record<string, unknown>;
  }>) {
    if (item?.type === "data" && item.data && typeof item.data === "object") {
      return item.data;
    }
  }

  return null;
}

function extractApprovalRequestIdFromPayload(
  payload: Record<string, unknown> | null | undefined,
): string {
  if (!payload) {
    return "";
  }

  return String(payload.approval_request_id || payload.id || "").trim();
}

function extractResolvedApprovalRequestIds(
  historyMessages: IAgentScopeRuntimeWebUIMessage[],
): Set<string> {
  const resolvedApprovalRequestIds = new Set<string>();

  historyMessages.forEach((message) => {
    const cards = Array.isArray(message?.cards) ? message.cards : [];
    cards.forEach((card) => {
      if (card?.code !== "AgentScopeRuntimeResponseCard") {
        return;
      }

      const responseData = card.data as
        | {
            output?: Array<{
              type?: string;
              content?: unknown;
            }>;
          }
        | undefined;
      const outputMessages = Array.isArray(responseData?.output)
        ? responseData.output
        : [];

      outputMessages.forEach((outputMessage) => {
        if (outputMessage?.type !== "mcp_approval_request") {
          return;
        }

        const payload = extractApprovalPayloadFromContent(outputMessage.content);
        const approvalRequestId = extractApprovalRequestIdFromPayload(payload);
        const status = String(payload?.status || "").trim() as ApprovalStatus | "";

        if (
          approvalRequestId &&
          status &&
          RESOLVED_APPROVAL_STATUSES.has(status as ApprovalStatus)
        ) {
          resolvedApprovalRequestIds.add(approvalRequestId);
        }
      });
    });
  });

  return resolvedApprovalRequestIds;
}

function extractApprovalResponseRequestId(
  message: IAgentScopeRuntimeWebUIMessage,
): string {
  const cards = Array.isArray(message?.cards) ? message.cards : [];
  const requestCard = cards.find(
    (card) => card?.code === "AgentScopeRuntimeRequestCard",
  );
  const requestData = requestCard?.data as
    | {
        input?: Array<{
          type?: string;
          content?: unknown;
        }>;
      }
    | undefined;
  const inputMessages = Array.isArray(requestData?.input) ? requestData.input : [];

  for (let i = inputMessages.length - 1; i >= 0; i -= 1) {
    const inputMessage = inputMessages[i];
    if (inputMessage?.type !== "mcp_approval_response") {
      continue;
    }

    return extractApprovalRequestIdFromPayload(
      extractApprovalPayloadFromContent(inputMessage.content),
    );
  }

  return "";
}

/**
 * Extract plain text from a message's content array.
 */
function extractTextFromContent(content: unknown): string {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return String(content || "");
  return (content as ContentItem[])
    .filter((c) => c.type === "text")
    .map((c) => c.text || "")
    .filter(Boolean)
    .join("\n");
}

/**
 * Convert a backend message to a response output message.
 * - Maps system + plugin_call_output → role "tool"
 * - Strips metadata (not used in card rendering)
 */
function toOutputMessage(msg: Message): OutputMessage {
  let role = msg.role;
  if (msg.type === "plugin_call_output" && role === "system") {
    role = "tool";
  }
  return {
    ...msg,
    role,
    metadata: null,
  };
}

/**
 * Build a user card (AgentScopeRuntimeRequestCard) from a user message.
 */
function buildUserCard(msg: Message): IAgentScopeRuntimeWebUIMessage {
  const text = extractTextFromContent(msg.content);
  return {
    id: (msg.id as string) || generateId(),
    role: "user",
    cards: [
      {
        code: "AgentScopeRuntimeRequestCard",
        data: {
          input: [
            {
              role: "user",
              type: "message",
              content: [{ type: "text", text, status: "created" }],
            },
          ],
        },
      },
    ],
  };
}

/**
 * Build an assistant response card (AgentScopeRuntimeResponseCard)
 * wrapping a group of consecutive non-user output messages.
 */
function buildResponseCard(
  outputMessages: OutputMessage[],
): IAgentScopeRuntimeWebUIMessage {
  const now = Math.floor(Date.now() / 1000);
  const maxSeq = outputMessages.reduce(
    (max: number, m: OutputMessage) => Math.max(max, m.sequence_number || 0),
    0,
  );
  const firstId = String(outputMessages[0]?.id || "response");
  const lastId = String(outputMessages[outputMessages.length - 1]?.id || firstId);
  const stableResponseId = `response_${firstId}_${lastId}_${outputMessages.length}`;
  return {
    id: stableResponseId,
    role: "assistant",
    cards: [
      {
        code: "AgentScopeRuntimeResponseCard",
        data: {
          id: stableResponseId,
          output: outputMessages,
          object: "response",
          status: "completed",
          created_at: now,
          sequence_number: maxSeq + 1,
          error: null,
          completed_at: now,
          usage: null,
        },
      },
    ],
    msgStatus: "finished",
  };
}

/**
 * Convert flat backend messages into the card-based format expected by
 * the @agentscope-ai/chat component.
 *
 * - User messages → AgentScopeRuntimeRequestCard
 * - Consecutive non-user messages (assistant / system / tool) → grouped
 *   into a single AgentScopeRuntimeResponseCard with all messages in
 *   the `output` array, supporting plugin_call & plugin_call_output.
 */
function convertMessages(
  messages: Message[],
): IAgentScopeRuntimeWebUIMessage[] {
  const result: IAgentScopeRuntimeWebUIMessage[] = [];
  let i = 0;

  while (i < messages.length) {
    const msg = messages[i];

    if (msg.role === "user") {
      result.push(buildUserCard(msg));
      i++;
    } else {
      // Group consecutive non-user messages into one response card
      const outputMsgs: OutputMessage[] = [];
      while (i < messages.length && messages[i].role !== "user") {
        outputMsgs.push(toOutputMessage(messages[i]));
        i++;
      }
      if (outputMsgs.length > 0) {
        result.push(buildResponseCard(outputMsgs));
      }
    }
  }

  return result;
}

function mergeHistoryWithLocalMessages(
  historyMessages: IAgentScopeRuntimeWebUIMessage[],
  localMessages: IAgentScopeRuntimeWebUIMessage[],
): IAgentScopeRuntimeWebUIMessage[] {
  if (!localMessages.length) {
    return historyMessages;
  }
  if (!historyMessages.length) {
    return localMessages;
  }

  const mergedMessages = [...historyMessages];
  const historyIds = new Set(
    historyMessages.map((message) => String(message?.id || "")).filter(Boolean),
  );
  const historyFingerprints = new Map<string, number>();
  const resolvedApprovalRequestIds =
    extractResolvedApprovalRequestIds(historyMessages);

  historyMessages.forEach((message) => {
    const fingerprint = buildComparableMessageSignature(message);
    historyFingerprints.set(
      fingerprint,
      (historyFingerprints.get(fingerprint) || 0) + 1,
    );
  });

  localMessages.forEach((message) => {
    const cards = Array.isArray(message?.cards) ? message.cards : [];
    const isUserRequestCard =
      message?.role === "user" ||
      cards.some((card) => card?.code === "AgentScopeRuntimeRequestCard");
    const responseCard = cards.find(
      (card) => card?.code === "AgentScopeRuntimeResponseCard",
    );
    const responseStatus =
      typeof responseCard?.data?.status === "string"
        ? responseCard.data.status
        : "";
    const isPendingAssistantResponse =
      message?.role === "assistant" &&
      (String(message?.msgStatus || "").trim() === "generating" ||
        !responseStatus ||
        !TERMINAL_RESPONSE_STATUSES.has(responseStatus));
    if (!isUserRequestCard && !isPendingAssistantResponse) {
      return;
    }

    const approvalResponseRequestId = isUserRequestCard
      ? extractApprovalResponseRequestId(message)
      : "";
    if (
      approvalResponseRequestId &&
      resolvedApprovalRequestIds.has(approvalResponseRequestId)
    ) {
      return;
    }

    const messageId = String(message?.id || "");
    if (messageId && historyIds.has(messageId)) {
      return;
    }

    const fingerprint = buildComparableMessageSignature(message);
    const existingCount = historyFingerprints.get(fingerprint) || 0;
    if (existingCount > 0) {
      historyFingerprints.set(fingerprint, existingCount - 1);
      return;
    }

    mergedMessages.push(message);
  });

  return mergedMessages;
}

function chatSpecToSession(chat: ChatSpec): ExtendedSession {
  return {
    id: chat.id,
    name: (chat as ChatSpec & { name?: string }).name || "New Chat",
    sessionId: chat.session_id,
    userId: chat.user_id,
    channel: chat.channel,
    messages: [],
    meta: chat.meta || {},
  } as ExtendedSession;
}

class SessionApi implements IAgentScopeRuntimeWebUISessionAPI {
  private lsKey: string;
  private aliasLsKey: string;
  private activeSessionLsKey: string;
  private sessionList: IAgentScopeRuntimeWebUISession[];
  private fetchPromise: Promise<IAgentScopeRuntimeWebUISession[]> | null = null;
  private lastFetchTime: number = 0;
  private cacheTimeout: number = 5000;
  private chatIdAliases: Map<string, string> = new Map();

  private sessionCache: Map<
    string,
    { session: IAgentScopeRuntimeWebUISession; timestamp: number }
  > = new Map();
  private sessionFetchPromises: Map<
    string,
    Promise<IAgentScopeRuntimeWebUISession>
  > = new Map();
  private sessionCacheTimeout: number = 5000;

  constructor() {
    this.lsKey = "agent-scope-runtime-webui-sessions";
    this.aliasLsKey = "agent-scope-runtime-webui-chat-aliases";
    this.activeSessionLsKey = "agent-scope-runtime-webui-active-session";
    this.chatIdAliases = this.loadPersistedChatAliases();
    this.sessionList = this.loadPersistedSessionList();
    this.restorePersistedActiveSession();
    this.seedSessionCacheFromList();
  }

  private loadPersistedSessionList(): IAgentScopeRuntimeWebUISession[] {
    try {
      const persisted = JSON.parse(localStorage.getItem(this.lsKey) || "[]");
      return Array.isArray(persisted) ? persisted : [];
    } catch {
      return [];
    }
  }

  private loadPersistedChatAliases(): Map<string, string> {
    try {
      const persisted = JSON.parse(localStorage.getItem(this.aliasLsKey) || "[]");
      if (!Array.isArray(persisted)) {
        return new Map();
      }

      return new Map(
        persisted.filter(
          (entry): entry is [string, string] =>
            Array.isArray(entry) &&
            entry.length === 2 &&
            typeof entry[0] === "string" &&
            typeof entry[1] === "string" &&
            entry[0].trim().length > 0 &&
            entry[1].trim().length > 0,
        ),
      );
    } catch {
      return new Map();
    }
  }

  private persistChatIdAliases(): void {
    localStorage.setItem(
      this.aliasLsKey,
      JSON.stringify(Array.from(this.chatIdAliases.entries())),
    );
  }

  private loadPersistedActiveSession(): PersistedActiveSession | null {
    try {
      const persisted = JSON.parse(
        localStorage.getItem(this.activeSessionLsKey) || "null",
      );
      if (!persisted || typeof persisted !== "object") {
        return null;
      }
      return persisted as PersistedActiveSession;
    } catch {
      return null;
    }
  }

  private restorePersistedActiveSession(): void {
    const persisted = this.loadPersistedActiveSession();
    if (!persisted) {
      return;
    }

    const persistedChatId =
      typeof persisted.chatId === "string" ? persisted.chatId : "";
    const resolvedChatId = persistedChatId
      ? this.resolveChatId(persistedChatId)
      : "";

    if (resolvedChatId || persistedChatId) {
      window.currentChatId = resolvedChatId || persistedChatId;
    }
    if (typeof persisted.sessionId === "string") {
      window.currentSessionId = persisted.sessionId;
    }
    if (typeof persisted.userId === "string") {
      window.currentUserId = persisted.userId;
    }
    if (typeof persisted.channel === "string") {
      window.currentChannel = persisted.channel;
    }
  }

  private persistActiveSession(session: ExtendedSession): void {
    localStorage.setItem(
      this.activeSessionLsKey,
      JSON.stringify({
        chatId: session.id,
        sessionId: session.sessionId || "",
        userId: session.userId || "default",
        channel: session.channel || "console",
      } satisfies PersistedActiveSession),
    );
  }

  private clearPersistedActiveSession(chatId?: string): void {
    if (!chatId) {
      localStorage.removeItem(this.activeSessionLsKey);
      return;
    }

    const persisted = this.loadPersistedActiveSession();
    if (!persisted) {
      return;
    }

    const persistedChatId =
      typeof persisted.chatId === "string" ? persisted.chatId : "";
    const resolvedPersistedChatId = persistedChatId
      ? this.resolveChatId(persistedChatId)
      : "";

    if (
      persistedChatId === chatId ||
      resolvedPersistedChatId === chatId ||
      window.currentChatId === chatId
    ) {
      localStorage.removeItem(this.activeSessionLsKey);
    }
  }

  private seedSessionCacheFromList(): void {
    this.sessionList.forEach((session) => {
      if (!session?.id) return;
      this.sessionCache.set(session.id, {
        session,
        // Persisted sessions come from localStorage and may contain stale
        // message cards. Force the first access after page reload to refetch
        // from the backend instead of trusting the hydrated cache.
        timestamp: 0,
      });
    });
  }

  private isLocalOnlySessionId(sessionId?: string): boolean {
    if (!sessionId) return false;
    return /^\d+$/.test(sessionId) || sessionId.startsWith("temp-");
  }

  private createDraftSession(): ExtendedSession {
    const draftId = Date.now().toString();
    const draftSession = {
      id: draftId,
      name: "New Chat",
      sessionId: draftId,
      userId: "default",
      channel: "console",
      messages: [],
      meta: {},
    } as ExtendedSession;

    this.sessionCache.set(draftId, {
      session: draftSession,
      timestamp: Date.now(),
    });
    return draftSession;
  }

  private getPreferredCurrentChatId(): string | null {
    const candidate =
      window.currentChatId ||
      this.loadPersistedActiveSession()?.chatId ||
      null;
    if (!candidate) {
      return null;
    }
    return this.resolveChatId(candidate);
  }

  private prioritizeCurrentChat<T extends { id: string }>(sessions: T[]): T[] {
    const currentChatId = this.getPreferredCurrentChatId();
    if (!currentChatId) {
      return sessions;
    }

    const currentIndex = sessions.findIndex((session) => session.id === currentChatId);
    if (currentIndex <= 0) {
      return sessions;
    }

    const nextSessions = [...sessions];
    const [currentSession] = nextSessions.splice(currentIndex, 1);
    nextSessions.unshift(currentSession);
    return nextSessions;
  }

  private resolveChatId(sessionId: string): string {
    let resolved = sessionId;
    const seen = new Set<string>();

    while (this.chatIdAliases.has(resolved) && !seen.has(resolved)) {
      seen.add(resolved);
      resolved = this.chatIdAliases.get(resolved) || resolved;
    }

    return resolved;
  }

  private removeChatAliases(chatId: string): void {
    if (!chatId) {
      return;
    }

    let changed = false;
    Array.from(this.chatIdAliases.entries()).forEach(([fromId, toId]) => {
      if (fromId === chatId || toId === chatId) {
        this.chatIdAliases.delete(fromId);
        changed = true;
      }
    });

    if (changed) {
      this.persistChatIdAliases();
    }
  }

  private persistSessionList(): void {
    localStorage.setItem(this.lsKey, JSON.stringify(this.sessionList));
    this.lastFetchTime = Date.now();
  }

  private upsertSession(
    session: ExtendedSession,
    previousId?: string,
  ): ExtendedSession {
    const preservedIds = new Set(
      [session.id, previousId].filter((value): value is string => Boolean(value)),
    );
    const previousIndex = this.sessionList.findIndex(
      (item) => item.id === previousId || item.id === session.id,
    );
    const nextList = this.sessionList.filter((item) => !preservedIds.has(item.id));
    const insertIndex =
      previousIndex >= 0 ? Math.min(previousIndex, nextList.length) : 0;

    nextList.splice(insertIndex, 0, session);
    this.sessionList = nextList;
    this.sessionCache.delete(previousId || "");
    this.sessionCache.set(session.id, {
      session,
      timestamp: Date.now(),
    });
    this.persistSessionList();
    return session;
  }

  private emitSessionMessagesUpdated(session: ExtendedSession): void {
    window.dispatchEvent(
      new CustomEvent<SessionMessagesUpdateDetail>(
        SESSION_MESSAGES_UPDATED_EVENT,
        {
          detail: {
            chatId: session.id,
            sessionId: session.sessionId || "",
            messages: (session.messages || []) as IAgentScopeRuntimeWebUIMessage[],
          },
        },
      ),
    );
  }

  private findSession(
    chatId?: string | null,
    runtimeSessionId?: string | null,
  ): ExtendedSession | null {
    const normalizedChatId = chatId ? this.resolveChatId(chatId) : "";
    if (normalizedChatId) {
      const sessionByChatId = this.sessionList.find(
        (session) => session.id === normalizedChatId,
      ) as ExtendedSession | undefined;
      if (sessionByChatId) {
        return sessionByChatId;
      }
    }

    const normalizedRuntimeSessionId = (runtimeSessionId || "").trim();
    if (normalizedRuntimeSessionId) {
      const aliasedRuntimeChatId = this.resolveChatId(normalizedRuntimeSessionId);
      if (aliasedRuntimeChatId && aliasedRuntimeChatId !== normalizedRuntimeSessionId) {
        const sessionByRuntimeAlias = this.sessionList.find(
          (session) => session.id === aliasedRuntimeChatId,
        ) as ExtendedSession | undefined;
        if (sessionByRuntimeAlias) {
          return sessionByRuntimeAlias;
        }
      }

      const sessionByRuntimeId = this.sessionList.find((session) => {
        const typedSession = session as ExtendedSession;
        return typedSession.sessionId === normalizedRuntimeSessionId;
      }) as ExtendedSession | undefined;
      if (sessionByRuntimeId) {
        return sessionByRuntimeId;
      }
    }

    return null;
  }

  private emitSessionChange(session: ExtendedSession): void {
    window.currentChatId = session.id;
    window.currentSessionId = session.sessionId || "";
    window.currentUserId = session.userId || "default";
    window.currentChannel = session.channel || "console";
    this.persistActiveSession(session);
    window.dispatchEvent(
      new CustomEvent<SessionChangeDetail>("copaw:chat-session-change", {
        detail: {
          chatId: session.id,
          sessionId: session.sessionId || "",
          userId: session.userId || "default",
          channel: session.channel || "console",
          meta: session.meta || {},
        },
      }),
    );
  }

  private createEmptySession(sessionId: string): ExtendedSession {
    const session = {
      id: sessionId,
      name: "New Chat",
      sessionId: sessionId,
      userId: "default",
      channel: "console",
      messages: [],
      meta: {},
    } as ExtendedSession;
    this.emitSessionChange(session);
    return session;
  }

  getLatestResponseMessageId(
    chatId?: string | null,
    runtimeSessionId?: string | null,
  ): string | null {
    const session = this.findSession(chatId, runtimeSessionId);
    if (!session) {
      return null;
    }

    const messages = Array.isArray(session.messages) ? session.messages : [];
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      const candidate = messages[i];
      const cards = Array.isArray(candidate?.cards) ? candidate.cards : [];
      const isResponseMessage =
        candidate?.role === "assistant" ||
        cards.some((card) => card?.code === "AgentScopeRuntimeResponseCard");
      const messageId = String(candidate?.id || "").trim();
      if (isResponseMessage && messageId) {
        return messageId;
      }
    }

    return null;
  }

  upsertMirroredResponse(
    chatId: string | null | undefined,
    runtimeSessionId: string | null | undefined,
    responseMessageId: string | null | undefined,
    responseCardData: IAgentScopeRuntimeResponse,
  ): ExtendedSession | null {
    const currentSession = this.findSession(chatId, runtimeSessionId);
    if (!currentSession) {
      return null;
    }

    const nextResponseMessageId =
      String(
        responseMessageId ||
          this.getLatestResponseMessageId(currentSession.id, currentSession.sessionId) ||
          "",
      ).trim() || `response-${currentSession.id}-${Date.now()}`;
    const existingMessages = Array.isArray(currentSession.messages)
      ? [...currentSession.messages]
      : [];
    const nextResponseMessage = {
      id: nextResponseMessageId,
      role: "assistant",
      cards: [
        {
          code: "AgentScopeRuntimeResponseCard",
          data: responseCardData,
        },
      ],
      msgStatus: TERMINAL_RESPONSE_STATUSES.has(
        String(responseCardData.status || "").trim(),
      )
        ? "finished"
        : "generating",
    } as IAgentScopeRuntimeWebUIMessage;

    const existingIndex = existingMessages.findIndex(
      (message) => String(message?.id || "") === nextResponseMessageId,
    );

    if (existingIndex >= 0) {
      existingMessages[existingIndex] = {
        ...existingMessages[existingIndex],
        ...nextResponseMessage,
      };
    } else {
      existingMessages.push(nextResponseMessage);
    }

    const updatedSession = {
      ...currentSession,
      messages: existingMessages,
    } as ExtendedSession;
    this.upsertSession(updatedSession, currentSession.id);
    this.emitSessionMessagesUpdated(updatedSession);
    return updatedSession;
  }

  updateApprovalRequestStatus(
    sessionId: string,
    approvalRequestId: string,
    status: ApprovalStatus,
  ): ExtendedSession | null {
    const resolvedSessionId = this.resolveChatId(sessionId);
    const index = this.sessionList.findIndex((item) => item.id === resolvedSessionId);
    if (index < 0 || !approvalRequestId) {
      return null;
    }

    const currentSession = this.sessionList[index] as ExtendedSession;
    const nextMessages = (currentSession.messages || []).map((message) => {
      const cards = Array.isArray(message.cards) ? message.cards : [];
      let changed = false;

      const nextCards = cards.map((card) => {
        const data = (card as { data?: { output?: Array<{ type?: string; content?: Array<{ type?: string; data?: Record<string, unknown> }> }> } }).data;
        const output = Array.isArray(data?.output) ? data.output : [];
        if (output.length === 0) {
          return card;
        }

        const nextOutput = output.map((outputMessage) => {
          if (outputMessage?.type !== "mcp_approval_request") {
            return outputMessage;
          }

          const content = Array.isArray(outputMessage.content)
            ? outputMessage.content
            : [];
          let outputChanged = false;
          const nextContent = content.map((item) => {
            if (item?.type !== "data" || !item.data) {
              return item;
            }
            const itemApprovalId =
              String(item.data.approval_request_id || item.data.id || "");
            if (itemApprovalId !== approvalRequestId) {
              return item;
            }
            outputChanged = true;
            return {
              ...item,
              data: {
                ...item.data,
                status,
              },
            };
          });

          if (!outputChanged) {
            return outputMessage;
          }

          changed = true;
          return {
            ...outputMessage,
            content: nextContent,
          };
        });

        return changed
          ? {
              ...card,
              data: {
                ...data,
                output: nextOutput,
              },
            }
          : card;
      });

      return changed
        ? {
            ...message,
            cards: nextCards,
          }
        : message;
    });

    const updatedSession = {
      ...currentSession,
      messages: nextMessages,
    } as ExtendedSession;

    this.sessionList[index] = updatedSession;
    this.sessionCache.set(updatedSession.id, {
      session: updatedSession,
      timestamp: Date.now(),
    });
    this.persistSessionList();
    return updatedSession;
  }

  private updateWindowVariables(session: ExtendedSession): void {
    this.emitSessionChange(session);
  }

  private getLocalSession(sessionId: string): IAgentScopeRuntimeWebUISession {
    const localSession = this.sessionList.find((s) => s.id === sessionId);
    if (localSession) {
      this.updateWindowVariables(localSession as ExtendedSession);
      return localSession;
    }
    return this.createEmptySession(sessionId);
  }

  async getSessionList() {
    if (this.fetchPromise) {
      return this.fetchPromise;
    }

    const now = Date.now();
    if (
      this.sessionList.length > 0 &&
      now - this.lastFetchTime < this.cacheTimeout
    ) {
      const prioritizedSessions = this.prioritizeCurrentChat([...this.sessionList]);
      const currentChatId = this.getPreferredCurrentChatId();
      const currentChatSession = currentChatId
        ? prioritizedSessions.find((session) => session.id === currentChatId)
        : undefined;

      if (currentChatSession) {
        this.updateWindowVariables(currentChatSession as ExtendedSession);
      } else if (prioritizedSessions[0]) {
        this.updateWindowVariables(prioritizedSessions[0] as ExtendedSession);
      }
      return prioritizedSessions;
    }

    this.fetchPromise = this.fetchSessionListFromBackend();

    try {
      const result = await this.fetchPromise;
      if (!window.currentChatId && result[0]) {
        this.updateWindowVariables(result[0] as ExtendedSession);
      }
      return result;
    } finally {
      this.fetchPromise = null;
    }
  }

  private async fetchSessionListFromBackend(): Promise<
    IAgentScopeRuntimeWebUISession[]
  > {
    try {
      const chats = await api.listChats();
      const validChats = chats.filter(
        (chat) => chat.id && chat.id !== "undefined" && chat.id !== "null",
      );
      const validSessionIds = new Set(
        validChats
          .map((chat) => String(chat.session_id || "").trim())
          .filter(Boolean),
      );
      const localOnlySessions = this.sessionList.filter((session) =>
        this.isLocalOnlySessionId(session.id) &&
        this.resolveChatId(session.id) === session.id &&
        !validSessionIds.has(
          String(
            (session as ExtendedSession).sessionId || session.id || "",
          ).trim(),
        ),
      ) as ExtendedSession[];
      const previousSessions = new Map(
        this.sessionList.map((session) => [session.id, session as ExtendedSession]),
      );
      const previousSessionsBySessionId = new Map(
        this.sessionList
          .map((session) => {
            const typedSession = session as ExtendedSession;
            const sessionKey = String(
              typedSession.sessionId || typedSession.id || "",
            ).trim();
            return [sessionKey, typedSession] as const;
          })
          .filter(([sessionKey]) => Boolean(sessionKey)),
      );
      const mergedSessions = this.prioritizeCurrentChat(
        validChats
          .map((chat) => {
            const baseSession = chatSpecToSession(chat);
            const cachedSession =
              (this.sessionCache.get(baseSession.id)?.session as ExtendedSession | undefined) ||
              previousSessions.get(baseSession.id) ||
              previousSessionsBySessionId.get(baseSession.sessionId);

            return {
              ...baseSession,
              messages: cachedSession?.messages || [],
              meta: {
                ...(cachedSession?.meta || {}),
                ...(baseSession.meta || {}),
              },
            } as ExtendedSession;
          })
          .reverse()
          .concat(localOnlySessions),
      );

      this.sessionList =
        mergedSessions.length > 0 ? mergedSessions : [this.createDraftSession()];
      this.persistSessionList();
      return [...this.sessionList];
    } catch (error) {
      const persistedSessions = this.prioritizeCurrentChat(this.loadPersistedSessionList());
      this.sessionList =
        persistedSessions.length > 0
          ? persistedSessions
          : [this.createDraftSession()];
      this.persistSessionList();
      return [...this.sessionList];
    }
  }

  async getSession(sessionId: string) {
    try {
      const resolvedSessionId = this.resolveChatId(sessionId);

      if (
        !resolvedSessionId ||
        resolvedSessionId === "undefined" ||
        resolvedSessionId === "null"
      ) {
        return this.createEmptySession(`temp-${Date.now()}`);
      }

      const isLocalTimestampId = /^\d+$/.test(resolvedSessionId);

      if (isLocalTimestampId) {
        return this.getLocalSession(resolvedSessionId);
      }

      const cached = this.sessionCache.get(resolvedSessionId);
      const now = Date.now();

      if (cached && now - cached.timestamp < this.sessionCacheTimeout) {
        this.updateWindowVariables(cached.session as ExtendedSession);
        return cached.session;
      }

      const existingPromise = this.sessionFetchPromises.get(resolvedSessionId);
      if (existingPromise) {
        return existingPromise;
      }

      const fetchPromise = this.fetchSessionFromBackend(resolvedSessionId);
      this.sessionFetchPromises.set(resolvedSessionId, fetchPromise);

      try {
        const result = await fetchPromise;
        return result;
      } finally {
        this.sessionFetchPromises.delete(resolvedSessionId);
      }
    } catch (error) {
      const fallbackSession = this.sessionList.find(
        (session) =>
          session.id === sessionId || session.id === this.resolveChatId(sessionId),
      );
      if (fallbackSession) {
        return fallbackSession;
      }
      return this.createEmptySession(sessionId);
    }
  }

  private async fetchSessionFromBackend(
    sessionId: string,
  ): Promise<IAgentScopeRuntimeWebUISession> {
    const chatHistory = await api.getChat(sessionId);

    const chatSpec = this.sessionList.find((s) => s.id === sessionId) as
      | ExtendedSession
      | undefined;
    const cachedSession = this.sessionCache.get(sessionId)?.session as
      | ExtendedSession
      | undefined;
    const historyMessages = convertMessages(chatHistory.messages || []);
    const mergedMessages = mergeHistoryWithLocalMessages(
      historyMessages,
      (cachedSession?.messages ||
        chatSpec?.messages ||
        []) as IAgentScopeRuntimeWebUIMessage[],
    );

    const session = {
      id: sessionId,
      name: chatSpec?.name || sessionId,
      sessionId: chatSpec?.sessionId || sessionId,
      userId: chatSpec?.userId || "default",
      channel: chatSpec?.channel || "console",
      messages: mergedMessages,
      meta: chatSpec?.meta || {},
    } as ExtendedSession;

    this.updateWindowVariables(session);
    this.upsertSession(session, sessionId);

    return session;
  }

  async reloadSessionFromBackend(
    sessionId: string,
  ): Promise<IAgentScopeRuntimeWebUISession> {
    const resolvedSessionId = this.resolveChatId(sessionId);
    if (
      !resolvedSessionId ||
      resolvedSessionId === "undefined" ||
      resolvedSessionId === "null"
    ) {
      return this.createEmptySession(`temp-${Date.now()}`);
    }
    if (this.isLocalOnlySessionId(resolvedSessionId)) {
      return this.getLocalSession(resolvedSessionId);
    }
    return this.fetchSessionFromBackend(resolvedSessionId);
  }

  async updateSession(session: Partial<IAgentScopeRuntimeWebUISession>) {
    const targetSessionId = session.id ? this.resolveChatId(session.id) : session.id;
    const index = this.sessionList.findIndex((item) => item.id === targetSessionId);
    if (index > -1) {
      const currentSession = this.sessionList[index] as ExtendedSession;
      const mergedSession = {
        ...currentSession,
        ...session,
        id: currentSession.id,
        messages: session.messages ?? currentSession.messages,
      } as ExtendedSession;

      this.sessionList[index] = {
        ...mergedSession,
      };
      this.sessionCache.set(mergedSession.id, {
        session: mergedSession,
        timestamp: Date.now(),
      });
      this.persistSessionList();
    }

    return [...this.sessionList];
  }

  updateSessionMeta(
    sessionId: string,
    metaPatch: Record<string, unknown>,
  ): ExtendedSession | null {
    const resolvedSessionId = this.resolveChatId(sessionId);
    const index = this.sessionList.findIndex((item) => item.id === resolvedSessionId);
    if (index < 0) {
      return null;
    }

    const updatedSession = {
      ...(this.sessionList[index] as ExtendedSession),
      meta: {
        ...((this.sessionList[index] as ExtendedSession).meta || {}),
        ...metaPatch,
      },
    } as ExtendedSession;

    this.sessionList[index] = updatedSession;
    this.sessionCache.set(updatedSession.id, {
      session: updatedSession,
      timestamp: Date.now(),
    });
    this.persistSessionList();
    this.updateWindowVariables(updatedSession);
    return updatedSession;
  }

  async createSession(session: Partial<IAgentScopeRuntimeWebUISession>) {
    if (window.currentPlanExecuting) {
      message.warning(i18n.t("chatExecution.newChatDisabled"));
      return [...this.sessionList];
    }

    session.id = Date.now().toString();
    const pendingSessionMeta = window.pendingSessionMeta || {};

    const extendedSession = {
      ...session,
      sessionId: session.id,
      userId: "default",
      channel: "console",
      meta: {
        ...((session as ExtendedSession).meta || {}),
        ...pendingSessionMeta,
      },
    } as ExtendedSession;

    window.pendingSessionMeta = undefined;
    this.updateWindowVariables(extendedSession);

    this.sessionList.unshift(extendedSession as IAgentScopeRuntimeWebUISession);
    this.persistSessionList();
    return [...this.sessionList];
  }

  async reconcileSessionWithBackend(
    sessionId: string,
    localChatId?: string | null,
  ): Promise<ExtendedSession | null> {
    const normalizedSessionId = (sessionId || "").trim();
    if (!normalizedSessionId) {
      return null;
    }

    const chats = await api.listChats();
    const matched = chats.find((chat) => chat.session_id === normalizedSessionId);
    if (!matched) {
      return null;
    }

    const serverSession = chatSpecToSession(matched);
    const existingServer = this.sessionList.find(
      (item) => item.id === serverSession.id,
    ) as ExtendedSession | undefined;
    const existingLocal = localChatId
      ? (this.sessionList.find(
          (item) => item.id === localChatId,
        ) as ExtendedSession | undefined)
      : undefined;

    const mergedSession = {
      ...serverSession,
      messages: mergeHistoryWithLocalMessages(
        (existingServer?.messages ||
          []) as IAgentScopeRuntimeWebUIMessage[],
        (existingLocal?.messages ||
          []) as IAgentScopeRuntimeWebUIMessage[],
      ),
      meta: {
        ...(existingLocal?.meta || {}),
        ...(existingServer?.meta || {}),
        ...(serverSession.meta || {}),
      },
    } as ExtendedSession;

    if (localChatId && localChatId !== serverSession.id) {
      this.chatIdAliases.set(localChatId, serverSession.id);
    }
    if (normalizedSessionId !== serverSession.id) {
      this.chatIdAliases.set(normalizedSessionId, serverSession.id);
    }
    this.persistChatIdAliases();

    this.upsertSession(mergedSession, localChatId || existingServer?.id);
    
    this.updateWindowVariables(mergedSession);

    return mergedSession;
  }

  async removeSession(session: Partial<IAgentScopeRuntimeWebUISession>) {
    try {
      if (!session.id) {
        return [...this.sessionList];
      }

      const sessionId = this.resolveChatId(session.id);
      const rawSessionId = session.id;

      await api.deleteChat(sessionId);

      this.sessionList = this.sessionList.filter(
        (item) => item.id !== sessionId && item.id !== rawSessionId,
      );
      this.removeChatAliases(sessionId);
      if (rawSessionId && rawSessionId !== sessionId) {
        this.removeChatAliases(rawSessionId);
      }
      this.clearPersistedActiveSession(sessionId);
      if (rawSessionId && rawSessionId !== sessionId) {
        this.clearPersistedActiveSession(rawSessionId);
      }
      this.persistSessionList();
      return [...this.sessionList];
    } catch (error) {
      if (session.id) {
        this.sessionList = this.sessionList.filter(
          (item) => item.id !== session.id,
        );
        this.removeChatAliases(session.id);
        this.clearPersistedActiveSession(session.id);
        this.persistSessionList();
      }
      return [...this.sessionList];
    }
  }

  async clearAllSessions(): Promise<IAgentScopeRuntimeWebUISession[]> {
    const remoteSessionIds = Array.from(
      new Set(
        this.sessionList
          .map((session) => {
            const rawId = String(session?.id || "").trim();
            if (!rawId || this.isLocalOnlySessionId(rawId)) {
              return "";
            }
            return this.resolveChatId(rawId);
          })
          .filter(Boolean),
      ),
    );

    if (remoteSessionIds.length) {
      await api.batchDeleteChats(remoteSessionIds);
    }

    this.sessionList = [];
    this.sessionCache.clear();
    this.sessionFetchPromises.clear();
    this.chatIdAliases.clear();
    this.persistChatIdAliases();
    this.clearPersistedActiveSession();
    this.persistSessionList();
    window.currentChatId = undefined;
    window.currentSessionId = undefined;
    window.currentUserId = undefined;
    window.currentChannel = undefined;

    return [];
  }
}

export default new SessionApi();
