import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import StatusChip from "../components/StatusChip";
import { dayKey, fmtDay, fmtDuration, fmtTime } from "../lib/time";
import type { Meeting } from "../types";

export default function MeetingsPage() {
  const [meetings, setMeetings] = useState<Meeting[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<"upcoming" | "past">("upcoming");

  useEffect(() => {
    const load = () => api.meetings().then(setMeetings).catch((e) => setError(e.message));
    load();
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, []);

  const upcoming = (meetings ?? []).filter((m) => m.status === "scheduled" || m.status === "running");
  const past = (meetings ?? []).filter((m) => !upcoming.includes(m)).reverse();
  const shown = tab === "upcoming" ? upcoming : past;

  const groups: [string, Meeting[]][] = [];
  for (const m of shown) {
    const k = dayKey(m.start_at);
    const g = groups.find((x) => x[0] === k);
    if (g) g[1].push(m);
    else groups.push([k, [m]]);
  }

  return (
    <>
      <header className="page-head">
        <div>
          <h1>All meetings</h1>
          <p className="lede">Every meeting across your agents. They join automatically at the start time.</p>
        </div>
        <Link className="ghost btn" to="/">Go to agents</Link>
      </header>

      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "upcoming"} onClick={() => setTab("upcoming")}>Upcoming ({upcoming.length})</button>
        <button role="tab" aria-selected={tab === "past"} onClick={() => setTab("past")}>Past ({past.length})</button>
      </div>

      {error && <p className="form-error">{error}</p>}
      {meetings && shown.length === 0 && (
        <div className="empty">
          <h2>{tab === "upcoming" ? "Nothing scheduled" : "No past meetings yet"}</h2>
          <p>{tab === "upcoming" ? "Open an agent and add a Meet link and a time." : "Reports from finished meetings show up here."}</p>
        </div>
      )}

      {groups.map(([k, items]) => (
        <section key={k} className="day">
          <h2>{fmtDay(items[0].start_at)}</h2>
          <ul className="list">
            {items.map((m) => (
              <li key={m.id}>
                <Link to={`/meetings/${m.id}`} className="list-row">
                  <div className="when">
                    <strong>{fmtTime(m.start_at)}</strong>
                    <span className="muted">{fmtDuration(m.duration_minutes)}</span>
                  </div>
                  <div className="grow">
                    <strong>{m.title}</strong>
                    <span className="muted">{m.agent_name} · {m.behavior === "listen_only" ? "Listening only" : "Participating"}</span>
                  </div>
                  <StatusChip status={m.status} />
                </Link>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </>
  );
}
