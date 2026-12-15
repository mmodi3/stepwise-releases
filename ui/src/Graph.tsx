import {
  Background,
  BackgroundVariant,
  Handle,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  useViewport,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
} from "react";
import { Icon } from "./Icon";
import { fitOf, fitsWhole, layout, roundedPath, SIZES, type Kind, type Laid, type Point } from "./layout";
import { Station, type StationKind } from "./Station";
import type { Step, Task } from "./types";
import { isQuietDecision, numberOf, stationOf, statusOf, TYPE_NAMES, yourTurn } from "./words";

/** How a node looks: one class per state. Size never changes with it. */
export type Look = "planned" | "work" | "you" | "done" | "edited" | "fail" | "proposed" | "ready" | "later";

/** One thing on the chart: a step, or a run of passed steps folded into one. */
export type Shown = {
  id: string;
  kind: Kind;
  step: Step;
  run: Step[];
  look: Look;
  station: StationKind;
  turn: boolean;
};

const passedLook = (look: Look) => look === "done" || look === "edited";

function lookOf(step: Step, task: Task, turn: Set<string>): { look: Look; station: StationKind } {
  const station = stationOf(step, task, turn);
  if (step.status === "later" || step.status === "declined") return { look: "later", station };
  switch (step.type) {
    case "goal":
      return { look: task.started ? "done" : "planned", station: task.started ? "startd" : "start" };
    case "decision":
      if (turn.has(step.id)) return { look: "you", station };
      if (station === "work") return { look: "work", station };
      return { look: station === "forkd" ? "done" : "proposed", station };
    case "pr":
      if (step.status === "done") return { look: "done", station: "endd" };
      if (step.status === "waiting" || progressOf(task).over) return { look: "ready", station: "end" };
      return { look: "planned", station: "end" };
    default:
      break;
  }
  if (turn.has(step.id)) return { look: step.status === "failed" ? "fail" : "you", station };
  switch (station) {
    case "done":
      return { look: step.edited ? "edited" : "done", station };
    case "fail":
      return { look: "fail", station };
    case "work":
      return { look: "work", station };
    default:
      return { look: "planned", station };
  }
}

/** The code steps that count, and how many are done. */
export function progressOf(task: Task) {
  const code = task.steps.filter((step) => step.type === "code" && step.status !== "later" && step.status !== "declined");
  const done = code.filter((step) => step.status === "done").length;
  return { all: code.length, done, over: code.length > 0 && done === code.length };
}

const KINDS: Record<Step["type"], Kind> = {
  goal: "goal",
  decision: "decision",
  command: "command",
  code: "step",
  check: "check",
  pr: "pr",
};

/** The plan in the order it is done: each step after the steps it needs. */
export function inOrder(task: Task): Step[] {
  const known = new Set(task.steps.map((step) => step.id));
  const placed = new Set<string>();
  const order: Step[] = [];
  const last = (step: Step) => (step.type === "check" ? 1 : step.type === "pr" ? 2 : 0);
  const rest = [...task.steps].sort((a, b) => last(a) - last(b));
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
  return order;
}

/** What each thing comes after. A step that needs nothing comes after the goal. */
export function edgesOf(steps: Step[]): { from: string; to: string }[] {
  const known = new Set(steps.map((step) => step.id));
  return steps.flatMap((step) => {
    if (step.type === "goal") return [];
    const needs = step.needs.filter((need) => known.has(need) && need !== step.id);
    return (needs.length ? needs : known.has("goal") ? ["goal"] : []).map((from) => ({ from, to: step.id }));
  });
}

type Plan = { shown: Shown[]; edges: { from: string; to: string }[]; laid: Laid; folded: Map<string, string[]> };

function place(shown: Shown[], edges: { from: string; to: string }[]): Laid {
  return layout(
    shown.map((item, index) => {
      const [w, h] = SIZES[item.kind];
      return { id: item.id, w, h, index };
    }),
    edges,
  );
}

export const DECISIONS = "fold:decisions";

/**
 * Decisions the person need not answer, that no step hangs from, are one node rather than a row:
 * they are notes on the plan, and the steps are what the chart is for.
 */
