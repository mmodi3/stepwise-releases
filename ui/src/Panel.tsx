import { useEffect, useRef, useState, type ReactNode } from "react";
import { get, post, useAction } from "./api";
import { countFiles, CountsView } from "./counts";
import { Problem } from "./Dialog";
import { Editors } from "./Editors";
import { Icon, type IconName } from "./Icon";
import { Note } from "./Note";
import { Pull } from "./Pull";
import { Station } from "./Station";
import type { Details, Edits, FileChange, Step, Task } from "./types";
import {
  numberOf,
  PHASE_NAMES,
  phaseStates,
  stationOf,
  statusOf,
  TYPE_NAMES,
  yourTurn,
} from "./words";

export type PanelProps = {
  task: Task;
  step: Step;
  output: string;
  wide: boolean;
  onShowLine: () => void;
  onSelect: (id: string) => void;
  onDone: () => void;
  onWide: (wide: boolean) => void;
  onClose: () => void;
};

const KIND_ICONS: Record<Step["type"], IconName> = {
  goal: "chev",
  decision: "branch",
  command: "term",
  code: "code",
  check: "term",
  pr: "branch",
};

/** What a step's kind and place are called at the top of the panel. */
function kindOf(step: Step, task: Task): string {
  if (step.type === "code") {
    const all = task.steps.filter((other) => other.type === "code").length;
    return `Code step ${numberOf(step, task).trim()} of ${all}`;
  }
  if (step.type === "check") return "The whole change";
  if (step.type === "decision") {
    const all = task.steps.filter((other) => other.type === "decision");
    if (all.length > 1) return `Decision ${all.indexOf(step) + 1} of ${all.length}`;
  }
  return TYPE_NAMES[step.type];
}

/** One plain sentence beside the status: what it means for the person. */
function sentenceOf(step: Step, task: Task): string {
  const first = task.steps.find((other) => other.type === "code")?.id === step.id;
  switch (step.status) {
    case "waiting":
      if (step.type === "decision") return "One press answers.";
      if (step.type === "command") return "Nothing runs until you say so.";
      if (step.type === "pr") return "Nothing is sent until you press it.";
      return "Nothing is kept until you accept.";
    case "failed":
      return step.type === "command" ? "" : "";
    case "planned":
      if (step.type === "code" && !task.started)
        return first
          ? "Start lets Claude Code write step 1. Nothing is written to your folder."
          : "Claude Code writes this after the steps before it.";
      return "";
    case "done":
      if (step.type === "code") return "In the safe copy.";
      return "";
    default:
      return "";
  }
}

