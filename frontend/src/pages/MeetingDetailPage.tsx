import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import Avatar from "../components/Avatar";
import { Log, Preview, Stepper } from "../components/LiveView";
import StatusChip from "../components/StatusChip";
import { fmtDay, fmtDuration, fmtTime } from "../lib/time";
import type { Meeting, Report } from "../types";

const EXIT_MESSAGE: Record<string, string> = {
  call_ended: "The meeting ended and the agent left.",
  left_by_user: "You told the agent to leave.",
  max_duration: "The agent left when the scheduled time ran out.",
  not_admitted: "The host didn't let the agent in.",
  lobby_timeout: "Nobody admitted the agent before the wait limit or the scheduled end.",
  prejoin_not_found: "Couldn't find the guest join screen. The meeting may require a Google sign-in, or Meet's layout changed.",
  error: "Something unexpected went wrong. The activity log has details.",
  missed: "The server was not running at the start time, so the agent never joined.",
  server_restart: "The server restarted while the agent was in the call.",
};

type Tab = "transcript" | "notes" | "feedback";

function ReportTabs({ meeting }: { meeting: Meeting }) {
  const interviewer = meeting.agent_mode === "interviewer";
  const [tab, setTab] = useState<Tab>("transcript");
  const r: Report | null = meeting.report;
  const tabs: [Tab, string][] = [["transcript", "Transcript"], ["notes", "Meeting notes"], ...(interviewer ? [["feedback", "Candidate feedback"] as [Tab, string]] : [])];

  return (
    <section className="report">
      <div className="tabs" role="tablist">
        {tabs.map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{label}</button>
        ))}
      </div>

      {tab === "transcript" &&
        (r?.transcript.length ? (
          <ol className="transcript">
            {r.transcript.map((l, i) => (
              <li key={i}><time>{fmtTime(l.t)}</time><strong>{l.speaker}</strong><span>{l.text}</span></li>
            ))}
          </ol>
        ) : (
          <Empty title="No transcript yet" text="Transcripts appear here once audio capture is switched on for your agents." />
        ))}

      {tab === "notes" &&
        (r?.summary ? (
          <div className="notes">
            <p>{r.summary}</p>
            {r.decisions.length > 0 && <><h3>Decisions</h3><ul>{r.decisions.map((d, i) => <li key={i}>{d}</li>)}</ul></>}
            {r.action_items.length > 0 && <><h3>Action items</h3><ul>{r.action_items.map((d, i) => <li key={i}>{d}</li>)}</ul></>}
          </div>
        ) : r?.summary_status === "pending" || (!r?.summary_status && (r?.transcript.length ?? 0) > 0) ? (
          <div className="summary-generating" role="status" aria-live="polite">
            <span className="summary-spinner" aria-hidden="true" />
            <div>
              <h2>Creating meeting summary</h2>
              <p>Reading the transcript and preparing decisions and action items…</p>
            </div>
          </div>
        ) : r?.summary_status === "failed" ? (
          <Empty
            title="Summary couldn't be generated"
            text="The full transcript is still available. You can view it in the Transcript tab."
          />
        ) : (
          <Empty title="No notes yet" text="A summary, decisions and action items are written from the transcript after the meeting." />
        ))}

      {tab === "feedback" &&
        (r?.feedback ? (
          <div className="notes">
            <p>{r.feedback.overall}</p>
            {r.feedback.strengths.length > 0 && <><h3>Strengths</h3><ul>{r.feedback.strengths.map((d, i) => <li key={i}>{d}</li>)}</ul></>}
            {r.feedback.concerns.length > 0 && <><h3>Concerns</h3><ul>{r.feedback.concerns.map((d, i) => <li key={i}>{d}</li>)}</ul></>}
            {r.feedback.recommendation && <><h3>Recommendation</h3><p>{r.feedback.recommendation}</p></>}
          </div>
        ) : (
          <Empty title="No feedback yet" text="Feedback on the candidate is written from the interview transcript once the meeting ends." />
        ))}
    </section>
  );
}

const Empty = ({ title, text }: { title: string; text: string }) => (
  <div className="empty tight"><h2>{title}</h2><p>{text}</p></div>
);

function until(iso: string, now: number) {
  const min = Math.max(0, Math.round((Date.parse(iso) - now) / 60_000));
  if (min < 1) return "less than a minute";
  if (min < 60) return `${min} min`;
  if (min < 24 * 60) return `${Math.floor(min / 60)} h ${min % 60} min`;
  return `${Math.floor(min / 1440)} days`;
}