function foldDecisions(shown: Shown[], edges: { from: string; to: string }[]) {
  const parents = new Set(edges.map((edge) => edge.from));
  const quiet = shown.filter(
    (item) => item.kind === "decision" && !item.turn && item.look !== "work" && !parents.has(item.id),
  );
  if (quiet.length < 2) return { shown, edges };
  const ids = new Set(quiet.map((item) => item.id));
  const first = quiet[0] as Shown;
  const decided = quiet.every((item) => item.look === "done");
  const folded: Shown = {
    id: DECISIONS,
    kind: "decisions",
    step: first.step,
    run: quiet.map((item) => item.step),
    look: decided ? "done" : "proposed",
    station: decided ? "forkd" : first.station,
    turn: false,
  };
  const next: Shown[] = [];
  for (const item of shown) {
    if (!ids.has(item.id)) next.push(item);
    else if (item === first) next.push(folded);
  }
  const seen = new Set<string>();
  const nextEdges = edges
    .map(({ from, to }) => ({ from, to: ids.has(to) ? DECISIONS : to }))
    .filter(({ from, to }) => {
      const id = `${from}>${to}`;
      if (seen.has(id)) return false;
      seen.add(id);
      return true;
    });
  return { shown: next, edges: nextEdges };
}

/**
 * The chart for a task. A long plan folds runs of passed steps into one stack, except the newest
 * passed step's rank, a run that holds the selection, and a run the person opened.
 */
export function planOf(task: Task, room: number, keep: Set<string>): Plan {
  const turn = new Set(yourTurn(task).map((step) => step.id));
  const steps = inOrder(task);
  let shown: Shown[] = steps.map((step) => ({
    id: step.id,
    kind: KINDS[step.type],
    step,
    run: [step],
    turn: turn.has(step.id),
    ...lookOf(step, task, turn),
  }));
  const all = foldDecisions(shown, edgesOf(steps));
  shown = all.shown;
  const edges = all.edges;
  const laid = place(shown, edges);
  const tall = laid.height * 0.85 > room - 120;
  if (shown.length < 15 && !tall) return { shown, edges, laid, folded: new Map() };

  const byId = new Map(shown.map((item) => [item.id, item]));
  const passedCode = (id: string) => {
    const item = byId.get(id);
    return !!item && item.kind === "step" && passedLook(item.look);
  };
  const numbers = (id: string) => Number(numberOf((byId.get(id) as Shown).step, task)) || 0;
  const newest = Math.max(0, ...shown.filter((item) => passedCode(item.id)).map((item) => numbers(item.id)));
  const runs: string[][][] = [];
  let run: string[][] = [];
  const flush = () => {
    if (run.flat().length >= 3) runs.push(run);
    run = [];
  };
  for (const rank of laid.ranks) {
    const foldable =
      rank.length > 0 && rank.every(passedCode) && !rank.some((id) => numbers(id) === newest);
    if (foldable) run.push(rank);
    else flush();
  }
  flush();
  const folded = new Map<string, string[]>();
  for (const ranks of runs) {
    const ids = ranks.flat();
    const key = `fold:${ids[0]}`;
    if (ids.some((id) => keep.has(id)) || keep.has(key)) continue;
    folded.set(key, ids);
  }
  if (!folded.size) return { shown, edges, laid, folded };
  const into = new Map<string, string>();
  for (const [key, ids] of folded) for (const id of ids) into.set(id, key);
  const next: Shown[] = [];
  for (const item of shown) {
    const key = into.get(item.id);
    if (!key) next.push(item);
    else if (!next.some((one) => one.id === key)) {
      const run = (folded.get(key) ?? []).map((id) => (byId.get(id) as Shown).step);
      next.push({ id: key, kind: "stack", step: item.step, run, look: "done", station: "done", turn: false });
    }
  }
  const seen = new Set<string>();
  const nextEdges = edges
    .map(({ from, to }) => ({ from: into.get(from) ?? from, to: into.get(to) ?? to }))
    .filter(({ from, to }) => {
      const id = `${from}>${to}`;
      if (from === to || seen.has(id)) return false;
      seen.add(id);
      return true;
    });
  return { shown: next, edges: nextEdges, laid: place(next, nextEdges), folded };
}

