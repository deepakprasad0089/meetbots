import type { AgentMode } from "../types";

export const MODE_INFO: Record<AgentMode, {
  title: string;
  text: string;
  doc: string;
  docHelp: string;
  rolePlaceholder: string;
  instrPlaceholder: string;
}> = {
  interviewer: {
    title: "Interviewer",
    text: "Starts an interview when greeted. Uses its PDF to tailor questions to the role, candidate, or rubric.",
    doc: "Interview PDF",
    docHelp: "Add a resume, job description, technical rubric, or reference document for grounded interview questions.",
    rolePlaceholder: "Technical interviewer",
    instrPlaceholder: "Ask one question at a time. Cover Python, API design, and teamwork; use the attached rubric.",
  },
  business: {
    title: "Business Assistant",
    text: "Answers when addressed, grounded in its business PDF. It can search the web for relevant gaps.",
    doc: "Business PDF",
    docHelp: "Add the business brief, project scope, or product documentation this assistant should use.",
    rolePlaceholder: "Technical account manager",
    instrPlaceholder: "Use the attached brief. Never promise a price or deadline; ask if a request is unclear.",
  },
  general: {
    title: "Expert · Coming soon",
    text: "This agent type is not available yet.",
    doc: "PDF",
    docHelp: "Expert mode is coming soon.",
    rolePlaceholder: "Role",
    instrPlaceholder: "",
  },
};
