import {
  CheckCircleFilled,
  ClockCircleOutlined,
  CloseCircleFilled,
  LoadingOutlined,
  StopOutlined,
} from "@ant-design/icons";
import { Button, Card, Popconfirm, Tag, Typography, message } from "antd";
import { createStyles } from "antd-style";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import api from "../../../api";
import type { FlightSession, FlightTaskStep } from "../../../api/types/flight";
import { dispatchJarvisWingman } from "../../../components/JarvisOrb";
import { useChatRuntimeConfig } from "../runtimeConfig";

interface PlanStep {
  title: string;
  details?: string;
  task_id?: number;
  string?: string;
  tool_name?: string;
  tool_input?: Record<string, unknown>;
}

interface PlanPayload {
  approval_request_id?: string;
  title: string;
  goal: string;
  steps: PlanStep[];
  risks?: string[];
  last_revision_reason?: string | null;
  original_user_query?: string;
}

interface RenderedPlanStep extends PlanStep {
  liveStep?: FlightTaskStep | null;
}

interface PlanCardContentData {
  arguments?: string | PlanPayload;
  status?: string;
}

interface ExecutionPlanCardData {
  content?: Array<{ data?: PlanCardContentData }>;
}

type StepLike = {
  title?: string | null;
  details?: string | null;
  task_id?: number | string | null;
  string?: string | null;
  tool_name?: string | null;
  tool_input?: Record<string, unknown> | null;
};

interface CopawWindow extends Window {
  currentChatId?: string;
  currentPlanExecuting?: boolean;
}

declare const window: CopawWindow;

interface SessionChangeDetail {
  chatId?: string;
}

const POLL_INTERVAL_MS = 1200;
const DEBUG_FLIGHT_LOGS_QUERY_KEY = "copaw_debug_flight_logs";
const DEBUG_FLIGHT_LOGS_STORAGE_KEY = "copaw_debug_flight_logs";
const VISION_TOOL_NAMES = new Set([
  "vision_analyze",
  "analyze_current_camera",
  "capture_ros_mission",
  "summary_video",
]);
const VISION_RESULT_TOOL_NAMES = new Set([
  ...VISION_TOOL_NAMES,
  "finish_video_observation",
]);
const MAP_SEARCH_TOOL_NAMES = new Set([
  "amap_navigation",
  "search_map",
  "map_navigation",
]);
const TOOL_RESULT_DEBUG_LINE_PREFIXES = [
  "图片输入:",
  "视频输入:",
  "分析文件:",
  "总结文件:",
];
const TASK_ID_ALIASES: Record<string, number> = {
  "0": 0,
  "1": 1,
  "2": 2,
  "3": 3,
  "4": 4,
  "5": 5,
  "6": 6,
  "7": 7,
  VLA: 0,
  TRACKING: 1,
  EXPLORATION: 2,
  NAVIGATION: 3,
  VQA: 4,
  TOOL: 5,
  MAP_SEARCH: 6,
  SMART_NAVIGATION: 7,
};

const WINGMAN_HOME_DELAY_MS = 900;
const WINGMAN_STEP_EVENT_GAP_MS = 720;

const useStyles = createStyles(({ css, token }) => ({
  card: css`
    width: 100%;
    max-width: 760px;
    border-radius: 18px;
    border: 1px solid ${token.colorWarningBorder};
    background:
      radial-gradient(circle at top right, rgba(255, 214, 102, 0.22), transparent 34%),
      linear-gradient(180deg, #fffdf5 0%, #ffffff 100%);
    box-shadow: 0 12px 28px rgba(31, 35, 41, 0.08);

    .ant-card-body {
      padding: 20px 22px;
    }
  `,
  header: css`
    display: flex;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 16px;
    align-items: flex-start;
  `,
  title: css`
    display: block;
    font-size: 18px;
    font-weight: 700;
    color: #3d2b00;
    margin-bottom: 4px;
  `,
  query: css`
    display: block;
    margin-top: 8px;
    color: ${token.colorTextSecondary};
  `,
  statusPanel: css`
    margin-top: 14px;
    padding: 12px 14px;
    border-radius: 14px;
    border: 1px solid rgba(36, 110, 255, 0.12);
    background: linear-gradient(180deg, rgba(244, 248, 255, 0.92), rgba(255, 255, 255, 0.98));
  `,
  statusPanelTop: css`
    display: flex;
    justify-content: space-between;
    gap: 12px;
    align-items: flex-start;
    flex-wrap: wrap;
  `,
  statusMeta: css`
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    align-items: center;
  `,
  statusActions: css`
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    align-items: center;
  `,
  statusChip: css`
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 10px;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.9);
    border: 1px solid rgba(15, 23, 42, 0.08);
    color: #50607a;
    font-size: 12px;
    line-height: 1;
  `,
  statusHint: css`
    display: block;
    margin-top: 10px;
    color: ${token.colorTextSecondary};
  `,
  section: css`
    margin-top: 14px;
  `,
  sectionTitle: css`
    display: block;
    margin-bottom: 8px;
    color: #6b4d00;
    font-weight: 600;
  `,
  stepList: css`
    margin: 0;
    padding-left: 20px;
  `,
  stepItem: css`
    margin-bottom: 8px;
    color: ${token.colorText};
    display: flex;
    gap: 10px;
    align-items: flex-start;
  `,
  stepIcon: css`
    font-size: 16px;
    line-height: 1;
    margin-top: 2px;
  `,
  stepContent: css`
    flex: 1;
    min-width: 0;
  `,
  stepDone: css`
    color: #1f9b6d;

    .ant-typography {
      color: inherit;
    }
  `,
  stepRunning: css`
    color: #246eff;

    .ant-typography {
      color: inherit;
    }
  `,
  stepFail: css`
    color: #d14242;

    .ant-typography {
      color: inherit;
    }
  `,
  stepPending: css`
    color: ${token.colorText};
  `,
  stepMeta: css`
    display: block;
    margin-top: 4px;
    color: ${token.colorTextSecondary};
    font-size: 12px;
  `,
  riskList: css`
    margin: 0;
    padding-left: 18px;
    color: ${token.colorTextSecondary};
  `,
  footer: css`
    margin-top: 18px;
    padding-top: 12px;
    border-top: 1px dashed ${token.colorWarningBorder};
    color: ${token.colorTextSecondary};
  `,
}));

