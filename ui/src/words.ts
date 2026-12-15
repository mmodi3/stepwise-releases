import type { StationKind } from "./Station";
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

export type Tone = "you" | "pass" | "fail" | "dim" | "busy";

/** The code steps this one waits for that are not finished, by their numbers. */
function waitsFor(step: Step, task: Task): string {
  const numbers = task.steps
    .filter((other) => step.needs.includes(other.id) && other.type === "code" && other.status !== "done")
    .map((other) => numberOf(other, task).trim())
    .filter(Boolean);
  if (numbers.length === 1) return `Waits for step ${numbers[0]}`;
  if (numbers.length === 2) return `Waits for steps ${numbers[0]} and ${numbers[1]}`;
  if (numbers.length > 2) return `Waits for ${numbers.length} steps`;
  return "Waits for another step";
}

/** Before the start: a step that needs other steps says which. */
function plannedWords(step: Step, task: Task): string {
  const waits = waitsFor(step, task);
  return waits === "Waits for another step" ? "Planned" : waits;
}

/**
 * What a step says about itself, and its tone. Short words go on the rail, where the station
 * already shows the state; long ones in the panel.
 */
export function statusOf(step: Step, task: Task, long = false): { words: string; tone: Tone } {
  const passed = step.result === "passed";
  const redo = task.redo;
  switch (step.status) {
    case "waiting":
      if (step.type === "decision") return { words: "Needs your answer", tone: "you" };
      if (step.type === "command") return { words: "Needs your go-ahead", tone: "you" };
      if (step.type === "pr") return { words: "Ready to make", tone: "you" };
      return { words: "Needs your review", tone: "you" };
    case "accepted":
      if (redo && redo.state !== "done") return { words: "Waits for the edit", tone: "dim" };
      return { words: step.open ? "Next in line" : waitsFor(step, task), tone: "dim" };
    case "working":
      return { words: step.type === "code" ? "Writing and checking" : "Running", tone: "busy" };
    case "failed":
      if (step.type === "command") return { words: "Failed", tone: "fail" };
      return {
        words: long ? "Check failed. The last good version is kept." : "Check failed",
        tone: "fail",
      };
    case "declined":
      return { words: "Declined", tone: "dim" };
    case "later":
      return { words: "Later", tone: "dim" };
    case "redo":
      return { words: "Updating", tone: "busy" };
    case "drafted": {
      const what =
        step.cause === "edited"
          ? "Your edit"
          : step.cause === "added"
            ? "Added by your edit"
            : "Changed by your edit";
      if (redo?.state === "checking") return { words: `${what}, checking`, tone: "busy" };
      if (redo?.state === "failed") return { words: `${what}, check failed`, tone: "fail" };
      return { words: what, tone: "dim" };
    }
    case "done":
      if (step.type === "goal") return { words: "", tone: "dim" };
      if (step.type === "pr")
        return { words: task.pr?.pushed ? "Pushed" : "Branch made", tone: "pass" };
      if (step.type === "decision")
        return { words: step.options.length || step.question || long ? step.answer : "Decided for you", tone: "dim" };
      if (step.type === "check")
        return { words: task.check ? (long ? "Built and passed" : "Passed") : "Done", tone: long ? "pass" : "dim" };
      if (step.result === "failed") return { words: "Kept, check fails", tone: "fail" };
      if (step.cause === "same") return { words: "Checked: no change", tone: "pass" };
      if (long)
        return {
          words: `${step.edited ? "Done with your edit" : "Done"}${passed ? ", check passed" : ""}`,
          tone: "pass",
        };
      if (!passed) return { words: step.edited ? "Done with your edit" : "Done", tone: "dim" };
      return { words: step.edited ? "Passed with your edit" : "Passed", tone: "dim" };
    case "planned":
      if (step.type === "pr") return { words: task.can_pull ? "When you want" : "", tone: "dim" };
      if (step.type === "check") return { words: "After the steps", tone: "dim" };
      if (step.type === "decision")
        return { words: step.options.length || step.question ? step.answer : "Decided for you", tone: "dim" };
      if (step.cause === "changed") return { words: "Back to the plan", tone: "dim" };
      if (!task.started) return { words: plannedWords(step, task), tone: "dim" };
      if (!step.open) return { words: waitsFor(step, task), tone: "dim" };
      return task.agent
        ? { words: "Being written", tone: "busy" }
        : { words: "Not written yet", tone: "dim" };
  }
}

/** The station that marks a step, wherever it is shown. */
export function stationOf(step: Step, task: Task, turn: Set<string>): StationKind {
  const redo = task.redo;
  switch (step.type) {
    case "goal":
      return task.steps.some((other) => other.type === "code" && isKept(other)) ? "startd" : "start";
    case "decision":
      if (turn.has(step.id)) return "you";
      if (step.status === "redo") return "work";
      return task.started && step.status === "done" ? "forkd" : "fork";
    case "pr":
      if (turn.has(step.id)) return "you";
      return step.status === "done" ? "endd" : "end";
    default:
      break;
  }
  if (turn.has(step.id)) return step.status === "failed" ? "fail" : "you";
  switch (step.status) {
    case "done":
      return step.result === "failed" ? "fail" : "done";
    case "failed":
      return task.agent || task.building ? "work" : "fail";
    case "working":
    case "redo":
      return "work";
    case "drafted":
      return redo?.state === "checking" ? "work" : redo?.state === "failed" ? "fail" : "plan";
    case "accepted":
      return task.building ? "work" : "plan";
    case "planned":
      return task.started && step.open && task.agent && step.type === "code" ? "work" : "plan";
    default:
      return "plan";
  }
}

/** In the safe copy and through its check, as far as anyone can tell. */
export function isKept(step: Step): boolean {
  if (step.type === "goal") return true;
  if (step.type === "decision") return step.status === "done";
  if (step.type === "check") return step.status === "done";
  return step.status === "done" && step.result !== "failed";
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

/** What the safe copy holds, for the toolbar: the station and the words beside it. */
export function savedWords(task: Task): { words: string; station: StationKind } {
  const applied = !!task.applied && task.applied === task.head;
  switch (task.saved) {
    case "empty":
      return task.building
        ? { words: task.building, station: "work" }
        : { words: "Nothing changed yet", station: "idle" };
    case "unchecked":
      return applied
        ? { words: "Applied to your folder", station: "done" }
        : { words: "Saved, not checked", station: "plan" };
    case "ready":
      return applied
        ? { words: "Applied to your folder", station: "done" }
        : { words: "Safe copy passes its check", station: "done" };
    case "updating":
      return { words: "Updating. The last good version is kept.", station: "work" };
    case "failing":
      return { words: "Check fails. The last good version is kept.", station: "fail" };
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
