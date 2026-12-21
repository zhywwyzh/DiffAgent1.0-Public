import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from "react";
import { createPortal } from "react-dom";
import { Grip, X } from "lucide-react";
import j30Image from "../../assets/j30.jpg";
import styles from "./index.module.less";

export type JarvisOrbMode = "idle" | "thinking" | "speaking";
export type JarvisOrbAppearance = "jarvis" | "aircraft";

export const JARVIS_ORB_STATE_EVENT = "copaw:jarvis-orb-state";
export const JARVIS_ORB_CONFIG_EVENT = "copaw:jarvis-orb-config";
export const JARVIS_WINGMAN_EVENT = "copaw:jarvis-wingman";
export const JARVIS_ORB_VISIBLE_STORAGE_KEY = "copaw-jarvis-orb-visible";
export const JARVIS_ORB_APPEARANCE_STORAGE_KEY = "copaw-jarvis-orb-appearance";

type JarvisOrbStateDetail = {
  mode: JarvisOrbMode;
};

export type JarvisOrbConfigDetail = {
  visible?: boolean;
  appearance?: JarvisOrbAppearance;
};

export type JarvisWingmanPhase = "running" | "done" | "home" | "reset";

export type JarvisWingmanDetail = {
  planId: string;
  stepIndex?: number;
  phase: JarvisWingmanPhase;
};

type OrbPosition = {
  x: number;
  y: number;
};

type FlightMotion = {
  durationMs: number;
  rollDeg: number;
  liftPx: number;
};

type WingmanPosition = {
  x: number;
  y: number;
};

type WingmanTarget = {
  planId: string;
  stepIndex: number;
  side: "left" | "right";
};

type WingmanState = {
  visible: boolean;
  returningHome: boolean;
  position: WingmanPosition;
  target: WingmanTarget | null;
  durationMs: number;
  rollDeg: number;
};

type CSSVariableProperties = {
  [key: `--${string}`]: string;
};

const POSITION_STORAGE_KEY = "copaw-jarvis-orb-position";
const ORB_SIZE = 96;
const WINGMAN_SIZE = 34;
const EDGE_PADDING = 16;
const MIN_FLIGHT_DISTANCE = 170;

function clamp(value: number, min: number, max: number) {
  return Math.min(Math.max(value, min), max);
}

function getDefaultPosition(): OrbPosition {
  if (typeof window === "undefined") {
    return { x: 0, y: 88 };
  }
  return {
    x: Math.max(EDGE_PADDING, window.innerWidth - ORB_SIZE - 28),
    y: 88,
  };
}

function clampPosition(position: OrbPosition): OrbPosition {
  if (typeof window === "undefined") {
    return position;
  }
  return {
    x: clamp(position.x, EDGE_PADDING, window.innerWidth - ORB_SIZE - EDGE_PADDING),
    y: clamp(position.y, EDGE_PADDING, window.innerHeight - ORB_SIZE - EDGE_PADDING),
  };
}

function getRandomPositionAwayFrom(current: OrbPosition): OrbPosition {
  if (typeof window === "undefined") {
    return current;
  }

  const maxX = Math.max(EDGE_PADDING, window.innerWidth - ORB_SIZE - EDGE_PADDING);
  const maxY = Math.max(EDGE_PADDING, window.innerHeight - ORB_SIZE - EDGE_PADDING);
  let candidate = current;

  for (let index = 0; index < 10; index += 1) {
    candidate = {
      x: EDGE_PADDING + Math.random() * (maxX - EDGE_PADDING),
      y: EDGE_PADDING + Math.random() * (maxY - EDGE_PADDING),
    };
    const distance = Math.hypot(candidate.x - current.x, candidate.y - current.y);
    if (distance >= MIN_FLIGHT_DISTANCE) {
      return clampPosition(candidate);
    }
  }

  return clampPosition(candidate);
}

