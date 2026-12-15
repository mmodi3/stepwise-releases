import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Station, type StationKind } from "./Station";
import type { Step, Task } from "./types";
import {
  isKept,
  isQuietDecision,
  numberOf,
  phaseStates,
  stationOf,
  statusOf,
  TYPE_NAMES,
  yourTurn,
} from "./words";

/** The look of the line between two stations. */
type Segment = "kept" | "agreed" | "todo" | "fell";

/**
 * The plan in the order it is done: every step after the steps it needs, otherwise as planned.
 * The plan only grows down; a step that runs beside another says so in words ("Waits for step 1").
 */
export function inOrder(task: Task): Step[] {
  const steps = task.steps;
  const known = new Set(steps.map((step) => step.id));
  const placed = new Set<string>();
  const order: Step[] = [];
  const last = (step: Step) => (step.type === "check" ? 1 : step.type === "pr" ? 2 : 0);
  const rest = [...steps].sort((a, b) => last(a) - last(b));
  while (order.length < rest.length) {
    const next =
      rest.find(
        (step) =>
          !placed.has(step.id) &&
          step.needs.every((need) => placed.has(need) || !known.has(need) || need === step.id),
      ) ?? rest.find((step) => !placed.has(step.id));
    if (!next) break;
    placed.add(next.id);
    order.push(next);
  }
  // A decision nobody has to make sits directly above the first step it drives.
  const quiet = order.filter((step) => isQuietDecision(step));
  const shown = order.filter((step) => !isQuietDecision(step));
  for (const decision of quiet) {
    const user = shown.findIndex(
      (step) => step.type !== "decision" && step.needs.includes(decision.id),
    );
    const at = user >= 0 ? user : shown.findIndex((step) => step.type !== "goal");
    shown.splice(at >= 0 ? at : shown.length, 0, decision);
  }
  return shown;
}

/** A step is a card when it needs the person, is being written, or failed. Otherwise a row. */
const isCard = (step: Step, turn: Set<string>) =>
  turn.has(step.id) || (step.type === "code" && step.status === "working") || step.status === "failed";

type Stop = {
  step: Step;
  station: StationKind;
  up: Segment | "";
  down: Segment | "";
};

function stopsOf(task: Task, steps: Step[], turn: Set<string>): Stop[] {
  // The line is green from the goal down to the last step in the safe copy that passed.
  let kept = 0;
  while (kept < steps.length && isKept(steps[kept] as Step) && task.started) kept++;
  if (!steps.slice(1, kept).some((step) => step.type === "code")) kept = Math.min(kept, 1);
  const between = steps.map((_, index): Segment => {
    if (index < kept) return "kept";
    if (!task.started && steps.slice(1, index + 1).every((one) => one.type === "decision"))
      return "agreed";
    return "todo";
  });
  return steps.map((step, index) => {
    const station = stationOf(step, task, turn);
    const up = index === 0 ? "" : station === "fail" ? "fell" : (between[index] ?? "todo");
    const down = index === steps.length - 1 ? "" : (between[index + 1] ?? "todo");
    return { step, station, up, down };
  });
}

/** In a long plan, runs of three or more passed code steps fold into one row. */
const LONG = 8;

type Shown = { kind: "stop"; stop: Stop } | { kind: "run"; key: string; stops: Stop[] };

function fold(stops: Stop[], keep: string | null): Shown[] {
  const shown: Shown[] = [];
  // Only a long plan folds: a short one is read whole.
  if (stops.filter((stop) => stop.step.type === "code").length <= LONG)
    return stops.map((stop) => ({ kind: "stop", stop }));
  let run: Stop[] = [];
  const flush = () => {
    if (run.length >= 3 && !run.some((stop) => stop.step.id === keep))
      shown.push({ kind: "run", key: run[0]?.step.id ?? "", stops: run });
    else shown.push(...run.map((stop): Shown => ({ kind: "stop", stop })));
    run = [];
  };
  for (const stop of stops) {
    const passed =
      stop.step.type === "code" && stop.station === "done" && stop.up === "kept" && stop.down === "kept";
    if (passed) run.push(stop);
    else {
      flush();
      shown.push({ kind: "stop", stop });
    }
  }
  flush();
  return shown;
}

