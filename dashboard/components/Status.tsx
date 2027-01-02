import {
  CircleCheck,
  CircleDashed,
  CircleMinus,
  CirclePause,
  CircleX,
  Clock3,
  LoaderCircle,
  type LucideIcon,
} from "lucide-react";
import type { RunStatus, StepStatus } from "@/lib/types";

type Value = RunStatus | StepStatus | "unstarted";

const LOOKS: Record<Value, { label: string; color: string; icon: LucideIcon }> = {
  pending: { label: "Queued", color: "text-muted", icon: Clock3 },
  scheduled: { label: "Queued", color: "text-muted", icon: Clock3 },
  running: { label: "Running", color: "text-cyan animate-spin [animation-duration:1.6s]", icon: LoaderCircle },
  waiting: { label: "Needs you", color: "text-amber", icon: CirclePause },
  completed: { label: "Completed", color: "text-green", icon: CircleCheck },
  failed: { label: "Failed", color: "text-red", icon: CircleX },
  cancelled: { label: "Cancelled", color: "text-muted", icon: CircleMinus },
  unstarted: { label: "Not started", color: "text-[#6e6e6e]", icon: CircleDashed },
};

export const statusLabel = (status: Value) => LOOKS[status].label;

export function StatusIcon({ value }: { value: Value }) {
  const { label, color, icon: Icon } = LOOKS[value];
  return <Icon role="img" aria-label={label} className={`size-[18px] shrink-0 ${color}`} />;
}
