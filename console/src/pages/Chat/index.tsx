import {
  AgentScopeRuntimeWebUI,
  IAgentScopeRuntimeWebUIOptions,
  Stream,
} from "@agentscope-ai/chat";
import type { IAgentScopeRuntimeWebUIRef } from "@agentscope-ai/chat/lib/AgentScopeRuntimeWebUI/core/types/IRef";
import AgentScopeRuntimeResponseBuilder from "@agentscope-ai/chat/lib/AgentScopeRuntimeWebUI/core/AgentScopeRuntime/Response/Builder";
import {
  type IAgentScopeRuntimeMessage,
  type IAgentScopeRuntimeResponse,
  type IContent,
  AgentScopeRuntimeMessageType,
  AgentScopeRuntimeRunStatus,
} from "@agentscope-ai/chat/lib/AgentScopeRuntimeWebUI/core/AgentScopeRuntime/types";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactElement,
} from "react";
import { createPortal } from "react-dom";
import { Modal, Button, Result, message } from "antd";
import {
  DeleteOutlined,
  ExclamationCircleOutlined,
  SettingOutlined,
} from "@ant-design/icons";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router-dom";
import api from "../../api";
import sessionApi, {
  SESSION_MESSAGES_UPDATED_EVENT,
  type SessionMessagesUpdateDetail,
} from "./sessionApi";
import { useLocalStorageState } from "ahooks";
import defaultConfig, { DefaultConfig } from "./OptionsPanel/defaultConfig";
import Weather from "./Weather";
import ExecutionPlanCard from "./ExecutionPlanCard";
import RequestCard from "./RequestCard";
import ResponseCard from "./ResponseCard";
import { ChatRuntimeConfigContext } from "./runtimeConfig";
import QwenAsrSpeechButton, {
  type QwenAsrSpeechButtonRef,
} from "./components/QwenAsrSpeechButton";
import WakeWordService from "../../components/WakeWordService";
import SessionModeToggle from "../../components/SessionModeToggle";
import { dispatchJarvisOrbState } from "../../components/JarvisOrb";
import { getApiUrl, getApiToken } from "../../api/config";
import { providerApi } from "../../api/modules/provider";
import styles from "./index.module.less";

interface CustomWindow extends Window {
  currentChatId?: string;
  currentSessionId?: string;
  currentUserId?: string;
  currentChannel?: string;
  pendingSessionMeta?: Record<string, unknown>;
  currentPlanExecuting?: boolean;
}

declare const window: CustomWindow;

type OptionsConfig = DefaultConfig;
type SessionChangeDetail = {
  chatId: string;
  sessionId: string;
  userId: string;
  channel: string;
  meta?: Record<string, unknown>;
};
type FlightExecutionStateDetail = {
  executing: boolean;
};
type SenderConfigWithUI = Record<string, unknown> & {
  afterUI?: ReactElement | ReactElement[];
  morePrefixActions?: ReactElement | ReactElement[];
};
const RUNTIME_CTX_TAG = "[RUNTIME_CTX]";
const AUTO_SCROLL_WINDOW_MS = 4000;
const MESSAGE_SIGNATURE_VOLATILE_KEYS = new Set([
  "created_at",
  "completed_at",
]);
const TRANSIENT_MESSAGE_COMPARE_IGNORED_KEYS = new Set([
  "id",
  "history",
  "msgStatus",
  "created_at",
  "completed_at",
  "sequence_number",
]);

function isRuntimeBooleanEnabled(value: unknown) {
  if (value === true) {
    return true;
  }
  if (typeof value !== "string") {
    return false;
  }
  return ["true", "1", "yes"].includes(value.trim().toLowerCase());
}

function getMessageScrollContainer(root: HTMLDivElement | null): HTMLDivElement | null {
  if (!root) return null;
  return root.querySelector(
    '[class*="chat-anywhere-message-list"] > div',
  ) as HTMLDivElement | null;
}

function scrollMessageListToBottom(root: HTMLDivElement | null, behavior: ScrollBehavior = "auto") {
  const container = getMessageScrollContainer(root);
  if (!container) return false;
  container.scrollTo({
    top: container.scrollHeight,
    behavior,
  });
  return true;
}

function isMessageListNearBottom(
  root: HTMLDivElement | null,
  thresholdPx: number = 120,
) {
  const container = getMessageScrollContainer(root);
  if (!container) return true;
  const distanceToBottom =
    container.scrollHeight - container.scrollTop - container.clientHeight;
  return distanceToBottom <= thresholdPx;
}

type SessionMessageSignatureContent = {
  type?: string;
  text?: string;
  data?: Record<string, unknown>;
};

type SessionMessageSignatureItem = {
  id?: string;
  type?: string;
  role?: string;
  status?: string;
  content?: SessionMessageSignatureContent[];
};