export type RailProps = {
  task: Task;
  selected: string | null;
  onSelect: (id: string) => void;
  onMenu: (id: string) => void;
  /** Counts up each time the person asks to see the selected step. */
  go: number;
};

/** The proof line: one stop per step, from the goal down to the pull request. */
export function Rail(props: RailProps) {
  const { task, selected, onSelect } = props;
  const turn = useMemo(() => new Set(yourTurn(task).map((step) => step.id)), [task]);
  const steps = useMemo(() => inOrder(task), [task]);
  const stops = useMemo(() => stopsOf(task, steps, turn), [task, steps, turn]);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const shown = useMemo(
    () =>
      fold(stops, selected).map((item) =>
        item.kind === "run" && open.has(item.key) ? { ...item, open: true } : { ...item, open: false },
      ),
    [stops, selected, open],
  );
  const list = useRef<HTMLOListElement>(null);

  // The step the keyboard lands on: the selected one, or else the first.
  const visible = stops.filter(
    (stop) =>
      !shown.some(
        (item) => item.kind === "run" && !item.open && item.stops.some((one) => one === stop),
      ),
  );
  const focusable = visible.some((stop) => stop.step.id === selected)
    ? selected
    : (visible[0]?.step.id ?? null);

  // The next step that needs the person is scrolled into view when it changes, and the selected
  // one whenever it is asked for. Neither is centred: the rail moves as little as it can.
  const first = yourTurn(task)[0]?.id ?? null;
  const show = (id: string | null) => {
    if (!id) return;
    const at = list.current?.querySelector(`[data-step="${CSS.escape(id)}"]`);
    at?.scrollIntoView({ block: "nearest", behavior: "auto" });
  };
  useEffect(() => {
    const frame = requestAnimationFrame(() => show(first));
    return () => cancelAnimationFrame(frame);
  }, [first]);
  useEffect(() => {
    const frame = requestAnimationFrame(() => show(selected));
    return () => cancelAnimationFrame(frame);
  }, [props.go, selected]);

  const move = (event: KeyboardEvent<HTMLOListElement>) => {
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    const buttons = [
      ...(list.current?.querySelectorAll<HTMLButtonElement>("button[data-step], button.run") ?? []),
    ].filter((button) => button.offsetParent !== null);
    const at = buttons.indexOf(document.activeElement as HTMLButtonElement);
    const to =
      event.key === "Home"
        ? 0
        : event.key === "End"
          ? buttons.length - 1
          : Math.min(buttons.length - 1, Math.max(0, at + (event.key === "ArrowDown" ? 1 : -1)));
    const button = buttons[to];
    if (!button) return;
    event.preventDefault();
    button.focus();
    const id = button.dataset.step;
    if (id) onSelect(id);
  };

  return (
    <ol className="rail" ref={list} onKeyDown={move} aria-label="Steps">
      {shown.map((item) =>
        item.kind === "stop" ? (
          <StopView
            key={item.stop.step.id}
            stop={item.stop}
            props={props}
            turn={turn}
            tabbable={item.stop.step.id === focusable}
          />
        ) : (
          <li key={`run-${item.key}`} className="runwrap">
            <ol className="runlist" hidden={!item.open}>
              {item.stops.map((stop) => (
                <StopView
                  key={stop.step.id}
                  stop={stop}
                  props={props}
                  turn={turn}
                  tabbable={stop.step.id === focusable}
                />
              ))}
            </ol>
            <div className="stop" hidden={item.open}>
              <span className="seg-up kept" />
              <span className="seg-dn kept" />
              <Station kind="done" />
              <button
                className="leaf run"
                tabIndex={-1}
                aria-expanded={item.open}
                onClick={() => setOpen((was) => new Set([...was, item.key]))}
              >
                <span className="name clip">
                  Steps {numberOf(item.stops[0]?.step as Step, task).trim()}–
                  {numberOf(item.stops[item.stops.length - 1]?.step as Step, task).trim()} passed
                </span>
                <span className="stat">Show them</span>
              </button>
            </div>
          </li>
        ),
      )}
      {task.steps.length === 1 && (
        <li className="stop">
          <span className="seg-up todo" />
          <Station kind={task.agent ? "work" : "plan"} />
          <div className="leaf quietrow">
            <span className="name dim">
              {task.agent ? "Reading your repo…" : "Steps appear here as you chat."}
            </span>
          </div>
        </li>
      )}
    </ol>
  );
}

