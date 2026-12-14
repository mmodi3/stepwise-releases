import { useEffect, useRef, useState, type ReactNode } from "react";
import { get, post, useAction } from "./api";
import { Problem } from "./Dialog";
import { Editors } from "./Editors";
import { Note } from "./Note";
import { Pull } from "./Pull";
import type { Details, Edits, FileChange, Step, Task } from "./types";
import { numberOf, statusOf, TYPE_NAMES } from "./words";

export type PanelProps = {
  task: Task;
  step: Step;
  output: string;
  onShowLine: () => void;
  onSelect: (id: string) => void;
  onDone: () => void;
  onWide: (wide: boolean) => void;
};

export function Panel(props: PanelProps) {
  const { task, step } = props;
  const { words, tone } = statusOf(step, task);
  return (
    <>
      <div className="head">
        <span className={`kind ${step.type}`}>{TYPE_NAMES[step.type]}</span>
        {step.mine && <span className="dim">Yours</span>}
        {step.pasted && <span className="dim">From your plan</span>}
        {step.label && <span className="label">{step.label}</span>}
        <button className="link" onClick={props.onShowLine}>
          Show in chat
        </button>
      </div>
      <h2>
        {numberOf(step, task)}
        {step.title}
      </h2>
      {words && step.type !== "decision" && (
        <div className={words === "Your turn" ? "dim" : tone}>{words}</div>
      )}
      {step.why && <p className="dim">{step.why}</p>}
      <Body {...props} />
    </>
  );
}

function Body(props: PanelProps) {
  switch (props.step.type) {
    case "decision":
      return <DecisionBody {...props} />;
    case "command":
      return <CommandBody {...props} />;
    case "code":
      return <CodeBody {...props} />;
    case "check":
      return <CheckBody {...props} />;
    case "pr":
      return <Pull task={props.task} onSelect={props.onSelect} />;
    default:
      return <p className="plain">{props.step.note}</p>;
  }
}

function useDetails(task: Task, step: Step) {
  const [details, setDetails] = useState<Details | null>(null);
  const { error, run } = useAction();
  const version = [
    step.id,
    step.revision,
    step.status,
    step.result,
    task.redo?.state,
    task.redo?.caused.length,
    task.redo?.pending,
  ].join(" ");
  useEffect(() => {
    let old = false;
    void run(async () => {
      const found = await get<Details>(`tasks/${task.id}/steps/${step.id}`);
      if (!old) setDetails(found);
    });
    return () => {
      old = true;
    };
  }, [task.id, version]);
  return { details: details?.id === step.id ? details : null, error };
}

function Output({ title, text }: { title: string; text: string }) {
  return text ? (
    <>
      <h3>{title}</h3>
      <pre className="output" tabIndex={0}>
        {text}
      </pre>
    </>
  ) : null;
}

function Foot({ children }: { children: ReactNode }) {
  return <div className="foot row">{children}</div>;
}