function loadPosition(): OrbPosition {
  if (typeof window === "undefined") {
    return getDefaultPosition();
  }
  try {
    const raw = window.localStorage.getItem(POSITION_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : null;
    if (
      parsed &&
      typeof parsed.x === "number" &&
      typeof parsed.y === "number"
    ) {
      return clampPosition(parsed);
    }
  } catch {
    /* ignore invalid persisted position */
  }
  return getDefaultPosition();
}

function loadVisible() {
  if (typeof window === "undefined") {
    return true;
  }
  return window.localStorage.getItem(JARVIS_ORB_VISIBLE_STORAGE_KEY) !== "false";
}

function loadAppearance(): JarvisOrbAppearance {
  if (typeof window === "undefined") {
    return "jarvis";
  }
  return window.localStorage.getItem(JARVIS_ORB_APPEARANCE_STORAGE_KEY) === "aircraft"
    ? "aircraft"
    : "jarvis";
}

function getHomeWingmanPosition(position: OrbPosition): WingmanPosition {
  return {
    x: position.x + ORB_SIZE / 2 - WINGMAN_SIZE / 2,
    y: position.y + ORB_SIZE / 2 - WINGMAN_SIZE / 2,
  };
}

function getWingmanTargetSelector(target: WingmanTarget) {
  return `[data-copaw-plan-step-index="${target.stepIndex}"]`;
}

function getWingmanTargetPosition(target: WingmanTarget): WingmanPosition | null {
  if (typeof document === "undefined") {
    return null;
  }
  const element = Array.from(
    document.querySelectorAll<HTMLElement>(getWingmanTargetSelector(target)),
  ).find((candidate) => candidate.dataset.copawPlanId === target.planId);
  if (!element) {
    return null;
  }
  const rect = element.getBoundingClientRect();
  const x =
    target.side === "left"
      ? rect.left - WINGMAN_SIZE - 10
      : rect.right + 10;
  return {
    x: clamp(x, EDGE_PADDING, window.innerWidth - WINGMAN_SIZE - EDGE_PADDING),
    y: clamp(
      rect.top + rect.height / 2 - WINGMAN_SIZE / 2,
      EDGE_PADDING,
      window.innerHeight - WINGMAN_SIZE - EDGE_PADDING,
    ),
  };
}

function getWingmanMotion(from: WingmanPosition, to: WingmanPosition) {
  const distance = Math.hypot(to.x - from.x, to.y - from.y);
  const direction = to.x >= from.x ? 1 : -1;
  return {
    durationMs: clamp(distance * 2.8 + 420, 620, 1700),
    rollDeg: direction * clamp(Math.abs(to.x - from.x) / 18, 8, 22),
  };
}

export function dispatchJarvisOrbState(mode: JarvisOrbMode) {
  window.dispatchEvent(
    new CustomEvent<JarvisOrbStateDetail>(JARVIS_ORB_STATE_EVENT, {
      detail: { mode },
    }),
  );
}

export function dispatchJarvisWingman(detail: JarvisWingmanDetail) {
  window.dispatchEvent(
    new CustomEvent<JarvisWingmanDetail>(JARVIS_WINGMAN_EVENT, {
      detail,
    }),
  );
}

export function dispatchJarvisOrbConfig(detail: JarvisOrbConfigDetail) {
  if (typeof detail.visible === "boolean") {
    window.localStorage.setItem(
      JARVIS_ORB_VISIBLE_STORAGE_KEY,
      String(detail.visible),
    );
  }
  if (detail.appearance) {
    window.localStorage.setItem(
      JARVIS_ORB_APPEARANCE_STORAGE_KEY,
      detail.appearance,
    );
  }
  window.dispatchEvent(
    new CustomEvent<JarvisOrbConfigDetail>(JARVIS_ORB_CONFIG_EVENT, {
      detail,
    }),
  );
}

export default function JarvisOrb() {
  const [mode, setMode] = useState<JarvisOrbMode>("idle");
  const [position, setPosition] = useState<OrbPosition>(() => loadPosition());
  const [visible, setVisible] = useState(() => loadVisible());
  const [appearance, setAppearance] = useState<JarvisOrbAppearance>(() =>
    loadAppearance(),
  );
  const [flightMotion, setFlightMotion] = useState<FlightMotion>({
    durationMs: 900,
    rollDeg: 0,
    liftPx: 0,
  });
  const [wingman, setWingman] = useState<WingmanState>(() => ({
    visible: false,
    returningHome: false,
    position: getHomeWingmanPosition(loadPosition()),
    target: null,
    durationMs: 800,
    rollDeg: 0,
  }));
  const [flightPulse, setFlightPulse] = useState(0);
  const [dragging, setDragging] = useState(false);
  const dragOffsetRef = useRef<OrbPosition>({ x: 0, y: 0 });
  const positionRef = useRef<OrbPosition>(position);
  const appearanceRef = useRef<JarvisOrbAppearance>(appearance);
  const draggingRef = useRef(false);
  const idleTimerRef = useRef<number | null>(null);
  const wingmanHideTimerRef = useRef<number | null>(null);

  const wrapperClassName = useMemo(
    () =>
      [
        styles.jarvisOrb,
        styles[mode],
        styles[appearance],
        appearance === "aircraft" && mode !== "idle" ? styles.inFlight : "",
        dragging ? styles.dragging : "",
      ]
        .filter(Boolean)
        .join(" "),
    [appearance, dragging, mode],
  );

  useEffect(() => {
    const handleState = (event: Event) => {
      const detail = (event as CustomEvent<JarvisOrbStateDetail>).detail;
      if (!detail?.mode) {
        return;
      }

      if (idleTimerRef.current) {
        window.clearTimeout(idleTimerRef.current);
        idleTimerRef.current = null;
      }

      if (detail.mode === "idle") {
        idleTimerRef.current = window.setTimeout(() => {
          setMode("idle");
          idleTimerRef.current = null;
        }, 700);
        return;
      }

      setMode(detail.mode);
      if (appearanceRef.current === "aircraft" && !draggingRef.current) {
        const currentPosition = positionRef.current;
        const nextPosition = getRandomPositionAwayFrom(currentPosition);
        const distance = Math.hypot(
          nextPosition.x - currentPosition.x,
          nextPosition.y - currentPosition.y,
        );
        const horizontalDirection = nextPosition.x >= currentPosition.x ? 1 : -1;
        const verticalDirection = nextPosition.y >= currentPosition.y ? 1 : -1;
        const durationMs = clamp(distance * 3.6 + 520, 900, 2200);

        positionRef.current = nextPosition;
        setFlightMotion({
          durationMs,
          rollDeg:
            horizontalDirection * clamp(Math.abs(nextPosition.x - currentPosition.x) / 18, 7, 18),
          liftPx: verticalDirection * clamp(Math.abs(nextPosition.y - currentPosition.y) / 20, 6, 18),
        });
        setFlightPulse((value) => value + 1);
        setPosition(nextPosition);
      }
      idleTimerRef.current = window.setTimeout(() => {
        setMode("idle");
        idleTimerRef.current = null;
      }, 9000);
    };

    const handleConfig = (event: Event) => {
      const detail = (event as CustomEvent<JarvisOrbConfigDetail>).detail;
      if (!detail) {
        return;
      }
      if (typeof detail.visible === "boolean") {
        setVisible(detail.visible);
      }
      if (detail.appearance) {
        appearanceRef.current = detail.appearance;
        setAppearance(detail.appearance);
      }
    };

    const handleWingman = (event: Event) => {
      const detail = (event as CustomEvent<JarvisWingmanDetail>).detail;
      if (!detail || appearanceRef.current !== "aircraft") {
        return;
      }

      if (wingmanHideTimerRef.current) {
        window.clearTimeout(wingmanHideTimerRef.current);
        wingmanHideTimerRef.current = null;
      }

      if (detail.phase === "reset") {
        setWingman((current) => ({
          ...current,
          visible: false,
          returningHome: false,
          target: null,
          position: getHomeWingmanPosition(positionRef.current),
        }));
        return;
      }

      if (detail.phase === "home") {
        setWingman((current) => {
          if (!current.visible) {
            return current;
          }
          const home = getHomeWingmanPosition(positionRef.current);
          const motion = getWingmanMotion(current.position, home);
          wingmanHideTimerRef.current = window.setTimeout(() => {
            setWingman((latest) => ({
              ...latest,
              visible: false,
              returningHome: false,
              target: null,
              position: getHomeWingmanPosition(positionRef.current),
            }));
            wingmanHideTimerRef.current = null;
          }, motion.durationMs + 140);
          return {
            visible: true,
            returningHome: true,
            position: home,
            target: null,
            ...motion,
          };
        });
        return;
      }

      if (typeof detail.stepIndex !== "number") {
        return;
      }
      const target: WingmanTarget = {
        planId: detail.planId,
        stepIndex: detail.stepIndex,
        side: detail.phase === "done" ? "right" : "left",
      };
      const targetPosition = getWingmanTargetPosition(target);
      if (!targetPosition) {
        return;
      }

      setWingman((current) => {
        const startPosition = current.visible
          ? current.position
          : getHomeWingmanPosition(positionRef.current);
        return {
          visible: true,
          returningHome: false,
          position: targetPosition,
          target,
          ...getWingmanMotion(startPosition, targetPosition),
        };
      });
    };

    window.addEventListener(JARVIS_ORB_STATE_EVENT, handleState);
    window.addEventListener(JARVIS_ORB_CONFIG_EVENT, handleConfig);
    window.addEventListener(JARVIS_WINGMAN_EVENT, handleWingman);
    return () => {
      window.removeEventListener(JARVIS_ORB_STATE_EVENT, handleState);
      window.removeEventListener(JARVIS_ORB_CONFIG_EVENT, handleConfig);
      window.removeEventListener(JARVIS_WINGMAN_EVENT, handleWingman);
      if (idleTimerRef.current) {
        window.clearTimeout(idleTimerRef.current);
      }
      if (wingmanHideTimerRef.current) {
        window.clearTimeout(wingmanHideTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    const handleResize = () => {
      setPosition((current) => clampPosition(current));
    };
    window.addEventListener("resize", handleResize);
    return () => {
      window.removeEventListener("resize", handleResize);
    };
  }, []);

  useEffect(() => {
    if (!dragging) {
      return;
    }

    const handlePointerMove = (event: PointerEvent) => {
      const nextPosition = clampPosition({
        x: event.clientX - dragOffsetRef.current.x,
        y: event.clientY - dragOffsetRef.current.y,
      });
      positionRef.current = nextPosition;
      setPosition(nextPosition);
    };

    const handlePointerUp = () => {
      setDragging(false);
      draggingRef.current = false;
      window.localStorage.setItem(
        POSITION_STORAGE_KEY,
        JSON.stringify(positionRef.current),
      );
    };

    window.addEventListener("pointermove", handlePointerMove);
    window.addEventListener("pointerup", handlePointerUp, { once: true });
    return () => {
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerup", handlePointerUp);
    };
  }, [dragging]);

  useEffect(() => {
    positionRef.current = position;
    if (!dragging) {
      window.localStorage.setItem(POSITION_STORAGE_KEY, JSON.stringify(position));
    }
  }, [dragging, position]);

  useEffect(() => {
    if (!wingman.visible || !wingman.target) {
      return;
    }

    let animationFrame = 0;
    const syncTargetPosition = () => {
      window.cancelAnimationFrame(animationFrame);
      animationFrame = window.requestAnimationFrame(() => {
        setWingman((current) => {
          if (!current.visible || !current.target) {
            return current;
          }
          const nextPosition = getWingmanTargetPosition(current.target);
          if (!nextPosition) {
            return current;
          }
          return {
            ...current,
            position: nextPosition,
            durationMs: 160,
          };
        });
      });
    };

    window.addEventListener("scroll", syncTargetPosition, true);
    window.addEventListener("resize", syncTargetPosition);
    return () => {
      window.cancelAnimationFrame(animationFrame);
      window.removeEventListener("scroll", syncTargetPosition, true);
      window.removeEventListener("resize", syncTargetPosition);
    };
  }, [wingman.target, wingman.visible]);

  useEffect(() => {
    appearanceRef.current = appearance;
  }, [appearance]);

  const handlePointerDown = useCallback(
    (event: React.PointerEvent<HTMLDivElement>) => {
      if ((event.target as HTMLElement).closest("button")) {
        return;
      }
      dragOffsetRef.current = {
        x: event.clientX - position.x,
        y: event.clientY - position.y,
      };
      draggingRef.current = true;
      setDragging(true);
    },
    [position.x, position.y],
  );

  const orbStyle: CSSProperties & CSSVariableProperties = {
    transform: `translate3d(${position.x}px, ${position.y}px, 0)`,
    transitionDuration: dragging ? "0ms" : `${flightMotion.durationMs}ms`,
    "--aircraft-roll": `${flightMotion.rollDeg}deg`,
    "--aircraft-lift": `${flightMotion.liftPx}px`,
  };

  const wingmanStyle: CSSProperties & CSSVariableProperties = {
    transform: `translate3d(${wingman.position.x}px, ${wingman.position.y}px, 0)`,
    transitionDuration: `${wingman.durationMs}ms`,
    "--wingman-roll": `${wingman.rollDeg}deg`,
  };

  if (!visible) {
    return null;
  }

  return (
    <div
      className={wrapperClassName}
      style={orbStyle}
      onPointerDown={handlePointerDown}
      role="presentation"
    >
      <button
        className={styles.dragHandle}
        type="button"
        aria-label="Drag assistant orb"
        title="Drag"
        tabIndex={-1}
      >
        <Grip size={14} strokeWidth={2} />
      </button>
      <button
        className={styles.closeButton}
        type="button"
        aria-label="Close assistant orb"
        title="Close"
        onClick={() => dispatchJarvisOrbConfig({ visible: false })}
      >
        <X size={14} strokeWidth={2.4} />
      </button>
      <div className={styles.orbShell}>
        {appearance === "aircraft" ? (
          <>
            <span
              key={`ping-${flightPulse}`}
              className={styles.aircraftPing}
            />
            <img src={j30Image} alt="J30" className={styles.aircraftImage} />
          </>
        ) : (
          <>
            <div className={styles.wave} />
            <div className={styles.waveTwo} />
            <div className={styles.core}>
              <div className={styles.coreHighlight} />
            </div>
          </>
        )}
      </div>
      {appearance === "aircraft" && wingman.visible
        ? createPortal(
            <div
              className={[
                styles.wingmanPlane,
                wingman.returningHome ? styles.wingmanReturning : "",
              ]
                .filter(Boolean)
                .join(" ")}
              style={wingmanStyle}
              aria-hidden="true"
            >
              <span className={styles.wingmanTrail} />
              <img src={j30Image} alt="" className={styles.wingmanImage} />
            </div>,
          document.body,
        )
        : null}
    </div>
  );
}
