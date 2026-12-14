import { useEffect, useState } from "react";
import { get, post, useAction } from "./api";
import { Dialog, Problem } from "./Dialog";
import { Editors } from "./Editors";
import type { Edits, FileChange, Task } from "./types";

/** The person opens any file, changes it, and adds that as a step of their own. */
export function Own(props: { task: Task; onClose: () => void; onAdded: (id: string) => void }) {
  const { task } = props;
  const [files, setFiles] = useState<string[]>([]);
  const [find, setFind] = useState("");
  const [open, setOpen] = useState<FileChange[]>([]);
  const [edits, setEdits] = useState<Edits>({});
  const [title, setTitle] = useState("");
  const { busy, error, run } = useAction();

  useEffect(() => {
    void run(async () => {
      setFiles((await get<{ files: string[] }>(`tasks/${task.id}/files`)).files);
      const kept = await get<{ edits: Edits }>(`tasks/${task.id}/steps/own/draft`);
      for (const [path, edit] of Object.entries(kept.edits)) show(path, edit.seen, edit.new);
      setEdits(kept.edits);
    });
  }, [task.id]);

  const show = (path: string, old: string | null, text: string) =>
    setOpen((was) => [
      ...was.filter((file) => file.path !== path),
      { path, old, new: text, source: "", size: 0 },
    ]);
  const add = (path: string) =>
    run(async () => {
      const at = `tasks/${task.id}/file?path=${encodeURIComponent(path)}`;
      const { text } = await get<{ text: string | null }>(at);
      show(path, text, text ?? "");
      setFind("");
    });
  const change = (path: string, seen: string | null, text: string) => {
    const next = { ...edits, [path]: { seen, new: text } };
    setEdits(next);
    void post(`tasks/${task.id}/steps/own/draft`, { revision: 0, edits: next }).catch(
      () => undefined,
    );
  };
  const send = () =>
    run(async () => {
      const { id } = await post<{ id: string }>(`tasks/${task.id}/own`, { title, edits });
      await post(`tasks/${task.id}/steps/own/draft`, { revision: 0, edits: {} });
      props.onAdded(id);
      props.onClose();
    });

  const words = find.toLowerCase().split(/\s+/).filter(Boolean);
  const matches = files
    .filter((path) => words.every((word) => path.toLowerCase().includes(word)))
    .slice(0, 12);
  return (
    <Dialog title="Propose a change" onClose={props.onClose} wide>
      <form
        className="row"
        onSubmit={(event) => {
          event.preventDefault();
          const path = matches[0] ?? find.trim();
          if (path) void add(path);
        }}
      >
        <input
          aria-label="Find a file"
          placeholder="Find a file, or type the name of a new one"
          value={find}
          spellCheck={false}
          autoFocus
          onChange={(event) => setFind(event.target.value)}
        />
      </form>
      {find && (
        <ul className="list">
          {matches.map((path) => (
            <li key={path}>
              <button onClick={() => void add(path)}>{path}</button>
            </li>
          ))}
          {!files.includes(find.trim()) && (
            <li>
              <button onClick={() => void add(find.trim())}>New file: {find.trim()}</button>
            </li>
          )}
        </ul>
      )}
      <Editors
        task={task.id}
        files={open}
        editing
        onChange={(path, text) => {
          const file = open.find((known) => known.path === path);
          change(path, file?.old ?? null, text);
        }}
        onOther={(others) => {
          for (const other of others) {
            show(other.path, other.seen, other.new);
            change(other.path, other.seen, other.new);
          }
        }}
      />
      <Problem text={error} />
      <div className="row">
        {open.length > 0 && (
          <>
            <input
              aria-label="Name of your step"
              placeholder="What does this change do?"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
            />
            <button
              className="go"
              disabled={busy || !title.trim() || !Object.keys(edits).length}
              onClick={() => void send()}
            >
              Add as my step
            </button>
          </>
        )}
        <button onClick={props.onClose}>Close</button>
      </div>
    </Dialog>
  );
}