function DecisionBody(props: PanelProps) {
  const { task, step, onDone } = props;
  const { details } = useDetails(task, step);
  const isRoot = !!task.redo && task.redo.state !== "done" && task.redo.roots.includes(step.id);
  const [text, setText] = useState("");
  const [changing, setChanging] = useState(false);
  const { busy, error, run } = useAction();
  const open = step.status === "waiting";
  const answer = async (said: string) => {
    const what = open ? "answer" : "change";
    if (await run(() => post(`tasks/${task.id}/steps/${step.id}/${what}`, { text: said }))) {
      setChanging(false);
      onDone();
    }
  };
  return (
    <>
      {step.question && <p className="plain question">{step.question}</p>}
      {step.answer && <p className="plain">{step.answer}</p>}
      {step.note && <p className="plain dim">{step.note}</p>}
      {(open || changing) && (
        <>
          <div className="answers">
            {step.options.map((option) => (
              <button key={option} disabled={busy} onClick={() => void answer(option)}>
                {option}
              </button>
            ))}
          </div>
          <form
            className="wide"
            onSubmit={(event) => {
              event.preventDefault();
              if (text.trim()) void answer(text);
            }}
          >
            <textarea
              aria-label="Your own answer"
              placeholder={step.options.length ? "Or say it your way" : "Your answer"}
              rows={2}
              value={text}
              onChange={(event) => setText(event.target.value)}
            />
            <div className="row">
              <button className="go" disabled={busy || !text.trim()}>
                {open ? "Answer" : "Change the answer"}
              </button>
              {changing && (
                <button type="button" onClick={() => setChanging(false)}>
                  Cancel
                </button>
              )}
            </div>
          </form>
        </>
      )}
      {step.status === "done" && !changing && (
        <div className="row">
          <button onClick={() => setChanging(true)}>Change this decision</button>
        </div>
      )}
      <Problem text={error} />
      {isRoot && (
        <>
          <RedoSummary {...props} details={details} />
          <Foot>
            <RedoButtons task={task} count={details?.caused.length ?? 0} onDone={onDone} />
          </Foot>
        </>
      )}
    </>
  );
}

function CommandBody({ task, step, output, onDone }: PanelProps) {
  const { details } = useDetails(task, step);
  const { busy, error, run } = useAction();
  const act = async (what: string, body?: object) => {
    if (await run(() => post(`tasks/${task.id}/steps/${step.id}/${what}`, body))) onDone();
  };
  const running = step.status === "working";
  return (
    <>
      <p className="plain">{step.note}</p>
      <pre className="output">{step.command}</pre>
      <p className="dim">Runs in the safe copy. Files it changes come back for you to review.</p>
      <Output title="Output" text={running ? output : (details?.output ?? "")} />
      <Problem text={error} />
      {step.status === "waiting" && (
        <Foot>
          <button className="go" id="accept" disabled={busy} onClick={() => void act("allow")}>
            Run it
          </button>
          <Note
            open="Decline"
            id="reject"
            send="Decline"
            busy={busy}
            onSend={(text) => void act("decline", { text })}
          />
        </Foot>
      )}
    </>
  );
}

function CheckBody({ task, step, output }: PanelProps) {
  const { details } = useDetails(task, step);
  return (
    <>
      {step.note && <p>{step.note}</p>}
      {step.command && <pre className="output">{step.command}</pre>}
      <Output
        title={task.building ? task.building : "Last output"}
        text={task.building ? output : (details?.output ?? "")}
      />
    </>
  );
}

const same = (a: string | null, b: string | null) => (a ?? "") === (b ?? "");

/** What the person types for one step: kept on the computer until it is sent. */
function useDraft(task: string, step: string, details: Details | null, base: FileChange[]) {
  const [edits, setEdits] = useState<Edits>({});
  const [dropped, setDropped] = useState<Edits | null>(null);
  const loaded = useRef("");
  const sent = useRef(false);
  const version = details ? `${details.id} ${details.revision} ${details.status}` : "";
  useEffect(() => {
    if (!details || loaded.current === version) return;
    const kept = details.draft;
    const unsent = loaded.current.startsWith(`${details.id} `) ? edits : {};
    loaded.current = version;
    if (sent.current) {
      sent.current = false;
      setEdits({});
      return;
    }
    if (kept && kept.revision === details.revision) {
      setEdits(kept.edits);
      return;
    }
    const lost = kept?.edits ?? unsent;
    setDropped(Object.keys(lost).length ? lost : null);
    setEdits({});
  }, [version]);

  const changed = Object.fromEntries(
    Object.entries(edits).filter(([path, edit]) => {
      const file = base.find((known) => known.path === path);
      return file ? !same(file.new, edit.new) : edit.seen !== edit.new;
    }),
  );
  const timer = useRef<number | undefined>(undefined);
  const save = (next: Edits) => {
    window.clearTimeout(timer.current);
    const body = { revision: details?.revision ?? 0, edits: next };
    const url = `tasks/${task}/steps/${step}/draft`;
    timer.current = window.setTimeout(() => void post(url, body).catch(() => undefined), 400);
  };
  return {
    changed,
    dropped,
    dirty: Object.keys(changed).length > 0,
    set: (path: string, seen: string | null, text: string) =>
      setEdits((was) => {
        const next = { ...was, [path]: { seen, new: text } };
        save(next);
        return next;
      }),
    clear: () => setEdits({}),
    /** The step changes because of this, so nothing is lost when it does. */
    sending: () => {
      sent.current = true;
      window.clearTimeout(timer.current);
    },
    failed: () => {
      sent.current = false;
    },
    forget: () => setDropped(null),
  };
}