function getStepStatusClassName(
  styles: ReturnType<typeof useStyles>["styles"],
  status: FlightTaskStep["status"] | "pending",
) {
  switch (status) {
    case "done":
      return styles.stepDone;
    case "running":
      return styles.stepRunning;
    case "fail":
      return styles.stepFail;
    default:
      return styles.stepPending;
  }
}

function renderStepStatusIcon(status: FlightTaskStep["status"] | "pending") {
  switch (status) {
    case "done":
      return <CheckCircleFilled style={{ color: "#1f9b6d" }} />;
    case "running":
      return <LoadingOutlined style={{ color: "#246eff" }} spin />;
    case "fail":
      return <CloseCircleFilled style={{ color: "#d14242" }} />;
    default:
      return <ClockCircleOutlined style={{ color: "#8b8f98" }} />;
  }
}

function renderStepTaskTag(
  step: PlanStep,
  t: ReturnType<typeof useTranslation>["t"],
) {
  const toolName = (step.tool_name || "").trim().toLowerCase();
  if (toolName) {
    if (MAP_SEARCH_TOOL_NAMES.has(toolName)) {
      return (
        <Tag color="cyan">
          {t("planCard.stepTypeMapSearch", { defaultValue: "地图搜索" })}
        </Tag>
      );
    }
    if (VISION_RESULT_TOOL_NAMES.has(toolName)) {
      return (
        <Tag color="gold">
          {t("planCard.stepTypeVqa", { defaultValue: "视觉问答" })}
        </Tag>
      );
    }
    return (
      <Tag color="purple">
        {t("planCard.stepTypeTool", { defaultValue: "工具调用" })}
      </Tag>
    );
  }

  const rawString = (step.string || "").trim();
  const parsedTool = parseInlineToolDirective(rawString);
  if (parsedTool?.toolName && MAP_SEARCH_TOOL_NAMES.has(parsedTool.toolName.toLowerCase())) {
    return (
      <Tag color="cyan">
        {t("planCard.stepTypeMapSearch", { defaultValue: "地图搜索" })}
      </Tag>
    );
  }
  if (parsedTool?.toolName) {
    if (VISION_RESULT_TOOL_NAMES.has(parsedTool.toolName.toLowerCase())) {
      return (
        <Tag color="gold">
          {t("planCard.stepTypeVqa", { defaultValue: "视觉问答" })}
        </Tag>
      );
    }
    return (
      <Tag color="purple">
        {t("planCard.stepTypeTool", { defaultValue: "工具调用" })}
      </Tag>
    );
  }

  const rawTaskId = normalizeTaskId(step.task_id);
  if (rawTaskId == null) return null;

  if (rawTaskId === 0) {
    return (
      <Tag color="blue">
        {t("planCard.stepTypeVla", { defaultValue: "飞行动作" })}
      </Tag>
    );
  }
  if (rawTaskId === 1) {
    return <Tag color="geekblue">{t("planCard.stepTypeTracking", { defaultValue: "跟踪动作" })}</Tag>;
  }
  if (rawTaskId === 2) {
    return <Tag color="lime">{t("planCard.stepTypeExploration", { defaultValue: "探索动作" })}</Tag>;
  }
  if (rawTaskId === 4) {
    return (
      <Tag color="gold">
        {t("planCard.stepTypeVqa", { defaultValue: "视觉问答" })}
      </Tag>
    );
  }
  if (rawTaskId === 6) {
    return (
      <Tag color="cyan">
        {t("planCard.stepTypeMapSearch", { defaultValue: "地图搜索" })}
      </Tag>
    );
  }
  if (rawTaskId === 7) {
    return (
      <Tag color="blue">
        {t("planCard.stepTypeNavigation", { defaultValue: "智能导航" })}
      </Tag>
    );
  }
  if (rawTaskId === 3) {
    return (
      <Tag color="blue">
        {t("planCard.stepTypeLegacyNavigation", { defaultValue: "GPS导航" })}
      </Tag>
    );
  }
  if (rawTaskId === 5) {
    return (
      <Tag color="purple">
        {t("planCard.stepTypeTool", { defaultValue: "工具调用" })}
      </Tag>
    );
  }
  return <Tag>{String(rawTaskId)}</Tag>;
}

function getToolExecutionChain(step: PlanStep) {
  const toolName = (step.tool_name || "").trim();
  if (!toolName) return null;

  if (toolName === "capture_ros_mission") {
    return "capture_ros_mission -> summary_video";
  }

  return toolName;
}

function isRawToolDirectiveText(value: string) {
  return /^TOOL\[[^\]]+\]\s*(\{[\s\S]*\})?$/i.test(value.trim());
}

function parseInlineToolDirective(
  value: string,
): { toolName: string; toolInput: Record<string, unknown> } | null {
  const match = value.trim().match(/^TOOL\[([^\]]+)\]\s*(\{[\s\S]*\})?$/i);
  if (!match) return null;

  let toolInput: Record<string, unknown> = {};
  const rawInput = (match[2] || "").trim();
  if (rawInput) {
    try {
      const parsed = JSON.parse(rawInput);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        toolInput = parsed as Record<string, unknown>;
      }
    } catch {
      toolInput = {};
    }
  }

  return {
    toolName: match[1].trim(),
    toolInput,
  };
}

