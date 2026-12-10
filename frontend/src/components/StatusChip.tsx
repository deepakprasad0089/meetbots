import type { MeetingStatus } from "../types";

const LABEL: Record<MeetingStatus, string> = {
  scheduled: "Scheduled",
  running: "In progress",
  completed: "Completed",
  failed: "Couldn't join",
  missed: "Missed",
  cancelled: "Cancelled",
};

export default function StatusChip({ status }: { status: MeetingStatus }) {
  return <span className={`chip ${status}`}>{LABEL[status]}</span>;
}
