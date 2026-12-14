import dagre from "@dagrejs/dagre";
import {
  Handle,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import { useEffect, useMemo, useRef } from "react";
import type { Step, Task } from "./types";
import {
  isQuietDecision,
  numberOf,
  PHASE_NAMES,
  phaseStates,
  statusOf,
  TYPE_NAMES,
  yourTurn,
} from "./words";

const WIDTH = 216;
const CHIP = 24;

/** Only what needs the person is big. */
type Weight = "full" | "middle" | "small";
const HEIGHTS: Record<Weight, number> = { full: 108, middle: 62, small: 34 };

export function weightOf(step: Step, turn: Set<string>): Weight {
  if (turn.has(step.id)) return "full";
  if (["goal", "check", "pr"].includes(step.type)) return "small";
  if (["done", "declined", "later"].includes(step.status) && step.cause === "") return "small";
  if (step.status === "done") return "small";
  return "middle";
}

type Shown = { step: Step; weight: Weight; chips: Step[]; height: number };
type Place = { x: number; y: number };

/** Decisions nobody has to make sit on the first step they drive. */
function arrange(task: Task, turn: Set<string>): Shown[] {
  const chips = new Map<string, Step[]>();
  for (const step of task.steps) {
    if (!isQuietDecision(step) || turn.has(step.id)) continue;
    const home =
      task.steps.find((other) => other.type !== "decision" && other.needs.includes(step.id))?.id ??
      "goal";
    chips.set(home, [...(chips.get(home) ?? []), step]);
  }
  return task.steps
    .filter((step) => !isQuietDecision(step) || turn.has(step.id))
    .map((step) => {
      const weight = weightOf(step, turn);
      const mine = chips.get(step.id) ?? [];
      return { step, weight, chips: mine, height: HEIGHTS[weight] + mine.length * CHIP };
    });
}

/** What each box comes after. A box that needs nothing comes after the goal. */
function edgesOf(shown: Shown[]): { from: string; to: string }[] {
  const known = new Set(shown.map(({ step }) => step.id));
  return shown.flatMap(({ step }) => {
    if (step.type === "goal") return [];
    const needs = step.needs.filter((need) => known.has(need));
    return (needs.length ? needs : ["goal"]).map((from) => ({ from, to: step.id }));
  });
}

function layout(shape: string): Map<string, Place> {
  const [boxes, edges] = JSON.parse(shape) as [
    [string, number][],
    { from: string; to: string }[],
  ];
  const graph = new dagre.graphlib.Graph();
  graph.setGraph({ rankdir: "TB", nodesep: 24, ranksep: 34 });
  graph.setDefaultEdgeLabel(() => ({}));
  for (const [id, height] of boxes) graph.setNode(id, { width: WIDTH, height });
  for (const { from, to } of edges) graph.setEdge(from, to);
  dagre.layout(graph);
  return new Map(
    boxes.map(([id, height]) => {
      const { x, y } = graph.node(id) as Place;
      return [id, { x: x - WIDTH / 2, y: y - height / 2 }];
    }),
  );
}

type BoxData = Shown & {
  task: Task;
  selected: string | null;
  onSelect: (id: string) => void;
  onMenu: (id: string) => void;
};
type BoxNode = Node<BoxData, "box">;

function Box({ data }: NodeProps<BoxNode>) {
  const { step, task, weight, chips, selected } = data;
  const flow = useReactFlow();
  const { words, tone } = statusOf(step, task);
  const place = step.type === "decision" ? step.question : step.paths[0];
  const detail = step.type === "command" ? step.command : (place ?? "");
  const looked = step.found.filter((found) => found.fix === false).length;
  const mark = weight === "small" && step.status === "done" && step.type !== "goal" ? "✓ " : "";
  return (
    <>
      <Handle type="target" position={Position.Top} isConnectable={false} />
      {chips.map((chip) => (
        <button
          key={chip.id}
          className={`decided ${chip.status === "redo" ? "busy" : ""} ${chip.cause}`}
          data-step={chip.id}
          aria-pressed={selected === chip.id}
          title={`Decision: ${chip.title}. ${chip.answer}`}
          onClick={() => data.onSelect(chip.id)}
        >
          {chip.title}
        </button>
      ))}
      <button
        className={`box ${step.type} ${tone} ${weight} ${step.status === "later" ? "off" : ""} ${task.redo && task.redo.state !== "done" ? step.cause : ""}`}
        style={{ height: HEIGHTS[weight] }}
        aria-pressed={selected === step.id}
        data-step={step.id}
        title={weight === "small" ? `${step.title}. ${words}` : undefined}
        onClick={() => data.onSelect(step.id)}
        onFocus={(event) => {
          if (!event.currentTarget.matches(":focus-visible")) return;
          const node = flow.getNode(step.id);
          if (node)
            void flow.setCenter(node.position.x + WIDTH / 2, node.position.y + data.height / 2, {
              zoom: flow.getZoom(),
            });
        }}
        onKeyDown={(event) => {
          if (event.key.toLowerCase() === "m" && step.type === "code") data.onMenu(step.id);
        }}
      >
        {weight !== "small" && (
          <span className="kind">
            {TYPE_NAMES[step.type]}
            {weight === "full" && (
              <span className="phases">
                {phaseStates(step).map(({ phase, state }) => (
                  <span
                    key={phase}
                    className={`phase ${state}`}
                    title={`${PHASE_NAMES[phase]}: ${state}`}
                  >
                    {PHASE_NAMES[phase]}
                  </span>
                ))}
              </span>
            )}
            {weight === "middle" && <i className={tone}>{words}</i>}
          </span>
        )}
        <strong>
          {mark}
          {numberOf(step, task)}
          {step.title}
        </strong>
        {weight === "small" ? (
          <i className={tone}>{step.type === "check" || step.type === "pr" || step.cause || tone === "bad" ? words : ""}</i>
        ) : (
          <>
            {weight === "full" && (
              <small>
                {detail}
                {step.paths.length > 1 ? ` +${step.paths.length - 1}` : ""}
              </small>
            )}
            {weight === "full" && <i className={tone}>{words}</i>}
          </>
        )}
        {weight !== "small" && looked > 0 && (
          <span className="looked" title="Code it reaches that needs no change">
            {looked} checked
          </span>
        )}
      </button>
      {step.type === "code" && (step.status === "planned" || step.status === "later") && (
        <button
          className="more"
          aria-label={`Change the plan for ${step.title}`}
          title="Change the plan (M)"
          onClick={() => data.onMenu(step.id)}
        >
          ⋯
        </button>
      )}
      <Handle type="source" position={Position.Bottom} isConnectable={false} />
    </>
  );
}

const nodeTypes = { box: Box };

type GraphProps = {
  task: Task;
  selected: string | null;
  onSelect: (id: string) => void;
  onMenu: (id: string) => void;
  /** Counts up each time the person asks to see the selected box. */
  go: number;
};

function Canvas(props: GraphProps) {
  const { task, selected, onSelect, onMenu } = props;
  const flow = useReactFlow();
  const turn = useMemo(() => new Set(yourTurn(task).map((step) => step.id)), [task]);
  const shown = useMemo(() => arrange(task, turn), [task, turn]);
  const lines = useMemo(() => edgesOf(shown), [shown]);
  const shape = JSON.stringify([shown.map(({ step, height }) => [step.id, height]), lines]);
  const places = useMemo(() => layout(shape), [shape]);

  const nodes = useMemo(
    () =>
      shown.map((box): BoxNode => {
        const data = { ...box, task, selected, onSelect, onMenu };
        const position = places.get(box.step.id) ?? { x: 0, y: 0 };
        return {
          id: box.step.id,
          type: "box",
          position,
          data,
          width: WIDTH,
          height: box.height,
        };
      }),
    [shown, task, places, selected, onSelect, onMenu],
  );
  const edges = useMemo(() => {
    const lit = new Set(
      task.redo && task.redo.state !== "done"
        ? task.steps.filter((s) => s.cause && s.cause !== "same").map((s) => s.id)
        : [],
    );
    return lines.map(
      ({ from, to }): Edge => ({
        id: `${from}>${to}`,
        source: from,
        target: to,
        className:
          lit.has(from) && lit.has(to) ? "edit" : from === selected || to === selected ? "near" : "",
      }),
    );
  }, [lines, task, selected]);

  // Small graphs are shown whole. In big ones, what needs the person comes first.
  const first = [...turn][0];
  const count = shown.length;
  const seen = useRef("");
  useEffect(() => {
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const duration = still ? 0 : 250;
    const frame = requestAnimationFrame(() => {
      const target = props.go ? selected : first;
      const box = target && flow.getNode(target);
      if ((count > 12 || props.go) && box) {
        void flow.setCenter(box.position.x + WIDTH / 2, box.position.y + 60, {
          zoom: Math.max(flow.getZoom(), 0.8),
          duration,
        });
      } else if (seen.current !== shape) {
        void flow.fitView({ padding: 0.08, minZoom: 0.45, maxZoom: 1, duration });
      }
      seen.current = shape;
    });
    return () => cancelAnimationFrame(frame);
  }, [shape, first, props.go, flow, count]);

  // When the window or its panes change size, a small graph is fitted again.
  const wrap = useRef<HTMLDivElement>(null);
  const counted = useRef(count);
  counted.current = count;
  useEffect(() => {
    const at = wrap.current;
    if (!at) return;
    let first = true;
    let frame = 0;
    const watcher = new ResizeObserver(() => {
      if (first) {
        first = false;
        return;
      }
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (counted.current <= 12) void flow.fitView({ padding: 0.08, minZoom: 0.45, maxZoom: 1, duration: 0 });
      });
    });
    watcher.observe(at);
    return () => {
      watcher.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [flow]);

  return (
    <div className="flow" ref={wrap}>
    <ReactFlow
      nodes={nodes}
      edges={edges}
      nodeTypes={nodeTypes}
      nodesDraggable={false}
      nodesConnectable={false}
      nodesFocusable={false}
      edgesFocusable={false}
      elementsSelectable={false}
      minZoom={0.15}
      maxZoom={1.5}
      proOptions={{ hideAttribution: true }}
    />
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
