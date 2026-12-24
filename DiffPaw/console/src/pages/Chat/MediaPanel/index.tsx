import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { Button, message } from "antd";
import { VideoCameraOutlined, CloseOutlined } from "@ant-design/icons";
import { useTranslation } from "react-i18next";
import api from "../../../api";
import { getApiToken, getApiUrl } from "../../../api/config";
import type { FlightMediaPanelData } from "../../../api/types/flight";
import styles from "./index.module.less";

type Props = {
  chatId: string | null;
  onClose?: () => void;
};

type PanelPosition = {
  x: number;
  y: number;
};

type PanelSize = {
  width: number;
  height: number;
};

const POLL_INTERVAL_MS = 1000;
const FLOAT_MARGIN_DESKTOP = 24;
const FLOAT_MARGIN_MOBILE = 16;
const MIN_PANEL_WIDTH = 260;
const MIN_PANEL_HEIGHT = 320;
const MAX_PANEL_WIDTH = 800;
const MAX_PANEL_HEIGHT = 900;
const VIDEO_PREVIEW_INTERVAL_MS = 500;

function getPanelMargin() {
  return window.innerWidth <= 768 ? FLOAT_MARGIN_MOBILE : FLOAT_MARGIN_DESKTOP;
}

function getFallbackPanelSize(): PanelSize {
  return window.innerWidth <= 768
    ? { width: 312, height: 500 }
    : { width: 360, height: 528 };
}

function clampPanelPosition(position: PanelPosition, size: PanelSize): PanelPosition {
  const margin = getPanelMargin();
  const maxX = Math.max(margin, window.innerWidth - size.width - margin);
  const maxY = Math.max(margin, window.innerHeight - size.height - margin);
  return {
    x: Math.min(Math.max(position.x, margin), maxX),
    y: Math.min(Math.max(position.y, margin), maxY),
  };
}

function buildDefaultPanelPosition(size: PanelSize): PanelPosition {
  const margin = getPanelMargin();
  return clampPanelPosition(
    {
      x: window.innerWidth - size.width - margin,
      y: window.innerHeight - size.height - margin,
    },
    size,
  );
}

type ResizeDirection = "se" | "sw" | "ne" | "nw" | "e" | "w" | "n" | "s";

function clampPanelSize(size: PanelSize): PanelSize {
  return {
    width: Math.min(Math.max(size.width, MIN_PANEL_WIDTH), MAX_PANEL_WIDTH),
    height: Math.min(Math.max(size.height, MIN_PANEL_HEIGHT), MAX_PANEL_HEIGHT),
  };
}

function formatRequestError(error: unknown, fallback: string) {
  if (error instanceof Error && error.message.trim()) {
    return error.message;
  }
  return fallback;
}

