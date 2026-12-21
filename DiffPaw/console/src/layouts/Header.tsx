import { Layout, Space, Select, Segmented } from "antd";
import LanguageSwitcher from "../components/LanguageSwitcher";
import { useTranslation } from "react-i18next";
import {
  FileTextOutlined,
  BookOutlined,
  QuestionCircleOutlined,
  ThunderboltOutlined,
  HomeOutlined,
  EnvironmentOutlined,
  EyeInvisibleOutlined,
  EyeOutlined,
} from "@ant-design/icons";
import { Button, Tooltip } from "@agentscope-ai/design";
import { useState, useEffect } from "react";
import styles from "./index.module.less";
import j30Image from "../assets/j30.jpg";
import {
  dispatchJarvisOrbConfig,
  JARVIS_ORB_APPEARANCE_STORAGE_KEY,
  JARVIS_ORB_CONFIG_EVENT,
  JARVIS_ORB_VISIBLE_STORAGE_KEY,
  type JarvisOrbAppearance,
  type JarvisOrbConfigDetail,
} from "../components/JarvisOrb";

const { Header: AntHeader } = Layout;
const BATTERY_VOLTAGE_MAX = 25.2;
const BATTERY_VOLTAGE_MIN = 17.3;
const BATTERY_PERCENTAGE_EXPONENT = 0.9;

// Navigation URLs
const NAV_URLS = {
  docs: "https://diffrobot.com/",
  faq: "https://diffrobot.com/",
  changelog: "https://diffrobot.com/",
} as const;

const keyToLabel: Record<string, string> = {
  chat: "nav.chat",
  channels: "nav.channels",
  sessions: "nav.sessions",
  "cron-jobs": "nav.cronJobs",
  heartbeat: "nav.heartbeat",
  skills: "nav.skills",
  mcp: "nav.mcp",
  "agent-config": "nav.agentConfig",
  workspace: "nav.workspace",
  models: "nav.models",
  environments: "nav.environments",
};

function loadJarvisOrbVisible() {
  return localStorage.getItem(JARVIS_ORB_VISIBLE_STORAGE_KEY) !== "false";
}

function loadJarvisOrbAppearance(): JarvisOrbAppearance {
  return localStorage.getItem(JARVIS_ORB_APPEARANCE_STORAGE_KEY) === "aircraft"
    ? "aircraft"
    : "jarvis";
}

interface HeaderProps {
  selectedKey: string;
}

function getBatteryPercentage(voltage: number): number {
  if (voltage >= BATTERY_VOLTAGE_MAX) {
    return 100;
  }
  if (voltage <= BATTERY_VOLTAGE_MIN) {
    return 0;
  }

  const linearRatio =
    (voltage - BATTERY_VOLTAGE_MIN) /
    (BATTERY_VOLTAGE_MAX - BATTERY_VOLTAGE_MIN);
  const percentage =
    (1 - Math.pow(1 - linearRatio, BATTERY_PERCENTAGE_EXPONENT)) * 100;

  return Math.round(percentage);
}

function formatBatteryVoltage(voltage: number): string {
  return voltage.toFixed(2).replace(/\.?0+$/, "");
}