function StopView(props: { stop: Stop; props: RailProps; turn: Set<string>; tabbable: boolean }) {
  const { stop, turn, tabbable } = props;
  const { task, selected, onSelect, onMenu } = props.props;
  const { step, station } = stop;
  const { words, tone } = statusOf(step, task);
  const card = isCard(step, turn);
  const quiet = isQuietDecision(step) && !turn.has(step.id);
  const number = numberOf(step, task).trim();
  const kind =
    step.type === "code" ? `Step ${number}` : step.type === "goal" ? "Goal" : TYPE_NAMES[step.type];
  const name = [kind, step.title, words.toLowerCase()].filter(Boolean).join(", ");
  const redoing = !!task.redo && task.redo.state !== "done" && step.cause ? step.cause : "";
  const common = {
    "data-step": step.id,
    "aria-pressed": selected === step.id,
    "aria-label": name,
    title: `${step.title}${words ? `. ${words}` : ""}${quiet && step.answer && words !== step.answer ? `. ${step.answer}` : ""}`,
    tabIndex: tabbable ? 0 : -1,
    onClick: () => onSelect(step.id),
    onKeyDown: (event: KeyboardEvent<HTMLButtonElement>) => {
      if (event.key.toLowerCase() === "m" && step.type === "code") onMenu(step.id);
    },
  };
  const menu = step.type === "code" && (step.status === "planned" || step.status === "later") && (
    <button
      className="quiet small more"
      aria-label={`Change the plan for ${step.title}`}
      title="Change the plan (M)"
      tabIndex={-1}
      onClick={() => onMenu(step.id)}
    >
      ⋯
    </button>
  );
  const later = step.status === "later" || step.status === "declined";

  if (card) {
    const bad = station === "fail";
    const detail =
      step.type === "decision"
        ? step.question
        : step.type === "command"
          ? step.command
          : step.paths.join(", ");
    return (
      <li className={`stop carded ${redoing}`}>
        {stop.up && <span className={`seg-up ${stop.up}`} />}
        {stop.down && <span className={`seg-dn ${stop.down}`} />}
        <Station kind={station} size={station === "work" ? "normal" : "big"} />
        <button
          {...common}
          className={`stepcard ${turn.has(step.id) ? "turn" : ""} ${bad ? "bad" : turn.has(step.id) ? "need" : "busy"} ${selected === step.id ? "sel" : ""}`}
        >
          <span className="cardtop">
            <span>{step.type === "code" ? `Code step ${number}` : kind}</span>
            {step.type !== "decision" && step.type !== "pr" && (
              <span className="pips" aria-hidden="true">
                {phaseStates(step).map(({ phase, state }) => (
                  <i
                    key={phase}
                    className={
                      state === "done"
                        ? "d"
                        : state === "now"
                          ? station === "work"
                            ? "w"
                            : bad
                              ? "f"
                              : "n"
                          : ""
                    }
                  />
                ))}
              </span>
            )}
          </span>
          <span className="title">{step.title}</span>
          {detail && (
            <span className={`files ${step.type === "decision" ? "question" : ""}`}>
              <span className="clip">{detail}</span>
            </span>
          )}
          <span className={`stat ${tone}`}>{statusOf(step, task, bad).words}</span>
        </button>
        {menu}
      </li>
    );
  }
  return (
    <li
      className={`stop ${quiet ? "fork" : ""} ${later ? "later" : ""} ${step.type === "goal" ? "goal" : ""} ${redoing}`}
    >
      {stop.up && <span className={`seg-up ${stop.up}`} />}
      {stop.down && <span className={`seg-dn ${stop.down}`} />}
      <Station kind={station} size={quiet ? "tiny" : "normal"} />
      <button
        {...common}
        className={`leaf ${quiet ? "decided" : ""} ${redoing ? "busy" : ""} ${selected === step.id ? "sel" : ""}`}
      >
        {step.type === "goal" ? (
          <>
            <span className="kindline">Goal</span>
            <span className="name goaltext">{step.title}</span>
          </>
        ) : (
          <>
            <span className="name clip">
              {number && <span className="n">{number}</span>}
              {step.title}
            </span>
            {words && <span className={`stat ${tone}`}>{words}</span>}
          </>
        )}
      </button>
      {menu}
    </li>
  );
}
