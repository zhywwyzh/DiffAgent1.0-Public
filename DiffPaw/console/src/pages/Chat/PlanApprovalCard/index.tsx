import { Button, Card, Input, Popconfirm, Typography, message } from "antd";
import { createStyles } from "antd-style";
import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import Tool from "@agentscope-ai/chat/lib/AgentScopeRuntimeWebUI/core/AgentScopeRuntime/Response/Tool";
import { emit } from "@agentscope-ai/chat/lib/AgentScopeRuntimeWebUI/core/Context/useChatAnywhereEventEmitter";
import { useChatAnywhereInput } from "@agentscope-ai/chat/lib/AgentScopeRuntimeWebUI/core/Context/ChatAnywhereInputContext";
import {
  AgentScopeRuntimeContentType,
  AgentScopeRuntimeMessageRole,
  AgentScopeRuntimeMessageType,
  AgentScopeRuntimeRunStatus,
  type IDataContent,
  type IAgentScopeRuntimeMessage,
} from "@agentscope-ai/chat/lib/AgentScopeRuntimeWebUI/core/AgentScopeRuntime/types";
import sessionApi from "../sessionApi";
import { useChatRuntimeConfig } from "../runtimeConfig";

type ApprovalStatus = "pending" | "confirmed" | "modified" | "cancelled";

type ApprovalRequestPayload = {
  id?: string;
  approval_request_id?: string;
  status?: ApprovalStatus;
};

interface CopawWindow extends Window {
  currentChatId?: string;
}

declare const window: CopawWindow;

const useStyles = createStyles(({ css, token }) => ({
  wrap: css`
    display: flex;
    flex-direction: column;
    gap: 10px;
  `,
  actionCard: css`
    width: 100%;
    max-width: 760px;
    border-radius: 16px;
    border: 1px solid ${token.colorBorderSecondary};
    box-shadow: 0 8px 24px rgba(31, 35, 41, 0.06);

    .ant-card-body {
      padding: 12px 16px;
    }
  `,
  header: css`
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 10px;
  `,
  title: css`
    font-weight: 600;
  `,
  desc: css`
    color: ${token.colorTextSecondary};
  `,
  actions: css`
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    flex-wrap: wrap;
  `,
  modifyBox: css`
    margin-bottom: 10px;
  `,
  modifyActions: css`
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    margin-top: 10px;
  `,
  modifyButton: css`
    color: #ad6800;
    border-color: #f3c46b;
    background: #fff7e6;

    &:hover,
    &:focus {
      color: #874d00 !important;
      border-color: #e8b339 !important;
      background: #fff1d6 !important;
    }
  `,
  cancelButton: css`
    color: #cf1322;
    border-color: #ff9c9c;
    background: #fff1f0;

    &:hover,
    &:focus {
      color: #a8071a !important;
      border-color: #ff7875 !important;
      background: #fff0f0 !important;
    }
  `,
  confirmButton: css`
    color: #fff;
    border-color: #389e0d;
    background: #52c41a;
    box-shadow: none;

    &:hover,
    &:focus {
      color: #fff !important;
      border-color: #237804 !important;
      background: #389e0d !important;
    }
  `,
}));

function getApprovalRequestId(message: IAgentScopeRuntimeMessage) {
  const content = message.content?.[0];
  const payload =
    content?.type === AgentScopeRuntimeContentType.DATA
      ? ((content as IDataContent<ApprovalRequestPayload>).data ?? undefined)
      : undefined;
  return payload?.approval_request_id || payload?.id || "";
}

function getInitialApprovalStatus(
  message: IAgentScopeRuntimeMessage,
): ApprovalStatus {
  const content = message.content?.[0];
  const payload =
    content?.type === AgentScopeRuntimeContentType.DATA
      ? ((content as IDataContent<ApprovalRequestPayload>).data ?? undefined)
      : undefined;

  switch (payload?.status) {
    case "confirmed":
    case "modified":
    case "cancelled":
      return payload.status;
    default:
      return "pending";
  }
}

function buildApprovalResponse(
  request: IAgentScopeRuntimeMessage,
  approve: boolean,
  reason?: string,
) {
  const approvalRequestId = getApprovalRequestId(request);
  return {
    type: AgentScopeRuntimeMessageType.MCP_APPROVAL_RESPONSE,
    role: AgentScopeRuntimeMessageRole.USER,
    content: [
      {
        type: AgentScopeRuntimeContentType.DATA,
        data: {
          approve,
          id: approvalRequestId,
          approval_request_id: approvalRequestId,
          reason,
        },
      },
    ],
  };
}