function buildToolStepTitle(
  toolName: string,
  toolInput: Record<string, unknown>,
  t: ReturnType<typeof useTranslation>["t"],
) {
  const normalizedName = toolName.trim().toLowerCase();
  if (VISION_TOOL_NAMES.has(normalizedName)) {
    const source = String(toolInput.source || "").trim().toLowerCase();
    if (normalizedName === "capture_ros_mission" || source === "ros_mission") {
      return t("planCard.toolStepVisionMission");
    }
    if (normalizedName === "summary_video" || source === "video") {
      return t("planCard.toolStepVisionVideo");
    }
    if (normalizedName === "analyze_current_camera" || source === "current_camera" || !source) {
      return t("planCard.toolStepVisionCamera");
    }
    return t("planCard.toolStepVisionGeneric");
  }
  if (MAP_SEARCH_TOOL_NAMES.has(normalizedName)) {
    return t("planCard.toolStepMapSearch");
  }
  if (normalizedName === "get_weather") {
    const location = String(toolInput.location || "").trim();
    return location
      ? t("planCard.toolStepWeather", { location })
      : t("planCard.toolStepWeatherCurrent");
  }
  return toolName.trim();
}

function buildToolStepDetails(
  toolName: string,
  toolInput: Record<string, unknown>,
  t: ReturnType<typeof useTranslation>["t"],
) {
  const normalizedName = toolName.trim().toLowerCase();
  if (normalizedName === "get_weather") {
    const location = String(toolInput.location || "").trim();
    return location
      ? t("planCard.toolStepWeatherDetail", { location })
      : t("planCard.toolStepWeatherDetailCurrent");
  }
  if (MAP_SEARCH_TOOL_NAMES.has(normalizedName)) {
    return t("planCard.toolStepMapSearchDetail");
  }
  if (VISION_TOOL_NAMES.has(normalizedName)) {
    const summaryInstruction = String(toolInput.summary_instruction || "").trim();
    return summaryInstruction
      ? t("planCard.toolStepVisionDetailInstruction", { instruction: summaryInstruction })
      : t("planCard.toolStepVisionDetailGeneric");
  }
  return "";
}

function looksLikeNavigationPrompt(value: string) {
  const normalized = value.trim();
  return normalized.startsWith("[") && normalized.includes("\"position\"");
}

function normalizeTaskId(value?: number | string | null) {
  if (typeof value === "number" && Number.isFinite(value)) {
    return value;
  }
  const raw = String(value ?? "").trim();
  if (!raw) return null;
  if (/^\d+$/.test(raw)) {
    return Number(raw);
  }
  return TASK_ID_ALIASES[raw.toUpperCase()] ?? null;
}

function buildSmartNavigationDisplayTitle(
  currentStep?: PlanStep,
  previousStep?: PlanStep,
) {
  const destination = String(previousStep?.tool_input?.["destination"] || "").trim();
  if (destination) {
    return `前往${destination}门口`;
  }

  const rawTitle = String(currentStep?.title || "").trim();
  if (!rawTitle || rawTitle === "智能导航" || rawTitle === "GPS导航") {
    return "前往目标地点";
  }

  // 保留原有目标语义，只把动作词统一为“前往”
  return rawTitle
    .replace(/^飞到/u, "前往")
    .replace(/^飞往/u, "前往")
    .replace(/^到达/u, "前往");
}

function normalizeStepForDisplay(step: StepLike, t: ReturnType<typeof useTranslation>["t"]): PlanStep {
  const rawTitle = String(step.title || "").trim();
  const rawDetails = String(step.details || "").trim();
  const rawTaskId = normalizeTaskId(step.task_id);
  const rawString = String(step.string || "").trim();
  const explicitToolName = String(step.tool_name || "").trim();
  const explicitToolInput = step.tool_input || {};

  const parsedFromString = parseInlineToolDirective(rawString);
  const parsedFromTitle = parseInlineToolDirective(rawTitle);
  const toolName =
    explicitToolName ||
    parsedFromString?.toolName ||
    parsedFromTitle?.toolName ||
    "";
  const toolInput = {
    ...(parsedFromTitle?.toolInput || {}),
    ...(parsedFromString?.toolInput || {}),
    ...explicitToolInput,
  };
  const hasNavigationPayload = looksLikeNavigationPrompt(rawString);
  const normalizedToolName = toolName.toLowerCase();
  const isMapSearchTool = MAP_SEARCH_TOOL_NAMES.has(normalizedToolName);
  const isSmartNavigationTitle =
    rawTitle === "智能导航" || rawTitle === "GPS导航";
  const defaultNavigationTaskId = rawTaskId ?? 7;
  const defaultNavigationTitle = rawTaskId === 3 ? "GPS导航" : "智能导航";

  const normalizedTaskId = toolName
    ? (
        VISION_RESULT_TOOL_NAMES.has(normalizedToolName)
          ? 4
          : isMapSearchTool
            ? (rawTaskId ?? 6)
            : (rawTaskId ?? 5)
      )
    : (hasNavigationPayload || isSmartNavigationTitle ? defaultNavigationTaskId : rawTaskId ?? 0);
  const normalizedTitle =
    rawTitle && !isRawToolDirectiveText(rawTitle)
      ? rawTitle
    : hasNavigationPayload
        ? defaultNavigationTitle
      : rawString && !isRawToolDirectiveText(rawString) && (!toolName || rawString.toLowerCase() !== toolName.toLowerCase())
        ? rawString
      : toolName
          ? buildToolStepTitle(toolName, toolInput, t)
          : rawTitle || rawString;
  const normalizedString = toolName
    ? rawString && !isRawToolDirectiveText(rawString)
      ? rawString
      : toolName
    : rawString;

  return {
    title: normalizedTitle,
    details: rawDetails || (toolName ? buildToolStepDetails(toolName, toolInput, t) : ""),
    task_id: normalizedTaskId,
    string: normalizedString,
    tool_name: toolName || undefined,
    tool_input: Object.keys(toolInput).length ? toolInput : undefined,
  };
}

