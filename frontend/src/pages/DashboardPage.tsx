import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import AgentDialog from "../components/AgentDialog";
import Avatar from "../components/Avatar";
import { fmtTime } from "../lib/time";
import { MODE_LABEL, type Agent, type GoogleMeetAuthStatus, type Meeting } from "../types";

const GOOGLE_AUTH_LABEL: Record<GoogleMeetAuthStatus["status"], string> = {
  unknown: "Not connected",
  starting: "Opening browser",
  authenticating: "Sign-in in progress",
  connected: "Connected",
  needs_login: "Sign-in needed",
  busy: "Browser busy",
  error: "Could not connect",
};

function nextLine(meetings: Meeting[]) {
  const live = meetings.find((m) => m.status === "running");
  if (live) return "In a meeting now";
  const up = meetings.filter((m) => m.status === "scheduled");
  if (up.length === 0) return "No meetings scheduled";
  const n = new Date(up[0].start_at);
  const day = n.toDateString() === new Date().toDateString() ? "Today" : n.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
  return `Next: ${day}, ${fmtTime(up[0].start_at)} · ${up.length} upcoming`;
}

export default function DashboardPage() {
  const nav = useNavigate();
  const [agents, setAgents] = useState<Agent[] | null>(null);
  const [meetings, setMeetings] = useState<Meeting[]>([]);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [googleAuth, setGoogleAuth] = useState<GoogleMeetAuthStatus>({
    status: "unknown",
    message: "Connect or verify the Google account used for this user's meetings.",
  });

  useEffect(() => {
    const load = () =>
      Promise.all([api.agents(), api.meetings()])
        .then(([a, m]) => {
          setAgents(a);
          setMeetings(m);
        })
        .catch((e) => setError(e.message));
    load();
    const timer = setInterval(load, 8000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    const refresh = async () => {
      let delay = 8000;
      try {
        const status = await api.googleMeetAuthStatus();
        if (!active) return;
        setGoogleAuth(status);
        if (status.status === "starting" || status.status === "authenticating") delay = 1000;
      } catch (e) {
        if (active) {
          setGoogleAuth({
            status: "error",
            message: e instanceof Error ? e.message : "Could not read Google sign-in status.",
          });
        }
      }
      if (active) timer = window.setTimeout(refresh, delay);
    };
    void refresh();
    return () => {
      active = false;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, []);

  const connectGoogle = () => {
    setGoogleAuth({ status: "starting", message: "Opening the Google sign-in browser." });
    api.startGoogleMeetAuth()
      .then(setGoogleAuth)
      .catch((e: unknown) =>
        setGoogleAuth({
          status: "error",
          message: e instanceof Error ? e.message : "Could not start Google sign-in.",
        }),
      );
  };

  const googleAuthPending = googleAuth.status === "starting" || googleAuth.status === "authenticating";

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Your agents</h1>
          <p className="lede">Each agent has its own role and instructions. Open one to give it a PDF and send it to meetings.</p>
        </div>
      </header>

      {error && <p className="form-error">{error}</p>}

      <section className="panel google-auth" aria-labelledby="google-auth-title">
        <div className="google-auth-copy">
          <div className="google-auth-heading">
            <h2 id="google-auth-title">Google Meet account</h2>
            <span className="tag" role="status" aria-live="polite">
              {GOOGLE_AUTH_LABEL[googleAuth.status]}
            </span>
          </div>
          <p>{googleAuth.message}</p>
          <p className="muted">
            Google sign-in opens a private browser view for your account. Complete the password and any MFA prompts there.
            Only the signed-in owner can view this temporary sign-in session.
          </p>
        </div>
        <button className="primary" onClick={connectGoogle} disabled={googleAuthPending}>
          {googleAuthPending ? "Waiting for Google sign-in…" : googleAuth.status === "connected" ? "Reconnect Google" : "Connect Google"}
        </button>
      </section>

      {googleAuth.status === "authenticating" && (
        <section className="panel browser-login" aria-label="Google sign-in browser">
          <iframe
            title="Google sign-in browser"
            src="/api/google-meet-auth/desktop/vnc.html?autoconnect=true&resize=scale&path=api/google-meet-auth/desktop/websockify"
          />
        </section>
      )}

      <div className="cards">
        <button className="card card-new" onClick={() => setCreating(true)}>
          <span className="plus" aria-hidden>+</span>
          <strong>New agent</strong>
          <span className="muted">Choose a type, then add its name, role and instructions</span>
        </button>

        {agents?.map((a) => {
          const mine = meetings.filter((m) => m.agent_id === a.id && (m.status === "scheduled" || m.status === "running"));
          const live = mine.find((m) => m.status === "running");
          return (
            <Link key={a.id} to={`/agents/${a.id}`} className="card">
              <Avatar mode={a.mode === "interviewer" ? "interviewer" : "business"} size={64} state={live?.live?.agent_state ?? "idle"} />
              <div className="card-body">
                <strong>{a.name}</strong>
                <span className="muted">{a.role}</span>
              </div>
              <div className="meta">
                <span className="tag">{MODE_LABEL[a.mode]}</span>
                {a.doc_name && <span className="tag">PDF added</span>}
              </div>
              <span className="card-foot">{nextLine(mine)}</span>
            </Link>
          );
        })}
      </div>

      {creating && (
        <AgentDialog
          onClose={() => setCreating(false)}
          onSaved={(a) => nav(`/agents/${a.id}`)}
        />
      )}
    </>
  );
}