/** The class of an edge: dashed is planned, solid is written, green is proven. */
export function edgeClass(from: Shown, to: Shown): "kept" | "planned" | "doubt" {
  if (from.look === "fail") return "doubt";
  if (passedLook(from.look) && (passedLook(to.look) || ["you", "work", "fail"].includes(to.look)))
    return "kept";
  return "planned";
}

const DRAW: Record<string, number> = { planned: 0, doubt: 1, kept: 2 };

// ---------------------------------------------------------------- nodes

type Context = {
  task: Task;
  selected: string | null;
  tabStop: string | null;
  onSelect: (id: string) => void;
  onMenu: (id: string) => void;
  onKey: (id: string, event: KeyboardEvent<HTMLButtonElement>) => void;
  onFocusNode: (id: string) => void;
  onOpenRun: (key: string, ids: string[]) => void;
};
type NodeData = { item: Shown; port: string; ctx: Context };
type PlanNodeType = Node<NodeData, "plan">;

const lozenge = (w: number, h: number, tip = 18) =>
  `M${tip} .5L${w - tip} .5L${w - 0.5} ${h / 2}L${w - tip} ${h - 0.5}L${tip} ${h - 0.5}L.5 ${h / 2}Z`;

const fileName = (path: string) => path.split("/").pop() ?? path;

/** Edges are drawn from the layout's own points; the handles only let React Flow draw them at all. */
const Ends = () => (
  <>
    <Handle type="target" position={Position.Top} isConnectable={false} className="hand" />
    <Handle type="source" position={Position.Bottom} isConnectable={false} className="hand" />
  </>
);

