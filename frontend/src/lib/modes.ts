import type { AgentMode } from "../types";

export const MODE_INFO: Record<AgentMode, { title: string; text: string; doc: string; docHelp: string; rolePlaceholder: string; instrPlaceholder: string }> = {
  interviewer: {
    title: "Interviewer",
    text: "Asks the candidate questions, follows up, and writes feedback from the transcript.",
    doc: "Candidate resume (PDF)",
    docHelp: "The agent reads it to ask about the candidate's real experience.",
    rolePlaceholder: "Senior Python interviewer",
    instrPlaceholder: "Open with a short intro, ask five backend design questions, finish with one on teamwork.",
  },
  business: {
    title: "Business",
    text: "Speaks for you on client or team calls and records decisions and action items.",
    doc: "Business brief (PDF)",
    docHelp: "Project scope or goals. Without it, the agent listens and takes notes instead of committing to anything.",
    rolePlaceholder: "Project lead for the Acme account",
    instrPlaceholder: "Never agree to deadlines or prices. Ask for anything unclear in writing.",
  },
  general: {
    title: "Expert",
    text: "A role like mathematician, tutor or examiner. No document needed.",
    doc: "Reference notes (PDF), optional",
    docHelp: "Anything the agent should rely on besides its own knowledge.",
    rolePlaceholder: "Mathematics professor",
    instrPlaceholder: "Explain step by step and check the student's reasoning before giving answers.",
  },
};
