export type FlightStepStatus = "pending" | "running" | "done" | "fail";
export type FlightSessionStatus =
  | "draft"
  | "executing"
  | "finished"
  | "failed"
  | "cancelled";
export interface FlightTaskStep {
  id: string;
  task_id: number;
  string: string;
  title?: string | null;
  tool_name?: string | null;
  tool_input?: Record<string, unknown> | null;
  status: FlightStepStatus;
  detail?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
}

export interface FlightSession {
  id: string;
  chat_id: string;
  plan_approval_request_id?: string | null;
  title: string;
  goal: string;
  steps: FlightTaskStep[];
  status: FlightSessionStatus;
  current_step_index?: number | null;
  auto_advance: boolean;
  auto_replan_count?: number;
  created_at: string;
  updated_at: string;
  last_event?: string | null;
  last_error?: string | null;
}

export interface FlightStepRequest {
  task_id?: number;
  string: string;
  title?: string | null;
  tool_name?: string | null;
  tool_input?: Record<string, unknown> | null;
}

export interface CreateFlightSessionRequest {
  title: string;
  goal: string;
  steps: FlightStepRequest[];
  auto_advance?: boolean;
}

export interface CurrentCameraVqaResponse {
  question: string;
  answer: string;
}

export interface FlightTopicInfo {
  enabled: boolean;
  task_topic: string;
  agent_log_topic: string;
}

export interface FlightMediaPoint {
  lng: number;
  lat: number;
  altitude?: number | null;
  heading?: number | null;
  quality?: number | null;
  quality_desc?: string | null;
  satellites?: number | null;
  hdop?: number | null;
  timestamp?: string | null;
}

export interface FlightMediaNavigationSegment {
  bearing_deg: number;
  distance_m: number;
}

export interface FlightMediaPanelData {
  panel_enabled: boolean;
  coord_system: string;
  gps: {
    current: FlightMediaPoint | null;
    history: FlightMediaPoint[];
    history_mode: "full" | "live_only" | string;
    initialized: boolean;
    topic: string;
  };
  navigation: {
    active: boolean;
    planned_path: FlightMediaPoint[];
    origin: FlightMediaPoint | null;
    segments: FlightMediaNavigationSegment[];
    grid_size_m: number;
  };
  video: {
    mode: "placeholder" | "manual_recording" | string;
    status?: "idle" | "recording" | "stopped" | string;
    active?: boolean;
    save_dir?: string;
    video_filename?: string;
    video_path?: string;
    file_exists?: boolean;
    started_at?: string | null;
    stopped_at?: string | null;
    last_summary?: string;
    observation_key?: string;
    job_id?: string;
    stop_policy?: string;
    summary_instruction?: string;
  };
  static_map_url?: string | null;
}
