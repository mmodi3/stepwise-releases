// The plan's chart: ranks top to bottom, the first-written branch on the left, and edges drawn as
// orthogonal lines with rounded corners that share a trunk when they fork and merge when they join.
// Pure numbers, no React: the same input always gives the same picture.

export type Kind = "goal" | "decision" | "decisions" | "step" | "command" | "check" | "pr" | "stack";

/** Width and height of each kind. State never changes a size, so the chart only moves when the plan does. */
export const SIZES: Record<Kind, [number, number]> = {
  goal: [320, 56],
  decision: [280, 46],
  decisions: [260, 46],
  step: [240, 76],
  command: [280, 56],
  check: [280, 56],
  pr: [216, 40],
  stack: [300, 44],
};

export const RANKSEP = 40;
export const NODESEP = 40;
export const EDGESEP = 20;
/** Corner radius of the edges, and how far below the bus a joining edge merges. */
export const RADIUS = 10;

export type InNode = { id: string; w: number; h: number; index: number };
export type InEdge = { from: string; to: string };

export type Placed = { id: string; x: number; y: number; w: number; h: number; rank: number; cx: number };
export type Point = [number, number];
export type Routed = { from: string; to: string; points: Point[]; primary: boolean };
export type Laid = {
  nodes: Map<string, Placed>;
  edges: Routed[];
  ranks: string[][];
  width: number;
  height: number;
};

type Item = {
  id: string;
  w: number;
  dummy: boolean;
  index: number;
  rank: number;
  up: string[];
  down: string[];
  x: number;
};

/** Longest path from the top: a step sits one rank below the deepest step it needs. */
function rankOf(nodes: InNode[], edges: InEdge[]): Map<string, number> {
  const rank = new Map<string, number>();
  const into = new Map<string, number>(nodes.map((node) => [node.id, 0]));
  const out = new Map<string, string[]>(nodes.map((node) => [node.id, []]));
  for (const { from, to } of edges) {
    into.set(to, (into.get(to) ?? 0) + 1);
    out.get(from)?.push(to);
  }
  const ready = nodes.filter((node) => !into.get(node.id)).map((node) => node.id);
  for (const id of ready) rank.set(id, 0);
  while (ready.length) {
    const id = ready.shift() as string;
    for (const to of out.get(id) ?? []) {
      rank.set(to, Math.max(rank.get(to) ?? 0, (rank.get(id) ?? 0) + 1));
      const left = (into.get(to) ?? 1) - 1;
      into.set(to, left);
      if (!left) ready.push(to);
    }
  }
  // A loop should never happen; if it does, what is in it goes at the bottom rather than nowhere.
  const deepest = Math.max(0, ...rank.values());
  for (const node of nodes) if (!rank.has(node.id)) rank.set(node.id, deepest + 1);
  return rank;
}

/** Nondecreasing least squares fit (pool adjacent violators). */
function monotone(target: number[]): number[] {
  const blocks: { sum: number; count: number }[] = [];
  for (const value of target) {
    blocks.push({ sum: value, count: 1 });
    while (blocks.length > 1) {
      const last = blocks[blocks.length - 1] as { sum: number; count: number };
      const before = blocks[blocks.length - 2] as { sum: number; count: number };
      if (before.sum / before.count <= last.sum / last.count) break;
      before.sum += last.sum;
      before.count += last.count;
      blocks.pop();
    }
  }
  return blocks.flatMap((block) => Array<number>(block.count).fill(block.sum / block.count));
}

const gap = (a: Item, b: Item) => (a.w + b.w) / 2 + (a.dummy || b.dummy ? EDGESEP : NODESEP);

/** Where an item would like to be, from its neighbours on one side. */
function wish(item: Item, near: string[], items: Map<string, Item>): number {
  if (!near.length) return item.x;
  const all = near.map((id) => items.get(id) as Item).sort((a, b) => a.x - b.x);
  const middle = all.length >> 1;
  if (all.length % 2) return (all[middle] as Item).x;
  const a = all[middle - 1] as Item;
  const b = all[middle] as Item;
  // A long edge stays straight: an item lines up under the edge passing through, not between.
  if (a.dummy !== b.dummy) return a.dummy ? a.x : b.x;
  return (a.x + b.x) / 2;
}

/** Moves a rank as close to where its items want to be as their order and spacing allow. */
function settle(rank: Item[], wishes: number[]) {
  const offsets: number[] = [];
  let at = 0;
  rank.forEach((item, index) => {
    if (index) at += gap(rank[index - 1] as Item, item);
    offsets.push(at);
  });
  const fitted = monotone(wishes.map((value, index) => value - (offsets[index] as number)));
  rank.forEach((item, index) => {
    item.x = (fitted[index] as number) + (offsets[index] as number);
  });
}