function PlanNode({ data }: NodeProps<PlanNodeType>) {
  const { item, ctx, port } = data;
  const { task, selected } = ctx;
  const step = item.step;
  if (item.kind === "stack") {
    const first = numberOf(item.run[0] as Step, task).trim();
    const last = numberOf(item.run[item.run.length - 1] as Step, task).trim();
    return (
      <>
        <button
          className="node n-stack n-done n-calm"
          data-fold={item.id}
          tabIndex={ctx.tabStop === item.id ? 0 : -1}
          aria-label={`Steps ${first} to ${last} passed. Show them`}
          title={item.run.map((one) => one.title).join("\n")}
          onClick={() => ctx.onOpenRun(item.id, item.run.map((one) => one.id))}
          onKeyDown={(event) => ctx.onKey(item.id, event)}
          onFocus={() => ctx.onFocusNode(item.id)}
        >
          <Station kind="done" size="mid" />
          <b>
            Steps {first} to {last} passed
          </b>
          <span className="nstat">Show</span>
        </button>
        {port && <span className={`port ${port}`} />}
        <Ends />
      </>
    );
  }
  if (item.kind === "decisions") {
    const count = item.run.length;
    const inside = item.run.some((one) => one.id === selected);
    return (
      <>
        <button
          className={`node n-decisions n-${item.look} n-calm${inside ? " n-sel" : ""}`}
          data-fold={item.id}
          aria-pressed={inside}
          aria-label={`${count} decisions, ${item.look === "done" ? "made" : "proposed"}`}
          tabIndex={ctx.tabStop === item.id ? 0 : -1}
          title={item.run.map((one) => one.title).join("\n")}
          onClick={() => ctx.onSelect((item.run[0] as Step).id)}
          onKeyDown={(event) => ctx.onKey(item.id, event)}
          onFocus={() => ctx.onFocusNode(item.id)}
        >
          <svg className="shape" width={SIZES.decisions[0]} height={SIZES.decisions[1]} aria-hidden="true">
            <path d={lozenge(...SIZES.decisions)} strokeLinejoin="round" />
          </svg>
          <Station kind={item.station} size="mid" />
          <b>{count} decisions</b>
          <span className="dim">{item.look === "done" ? "made" : "proposed"}</span>
          <span className="nstat">Read</span>
        </button>
        {port && <span className={`port ${port}`} />}
        <Ends />
      </>
    );
  }
  const { words, tone } = statusOf(step, task);
  const number = numberOf(step, task).trim();
  const quiet = isQuietDecision(step) && !item.turn;
  const kind =
    step.type === "code" ? `Step ${number}` : step.type === "goal" ? "Goal" : TYPE_NAMES[step.type];
  const name = [kind, step.title, words.toLowerCase()].filter(Boolean).join(", ");
  const redoing = !!task.redo && task.redo.state !== "done" && step.cause ? `n-redo n-${step.cause}` : "";
  const classes = [
    "node",
    `n-${item.kind}`,
    `n-${item.look}`,
    item.turn ? "n-turn" : "n-calm",
    quiet ? "decided" : "",
    selected === step.id ? "n-sel" : "",
    redoing,
  ]
    .filter(Boolean)
    .join(" ");
  const common = {
    className: classes,
    "data-step": step.id,
    "aria-pressed": selected === step.id,
    "aria-label": name,
    title: `${step.title}${words ? `. ${words}` : ""}${quiet && step.answer && words !== step.answer ? `. ${step.answer}` : ""}`,
    tabIndex: ctx.tabStop === step.id ? 0 : -1,
    onClick: () => ctx.onSelect(step.id),
    onFocus: () => ctx.onFocusNode(step.id),
    onKeyDown: (event: KeyboardEvent<HTMLButtonElement>) => {
      if (event.key.toLowerCase() === "m" && step.type === "code") ctx.onMenu(step.id);
      else ctx.onKey(step.id, event);
    },
  };
  const menu = step.type === "code" && (step.status === "planned" || step.status === "later") && (
    <button
      className="quiet small more"
      aria-label={`Change the plan for ${step.title}`}
      title="Change the plan (M)"
      tabIndex={-1}
      onClick={() => ctx.onMenu(step.id)}
    >
      ⋯
    </button>
  );
  let body: ReactNode;
  switch (item.kind) {
    case "goal":
      body = (
        <>
          <Station kind={item.station} />
          <span className="gtext">
            <span className="kind">Goal</span>
            <span className="ntitle">{step.title}</span>
          </span>
        </>
      );
      break;
    case "decision": {
      const [w, h] = SIZES.decision;
      const by = step.options.length || step.question;
      const said =
        item.look === "you"
          ? "Decision, needs your answer"
          : item.look === "proposed"
            ? by && step.answer
              ? `Your answer: ${step.answer}`
              : "Decision, proposed"
            : item.look === "work"
              ? "Decision, updating"
              : by && step.answer
                ? `Your answer: ${step.answer}`
                : "Decided for you";
      body = (
        <>
          <svg className="shape" width={w} height={h} aria-hidden="true">
            <path d={lozenge(w, h)} strokeLinejoin="round" />
          </svg>
          <Station kind={item.station} size="mid" />
          <span className="gtext">
            <span className="kind clip">{said}</span>
            <span className="ntitle">{step.title}</span>
          </span>
        </>
      );
      break;
    }
    case "check":
    case "command": {
      const command = step.type === "check" ? task.check || "No check command" : step.command;
      body = (
        <>
          <span className="well">
            <Icon name="term" />
          </span>
          <span className="nbody">
            <span className="ntitle">{step.type === "check" ? "Build and test" : step.title}</span>
            <span className="cmd">{command}</span>
          </span>
          <span className={`nstat tone-${tone}`}>
            {item.look !== "planned" && item.look !== "proposed" && <Station kind={item.station} size="mid" />}
            {words}
          </span>
        </>
      );
      break;
    }
    case "pr":
      body = (
        <>
          <Icon name="branch" />
          <span className="ntitle">Pull request</span>
          <span className="nstat">{words}</span>
        </>
      );
      break;
    default: {
      const counts = step.counts;
      const file = step.paths[0];
      body = (
        <>
          <span className="ntop">
            <Station kind={item.station} size="mid" />
            <span>{kind}</span>
            {counts && step.written && (counts[0] > 0 || counts[1] > 0) && (
              <span className="cnt">
                {counts[0] > 0 && <span className="plus">+{counts[0]}</span>}
                {counts[1] > 0 && <span className="minus">−{counts[1]}</span>}
              </span>
            )}
          </span>
          <span className="ntitle">{step.title}</span>
          <span className="nstat">
            <span className={`word tone-${tone}`}>{words}</span>
            {file && (
              <span className="file">
                {fileName(file)}
                {step.paths.length > 1 ? ` +${step.paths.length - 1}` : ""}
              </span>
            )}
          </span>
        </>
      );
    }
  }
  return (
    <>
      <button {...common}>{body}</button>
      {menu}
      {port && <span className={`port ${port}`} />}
      <Ends />
    </>
  );
}