function buildRenderedSteps(
  planSteps: PlanStep[],
  liveSteps: FlightTaskStep[],
  t: ReturnType<typeof useTranslation>["t"],
): RenderedPlanStep[] {
  const total = Math.max(planSteps.length, liveSteps.length);
  return Array.from({ length: total }, (_, index) => {
    const planStep = planSteps[index];
    const liveStep = liveSteps[index];
    const previousPlanStep = index > 0 ? planSteps[index - 1] : undefined;
    const followsMapSearch =
      MAP_SEARCH_TOOL_NAMES.has(
        (previousPlanStep?.tool_name || "").trim().toLowerCase(),
      ) &&
      !liveStep?.tool_name &&
      !(planStep?.tool_name || "").trim();
    const normalizedStep = normalizeStepForDisplay({
      title: liveStep?.title || planStep?.title,
      details: planStep?.details || null,
      task_id: liveStep?.task_id ?? planStep?.task_id,
      string: liveStep?.string || planStep?.string,
      tool_name: liveStep?.tool_name || planStep?.tool_name,
      tool_input:
        (liveStep?.tool_input as Record<string, unknown> | null | undefined) ||
        planStep?.tool_input ||
        null,
      }, t);
    if (followsMapSearch) {
      if (
        !normalizedStep.title
        || normalizedStep.title === "智能导航"
        || normalizedStep.title === "GPS导航"
      ) {
        normalizedStep.title = buildSmartNavigationDisplayTitle(planStep, previousPlanStep);
      }
      normalizedStep.task_id =
        normalizeTaskId(liveStep?.task_id ?? planStep?.task_id ?? null) ?? 7;
    }
    return {
      ...normalizedStep,
      liveStep,
    };
  }).filter((step) => !!step.title);
}

function buildSyntheticCompletedSteps(planSteps: PlanStep[]): FlightTaskStep[] {
  return planSteps.map((step, index) => ({
    id: `archived-step-${index}`,
    task_id: normalizeTaskId(step.task_id ?? 0) ?? 0,
    string: (step.string || step.title || "").trim(),
    title: (step.title || step.string || "").trim(),
    tool_name: step.tool_name || null,
    tool_input: step.tool_input || {},
    status: "done" as const,
    detail: null,
    started_at: null,
    finished_at: null,
  }));
}

function normalizeWhitespace(value: string) {
  return value.replace(/\s+/g, " ").trim();
}

function isVisionStep(step: PlanStep) {
  const toolName = (step.tool_name || "").trim().toLowerCase();
  if (VISION_RESULT_TOOL_NAMES.has(toolName)) {
    return true;
  }
  return normalizeTaskId(step.task_id) === 4;
}

function stripToolResultDebugEnvelope(detail: string) {
  const trimmed = detail.trim();
  if (!trimmed) return "";

  for (const marker of ["VLM 分析:", "VLM 总结:"]) {
    const markerIndex = trimmed.lastIndexOf(marker);
    if (markerIndex >= 0) {
      return trimmed.slice(markerIndex + marker.length).trim();
    }
  }

  const filteredLines = trimmed
    .split("\n")
    .map((line) => line.trim())
    .filter(
      (line) =>
        line &&
        !TOOL_RESULT_DEBUG_LINE_PREFIXES.some((prefix) => line.startsWith(prefix)) &&
        !line.endsWith("已完成。"),
    );

  return filteredLines.join("\n").trim() || trimmed;
}

function extractBinaryVisionAnswer(
  detail: string,
): "yes" | "no" | null {
  const firstLine = normalizeWhitespace((detail.split("\n")[0] || detail).trim());
  if (!firstLine) return null;

  if (["是", "有", "存在", "已关闭", "关闭"].includes(firstLine)) {
    return "yes";
  }
  if (["否", "没有", "不存在", "未关闭", "没关闭"].includes(firstLine)) {
    return "no";
  }

  const lowered = firstLine.toLowerCase();
  if (["yes", "true"].includes(lowered)) {
    return "yes";
  }
  if (["no", "false"].includes(lowered)) {
    return "no";
  }
  return null;
}

function sanitizeQuestionText(value: string) {
  let normalized = normalizeWhitespace(value);
  if (!normalized) return "";

  normalized = normalized.replace(
    /[，。；;！!？?]\s*(?:只|仅)回答.*$/u,
    "",
  );
  normalized = normalized.replace(
    /[，。；;！!？?]\s*如果无法确认.*$/u,
    "",
  );
  normalized = normalized.replace(
    /^(?:请|请你|麻烦你|请帮我|帮我)\s*/u,
    "",
  );
  normalized = normalized.replace(
    /^(?:判断|确认|看下|看看|观察|分析|检查|读取|识别)\s*/u,
    "",
  );
  return normalizeWhitespace(normalized);
}

function isFrontSceneQuestion(value: string) {
  const normalized = sanitizeQuestionText(value);
  return /(?:面前|前面|前方|正前方)/u.test(normalized);
}

function sanitizeQuestionSubject(value: string) {
  let normalized = sanitizeQuestionText(value);
  normalized = normalized.replace(/^(?:当前|现在)?(?:无人机)?(?:的)?/u, "");
  return normalizeWhitespace(normalized);
}