export default function MediaPanel({ chatId, onClose }: Props) {
  const { t } = useTranslation();
  const panelRef = useRef<HTMLDivElement | null>(null);
  const dragStateRef = useRef<{
    startX: number;
    startY: number;
    originX: number;
    originY: number;
  } | null>(null);
  const resizeStateRef = useRef<{
    startX: number;
    startY: number;
    originWidth: number;
    originHeight: number;
    originPosX: number;
    originPosY: number;
    direction: ResizeDirection;
  } | null>(null);
  const [videoState, setVideoState] = useState<FlightMediaPanelData["video"] | null>(null);
  const [panelPosition, setPanelPosition] = useState<PanelPosition | null>(null);
  const [panelSize, setPanelSize] = useState<PanelSize>(() => getFallbackPanelSize());
  const [isDragging, setIsDragging] = useState(false);
  const [isResizing, setIsResizing] = useState(false);
  const [videoActionLoading, setVideoActionLoading] = useState(false);
  const [videoPreviewUrl, setVideoPreviewUrl] = useState<string | null>(null);
  const [videoPreviewError, setVideoPreviewError] = useState<string>("");
  const [showVideoPath, setShowVideoPath] = useState(false);

  const isRecording = videoState?.status === "recording";

  useEffect(() => {
    const syncPosition = () => {
      setPanelSize((currentSize) => {
        const clamped = clampPanelSize(currentSize);
        setPanelPosition((currentPos) =>
          currentPos
            ? clampPanelPosition(currentPos, clamped)
            : buildDefaultPanelPosition(clamped),
        );
        return clamped;
      });
    };

    syncPosition();
    window.addEventListener("resize", syncPosition);
    return () => {
      window.removeEventListener("resize", syncPosition);
    };
  }, []);

  useEffect(() => {
    setVideoState(null);
    if (!chatId) return;

    let mounted = true;
    const fetchPanelData = async () => {
      try {
        const next = await api.getChatMediaPanel(chatId);
        if (mounted) {
          setVideoState(next.video);
        }
      } catch (error) {
        if (!mounted) return;
        console.error("Failed to fetch media panel data:", error);
      }
    };

    void fetchPanelData();
    const timer = setInterval(fetchPanelData, POLL_INTERVAL_MS);

    return () => {
      mounted = false;
      clearInterval(timer);
    };
  }, [chatId]);

  useEffect(() => {
    if (!chatId) {
      setVideoPreviewError("");
      setVideoPreviewUrl((current) => {
        if (current) URL.revokeObjectURL(current);
        return null;
      });
      return undefined;
    }

    let mounted = true;
    let timer: ReturnType<typeof setInterval> | null = null;
    let currentObjectUrl: string | null = null;

    const fetchPreview = async () => {
      const headers = new Headers();
      const token = getApiToken();
      if (token) {
        headers.set("Authorization", `Bearer ${token}`);
      }

      try {
        const response = await fetch(
          getApiUrl(`/console/current-camera-frame?ts=${Date.now()}`),
          {
            method: "GET",
            headers,
            cache: "no-store",
          },
        );
        if (!response.ok) {
          const text = await response.text().catch(() => "");
          throw new Error(text || `${response.status} ${response.statusText}`);
        }
        const blob = await response.blob();
        if (!mounted) return;
        const nextUrl = URL.createObjectURL(blob);
        setVideoPreviewError("");
        setVideoPreviewUrl((previous) => {
          if (previous) URL.revokeObjectURL(previous);
          currentObjectUrl = nextUrl;
          return nextUrl;
        });
      } catch (error) {
        if (!mounted) return;
        setVideoPreviewError(
          formatRequestError(
            error,
            t("mediaPanel.videoPreviewUnavailable", "第一视角预览暂不可用"),
          ),
        );
      }
    };

    void fetchPreview();
    timer = setInterval(() => {
      void fetchPreview();
    }, VIDEO_PREVIEW_INTERVAL_MS);

    return () => {
      mounted = false;
      if (timer) clearInterval(timer);
      if (currentObjectUrl) URL.revokeObjectURL(currentObjectUrl);
    };
  }, [chatId, t]);

  useEffect(() => {
    if (!isDragging) return undefined;

    const handlePointerMove = (event: PointerEvent) => {
      if (!dragStateRef.current) return;
      setPanelPosition(
        clampPanelPosition(
          {
            x: dragStateRef.current.originX + (event.clientX - dragStateRef.current.startX),
            y: dragStateRef.current.originY + (event.clientY - dragStateRef.current.startY),
          },
          panelSize,
        ),
      );
    };

    const stopDragging = () => {
      dragStateRef.current = null;
      setIsDragging(false);
    };

    window.addEventListener("pointermove", handlePointerMove);
    window.addEventListener("pointerup", stopDragging);
    window.addEventListener("pointercancel", stopDragging);
    return () => {
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerup", stopDragging);
      window.removeEventListener("pointercancel", stopDragging);
    };
  }, [isDragging, panelSize]);

  useEffect(() => {
    if (!isResizing) return undefined;

    const handlePointerMove = (event: PointerEvent) => {
      const state = resizeStateRef.current;
      if (!state) return;
      const dx = event.clientX - state.startX;
      const dy = event.clientY - state.startY;
      let newWidth = state.originWidth;
      let newHeight = state.originHeight;
      let newX = state.originPosX;
      let newY = state.originPosY;

      if (state.direction.includes("e")) newWidth = state.originWidth + dx;
      if (state.direction.includes("w")) {
        newWidth = state.originWidth - dx;
        newX = state.originPosX + dx;
      }
      if (state.direction.includes("s")) newHeight = state.originHeight + dy;
      if (state.direction.includes("n")) {
        newHeight = state.originHeight - dy;
        newY = state.originPosY + dy;
      }

      const clamped = clampPanelSize({ width: newWidth, height: newHeight });
      if (state.direction.includes("w")) {
        newX = state.originPosX + (state.originWidth - clamped.width);
      }
      if (state.direction.includes("n")) {
        newY = state.originPosY + (state.originHeight - clamped.height);
      }

      setPanelSize(clamped);
      setPanelPosition(clampPanelPosition({ x: newX, y: newY }, clamped));
    };

    const stopResizing = () => {
      resizeStateRef.current = null;
      setIsResizing(false);
    };

    window.addEventListener("pointermove", handlePointerMove);
    window.addEventListener("pointerup", stopResizing);
    window.addEventListener("pointercancel", stopResizing);
    return () => {
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerup", stopResizing);
      window.removeEventListener("pointercancel", stopResizing);
    };
  }, [isResizing]);

  const handleDragStart = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    const origin = panelPosition ?? buildDefaultPanelPosition(panelSize);
    dragStateRef.current = {
      startX: event.clientX,
      startY: event.clientY,
      originX: origin.x,
      originY: origin.y,
    };
    setPanelPosition(origin);
    setIsDragging(true);
    event.preventDefault();
  };

  const handleResizeStart = useCallback(
    (direction: ResizeDirection) => (event: ReactPointerEvent<HTMLDivElement>) => {
      if (event.button !== 0) return;
      event.preventDefault();
      event.stopPropagation();
      const origin = panelPosition ?? buildDefaultPanelPosition(panelSize);
      resizeStateRef.current = {
        startX: event.clientX,
        startY: event.clientY,
        originWidth: panelSize.width,
        originHeight: panelSize.height,
        originPosX: origin.x,
        originPosY: origin.y,
        direction,
      };
      setPanelPosition(origin);
      setIsResizing(true);
    },
    [panelPosition, panelSize],
  );

  const handleStartRecording = useCallback(async () => {
    if (!chatId || videoActionLoading) return;
    setVideoActionLoading(true);
    try {
      const next = await api.startChatManualRecording(chatId);
      setVideoState(next);
      message.success(t("mediaPanel.recordingStarted", "已开始录制第一视角视频"));
    } catch (error) {
      console.error("Failed to start manual recording:", error);
      message.error(
        formatRequestError(
          error,
          t("mediaPanel.recordingStartFailed", "启动视频录制失败"),
        ),
      );
    } finally {
      setVideoActionLoading(false);
    }
  }, [chatId, t, videoActionLoading]);

  const handleStopRecording = useCallback(async () => {
    if (!chatId || videoActionLoading) return;
    setVideoActionLoading(true);
    try {
      const next = await api.stopChatManualRecording(chatId);
      setVideoState(next);
      message.success(t("mediaPanel.recordingStopped", "已停止录制，视频已保存"));
    } catch (error) {
      console.error("Failed to stop manual recording:", error);
      message.error(
        formatRequestError(
          error,
          t("mediaPanel.recordingStopFailed", "停止视频录制失败"),
        ),
      );
    } finally {
      setVideoActionLoading(false);
    }
  }, [chatId, t, videoActionLoading]);

  return (
    <div
      ref={panelRef}
      className={`${styles.mediaPanel} ${panelPosition ? styles.mediaPanelReady : ""} ${isDragging ? styles.mediaPanelDragging : ""} ${isResizing ? styles.mediaPanelResizing : ""}`}
      style={
        panelPosition
          ? {
              left: `${panelPosition.x}px`,
              top: `${panelPosition.y}px`,
              width: `${panelSize.width}px`,
              height: `${panelSize.height}px`,
            }
          : {
              width: `${panelSize.width}px`,
              height: `${panelSize.height}px`,
            }
      }
    >
      <div className={styles.mediaPanelHeader} onPointerDown={handleDragStart}>
        <div className={styles.dragHandle}>
          <span className={styles.dragGrip} aria-hidden="true" />
          <span className={styles.dragTitle}>
            {t("mediaPanel.videoPlaceholder", "实时视频")}
          </span>
        </div>
        <div className={styles.headerActions}>
          <span className={styles.dragHint}>
            {t("mediaPanel.dragHint", "按住拖动")}
          </span>
          <button
            className={styles.closeButton}
            onClick={(e) => {
              e.stopPropagation();
              onClose?.();
            }}
            onPointerDown={(e) => e.stopPropagation()}
            aria-label={t("mediaPanel.close", "关闭")}
            type="button"
          >
            <CloseOutlined />
          </button>
        </div>
      </div>
      <div className={styles.mediaPanelContent}>
        <div className={styles.videoShell}>
          <div className={styles.videoViewport}>
            {videoPreviewUrl ? (
              <img
                className={styles.videoPreviewImage}
                src={videoPreviewUrl}
                alt={t("mediaPanel.videoPreview", "第一视角预览")}
              />
            ) : null}
            <div className={styles.videoStatusCard}>
              <div className={styles.videoStatusHeader}>
                <VideoCameraOutlined className={styles.videoStatusIcon} />
                <div className={styles.videoStatusMeta}>
                  <span className={styles.videoStatusTitle}>
                    {isRecording
                      ? t("mediaPanel.videoRecording", "第一视角录制中")
                      : t("mediaPanel.videoReady", "第一视角视频录制")}
                  </span>
                  <span className={styles.videoStatusSubtitle}>
                    {isRecording
                      ? t("mediaPanel.videoRecordingHint", "点击停止后写入固定路径，供后续视频问答直接读取")
                      : t("mediaPanel.videoIdleHint", "点击开始后持续录制，直到你手动停止")}
                  </span>
                </div>
              </div>

              {videoPreviewError ? (
                <div className={styles.videoPreviewError}>{videoPreviewError}</div>
              ) : null}

              <div className={styles.videoMetaGrid}>
                <span className={styles.videoMetaLine}>
                  {t("mediaPanel.videoStatus", "状态")}{" "}
                  {isRecording
                    ? t("mediaPanel.videoStatusRecording", "录制中")
                    : videoState?.file_exists
                      ? t("mediaPanel.videoStatusSaved", "已保存")
                      : t("mediaPanel.videoStatusIdle", "空闲")}
                </span>
                <span className={styles.videoMetaLine}>
                  {t("mediaPanel.videoStartedAt", "开始时间")} {videoState?.started_at || "--"}
                </span>
                <span className={styles.videoMetaLine}>
                  {t("mediaPanel.videoStoppedAt", "停止时间")} {videoState?.stopped_at || "--"}
                </span>
              </div>

              <div className={styles.videoPathToggleRow}>
                <button
                  type="button"
                  className={styles.videoPathToggleButton}
                  onClick={() => setShowVideoPath((current) => !current)}
                >
                  {showVideoPath
                    ? t("mediaPanel.hideVideoPath", "隐藏固定路径")
                    : t("mediaPanel.showVideoPath", "显示固定路径")}
                </button>
              </div>

              {showVideoPath ? (
                <div className={styles.videoPathBlock}>
                  <span className={styles.videoPathLabel}>
                    {t("mediaPanel.videoPath", "固定路径")}
                  </span>
                  <code className={styles.videoPathValue}>
                    {videoState?.video_path || "--"}
                  </code>
                </div>
              ) : null}

              <div className={styles.videoActionRow}>
                <Button
                  type="primary"
                  onClick={handleStartRecording}
                  loading={videoActionLoading && isRecording === false}
                  disabled={!chatId || isRecording}
                >
                  {t("mediaPanel.startRecording", "开始录制")}
                </Button>
                <Button
                  danger
                  onClick={handleStopRecording}
                  loading={videoActionLoading && isRecording}
                  disabled={!chatId || !isRecording}
                >
                  {t("mediaPanel.stopRecording", "停止录制")}
                </Button>
              </div>

              {videoState?.last_summary ? (
                <div className={styles.videoSummaryBlock}>
                  <span className={styles.videoPathLabel}>
                    {t("mediaPanel.videoSummary", "停止时摘要")}
                  </span>
                  <span className={styles.videoSummaryText}>{videoState.last_summary}</span>
                </div>
              ) : null}
            </div>
          </div>
        </div>
      </div>

      <div className={styles.resizeHandleN} onPointerDown={handleResizeStart("n")} />
      <div className={styles.resizeHandleS} onPointerDown={handleResizeStart("s")} />
      <div className={styles.resizeHandleE} onPointerDown={handleResizeStart("e")} />
      <div className={styles.resizeHandleW} onPointerDown={handleResizeStart("w")} />
      <div className={styles.resizeHandleNE} onPointerDown={handleResizeStart("ne")} />
      <div className={styles.resizeHandleNW} onPointerDown={handleResizeStart("nw")} />
      <div className={styles.resizeHandleSE} onPointerDown={handleResizeStart("se")} />
      <div className={styles.resizeHandleSW} onPointerDown={handleResizeStart("sw")} />
    </div>
  );
}
