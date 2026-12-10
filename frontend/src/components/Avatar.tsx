import { useId } from "react";

interface Preset {
  a: string;
  b: string;
  eye: "dot" | "bar" | "arc";
  mouth: "smile" | "flat" | "open";
}

export const PRESETS: Preset[] = [
  { a: "#0e7c66", b: "#7fd6b8", eye: "dot", mouth: "smile" },
  { a: "#3b4cca", b: "#9aa8ff", eye: "bar", mouth: "flat" },
  { a: "#c2410c", b: "#fdba74", eye: "dot", mouth: "open" },
  { a: "#7c3aed", b: "#d8b4fe", eye: "arc", mouth: "smile" },
  { a: "#0f172a", b: "#64748b", eye: "bar", mouth: "smile" },
  { a: "#be185d", b: "#f9a8d4", eye: "arc", mouth: "open" },
  { a: "#0369a1", b: "#7dd3fc", eye: "dot", mouth: "flat" },
  { a: "#4d7c0f", b: "#bef264", eye: "bar", mouth: "open" },
];

const INK = "#0f1a2b";

function Eyes({ kind }: { kind: Preset["eye"] }) {
  if (kind === "dot")
    return <><circle cx="24" cy="33" r="3.2" fill={INK} /><circle cx="40" cy="33" r="3.2" fill={INK} /></>;
  if (kind === "bar")
    return <><rect x="21.5" y="28" width="5" height="10" rx="2.5" fill={INK} /><rect x="37.5" y="28" width="5" height="10" rx="2.5" fill={INK} /></>;
  return <><path d="M20 35 q4 -7 8 0" stroke={INK} strokeWidth="2.6" fill="none" strokeLinecap="round" /><path d="M36 35 q4 -7 8 0" stroke={INK} strokeWidth="2.6" fill="none" strokeLinecap="round" /></>;
}

function Mouth({ kind }: { kind: Preset["mouth"] }) {
  if (kind === "smile") return <path d="M26 44 q6 5 12 0" stroke={INK} strokeWidth="2.6" fill="none" strokeLinecap="round" />;
  if (kind === "flat") return <path d="M27 45 h10" stroke={INK} strokeWidth="2.6" strokeLinecap="round" />;
  return <ellipse cx="32" cy="45" rx="4" ry="3" fill={INK} />;
}

export default function Avatar({ value, size = 48 }: { value: string; size?: number }) {
  const gid = "g" + useId().replace(/:/g, "");
  const style = { width: size, height: size };
  if (value.startsWith("data:")) return <img className="avatar" style={style} src={value} alt="" />;
  const p = PRESETS[Number(value.split(":")[1]) % PRESETS.length] ?? PRESETS[0];
  return (
    <svg className="avatar" style={style} viewBox="0 0 64 64" aria-hidden>
      <defs>
        <linearGradient id={gid} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor={p.a} />
          <stop offset="1" stopColor={p.b} />
        </linearGradient>
      </defs>
      <rect width="64" height="64" fill={`url(#${gid})`} />
      <line x1="32" y1="19" x2="32" y2="11" stroke="#fff" strokeWidth="2.4" strokeLinecap="round" />
      <circle cx="32" cy="9.5" r="3" fill="#fff" />
      <ellipse cx="32" cy="37" rx="21" ry="18" fill="rgba(255,255,255,0.93)" />
      <Eyes kind={p.eye} />
      <Mouth kind={p.mouth} />
    </svg>
  );
}
