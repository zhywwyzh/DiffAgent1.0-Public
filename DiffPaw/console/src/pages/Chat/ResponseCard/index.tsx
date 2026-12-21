import {
  Accordion,
  Bubble,
  Markdown,
} from "@agentscope-ai/chat";
import { useEffect, useMemo } from "react";
import { useTranslation } from "react-i18next";
import Actions from "@agentscope-ai/chat/lib/AgentScopeRuntimeWebUI/core/AgentScopeRuntime/Response/Actions";
import AgentScopeRuntimeResponseBuilder from "@agentscope-ai/chat/lib/AgentScopeRuntimeWebUI/core/AgentScopeRuntime/Response/Builder";
import Error from "@agentscope-ai/chat/lib/AgentScopeRuntimeWebUI/core/AgentScopeRuntime/Response/Error";
import Message from "@agentscope-ai/chat/lib/AgentScopeRuntimeWebUI/core/AgentScopeRuntime/Response/Message";
import Tool from "@agentscope-ai/chat/lib/AgentScopeRuntimeWebUI/core/AgentScopeRuntime/Response/Tool";
import {
  AgentScopeRuntimeMessageType,
  AgentScopeRuntimeRunStatus,
  type IAgentScopeRuntimeMessage,
  type IAgentScopeRuntimeResponse,
  type ITextContent,
} from "@agentscope-ai/chat/lib/AgentScopeRuntimeWebUI/core/AgentScopeRuntime/types";
import PlanApprovalCard from "../PlanApprovalCard";
import { dispatchJarvisOrbState } from "../../../components/JarvisOrb";
import styles from "./index.module.less";

function isToolMessage(message: IAgentScopeRuntimeMessage) {
  return [
    AgentScopeRuntimeMessageType.FUNCTION_CALL,
    AgentScopeRuntimeMessageType.FUNCTION_CALL_OUTPUT,
    AgentScopeRuntimeMessageType.PLUGIN_CALL,
    AgentScopeRuntimeMessageType.PLUGIN_CALL_OUTPUT,
    AgentScopeRuntimeMessageType.COMPONENT_CALL,
    AgentScopeRuntimeMessageType.COMPONENT_CALL_OUTPUT,
    AgentScopeRuntimeMessageType.MCP_CALL,
    AgentScopeRuntimeMessageType.MCP_CALL_OUTPUT,
  ].includes(message.type);
}

function isOperationMessage(message: IAgentScopeRuntimeMessage) {
  return (
    message.type === AgentScopeRuntimeMessageType.REASONING ||
    isToolMessage(message)
  );
}

function isGeneratingMessage(message: IAgentScopeRuntimeMessage) {
  return [
    AgentScopeRuntimeRunStatus.Created,
    AgentScopeRuntimeRunStatus.InProgress,
  ].includes(message.status);
}

function ReasoningBlock({ data }: { data: IAgentScopeRuntimeMessage }) {
  const { t } = useTranslation();

  const content = data.content?.[0] as ITextContent | undefined;
  const textContent = (content as any)?.text || (content as any)?.thinking;
  if (!textContent) {
    return null;
  }

  return (
    <div className={styles.reasoningBlock}>
      <div className={styles.reasoningHeader}>
        {t("chatResponse.thinkingTitle")}
      </div>
      <div className={styles.reasoningContent}>
        <Markdown
          content={textContent}
          cursor={data.status === AgentScopeRuntimeRunStatus.InProgress}
        />
      </div>
    </div>
  );
}

function renderMessage(message: IAgentScopeRuntimeMessage) {
  switch (message.type) {
    case AgentScopeRuntimeMessageType.MESSAGE:
      return <Message key={message.id} data={message} />;
    case AgentScopeRuntimeMessageType.MCP_APPROVAL_REQUEST:
      return <PlanApprovalCard key={message.id} data={message} />;
    case AgentScopeRuntimeMessageType.ERROR:
      return <Error key={message.id} data={message} />;
    case AgentScopeRuntimeMessageType.HEARTBEAT:
      return null;
    default:
      console.warn(`[WIP] Unknown visible message type: ${message.type}`);
      return null;
  }
}

function renderOperationMessage(message: IAgentScopeRuntimeMessage) {
  if (message.type === AgentScopeRuntimeMessageType.REASONING) {
    return <ReasoningBlock key={message.id} data={message} />;
  }
  if (isToolMessage(message)) {
    if (isVisionToolOutputMessage(message)) {
      return <VisionToolResult key={message.id} data={message} />;
    }
    return <Tool key={message.id} data={message} />;
  }

  console.warn(`[WIP] Unknown operation message type: ${message.type}`);
  return null;
}

function normalizeComparableText(value: string) {
  return value.replace(/\s+/g, " ").trim();
}

type MessageDataPayload = {
  id?: string;
  approval_request_id?: string;
  name?: string;
  arguments?: string | Record<string, unknown>;
};

