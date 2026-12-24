import { useEffect, useMemo, useState } from "react";
import { Button, Input, message } from "antd";
import { CloseOutlined, DeleteOutlined, SendOutlined } from "@ant-design/icons";
import { useTranslation } from "react-i18next";
import api from "../../../api";
import styles from "./index.module.less";

const { TextArea } = Input;

const HISTORY_LIMIT = 12;
const STORAGE_KEY_PREFIX = "copaw_task0_command_history_v1";
const TOOL_SCHEMA = "diff_exec.tool_call/v1";
const CONTROLS = ["takeoff", "landing", "emergency-stop"];
const COMMAND_FORMAT = `${TOOL_SCHEMA} JSON / ${CONTROLS.join(" / ")}`;

type Props = {
  chatId: string | null;
  onClose?: () => void;
};

function buildStorageKey(chatId: string | null) {
  return `${STORAGE_KEY_PREFIX}:${chatId || "global"}`;
}

function loadHistory(chatId: string | null): string[] {
  if (typeof window === "undefined") {
    return [];
  }
  try {
    const raw = window.localStorage.getItem(buildStorageKey(chatId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .map((item) => (typeof item === "string" ? item.trim() : ""))
      .filter(Boolean)
      .slice(0, HISTORY_LIMIT);
  } catch {
    return [];
  }
}

function persistHistory(chatId: string | null, history: string[]) {
  if (typeof window === "undefined") {
    return;
  }
  try {
    window.localStorage.setItem(
      buildStorageKey(chatId),
      JSON.stringify(history.slice(0, HISTORY_LIMIT)),
    );
  } catch {
    /* ignore localStorage write failures */
  }
}

function upsertHistory(history: string[], command: string) {
  const normalized = command.trim();
  if (!normalized) return history;
  return [normalized, ...history.filter((item) => item !== normalized)].slice(
    0,
    HISTORY_LIMIT,
  );
}

function buildSessionTitle(command: string) {
  const trimmed = command.trim();
  return trimmed.length <= 40 ? trimmed : `${trimmed.slice(0, 40).trim()}...`;
}

function isExecEnvelope(command: string) {
  try {
    return JSON.parse(command)?.schema === TOOL_SCHEMA;
  } catch {
    return false;
  }
}

function deleteHistoryItem(history: string[], command: string) {
  return history.filter((item) => item !== command);
}

export default function Task0CommandPanel({ chatId, onClose }: Props) {
  const { t } = useTranslation();
  const [command, setCommand] = useState("");
  const [history, setHistory] = useState<string[]>([]);
  const [sending, setSending] = useState(false);

  useEffect(() => {
    setHistory(loadHistory(chatId));
  }, [chatId]);

  const canSend = useMemo(
    () => Boolean(chatId && command.trim()) && !sending,
    [chatId, command, sending],
  );

  const handleSend = async (value?: string) => {
    const nextCommand = (value ?? command).trim();
    if (!chatId || !nextCommand || sending) {
      return;
    }

    const control = CONTROLS.find((name) => name === nextCommand);
    if (!control && !isExecEnvelope(nextCommand)) {
      message.error(COMMAND_FORMAT);
      return;
    }

    const nextHistory = upsertHistory(history, nextCommand);
    setHistory(nextHistory);
    persistHistory(chatId, nextHistory);
    setCommand("");
    setSending(true);

    try {
      await api.createChatFlightSession(chatId, {
        title: buildSessionTitle(nextCommand),
        goal: nextCommand,
        steps: [
          {
            task_id: 0,
            // Keep v1 envelopes intact for the backend's tool and argument checks.
            string: nextCommand,
            title: nextCommand,
            tool_name: control,
            tool_input: {},
          },
        ],
        auto_advance: true,
      });
      const session = await api.approveChatFlightSession(chatId);
      if (session.status === "failed" || session.status === "cancelled") {
        message.error(
          session.last_error ||
            session.steps.find((step) => step.status === "fail")?.detail ||
            session.status,
        );
        return;
      }
      window.dispatchEvent(
        new CustomEvent("copaw:flight-execution-updated", {
          detail: { executing: session.status === "executing" },
        }),
      );
    } catch (error) {
      message.error(error instanceof Error ? error.message : String(error));
    } finally {
      setSending(false);
    }
  };

  const handleDeleteHistoryItem = (value: string) => {
    const nextHistory = deleteHistoryItem(history, value);
    setHistory(nextHistory);
    persistHistory(chatId, nextHistory);
  };

  const handleClearHistory = () => {
    setHistory([]);
    persistHistory(chatId, []);
  };

  return (
    <div className={styles.panel}>
      <div className={styles.header}>
        <div className={styles.headerMeta}>
          <div className={styles.title}>{t("task0Panel.title")}</div>
          <div className={styles.subtitle}>
            {t("task0Panel.subtitle")}
          </div>
        </div>
        <button
          type="button"
          className={styles.closeButton}
          aria-label={t("task0Panel.close")}
          onClick={onClose}
        >
          <CloseOutlined />
        </button>
      </div>

      <div className={styles.body}>
        <TextArea
          value={command}
          onChange={(event) => setCommand(event.target.value)}
          autoSize={{ minRows: 2, maxRows: 5 }}
          placeholder={COMMAND_FORMAT}
          className={styles.input}
        />
        <Button
          type="primary"
          icon={<SendOutlined />}
          onClick={() => void handleSend()}
          disabled={!canSend}
          loading={sending}
          className={styles.sendButton}
        >
          {t("task0Panel.send")}
        </Button>
      </div>

      <div className={styles.historySection}>
        <div className={styles.historyHeader}>
          <div className={styles.historyTitle}>
            {t("task0Panel.history")}
          </div>
          <button
            type="button"
            className={styles.clearButton}
            onClick={handleClearHistory}
            disabled={!history.length}
          >
            {t("task0Panel.clearAll")}
          </button>
        </div>
        {history.length ? (
          <div className={styles.historyList}>
            {history.map((item) => (
              <button
                key={item}
                type="button"
                className={styles.historyItem}
                onClick={() => setCommand(item)}
                title={item}
              >
                <span className={styles.historyText}>{item}</span>
                <span className={styles.historyActions}>
                  <span
                    className={styles.historySend}
                    onClick={(event) => {
                      event.stopPropagation();
                      void handleSend(item);
                    }}
                  >
                    {t("task0Panel.quickSend")}
                  </span>
                  <span
                    className={styles.historyDelete}
                    onClick={(event) => {
                      event.stopPropagation();
                      handleDeleteHistoryItem(item);
                    }}
                    aria-label={t("task0Panel.delete")}
                  >
                    <DeleteOutlined />
                  </span>
                </span>
              </button>
            ))}
          </div>
        ) : (
          <div className={styles.emptyText}>
            {t("task0Panel.noHistory")}
          </div>
        )}
      </div>
    </div>
  );
}