function CodeBody(props: PanelProps) {
  const { task, step, output, onDone, onWide } = props;
  const { details, error: missing } = useDetails(task, step);
  const [editing, setEditing] = useState(false);
  const { busy, error, run, clear } = useAction();
  const redoing = !!task.redo && task.redo.state !== "done";

  const waiting = step.status === "waiting";
  const failed = step.status === "failed";
  // A step that is written is edited from what is in the safe copy now.
  const later = step.written && !waiting && !failed && (step.status === "done" || redoing);
  const canEdit = waiting || failed || (later && step.status !== "working");
  const base = !details ? [] : later ? details.now : details.files;
  const draft = useDraft(task.id, step.id, details, base);
  const version = `${step.id} ${details?.revision} ${details?.status}`;

  // The editors start from the draft once, and own the text after that.
  const [start, setStart] = useState<{ version: string; files: FileChange[] }>({
    version: "",
    files: [],
  });
  const extra = Object.keys(draft.changed).filter((path) => !base.some((f) => f.path === path));
  const wanted = `${version} ${editing} ${extra.join()}`;
  useEffect(() => {
    if (!details) return;
    const files = base.map((file) => ({ ...file, new: draft.changed[file.path]?.new ?? file.new }));
    for (const path of extra) {
      const edit = draft.changed[path];
      if (edit) files.push({ path, old: edit.seen, new: edit.new, source: "", size: 0 });
    }
    setStart({ version: wanted, files });
  }, [wanted, details]);
  useEffect(clear, [version]);
  useEffect(() => {
    onWide(editing);
  }, [editing]);

  const act = async (what: string, body: object) => {
    draft.sending();
    const done = await run(() => post(`tasks/${task.id}/steps/${step.id}/${what}`, body));
    if (!done) draft.failed();
    if (done) {
      draft.clear();
      setEditing(false);
      onDone();
    }
    return done;
  };
  const accept = () => act("accept", { revision: details?.revision, edits: draft.changed });
  const reject = (text: string) => void act("reject", { text });
  const ask = (text: string) =>
    void run(() => post(`tasks/${task.id}/message`, { text, step: step.id }));
  const needs = step.needs.flatMap((id) => task.steps.filter((other) => other.id === id));
  const users = task.steps.filter((other) => other.needs.includes(step.id) && other.id !== "check");
  const links = (
    <>
      {needs.length + users.length > 0 && (
        <p className="dim links">
          {needs.length > 0 && "Needs "}
          <Links steps={needs} onSelect={props.onSelect} />
          {needs.length > 0 && users.length > 0 && ". "}
          {users.length > 0 && "Used by "}
          <Links steps={users} onSelect={props.onSelect} />
        </p>
      )}
      {step.checked && <p className="dim">The agent checked: {step.checked}</p>}
    </>
  );
  const talk = (
    <Note open="Ask about this step" id="talk" send="Ask" hint="A question or a wish. It decides nothing." busy={busy} onSend={ask} />
  );

  if (!step.revision)
    return (
      <>
        <h3>Plan</h3>
        <pre className="sketch">{step.note || "No sketch yet."}</pre>
        {step.paths.length > 0 && <p className="dim">{step.paths.join(", ")}</p>}
        {links}
        <Foot>{talk}</Foot>
        <Problem text={error} />
      </>
    );
  const isRoot = redoing && task.redo?.roots.includes(step.id);
  return (
    <>
      <p className="plain">{step.note}</p>
      {links}
      <FoundList step={step} />
      {step.status === "working" && <Output title={task.building} text={output} />}
      {failed && <Output title="Why the check failed" text={details?.output ?? ""} />}
      {!details && !missing && <p className="dim">Loading…</p>}
      {draft.dropped && (
        <div className="note bad" role="alert">
          The step changed, so your unsent edit was dropped. Its text:
          {Object.entries(draft.dropped).map(([path, edit]) => (
            <details key={path}>
              <summary>{path}</summary>
              <pre className="output">{edit.new}</pre>
            </details>
          ))}
          <div className="row">
            <button onClick={draft.forget}>I have it</button>
          </div>
        </div>
      )}
      {isRoot && !editing && <RedoSummary {...props} details={details} />}
      {!isRoot && redoing && (details?.redo_files.length ?? 0) > 0 && !editing && (
        <>
          <h3>{step.cause === "added" ? "Added by your edit" : "Changed by your edit"}</h3>
          <Editors
            task={task.id}
            files={details?.redo_files ?? []}
            editing={false}
            onChange={() => undefined}
            onOther={() => undefined}
          />
        </>
      )}
      {(editing || !redoing || !details?.redo_files.length) && (
        <>
          {editing && <h3>Change the new code. Removed lines stay as they are.</h3>}
          <Editors
            key={editing ? start.version : version}
            task={task.id}
            files={editing ? start.files : later ? (details?.files ?? []) : start.files}
            editing={editing}
            onChange={(path, text) => {
              const file = base.find((known) => known.path === path);
              const seen = file ? (later || failed ? file.new : file.old) : draft.changed[path]?.seen;
              draft.set(path, seen ?? null, text);
            }}
            onOther={(files) => {
              for (const file of files) draft.set(file.path, file.seen, file.new);
            }}
          />
        </>
      )}
      <Problem text={missing || error} />
      <Foot>
        {isRoot && !editing && (
          <RedoButtons task={task} count={details?.caused.length ?? 0} onDone={onDone} />
        )}
        {waiting && (
          <button
            className="go"
            id="accept"
            title="Shift+A"
            disabled={busy || !details}
            onClick={() => void accept()}
          >
            {draft.dirty ? "Accept with my edits" : "Accept"}
          </button>
        )}
        {failed && (
          <button className="go" disabled={busy || !draft.dirty} onClick={() => void accept()}>
            Save my edit and check
          </button>
        )}
        {later && editing && (
          <button
            className="go"
            disabled={busy || !draft.dirty}
            onClick={() => void act("edit", { edits: draft.changed })}
          >
            Apply edit
          </button>
        )}
        {canEdit && (
          <button id="edit" title="E" aria-pressed={editing} onClick={() => setEditing(!editing)}>
            {editing ? "Stop editing" : "Edit"}
          </button>
        )}
        {waiting && (
          <Note open="Ask for a change" id="reject" send="Send back" busy={busy} onSend={reject} />
        )}
        {failed && (
          <>
            <Note open="Ask the agent to fix it" id="reject" send="Send" busy={busy} onSend={reject} />
            <button disabled={busy} onClick={() => void act("keep", {})}>
              Keep it and go on
            </button>
          </>
        )}
        {later && !editing && (
          <Note
            open="Reopen"
            id="reject"
            send="Reopen"
            busy={busy}
            onSend={(text) => void act("reopen", { text })}
          />
        )}
        {talk}
        {draft.dirty && <span className="dim">Your edit is kept until you send it.</span>}
      </Foot>
      {step.status === "done" && step.result && step.result !== "not run" && (
        <details>
          <summary>Check output</summary>
          <pre className="output">{details?.output}</pre>
        </details>
      )}
    </>
  );
}