// ---------------------------------------------------------------- edges

type EdgeData = { points: Point[]; cls: string; primary: boolean };
type PlanEdgeType = Edge<EdgeData, "plan">;

function PlanEdge({ data }: EdgeProps<PlanEdgeType>) {
  const cls = data?.cls ?? "planned";
  const was = useRef(cls);
  const [filling, setFilling] = useState(false);
  useEffect(() => {
    if (was.current === "planned" && cls === "kept") {
      setFilling(true);
      const timer = window.setTimeout(() => setFilling(false), 340);
      was.current = cls;
      return () => window.clearTimeout(timer);
    }
    was.current = cls;
    return undefined;
  }, [cls]);
  if (!data) return null;
  const end = data.points[data.points.length - 1] as Point;
  return (
    <g className={`pe ${cls}`}>
      <path
        className={`edge ${cls} ${filling ? "filling" : ""}`}
        d={roundedPath(data.points)}
        pathLength={filling ? 1 : undefined}
      />
      {data.primary && <path className={`head ${cls}`} d={`M${end[0] - 5} ${end[1] - 3}h10l-5 8.5z`} />}
    </g>
  );
}

const nodeTypes = { plan: PlanNode };
const edgeTypes = { plan: PlanEdge };

// ---------------------------------------------------------------- the canvas

export type GraphProps = {
  task: Task;
  selected: string | null;
  onSelect: (id: string) => void;
  onMenu: (id: string) => void;
  /** Counts up each time the person asks to see the selected node. */
  go: number;
  /** Changes when a pane beside the canvas opens or closes. */
  frame: string;
  /** The bar at the top centre, if any, and how far down the plan starts because of it. */
  top?: (info: { parallel: number }) => ReactNode;
  topLeft?: ReactNode;
  topRight?: ReactNode;
  bottomRight?: ReactNode;
  children?: ReactNode;
};

const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