function extractPrimaryDataPayload(
  message: IAgentScopeRuntimeMessage,
): MessageDataPayload | null {
  const content = message.content?.[0] as
    | { type?: string; data?: MessageDataPayload }
    | undefined;
  if (content?.type !== "data" || !content.data) {
    return null;
  }
  return content.data;
}

function parseArgumentsPayload(
  message: IAgentScopeRuntimeMessage,
): Record<string, unknown> | null {
  const argumentsValue = extractPrimaryDataPayload(message)?.arguments;
  if (!argumentsValue) {
    return null;
  }
  if (typeof argumentsValue === "string") {
    try {
      const parsed = JSON.parse(argumentsValue);
      return parsed && typeof parsed === "object"
        ? (parsed as Record<string, unknown>)
        : null;
    } catch {
      return null;
    }
  }
  return typeof argumentsValue === "object"
    ? (argumentsValue as Record<string, unknown>)
    : null;
}

function extractApprovalRequestIdFromApprovalMessage(
  message: IAgentScopeRuntimeMessage,
) {
  if (message.type !== AgentScopeRuntimeMessageType.MCP_APPROVAL_REQUEST) {
    return "";
  }
  const payload = extractPrimaryDataPayload(message);
  const directId = String(payload?.approval_request_id || payload?.id || "").trim();
  if (directId) {
    return directId;
  }
  return String(parseArgumentsPayload(message)?.approval_request_id || "").trim();
}

function extractApprovalRequestIdFromExecutionPlanMessage(
  message: IAgentScopeRuntimeMessage,
) {
  if (!isToolMessage(message)) {
    return "";
  }
  const payload = extractPrimaryDataPayload(message);
  if ((payload?.name || "").trim() !== "execution_plan") {
    return "";
  }
  const directId = String(payload?.approval_request_id || "").trim();
  if (directId) {
    return directId;
  }
  return String(parseArgumentsPayload(message)?.approval_request_id || "").trim();
}

function dedupePlanningMessages(messages: IAgentScopeRuntimeMessage[]) {
  const latestApprovalIndexById = new Map<string, number>();

  messages.forEach((message, index) => {
    const approvalRequestId = extractApprovalRequestIdFromApprovalMessage(message);
    if (!approvalRequestId) {
      return;
    }
    latestApprovalIndexById.set(approvalRequestId, index);
  });

  return messages.filter((message, index) => {
    const approvalRequestId = extractApprovalRequestIdFromApprovalMessage(message);
    if (approvalRequestId) {
      return latestApprovalIndexById.get(approvalRequestId) === index;
    }

    const executionPlanApprovalId =
      extractApprovalRequestIdFromExecutionPlanMessage(message);
    if (!executionPlanApprovalId) {
      return true;
    }

    return !latestApprovalIndexById.has(executionPlanApprovalId);
  });
}

function extractVisibleMessageText(message: IAgentScopeRuntimeMessage) {
  if (message.type !== AgentScopeRuntimeMessageType.MESSAGE) {
    return "";
  }
  const text = (message.content || [])
    .filter((item): item is ITextContent => item?.type === "text")
    .map((item) => item.text || "")
    .join("\n")
    .trim();
  return normalizeComparableText(text);
}

function extractToolOutputText(message: IAgentScopeRuntimeMessage) {
  if (!isToolMessage(message) || !message.content?.length) {
    return "";
  }
  const outputContent = message.content[1] as
    | { data?: { output?: string } }
    | undefined;
  const output = outputContent?.data?.output;
  if (typeof output !== "string") {
    return "";
  }
  return normalizeComparableText(output);
}

function extractToolName(message: IAgentScopeRuntimeMessage) {
  return String(extractPrimaryDataPayload(message)?.name || "").trim().toLowerCase();
}

function isVisionToolOutputMessage(message: IAgentScopeRuntimeMessage) {
  if (
    ![
      AgentScopeRuntimeMessageType.FUNCTION_CALL_OUTPUT,
      AgentScopeRuntimeMessageType.PLUGIN_CALL_OUTPUT,
      AgentScopeRuntimeMessageType.COMPONENT_CALL_OUTPUT,
      AgentScopeRuntimeMessageType.MCP_CALL_OUTPUT,
    ].includes(message.type)
  ) {
    return false;
  }

  return [
    "vision_analyze",
    "analyze_current_camera",
    "capture_ros_mission",
    "summary_video",
    "finish_video_observation",
  ].includes(extractToolName(message));
}

function extractVisionQuestion(message: IAgentScopeRuntimeMessage) {
  const summaryInstruction = String(
    parseArgumentsPayload(message)?.summary_instruction ||
      parseArgumentsPayload(message)?.instruction ||
      "",
  ).trim();
  if (!summaryInstruction) {
    return "";
  }

  const normalized = summaryInstruction
    .replace(/^.*?(?:用户问题[:：])/s, "")
    .replace(/\n\s*(?:补充回答要求|Additional answer requirements)[:：][\s\S]*$/s, "")
    .trim();
  return normalized || summaryInstruction;
}

