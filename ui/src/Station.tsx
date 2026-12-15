import type { ReactNode } from "react";

// The stations of the proof line. The same shapes mark a step on the rail, in a chat chip, in a
// status line and on Home, so a step looks the same wherever it is mentioned. Status is never
// colour alone: each station has its own shape, and a word always goes with it.

export type StationKind =
  | "done" // passed: a green disc with a check
  | "you" // needs you: an amber disc with a dot
  | "plan" // planned: a hollow ring
  | "now" // Home only: the stage being filled in
  | "work" // working: a ring with an arc that turns
  | "fail" // failed: a red disc with a cross
  | "fork" // a decision the agent proposed
  | "forkd" // a decision that holds
  | "start" // the goal
  | "startd" // the goal, once anything is kept
  | "end" // the pull request
  | "endd" // the pull request, once its branch is made
  | "idle"; // nothing is running

const SIZES = { big: 22, normal: 16, mid: 14, tiny: 12 } as const;

export function Station(props: { kind: StationKind; size?: keyof typeof SIZES; className?: string }) {
  const size = SIZES[props.size ?? "normal"];
  return (
    <svg
      className={`mk mk-${props.kind} ${props.size ?? ""} ${props.className ?? ""}`}
      width={size}
      height={size}
      viewBox="0 0 16 16"
      aria-hidden="true"
    >
      {SHAPES[props.kind]}
    </svg>
  );
}

const hollow = { fill: "var(--mkbg, var(--sheet))" };

const SHAPES: Record<StationKind, ReactNode> = {
  done: (
    <>
      <circle cx="8" cy="8" r="7" className="st-pass" />
      <path d="M4.9 8.2 7 10.3l4.1-4.5" className="st-on-pass" />
    </>
  ),
  you: (
    <>
      <circle cx="8" cy="8" r="7" className="st-you" />
      <circle cx="8" cy="8" r="2.6" className="st-on-you" />
    </>
  ),
  plan: <circle cx="8" cy="8" r="5.25" style={hollow} className="st-todo" />,
  now: (
    <>
      <circle cx="8" cy="8" r="6" style={hollow} className="st-ring" />
      <circle cx="8" cy="8" r="2.4" className="st-dot" />
    </>
  ),
  work: (
    <>
      <circle cx="8" cy="8" r="5.25" style={hollow} className="st-todo" />
      <path d="M8 2.75A5.25 5.25 0 0 1 13.25 8" className="st-arc" />
    </>
  ),
  fail: (
    <>
      <circle cx="8" cy="8" r="7" className="st-fail" />
      <path d="M5.6 5.6l4.8 4.8M10.4 5.6l-4.8 4.8" className="st-on-fail" />
    </>
  ),
  fork: (
    <rect x="4" y="4" width="8" height="8" rx="1.5" transform="rotate(45 8 8)" style={hollow} className="st-quiet" />
  ),
  forkd: <rect x="4" y="4" width="8" height="8" rx="1.5" transform="rotate(45 8 8)" className="st-pass" />,
  start: <rect x="3" y="3" width="10" height="10" rx="3" className="st-start" />,
  startd: <rect x="3" y="3" width="10" height="10" rx="3" className="st-pass" />,
  end: <rect x="3.75" y="3.75" width="8.5" height="8.5" rx="2.5" style={hollow} className="st-todo" />,
  endd: <rect x="3.75" y="3.75" width="8.5" height="8.5" rx="2.5" className="st-pass" />,
  idle: <circle cx="8" cy="8" r="4.5" className="st-idle" />,
};