function sanitizeQuestionObject(value: string) {
  let normalized = sanitizeQuestionText(value);
  normalized = normalized.replace(/^(?:有|存在)/u, "");
  return normalizeWhitespace(normalized);
}

function summarizeBinaryVisionAnswer(
  step: PlanStep,
  answerText: string,
) {
  const answer = extractBinaryVisionAnswer(answerText);
  if (!answer) return null;

  const promptCandidates = [
    typeof step.tool_input?.["summary_instruction"] === "string"
      ? step.tool_input["summary_instruction"]
      : "",
    step.details || "",
    step.title || "",
  ]
    .map((candidate) => sanitizeQuestionText(candidate))
    .filter(Boolean);

  for (const prompt of promptCandidates) {
    if (isFrontSceneQuestion(prompt) && /(树木|树)/u.test(prompt)) {
      const object = prompt.includes("树木") ? "树木" : "树";
      return answer === "yes"
        ? `我的面前有${object}`
        : `我的面前没有${object}`;
    }

    const closedMatch = prompt.match(/(.+?)是否关闭/u);
    if (closedMatch) {
      const subject = sanitizeQuestionSubject(closedMatch[1]);
      if (subject) {
        return answer === "yes" ? `${subject}已关闭` : `${subject}未关闭`;
      }
    }

    const existsMatch = prompt.match(/(.+?)是否存在(.+)/u);
    if (existsMatch) {
      const subject = sanitizeQuestionSubject(existsMatch[1]);
      const object = sanitizeQuestionObject(existsMatch[2]);
      if (object) {
        if (isFrontSceneQuestion(subject)) {
          return answer === "yes"
            ? `我的面前有${object}`
            : `我的面前没有${object}`;
        }
        if (subject) {
          return answer === "yes"
            ? `${subject}存在${object}`
            : `${subject}不存在${object}`;
        }
        return answer === "yes" ? `存在${object}` : `不存在${object}`;
      }
    }

    const hasMatch = prompt.match(/(.+?)是否有(.+)/u);
    if (hasMatch) {
      const subject = sanitizeQuestionSubject(hasMatch[1]);
      const object = sanitizeQuestionObject(hasMatch[2]);
      if (object) {
        if (isFrontSceneQuestion(subject)) {
          return answer === "yes"
            ? `我的面前有${object}`
            : `我的面前没有${object}`;
        }
        if (subject) {
          return answer === "yes" ? `${subject}有${object}` : `${subject}没有${object}`;
        }
        return answer === "yes" ? `有${object}` : `没有${object}`;
      }
    }
  }

  return null;
}

function extractStructuredVisionText(detail: string) {
  const trimmed = detail.trim();
  if (!trimmed) return "";

  let payload: Record<string, unknown> | null = null;
  try {
    const parsed = JSON.parse(trimmed);
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      payload = parsed as Record<string, unknown>;
    }
  } catch {
    const start = trimmed.indexOf("{");
    const end = trimmed.lastIndexOf("}");
    if (start >= 0 && end > start) {
      try {
        const parsed = JSON.parse(trimmed.slice(start, end + 1));
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          payload = parsed as Record<string, unknown>;
        }
      } catch {
        payload = null;
      }
    }
  }

  if (!payload) return "";

  const readList = (value: unknown) =>
    Array.isArray(value)
      ? value.map((item) => String(item || "").trim()).filter(Boolean)
      : [];

  const parts: string[] = [];
  const scene = String(payload.scene || "").trim();
  const objects = readList(payload.objects);
  const risks = readList(payload.risks);
  const temporalEvents = readList(payload.temporal_events);
  const conclusion = String(payload.conclusion || payload.summary || "").trim();
  const uncertainty = String(payload.uncertainty || "").trim();

  if (scene) parts.push(`场景：${scene}`);
  if (objects.length > 0) parts.push(`主要对象：${objects.join("；")}`);
  if (risks.length > 0) parts.push(`潜在风险：${risks.join("；")}`);
  if (temporalEvents.length > 0) parts.push(`时序变化：${temporalEvents.join("；")}`);
  if (conclusion) parts.push(`结论：${conclusion}`);
  if (uncertainty) parts.push(`不确定项：${uncertainty}`);
  return parts.join("\n").trim();
}

function formatToolResultForDisplay(
  step: PlanStep,
  detail: string,
) {
  const cleanedDetail = stripToolResultDebugEnvelope(detail);
  if (!isVisionStep(step)) {
    return cleanedDetail;
  }
  const structuredDetail = extractStructuredVisionText(cleanedDetail) || cleanedDetail;
  return summarizeBinaryVisionAnswer(step, structuredDetail) || structuredDetail;
}

function formatLiveStepDetail(
  t: ReturnType<typeof useTranslation>["t"],
  step: PlanStep,
  liveStep?: FlightTaskStep | null,
  showDebugDetail = false,
) {
  const detail = (liveStep?.detail || "").trim();
  if (!detail) return "";

  const normalizedTaskId = normalizeTaskId(liveStep?.task_id ?? step.task_id ?? null);
  const displayDetail = showDebugDetail
    ? detail
    : formatToolResultForDisplay(step, detail);
  if (liveStep?.status === "done" && [4, 5].includes(normalizedTaskId ?? -1)) {
    return t("planCard.resultPrefix", {
      defaultValue: "Result: {{detail}}",
      detail: displayDetail,
    });
  }
  return displayDetail;
}

function parsePlanPayload(data: ExecutionPlanCardData) {
  const rawArguments = data?.content?.[0]?.data?.arguments;
  if (!rawArguments) return null;

  try {
    const parsed =
      typeof rawArguments === "string"
        ? JSON.parse(rawArguments)
        : rawArguments;
    if (!parsed || typeof parsed !== "object") return null;
    return parsed as PlanPayload;
  } catch {
    return null;
  }
}

