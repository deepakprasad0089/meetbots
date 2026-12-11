import { useId } from "react";
import type { AgentAvatarMode, AgentVisualState } from "../types";

interface Props {
  mode: AgentAvatarMode;
  state?: AgentVisualState;
  size?: number;
}

export default function Avatar({ mode, state = "idle", size = 48 }: Props) {
  const id = useId().replace(/:/g, "");
  const interviewer = mode === "interviewer";
  const className = `agent-avatar ${interviewer ? "interviewer" : "business"} ${state}`;
  return (
    <svg className={className} style={{ width: size, height: size }} viewBox="0 0 96 96" aria-hidden="true">
      <defs>
        <linearGradient id={`${id}-bg`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor={interviewer ? "#b9f3e4" : "#c9d8ff"} />
          <stop offset="1" stopColor={interviewer ? "#57c8a8" : "#728fea"} />
        </linearGradient>
        <linearGradient id={`${id}-jacket`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor={interviewer ? "#13876e" : "#263b74"} />
          <stop offset="1" stopColor={interviewer ? "#075c50" : "#17274f"} />
        </linearGradient>
      </defs>
      <circle className="avatar-glow" cx="48" cy="48" r="46" fill={`url(#${id}-bg)`} />
      <circle className="avatar-halo" cx="48" cy="44" r="38" />
      <g className="avatar-character">
        <ellipse cx="48" cy="84" rx="27" ry="5" fill="#18314b" opacity=".16" />
        <path d="M16 91c2-18 13-27 32-27s30 9 32 27" fill={`url(#${id}-jacket)`} />
        <path d="m39 66 9 12 9-12-4-5H43z" fill="#fff" />
        {interviewer ? (
          <path d="m48 77 5 5-5 9-5-9z" fill="#e5fbf5" />
        ) : (
          <path d="m48 77 5 5-5 9-5-9z" fill="#f2bd55" />
        )}
        <rect x="26" y="15" width="44" height="51" rx="19" fill={interviewer ? "#f6fffc" : "#ffe0c2"} />
        {interviewer ? (
          <g className="headset">
            <path d="M23 41V35a25 25 0 0 1 50 0v6" fill="none" stroke="#087a68" strokeWidth="6" strokeLinecap="round" />
            <rect x="20" y="38" width="10" height="17" rx="5" fill="#087a68" />
            <rect x="66" y="38" width="10" height="17" rx="5" fill="#087a68" />
            <path d="M70 54q-2 9-12 9" fill="none" stroke="#087a68" strokeWidth="3" strokeLinecap="round" />
            <circle cx="56" cy="63" r="3" fill="#f0a844" />
          </g>
        ) : (
          <g>
            <path d="M27 33q0-22 21-22 20 0 22 20l-9-6q-15 6-34 3z" fill="#253454" />
            <path d="M32 39h12m8 0h12" stroke="#263b74" strokeWidth="2.4" strokeLinecap="round" />
            <rect x="30" y="34" width="14" height="10" rx="4" fill="none" stroke="#263b74" strokeWidth="2" />
            <rect x="52" y="34" width="14" height="10" rx="4" fill="none" stroke="#263b74" strokeWidth="2" />
          </g>
        )}
        <g className="avatar-eyes" fill="#20334c">
          <ellipse cx="38" cy="42" rx="2.3" ry="3.2" />
          <ellipse cx="58" cy="42" rx="2.3" ry="3.2" />
        </g>
        <path className="avatar-mouth" d="M40 53q8 7 16 0" fill="none" stroke="#b85b50" strokeWidth="2.8" strokeLinecap="round" />
        <ellipse className="avatar-speaking-mouth" cx="48" cy="54" rx="4" ry="5" fill="#a74448" />
        <circle cx="31" cy="51" r="3" fill="#f2a79f" opacity=".6" />
        <circle cx="65" cy="51" r="3" fill="#f2a79f" opacity=".6" />
      </g>
      {interviewer && <path d="M22 75q-6-5-8-13" fill="none" stroke="#fff" strokeWidth="2" opacity=".65" strokeLinecap="round" />}
      {!interviewer && <path d="M76 24q5 3 7 9" fill="none" stroke="#fff" strokeWidth="2" opacity=".7" strokeLinecap="round" />}
    </svg>
  );
}
