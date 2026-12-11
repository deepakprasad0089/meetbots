import type { Agent, AgentInput, GoogleMeetAuthStatus, Meeting, MeetingInput, User } from "./types";

let token: string | null = localStorage.getItem("mr.token");
let onUnauthorized: () => void = () => {};

export const setToken = (t: string | null) => {
  token = t;
  if (t) localStorage.setItem("mr.token", t);
  else localStorage.removeItem("mr.token");
};
export const hasToken = () => !!token;
export const setUnauthorizedHandler = (fn: () => void) => (onUnauthorized = fn);

export class ApiError extends Error {
  constructor(message: string, public index?: number, public status?: number) {
    super(message);
  }
}

async function raw(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const res = await fetch(`/api${path}`, { ...init, headers });
  if (!res.ok) {
    let message = res.statusText;
    let index: number | undefined;
    try {
      const body = await res.json();
      const d = body.detail;
      if (typeof d === "string") message = d;
      else if (Array.isArray(d)) message = String(d[0]?.msg ?? message).replace(/^Value error, /, "");
      else if (d?.message) {
        message = d.message;
        index = d.index;
      }
    } catch {
      /* keep statusText */
    }
    if (res.status === 401 && token && !path.startsWith("/auth/")) onUnauthorized();
    throw new ApiError(message, index, res.status);
  }
  return res;
}

const json = async <T>(path: string, init?: RequestInit) => (await raw(path, init)).json() as Promise<T>;
const body = (data: unknown) => JSON.stringify(data);

export interface SignUpInput {
  name: string;
  email: string;
  password: string;
  account_type: "person" | "organisation";
  org_name: string | null;
}

export const api = {
  signup: (b: SignUpInput) => json<{ token: string; user: User }>("/auth/signup", { method: "POST", body: body(b) }),
  login: (email: string, password: string) =>
    json<{ token: string; user: User }>("/auth/login", { method: "POST", body: body({ email, password }) }),
  logout: () => json<{ ok: boolean }>("/auth/logout", { method: "POST" }),
  me: () => json<User>("/me"),
  googleMeetAuthStatus: () => json<GoogleMeetAuthStatus>("/google-meet-auth/status"),
  startGoogleMeetAuth: () => json<GoogleMeetAuthStatus>("/google-meet-auth/login", { method: "POST" }),

  agents: () => json<Agent[]>("/agents"),
  agent: (id: number) => json<Agent>(`/agents/${id}`),
  createAgent: (b: AgentInput) => json<Agent>("/agents", { method: "POST", body: body(b) }),
  updateAgent: (id: number, b: AgentInput) => json<Agent>(`/agents/${id}`, { method: "PUT", body: body(b) }),
  deleteAgent: async (id: number) => void (await raw(`/agents/${id}`, { method: "DELETE" })),
  uploadDocument: (id: number, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return json<Agent>(`/agents/${id}/document`, { method: "POST", body: fd });
  },
  removeDocument: (id: number) => json<Agent>(`/agents/${id}/document`, { method: "DELETE" }),

  meetings: () => json<Meeting[]>("/meetings"),
  meeting: (id: number) => json<Meeting>(`/meetings/${id}`),
  schedule: (agent_id: number, items: MeetingInput[]) =>
    json<Meeting[]>("/meetings", { method: "POST", body: body({ agent_id, items }) }),
  cancel: (id: number) => json<Meeting>(`/meetings/${id}/cancel`, { method: "POST" }),
  screenshot: async (id: number) => (await raw(`/meetings/${id}/screenshot`)).blob(),
};
