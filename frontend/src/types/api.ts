export type MessageRole = "user" | "assistant";
export type AgentName = "planner" | "coder" | "reviewer";
export type StepStatus = "success" | "error";
export type ExportFormat = "ipynb" | "pdf";

export interface HealthResponse {
  status: string;
  app_name: string;
  environment: string;
  llm_provider: string;
  llm_model: string;
  llm_configured: boolean;
  sandbox_provider: string;
  sandbox_configured: boolean;
  storage_provider: string;
  database_connected: boolean | null;
  database_error: string | null;
}

export interface ModelOption {
  provider: string;
  model: string;
  label: string;
  tag: string;
  available: boolean;
}

export interface ModelsCatalogResponse {
  default_provider: string;
  default_model: string;
  models: ModelOption[];
}

export interface User {
  id: string;
  name: string;
  email: string;
  created_at: string;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  user: User;
}

export interface ProfileSummary {
  missing_columns_count: number;
  outlier_rows_count: number;
  duplicate_rows_count: number;
  strong_correlations_count: number;
}

export interface ColumnProfile {
  name: string;
  dtype: string;
  missing_count: number;
  missing_pct: number;
  unique_count: number;
  stats: {
    min?: number | string | null;
    max?: number | string | null;
    mean?: number | string | null;
    median?: number | string | null;
    std?: number | string | null;
    top_values?: Record<string, number>;
    [key: string]: unknown;
  };
  outlier_count: number;
}

export interface StrongCorrelation {
  col_a: string;
  col_b: string;
  r: number;
}

export interface DatasetProfile {
  summary: ProfileSummary;
  columns: ColumnProfile[];
  strong_correlations: StrongCorrelation[];
  sample_rows: Record<string, unknown>[];
}

export interface Dataset {
  id: string;
  session_id: string;
  filename: string;
  file_size: number;
  row_count: number;
  column_count: number;
  profile_json: DatasetProfile | null;
  uploaded_at: string;
}

export interface AgentStep {
  id: string;
  message_id: string;
  step_order: number;
  agent: AgentName;
  code: string | null;
  output_text: string | null;
  chart_path: string | null;
  chart_url: string | null;
  status: StepStatus;
  attempt: number;
  duration_ms: number;
  created_at: string;
}

export interface Message {
  id: string;
  session_id: string;
  role: MessageRole;
  content: string;
  created_at: string;
  agent_steps: AgentStep[];
}

export interface SessionSummary {
  id: string;
  title: string;
  mentor_mode: boolean;
  created_at: string;
  updated_at: string;
  dataset_filename: string | null;
  dataset_row_count: number | null;
  preview_chart_url: string | null;
}

export interface SessionDetail {
  id: string;
  title: string;
  mentor_mode: boolean;
  created_at: string;
  updated_at: string;
  datasets: Dataset[];
  messages: Message[];
}

export interface ExportRequest {
  format: ExportFormat;
  include_code: boolean;
  include_charts: boolean;
  include_mentor: boolean;
}

export interface ExportRecord {
  id: string;
  session_id: string;
  format: ExportFormat;
  file_path: string;
  download_url: string | null;
  direct_download_url?: string | null;
  created_at: string;
}

export type SSEEvent =
  | { event: "session_ack"; data: { message_id: string } }
  | { event: "planner_done"; data: { step_id: string; steps: { step_order: number; goal: string }[] } }
  | { event: "coder_running"; data: { step_order: number; attempt: number; status: "writing" | "fixing" } }
  | {
      event: "step_result";
      data: {
        step_id: string;
        step_order: number;
        code: string;
        output_text: string;
        chart_url: string | null;
        status: StepStatus;
        attempt: number;
        duration_ms: number;
      };
    }
  | { event: "reviewer_done"; data: { insight: string; verified: boolean | null; mentor_notes: string | null } }
  | { event: "error"; data: { code: string; message: string } }
  | { event: "done"; data: { message_id: string } };
