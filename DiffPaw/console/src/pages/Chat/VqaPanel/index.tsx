import { useEffect, useState } from "react";
import { Button, Input } from "antd";
import {
  CloseOutlined,
  DeleteOutlined,
  EyeOutlined,
  SendOutlined,
} from "@ant-design/icons";
import { useTranslation } from "react-i18next";
import api from "../../../api";
import styles from "./index.module.less";

const { TextArea } = Input;

const STORAGE_KEY_PREFIX = "copaw_vqa_panel_history_v1";
const HISTORY_LIMIT = 10;

type Props = {
  chatId: string | null;
  onClose?: () => void;
};

type VqaRecord = {
  id: string;
  question: string;
  answer: string;
};

function buildStorageKey(chatId: string | null) {
  return `${STORAGE_KEY_PREFIX}:${chatId || "global"}`;
}

function loadHistory(chatId: string | null): VqaRecord[] {
  if (typeof window === "undefined") {
    return [];
  }
  try {
    const raw = window.localStorage.getItem(buildStorageKey(chatId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .map((item) => {
        if (!item || typeof item !== "object") return null;
        const question = typeof item.question === "string" ? item.question.trim() : "";
        const answer = typeof item.answer === "string" ? item.answer.trim() : "";
        const id = typeof item.id === "string" ? item.id : `${Date.now()}_${Math.random()}`;
        if (!question && !answer) return null;
        return { id, question, answer };
      })
      .filter(Boolean)
      .slice(0, HISTORY_LIMIT) as VqaRecord[];
  } catch {
    return [];
  }
}

function persistHistory(chatId: string | null, history: VqaRecord[]) {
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

export default function VqaPanel({ chatId, onClose }: Props) {
  const { t, i18n } = useTranslation();
    const [question, setQuestion] = useState("");
  const [history, setHistory] = useState<VqaRecord[]>([]);
  const [asking, setAsking] = useState(false);

  useEffect(() => {
    setHistory(loadHistory(chatId));
  }, [chatId]);

  const handleAsk = async (value?: string) => {
    const nextQuestion = (value ?? question).trim();
    if (!chatId || !nextQuestion || asking) {
      return;
    }

    setAsking(true);
    try {
      const result = await api.askCurrentCameraVqa(
        chatId,
        nextQuestion,
        i18n.language,
      );
      const nextRecord: VqaRecord = {
        id: `${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
        question: result.question || nextQuestion,
        answer: result.answer || "",
      };
      const nextHistory = [nextRecord, ...history].slice(0, HISTORY_LIMIT);
      setHistory(nextHistory);
      persistHistory(chatId, nextHistory);
      setQuestion("");
    } catch (error) {
      console.error("Failed to run current-camera VQA:", error);
    } finally {
      setAsking(false);
    }
  };

  const handleDeleteHistoryItem = (id: string) => {
    const nextHistory = history.filter((item) => item.id !== id);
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
          <div className={styles.title}>
            <EyeOutlined /> {t("vqaPanel.title")}
          </div>
          <div className={styles.subtitle}>
            {t("vqaPanel.subtitle")}
          </div>
        </div>
        <button
          type="button"
          className={styles.closeButton}
          aria-label={t("vqaPanel.close")}
          onClick={onClose}
        >
          <CloseOutlined />
        </button>
      </div>

      <div className={styles.body}>
        <TextArea
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          autoSize={{ minRows: 2, maxRows: 4 }}
          placeholder={t("vqaPanel.placeholder")}
          className={styles.input}
        />
        <Button
          type="primary"
          icon={<SendOutlined />}
          onClick={() => void handleAsk()}
          disabled={!chatId || !question.trim() || asking}
          loading={asking}
          className={styles.askButton}
        >
          {t("vqaPanel.send")}
        </Button>
      </div>

      <div className={styles.historySection}>
        <div className={styles.historyHeader}>
          <div className={styles.historyTitle}>
            {t("vqaPanel.history")}
          </div>
          <button
            type="button"
            className={styles.clearButton}
            onClick={handleClearHistory}
            disabled={!history.length}
          >
            {t("vqaPanel.clearAll")}
          </button>
        </div>
        {history.length ? (
          <div className={styles.historyList}>
            {history.map((item) => (
              <div key={item.id} className={styles.historyItem}>
                <div className={styles.historyItemHeader}>
                  <button
                    type="button"
                    className={styles.reuseButton}
                    onClick={() => setQuestion(item.question)}
                  >
                    {item.question}
                  </button>
                  <button
                    type="button"
                    className={styles.deleteButton}
                    onClick={() => handleDeleteHistoryItem(item.id)}
                    aria-label={t("vqaPanel.delete")}
                  >
                    <DeleteOutlined />
                  </button>
                </div>
                <div className={styles.answer}>{item.answer || "-"}</div>
              </div>
            ))}
          </div>
        ) : (
          <div className={styles.emptyText}>
            {t("vqaPanel.noHistory")}
          </div>
        )}
      </div>
    </div>
  );
}