function Canvas(props: GraphProps) {
  const { task, selected, onSelect, onMenu } = props;
  const flow = useReactFlow<PlanNodeType, PlanEdgeType>();
  const wrap = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState({ w: 0, h: 0 });
  const [keep, setKeep] = useState<Set<string>>(new Set());

  // A folded run opened by the person stays open while the selection is in it.
  const opened = useRef<{ key: string; ids: string[] } | null>(null);
  useEffect(() => {
    const run = opened.current;
    if (run && selected && !run.ids.includes(selected)) {
      opened.current = null;
      setKeep(new Set());
    }
  }, [selected]);
  const keepNow = useMemo(() => {
    const ids = new Set(keep);
    if (selected) ids.add(selected);
    return ids;
  }, [keep, selected]);

  const plan = useMemo(() => planOf(task, room.h || 800, keepNow), [task, room.h, keepNow]);
  const { shown, laid } = plan;
  const byId = useMemo(() => new Map(shown.map((item) => [item.id, item])), [shown]);
  const shape = useMemo(
    () => JSON.stringify([...laid.nodes.values()].map((node) => [node.id, node.x, node.y])),
    [laid],
  );

  const anchorId = useMemo(() => {
    const turn = yourTurn(task)[0]?.id;
    const working = task.steps.find((step) => step.type === "code" && step.status === "working")?.id;
    const planned = task.steps.find((step) => step.type === "code" && step.status === "planned")?.id;
    for (const id of [turn, working, planned]) {
      if (!id) continue;
      if (laid.nodes.has(id)) return id;
      const key = [...plan.folded].find(([, ids]) => ids.includes(id))?.[0];
      if (key) return key;
    }
    return null;
  }, [task, laid, plan.folded]);

  const startBar = props.top?.({ parallel: 0 }) != null;
  const fit = useCallback(
    (duration: number) => {
      const at = wrap.current;
      if (!at || !laid.width) return;
      const anchor = anchorId ? laid.nodes.get(anchorId) : undefined;
      const view = fitOf(
        { w: at.clientWidth, h: at.clientHeight },
        { w: laid.width, h: laid.height },
        anchor ? { x: anchor.cx, y: anchor.y + anchor.h / 2 } : null,
        startBar ? 72 : 60,
      );
      void flow.setViewport(view, { duration: still() ? 0 : duration });
    },
    [flow, laid, anchorId, startBar],
  );

  // The plan is fitted until the person pans or zooms, and again when they ask.
  const auto = useRef(true);
  const first = useRef(true);
  useLayoutEffect(() => {
    if (!auto.current) return;
    fit(first.current ? 0 : 200);
    first.current = false;
  }, [shape, anchorId, props.frame, startBar, fit]);

  const fitRef = useRef(fit);
  fitRef.current = fit;
  useEffect(() => {
    const at = wrap.current;
    if (!at) return;
    let last = 0;
    let frame = 0;
    const watcher = new ResizeObserver(() => {
      setRoom({ w: at.clientWidth, h: at.clientHeight });
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const now = performance.now();
        if (auto.current) fitRef.current(now - last < 300 ? 0 : 200);
        last = now;
      });
    });
    watcher.observe(at);
    return () => {
      watcher.disconnect();
      cancelAnimationFrame(frame);
    };
  }, []);

  // Asked to show the selected node: it is brought into view if it is not.
  const show = useCallback(
    (id: string | null, always = false) => {
      const at = wrap.current;
      if (!id || !at) return;
      const key = laid.nodes.has(id) ? id : [...plan.folded].find(([, ids]) => ids.includes(id))?.[0];
      const node = key ? laid.nodes.get(key) : undefined;
      if (!node) return;
      const { x, y, zoom } = flow.getViewport();
      const left = node.x * zoom + x;
      const top = node.y * zoom + y;
      const inside =
        left >= 12 && top >= 56 && left + node.w * zoom <= at.clientWidth - 12 && top + node.h * zoom <= at.clientHeight - 56;
      if (inside && !always) return;
      auto.current = false;
      void flow.setCenter(node.cx, node.y + node.h / 2, { zoom, duration: still() ? 0 : 200 });
    },
    [flow, laid, plan.folded],
  );
  useEffect(() => {
    if (props.go) requestAnimationFrame(() => show(selected));
  }, [props.go]);

  // Keyboard: arrows walk the chart, one Tab stop for all of it.
  const tabStop = selected && laid.nodes.has(selected) ? selected : (shown[0]?.id ?? null);
  const walk = useCallback(
    (id: string, event: KeyboardEvent<HTMLButtonElement>) => {
      const node = laid.nodes.get(id);
      if (!node) return;
      let to: string | undefined;
      const xOf = (other: string) => laid.nodes.get(other)?.cx ?? 0;
      if (event.key === "ArrowDown")
        to = plan.edges.filter((edge) => edge.from === id).map((edge) => edge.to).sort((a, b) => xOf(a) - xOf(b))[0];
      else if (event.key === "ArrowUp") {
        const from = plan.edges.filter((edge) => edge.to === id).map((edge) => edge.from);
        to = from.find((other) => xOf(other) === node.cx) ?? from.sort((a, b) => xOf(a) - xOf(b))[0];
      } else if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
        const row = (laid.ranks[node.rank] ?? []).slice().sort((a, b) => xOf(a) - xOf(b));
        to = row[row.indexOf(id) + (event.key === "ArrowLeft" ? -1 : 1)];
      } else if (event.key === "Home") to = shown[0]?.id;
      else if (event.key === "End") to = shown[shown.length - 1]?.id;
      if (!to) return;
      event.preventDefault();
      const button = wrap.current?.querySelector<HTMLButtonElement>(
        `[data-step="${CSS.escape(to)}"], [data-fold="${CSS.escape(to)}"]`,
      );
      button?.focus();
    },
    [laid, plan.edges, shown],
  );
  const onFocusNode = useCallback(
    (id: string) => {
      const at = document.activeElement;
      if (at instanceof HTMLElement && at.matches(":focus-visible")) show(id);
    },
    [show],
  );
  const onOpenRun = useCallback(
    (key: string, ids: string[]) => {
      opened.current = { key, ids };
      setKeep(new Set([key, ...ids]));
      const firstId = ids[0];
      if (firstId) onSelect(firstId);
    },
    [onSelect],
  );

  const ctx: Context = { task, selected, tabStop, onSelect, onMenu, onKey: walk, onFocusNode, onOpenRun };
  const outgoing = useMemo(() => {
    const has = new Map<string, string>();
    for (const { from } of plan.edges) {
      const item = byId.get(from);
      if (!item) continue;
      has.set(from, item.look === "fail" ? "doubt" : passedLook(item.look) ? "kept" : "planned");
    }
    return has;
  }, [plan.edges, byId]);
  const nodes = shown.map((item): PlanNodeType => {
    const at = laid.nodes.get(item.id) as { x: number; y: number; w: number; h: number };
    return {
      id: item.id,
      type: "plan",
      position: { x: at.x, y: at.y },
      width: at.w,
      height: at.h,
      data: { item, ctx, port: outgoing.get(item.id) ?? "" },
      draggable: false,
      selectable: false,
      connectable: false,
      focusable: false,
    };
  });
  const edges = laid.edges
    .map((line): PlanEdgeType => {
      const cls = edgeClass(byId.get(line.from) as Shown, byId.get(line.to) as Shown);
      return {
        id: `${line.from}>${line.to}`,
        source: line.from,
        target: line.to,
        type: "plan",
        data: { points: line.points, cls, primary: line.primary },
        selectable: false,
        focusable: false,
      };
    })
    .sort((a, b) => (DRAW[a.data?.cls ?? ""] ?? 0) - (DRAW[b.data?.cls ?? ""] ?? 0));

  const parallel = Math.max(
    0,
    ...laid.ranks.map((rank) => rank.filter((id) => byId.get(id)?.kind === "step").length),
  );
  const whole = !room.w || fitsWhole(room, { w: laid.width, h: laid.height }, startBar ? 72 : 60);
  const { zoom } = useViewport();

  // ⌘0 fits, ⌘+ and ⌘- zoom.
  useEffect(() => {
    const keys = (event: globalThis.KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey) || event.altKey) return;
      const at = event.target as HTMLElement;
      if (at.closest("input, textarea, .cm-editor, dialog")) return;
      if (event.key === "0") {
        event.preventDefault();
        auto.current = true;
        fit(200);
      } else if (event.key === "=" || event.key === "+") {
        event.preventDefault();
        auto.current = false;
        void flow.zoomIn({ duration: still() ? 0 : 160 });
      } else if (event.key === "-") {
        event.preventDefault();
        auto.current = false;
        void flow.zoomOut({ duration: still() ? 0 : 160 });
      }
    };
    addEventListener("keydown", keys);
    return () => removeEventListener("keydown", keys);
  }, [fit, flow]);

  return (
    <div className={`flow ${zoom < 0.6 ? "far" : ""}`} ref={wrap}>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        nodesDraggable={false}
        nodesConnectable={false}
        nodesFocusable={false}
        edgesFocusable={false}
        elementsSelectable={false}
        disableKeyboardA11y
        panOnScroll
        panOnDrag
        zoomOnPinch
        zoomOnScroll={false}
        zoomOnDoubleClick={false}
        zoomActivationKeyCode={["Meta", "Control"]}
        minZoom={0.5}
        maxZoom={1.5}
        proOptions={{ hideAttribution: true }}
        onMoveStart={(event) => {
          if (event) auto.current = false;
        }}
      >
        <Background variant={BackgroundVariant.Dots} gap={24} size={2} color="var(--dot)" className="dots" />
      </ReactFlow>
      {props.topLeft && <div className="float tl">{props.topLeft}</div>}
      {props.top?.({ parallel })}
      {props.topRight && <div className="float tr">{props.topRight}</div>}
      <div className="float bl" role="group" aria-label="Zoom">
        <button
          className="quiet icon"
          aria-label="Zoom out"
          title="Zoom out (⌘−)"
          onClick={() => {
            auto.current = false;
            void flow.zoomOut({ duration: still() ? 0 : 160 });
          }}
        >
          <Icon name="minus" />
        </button>
        <span className="zoom" aria-live="off">
          {Math.round(zoom * 100)}%
        </span>
        <button
          className="quiet icon"
          aria-label="Zoom in"
          title="Zoom in (⌘+)"
          onClick={() => {
            auto.current = false;
            void flow.zoomIn({ duration: still() ? 0 : 160 });
          }}
        >
          <Icon name="plus" />
        </button>
        <span className="sepv" />
        <button
          className="quiet icon"
          aria-label="Fit the plan in view"
          title="Fit the plan in view (⌘0)"
          onClick={() => {
            auto.current = true;
            fit(200);
          }}
        >
          <Icon name="fit" />
        </button>
      </div>
      {props.bottomRight && <div className="float br">{props.bottomRight}</div>}
      {!whole && <MiniMap plan={plan} byId={byId} room={room} onMove={() => (auto.current = false)} />}
      {props.children}
    </div>
  );
}

