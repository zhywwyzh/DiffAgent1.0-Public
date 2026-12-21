import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { Button, Radio, message } from "antd";
import { EnvironmentOutlined, VideoCameraOutlined, CloseOutlined } from "@ant-design/icons";
import { useTranslation } from "react-i18next";
import api from "../../../api";
import { getApiToken, getApiUrl } from "../../../api/config";
import type {
  FlightMediaNavigationSegment,
  FlightMediaPanelData,
  FlightMediaPoint,
} from "../../../api/types/flight";
import styles from "./index.module.less";

type MediaType = "gps" | "video";

type Props = {
  chatId: string | null;
  onClose?: () => void;
};

type LocalPoint = {
  x_m: number;
  y_m: number;
};

type ViewBounds = {
  minX: number;
  maxX: number;
  minY: number;
  maxY: number;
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
const MAP_VIEWBOX_SIZE = 100;
const MAP_PADDING_METERS = 8;
const MIN_COORD_SPAN_METERS = 20;
const FLOAT_MARGIN_DESKTOP = 24;
const FLOAT_MARGIN_MOBILE = 16;
const MIN_PANEL_WIDTH = 260;
const MIN_PANEL_HEIGHT = 320;
const MAX_PANEL_WIDTH = 800;
const MAX_PANEL_HEIGHT = 900;
const VIDEO_PREVIEW_INTERVAL_MS = 500;
const DECORATIVE_BUILDINGS = [
  { x: 10, y: 14, width: 12, height: 8, tone: "warm" },
  { x: 26, y: 18, width: 10, height: 6, tone: "cool" },
  { x: 68, y: 13, width: 14, height: 9, tone: "warm" },
  { x: 80, y: 24, width: 8, height: 6, tone: "cool" },
  { x: 12, y: 66, width: 16, height: 10, tone: "warm" },
  { x: 30, y: 74, width: 9, height: 7, tone: "cool" },
  { x: 67, y: 70, width: 13, height: 8, tone: "warm" },
  { x: 84, y: 61, width: 8, height: 12, tone: "cool" },
] as const;

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function normalizePoint(point: FlightMediaPoint | null | undefined) {
  if (!point) return null;
  if (!isFiniteNumber(point.lng) || !isFiniteNumber(point.lat)) {
    return null;
  }
  return point;
}

function buildViewBounds(points: LocalPoint[]): ViewBounds | null {
  if (points.length === 0) return null;

  let minX = points[0].x_m;
  let maxX = points[0].x_m;
  let minY = points[0].y_m;
  let maxY = points[0].y_m;

  points.forEach((point) => {
    minX = Math.min(minX, point.x_m);
    maxX = Math.max(maxX, point.x_m);
    minY = Math.min(minY, point.y_m);
    maxY = Math.max(maxY, point.y_m);
  });

  const centerX = (minX + maxX) / 2;
  const centerY = (minY + maxY) / 2;
  const span = Math.max(maxX - minX, maxY - minY, MIN_COORD_SPAN_METERS);
  const paddedSpan = span + MAP_PADDING_METERS * 2;

  return {
    minX: centerX - paddedSpan / 2,
    maxX: centerX + paddedSpan / 2,
    minY: centerY - paddedSpan / 2,
    maxY: centerY + paddedSpan / 2,
  };
}

function projectPoint(point: LocalPoint, bounds: ViewBounds) {
  const xSpan = Math.max(bounds.maxX - bounds.minX, MIN_COORD_SPAN_METERS);
  const ySpan = Math.max(bounds.maxY - bounds.minY, MIN_COORD_SPAN_METERS);
  const x = ((point.x_m - bounds.minX) / xSpan) * MAP_VIEWBOX_SIZE;
  const y = MAP_VIEWBOX_SIZE - ((point.y_m - bounds.minY) / ySpan) * MAP_VIEWBOX_SIZE;
  return {
    x,
    y,
  };
}

function buildPolyline(points: LocalPoint[], bounds: ViewBounds) {
  if (points.length < 2) return "";
  return points
    .map((point) => {
      const { x, y } = projectPoint(point, bounds);
      return `${x.toFixed(2)},${y.toFixed(2)}`;
    })
    .join(" ");
}

function buildGridCoordinates(start: number, end: number, step: number) {
  if (!Number.isFinite(start) || !Number.isFinite(end) || step <= 0) {
    return [];
  }
  const values: number[] = [];
  const min = Math.floor(start / step) * step;
  const max = Math.ceil(end / step) * step;
  for (let value = min; value <= max; value += step) {
    values.push(value);
  }
  return values;
}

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

function formatCoordinates(point: FlightMediaPoint | null) {
  if (!point) return "--, --";
  return `${point.lng.toFixed(6)}, ${point.lat.toFixed(6)}`;
}

function formatGpsStatus(
  initialized: boolean | undefined,
  t: ReturnType<typeof useTranslation>["t"],
) {
  return initialized
    ? t("mediaPanel.gpsConnected", "RTK已连接")
    : t("mediaPanel.gpsWaiting", "等待定位");
}

function formatQuality(point: FlightMediaPoint | null) {
  if (!point) return "--";
  if (typeof point.quality_desc === "string" && point.quality_desc.trim()) {
    return point.quality_desc;
  }
  if (isFiniteNumber(point.quality)) {
    return `Q${point.quality}`;
  }
  return "--";
}

function buildPointSignature(point: FlightMediaPoint) {
  return [
    point.lng.toFixed(7),
    point.lat.toFixed(7),
    point.timestamp || "",
    isFiniteNumber(point.heading) ? point.heading.toFixed(2) : "",
    isFiniteNumber(point.altitude) ? point.altitude.toFixed(2) : "",
  ].join("|");
}

function latLngToLocalMeters(
  point: FlightMediaPoint,
  origin: FlightMediaPoint,
): LocalPoint {
  const latRad = ((point.lat + origin.lat) / 2) * Math.PI / 180;
  const metersPerDegLat = 111320;
  const metersPerDegLng = 111320 * Math.cos(latRad);
  return {
    x_m: (point.lng - origin.lng) * metersPerDegLng,
    y_m: (point.lat - origin.lat) * metersPerDegLat,
  };
}

function buildPlannedLocalPath(segments: FlightMediaNavigationSegment[]): LocalPoint[] {
  if (segments.length === 0) return [];
  const points: LocalPoint[] = [{ x_m: 0, y_m: 0 }];
  let currentX = 0;
  let currentY = 0;

  segments.forEach((segment) => {
    const rad = (segment.bearing_deg * Math.PI) / 180;
    const dx = -Math.sin(rad) * segment.distance_m;
    const dy = Math.cos(rad) * segment.distance_m;
    currentX += dx;
    currentY += dy;
    points.push({
      x_m: currentX,
      y_m: currentY,
    });
  });

  return points;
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
  const liveHistoryStateRef = useRef<{
    chatId: string | null;
    mode: string;
    initialized: boolean;
    points: FlightMediaPoint[];
    seenSignatures: Set<string>;
  }>({
    chatId: null,
    mode: "full",
    initialized: false,
    points: [],
    seenSignatures: new Set<string>(),
  });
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
  const [mediaType, setMediaType] = useState<MediaType>("gps");
  const [panelData, setPanelData] = useState<FlightMediaPanelData | null>(null);
  const [panelPosition, setPanelPosition] = useState<PanelPosition | null>(null);
  const [panelSize, setPanelSize] = useState<PanelSize>(() => getFallbackPanelSize());
  const [isDragging, setIsDragging] = useState(false);
  const [isResizing, setIsResizing] = useState(false);
  const [videoActionLoading, setVideoActionLoading] = useState(false);
  const [videoPreviewUrl, setVideoPreviewUrl] = useState<string | null>(null);
  const [videoPreviewError, setVideoPreviewError] = useState<string>("");
  const [showVideoPath, setShowVideoPath] = useState(false);

  // 从 panelData 中提取 video 状态
  const videoState = panelData?.video;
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
    let mounted = true;
    let timer: ReturnType<typeof setInterval> | null = null;

    const resetLiveHistoryState = (mode: string) => {
      liveHistoryStateRef.current = {
        chatId,
        mode,
        initialized: false,
        points: [],
        seenSignatures: new Set<string>(),
      };
    };

    const buildRenderablePanelData = (
      next: FlightMediaPanelData,
    ): FlightMediaPanelData => {
      const historyMode = String(next.gps.history_mode || "full").trim().toLowerCase();
      const currentState = liveHistoryStateRef.current;
      if (currentState.chatId !== chatId || currentState.mode !== historyMode) {
        resetLiveHistoryState(historyMode);
      }

      if (historyMode !== "live_only") {
        return next;
      }

      const state = liveHistoryStateRef.current;
      const rawHistory = Array.isArray(next.gps.history) ? next.gps.history : [];

      if (!state.initialized) {
        rawHistory.forEach((point) => {
          state.seenSignatures.add(buildPointSignature(point));
        });
        state.initialized = true;
        return {
          ...next,
          gps: {
            ...next.gps,
            history: [],
          },
        };
      }

      const appendedPoints: FlightMediaPoint[] = [];
      rawHistory.forEach((point) => {
        const signature = buildPointSignature(point);
        if (state.seenSignatures.has(signature)) {
          return;
        }
        state.seenSignatures.add(signature);
        appendedPoints.push(point);
      });

      if (appendedPoints.length > 0) {
        state.points = [...state.points, ...appendedPoints];
      }

      return {
        ...next,
        gps: {
          ...next.gps,
          history: [...state.points],
        },
      };
    };

    const fetchPanelData = async () => {
      if (!chatId) {
        if (mounted) setPanelData(null);
        return;
      }

      try {
        const next = await api.getChatMediaPanel(chatId);
        if (mounted) {
          setPanelData(buildRenderablePanelData(next));
        }
      } catch (error) {
        if (!mounted) return;
        console.error("Failed to fetch media panel data:", error);
      }
    };

    resetLiveHistoryState("full");
    if (mounted) {
      setPanelData(null);
    }
    void fetchPanelData();
    if (chatId) {
      timer = setInterval(() => {
        void fetchPanelData();
      }, POLL_INTERVAL_MS);
    }

    return () => {
      mounted = false;
      if (timer) clearInterval(timer);
    };
  }, [chatId]);

  const currentPoint = useMemo(
    () => normalizePoint(panelData?.gps.current),
    [panelData],
  );

  const historyPoints = useMemo(
    () => (panelData?.gps.history || []).map(normalizePoint).filter(Boolean) as FlightMediaPoint[],
    [panelData],
  );
  const navigationOrigin = useMemo(
    () => normalizePoint(panelData?.navigation.origin),
    [panelData],
  );
  const navigationSegments = useMemo(
    () => {
      const segments = panelData?.navigation.segments || [];
      return segments;
    },
    [panelData],
  );
  const gridSizeMeters = useMemo(
    () => panelData?.navigation.grid_size_m || 10,
    [panelData],
  );
  const localOrigin = navigationOrigin || currentPoint || historyPoints[0] || null;

  const historyLocalPoints = useMemo(
    () =>
      localOrigin
        ? historyPoints.map((point) => latLngToLocalMeters(point, localOrigin))
        : [],
    [historyPoints, localOrigin],
  );
  const currentLocalPoint = useMemo(
    () => (localOrigin && currentPoint ? latLngToLocalMeters(currentPoint, localOrigin) : null),
    [currentPoint, localOrigin],
  );
  const plannedLocalPoints = useMemo(
    () => buildPlannedLocalPath(navigationSegments),
    [navigationSegments],
  );

  const mapPoints = useMemo(() => {
    const points = [...historyLocalPoints, ...plannedLocalPoints];
    if (currentLocalPoint) points.push(currentLocalPoint);
    return points;
  }, [currentLocalPoint, historyLocalPoints, plannedLocalPoints]);

  const viewBounds = useMemo(() => buildViewBounds(mapPoints), [mapPoints]);
  const historyPolyline = useMemo(
    () => (viewBounds ? buildPolyline(historyLocalPoints, viewBounds) : ""),
    [historyLocalPoints, viewBounds],
  );
  const plannedPolyline = useMemo(
    () => (viewBounds ? buildPolyline(plannedLocalPoints, viewBounds) : ""),
    [plannedLocalPoints, viewBounds],
  );
  const verticalGridLines = useMemo(
    () => (viewBounds ? buildGridCoordinates(viewBounds.minX, viewBounds.maxX, gridSizeMeters) : []),
    [gridSizeMeters, viewBounds],
  );
  const horizontalGridLines = useMemo(
    () => (viewBounds ? buildGridCoordinates(viewBounds.minY, viewBounds.maxY, gridSizeMeters) : []),
    [gridSizeMeters, viewBounds],
  );
  const currentProjected = useMemo(
    () => (viewBounds && currentLocalPoint ? projectPoint(currentLocalPoint, viewBounds) : null),
    [currentLocalPoint, viewBounds],
  );
  const hasMapSignal = mapPoints.length > 0 && viewBounds !== null;
  const staticMapUrl = panelData?.static_map_url;
  const [staticMapError, setStaticMapError] = useState(false);

  // 当静态地图URL变化时，重置错误状态
  useEffect(() => {
    setStaticMapError(false);
  }, [staticMapUrl]);

  useEffect(() => {
    if (!chatId || mediaType !== "video") {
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
  }, [chatId, mediaType, t]);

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
      setPanelData((current) =>
        current
          ? {
              ...current,
              video: next,
            }
          : null,
      );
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
      setPanelData((current) =>
        current
          ? {
              ...current,
              video: next,
            }
          : null,
      );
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
            {t("mediaPanel.floatCard", "悬浮面板")}
          </span>
          <span className={styles.rtkStatus}>
            {formatGpsStatus(panelData?.gps.initialized, t)}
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
        {mediaType === "gps" ? (
          <div className={styles.gpsMapShell}>
            <div className={styles.mapHud}>
              <span className={styles.mapHudPrimary}>
                {t("mediaPanel.coordinateSystem", "坐标系")} / WGS84
              </span>
            </div>

            <div className={styles.mapViewport}>
              {staticMapUrl && !staticMapError ? (
                // 静态地图模式：底图 + SVG叠加层
                <div className={styles.staticMapContainer}>
                  <img
                    src={staticMapUrl}
                    alt={t("mediaPanel.gpsPlaceholder", "GPS地图")}
                    className={styles.staticMapImage}
                    onError={() => setStaticMapError(true)}
                  />
                  {hasMapSignal && (
                    <svg
                      className={styles.staticMapOverlay}
                      viewBox={`0 0 ${MAP_VIEWBOX_SIZE} ${MAP_VIEWBOX_SIZE}`}
                      aria-label={t("mediaPanel.pathOverlay", "路径叠加层")}
                    >
                      {historyPolyline ? (
                        <polyline
                          className={styles.historyPath}
                          points={historyPolyline}
                        />
                      ) : null}

                      {plannedPolyline ? (
                        <polyline
                          className={styles.plannedPath}
                          points={plannedPolyline}
                        />
                      ) : null}

                      {historyLocalPoints.length === 1 && currentProjected ? (
                        <circle
                          className={styles.historyDot}
                          cx={currentProjected.x}
                          cy={currentProjected.y}
                          r="2.4"
                        />
                      ) : null}

                      {currentProjected ? (
                        isFiniteNumber(currentPoint?.heading) ? (
                          <polygon
                            className={styles.currentMarker}
                            points="0,-3.4 2.2,3 0,1.4 -2.2,3"
                            transform={`translate(${currentProjected.x}, ${currentProjected.y}) rotate(${currentPoint?.heading || 0})`}
                          />
                        ) : (
                          <circle
                            className={styles.currentMarkerDot}
                            cx={currentProjected.x}
                            cy={currentProjected.y}
                            r="3"
                          />
                        )
                      ) : null}
                    </svg>
                  )}
                </div>
              ) : hasMapSignal ? (
                <svg
                  className={styles.mapSvg}
                  viewBox={`0 0 ${MAP_VIEWBOX_SIZE} ${MAP_VIEWBOX_SIZE}`}
                  aria-label={t("mediaPanel.gpsPlaceholder", "GPS地图")}
                >
                  <g className={styles.mapMetricGrid}>
                    {verticalGridLines.map((value) => {
                      const { x } = projectPoint({ x_m: value, y_m: 0 }, viewBounds);
                      return (
                        <line
                          key={`grid-x-${value}`}
                          x1={x}
                          y1={0}
                          x2={x}
                          y2={MAP_VIEWBOX_SIZE}
                        />
                      );
                    })}
                    {horizontalGridLines.map((value) => {
                      const { y } = projectPoint({ x_m: 0, y_m: value }, viewBounds);
                      return (
                        <line
                          key={`grid-y-${value}`}
                          x1={0}
                          y1={y}
                          x2={MAP_VIEWBOX_SIZE}
                          y2={y}
                        />
                      );
                    })}
                  </g>

                  <g className={styles.mapDecorLayer}>
                    <path
                      className={styles.mapRoadPrimary}
                      d="M -8 74 C 12 60, 22 60, 35 55 S 58 45, 70 41 S 93 28, 108 18"
                    />
                    <path
                      className={styles.mapRoadPrimary}
                      d="M 8 -6 C 16 12, 20 24, 26 36 S 38 58, 52 68 S 72 84, 110 98"
                    />
                    <path
                      className={styles.mapRoadSecondary}
                      d="M -6 32 C 14 28, 32 28, 46 32 S 72 42, 108 48"
                    />
                    <path
                      className={styles.mapRoadSecondary}
                      d="M 56 -6 C 58 14, 60 30, 62 42 S 68 66, 74 106"
                    />
                    <path
                      className={styles.mapRoadLane}
                      d="M -8 74 C 12 60, 22 60, 35 55 S 58 45, 70 41 S 93 28, 108 18"
                    />
                    <path
                      className={styles.mapRoadLane}
                      d="M 8 -6 C 16 12, 20 24, 26 36 S 38 58, 52 68 S 72 84, 110 98"
                    />
                    {DECORATIVE_BUILDINGS.map((building) => (
                      <g
                        key={`${building.x}-${building.y}`}
                        className={
                          building.tone === "warm"
                            ? styles.mapBuildingWarm
                            : styles.mapBuildingCool
                        }
                        transform={`translate(${building.x}, ${building.y})`}
                      >
                        <rect rx="1.6" ry="1.6" width={building.width} height={building.height} />
                        <rect
                          className={styles.mapBuildingRoof}
                          x="1.3"
                          y="1.2"
                          width={Math.max(building.width - 2.6, 2)}
                          height={Math.max(building.height * 0.28, 1.8)}
                          rx="0.9"
                          ry="0.9"
                        />
                      </g>
                    ))}
                    <path
                      className={styles.mapPark}
                      d="M 40 8 C 52 6, 63 8, 68 16 C 72 23, 70 31, 63 35 C 54 40, 44 38, 38 30 C 34 24, 35 13, 40 8 Z"
                    />
                    <path
                      className={styles.mapPark}
                      d="M 36 70 C 46 66, 58 68, 62 77 C 66 85, 60 94, 50 95 C 38 96, 30 88, 31 79 C 31 75, 33 72, 36 70 Z"
                    />
                  </g>

                  {historyPolyline ? (
                    <polyline
                      className={styles.historyPath}
                      points={historyPolyline}
                    />
                  ) : null}

                  {plannedPolyline ? (
                    <polyline
                      className={styles.plannedPath}
                      points={plannedPolyline}
                    />
                  ) : null}

                  {historyLocalPoints.length === 1 && currentProjected ? (
                    <circle
                      className={styles.historyDot}
                      cx={currentProjected.x}
                      cy={currentProjected.y}
                      r="2.4"
                    />
                  ) : null}

                  {currentProjected ? (
                    isFiniteNumber(currentPoint?.heading) ? (
                      <polygon
                        className={styles.currentMarker}
                        points="0,-3.4 2.2,3 0,1.4 -2.2,3"
                        transform={`translate(${currentProjected.x}, ${currentProjected.y}) rotate(${currentPoint?.heading || 0})`}
                      />
                    ) : (
                      <circle
                        className={styles.currentMarkerDot}
                        cx={currentProjected.x}
                        cy={currentProjected.y}
                        r="3"
                      />
                    )
                  ) : null}
                </svg>
              ) : (
                <div className={styles.mediaPlaceholder}>
                  <EnvironmentOutlined className={styles.placeholderIcon} />
                  <span className={styles.placeholderText}>
                    {t("mediaPanel.gpsWaiting", "等待定位")}
                  </span>
                </div>
              )}
            </div>

            <div className={styles.mapInfoBar}>
              <div className={styles.mapLegend}>
                <span className={styles.legendItem}>
                  <span className={`${styles.legendSwatch} ${styles.legendHistory}`} />
                  {t("mediaPanel.historyPath", "历史轨迹")}
                </span>
                <span className={styles.legendItem}>
                  <span className={`${styles.legendSwatch} ${styles.legendPlanned}`} />
                  {t("mediaPanel.plannedPath", "规划路径")}
                </span>
              </div>

              <div className={styles.telemetryPanel}>
                <span className={styles.telemetryLine}>
                  {t("mediaPanel.quality", "定位")} {formatQuality(currentPoint)}
                </span>
                <span className={styles.telemetryLine}>
                  {t("mediaPanel.coordinates", "经纬度")} {formatCoordinates(currentPoint)}
                </span>
              </div>
            </div>
          </div>
        ) : (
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
        )}
      </div>
      <div className={styles.mediaPanelFooter}>
        <Radio.Group
          value={mediaType}
          onChange={(e) => setMediaType(e.target.value)}
          buttonStyle="solid"
          size="small"
        >
          <Radio.Button value="gps">
            <EnvironmentOutlined /> {t("mediaPanel.gps", "GPS")}
          </Radio.Button>
          <Radio.Button value="video">
            <VideoCameraOutlined /> {t("mediaPanel.video", "视频")}
          </Radio.Button>
        </Radio.Group>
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
