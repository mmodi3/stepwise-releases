import { Chunk } from "@codemirror/merge";
import { Text } from "@codemirror/state";
import type { FileChange } from "./types";

export type Counts = { plus: number; minus: number };

const textOf = (text: string | null) => Text.of((text ?? "").split("\n"));

/** Lines a chunk covers in one document, from its start up to but not over its end. */
function linesIn(doc: Text, from: number, to: number): number {
  if (to <= from) return 0;
  const end = Math.min(to, doc.length);
  const last = end > from ? doc.lineAt(Math.max(from, end - 1)).number : doc.lineAt(from).number;
  return last - doc.lineAt(Math.min(from, doc.length)).number + 1;
}

/** How many lines a change adds and removes, counted as the diff shows them. */
export function countLines(old: string | null, now: string | null): Counts {
  if (old === null && now === null) return { plus: 0, minus: 0 };
  const a = textOf(old);
  const b = textOf(now);
  if (old === null) return { plus: (now ?? "") === "" ? 0 : b.lines - (now?.endsWith("\n") ? 1 : 0), minus: 0 };
  if (now === null) return { plus: 0, minus: old === "" ? 0 : a.lines - (old.endsWith("\n") ? 1 : 0) };
  let plus = 0;
  let minus = 0;
  for (const chunk of Chunk.build(a, b)) {
    plus += linesIn(b, chunk.fromB, chunk.toB);
    minus += linesIn(a, chunk.fromA, chunk.toA);
  }
  return { plus, minus };
}

export function countFiles(files: FileChange[]): Counts {
  return files.reduce(
    (sum, file) => {
      if (file.source) return sum;
      const { plus, minus } = countLines(file.old, file.new);
      return { plus: sum.plus + plus, minus: sum.minus + minus };
    },
    { plus: 0, minus: 0 },
  );
}

/** "+9 −1", leaving out a count that is zero. */
export function CountsView({ counts }: { counts: Counts }) {
  return (
    <span className="counts">
      {counts.plus > 0 && <span className="plus">+{counts.plus}</span>}
      {counts.minus > 0 && <span className="minus">−{counts.minus}</span>}
    </span>
  );
}

/** What happened to a file, in one word. */
export const tagOf = (file: FileChange) =>
  file.old === null ? "New file" : file.new === null ? "Deleted" : "Changed";