const MINI: Record<string, string> = {
  done: "var(--pass)",
  edited: "var(--pass)",
  you: "var(--you-fill)",
  fail: "var(--fail)",
};

/** The whole plan small, with the part in view framed. Drag to move the view. */
function MiniMap(props: {
  plan: Plan;
  byId: Map<string, Shown>;
  room: { w: number; h: number };
  onMove: () => void;
}) {
  const { laid } = props.plan;
  const flow = useReactFlow();
  const { x, y, zoom } = useViewport();
  const k = Math.min(112 / Math.max(1, laid.width), 180 / Math.max(1, laid.height));
  const w = Math.round(laid.width * k);
  const h = Math.round(laid.height * k);
  const view = {
    x: Math.max(0, (-x / zoom) * k),
    y: Math.max(0, (-y / zoom) * k),
    r: Math.min(w, ((props.room.w - x) / zoom) * k),
    b: Math.min(h, ((props.room.h - y) / zoom) * k),
  };
  const drag = useRef(false);
  const go = (event: PointerEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const px = (event.clientX - box.left) / k;
    const py = (event.clientY - box.top) / k;
    props.onMove();
    void flow.setCenter(px, py, { zoom });
  };
  return (
    <div className="minimap" aria-hidden="true">
      <svg
        width={w}
        height={h}
        onPointerDown={(event) => {
          drag.current = true;
          event.currentTarget.setPointerCapture(event.pointerId);
          go(event);
        }}
        onPointerMove={(event) => drag.current && go(event)}
        onPointerUp={() => (drag.current = false)}
      >
        {[...laid.nodes.values()].map((node) => {
          const look = props.byId.get(node.id)?.look ?? "";
          const colour = MINI[look];
          return (
            <rect
              key={node.id}
              x={node.x * k}
              y={node.y * k}
              width={node.w * k}
              height={Math.max(3, node.h * k)}
              rx={2}
              style={{ fill: colour ?? "var(--todo)", opacity: colour ? 1 : 0.55 }}
            />
          );
        })}
        <rect
          className="view"
          x={view.x}
          y={view.y}
          width={Math.max(4, view.r - view.x)}
          height={Math.max(4, view.b - view.y)}
          rx={3}
        />
      </svg>
    </div>
  );
}

export function Graph(props: GraphProps) {
  return (
    <ReactFlowProvider>
      <Canvas {...props} />
    </ReactFlowProvider>
  );
}
