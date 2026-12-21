import { Layout } from "antd";
import { useCallback, useEffect, useState } from "react";
import { Routes, Route, useLocation, useNavigate } from "react-router-dom";
import Sidebar from "../Sidebar";
import Header from "../Header";
import MediaPanel from "../../pages/Chat/MediaPanel";
import Task0CommandPanel from "../../pages/Chat/Task0CommandPanel";
import VqaPanel from "../../pages/Chat/VqaPanel";
import styles from "../index.module.less";
import Chat from "../../pages/Chat";
import ChannelsPage from "../../pages/Control/Channels";
import SessionsPage from "../../pages/Control/Sessions";
import CronJobsPage from "../../pages/Control/CronJobs";
import HeartbeatPage from "../../pages/Control/Heartbeat";
import AgentConfigPage from "../../pages/Agent/Config";
import SkillsPage from "../../pages/Agent/Skills";
import WorkspacePage from "../../pages/Agent/Workspace";
import MCPPage from "../../pages/Agent/MCP";
import ModelsPage from "../../pages/Settings/Models";
import EnvironmentsPage from "../../pages/Settings/Environments";
import TranscriptionPage from "../../pages/Settings/Transcription";
import JarvisOrb from "../../components/JarvisOrb";

interface CustomWindow extends Window {
  currentChatId?: string;
}
declare const window: CustomWindow;

const { Content } = Layout;

const pathToKey: Record<string, string> = {
  "/chat": "chat",
  "/channels": "channels",
  "/sessions": "sessions",
  "/cron-jobs": "cron-jobs",
  "/heartbeat": "heartbeat",
  "/skills": "skills",
  "/mcp": "mcp",
  "/workspace": "workspace",
  "/agents": "agents",
  "/models": "models",
  "/environments": "environments",
  "/agent-config": "agent-config",
  "/transcription": "transcription",
};

export default function MainLayout() {
  const location = useLocation();
  const navigate = useNavigate();
  const currentPath = location.pathname;
  const selectedKey = pathToKey[currentPath] || "chat";
  const [mediaPanelVisible, setMediaPanelVisible] = useState(false);
  const [task0PanelVisible, setTask0PanelVisible] = useState(false);
  const [vqaPanelVisible, setVqaPanelVisible] = useState(false);
  const [currentChatId, setCurrentChatId] = useState<string | null>(
    window.currentChatId || null
  );

  useEffect(() => {
    if (currentPath === "/") {
      navigate("/chat", { replace: true });
    }
  }, [currentPath, navigate]);

  useEffect(() => {
    const fetchConfig = async () => {
      try {
        const res = await fetch("/api/console/runtime-context");
        if (res.ok) {
          const data = await res.json();
          const enabled =
            data.enable_media_panel === true ||
            data.enable_media_panel === "true";
          setMediaPanelVisible(enabled);
        }
      } catch {
        /* config unavailable, keep panel hidden */
      }
    };
    fetchConfig();
  }, []);

  useEffect(() => {
    const handleToggle = () => {
      setMediaPanelVisible((prev) => !prev);
    };
    window.addEventListener("copaw:toggle-media-panel", handleToggle);
    return () => {
      window.removeEventListener("copaw:toggle-media-panel", handleToggle);
    };
  }, []);

  useEffect(() => {
    const handleToggle = () => {
      setTask0PanelVisible((prev) => !prev);
    };
    window.addEventListener("copaw:toggle-task0-panel", handleToggle);
    return () => {
      window.removeEventListener("copaw:toggle-task0-panel", handleToggle);
    };
  }, []);

  useEffect(() => {
    const handleToggle = () => {
      setVqaPanelVisible((prev) => !prev);
    };
    window.addEventListener("copaw:toggle-vqa-panel", handleToggle);
    return () => {
      window.removeEventListener("copaw:toggle-vqa-panel", handleToggle);
    };
  }, []);

  useEffect(() => {
    const handleSessionChange = (event: Event) => {
      const customEvent = event as CustomEvent<{ chatId: string }>;
      setCurrentChatId(customEvent.detail?.chatId || null);
    };
    window.addEventListener("copaw:chat-session-change", handleSessionChange);
    return () => {
      window.removeEventListener("copaw:chat-session-change", handleSessionChange);
    };
  }, []);

  const handleCloseMediaPanel = useCallback(() => {
    setMediaPanelVisible(false);
  }, []);

  const handleCloseTask0Panel = useCallback(() => {
    setTask0PanelVisible(false);
  }, []);

  const handleCloseVqaPanel = useCallback(() => {
    setVqaPanelVisible(false);
  }, []);

  return (
    <Layout className={styles.mainLayout}>
      <Sidebar selectedKey={selectedKey} />
      <Layout>
        <Header selectedKey={selectedKey} />
        <Content className="page-container">
          <div className="page-content">
            <Routes>
              <Route path="/chat" element={<Chat />} />
              <Route path="/channels" element={<ChannelsPage />} />
              <Route path="/sessions" element={<SessionsPage />} />
              <Route path="/cron-jobs" element={<CronJobsPage />} />
              <Route path="/heartbeat" element={<HeartbeatPage />} />
              <Route path="/skills" element={<SkillsPage />} />
              <Route path="/mcp" element={<MCPPage />} />
              <Route path="/workspace" element={<WorkspacePage />} />
              <Route path="/models" element={<ModelsPage />} />
              <Route path="/environments" element={<EnvironmentsPage />} />
              <Route path="/agent-config" element={<AgentConfigPage />} />
              <Route path="/transcription" element={<TranscriptionPage />} />
              <Route path="/" element={<Chat />} />
            </Routes>
          </div>
        </Content>
      </Layout>
      {mediaPanelVisible && (
        <MediaPanel
          chatId={currentChatId}
          onClose={handleCloseMediaPanel}
        />
      )}
      {task0PanelVisible && (
        <Task0CommandPanel
          chatId={currentChatId}
          onClose={handleCloseTask0Panel}
        />
      )}
      {vqaPanelVisible && (
        <VqaPanel
          chatId={currentChatId}
          onClose={handleCloseVqaPanel}
        />
      )}
      <JarvisOrb />
    </Layout>
  );
}