export default function MeetingDetailPage() {
  const { id } = useParams();
  const [m, setM] = useState<Meeting | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(Date.now());
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => api.meeting(+id!).then(setM).catch((e) => setError(e.message)), [id]);

  useEffect(() => {
    load();
    const timer = setInterval(() => {
      setNow(Date.now());
      load();
    }, 3000);
    return () => clearInterval(timer);
  }, [load]);

  if (!m) return <p className="muted">{error ?? "Loading…"}</p>;

  const act = async () => {
    const msg = m.status === "running" ? "Make the agent leave the meeting now?" : "Cancel this meeting?";
    if (!confirm(msg)) return;
    setBusy(true);
    try {
      setM(await api.cancel(m.id));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  };

  const finished = m.status === "completed" || m.status === "failed" || m.status === "missed";

  return (
    <>
      <header className="page-head">
        <div>
          <Link className="back" to={`/agents/${m.agent_id}`}>Back to {m.agent_name}</Link>
          <h1>{m.title}</h1>
          <p className="lede">
            {fmtDay(m.start_at)}, {fmtTime(m.start_at)} to {fmtTime(m.end_at)} ({fmtDuration(m.duration_minutes)}) with {m.agent_name}.{" "}
            {m.behavior === "listen_only" ? "Listen only · muted." : "Speak and listen."}
          </p>
        </div>
        <div className="head-actions">
          <StatusChip status={m.status} />
          {(m.status === "scheduled" || m.status === "running") && (
            <button className="ghost danger" disabled={busy} onClick={act}>
              {m.status === "running" ? "Leave meeting" : "Cancel meeting"}
            </button>
          )}
        </div>
      </header>

      {error && <p className="form-error">{error}</p>}

      {m.status === "scheduled" && (
        <section className="panel">
          <h2>Joins in {until(m.start_at, now)}</h2>
          <p className="muted">Keep the backend running. The agent opens <a href={m.meeting_url} target="_blank" rel="noreferrer">{m.meeting_url}</a> at the start time and waits for the host to admit it.</p>
          {m.specific_instructions && <><h3>Instructions for this meeting</h3><p>{m.specific_instructions}</p></>}
        </section>
      )}

      {m.status === "running" && (
        <section className="panel">
          {m.live ? (
            <>
              <div className="agent-live-status">
                <Avatar
                  mode={m.agent_mode === "interviewer" ? "interviewer" : "business"}
                  state={m.live.agent_state}
                  size={82}
                />
                <div>
                  <h2>
                    {m.live.agent_state === "speaking"
                      ? "Speaking"
                      : m.live.status !== "in_call"
                        ? "Joining the meeting"
                        : m.behavior === "listen_only"
                          ? "Listening · muted"
                          : "Listening · ready to speak"}
                  </h2>
                  <p className="muted">{m.agent_name} · {m.agent_mode === "interviewer" ? "Interviewer" : "Business Assistant"}</p>
                </div>
              </div>
              <Stepper stage={m.live.stage} failed={m.live.status === "failed"} />
              <Preview meetingId={m.id} live={m.live} />
              {(Boolean(m.live.transcript?.length) || m.live.interim_transcript) && (
                <section aria-label="Live transcript">
                  <h3>Live transcript</h3>
                  <ol className="transcript">
                    {(m.live.transcript ?? []).map((l, i) => (
                      <li key={`${l.t}-${i}`}>
                        <time>{fmtTime(l.t)}</time>
                        <strong>{l.speaker}</strong>
                        <span>{l.text}</span>
                      </li>
                    ))}
                    {m.live.interim_transcript && (
                      <li className="interim">
                        <time>{fmtTime(m.live.interim_transcript.t)}</time>
                        <strong>{m.live.interim_transcript.speaker}</strong>
                        <span>{m.live.interim_transcript.text}</span>
                      </li>
                    )}
                  </ol>
                </section>
              )}
              <Log entries={m.live.logs} />
            </>
          ) : (
            <p className="muted">Starting the agent…</p>
          )}
        </section>
      )}

      {finished && (
        <>
          {m.exit_reason && (
            <p className={`outcome ${m.status === "completed" ? "ok" : "failed"}`} role="status">
              {EXIT_MESSAGE[m.exit_reason] ?? m.exit_reason}
            </p>
          )}
          {m.status !== "missed" && <ReportTabs meeting={m} />}
          {m.log.length > 0 && (
            <details className="panel">
              <summary>Activity log</summary>
              <Log entries={m.log} />
            </details>
          )}
        </>
      )}

      {m.status === "cancelled" && <div className="empty"><h2>This meeting was cancelled</h2></div>}
    </>
  );
}
