import {
  CheckCircleFilled,
  ClockCircleOutlined,
  CloseCircleFilled,
  LoadingOutlined,
  PauseCircleOutlined,
  SendOutlined,
  StopOutlined,
} from "@ant-design/icons";
import { Button, Card, Empty, Space, Spin, Tag, Typography, message } from "antd";
import { useEffect, useMemo, useState } from "react";
import api from "../../../api";
import type { FlightSession, FlightTopicInfo } from "../../../api/types/flight";
import styles from "./index.module.less";

interface CopawWindow extends Window {
  currentPlanExecuting?: boolean;
}

declare const window: CopawWindow;

const POLL_INTERVAL_MS = 1200;

type Props = {
  chatId: string | null;
};

function buildStatusTag(session: FlightSession) {
  switch (session.status) {
    case "draft":
      return <Tag color="gold">Waiting Confirm</Tag>;
    case "executing":
      return <Tag color="processing">Executing</Tag>;
    case "finished":
      return <Tag color="success">Finished</Tag>;
    case "failed":
      return <Tag color="error">Failed</Tag>;
    default:
      return <Tag>Cancelled</Tag>;
  }
}

function renderStepIcon(status: FlightSession["steps"][number]["status"]) {
  switch (status) {
    case "running":
      return <LoadingOutlined className={styles.stepIcon} style={{ color: "#246eff" }} spin />;
    case "done":
      return <CheckCircleFilled className={styles.stepIcon} style={{ color: "#1f9b6d" }} />;
    case "fail":
      return <CloseCircleFilled className={styles.stepIcon} style={{ color: "#d14242" }} />;
    default:
      return <ClockCircleOutlined className={styles.stepIcon} style={{ color: "#8b8f98" }} />;
  }
}

function buildStepClassName(
  status: FlightSession["steps"][number]["status"],
) {
  const names = [styles.stepRow];
  if (status === "running") names.push(styles.stepRowRunning);
  if (status === "done") names.push(styles.stepRowDone);
  if (status === "fail") names.push(styles.stepRowFail);
  return names.join(" ");
}

export default function FlightExecutionPanel({ chatId }: Props) {
  const [session, setSession] = useState<FlightSession | null>(null);
  const [topics, setTopics] = useState<FlightTopicInfo | null>(null);
  const [loading, setLoading] = useState(false);
  const [hasLoadedOnce, setHasLoadedOnce] = useState(false);
  const [actionLoading, setActionLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let mounted = true;
    let timer: ReturnType<typeof setInterval> | null = null;
    const isTempChat = !chatId || chatId.startsWith("temp-");

    const tick = async () => {
      if (isTempChat) {
        if (mounted) {
          setSession(null);
          setError(null);
          setLoading(false);
          setHasLoadedOnce(true);
        }
        return;
      }

      try {
        if (!topics && mounted) {
          const topicInfo = await api.getTopics();
          if (mounted) setTopics(topicInfo);
        }

        if (mounted && !hasLoadedOnce) setLoading(true);
        const current = await api.getChatFlightSession(chatId);
        if (!mounted) return;
        setSession(current);
        setError(null);
        setHasLoadedOnce(true);
      } catch (err) {
        if (!mounted) return;
        setError(err instanceof Error ? err.message : "Failed to load flight session");
        setHasLoadedOnce(true);
      } finally {
        if (mounted) setLoading(false);
      }
    };

    void tick();
    if (!isTempChat) {
      timer = setInterval(() => {
        void tick();
      }, POLL_INTERVAL_MS);
    }

    return () => {
      mounted = false;
      if (timer) clearInterval(timer);
    };
  }, [chatId, topics, hasLoadedOnce]);

  const footerText = useMemo(() => {
    if (!topics) return null;
    return [
      `Task topic: ${topics.task_topic}`,
      `Agent log topic: ${topics.agent_log_topic}`,
    ].join(" | ");
  }, [topics]);

  const approveSession = async () => {
    if (!chatId) return;
    setActionLoading(true);
    try {
      const next = await api.approveChatFlightSession(chatId);
      setSession(next);
      const executing = next.status === "executing";
      window.currentPlanExecuting = executing;
      window.dispatchEvent(
        new CustomEvent("copaw:flight-execution-updated", {
          detail: { executing },
        }),
      );
      message.success("Flight session started");
    } catch (err) {
      message.error(err instanceof Error ? err.message : "Failed to start session");
    } finally {
      setActionLoading(false);
    }
  };

  const cancelSession = async () => {
    if (!chatId) return;
    setActionLoading(true);
    try {
      const next = await api.cancelChatFlightSession(chatId);
      setSession(next);
      const executing = next.status === "executing";
      window.currentPlanExecuting = executing;
      window.dispatchEvent(
        new CustomEvent("copaw:flight-execution-updated", {
          detail: { executing },
        }),
      );
      message.success("Flight session cancelled");
    } catch (err) {
      message.error(err instanceof Error ? err.message : "Failed to cancel session");
    } finally {
      setActionLoading(false);
    }
  };

  if (!chatId) return null;

  if (loading && !session && !hasLoadedOnce) {
    return (
      <div className={styles.panel}>
        <Card bordered={false}>
          <Spin />
        </Card>
      </div>
    );
  }

  if (!session) {
    return null;
  }

  return (
    <div className={styles.panel}>
      <Card bordered={false}>
        <div className={styles.header}>
          <div className={styles.meta}>
            <Typography.Text className={styles.title}>{session.title}</Typography.Text>
            <Typography.Text className={styles.goal}>Goal: {session.goal}</Typography.Text>
            {error ? (
              <Typography.Text type="danger">{error}</Typography.Text>
            ) : null}
            {footerText ? (
              <Typography.Text className={styles.topics}>{footerText}</Typography.Text>
            ) : null}
          </div>

          <div className={styles.actions}>
            <Space wrap>
              {buildStatusTag(session)}
              {session.status === "draft" ? (
                <Button
                  type="primary"
                  icon={<SendOutlined />}
                  loading={actionLoading}
                  onClick={approveSession}
                >
                  Confirm Execute
                </Button>
              ) : null}
              {session.status === "executing" || session.status === "draft" ? (
                <Button
                  icon={<StopOutlined />}
                  loading={actionLoading}
                  onClick={cancelSession}
                >
                  Cancel
                </Button>
              ) : null}
            </Space>
          </div>
        </div>

        <div className={styles.stepList}>
          {session.steps.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="No flight steps" />
          ) : null}

          {session.steps.map((step) => (
            <div
              key={step.id}
              className={buildStepClassName(step.status)}
            >
              {renderStepIcon(step.status)}
              <div className={styles.stepBody}>
                <div className={styles.stepTitleRow}>
                  <Typography.Text className={styles.stepTitle}>
                    {step.title || step.string}
                  </Typography.Text>
                  {step.status === "running" ? (
                    <Tag color="processing" icon={<PauseCircleOutlined />}>
                      running
                    </Tag>
                  ) : null}
                </div>

                <Typography.Text className={styles.stepPrompt}>
                  task_id={step.task_id}, string="{step.string}"
                </Typography.Text>

                {step.detail ? (
                  <Typography.Text className={styles.stepDetail}>
                    {step.detail}
                  </Typography.Text>
                ) : null}
              </div>
            </div>
          ))}
        </div>

        <div className={styles.footer}>
          Session ID: {session.id} | Auto advance: {session.auto_advance ? "on" : "off"}
        </div>
      </Card>
    </div>
  );
}
