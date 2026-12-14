import type { LogLevel, Phase, Step, StepType, Task } from "./types";

export const TYPE_NAMES: Record<StepType, string> = {
  goal: "Goal",
  decision: "Decision",
  command: "Command",
  code: "Code",
  check: "Check",
  pr: "Pull request",
};

export const PHASES: Record<StepType, Phase[]> = {
  goal: ["plan"],
  decision: ["plan"],
  command: ["code", "build"],
  code: ["plan", "code", "build"],
  check: ["build"],
  pr: ["build"],
};

export const PHASE_NAMES: Record<Phase, string> = { plan: "Plan", code: "Code", build: "Build" };

/** What a box says about itself, and how it should look. */
export function statusOf(step: Step, task: Task): { words: string; tone: string } {
  const result = step.result === "passed" ? ", check passed" : "";
  const redo = task.redo;
  switch (step.status) {
    case "waiting":
      return { words: "Your turn", tone: "turn" };
    case "accepted":
      if (redo && redo.state !== "done") return { words: "Waits for the edit", tone: "dim" };
      return { words: step.open ? "Next in line" : "Waits for another step", tone: "busy" };
    case "working":
      return { words: step.type === "code" ? "Writing and checking" : "Running", tone: "busy" };
    case "failed":
      return { words: step.type === "command" ? "Failed" : "Check failed", tone: "bad" };
    case "declined":
      return { words: "Declined", tone: "dim" };
    case "later":
      return { words: "Later", tone: "dim" };
    case "redo":
      return { words: "↻ Updating", tone: "busy" };
    case "drafted": {
      const what =
        step.cause === "edited"
          ? "Your edit"
          : step.cause === "added"
            ? "Added by your edit"
            : "Changed by your edit";
      if (redo?.state === "checking") return { words: `${what}, checking`, tone: "busy" };
      if (redo?.state === "failed") return { words: `${what}, check failed`, tone: "bad" };
      return { words: what, tone: "busy" };
    }
    case "done":
      if (step.type === "goal") return { words: "", tone: "dim" };
      if (step.type === "pr")
        return { words: task.pr?.pushed ? "Pushed" : "Branch made", tone: "ok" };
      if (step.type === "decision") return { words: step.answer, tone: "ok" };
      if (step.result === "failed") return { words: "Kept, check fails", tone: "bad" };
      if (step.cause === "same") return { words: "Checked: no change", tone: "ok" };
      return { words: `${step.edited ? "Done with your edit" : "Done"}${result}`, tone: "ok" };
    case "planned":
      if (step.type === "pr") return { words: task.can_pull ? "When you want" : "", tone: "dim" };
      if (step.type === "check") return { words: "After the steps", tone: "dim" };
      if (step.cause === "changed") return { words: "Back to the plan", tone: "busy" };
      if (!task.started) return { words: "Planned", tone: "dim" };
      if (!step.open) return { words: "Waits for another step", tone: "dim" };
      return task.agent
        ? { words: "Being written", tone: "busy" }
        : { words: "Not written yet", tone: "dim" };
  }
}

/** How far a box is in each of its phases. */
export function phaseStates(step: Step): { phase: Phase; state: "done" | "now" | "later" }[] {
  const phases = PHASES[step.type];
  const at = phases.indexOf(step.phase);
  return phases.map((phase, index) => {
    if (step.status === "done" || index < at) return { phase, state: "done" };
    return { phase, state: index === at ? "now" : "later" };
  });
}

/** Code steps get a number, in the order they were planned. */
export function numberOf(step: Step, task: Task): string {
  const code = task.steps.filter((other) => other.type === "code");
  const index = code.findIndex((other) => other.id === step.id);
  return index < 0 ? "" : `${index + 1} `;
}

/** The boxes only the person can move on, in the order to look at them. */
export function yourTurn(task: Task): Step[] {
  const redo = task.redo;
  return task.steps.filter((step) => {
    if (step.status === "waiting") return true;
    if (step.status === "failed" && step.type === "code") return !task.agent && !task.building;
    return (
      step.id === redo?.roots[0] &&
      (redo.state === "open" || redo.state === "failed") &&
      redo.complete &&
      !task.building
    );
  });
}

/** A decision the agent made by itself. It needs nobody, so it must not look like it does. */
export const isQuietDecision = (step: Step) =>
  step.type === "decision" && step.status !== "waiting";

export function savedWords(task: Task): { words: string; tone: string } {
  switch (task.saved) {
    case "empty":
      return task.building
        ? { words: task.building, tone: "busy" }
        : { words: "Nothing changed yet", tone: "dim" };
    case "unchecked":
      return { words: "Saved, not checked", tone: "dim" };
    case "ready":
      return { words: "✓ Ready to build", tone: "ok" };
    case "updating":
      return { words: "↻ Updating, last good version kept", tone: "busy" };
    case "failing":
      return { words: "Check fails, last good version kept", tone: "bad" };
  }
}

export const THEMES: [string, string][] = [
  ["system", "Like my computer"],
  ["light", "Light"],
  ["dark", "Dark"],
];

/** Levels, from the most to the least that is said. */
export const LEVELS: [LogLevel, string][] = [
  ["DEBUG", "Everything (debug)"],
  ["INFO", "Normal (info)"],
  ["WARNING", "Problems (warnings and errors)"],
  ["ERROR", "Only errors"],
];
