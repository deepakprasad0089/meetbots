export type AccountType = "person" | "organisation";
export type AgentMode = "interviewer" | "business" | "general"; // general is legacy and disabled
export type AgentAvatarMode = "interviewer" | "business";
export type AgentVisualState = "idle" | "listening" | "speaking";
export type Behavior = "active" | "listen_only";
export type MeetingStatus = "scheduled" | "running" | "completed" | "failed" | "missed" | "cancelled";
export type LiveStatus = "queued" | "launching" | "joining" | "lobby" | "in_call" | "ended" | "failed";
export type GoogleMeetAuthState = "unknown" | "starting" | "authenticating" | "connected" | "needs_login" | "busy" | "error";

export interface GoogleMeetAuthStatus {
  status: GoogleMeetAuthState;
  message: string;
}

export interface User {
  id: number;
  name: string;
  email: string;
  account_type: AccountType;
  org_name: string | null;
}

export interface Agent {
  id: number;
  name: string;
  mode: AgentMode;
  role: string;
  instructions: string;
  doc_name: string | null;
  doc_chars: number;
  doc_indexed: boolean;
  created_at: string;
}

export interface AgentInput {
  name: string;
  mode: Exclude<AgentMode, "general">;
  role: string;
  instructions: string;
}

export interface LogEntry {
  t: string;
  msg: string;
  level: "info" | "warn" | "error";
}

export interface TranscriptEntry {
  meeting_id?: number | string | null;
  t: string;
  speaker: string;
  text: string;
  is_final?: boolean;
}

export interface LiveSession {
  id: string;
  meeting_id?: number | null;
  status: LiveStatus;
  stage: number;
  exit_reason: string | null;
  logs: LogEntry[];
  transcript?: TranscriptEntry[];
  interim_transcript?: TranscriptEntry | null;
  has_screenshot: boolean;
  agent_state: AgentVisualState;
}

export interface Report {
  transcript: { t: string; speaker: string; text: string }[];
  summary: string | null;
  decisions: string[];
  action_items: string[];
  feedback: { overall: string; strengths: string[]; concerns: string[]; recommendation: string | null } | null;
  summary_status?: "pending" | "ready" | "failed" | "empty";
  summary_error?: string;
}

export interface Meeting {
  id: number;
  agent_id: number;
  agent_name: string;
  agent_mode: AgentMode;
  title: string;
  meeting_url: string;
  start_at: string;
  end_at: string;
  duration_minutes: number;
  specific_instructions: string;
  behavior: Behavior;
  status: MeetingStatus;
  exit_reason: string | null;
  log: LogEntry[];
  live: LiveSession | null;
  report: Report | null;
}

export interface MeetingInput {
  title: string;
  meeting_url: string;
  start_at: string;
  duration_minutes: number;
  specific_instructions: string;
  behavior: Behavior;
}

export const MODE_LABEL: Record<AgentMode, string> = {
  interviewer: "Interviewer",
  business: "Business Assistant",
  general: "Expert · Coming soon",
};