export function layout(nodes: InNode[], edges: InEdge[]): Laid {
  const known = new Set(nodes.map((node) => node.id));
  const lines = edges.filter(({ from, to }) => known.has(from) && known.has(to) && from !== to);
  const rank = rankOf(nodes, lines);
  const items = new Map<string, Item>();
  for (const node of nodes)
    items.set(node.id, {
      id: node.id,
      w: node.w,
      dummy: false,
      index: node.index,
      rank: rank.get(node.id) ?? 0,
      up: [],
      down: [],
      x: 0,
    });

  // Edges longer than one rank pass through a point in each rank between.
  const through = new Map<string, string[]>();
  for (const { from, to } of lines) {
    const a = items.get(from) as Item;
    const b = items.get(to) as Item;
    const chain = [from];
    for (let r = a.rank + 1; r < b.rank; r++) {
      const id = `${from}>${to}#${r}`;
      items.set(id, { id, w: 0, dummy: true, index: a.index + 0.5, rank: r, up: [], down: [], x: 0 });
      chain.push(id);
    }
    chain.push(to);
    through.set(`${from}>${to}`, chain.slice(1, -1));
    for (let i = 1; i < chain.length; i++) {
      (items.get(chain[i - 1] as string) as Item).down.push(chain[i] as string);
      (items.get(chain[i] as string) as Item).up.push(chain[i - 1] as string);
    }
  }

  const depth = Math.max(0, ...[...items.values()].map((item) => item.rank));
  const ranks: Item[][] = Array.from({ length: depth + 1 }, () => []);
  for (const item of items.values()) ranks[item.rank]?.push(item);
  for (const row of ranks) row.sort((a, b) => a.index - b.index);

  // Order within a rank: under what it comes from, then by step number. Down, up, down.
  const position = new Map<string, number>();
  const number = (row: Item[]) => row.forEach((item, at) => position.set(item.id, at));
  ranks.forEach(number);
  const sortBy = (row: Item[], side: "up" | "down") => {
    const key = new Map(
      row.map((item) => {
        const near = item[side];
        const mean = near.length
          ? near.reduce((sum, id) => sum + (position.get(id) ?? 0), 0) / near.length
          : (position.get(item.id) ?? 0);
        return [item.id, mean] as const;
      }),
    );
    row.sort((a, b) => (key.get(a.id) ?? 0) - (key.get(b.id) ?? 0) || a.index - b.index);
    number(row);
  };
  for (let r = 1; r <= depth; r++) sortBy(ranks[r] as Item[], "up");
  for (let r = depth - 1; r >= 0; r--) sortBy(ranks[r] as Item[], "down");
  for (let r = 1; r <= depth; r++) sortBy(ranks[r] as Item[], "up");

  // Across: packed and centred first, then each rank moves under or over its neighbours.
  for (const row of ranks) {
    let at = 0;
    row.forEach((item, index) => {
      if (index) at += gap(row[index - 1] as Item, item);
      item.x = at;
    });
    const shift = at / 2;
    for (const item of row) item.x -= shift;
  }
  const sweep = (r: number, side: "up" | "down") => {
    const row = ranks[r] as Item[];
    settle(
      row,
      row.map((item) => wish(item, item[side], items)),
    );
  };
  for (let round = 0; round < 6; round++) {
    for (let r = 1; r <= depth; r++) sweep(r, "up");
    for (let r = depth - 1; r >= 0; r--) sweep(r, "down");
  }
  for (let r = 1; r <= depth; r++) sweep(r, "up");
  // Half pixels blur the lines.
  for (const item of items.values()) item.x = Math.round(item.x);

  // Down: each rank as tall as its tallest node, shorter ones centred in it.
  const size = new Map(nodes.map((node) => [node.id, node]));
  const tops: number[] = [];
  const heights = ranks.map((row) =>
    Math.max(0, ...row.filter((item) => !item.dummy).map((item) => size.get(item.id)?.h ?? 0)),
  );
  let y = 0;
  heights.forEach((height, r) => {
    tops[r] = y;
    y += height + RANKSEP;
  });
  const height = Math.max(0, y - RANKSEP);
  const left = Math.min(...[...items.values()].map((item) => item.x - item.w / 2));
  const right = Math.max(...[...items.values()].map((item) => item.x + item.w / 2));

  const placed = new Map<string, Placed>();
  for (const node of nodes) {
    const item = items.get(node.id) as Item;
    const top = (tops[item.rank] ?? 0) + ((heights[item.rank] ?? 0) - node.h) / 2;
    const cx = item.x - left;
    placed.set(node.id, { id: node.id, x: cx - node.w / 2, y: top, w: node.w, h: node.h, rank: item.rank, cx });
  }

  // Edges: down from the source, along the bus above each rank, down into the target.
  const into = new Map<string, InEdge[]>();
  for (const line of lines) into.set(line.to, [...(into.get(line.to) ?? []), line]);
  const routed: Routed[] = [];
  for (const [to, all] of into) {
    const b = placed.get(to) as Placed;
    const lastX = (line: InEdge) => {
      const chain = through.get(`${line.from}>${line.to}`) ?? [];
      const last = chain[chain.length - 1];
      return last ? (items.get(last) as Item).x - left : (placed.get(line.from) as Placed).cx;
    };
    const primary = all.find((line) => lastX(line) === b.cx) ?? all[0];
    for (const line of all) {
      const a = placed.get(line.from) as Placed;
      const xs = [a.cx, ...(through.get(`${line.from}>${to}`) ?? []).map((id) => (items.get(id) as Item).x - left), b.cx];
      const points: Point[] = [[a.cx, a.y + a.h]];
      let x = a.cx;
      for (let r = a.rank + 1; r <= b.rank; r++) {
        const bus = (tops[r] ?? 0) - RANKSEP / 2;
        const next = xs[r - a.rank] as number;
        if (next !== x) {
          points.push([x, bus], [next, bus]);
          x = next;
        }
      }
      const isPrimary = line === primary;
      const busY = (tops[b.rank] ?? 0) - RANKSEP / 2;
      points.push(isPrimary ? [b.cx, b.y - 6] : [b.cx, busY + RADIUS]);
      routed.push({ from: line.from, to, points: simplify(points), primary: isPrimary });
    }
  }
  return {
    nodes: placed,
    edges: routed,
    ranks: ranks.map((row) => row.filter((item) => !item.dummy).map((item) => item.id)),
    width: right - left,
    height,
  };
}

