import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { MODE_INFO } from "../lib/modes";
import type { Agent, AgentMode } from "../types";
import AvatarPicker from "./AvatarPicker";

interface Props {
  agent?: Agent;
  onClose: () => void;
  onSaved: (a: Agent) => void;
  onDeleted?: () => void;
}

export default function AgentDialog({ agent, onClose, onSaved, onDeleted }: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const [avatar, setAvatar] = useState(agent?.avatar ?? `preset:${Math.floor(Math.random() * 8)}`);
  const [name, setName] = useState(agent?.name ?? "");
  const [role, setRole] = useState(agent?.role ?? "");
  const [mode, setMode] = useState<AgentMode>(agent?.mode ?? "interviewer");
  const [instructions, setInstructions] = useState(agent?.instructions ?? "");
  const [canSpeak, setCanSpeak] = useState(agent?.can_speak ?? true);
  const [disclosure, setDisclosure] = useState(agent?.disclosure ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    ref.current?.showModal();
  }, []);

  const info = MODE_INFO[mode];
  const defaultDisclosure = `Hello, I'm ${name || "an agent"}, an AI representative${role ? ` acting as ${role}` : ""}.`;

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const payload = {
      name: name.trim(), role: role.trim(), mode, avatar, instructions,
      can_speak: canSpeak, disclosure: disclosure.trim() || defaultDisclosure,
    };
    try {
      onSaved(agent ? await api.updateAgent(agent.id, payload) : await api.createAgent(payload));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong");
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!agent || !confirm(`Delete ${agent.name} and all its meetings?`)) return;
    try {
      await api.deleteAgent(agent.id);
      onDeleted?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong");
    }
  };

  return (
    <dialog
      ref={ref} className="dialog" onClose={onClose}
      onClick={(e) => e.target === ref.current && ref.current?.close()}
    >
      <form onSubmit={save} className="dialog-form">
        <h2>{agent ? "Edit agent" : "New agent"}</h2>

        <AvatarPicker value={avatar} onChange={setAvatar} />

        <div className="two">
          <label className="field">
            <span>Name</span>
            <input required maxLength={80} value={name} onChange={(e) => setName(e.target.value)} placeholder="Priya" autoFocus />
          </label>
          <label className="field">
            <span>Role</span>
            <input required maxLength={200} value={role} onChange={(e) => setRole(e.target.value)} placeholder={info.rolePlaceholder} />
          </label>
        </div>

        <div className="field">
          <span>What does it do?</span>
          <fieldset className="seg" aria-label="Agent type">
            {(Object.keys(MODE_INFO) as AgentMode[]).map((m) => (
              <label key={m} className={mode === m ? "on" : ""}>
                <input type="radio" name="mode" checked={mode === m} onChange={() => setMode(m)} />
                {MODE_INFO[m].title}
              </label>
            ))}
          </fieldset>
          <small>{info.text}</small>
        </div>

        <label className="field">
          <span>A few important instructions</span>
          <textarea rows={4} value={instructions} onChange={(e) => setInstructions(e.target.value)} placeholder={info.instrPlaceholder} />
        </label>

        <details className="options">
          <summary>More options</summary>
          <label className="check">
            <input type="checkbox" checked={canSpeak} onChange={(e) => setCanSpeak(e.target.checked)} />
            <span>
              <strong>Allow it to speak in meetings</strong>
              <small>Turn off for an agent that only listens and takes notes.</small>
            </span>
          </label>
          <label className="field">
            <span>Introduction when it joins</span>
            <input value={disclosure} onChange={(e) => setDisclosure(e.target.value)} placeholder={defaultDisclosure} />
            <small>It always says it's an AI at the start. Reword the line here.</small>
          </label>
        </details>

        {error && <p className="form-error" role="alert">{error}</p>}
        <div className="actions">
          <button className="primary" disabled={busy || !name.trim() || !role.trim()}>
            {busy ? "Saving…" : agent ? "Save changes" : "Create agent"}
          </button>
          <button type="button" className="ghost" onClick={() => ref.current?.close()}>Cancel</button>
          {agent && <button type="button" className="ghost danger push" onClick={remove}>Delete</button>}
        </div>
      </form>
    </dialog>
  );
}