function getApprovalStatus(
  data: ExecutionPlanCardData,
): "pending" | "confirmed" | "modified" | "cancelled" {
  const status = data?.content?.[0]?.data?.status;
  switch (status) {
    case "confirmed":
    case "modified":
    case "cancelled":
      return status;
    default:
      return "pending";
  }
}

function getSessionStatusHint(
  t: ReturnType<typeof useTranslation>["t"],
  session: FlightSession,
) {
  if (session.last_error?.trim()) {
    return session.last_error.trim();
  }
  const normalizedEvent = (session.last_event || "").trim().toLowerCase();
  if (normalizedEvent && !["running", "done", "fail", "cancelled"].includes(normalizedEvent)) {
    return session.last_event!.trim();
  }

  switch (session.status) {
    case "executing":
      return t("planCard.executingDetail", {
        defaultValue: "计划正在执行，FlyAgent 会持续同步步骤状态。",
      });
    case "finished":
      return t("planCard.completedDetail", {
        defaultValue: "计划已执行完成。",
      });
    case "failed":
      return t("planCard.failedDetail", {
        defaultValue: "计划执行失败，请根据失败信息重新规划。",
      });
    case "cancelled":
      return t("planCard.cancelledDetail", {
        defaultValue: "计划已停止，未完成步骤不会继续执行。",
      });
    default:
      return t("planCard.waiting");
  }
}

function isTruthyDebugFlag(value: string | null) {
  if (!value) return false;
  return ["1", "true", "on", "yes"].includes(value.trim().toLowerCase());
}

function shouldShowFlightLogDebugDetail() {
  try {
    const search = new URLSearchParams(window.location.search);
    const queryValue = search.get(DEBUG_FLIGHT_LOGS_QUERY_KEY);
    if (queryValue !== null) {
      return isTruthyDebugFlag(queryValue);
    }
    return isTruthyDebugFlag(window.localStorage.getItem(DEBUG_FLIGHT_LOGS_STORAGE_KEY));
  } catch {
    return false;
  }
}

