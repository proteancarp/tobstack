import { useAssistanceLevels } from "../api/hooks";
import type { AssistanceLevel } from "../api/types";

export function levelLabel(level: AssistanceLevel): string {
  return level === "Not_Attempted" ? "Not attempted" : level;
}

export default function AssistanceIndicator({ ready }: { ready: boolean }) {
  const { data } = useAssistanceLevels(ready);
  if (!data?.investigation || !data?.transfer) return null;
  return (
    <p className="muted" role="group" aria-label="Assistance levels">
      Investigation assistance: <strong>{levelLabel(data.investigation.level)}</strong>
      {" · "}
      Transfer assistance: <strong>{levelLabel(data.transfer.level)}</strong>
    </p>
  );
}