export default function PlanApprovalCard(props: {
  data: IAgentScopeRuntimeMessage;
}) {
  const { styles } = useStyles();
  const { t } = useTranslation();
  const { planApprovalDemoMode } = useChatRuntimeConfig();
  const inputContext = useChatAnywhereInput((value) => value);
  const [status, setStatus] = useState<ApprovalStatus>(() =>
    getInitialApprovalStatus(props.data),
  );
  const [modifyOpen, setModifyOpen] = useState(false);
  const [modifyReason, setModifyReason] = useState("");

  useEffect(() => {
    setStatus(getInitialApprovalStatus(props.data));
    setModifyOpen(false);
    setModifyReason("");
  }, [props.data]);

  useEffect(() => {
    if (status === "pending" && !planApprovalDemoMode) {
      inputContext.setLoading?.(t("chatExecution.disabledWhileExecuting"));
      inputContext.setDisabled?.(true);
      return () => {
        inputContext.setLoading?.(false);
        inputContext.setDisabled?.(false);
      };
    }

    inputContext.setLoading?.(false);
    inputContext.setDisabled?.(false);
  }, [inputContext, planApprovalDemoMode, status, t]);

  const description = useMemo(() => {
    switch (status) {
      case "confirmed":
        return t("chatApprovalRequest.confirmed");
      case "modified":
        return t("planApproval.modifySubmitted");
      case "cancelled":
        return t("chatApprovalRequest.canceled");
      default:
        return t("planApproval.pendingHint");
    }
  }, [status, t]);
  const shouldShowActionCard = status === "pending";

  const submitApproval = (approve: boolean, reason?: string) => {
    const nextStatus =
      approve ? "confirmed" : reason?.trim() ? "modified" : "cancelled";
    setStatus(nextStatus);
    if (window.currentChatId) {
      sessionApi.updateApprovalRequestStatus(
        window.currentChatId,
        getApprovalRequestId(props.data),
        nextStatus,
      );
    }
    inputContext.setLoading?.(false);
    inputContext.setDisabled?.(false);
    emit({
      type: "handleApproval",
      data: {
        input: [props.data, buildApprovalResponse(props.data, approve, reason)],
      },
    });
  };

  const handleModifySubmit = () => {
    const reason = modifyReason.trim();
    if (!reason) {
      message.error(t("planApproval.modificationReasonRequired"));
      return;
    }
    setModifyOpen(false);
    setModifyReason("");
    submitApproval(false, reason);
  };

  const isToolGenerating = [
    AgentScopeRuntimeRunStatus.Created,
    AgentScopeRuntimeRunStatus.InProgress,
  ].includes(props.data.status as AgentScopeRuntimeRunStatus);
  const toolStatusText = isToolGenerating
    ? t("planApproval.generatingCard")
    : t("planApproval.generatedCard");

  return (
    <div className={styles.wrap}>
      <Typography.Text>{toolStatusText}</Typography.Text>
      <Tool data={props.data} />
      {!planApprovalDemoMode && shouldShowActionCard ? (
        <Card className={styles.actionCard}>
          <div className={styles.header}>
            <Typography.Text className={styles.title}>
              {t("planApproval.actionsTitle")}
            </Typography.Text>
            <Typography.Text className={styles.desc}>
              {description}
            </Typography.Text>
          </div>

          {status === "pending" && modifyOpen ? (
            <div className={styles.modifyBox}>
              <Input.TextArea
                value={modifyReason}
                onChange={(event) => setModifyReason(event.target.value)}
                placeholder={t("planApproval.modifyPlaceholder")}
                rows={3}
              />
              <div className={styles.modifyActions}>
                <Button size="small" onClick={() => setModifyOpen(false)}>
                  {t("common.cancel")}
                </Button>
                <Button
                  size="small"
                  className={styles.modifyButton}
                  onClick={handleModifySubmit}
                >
                  {t("planApproval.submitModification")}
                </Button>
              </div>
            </div>
          ) : null}

          {status === "pending" ? (
            <div className={styles.actions}>
              {!modifyOpen ? (
                <Button
                  size="small"
                  className={styles.modifyButton}
                  onClick={() => setModifyOpen(true)}
                >
                  {t("planApproval.modifyPlan")}
                </Button>
              ) : null}
              <Popconfirm
                title={t("planApproval.cancelConfirmTitle")}
                description={t("planApproval.cancelConfirmDescription")}
                okText={t("planApproval.cancelPlan")}
                cancelText={t("common.cancel")}
                okButtonProps={{ danger: true }}
                onConfirm={() => submitApproval(false)}
              >
                <Button size="small" className={styles.cancelButton}>
                  {t("planApproval.cancelPlan")}
                </Button>
              </Popconfirm>
              <Button
                size="small"
                className={styles.confirmButton}
                onClick={() => submitApproval(true)}
              >
                {t("planApproval.confirmExecute")}
              </Button>
            </div>
          ) : null}
        </Card>
      ) : null}
    </div>
  );
}
