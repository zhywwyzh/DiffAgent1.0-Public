import { useState, useRef, useEffect } from "react";
import { useTranslation } from "react-i18next";
import styles from "./index.module.less";

export type SessionMode = "normal" | "flight" | "coding";

interface Props {
  value: SessionMode;
  disabled?: boolean;
  onChange: (mode: SessionMode) => void;
}

const MODES: SessionMode[] = ["normal", "flight", "coding"];

export default function SessionModeToggle({ value, disabled, onChange }: Props) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [open]);

  const label = t(`chatQuickToggle.mode${value.charAt(0).toUpperCase() + value.slice(1)}`);

  return (
    <div className={styles.wrapper} ref={ref}>
      <button
        type="button"
        disabled={disabled}
        className={`${styles.btn} ${open ? styles.open : ""}`}
        onClick={() => setOpen((v) => !v)}
      >
        {label}
        <span className={styles.arrow}>▾</span>
      </button>
      {open && (
        <div className={styles.menu}>
          {MODES.map((mode) => (
            <button
              key={mode}
              type="button"
              className={`${styles.item} ${value === mode ? styles.selected : ""}`}
              onClick={() => { onChange(mode); setOpen(false); }}
            >
              {t(`chatQuickToggle.mode${mode.charAt(0).toUpperCase() + mode.slice(1)}`)}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