type SessionMessageSignatureCard = {
  code?: string;
  data?: {
    id?: string;
    status?: string;
    input?: Array<{
      type?: string;
      role?: string;
      content?: SessionMessageSignatureContent[];
    }>;
    output?: SessionMessageSignatureItem[];
  };
};

type SessionMessageSignatureMessage = {
  id?: string;
  role?: string;
  cards?: SessionMessageSignatureCard[];
  history?: boolean;
  msgStatus?: string;
};
type RuntimeStreamPayload =
  | IAgentScopeRuntimeResponse
  | IAgentScopeRuntimeMessage
  | IContent;

function getMessageIds(messages: SessionMessageSignatureMessage[]) {
  return messages
    .map((message) => String(message?.id || ""))
    .filter(Boolean);
}

function stableStringifySignatureValue(
  value: unknown,
  ignoredKeys: Set<string> = MESSAGE_SIGNATURE_VOLATILE_KEYS,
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
      .map((item) => stableStringifySignatureValue(item, ignoredKeys))
      .join(",")}]`;
  }
  if (typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>)
      .filter(([key]) => !ignoredKeys.has(key))
      .sort(([left], [right]) => left.localeCompare(right))
      .map(
        ([key, nestedValue]) =>
          `${JSON.stringify(key)}:${stableStringifySignatureValue(
            nestedValue,
            ignoredKeys,
          )}`,
      );
    return `{${entries.join(",")}}`;
  }
  return JSON.stringify(String(value));
}

function buildTransientComparableSignature(message: unknown) {
  return stableStringifySignatureValue(
    message,
    TRANSIENT_MESSAGE_COMPARE_IGNORED_KEYS,
  );
}

function buildSessionMessageSignature(
  messages: SessionMessageSignatureMessage[] | undefined,
) {
  if (!Array.isArray(messages) || messages.length === 0) {
    return "";
  }

  return stableStringifySignatureValue(messages);
}

async function mirrorResponseToSessionCache({
  response,
  chatId,
  sessionId,
  responseMessageId,
  responseParser,
}: {
  response: Response;
  chatId: string | null;
  sessionId: string;
  responseMessageId: string | null;
  responseParser: (payload: string) => RuntimeStreamPayload;
}) {
  const responseBuilder = new AgentScopeRuntimeResponseBuilder({
    id: "",
    status: AgentScopeRuntimeRunStatus.Created,
    created_at: 0,
  });

  if (!response.ok) {
    try {
      const errorPayload = await response.json();
      const mirroredErrorResponse = responseBuilder.handle({
        object: "message",
        type: AgentScopeRuntimeMessageType.ERROR,
        content: [],
        id: "error",
        role: "assistant",
        status: AgentScopeRuntimeRunStatus.Failed,
        code: String(response.status),
        message: JSON.stringify(errorPayload),
      });
      sessionApi.upsertMirroredResponse(
        chatId,
        sessionId,
        responseMessageId,
        mirroredErrorResponse,
      );
    } catch (error) {
      console.warn("Failed to mirror error response into session cache:", error);
    }
    return;
  }

  if (!response.body) {
    return;
  }

  try {
    for await (const chunk of Stream({
      readableStream: response.body,
    })) {
      const chunkData = responseParser(chunk.data);
      const mirroredResponse = responseBuilder.handle(chunkData);
      if (
        mirroredResponse.status !== AgentScopeRuntimeRunStatus.Failed &&
        !mirroredResponse.output?.[0]?.content?.length
      ) {
        continue;
      }
      sessionApi.upsertMirroredResponse(
        chatId,
        sessionId,
        responseMessageId,
        mirroredResponse,
      );
    }
  } catch (error) {
    console.warn("Failed to mirror streaming response into session cache:", error);
  }
}

function injectRuntimeHeader(input: any[], header: string): any[] {
  const latest = input.slice(-1);
  if (!header || latest.length === 0) {
    return latest;
  }

  return latest.map((msg: any) => {
    const cloned = { ...msg };
    const content = Array.isArray(cloned.content) ? [...cloned.content] : [];
    let injected = false;

    for (let i = 0; i < content.length; i += 1) {
      const part = content[i];
      if (part?.type === "text" && typeof part.text === "string") {
        content[i] = { ...part, text: `${header}\n${part.text}` };
        injected = true;
        break;
      }
    }

    if (!injected) {
      content.unshift({ type: "text", text: header, status: "created" });
    }

    cloned.content = content;
    return cloned;
  });
}

export default function ChatPage() {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const runtimeRef = useRef<IAgentScopeRuntimeWebUIRef | null>(null);
  const chatBodyRef = useRef<HTMLDivElement | null>(null);
  const autoScrollUntilRef = useRef(0);
  const autoScrollTimeoutsRef = useRef<number[]>([]);
  const lastChatHistorySignatureRef = useRef("");
  const [showModelPrompt, setShowModelPrompt] = useState(false);
  const [currentChatId, setCurrentChatId] = useState<string | null>(null);
  const [chatKey, setChatKey] = useState(0);
  const [toggleHost, setToggleHost] = useState<HTMLElement | null>(null);
  type SessionMode = "normal" | "flight" | "coding";
  const [sessionMode, setSessionMode] = useState<SessionMode>("normal");
  const sessionModeRef = useRef<SessionMode>("normal");
  const sessionPlanConfirmEnabled = sessionMode === "flight";
  const [planConfirmLoading, setPlanConfirmLoading] = useState(true);
  const [isPlanExecuting, setIsPlanExecuting] = useState(false);
  const isPlanExecutingRef = useRef(false);
  const [planApprovalDemoMode, setPlanApprovalDemoMode] = useState(false);
  const [chatClearing, setChatClearing] = useState(false);
  const [chatHistoryClearing, setChatHistoryClearing] = useState(false);
  const qwenAsrSpeechRef = useRef<QwenAsrSpeechButtonRef>(null);
  const [asrEnabled, setAsrEnabled] = useState(false);
  const [wakeWordEnabled, setWakeWordEnabled] = useState(false);

  const [optionsConfig] = useLocalStorageState<OptionsConfig>(
    "agent-scope-runtime-webui-options",
    {
      defaultValue: defaultConfig,
      listenStorageChange: true,
    },
  );

  useEffect(() => {
    let mounted = true;

    const handleSessionChange = (event: Event) => {
      if (!mounted) return;
      const detail = (event as CustomEvent<SessionChangeDetail>).detail;
      setCurrentChatId(detail?.chatId || null);
      const nextMode =
        detail?.meta?.coding_mode_enabled === true
          ? "coding"
          : detail?.meta?.plan_confirm_enabled === true
            ? "flight"
            : "normal";
      sessionModeRef.current = nextMode;
      setSessionMode(nextMode);
      setPlanConfirmLoading(false);
    };

    const fetchRuntimeConfig = async () => {
      try {
        const response = await fetch("/api/console/runtime-context");
        if (response.ok) {
          const data = await response.json();
          setPlanApprovalDemoMode(
            isRuntimeBooleanEnabled(data.plan_approval_demo_mode),
          );
          return;
        }
        setPlanApprovalDemoMode(false);
      } catch (error) {
        console.error("Failed to fetch runtime config:", error);
        setPlanApprovalDemoMode(false);
      }
    };

    fetchRuntimeConfig();

    window.addEventListener("copaw:chat-session-change", handleSessionChange);
    setCurrentChatId(window.currentChatId || null);
    setPlanConfirmLoading(false);
    return () => {
      mounted = false;
      window.removeEventListener(
        "copaw:chat-session-change",
        handleSessionChange,
      );
    };
  }, []);

  // Check if ASR transcription is configured
  useEffect(() => {
    fetch("/api/console/transcription-config")
      .then((res) => res.json())
      .then((config) => {
        setAsrEnabled(config.enabled === true && !!config.dashscope_api_key);
        setWakeWordEnabled(config.enable_wake_word === true);
      })
      .catch(() => {
        setAsrEnabled(false);
        setWakeWordEnabled(false);
      });
  }, []);

  const triggerAutoScrollToBottom = useCallback((smooth: boolean = false) => {
    autoScrollUntilRef.current = Date.now() + AUTO_SCROLL_WINDOW_MS;
    const behavior: ScrollBehavior = smooth ? "smooth" : "auto";

    autoScrollTimeoutsRef.current.forEach((timeoutId) => {
      window.clearTimeout(timeoutId);
    });
    autoScrollTimeoutsRef.current = [];

    scrollMessageListToBottom(chatBodyRef.current, behavior);
    requestAnimationFrame(() => {
      scrollMessageListToBottom(chatBodyRef.current, behavior);
    });

    [120, 360, 720].forEach((delay) => {
      const timeoutId = window.setTimeout(() => {
        scrollMessageListToBottom(chatBodyRef.current, behavior);
      }, delay);
      autoScrollTimeoutsRef.current.push(timeoutId);
    });
  }, []);

  useEffect(() => {
    const root = chatBodyRef.current;
    if (!root) return;

    const syncToggleHost = () => {
      const host = root.querySelector(
        ".copaw-sender-content",
      ) as HTMLElement | null;
      setToggleHost((prev) => (prev === host ? prev : host));
    };

    syncToggleHost();

    const observer = new MutationObserver(syncToggleHost);
    observer.observe(root, {
      childList: true,
      subtree: true,
    });

    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const root = chatBodyRef.current;
    if (!root) return;

    const observer = new MutationObserver(() => {
      if (Date.now() <= autoScrollUntilRef.current) {
        scrollMessageListToBottom(chatBodyRef.current);
      }
    });

    observer.observe(root, {
      childList: true,
      subtree: true,
      characterData: true,
    });

    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    return () => {
      autoScrollTimeoutsRef.current.forEach((timeoutId) => {
        window.clearTimeout(timeoutId);
      });
    };
  }, []);

  useEffect(() => {
    lastChatHistorySignatureRef.current = "";
  }, [currentChatId]);

  const getLatestRuntimePendingResponseMessageId = useCallback(() => {
    const runtimeMessages =
      (runtimeRef.current?.messages?.getMessages() || []) as SessionMessageSignatureMessage[];

    for (let i = runtimeMessages.length - 1; i >= 0; i -= 1) {
      const message = runtimeMessages[i];
      const cards = Array.isArray(message?.cards) ? message.cards : [];
      const isAssistantResponse =
        message?.role === "assistant" ||
        cards.some((card) => card?.code === "AgentScopeRuntimeResponseCard");
      const messageId = String(message?.id || "").trim();

      if (
        isAssistantResponse &&
        message?.history !== true &&
        message?.msgStatus === "generating" &&
        messageId
      ) {
        return messageId;
      }
    }

    return null;
  }, []);

  const syncRuntimeMessagesInPlace = useCallback(
    (messages: SessionMessageSignatureMessage[]) => {
      const runtimeMessages = runtimeRef.current?.messages;
      if (!runtimeMessages) {
        return {
          previousCount: 0,
          nextCount: 0,
        };
      }

      const nextMessages = Array.isArray(messages) ? messages : [];
      const currentMessages =
        runtimeMessages.getMessages() as SessionMessageSignatureMessage[];
      const nextHistoryMessages = nextMessages.map((message) => ({
        ...(message as Record<string, unknown>),
        history: true,
      })) as SessionMessageSignatureMessage[];
      const nextHistoryFingerprints = new Map<string, number>();
      nextHistoryMessages.forEach((message) => {
        const fingerprint = buildTransientComparableSignature(message);
        nextHistoryFingerprints.set(
          fingerprint,
          (nextHistoryFingerprints.get(fingerprint) || 0) + 1,
        );
      });

      const unmatchedTransientMessages = currentMessages.filter((message) => {
        if (message?.history === true) {
          return false;
        }
        const fingerprint = buildTransientComparableSignature(message);
        const matchCount = nextHistoryFingerprints.get(fingerprint) || 0;
        if (matchCount > 0) {
          nextHistoryFingerprints.set(fingerprint, matchCount - 1);
          return false;
        }
        return true;
      });

      const mergedMessages = [
        ...nextHistoryMessages,
        ...unmatchedTransientMessages,
      ];
      const currentIds = getMessageIds(currentMessages);
      const nextIds = getMessageIds(mergedMessages);
      const shouldReplaceAll =
        currentIds.length !== nextIds.length ||
        currentIds.some((id, index) => id !== nextIds[index]);

      if (shouldReplaceAll) {
        runtimeMessages.removeAllMessages();
      } else {
        const nextIdSet = new Set(nextIds);
        runtimeMessages.getMessages().forEach((message) => {
          const messageId = String(message?.id || "");
          if (messageId && !nextIdSet.has(messageId)) {
            runtimeMessages.removeMessage({ id: messageId });
          }
        });
      }

      mergedMessages.forEach((message) => {
        const messageId = String(message?.id || "");
        if (!messageId) return;
        runtimeMessages.updateMessage({
          ...(message as Record<string, unknown>),
          id: messageId,
        });
      });

      return {
        previousCount: currentIds.length,
        nextCount: nextIds.length,
        historyCount: nextHistoryMessages.length,
      };
    },
    [],
  );

  useEffect(() => {
    const handleSessionMessagesUpdated = (event: Event) => {
      const detail = (event as CustomEvent<SessionMessagesUpdateDetail>).detail;
      const activeChatId = currentChatId || window.currentChatId || null;
      const activeSessionId = window.currentSessionId || null;
      if (!detail) {
        return;
      }
      if (
        activeChatId !== detail.chatId &&
        (!activeSessionId || activeSessionId !== detail.sessionId)
      ) {
        return;
      }

      const nextMessages = (detail.messages || []) as SessionMessageSignatureMessage[];
      const signature = buildSessionMessageSignature(nextMessages);
      if (signature && signature === lastChatHistorySignatureRef.current) {
        return;
      }

      const shouldKeepPinnedToBottom =
        isMessageListNearBottom(chatBodyRef.current) ||
        (runtimeRef.current?.messages?.getMessages()?.length || 0) === 0;
      if (signature) {
        lastChatHistorySignatureRef.current = signature;
      }
      syncRuntimeMessagesInPlace(nextMessages);
      if (shouldKeepPinnedToBottom) {
        triggerAutoScrollToBottom(true);
      }
    };

    window.addEventListener(
      SESSION_MESSAGES_UPDATED_EVENT,
      handleSessionMessagesUpdated,
    );
    return () => {
      window.removeEventListener(
        SESSION_MESSAGES_UPDATED_EVENT,
        handleSessionMessagesUpdated,
      );
    };
  }, [
    currentChatId,
    syncRuntimeMessagesInPlace,
    triggerAutoScrollToBottom,
  ]);

  const refreshExecutionStateFromBackend = useCallback(
    async (chatId?: string | null) => {
      const activeChatId = chatId || currentChatId || window.currentChatId || null;
      if (!activeChatId || activeChatId.startsWith("temp-")) {
        setIsPlanExecuting(false);
        return false;
      }

      try {
        const session = await api.getChatFlightSession(activeChatId);
        const executing = session?.status === "executing";
        setIsPlanExecuting(executing);
        return executing;
      } catch {
        setIsPlanExecuting(false);
        return false;
      }
    },
    [currentChatId],
  );

  useEffect(() => {
    isPlanExecutingRef.current = isPlanExecuting;
    window.currentPlanExecuting = isPlanExecuting;
  }, [isPlanExecuting]);

  useEffect(() => {
    let mounted = true;
    let timer: ReturnType<typeof setInterval> | null = null;

    const syncExecutionState = async () => {
      const executing = await refreshExecutionStateFromBackend(
        currentChatId || window.currentChatId || null,
      );
      if (!mounted) return;
      if (executing !== isPlanExecutingRef.current) {
        isPlanExecutingRef.current = executing;
      }
    };

    void syncExecutionState();
    timer = setInterval(() => {
      void syncExecutionState();
    }, 500);

    return () => {
      mounted = false;
      if (timer) clearInterval(timer);
    };
  }, [currentChatId, refreshExecutionStateFromBackend]);

  useEffect(() => {
    const handleExecutionState = (event: Event) => {
      const detail = (event as CustomEvent<FlightExecutionStateDetail>).detail;
      if (!detail || typeof detail.executing !== "boolean") return;
      setIsPlanExecuting(detail.executing);
    };
    window.addEventListener("copaw:flight-execution-updated", handleExecutionState);
    return () => {
      window.removeEventListener("copaw:flight-execution-updated", handleExecutionState);
    };
  }, []);

  useEffect(() => {
    let mounted = true;
    let timer: ReturnType<typeof setInterval> | null = null;

    const syncChatHistory = async () => {
      const chatId = currentChatId || window.currentChatId || null;
      if (!chatId || chatId.startsWith("temp-")) {
        return;
      }

      try {
        const session = await sessionApi.reloadSessionFromBackend(chatId);
        if (!mounted) return;

        const nextMessages = (session?.messages || []) as SessionMessageSignatureMessage[];
        const signature = buildSessionMessageSignature(
          nextMessages,
        );
        if (signature && signature !== lastChatHistorySignatureRef.current) {
          const shouldKeepPinnedToBottom =
            isMessageListNearBottom(chatBodyRef.current) ||
            (runtimeRef.current?.messages?.getMessages()?.length || 0) === 0;
          lastChatHistorySignatureRef.current = signature;
          syncRuntimeMessagesInPlace(nextMessages);
          if (shouldKeepPinnedToBottom) {
            triggerAutoScrollToBottom(true);
          }
        }
      } catch (error) {
        console.warn("Failed to refresh chat history during flight execution:", error);
      }
    };

    if (!currentChatId || currentChatId.startsWith("temp-")) {
      return () => {
        mounted = false;
      };
    }

    void syncChatHistory();
    if (isPlanExecuting) {
      timer = setInterval(() => {
        void syncChatHistory();
      }, 1200);
    }

    return () => {
      mounted = false;
      if (timer) clearInterval(timer);
    };
  }, [
    currentChatId,
    isPlanExecuting,
    triggerAutoScrollToBottom,
  ]);

  const handleConfigureModel = () => {
    setShowModelPrompt(false);
    navigate("/models");
  };

  const handleSkipConfiguration = () => {
    setShowModelPrompt(false);
  };

  const handleModeChange = async (mode: SessionMode) => {
    setPlanConfirmLoading(true);
    try {
      sessionModeRef.current = mode;
      setSessionMode(mode);
      const meta = {
        plan_confirm_enabled: mode === "flight",
        coding_mode_enabled: mode === "coding",
      };
      const chatId = currentChatId || window.currentChatId || null;
      if (chatId) {
        sessionApi.updateSessionMeta(chatId, meta);
        if (!/^\d+$/.test(chatId) && !chatId.startsWith("temp-")) {
          await api.patchChatMeta(chatId, meta);
        }
      } else {
        window.pendingSessionMeta = { ...(window.pendingSessionMeta || {}), ...meta };
      }
      message.success(t("chatQuickToggle.saveSuccess", { mode: t(`chatQuickToggle.mode${mode.charAt(0).toUpperCase() + mode.slice(1)}`) }));
    } catch (error) {
      console.error("Failed to update session mode:", error);
      message.error(t("chatQuickToggle.saveFailed"));
    } finally {
      setPlanConfirmLoading(false);
    }
  };

  const handleClearCurrentChat = useCallback(async () => {
    if (isPlanExecutingRef.current || window.currentPlanExecuting) {
      const stillExecuting = await refreshExecutionStateFromBackend();
      if (stillExecuting) {
        message.warning(t("chatExecution.newChatDisabled"));
        return;
      }
    }

    const activeChatId = currentChatId || window.currentChatId || null;
    if (!activeChatId) {
      return;
    }

    setChatClearing(true);
    try {
      const remainingSessions = await sessionApi.removeSession({ id: activeChatId });
      const nextSession = remainingSessions[0];

      if (nextSession?.id) {
        await sessionApi.getSession(nextSession.id);
      } else {
        const createdSessions = await sessionApi.createSession({
          name: "New Chat",
        });
        const createdSession = createdSessions[0];
        if (createdSession?.id) {
          await sessionApi.getSession(createdSession.id);
        }
      }
      setChatKey((k) => k + 1);
    } catch (error) {
      console.error("Failed to clear current chat:", error);
      message.error(t("common.operationFailed", { defaultValue: "操作失败" }));
    } finally {
      setChatClearing(false);
    }
  }, [currentChatId, refreshExecutionStateFromBackend, t]);

  const handleClearAllChatHistory = useCallback(async () => {
    if (isPlanExecutingRef.current || window.currentPlanExecuting) {
      const stillExecuting = await refreshExecutionStateFromBackend();
      if (stillExecuting) {
        message.warning(t("chatExecution.newChatDisabled"));
        return;
      }
    }

    setChatHistoryClearing(true);
    try {
      await sessionApi.clearAllSessions();
      const createdSessions = await sessionApi.createSession({
        name: "New Chat",
      });
      const createdSession = createdSessions[0];
      if (createdSession?.id) {
        await sessionApi.getSession(createdSession.id);
      }
      setChatKey((k) => k + 1);
    } catch (error) {
      console.error("Failed to clear all chat history:", error);
      message.error(t("common.operationFailed", { defaultValue: "操作失败" }));
    } finally {
      setChatHistoryClearing(false);
    }
  }, [refreshExecutionStateFromBackend, t]);

  const handleAsrTranscription = useCallback((text: string) => {
    const senderContainer = document.querySelector('[class*="sender"]');
    const textarea = senderContainer?.querySelector(
      "textarea",
    ) as HTMLTextAreaElement | null;
    if (textarea) {
      const currentValue = textarea.value || "";
      const newValue = currentValue ? `${currentValue} ${text}` : text;
      const nativeInputValueSetter = Object.getOwnPropertyDescriptor(
        HTMLTextAreaElement.prototype,
        "value",
      )?.set;
      if (nativeInputValueSetter) {
        nativeInputValueSetter.call(textarea, newValue);
        const event = new Event("input", { bubbles: true });
        textarea.dispatchEvent(event);
      }
      textarea.focus();
    }
  }, []);

  const handleAsrPartialTranscription = useCallback((text: string) => {
    const senderContainer = document.querySelector('[class*="sender"]');
    const textarea = senderContainer?.querySelector(
      "textarea",
    ) as HTMLTextAreaElement | null;
    if (textarea) {
      const nativeInputValueSetter = Object.getOwnPropertyDescriptor(
        HTMLTextAreaElement.prototype,
        "value",
      )?.set;
      if (nativeInputValueSetter) {
        // 直接设置为传入的完整文本（包含初始值+累积识别结果+当前流式结果）
        nativeInputValueSetter.call(textarea, text);
        const event = new Event("input", { bubbles: true });
        textarea.dispatchEvent(event);
      }
    }
  }, []);

  const options = useMemo(() => {
    const runtimeLocale = i18n.language?.toLowerCase().startsWith("zh")
      ? "cn"
      : "en";
    const senderConfig = (optionsConfig.sender || {}) as SenderConfigWithUI;
    const originalBeforeSubmit =
      typeof senderConfig.beforeSubmit === "function"
        ? senderConfig.beforeSubmit
        : () => Promise.resolve(true);

    const handleModelError = () => {
      setShowModelPrompt(true);
      return new Response(
        JSON.stringify({
          error: "Model not configured",
          message: "Please configure a model first",
        }),
        {
          status: 400,
          headers: { "Content-Type": "application/json" },
        },
      );
    };

    const customFetch = async (data: {
      input: any[];
      biz_params?: any;
      signal?: AbortSignal;
    }): Promise<Response> => {
      try {
        const activeModels = await providerApi.getActiveModels();

        if (
          !activeModels?.active_llm?.provider_id ||
          !activeModels?.active_llm?.model
        ) {
          return handleModelError();
        }
      } catch (error) {
        console.error("Failed to check model configuration:", error);
        return handleModelError();
      }

      const { input, biz_params } = data;

      const lastMessage = input[input.length - 1];
      const session = lastMessage?.session || {};

      const session_id = window.currentSessionId || session?.session_id || "";
      const user_id = window.currentUserId || session?.user_id || "default";
      const channel = window.currentChannel || session?.channel || "console";
      const navigation_mode = window.localStorage.getItem("navigationMode") || "indoor";
      const modeForRequest = sessionModeRef.current;
      const planConfirmForRequest = modeForRequest === "flight";
      console.log("[DEBUG] Reading navigationMode from localStorage:", navigation_mode);
      const activeChatId =
        currentChatId || window.currentChatId || session_id || null;
      const responseMessageId =
        getLatestRuntimePendingResponseMessageId() ||
        sessionApi.getLatestResponseMessageId(activeChatId, session_id);
      const apiConfig = (optionsConfig?.api || {}) as typeof optionsConfig.api & {
        responseParser?: (payload: string) => RuntimeStreamPayload;
      };
      const responseParser =
        typeof apiConfig.responseParser === "function"
          ? apiConfig.responseParser
          : JSON.parse;

      const requestBody = {
        input: input.slice(-1),
        session_id,
        user_id,
        channel,
        stream: true,
        plan_confirm_enabled: planConfirmForRequest,
        coding_mode_enabled: modeForRequest === "coding",
        enable_safe_reasoning: planConfirmForRequest,
        language: i18n.language,
        navigation_mode,
        ...biz_params,
      };

      const headers: HeadersInit = {
        "Content-Type": "application/json",
      };

      const token = getApiToken();
      if (token) {
        (headers as Record<string, string>).Authorization = `Bearer ${token}`;
      }

      let runtimeHeader = "";
      try {
        const runtimeContextUrl = activeChatId
          ? getApiUrl(
              `/console/runtime-context?chat_id=${encodeURIComponent(activeChatId)}&language=${encodeURIComponent(i18n.language)}`,
            )
          : getApiUrl(`/console/runtime-context?language=${encodeURIComponent(i18n.language)}`);
        const runtimeContextRes = await fetch(runtimeContextUrl, {
          method: "GET",
          headers,
        });
        if (runtimeContextRes.ok) {
          const runtimeContext = await runtimeContextRes.json();
          setPlanApprovalDemoMode(
            isRuntimeBooleanEnabled(runtimeContext?.plan_approval_demo_mode),
          );
          const header = runtimeContext?.header;
          if (typeof header === "string" && header.startsWith(RUNTIME_CTX_TAG)) {
            runtimeHeader = header;
          }
        }
      } catch (error) {
        console.warn("Failed to fetch runtime context header:", error);
      }

      requestBody.input = injectRuntimeHeader(input, planConfirmForRequest ? runtimeHeader : "");

      const url = optionsConfig?.api?.baseURL || getApiUrl("/agent/process");
      dispatchJarvisOrbState("thinking");
      // Keep the planning request alive across in-app route changes so
      // pending plan state can still be persisted on the backend.
      const response = await fetch(url, {
        method: "POST",
        headers,
        body: JSON.stringify(requestBody),
      });
      if (!response.ok) {
        dispatchJarvisOrbState("idle");
      }

      if (session_id) {
        void mirrorResponseToSessionCache({
          response: response.clone(),
          chatId: activeChatId,
          sessionId: session_id,
          responseMessageId,
          responseParser,
        });
      }

      if (response.ok && session_id) {
        void sessionApi
          .reconcileSessionWithBackend(
            session_id,
            currentChatId || window.currentChatId || session_id,
          )
          .catch((error) => {
            console.warn("Failed to reconcile chat session after request:", error);
          });
      }

      return response;
    };

    const isEnglish = runtimeLocale === "en";
    const localizedWelcome = {
      ...optionsConfig.welcome,
      prompts: (optionsConfig.welcome?.prompts || []).map((prompt: any) => ({
        value: isEnglish && prompt.valueEn ? prompt.valueEn : prompt.value,
      })),
    };

    return {
      ...optionsConfig,
      welcome: localizedWelcome,
      session: {
        multiple: true,
        api: sessionApi,
      },
      sender: {
        ...senderConfig,
        beforeSubmit: async () => {
          if (isPlanExecutingRef.current || window.currentPlanExecuting) {
            const stillExecuting = await refreshExecutionStateFromBackend();
            if (stillExecuting) {
              message.warning(t("chatExecution.disabledWhileExecuting"));
              return false;
            }
          }
          const allowed = await originalBeforeSubmit();
          if (allowed) {
            triggerAutoScrollToBottom();
          }
          return allowed;
        },
        allowSpeech: !asrEnabled,
        prefix: asrEnabled ? (
          <QwenAsrSpeechButton
            ref={qwenAsrSpeechRef}
            onPartialTranscription={handleAsrPartialTranscription}
          />
        ) : undefined,
      },
      cards: {
        ...((optionsConfig as Record<string, unknown>)?.cards as Record<
          string,
          unknown
        >),
        AgentScopeRuntimeRequestCard: RequestCard,
        AgentScopeRuntimeResponseCard: ResponseCard,
      },
      theme: {
        ...optionsConfig.theme,
        locale: runtimeLocale,
      },
      api: {
        ...optionsConfig.api,
        fetch: customFetch,
        cancel(data: { session_id: string }) {
          console.log(data);
        },
      },
      customToolRenderConfig: {
        execution_plan: ExecutionPlanCard,
        "weather search mock": Weather,
      },
    } as unknown as IAgentScopeRuntimeWebUIOptions;
  }, [
    currentChatId,
    isPlanExecuting,
    i18n.language,
    optionsConfig,
    planConfirmLoading,
    sessionPlanConfirmEnabled,
    sessionMode,
    getLatestRuntimePendingResponseMessageId,
    refreshExecutionStateFromBackend,
    triggerAutoScrollToBottom,
    asrEnabled,
    handleAsrTranscription,
  ]);

  return (
    <div className={styles.page}>
      <div
        ref={chatBodyRef}
        className={styles.chatBody}
      >
        <ChatRuntimeConfigContext.Provider value={{ planApprovalDemoMode }}>
          <AgentScopeRuntimeWebUI key={chatKey} ref={runtimeRef} options={options} />
        </ChatRuntimeConfigContext.Provider>
      </div>
      {toggleHost
        ? createPortal(
            <>
              <div className={styles.inputQuickToggleEmbedded}>
                <SessionModeToggle
                  value={sessionMode}
                  disabled={planConfirmLoading}
                  onChange={(mode) => void handleModeChange(mode)}
                />
              </div>
              <div className={styles.chatClearEmbedded}>
                <Button
                  danger
                  size="small"
                  type="text"
                  icon={<DeleteOutlined />}
                  className={styles.chatClearButton}
                  loading={chatClearing}
                  onClick={() => {
                    void handleClearCurrentChat();
                  }}
                >
                  {t("chat.clearCurrent")}
                </Button>
                <Button
                  danger
                  size="small"
                  type="text"
                  icon={<DeleteOutlined />}
                  className={styles.chatClearButton}
                  loading={chatHistoryClearing}
                  onClick={() => {
                    void handleClearAllChatHistory();
                  }}
                >
                  {t("chat.clearAllHistory")}
                </Button>
              </div>
            </>,
            toggleHost,
          )
        : null}

      <Modal open={showModelPrompt} closable={false} footer={null} width={480}>
        <Result
          icon={<ExclamationCircleOutlined style={{ color: "#faad14" }} />}
          title={t("modelConfig.promptTitle")}
          subTitle={t("modelConfig.promptMessage")}
          extra={[
            <Button key="skip" onClick={handleSkipConfiguration}>
              {t("modelConfig.skipButton")}
            </Button>,
            <Button
              key="configure"
              type="primary"
              icon={<SettingOutlined />}
              onClick={handleConfigureModel}
            >
              {t("modelConfig.configureButton")}
            </Button>,
          ]}
        />
      </Modal>

      {/* Wake word service */}
      {asrEnabled && wakeWordEnabled && (
        <WakeWordService
          enabled={wakeWordEnabled}
          onWakeWordDetected={() => {
            // 检测到唤醒词后,自动触发语音识别
            if (qwenAsrSpeechRef.current && !qwenAsrSpeechRef.current.isRecording()) {
              qwenAsrSpeechRef.current.toggleRecording();
            }
          }}
        />
      )}

    </div>
  );
}
