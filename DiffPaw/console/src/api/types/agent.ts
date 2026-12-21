export interface AgentRequest {
  input: unknown;
  session_id?: string | null;
  user_id?: string | null;
  channel?: string | null;
  [key: string]: unknown;
}

export interface AgentsRunningConfig {
  interaction_mode: "direct" | "plan_confirm";
  plan_confirm_channels: string[];
  plan_max_steps: number;
  plan_review_enabled: boolean;
  enable_safe_reasoning: boolean;
  max_iters: number;
  max_input_length: number;
}
