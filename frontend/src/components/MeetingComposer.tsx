import { useMemo, useState } from "react";
import { api, ApiError } from "../api";
import { fmtTime, localMs, MEET_RE, nextSlot, overlaps, toDateInput, toTimeInput } from "../lib/time";
import type { Agent, Behavior, Meeting } from "../types";

interface Row {
  key: number;
  title: string;
  url: string;
  date: string;
  time: string;
  duration: number;
  instructions: string;
  showInstructions: boolean;
  behavior: Behavior;
}

let keySeq = 1;
const newRow = (start: Date, duration = 30): Row => ({
  key: keySeq++, title: "", url: "", date: toDateInput(start), time: toTimeInput(start),
  duration, instructions: "", showInstructions: false, behavior: "active",
});

const span = (r: Row) => {
  const start = localMs(r.date, r.time);
  return { start, end: start + r.duration * 60_000 };
};

const shortWhen = (iso: string) =>
  `${new Date(iso).toLocaleDateString([], { day: "numeric", month: "short" })} ${fmtTime(iso)}`;

interface Props {
  agent: Agent;
  /** Every scheduled or running meeting across all of the user's agents. */
  existing: Meeting[];
  onDone: () => void;
  onCancel: () => void;
}

export default function MeetingComposer({ agent, existing, onDone, onCancel }: Props) {
  const [rows, setRows] = useState<Row[]>(() => [newRow(nextSlot())]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ index?: number; message: string } | null>(null);

  const issues = useMemo(
    () =>
      rows.map((r, i) => {
        const s = span(r);
        if (Number.isNaN(s.start)) return "Pick a date and start time";
        if (s.end <= Date.now()) return "This time has already passed";
        for (let j = 0; j < rows.length; j++) {
          if (j !== i && overlaps(s, span(rows[j]))) return `Overlaps with meeting ${j + 1} in this list`;
        }
        const clash = existing.find((m) => overlaps(s, { start: Date.parse(m.start_at), end: Date.parse(m.end_at) }));
        if (clash) return `Overlaps with “${clash.title}” (${clash.agent_name}) on ${shortWhen(clash.start_at)}`;
        return null;
      }),
    [rows, existing],
  );

  const urlBad = rows.map((r) => r.url.trim() !== "" && !MEET_RE.test(r.url.trim()));
  const needsBusinessPdf = agent.mode === "business" && !agent.doc_name;
  const ready = !needsBusinessPdf && rows.every((r, i) => MEET_RE.test(r.url.trim()) && !issues[i] && r.duration >= 5 && r.duration <= 240);

  const patch = (key: number, p: Partial<Row>) => {
    setError(null);
    setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...p } : r)));
  };

  const addRow = () => {
    const last = rows[rows.length - 1];
    const end = new Date(span(last).end);
    setRows([...rows, newRow(Number.isNaN(end.getTime()) ? nextSlot() : end, last.duration)]);
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.schedule(
        agent.id,
        rows.map((r) => ({
          title: r.title.trim(), meeting_url: r.url.trim(), start_at: new Date(span(r).start).toISOString(),
          duration_minutes: r.duration, specific_instructions: r.instructions,
          behavior: r.behavior,
        })),
      );
      onDone();
    } catch (err) {
      if (err instanceof ApiError) setError({ index: err.index, message: err.message });
      else setError({ message: "Something went wrong" });
      setBusy(false);
    }
  };

  return (
    <form className="composer" onSubmit={submit}>
      {rows.map((r, i) => {
        const s = span(r);
        const serverMsg = error?.index === i ? error.message : null;
        const behavior = r.behavior;
        return (
          <fieldset key={r.key} className="meeting-row">
            <legend>Meeting {i + 1}</legend>
            {rows.length > 1 && (
              <button type="button" className="link remove" onClick={() => setRows(rows.filter((x) => x.key !== r.key))}>Remove</button>
            )}

            <label className="field">
              <span>Google Meet link</span>
              <input
                type="url" value={r.url} placeholder="https://meet.google.com/abc-defg-hij"
                aria-invalid={urlBad[i]} onChange={(e) => patch(r.key, { url: e.target.value })} autoFocus={i === 0}
              />
              {urlBad[i] && <small className="err">Use a link like https://meet.google.com/abc-defg-hij</small>}
            </label>

            <div className="grid4">
              <label className="field">
                <span>Date</span>
                <input type="date" value={r.date} min={toDateInput(new Date())} onChange={(e) => patch(r.key, { date: e.target.value })} />
              </label>
              <label className="field">
                <span>Starts</span>
                <input type="time" value={r.time} onChange={(e) => patch(r.key, { time: e.target.value })} />
              </label>
              <label className="field">
                <span>Duration (min)</span>
                <input type="number" min={5} max={240} step={5} value={r.duration} onChange={(e) => patch(r.key, { duration: +e.target.value })} />
              </label>
              <label className="field">
                <span>Label (optional)</span>
                <input value={r.title} maxLength={120} placeholder="Backend round" onChange={(e) => patch(r.key, { title: e.target.value })} />
              </label>
            </div>

            <div className="row-foot">
              <fieldset className="seg small" aria-label="Meeting participation mode">
                <label className={behavior === "active" ? "on" : ""}>
                  <input type="radio" checked={behavior === "active"} onChange={() => patch(r.key, { behavior: "active" })} />
                  Speak & listen
                </label>
                <label className={behavior === "listen_only" ? "on" : ""}>
                  <input type="radio" checked={behavior === "listen_only"} onChange={() => patch(r.key, { behavior: "listen_only" })} />
                  Listen only · muted
                </label>
              </fieldset>
              {!Number.isNaN(s.start) && <span className="muted">Ends at {fmtTime(new Date(s.end).toISOString())}</span>}
              <button type="button" className="link" onClick={() => patch(r.key, { showInstructions: !r.showInstructions })}>
                {r.showInstructions ? "Hide instructions" : "Instructions for this meeting"}
              </button>
            </div>

            {r.showInstructions && (
              <label className="field">
                <span>Instructions for this meeting</span>
                <textarea rows={3} value={r.instructions} onChange={(e) => patch(r.key, { instructions: e.target.value })}
                  placeholder="Anything specific to this call, such as the candidate's name or the topic to cover." />
              </label>
            )}

            {(issues[i] || serverMsg) && <p className="form-error" role="alert">{serverMsg ?? issues[i]}</p>}
          </fieldset>
        );
      })}

      <p className="muted">Listen keeps the agent’s Meet microphone muted. Speak &amp; listen lets it hear the meeting and reply aloud.</p>

      <button type="button" className="add" onClick={addRow} disabled={rows.length >= 20}>
        <span aria-hidden>+</span> Add another meeting link
      </button>
      {needsBusinessPdf && <p className="form-error">Add this Business Assistant’s PDF before scheduling its meeting.</p>}

      {error && error.index === undefined && <p className="form-error" role="alert">{error.message}</p>}
      <div className="actions">
        <button className="primary" disabled={!ready || busy}>
          {busy ? "Scheduling…" : rows.length === 1 ? "Schedule meeting" : `Schedule ${rows.length} meetings`}
        </button>
        <button type="button" className="ghost" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}
