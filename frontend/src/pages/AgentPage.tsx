import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../api";
import AgentDialog from "../components/AgentDialog";
import Avatar from "../components/Avatar";
import MeetingComposer from "../components/MeetingComposer";
import StatusChip from "../components/StatusChip";
import { fmtDuration, fmtTime } from "../lib/time";
import { MODE_INFO } from "../lib/modes";
import { MODE_LABEL, type Agent, type Meeting } from "../types";

const dayLabel = (iso: string) =>
  new Date(iso).toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });

export default function AgentPage() {
  const { id } = useParams();
  const agentId = +id!;
  const nav = useNavigate();
  const fileRef = useRef<HTMLInputElement>(null);

  const [agent, setAgent] = useState<Agent | null>(null);
  const [meetings, setMeetings] = useState<Meeting[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadMeetings = useCallback(
    () => api.meetings().then((m) => { setMeetings(m); setLoaded(true); }).catch((e) => setError(e.message)),
    [],
  );

  useEffect(() => {
    api.agent(agentId).then(setAgent).catch((e) => setError(e.message));
    loadMeetings();
    const timer = setInterval(loadMeetings, 5000);
    return () => clearInterval(timer);
  }, [agentId, loadMeetings]);

  const mine = meetings.filter((m) => m.agent_id === agentId);
  const upcoming = mine.filter((m) => m.status === "scheduled" || m.status === "running");
  const past = mine.filter((m) => !upcoming.includes(m)).reverse();
  const allActive = meetings.filter((m) => m.status === "scheduled" || m.status === "running");

  useEffect(() => {
    if (loaded && upcoming.length === 0 && past.length === 0) setAdding(true);
    // open the composer once for an agent with no meetings yet
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loaded]);

  const upload = async (file?: File) => {
    if (!file || !agent) return;
    setUploading(true);
    setError(null);
    try {
      setAgent(await api.uploadDocument(agent.id, file));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Upload failed");
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  if (!agent) return <p className="muted">{error ?? "Loading…"}</p>;
  const info = MODE_INFO[agent.mode];

  return (
    <>
      <Link className="back" to="/">All agents</Link>
      <header className="agent-head">
        <Avatar
          mode={agent.mode === "interviewer" ? "interviewer" : "business"}
          size={88}
          state={mine.find((m) => m.status === "running")?.live?.agent_state ?? "idle"}
        />
        <div className="agent-id">
          <h1>{agent.name}</h1>
          <p className="muted">{agent.role}</p>
          <div className="meta">
            <span className="tag">{MODE_LABEL[agent.mode]}</span>
          </div>
        </div>
        <button className="ghost" onClick={() => setEditing(true)}>Edit agent</button>
      </header>
      {agent.instructions && <p className="instructions">{agent.instructions}</p>}

      {error && <p className="form-error" role="alert">{error}</p>}

      <section className="block">
        <div className="section-head"><h2>{info.doc}</h2></div>
        <div className="doc-card">
          {agent.doc_name ? (
            <>
              <div>
                <strong>{agent.doc_name}</strong>
                <span className="muted">
                  {agent.doc_indexed
                    ? ` · ${agent.doc_chars.toLocaleString()} characters indexed for RAG`
                    : " · Replace this older PDF to build its semantic RAG index."}
                </span>
              </div>
              <div className="doc-actions">
                <button className="link" onClick={() => fileRef.current?.click()} disabled={uploading}>Replace</button>
                <button className="link" onClick={async () => setAgent(await api.removeDocument(agent.id))}>Remove</button>
              </div>
            </>
          ) : (
            <>
              <span className="muted">{info.docHelp}</span>
              <button className="ghost" onClick={() => fileRef.current?.click()} disabled={uploading}>
                {uploading ? "Indexing PDF…" : "Add PDF"}
              </button>
            </>
          )}
          <input ref={fileRef} type="file" accept="application/pdf,.pdf" hidden onChange={(e) => upload(e.target.files?.[0])} />
        </div>
      </section>

      <section className="block">
        <div className="section-head">
          <h2>Meetings</h2>
          {!adding && agent.mode !== "general" && <button className="primary" onClick={() => setAdding(true)}>Add meeting links</button>}
        </div>

        {agent.mode === "general" && <p className="muted">Expert mode is coming soon. This saved agent cannot join meetings yet.</p>}

        {adding && agent.mode !== "general" && (
          <MeetingComposer
            agent={agent}
            existing={allActive}
            onDone={() => { setAdding(false); loadMeetings(); }}
            onCancel={() => setAdding(false)}
          />
        )}

        {upcoming.length > 0 && (
          <ul className="list">
            {upcoming.map((m) => <MeetingRow key={m.id} m={m} />)}
          </ul>
        )}
        {loaded && upcoming.length === 0 && !adding && <p className="muted">No upcoming meetings for {agent.name}.</p>}

        {past.length > 0 && (
          <>
            <h3 className="subhead">Past</h3>
            <ul className="list">{past.map((m) => <MeetingRow key={m.id} m={m} />)}</ul>
          </>
        )}
      </section>

      {editing && (
        <AgentDialog
          agent={agent}
          onClose={() => setEditing(false)}
          onSaved={(a) => { setAgent(a); setEditing(false); }}
          onDeleted={() => nav("/")}
        />
      )}
    </>
  );
}

function MeetingRow({ m }: { m: Meeting }) {
  return (
    <li>
      <Link to={`/meetings/${m.id}`} className="list-row">
        <div className="when wide">
          <strong>{dayLabel(m.start_at)}</strong>
          <span className="muted">{fmtTime(m.start_at)} · {fmtDuration(m.duration_minutes)}</span>
        </div>
        <div className="grow">
          <strong>{m.title}</strong>
          <span className="muted">{m.behavior === "listen_only" ? "Listen only · muted" : "Speak & listen"}</span>
        </div>
        <StatusChip status={m.status} />
      </Link>
    </li>
  );
}