function splitVisionAnswer(raw: string) {
  const lines = raw
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);

  if (!lines.length) {
    return { headline: "", body: "" };
  }

  return {
    headline: lines[0],
    body: lines.slice(1).join("\n"),
  };
}

function VisionToolResult({ data }: { data: IAgentScopeRuntimeMessage }) {
  const { t } = useTranslation();
  const question = extractVisionQuestion(data);
  const output = extractToolOutputText(data);
  const { headline, body } = splitVisionAnswer(output);

  return (
    <div className={styles.visionResultCard}>
      <div className={styles.visionResultHeader}>
        {t("chatResponse.visionResultTitle")}
      </div>
      {question ? (
        <div className={styles.visionResultQuestion}>
          <span className={styles.visionResultLabel}>
            {t("chatResponse.visionQuestionLabel")}
          </span>
          <div className={styles.visionResultQuestionText}>{question}</div>
        </div>
      ) : null}
      {headline ? (
        <div className={styles.visionResultAnswer}>
          <span className={styles.visionResultLabel}>
            {t("chatResponse.visionConclusionLabel")}
          </span>
          <div className={styles.visionResultHeadline}>{headline}</div>
        </div>
      ) : null}
      {body ? (
        <div className={styles.visionResultDetails}>
          <span className={styles.visionResultLabel}>
            {t("chatResponse.visionDetailsLabel")}
          </span>
          <Markdown content={body} />
        </div>
      ) : null}
    </div>
  );
}

export default function AgentScopeRuntimeGroupedResponseCard(props: {
  data: IAgentScopeRuntimeResponse;
  isLast?: boolean;
}) {
  const { t } = useTranslation();

  const mergedMessages = useMemo(() => {
    return AgentScopeRuntimeResponseBuilder.mergeToolMessages(props.data.output);
  }, [props.data.output]);
  const messages = useMemo(
    () => dedupePlanningMessages(mergedMessages),
    [mergedMessages],
  );

  const operationMessages = useMemo(
    () => messages.filter(isOperationMessage),
    [messages],
  );
  const toolOutputTexts = useMemo(() => {
    return new Set(
      operationMessages
        .map(extractToolOutputText)
        .filter(Boolean),
    );
  }, [operationMessages]);
  const hasPlanCard = useMemo(
    () =>
      messages.some(
        (m) => m.type === AgentScopeRuntimeMessageType.MCP_APPROVAL_REQUEST,
      ),
    [messages],
  );
  const visibleMessages = useMemo(
    () =>
      messages.filter((message) => {
        if (isOperationMessage(message)) {
          return false;
        }
        if (
          hasPlanCard &&
          message.type === AgentScopeRuntimeMessageType.MESSAGE &&
          typeof message.id === "string" &&
          message.id.startsWith("plan_preview_text_")
        ) {
          return false;
        }
        const visibleText = extractVisibleMessageText(message);
        if (!visibleText) {
          return true;
        }
        return !toolOutputTexts.has(visibleText);
      }),
    [messages, toolOutputTexts, hasPlanCard],
  );
  const operationStatus =
    !hasPlanCard &&
    operationMessages.some(
      (m) =>
        m.type === AgentScopeRuntimeMessageType.REASONING &&
        isGeneratingMessage(m),
    )
      ? "generating"
      : "finished";
  const operationGenerating = operationMessages.some(isGeneratingMessage);
  const visibleGenerating = visibleMessages.some(isGeneratingMessage);
  const responseGenerating = AgentScopeRuntimeResponseBuilder.maybeGenerating(
    props.data,
  );

  useEffect(() => {
    if (props.isLast === false) {
      return;
    }
    if (operationGenerating || (!messages.length && responseGenerating)) {
      dispatchJarvisOrbState("thinking");
      return;
    }
    if (visibleGenerating) {
      dispatchJarvisOrbState("speaking");
      return;
    }
    if (!responseGenerating) {
      dispatchJarvisOrbState("idle");
    }
  }, [
    messages.length,
    operationGenerating,
    props.isLast,
    responseGenerating,
    visibleGenerating,
  ]);

  if (
    !messages?.length &&
    responseGenerating
  ) {
    return <Bubble.Spin />;
  }

  return (
    <>
      {operationMessages.length > 0 && (
        <div className={styles.operationGroup}>
          <Accordion
            title={t("chatResponse.operationsTitle")}
            status={operationStatus}
            defaultOpen={true}
            rightChildren={
              <span className={styles.operationGroupMeta}>
                {t("chatResponse.operationsCount", {
                  count: operationMessages.length,
                })}
              </span>
            }
          >
            <div className={styles.operationGroupBody}>
              {operationMessages.map(renderOperationMessage)}
            </div>
          </Accordion>
        </div>
      )}

      {visibleMessages.map(renderMessage)}

      {props.data.error && <Error data={props.data.error} />}

      <Actions {...props} />
    </>
  );
}
