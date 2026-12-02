export interface Stage {
  path: string;
  label: string;
  /** Always open, or opened once the transfer challenge is unlocked by a matched report. */
  unlock: "always" | "transfer";
}

export const STAGES: Stage[] = [
  { path: "/brief", label: "Brief", unlock: "always" },
  { path: "/schema", label: "Schema", unlock: "always" },
  { path: "/hypothesise", label: "Hypothesise", unlock: "always" },
  { path: "/investigate", label: "Investigate", unlock: "always" },
  { path: "/challenge", label: "Challenge", unlock: "always" },
  { path: "/report", label: "Report", unlock: "always" },
  { path: "/transfer", label: "Transfer", unlock: "transfer" },
  { path: "/summary", label: "Summary", unlock: "always" },
];

export function isStageAvailable(stage: Stage, transferUnlocked: boolean): boolean {
  return stage.unlock === "always" || transferUnlocked;
}