export default function ExecutionPlanCard(props: { data: ExecutionPlanCardData }) {
  const { styles } = useStyles();
  const { t } = useTranslation();
  const { planApprovalDemoMode } = useChatRuntimeConfig();
  const [activeChatId, setActiveChatId] = useState<string | null>(
    () => window.currentChatId || null,
  );
  const [flightSession, setFlightSession] = useState<FlightSession | null>(null);
  const [supersededByAutoReplan, setSupersededByAutoReplan] = useState(false);
  const [stopLoading, setStopLoading] = useState(false);
  const previousStepStatusesRef = useRef<Map<string, FlightTaskStep["status"]>>(
    new Map(),
  );
  const homeTimerRef = useRef<number | null>(null);
  const wingmanHomePlanRef = useRef<string | null>(null);
  const wingmanEventTimersRef = useRef<number[]>([]);

  const plan = useMemo(() => parsePlanPayload(props.data), [props.data]);
  const approvalStatus = useMemo(() => getApprovalStatus(props.data), [props.data]);
  const showFlightLogDebugDetail = useMemo(() => shouldShowFlightLogDebugDetail(), []);

  useEffect(() => {
    const handleSessionChange = (event: Event) => {
      const detail = (event as CustomEvent<SessionChangeDetail>).detail;
      setActiveChatId(detail?.chatId || window.currentChatId || null);
    };

    window.addEventListener("copaw:chat-session-change", handleSessionChange);
    setActiveChatId(window.currentChatId || null);
    return () => {
      window.removeEventListener(
        "copaw:chat-session-change",
        handleSessionChange,
      );
    };
  }, []);

  useEffect(() => {
    let mounted = true;
    let timer: ReturnType<typeof setInterval> | null = null;

    const approvalRequestId = plan?.approval_request_id;

    if (!approvalRequestId) {
      setSupersededByAutoReplan(false);
      setFlightSession(null);
      return undefined;
    }

    const tick = async () => {
      const chatId = activeChatId || window.currentChatId || null;
      if (!chatId) {
        if (mounted) {
          setSupersededByAutoReplan(false);
          setFlightSession(null);
        }
        return;
      }

      try {
        const current = await api.getChatFlightSession(chatId);
        if (!mounted) return;
        if (
          current &&
          current.plan_approval_request_id === approvalRequestId
        ) {
          setFlightSession(current);
          setSupersededByAutoReplan(false);
          return;
        }
        const replacedByNewPlan = Boolean(
          current &&
          approvalStatus === "confirmed" &&
          current.plan_approval_request_id &&
          current.plan_approval_request_id !== approvalRequestId &&
          (current.auto_replan_count || 0) > 0,
        );
        setSupersededByAutoReplan(replacedByNewPlan);
        setFlightSession(null);
      } catch {
        if (mounted) {
          setSupersededByAutoReplan(false);
          setFlightSession(null);
        }
      }
    };

    void tick();
    timer = setInterval(() => {
      void tick();
    }, POLL_INTERVAL_MS);

    return () => {
      mounted = false;
      if (timer) clearInterval(timer);
    };
  }, [activeChatId, approvalStatus, plan?.approval_request_id]);

  useEffect(() => {
    return () => {
      wingmanEventTimersRef.current.forEach((timer) => {
        window.clearTimeout(timer);
      });
      wingmanEventTimersRef.current = [];
      if (homeTimerRef.current) {
        window.clearTimeout(homeTimerRef.current);
        homeTimerRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    const planId = plan?.approval_request_id;
    if (!planId) {
      previousStepStatusesRef.current.clear();
      wingmanHomePlanRef.current = null;
      if (homeTimerRef.current) {
        window.clearTimeout(homeTimerRef.current);
        homeTimerRef.current = null;
      }
      return undefined;
    }

    const liveSteps =
      flightSession?.steps ??
      (supersededByAutoReplan ? buildSyntheticCompletedSteps(plan.steps) : []);
    const previousStatuses = previousStepStatusesRef.current;
    const hasPreviousSnapshot = previousStatuses.size > 0;
    const nextStatuses = new Map<string, FlightTaskStep["status"]>();
    const wingmanEvents: Array<{
      planId: string;
      stepIndex: number;
      phase: "running" | "done";
    }> = [];

    liveSteps.forEach((step, index) => {
      const key = step.id || `${planId}-${index}`;
      nextStatuses.set(key, step.status);
      const previousStatus = previousStatuses.get(key);

      if (step.status === "running" && previousStatus !== "running") {
        wingmanEvents.push({
          planId,
          stepIndex: index,
          phase: "running",
        });
      }

      if (
        step.status === "done" &&
        hasPreviousSnapshot &&
        previousStatus !== "done"
      ) {
        wingmanEvents.push({
          planId,
          stepIndex: index,
          phase: "done",
        });
      }
    });

    wingmanEvents.forEach((event, index) => {
      const timer = window.setTimeout(() => {
        dispatchJarvisWingman(event);
        wingmanEventTimersRef.current = wingmanEventTimersRef.current.filter(
          (candidate) => candidate !== timer,
        );
      }, index * WINGMAN_STEP_EVENT_GAP_MS);
      wingmanEventTimersRef.current.push(timer);
    });

    previousStepStatusesRef.current = nextStatuses;

    const allDone =
      liveSteps.length > 0 &&
      liveSteps.every((step) => step.status === "done") &&
      (
        flightSession?.status === "finished" ||
        supersededByAutoReplan
      );

    if (allDone) {
      if (wingmanHomePlanRef.current !== planId) {
        wingmanHomePlanRef.current = planId;
        homeTimerRef.current = window.setTimeout(() => {
          dispatchJarvisWingman({
            planId,
            phase: "home",
          });
          homeTimerRef.current = null;
        }, WINGMAN_HOME_DELAY_MS + wingmanEvents.length * WINGMAN_STEP_EVENT_GAP_MS);
      }
    } else {
      wingmanHomePlanRef.current = null;
      if (homeTimerRef.current) {
        window.clearTimeout(homeTimerRef.current);
        homeTimerRef.current = null;
      }
    }

    return undefined;
  }, [flightSession, plan, supersededByAutoReplan]);

  if (!plan) return null;

  const liveSteps =
    flightSession?.steps ??
    (supersededByAutoReplan ? buildSyntheticCompletedSteps(plan.steps) : []);
  const renderedSteps = buildRenderedSteps(plan.steps, liveSteps, t);
  const finishedSteps = liveSteps.filter((step) => step.status === "done").length;
  const runningStep = liveSteps.find((step) => step.status === "running");
  const currentStep =
    runningStep ??
    (typeof flightSession?.current_step_index === "number"
      ? liveSteps[flightSession.current_step_index] ?? null
      : null);
  const totalSteps = renderedSteps.length || plan.steps.length;
  const effectiveSessionStatus =
    flightSession?.status ?? (supersededByAutoReplan ? "finished" : null);
  const effectiveAutoAdvance = flightSession?.auto_advance ?? true;
  const effectiveAutoReplanCount = flightSession?.auto_replan_count ?? 0;
  const statusTag =
    effectiveSessionStatus === "finished" ? (
      <Tag color="success">{t("planCard.completed", { defaultValue: "执行完成" })}</Tag>
    ) : effectiveSessionStatus === "executing" ? (
      <Tag color="processing">{t("planCard.executing", { defaultValue: "执行中" })}</Tag>
    ) : effectiveSessionStatus === "failed" ? (
      <Tag color="error">{t("planCard.failed", { defaultValue: "执行失败" })}</Tag>
    ) : effectiveSessionStatus === "cancelled" ? (
      <Tag>{t("planCard.cancelled", { defaultValue: "已取消" })}</Tag>
    ) : approvalStatus === "cancelled" ? (
      <Tag>{t("chatApprovalRequest.canceled", { defaultValue: "已取消计划" })}</Tag>
    ) : approvalStatus === "confirmed" ? (
      <Tag color="processing">
        {t("chatApprovalRequest.confirmed", { defaultValue: "已确认执行计划" })}
      </Tag>
    ) : (
      planApprovalDemoMode ? null : (
        <Tag color="gold">{t("planCard.waiting")}</Tag>
      )
    );
  const canForceStop =
    !!flightSession &&
    (flightSession.status === "executing" || flightSession.status === "draft");

  const handleForceStop = async () => {
    const chatId = window.currentChatId;
    if (!chatId) return;
    setStopLoading(true);
    try {
      const next = await api.cancelChatFlightSession(chatId);
      setFlightSession(next);
      const executing = next.status === "executing";
      window.currentPlanExecuting = executing;
      window.dispatchEvent(
        new CustomEvent("copaw:flight-execution-updated", {
          detail: { executing },
        }),
      );
      message.success(
        t("planCard.stopSuccess", {
          defaultValue: "已请求无人机停止后续动作。",
        }),
      );
    } catch (error) {
      message.error(
        error instanceof Error
          ? error.message
          : t("planCard.stopFailed", {
              defaultValue: "停止执行失败",
            }),
      );
    } finally {
      setStopLoading(false);
    }
  };

  return (
    <Card className={styles.card} bordered={false}>
      <div className={styles.header}>
        <div>
          <Typography.Text className={styles.title}>
            {plan.title}
          </Typography.Text>
          <Typography.Text type="secondary">
            {t("planCard.goal")}：{plan.goal}
          </Typography.Text>
          {plan.original_user_query ? (
            <Typography.Text className={styles.query}>
              {t("planCard.originalQuery")}：{plan.original_user_query}
            </Typography.Text>
          ) : null}
        </div>
        {statusTag}
      </div>

      {flightSession || supersededByAutoReplan ? (
        <div className={styles.statusPanel}>
          <div className={styles.statusPanelTop}>
            <Typography.Text className={styles.sectionTitle}>
              {t("planCard.status", { defaultValue: "执行状态" })}
            </Typography.Text>
            <div className={styles.statusActions}>
              <div className={styles.statusMeta}>
                <span className={styles.statusChip}>
                  {t("planCard.progress", {
                    defaultValue: "进度 {{done}}/{{total}}",
                    done: finishedSteps,
                    total: totalSteps,
                  })}
                </span>
                <span className={styles.statusChip}>
                  {effectiveAutoAdvance
                    ? t("planCard.autoAdvanceOn", {
                        defaultValue: "自动推进：开",
                      })
                    : t("planCard.autoAdvanceOff", {
                        defaultValue: "自动推进：关",
                      })}
                </span>
                {effectiveAutoReplanCount > 0 ? (
                  <span className={styles.statusChip}>
                    {t("planCard.autoReplanCount", {
                      defaultValue: "自动续规划：{{count}}次",
                      count: effectiveAutoReplanCount,
                    })}
                  </span>
                ) : null}
                {currentStep ? (
                  <span className={styles.statusChip}>
                    {t("planCard.currentStep", {
                      defaultValue: "当前步骤：{{title}}",
                      title: currentStep.title || currentStep.string,
                    })}
                  </span>
                ) : null}
              </div>
              {canForceStop ? (
                <Popconfirm
                  title={t("planCard.stopConfirmTitle", {
                    defaultValue: "强制停止当前执行？",
                  })}
                  description={t("planCard.stopConfirmDescription", {
                    defaultValue:
                      "这会取消当前计划，并向无人机发送急停请求，后续动作不会继续执行。",
                  })}
                  okText={t("planCard.stopPlan", {
                    defaultValue: "强制停止",
                  })}
                  cancelText={t("common.cancel")}
                  okButtonProps={{ danger: true, loading: stopLoading }}
                  onConfirm={handleForceStop}
                >
                  <Button danger icon={<StopOutlined />} loading={stopLoading}>
                    {t("planCard.stopPlan", {
                      defaultValue: "强制停止",
                    })}
                  </Button>
                </Popconfirm>
              ) : null}
            </div>
          </div>
          <Typography.Text className={styles.statusHint}>
            {flightSession
              ? getSessionStatusHint(t, flightSession)
              : t("planCard.replannedDetail", {
                  defaultValue:
                    "该阶段已执行完成，后续步骤已交由自动续规划生成的新计划继续执行。",
                })}
          </Typography.Text>
        </div>
      ) : null}

      <div className={styles.section}>
        <Typography.Text className={styles.sectionTitle}>
          {t("planCard.steps")}
        </Typography.Text>
        <ol className={styles.stepList}>
          {renderedSteps.map((step, index) => {
            const toolChain = showFlightLogDebugDetail
              ? getToolExecutionChain(step)
              : null;
            const liveStep = step.liveStep;
            const liveStepDetail = formatLiveStepDetail(
              t,
              step,
              liveStep,
              showFlightLogDebugDetail,
            );
            const shouldShowLiveStepDetail =
              !!liveStepDetail &&
              (
                showFlightLogDebugDetail ||
                !!step.tool_name ||
                [4, 5].includes(
                  normalizeTaskId(liveStep?.task_id ?? step.task_id ?? null) ?? -1,
                )
              );
            return (
              <li
                key={`${step.title}-${index}`}
                data-copaw-plan-id={plan.approval_request_id || ""}
                data-copaw-plan-step-index={index}
                className={`${styles.stepItem} ${getStepStatusClassName(
                  styles,
                  liveStep?.status ?? "pending",
                )}`}
              >
                <span className={styles.stepIcon}>
                  {renderStepStatusIcon(liveStep?.status ?? "pending")}
                </span>
                <div className={styles.stepContent}>
                  {renderStepTaskTag(step, t)}
                  <Typography.Text strong>{step.title}</Typography.Text>
                  {step.details ? `：${step.details}` : ""}
                  {toolChain ? (
                    <Typography.Text className={styles.stepMeta}>
                      {t("planCard.toolChain", {
                        defaultValue: "执行链路",
                      })}
                      ：{toolChain}
                    </Typography.Text>
                  ) : null}
                  {shouldShowLiveStepDetail ? (
                    <Typography.Text className={styles.stepMeta}>
                      {liveStepDetail}
                    </Typography.Text>
                  ) : null}
                </div>
              </li>
            );
          })}
        </ol>
      </div>

      <div className={styles.section}>
        <Typography.Text className={styles.sectionTitle}>
          {t("planCard.risks")}
        </Typography.Text>
        {plan.risks?.length ? (
          <ul className={styles.riskList}>
            {plan.risks.map((risk, index) => (
              <li key={`${risk}-${index}`}>{risk}</li>
            ))}
          </ul>
        ) : (
          <Typography.Text type="secondary">
            {t("planCard.noRisks")}
          </Typography.Text>
        )}
      </div>

      {plan.last_revision_reason ? (
        <div className={styles.footer}>
          {t("planCard.revised", { reason: plan.last_revision_reason })}
        </div>
      ) : null}
    </Card>
  );
}