/** Drops repeated points and points in the middle of a straight run. */
function simplify(points: Point[]): Point[] {
  const out: Point[] = [];
  for (const point of points) {
    const last = out[out.length - 1];
    if (last && last[0] === point[0] && last[1] === point[1]) continue;
    const before = out[out.length - 2];
    if (
      last &&
      before &&
      ((before[0] === last[0] && last[0] === point[0]) || (before[1] === last[1] && last[1] === point[1]))
    )
      out.pop();
    out.push(point);
  }
  return out;
}

/** An orthogonal line through the points, with rounded corners. */
export function roundedPath(points: Point[], radius = RADIUS): string {
  const first = points[0];
  if (!first) return "";
  const parts = [`M${first[0]} ${first[1]}`];
  const n = points.length;
  for (let i = 1; i < n - 1; i++) {
    const [px, py] = points[i - 1] as Point;
    const [x, y] = points[i] as Point;
    const [nx, ny] = points[i + 1] as Point;
    const d1 = Math.abs(x - px) + Math.abs(y - py);
    const d2 = Math.abs(nx - x) + Math.abs(ny - y);
    const r = Math.min(radius, i === 1 ? d1 : d1 / 2, i === n - 2 ? d2 : d2 / 2);
    const ax = x + ((px - x) / d1) * r;
    const ay = y + ((py - y) / d1) * r;
    const bx = x + ((nx - x) / d2) * r;
    const by = y + ((ny - y) / d2) * r;
    parts.push(`L${ax} ${ay}Q${x} ${y} ${bx} ${by}`);
  }
  const last = points[n - 1] as Point;
  parts.push(`L${last[0]} ${last[1]}`);
  return parts.join("");
}

export type Fit = { x: number; y: number; zoom: number };

const PAD = { top: 60, bottom: 60, side: 32 };
/** Below this the plan is not shrunk further: type stays readable and the view stands on a node. */
export const LEAST_ZOOM = 0.85;

/** True when the whole plan fits the canvas at 85% or more. */
export function fitsWhole(canvas: { w: number; h: number }, plan: { w: number; h: number }, top = PAD.top): boolean {
  const zoom = Math.min(1, (canvas.h - top - PAD.bottom) / plan.h, (canvas.w - 2 * PAD.side) / plan.w);
  return Math.floor(zoom * 100) / 100 >= LEAST_ZOOM;
}

/**
 * Where the plan sits in a canvas of w by h. Never above 100%, so type is its true size. If the
 * whole plan fits at 85% or more it is shown whole and centred; if not, the width is fitted as far
 * as it can be and the view stands on the anchor: 47% down the canvas and centred across, without
 * leaving empty canvas above the top or beside the sides.
 */
export function fitOf(
  canvas: { w: number; h: number },
  plan: { w: number; h: number },
  anchor: { x: number; y: number } | null,
  top = PAD.top,
): Fit {
  const room = { w: Math.max(1, canvas.w - 2 * PAD.side), h: Math.max(1, canvas.h - top - PAD.bottom) };
  let zoom = Math.floor(Math.min(1, room.h / plan.h, room.w / plan.w) * 100) / 100;
  if (zoom >= LEAST_ZOOM) {
    return {
      zoom,
      x: Math.round((canvas.w - plan.w * zoom) / 2),
      y: Math.round(top + Math.max(0, (room.h - plan.h * zoom) / 2)),
    };
  }
  zoom = Math.max(LEAST_ZOOM, Math.min(1, Math.floor((room.w / plan.w) * 100) / 100));
  const wide = plan.w * zoom > room.w;
  const middle = (canvas.w - plan.w * zoom) / 2;
  const x = !wide
    ? middle
    : anchor === null
      ? PAD.side
      : Math.min(PAD.side, Math.max(canvas.w - PAD.side - plan.w * zoom, canvas.w / 2 - anchor.x * zoom));
  const wanted = anchor === null ? top : canvas.h * 0.47 - anchor.y * zoom;
  const y = Math.min(top, Math.max(canvas.h - PAD.bottom - plan.h * zoom, wanted));
  return { zoom, x: Math.round(x), y: Math.round(y) };
}
