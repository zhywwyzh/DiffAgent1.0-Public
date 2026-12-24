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
  destination?: string | null;
  tool_name?: string | null;
  tool_input: Record<string, unknown>;
  replan_instruction?: string | null;
  status: FlightStepStatus;
  detail?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
}

export interface FlightSession {
  id: string;
  chat_id: string;
  plan_approval_request_id?: string | null;
  original_user_query?: string | null;
  title: string;
  goal: string;
  steps: FlightTaskStep[];
  status: FlightSessionStatus;
  current_step_index?: number | null;
  auto_advance: boolean;
  auto_replan_count: number;
  language: string;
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
  protocol: string;
  task_topic: string;
  exec_task_event_topic: string;
  exec_task_outcome_topic: string;
  exec_command_status_topic: string;
  agent_log_topic: string;
  task_message_type: string;
  agent_log_message_type: string;
  agent_prompt_log_enabled: boolean;
  agent_prompt_log_file: string;
  parallel_vision: {
    active_job_count: number;
    sessions_with_jobs: Record<string, number>;
    observation_sessions: Record<string, string>;
  };
}

export interface FlightMediaPanelData {
  panel_enabled: boolean;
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
}