export function Panel(props: PanelProps) {
  const { task, step } = props;
  const turn = new Set(yourTurn(task).map((one) => one.id));
  const { words, tone } = statusOf(step, task, true);
  const station = stationOf(step, task, turn);
  const sentence = sentenceOf(step, task);
  const phases = step.type === "code" || step.type === "command" ? phaseStates(step) : [];
  return (
    <>
      <div className="phead">
        <div className="kindrow">
          <Icon name={KIND_ICONS[step.type]} />
          <span>{kindOf(step, task)}</span>
          {step.mine && <span className="tag">Yours</span>}
          {step.pasted && <span className="tag">From your plan</span>}
          {step.label && <span className="tag">{step.label}</span>}
          <span className="space" />
          {phases.length > 0 && (
            <span className="phases" aria-label="Phases">
              {phases.map(({ phase, state }) => (
                <span
                  key={phase}
                  className={`${state} ${state === "now" && station === "fail" ? "bad" : ""}`}
                  title={`${PHASE_NAMES[phase]}: ${state}`}
                >
                  {PHASE_NAMES[phase]}
                </span>
              ))}
            </span>
          )}
          <button
            className="quiet icon"
            title="Close (Esc)"
            aria-label="Close the step panel"
            onClick={props.onClose}
          >
            <Icon name="close" />
          </button>
        </div>
        <h2 className="ptitle">{step.title}</h2>
        {words && (
          <div className="statrow">
            <Station kind={station} />
            <span className={`tone-${tone}`}>{words}</span>
            {sentence && <span className="sub">{sentence}</span>}
          </div>
        )}
      </div>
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
      return (
        <div className="pbody">
          <Pull task={props.task} onSelect={props.onSelect} />
        </div>
      );
    default:
      return (
        <div className="pbody">
          <p className="plain desc">{props.step.note}</p>
        </div>
      );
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

/** Output of a run: a block with its command, or a title over it. */
export function Output(props: { title: string; text: string; open?: boolean; bad?: boolean }) {
  if (!props.text) return null;
  return (
    <details className={`outblock ${props.bad ? "bad" : ""}`} open={props.open ?? true}>
      <summary>{props.title}</summary>
      <pre className="output" tabIndex={0}>
        {props.text}
      </pre>
    </details>
  );
}

/** The bar at the foot of the panel: what the default does, then the buttons, default last. */
function ActionBar({ what, children }: { what?: ReactNode; children?: ReactNode }) {
  return (
    <div className="actions">
      {what && <p className="what">{what}</p>}
      <div className="btns">{children}</div>
    </div>
  );
}

const Kbd = ({ children }: { children: string }) => <kbd aria-hidden="true">{children}</kbd>;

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
  const asking = open || changing;
  const others = task.steps.filter((other) => other.type === "decision");
  const turn = new Set(yourTurn(task).map((one) => one.id));
  return (
    <>
      <div className="pbody">
        {step.question && <p className="plain question">{step.question}</p>}
        {step.answer && !open && (
          <p className="plain answer">
            <Station kind="forkd" size="tiny" />
            {step.answer}
          </p>
        )}
        {step.note && <p className="plain dim desc">{step.note}</p>}
        {asking && step.options.length > 0 && (
          <div className="answers" role="group" aria-label="Answers">
            {step.options.map((option) => (
              <button key={option} className="large" disabled={busy} onClick={() => void answer(option)}>
                {option}
              </button>
            ))}
          </div>
        )}
        <Problem text={error} />
        {isRoot && <RedoSummary {...props} details={details} />}
        {others.length > 1 && (
          <nav className="others" aria-label="All decisions">
            <h3>All decisions</h3>
            {others.map((other) => (
              <button
                key={other.id}
                className="quiet"
                aria-current={other.id === step.id}
                onClick={() => props.onSelect(other.id)}
              >
                <Station kind={stationOf(other, task, turn)} size="tiny" />
                {other.title}
              </button>
            ))}
          </nav>
        )}
      </div>
      {isRoot ? (
        <ActionBar what="Accept keeps your answer and everything it changed, if the check passes.">
          <RedoButtons task={task} count={details?.caused.length ?? 0} onDone={onDone} />
        </ActionBar>
      ) : asking ? (
        <ActionBar>
          <form
            className="answerform"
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
            <div className="btns">
              {changing && (
                <button type="button" className="large" onClick={() => setChanging(false)}>
                  Cancel
                </button>
              )}
              <span className="space" />
              <button className="primary large" disabled={busy || !text.trim()}>
                {open ? "Answer" : "Change the answer"}
              </button>
            </div>
          </form>
        </ActionBar>
      ) : (
        step.status === "done" && (
          <ActionBar what="Changing it updates the steps it drives. Nothing is kept until you accept.">
            <button className="large" onClick={() => setChanging(true)}>
              Change this decision
            </button>
          </ActionBar>
        )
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
  const ask = (text: string) =>
    void run(() => post(`tasks/${task.id}/message`, { text, step: step.id }));
  const running = step.status === "working";
  return (
    <>
      <div className="pbody">
        {step.note && <p className="plain desc">{step.note}</p>}
        <pre className="command">{step.command}</pre>
        <p className="dim">Runs in the safe copy. Files it changes come back for you to review.</p>
        <Output
          title={running ? "Output so far" : "Output"}
          text={running ? output : (details?.output ?? "")}
          bad={step.status === "failed"}
        />
        <Problem text={error} />
      </div>
      {step.status === "waiting" && (
        <ActionBar what="Run it runs this command in the safe copy. Your folder is not touched.">
          <Note open="Decline" id="reject" send="Decline" busy={busy} onSend={(text) => void act("decline", { text })} />
          <Note
            open="Ask about this step"
            id="talk"
            send="Ask"
            quiet
            hint="A question or a wish. It decides nothing."
            busy={busy}
            onSend={ask}
          />
          <span className="space" />
          <button className="primary large wide-default" id="accept" disabled={busy} onClick={() => void act("allow")}>
            Run it
          </button>
        </ActionBar>
      )}
    </>
  );
}

function CheckBody({ task, step, output }: PanelProps) {
  const { details } = useDetails(task, step);
  return (
    <div className="pbody">
      {step.note && <p className="desc">{step.note}</p>}
      {step.command && <pre className="command">{step.command}</pre>}
      <Output
        title={task.building ? task.building : "Last output"}
        text={task.building ? output : (details?.output ?? "")}
        bad={step.status === "failed"}
      />
    </div>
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

/** "Accept writes this to the safe copy and runs <check>." */
function AcceptSentence({ task, what = "Accept" }: { task: Task; what?: string }) {
  return task.check ? (
    <>
      {what} writes this to the safe copy and runs <code>{task.check}</code>. Your folder is not
      touched.
    </>
  ) : (
    <>
      {what} writes this to the safe copy. No check command is set, so nothing is run. Your folder
      is not touched.
    </>
  );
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
  const check = users.length === 0 ? task.steps.filter((other) => other.id === "check") : [];
  const deps = (
    <>
      {needs.length + users.length + check.length > 0 && (
        <div className="deps">
          {needs.length > 0 && (
            <div className="deprow">
              <span className="lab">Needs</span>
              <span className="chiplist">
                <Links steps={needs} task={task} onSelect={props.onSelect} />
              </span>
              {users.length + check.length === 0 && (
                <button className="link showline" onClick={props.onShowLine}>
                  Show in chat
                </button>
              )}
            </div>
          )}
          {users.length + check.length > 0 && (
            <div className="deprow">
              <span className="lab">Used by</span>
              <span className="chiplist">
                <Links steps={[...users, ...check]} task={task} onSelect={props.onSelect} />
              </span>
              <button className="link showline" onClick={props.onShowLine}>
                Show in chat
              </button>
            </div>
          )}
        </div>
      )}
      {step.checked && <p className="dim">The agent checked: {step.checked}</p>}
    </>
  );
  const talk = (
    <Note
      open="Ask about this step"
      id="talk"
      send="Ask"
      quiet
      hint="A question or a wish. It decides nothing."
      busy={busy}
      onSend={ask}
    />
  );

  if (!step.revision)
    return (
      <>
        <div className="pbody">
          {deps}
          <h3>Plan</h3>
          <pre className="sketch">{step.note || "No sketch yet."}</pre>
          {step.paths.length > 0 && (
            <>
              <h3>Files it is expected to change</h3>
              <ul className="filelist">
                {step.paths.map((path) => (
                  <li key={path}>
                    <span className="fname">{path}</span>
                  </li>
                ))}
              </ul>
            </>
          )}
          {step.status === "working" && <Output title={task.building || "Writing"} text={output} />}
          <Problem text={error} />
        </div>
        <ActionBar
          what={
            !task.started
              ? null
              : step.status === "working"
                ? "Claude Code is writing this and running its check in the safe copy."
                : "Claude Code writes this when the steps it needs are kept."
          }
        >
          {talk}
        </ActionBar>
      </>
    );
  const isRoot = redoing && task.redo?.roots.includes(step.id);
  const files = editing ? start.files : later ? (details?.files ?? []) : start.files;
  const counts = countFiles(details ? (later ? details.files : details.files) : []);
  const fileCount = details ? (later ? details.files : details.files).length : 0;

  let what: ReactNode = null;
  if (isRoot && !editing)
    what = "Accept keeps your edit and everything it changed, if the check passes. Undo all puts every step back.";
  else if (waiting) what = <AcceptSentence task={task} what={draft.dirty ? "Accept with my edits" : "Accept"} />;
  else if (failed)
    what = editing ? (
      <AcceptSentence task={task} what="Save my edit and check" />
    ) : (
      "The check failed, so the last good version is kept. Fix it yourself, keep it as it is, or ask the agent."
    );
  else if (later && editing) what = <AcceptSentence task={task} what="Apply edit" />;
  else if (step.status === "working")
    what = "Claude Code is writing this and running its check in the safe copy.";
  if (draft.dirty && !isRoot) what = <>{what} Your edit is kept until you send it.</>;

  return (
    <>
      <div className="pbody">
        {step.note && <p className="plain desc">{step.note}</p>}
        {deps}
        <FoundList step={step} />
        {step.status === "working" && <Output title={task.building || "Writing"} text={output} />}
        {failed && <FailedNote task={task} step={step} />}
        {failed && <Output title="Why the check failed" text={details?.output ?? ""} bad />}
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
            {details && !editing && fileCount > 0 && (
              <div className="filesum">
                <h3>
                  {fileCount} {fileCount === 1 ? "file" : "files"}
                </h3>
                <CountsView counts={counts} />
              </div>
            )}
            {editing && <h3>Change the new code. Removed lines stay as they are.</h3>}
            <Editors
              key={editing ? start.version : version}
              task={task.id}
              files={files}
              editing={editing}
              onChange={(path, text) => {
                const file = base.find((known) => known.path === path);
                const seen = file ? (later || failed ? file.new : file.old) : draft.changed[path]?.seen;
                draft.set(path, seen ?? null, text);
              }}
              onOther={(changed) => {
                for (const file of changed) draft.set(file.path, file.seen, file.new);
              }}
            />
          </>
        )}
        <Problem text={missing || error} />
        {step.status === "done" && step.result && step.result !== "not run" && (
          <details className="outblock">
            <summary>Check output</summary>
            <pre className="output">{details?.output}</pre>
          </details>
        )}
      </div>
      <ActionBar what={what}>
        {isRoot && !editing && (
          <RedoButtons task={task} count={details?.caused.length ?? 0} onDone={onDone} />
        )}
        {canEdit && !(isRoot && !editing) && (
          <button
            id="edit"
            className="large"
            title="E"
            aria-keyshortcuts="E"
            aria-pressed={editing}
            onClick={() => setEditing(!editing)}
          >
            {editing ? "Stop editing" : "Edit"}
            {!editing && <Kbd>E</Kbd>}
          </button>
        )}
        {waiting && !editing && (
          <Note open="Ask for a change" id="reject" send="Send back" busy={busy} onSend={reject} />
        )}
        {failed && !editing && (
          <button className="large" disabled={busy} onClick={() => void act("keep", {})}>
            Keep it and go on
          </button>
        )}
        {later && !editing && !isRoot && (
          <Note
            open="Reopen"
            id="reject"
            send="Reopen"
            busy={busy}
            onSend={(text) => void act("reopen", { text })}
          />
        )}
        {!(isRoot && !editing) && talk}
        <span className="space" />
        {waiting && (
          <button
            className="go large wide-default"
            id="accept"
            title="Shift+A"
            aria-keyshortcuts="Shift+A"
            disabled={busy || !details}
            onClick={() => void accept()}
          >
            {draft.dirty ? "Accept with my edits" : "Accept"}
            <Kbd>⇧A</Kbd>
          </button>
        )}
        {failed && editing && (
          <button className="go large wide-default" disabled={busy || !draft.dirty} onClick={() => void accept()}>
            Save my edit and check
          </button>
        )}
        {failed && !editing && (
          <Note
            open="Ask the agent to fix it"
            id="reject"
            send="Send"
            primary
            busy={busy}
            onSend={reject}
          />
        )}
        {later && editing && (
          <button
            className="go large wide-default"
            disabled={busy || !draft.dirty}
            onClick={() => void act("edit", { edits: draft.changed })}
          >
            Apply edit
          </button>
        )}
      </ActionBar>
    </>
  );
}

/** What a failed check means for the rest: what is still kept, and that it still passes. */
function FailedNote({ task, step }: { task: Task; step: Step }) {
  const kept = task.steps
    .filter((other) => other.type === "code" && other.id !== step.id && other.status === "done")
    .map((other) => numberOf(other, task).trim());
  const steps =
    kept.length === 0
      ? ""
      : kept.length === 1
        ? `Step ${kept[0]} is`
        : kept.length === 2
          ? `Steps ${kept[0]} and ${kept[1]} are`
          : Number(kept[kept.length - 1]) - Number(kept[0]) === kept.length - 1
            ? `Steps ${kept[0]} to ${kept[kept.length - 1]} are`
            : `${kept.length} other steps are`;
  return (
    <div className="note bad with">
      <Station kind="fail" />
      <div>
        <b className="strong">The check failed</b> after this step was written.{" "}
        {steps ? `${steps} still in the safe copy and still pass.` : "Nothing of it is kept."}
      </div>
    </div>
  );
}

/** Steps as chips: the same station and words as on the chart. */
function Links(props: { steps: Step[]; task: Task; onSelect: (id: string) => void }) {
  const turn = new Set(yourTurn(props.task).map((one) => one.id));
  return props.steps.map((step) => {
    const number = numberOf(step, props.task).trim();
    return (
      <button key={step.id} className="chip" onClick={() => props.onSelect(step.id)}>
        <Station kind={stationOf(step, props.task, turn)} size="tiny" />
        {step.type !== "check" && (
          <span className="kind">{step.type === "code" ? `Step ${number}` : TYPE_NAMES[step.type]}</span>
        )}
        <span className="clip">{step.title}</span>
      </button>
    );
  });
}

/** Code this step's change reaches, and what the agent made of it. */
function FoundList({ step }: { step: Step }) {
  if (!step.found.length) return null;
  return (
    <details className="found" open={step.found.some((found) => found.fix !== false)}>
      <summary>Code it reaches: {step.found.length}</summary>
      {step.found.map((found) => (
        <div key={found.id} className="place">
          <span className="tag">{found.label}</span> <code>{found.path}</code>{" "}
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
          <div className="row">
            <button className="link" onClick={() => props.onSelect(other.id)}>
              <b>{other.title}</b>
            </button>
            <span className="dim">
              {other.cause === "added" ? "added" : other.was_accepted ? "was accepted" : "changed"}
            </span>
            {other.label && <span className="tag">{other.label}</span>}
          </div>
          <Editors task={task.id} files={other.files} editing={false} onChange={none} onOther={none} />
        </div>
      ))}
      {redo.state === "failed" && (
        <p className="note bad with">
          <Station kind="fail" />
          <span>The check fails with this edit. The last good version is kept.</span>
        </p>
      )}
      {redo.state === "failed" && <Output title="Why" text={details.output} bad />}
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
      <button className="large" disabled={busy} onClick={() => void act("undo")}>
        Undo all
      </button>
      {redo.state === "failed" && (
        <button className="large" disabled={busy} onClick={() => void act("keep")}>
          Keep it and go on
        </button>
      )}
      <Problem text={error} />
      <span className="space" />
      <button
        className="go large wide-default"
        id="accept"
        title="Shift+A"
        aria-keyshortcuts="Shift+A"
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
    </>
  );
}