function Links({ steps, onSelect }: { steps: Step[]; onSelect: (id: string) => void }) {
  return steps.map((step, index) => (
    <span key={step.id}>
      {index > 0 && ", "}
      <button className="link" onClick={() => onSelect(step.id)}>
        {step.title}
      </button>
    </span>
  ));
}

/** Code this step's change reaches, and what the agent made of it. */
function FoundList({ step }: { step: Step }) {
  if (!step.found.length) return null;
  return (
    <details className="found" open={step.found.some((found) => found.fix !== false)}>
      <summary>Code it reaches: {step.found.length}</summary>
      {step.found.map((found) => (
        <div key={found.id} className="place">
          <span className="label">{found.label}</span> <code>{found.path}</code>{" "}
          <span className="dim">
            {found.fix === null
              ? "Not looked at yet"
              : found.fix
                ? "Gets its own step"
                : "Checked: no change"}
          </span>
          {found.why && <div className="dim">{found.why}</div>}
          {found.lines.slice(0, 2).map(([number, text]) => (
            <code key={number} className="line-of">
              {number}: {text}
            </code>
          ))}
        </div>
      ))}
    </details>
  );
}

/** The edit, everything it caused, and one answer for all of it. */
function RedoSummary(props: PanelProps & { details: Details | null }) {
  const { task, details } = props;
  const redo = task.redo;
  if (!redo || !details) return null;
  const count = details.caused.length;
  const ready = redo.complete && redo.state !== "checking";
  const none = () => undefined;
  return (
    <div className="redo">
      {details.redo_files.length > 0 && (
        <>
          <h3>Your edit</h3>
          <Editors task={task.id} files={details.redo_files} editing={false} onChange={none} onOther={none} />
        </>
      )}
      <h3>
        {ready ? "Your edit also changed" : "So far your edit also changed"} {count}{" "}
        {count === 1 ? "place" : "places"}
      </h3>
      {details.caused.map((other) => (
        <div key={other.id} className="item">
          <button className="link" onClick={() => props.onSelect(other.id)}>
            <b>{other.title}</b>
          </button>{" "}
          <span className="dim">
            {other.cause === "added" ? "added" : other.was_accepted ? "was accepted" : "changed"}
          </span>
          {other.label && <span className="label">{other.label}</span>}
          <Editors task={task.id} files={other.files} editing={false} onChange={none} onOther={none} />
        </div>
      ))}
      {redo.state === "failed" && (
        <p className="note bad">The check fails with this edit. The last good version is kept.</p>
      )}
      {redo.state === "failed" && <Output title="Why" text={details.output} />}
    </div>
  );
}

function RedoButtons({ task, count, onDone }: { task: Task; count: number; onDone: () => void }) {
  const { busy, error, run } = useAction();
  const redo = task.redo;
  if (!redo) return null;
  const ready = redo.complete && redo.state !== "checking";
  const act = async (what: string) => {
    if (await run(() => post(`tasks/${task.id}/redo/${what}`))) onDone();
  };
  return (
    <>
      <Problem text={error} />
        <button
          className="go"
          id="accept"
          title="Shift+A"
          disabled={busy || !ready}
          onClick={() => void act("accept")}
        >
          {redo.state === "checking"
            ? "Checking…"
            : !ready
              ? "Updating…"
              : redo.state === "failed"
                ? "Check again"
                : count
                  ? `Accept edit and ${count} ${count === 1 ? "change" : "changes"}`
                  : "Accept edit"}
        </button>
        {redo.state === "failed" && (
          <button disabled={busy} onClick={() => void act("keep")}>
            Keep it and go on
          </button>
        )}
        <button disabled={busy} onClick={() => void act("undo")}>
          Undo all
        </button>
    </>
  );
}