export default function Header({ selectedKey }: HeaderProps) {
  const { t } = useTranslation();
  const [batteryVoltage, setBatteryVoltage] = useState<number | null>(null);
  const [droneModel, setDroneModel] = useState<string>("J30");
  const [navigationMode, setNavigationMode] = useState<"indoor" | "outdoor">("indoor");
  const [jarvisOrbVisible, setJarvisOrbVisible] = useState(loadJarvisOrbVisible);
  const [jarvisOrbAppearance, setJarvisOrbAppearance] =
    useState<JarvisOrbAppearance>(loadJarvisOrbAppearance);

  // 获取电池电压
  useEffect(() => {
    const fetchBatteryVoltage = async () => {
      try {
        const response = await fetch("/api/console/runtime-context");
        if (response.ok) {
          const data = await response.json();
          if (data.battery_voltage !== null && data.battery_voltage !== undefined) {
            setBatteryVoltage(data.battery_voltage);
            return;
          }
        }
        setBatteryVoltage(null);
      } catch (error) {
        setBatteryVoltage(null);
        console.error("Failed to fetch battery voltage:", error);
      }
    };

    fetchBatteryVoltage();
    // 每10秒更新一次电量
    const interval = setInterval(fetchBatteryVoltage, 10000);
    return () => clearInterval(interval);
  }, []);

  // 从 localStorage 加载导航模式
  useEffect(() => {
    const savedMode = localStorage.getItem("navigationMode");
    if (savedMode === "indoor" || savedMode === "outdoor") {
      setNavigationMode(savedMode);
    }
  }, []);

  useEffect(() => {
    const handleJarvisConfig = (event: Event) => {
      const detail = (event as CustomEvent<JarvisOrbConfigDetail>).detail;
      if (!detail) {
        return;
      }
      if (typeof detail.visible === "boolean") {
        setJarvisOrbVisible(detail.visible);
      }
      if (detail.appearance) {
        setJarvisOrbAppearance(detail.appearance);
      }
    };

    window.addEventListener(JARVIS_ORB_CONFIG_EVENT, handleJarvisConfig);
    return () => {
      window.removeEventListener(JARVIS_ORB_CONFIG_EVENT, handleJarvisConfig);
    };
  }, []);

  const handleNavClick = (url: string) => {
    if (url) {
      window.open(url, "_blank");
    }
  };
  const batteryPercentage =
    batteryVoltage !== null ? getBatteryPercentage(batteryVoltage) : null;
  const batteryVoltageText =
    batteryVoltage !== null ? formatBatteryVoltage(batteryVoltage) : null;
  const batteryTooltip =
    batteryPercentage !== null && batteryVoltageText !== null
      ? t("header.batteryTooltip", {
          percentage: batteryPercentage,
          voltage: batteryVoltageText,
        })
      : t("header.batteryLoading");

  // 根据电量百分比确定颜色
  const getBatteryColor = (percentage: number | null): string => {
    if (percentage === null) return "#52c41a";
    if (percentage < 20) return "#ff4d4f";
    if (percentage < 50) return "#faad14";
    return "#52c41a";
  };

  const batteryColor = getBatteryColor(batteryPercentage);
  const isLowBattery = batteryPercentage !== null && batteryPercentage < 20;

  return (
    <AntHeader className={styles.header}>
      <div className={styles.headerLeft}>
        <span className={styles.headerTitle}>
          {t(keyToLabel[selectedKey] || "nav.chat")}
        </span>

        {/* 无人机型号选择器 */}
        <div className={styles.droneSelector}>
          <Select
            value={droneModel}
            onChange={setDroneModel}
            style={{ width: 70 }}
            size="small"
            options={[
              { value: "J30", label: "J30" },
            ]}
          />
          <img src={j30Image} alt="J30" className={styles.droneImage} />
        </div>

        {/* 电池电量显示 */}
        <Tooltip title={batteryTooltip}>
          <div className={styles.batteryIndicator}>
            <ThunderboltOutlined
              className={isLowBattery ? styles.batteryBlink : ""}
              style={{
                fontSize: 18,
                color: batteryColor,
              }}
            />
            <span
              className={`${styles.batteryText} ${isLowBattery ? styles.batteryBlink : ""}`}
              style={{ color: batteryColor }}
            >
              {batteryPercentage !== null ? `${batteryPercentage}%` : "--%"}
            </span>
            {batteryPercentage !== null && batteryPercentage < 20 && (
              <span className={styles.batteryWarning}>
                {t("header.batteryLow")}
              </span>
            )}
          </div>
        </Tooltip>
      </div>
      <Space size="middle">
        <Tooltip title={t("header.changelog")}>
          <Button
            icon={<FileTextOutlined />}
            type="text"
            onClick={() => handleNavClick(NAV_URLS.changelog)}
          >
            {t("header.changelog")}
          </Button>
        </Tooltip>
        <Tooltip title={t("header.docs")}>
          <Button
            icon={<BookOutlined />}
            type="text"
            onClick={() => handleNavClick(NAV_URLS.docs)}
          >
            {t("header.docs")}
          </Button>
        </Tooltip>
        <Tooltip title={t("header.faq")}>
          <Button
            icon={<QuestionCircleOutlined />}
            type="text"
            onClick={() => handleNavClick(NAV_URLS.faq)}
          >
            {t("header.faq")}
          </Button>
        </Tooltip>
        <Segmented
          value={navigationMode}
          onChange={(value) => {
            setNavigationMode(value as "indoor" | "outdoor");
            localStorage.setItem("navigationMode", value as string);
          }}
          options={[
            {
              label: (
                <div style={{ padding: "0 4px" }}>
                  <HomeOutlined style={{ marginRight: 4 }} />
                  {t("header.indoor")}
                </div>
              ),
              value: "indoor",
            },
            {
              label: (
                <div style={{ padding: "0 4px" }}>
                  <EnvironmentOutlined style={{ marginRight: 4 }} />
                  {t("header.outdoor")}
                </div>
              ),
              value: "outdoor",
            },
          ]}
        />
        <div className={styles.jarvisControl}>
          <Tooltip title={jarvisOrbVisible ? "隐藏贾维斯" : "显示贾维斯"}>
            <Button
              type="text"
              icon={jarvisOrbVisible ? <EyeOutlined /> : <EyeInvisibleOutlined />}
              onClick={() => {
                const nextVisible = !jarvisOrbVisible;
                setJarvisOrbVisible(nextVisible);
                dispatchJarvisOrbConfig({ visible: nextVisible });
              }}
            >
              贾维斯
            </Button>
          </Tooltip>
          <Segmented
            size="small"
            value={jarvisOrbAppearance}
            onChange={(value) => {
              const nextAppearance = value as JarvisOrbAppearance;
              setJarvisOrbAppearance(nextAppearance);
              dispatchJarvisOrbConfig({
                appearance: nextAppearance,
                visible: true,
              });
            }}
            options={[
              {
                label: "贾维斯",
                value: "jarvis",
              },
              {
                label: (
                  <span className={styles.jarvisPlaneOption}>
                    <img src={j30Image} alt="" className={styles.jarvisPlaneIcon} />
                    J30
                  </span>
                ),
                value: "aircraft",
              },
            ]}
          />
        </div>
        <LanguageSwitcher />
      </Space>
    </AntHeader>
  );
}
