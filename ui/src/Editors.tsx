import type { EditorView } from "@codemirror/view";
import { useCallback, useEffect, useRef, useState } from "react";
import { CodeDiff, ReadOnly } from "./Code";
import { familyOf, Session } from "./session";
import type { FileChange } from "./types";

/** Files that are edited together, with one language server per kind of file. */
export function Editors(props: {
  task: string;
  files: FileChange[];
  editing: boolean;
  onChange: (path: string, text: string) => void;
  onOther: (files: { path: string; seen: string; new: string }[]) => void;
}) {
  const { task, files, editing } = props;
  const [peeked, setPeeked] = useState<{ title: string; text: string } | null>(null);
  const gotView = useRef<((view: EditorView) => void) | null>(null);
  const [state, setState] = useState<
    Record<string, { session: Session; ready: "" | "ready" | "none"; why: string }>
  >({});
  const families = [
    ...new Set(files.filter((file) => file.new !== null).map((file) => familyOf(file.path))),
  ].sort();
  const wanted = editing ? families.join(" ") + "|" : "";

  const peek = useCallback(
    (title: string, text: string) =>
      new Promise<EditorView | null>((resolve) => {
        gotView.current = resolve;
        setPeeked({ title, text });
      }),
    [],
  );

  useEffect(() => {
    if (!wanted) return;
    const open: Session[] = [];
    for (const family of wanted.slice(0, -1).split(" ")) {
      const path = files.find((file) => familyOf(file.path) === family)?.path ?? "";
      const session = new Session(task, path, peek, (ready, why) =>
        setState((was) => ({ ...was, [family]: { session, ready, why } })),
      );
      open.push(session);
      setState((was) => ({ ...was, [family]: { session, ready: "", why: "" } }));
    }
    return () => {
      for (const session of open) session.close();
      setState({});
    };
    // The files themselves may change without a new server.
  }, [wanted, task, peek]);

  return (
    <>
      {editing && (
        <p className="dim help" role="status">
          {Object.entries(state).map(([family, { ready, why }]) => (
            <span key={family}>
              {ready === "ready"
                ? "Code help is on. "
                : ready === "none"
                  ? `${why || "No code help here"}: names in the repo are offered instead. `
                  : "Starting code help… "}
            </span>
          ))}
        </p>
      )}
      {files.map((file) => {
        const mine = state[familyOf(file.path)];
        return (
          <CodeDiff
            key={file.path}
            task={task}
            file={file}
            {...(editing ? { onChange: (text: string) => props.onChange(file.path, text) } : {})}
            session={mine?.session ?? null}
            ready={mine?.ready ?? ""}
            onOther={props.onOther}
          />
        );
      })}
      {peeked && (
        <div className="peek" role="dialog" aria-label={peeked.title}>
          <div className="fh">
            <span className="fname clip">{peeked.title}</span>
            <span className="tag">Read only</span>
            <span className="space" />
            <button className="quiet" autoFocus onClick={() => setPeeked(null)}>
              Close
            </button>
          </div>
          <ReadOnly
            path={peeked.title}
            text={peeked.text}
            onView={(view) => gotView.current?.(view)}
          />
        </div>
      )}
    </>
  );
}
