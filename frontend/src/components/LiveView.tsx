import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { LiveSession, LogEntry } from "../types";

const STEPS = ["Opening", "Joining", "In lobby", "In call", "Finished"];

export function Stepper({ stage, failed }: { stage: number; failed: boolean }) {
  return (
    <ol className="stepper" aria-label="Join progress">
      {STEPS.map((label, i) => {
        const state = i < stage ? "done" : i === stage ? (failed ? "failed" : "current") : "todo";
        return (
          <li key={label} className={`step ${state}`} aria-current={state === "current" ? "step" : undefined}>
            <span className="node" aria-hidden />
            <span className="label">{label}</span>
          </li>
        );
      })}
    </ol>
  );
}

export function Preview({ meetingId, live }: { meetingId: number; live: LiveSession }) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    let current: string | null = null;
    const load = async () => {
      try {
        const blob = await api.screenshot(meetingId);
        if (cancelled) return;
        const next = URL.createObjectURL(blob);
        if (current) URL.revokeObjectURL(current);
        current = next;
        setUrl(next);
      } catch {
        /* no screenshot yet */
      }
    };
    load();
    const timer = setInterval(load, 2500);
    return () => {
      cancelled = true;
      clearInterval(timer);
      if (current) URL.revokeObjectURL(current);
    };
  }, [meetingId, live.has_screenshot]);

  return (
    <div className="preview">
      {url ? <img src={url} alt="What the agent's browser currently shows" /> : <p>The agent's view appears here once its browser opens.</p>}
      {url && <span className="badge">Live view</span>}
    </div>
  );
}

export function Log({ entries }: { entries: LogEntry[] }) {
  const ref = useRef<HTMLOListElement>(null);
  useEffect(() => {
    ref.current?.scrollTo({ top: ref.current.scrollHeight });
  }, [entries.length]);
  return (
    <ol className="log" ref={ref} aria-label="Activity log">
      {entries.map((l, i) => (
        <li key={i} className={l.level}>
          <time>{new Date(l.t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}</time>
          <span>{l.msg}</span>
        </li>
      ))}
    </ol>
  );
}
