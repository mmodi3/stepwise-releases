import { useCallback, useEffect, useRef, useState } from "react";
import { get, post, useAction, useLive } from "./api";
import { Chat } from "./Chat";
import { countFiles, countLines, CountsView, tagOf } from "./counts";
import { Dialog, Problem } from "./Dialog";
import { CommandFields, homely, nameOf } from "./Home";
import { Brand, Icon } from "./Icon";
import { Keys } from "./Keys";
import { openSettings } from "./nav";
import { Own } from "./Own";
import { Panel } from "./Panel";
import { AddStep, PlanMenu } from "./PlanMenu";
import { Rail } from "./Rail";
import { Station } from "./Station";
import type { Details, FileChange, Step, Task } from "./types";
import { Whole } from "./Whole";
import { savedWords, yourTurn } from "./words";

type Open = "" | "apply" | "commands" | "own" | "whole" | "keys" | "add" | "rest";

const count = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** The plan header's button: how many steps need the person, or that one failed. */
function headWords(turn: Step[]): string {
  const failed = turn.filter((step) => step.status === "failed").length;
  if (turn[0]?.status === "failed") return `${count(failed, "step")} failed`;
  return turn.length === 1 ? "1 step needs you" : `${turn.length} steps need you`;
}

/** Everything kept is in the person's folder already. */
const isApplied = (task: Task) => !!task.applied && task.applied === task.head;

/** The code steps that count, and how many of them are done. */
function progress(task: Task) {
  const code = task.steps.filter((step) => step.type === "code" && step.status !== "later");
  const done = code.filter((step) => step.status === "done").length;
  return { all: code.length, done, over: code.length > 0 && done === code.length };
}

export function TaskView({ id }: { id: string }) {
  const { task, output, lost, gone } = useLive(id);
  const [selected, setSelected] = useState<string | null>(null);
  const [line, setLine] = useState<number | null>(null);
  const [wide, setWide] = useState(false);
  const [menu, setMenu] = useState<string | null>(null);
  const [open, setOpen] = useState<Open>("");
  const [go, setGo] = useState(0);
  // A step the person opened stays open. Otherwise the next thing to do opens by itself.
  const chosen = useRef(false);

  const turn = task ? yourTurn(task) : [];
  const first = task && !task.started ? task.steps.find((step) => step.type === "code") : undefined;
  const next = turn[0]?.id ?? first?.id ?? null;
  useEffect(() => {
    if (!chosen.current) setSelected(next);
  }, [next]);

  const select = useCallback((box: string) => {
    chosen.current = true;
    setSelected(box);
    setLine(null);
  }, []);
  const done = () => {
    chosen.current = false;
    setWide(false);
  };
  const jump = () => {
    if (!turn.length) return;
    const at = turn.findIndex((step) => step.id === selected);
    const target = turn[(at + 1) % turn.length];
    if (!target) return;
    setSelected(target.id);
    setLine(null);
    setGo((was) => was + 1);
  };
  const keys = useRef<(event: KeyboardEvent) => void>(() => undefined);
  keys.current = (event) => {
    const at = event.target as HTMLElement;
    if (at.closest("input, textarea, select, dialog, .cm-editor, [contenteditable=true]")) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const press = (name: string) => {
      const button = document.getElementById(name) as HTMLButtonElement | null;
      if (button && !button.disabled) {
        event.preventDefault();
        button.click();
      }
    };
    if (event.key === "n" || event.key === "N") jump();
    else if (event.key === "A" && event.shiftKey) press("accept");
    else if (event.key === "e") press("edit");
    else if (event.key === "r") press("reject");
    else if (event.key === "/") press("talk");
    else if (event.key === "?") setOpen("keys");
  };
  useEffect(() => {
    const listen = (event: KeyboardEvent) => keys.current(event);
    addEventListener("keydown", listen);
    return () => removeEventListener("keydown", listen);
  }, []);

  if (gone || !task)
    return (
      <div className="home">
        <header className="top pywebview-drag-region">
          <a href="#/" className="brandlink">
            <Brand />
          </a>
        </header>
        <main className="first">
          {gone ? (
            <p className="note bad">
              {gone} <a href="#/">Back to the start</a>
            </p>
          ) : (
            <p className="dim">{lost ? "Stepwise has closed. Open it again." : "Opening…"}</p>
          )}
        </main>
      </div>
    );

  const step = task.steps.find((box) => box.id === selected);
  const planned = task.steps.some((box) => box.type === "code");
  const menuStep = task.steps.find((box) => box.id === menu);
  const close = () => setOpen("");
  return (
    <div className={`task ${wide ? "is-wide" : ""}`}>
      <Top task={task} lost={lost} onOpen={setOpen} />
      {lost && (
        <p className="note bad with lostnote" role="alert">
          <Station kind="fail" />
          <span>Stepwise has closed or is not answering. Open it again.</span>
        </p>
      )}
      <div className="body" inert={lost}>
        <Chat
          task={task}
          line={line ?? step?.line ?? null}
          selected={selected}
          onSelect={select}
          onCommands={() => setOpen("commands")}
        />
        <section className="graph" aria-label="Graph">
          <div className="colhead">
            {turn.length ? (
              <button
                className={turn[0]?.status === "failed" ? "failing" : "you"}
                aria-keyshortcuts="N"
                onClick={jump}
              >
                {headWords(turn)}
              </button>
            ) : (
              <>
                <h2>Plan</h2>
                <span className="small dim">
                  {task.auto
                    ? "Automatic. Commands still ask."
                    : planned && !task.started
                      ? count(task.steps.filter((box) => box.type === "code").length, "step")
                      : "Nothing needs you"}
                </span>
              </>
            )}
            <span className="space" />
            <button className="quiet" onClick={() => setOpen("whole")}>
              Whole change
            </button>
          </div>
          {planned && !task.started && <StartBar task={task} />}
          <Boilerplate task={task} />
          <div className="railbox">
            <Rail task={task} selected={selected} onSelect={select} onMenu={setMenu} go={go} />
          </div>
          <UndoBar task={task} />
          <div className="colfoot">
            {planned && (
              <button className="quiet" onClick={() => setOpen("add")}>
                <Icon name="plus" />
                Add a step
              </button>
            )}
            {task.ready && (
              <button className="quiet" onClick={() => setOpen("own")}>
                Propose a change
              </button>
            )}
            {task.can_undo_plan && <UndoPlan task={task.id} />}
          </div>
        </section>
        <aside className="side" aria-label="Step">
          {step ? (
            <Panel
              key={step.id}
              task={task}
              step={step}
              output={output}
              wide={wide}
              onShowLine={() => setLine(step.line)}
              onSelect={select}
              onDone={done}
              onWide={setWide}
            />
          ) : (
            <Summary task={task} wide={wide} onWide={setWide} onSelect={select} onOpen={setOpen} />
          )}
        </aside>
      </div>
      {menuStep && <PlanMenu task={task} step={menuStep} onClose={() => setMenu(null)} />}
      {open === "apply" && <Apply task={task} onClose={close} />}
      {open === "commands" && <Commands task={task} onClose={close} />}
      {open === "own" && <Own task={task} onClose={close} onAdded={select} />}
      {open === "whole" && <Whole task={task} onClose={close} />}
      {open === "keys" && <Keys onClose={close} />}
      {open === "add" && <AddStep task={task} onClose={close} />}
      {open === "rest" && <Rest task={task} onClose={close} />}
    </div>
  );
}

function UndoPlan({ task }: { task: string }) {
  const { busy, run } = useAction();
  return (
    <button
      className="quiet"
      disabled={busy}
      onClick={() => void run(() => post(`tasks/${task}/plan/undo`))}
    >
      <Icon name="undo" />
      Undo plan edit
    </button>
  );
}

function StartBar({ task }: { task: Task }) {
  const { busy, error, run } = useAction();
  return (
    <div className="youbar">
      <Station kind="you" />
      <div className="grow">
        <b className="strong">Plan ready</b>
        <div className={`small ${error ? "error" : "dim"}`}>
          {error || "Change it by chatting, or start."}
        </div>
      </div>
      <button
        className="primary"
        disabled={busy}
        onClick={() => void run(() => post(`tasks/${task.id}/start`))}
      >
        Start
      </button>
    </div>
  );
}

/** Small steps can be taken together. */
function Boilerplate({ task }: { task: Task }) {
  const { busy, run } = useAction();
  const ids = task.steps
    .filter((step) => step.status === "waiting" && step.boilerplate)
    .map((step) => step.id);
  if (ids.length < 2) return null;
  return (
    <div className="youbar">
      <Station kind="you" />
      <span className="grow">{ids.length} steps are only tests, renames or formatting.</span>
      <button
        className="go"
        disabled={busy}
        onClick={() => void run(() => post(`tasks/${task.id}/accept_all`, { ids }))}
      >
        Accept these {ids.length}
      </button>
    </div>
  );
}

function UndoBar({ task }: { task: Task }) {
  const { busy, error, run } = useAction();
  const [left, setLeft] = useState(0);
  const undo = task.undo;
  useEffect(() => {
    if (!undo) {
      setLeft(0);
      return;
    }
    const until = performance.now() + undo.left * 1000;
    const tick = () => setLeft(Math.max(0, Math.ceil((until - performance.now()) / 1000)));
    tick();
    const timer = window.setInterval(tick, 250);
    return () => window.clearInterval(timer);
  }, [undo?.id, undo?.left]);
  const step = task.steps.find((box) => box.id === undo?.id);
  if (!left || !step)
    return error ? (
      <div className="toast error" role="alert">
        {error}
      </div>
    ) : null;
  return (
    <div className="toast" role="status">
      <Station kind="done" size="tiny" />
      <span className="clip">Accepted: {step.title}</span>
      <button
        className="small"
        disabled={busy}
        onClick={() => void run(() => post(`tasks/${task.id}/steps/${step.id}/undo`))}
      >
        <Icon name="undo" />
        Undo
        <kbd aria-hidden="true">{left}</kbd>
      </button>
    </div>
  );
}

/** The whole change as it stands in the safe copy, file by file. */
function useWhole(task: Task) {
  const [files, setFiles] = useState<FileChange[] | null>(null);
  useEffect(() => {
    let old = false;
    get<{ files: FileChange[] }>(`tasks/${task.id}/whole`).then(
      (found) => !old && setFiles(found.files),
      () => !old && setFiles(null),
    );
    return () => {
      old = true;
    };
  }, [task.id, task.seq]);
  return files;
}

function FileList({ files }: { files: FileChange[] }) {
  return (
    <ul className="filelist">
      {files.map((file) => (
        <li key={file.path}>
          <span className="fname clip">{file.path}</span>
          <span className="tag">{tagOf(file)}</span>
          <CountsView counts={countLines(file.old, file.new)} />
        </li>
      ))}
    </ul>
  );
}

/** The panel when no step is open: what is left to do, or the finish line. */
function Summary(props: {
  task: Task;
  wide: boolean;
  onWide: (wide: boolean) => void;
  onSelect: (id: string) => void;
  onOpen: (open: Open) => void;
}) {
  const { task } = props;
  const { over } = progress(task);
  if (!over)
    return (
      <div className="empty">
        <h2>Select a step to see what is in it</h2>
        <p>
          {!task.steps.some((step) => step.type === "code")
            ? "Steps appear here as you chat."
            : task.started
              ? "Nothing needs you now. The next step that does opens here by itself."
              : "Nothing has been written. Starting lets Claude Code write step 1 for you to review."}
        </p>
      </div>
    );
  return <Finished {...props} />;
}

function Finished(props: {
  task: Task;
  wide: boolean;
  onWide: (wide: boolean) => void;
  onSelect: (id: string) => void;
  onOpen: (open: Open) => void;
}) {
  const { task } = props;
  const files = useWhole(task);
  const [check, setCheck] = useState<Details | null>(null);
  useEffect(() => {
    let old = false;
    get<Details>(`tasks/${task.id}/steps/check`).then(
      (found) => !old && setCheck(found),
      () => undefined,
    );
    return () => {
      old = true;
    };
  }, [task.id, task.seq]);
  const applied = isApplied(task);
  const failing = task.saved === "failing";
  const passed = task.saved === "ready";
  const canApply = !applied && (task.can_apply || task.can_apply_anyway);
  const pr = task.steps.find((step) => step.type === "pr");
  const prRow = pr && (
    <li>
      <button className="item" onClick={() => props.onSelect(pr.id)}>
        <Icon name="branch" />
        <span className="two">
          <b>Pull request</b>
          <span>
            {pr.status === "done"
              ? "The branch is made. Push it or run your review command from here."
              : "Make a branch in your repo. Nothing is pushed until you press it."}
          </span>
        </span>
        <span className="go-mark">
          <Icon name="chev" />
        </span>
      </button>
    </li>
  );
  return (
    <>
      <div className="phead">
        <div className="kindrow">
          <span>The whole change</span>
          <span className="space" />
          <button
            className="quiet icon"
            aria-pressed={props.wide}
            title={props.wide ? "Make this smaller" : "Make this wider"}
            aria-label={props.wide ? "Make this smaller" : "Make this wider"}
            onClick={() => props.onWide(!props.wide)}
          >
            <Icon name={props.wide ? "narrow" : "widen"} />
          </button>
        </div>
        <h2 className="ptitle">All steps are done</h2>
        <div className="statrow">
          <Station kind={failing ? "fail" : passed || !task.check ? "done" : "work"} />
          <span className={failing ? "tone-fail" : "tone-pass"}>
            {failing ? "Check fails" : task.check ? "Built and passed" : "Saved, not checked"}
          </span>
          <span className="sub">
            {applied
              ? "In your folder too. No commit was made."
              : failing
                ? "The last good version is kept."
                : "In the safe copy. Your folder changes when you press Apply to my folder."}
          </span>
        </div>
      </div>
      <div className="pbody">
        {files && files.length > 0 && (
          <>
            <div className="filesum">
              <h3>{count(files.length, "file")} changed</h3>
              <CountsView counts={countFiles(files)} />
            </div>
            <FileList files={files} />
          </>
        )}
        {task.check && check?.output && (
          <>
            <div className="filesum">
              <h3>Last check</h3>
              <span className="small dim">Build and test, on the whole change</span>
            </div>
            <section className="diff outcheck">
              <div className="fh">
                <span className="clip">{task.check}</span>
                <span className={`cnt ${failing ? "fail-t" : "pass-t"}`}>
                  {failing ? "failed" : "passed"}
                </span>
              </div>
              <pre className="output">{check.output}</pre>
            </section>
          </>
        )}
        <div className="filesum">
          <h3>What next</h3>
        </div>
        <ul className="group whatnext">
          {applied && (
            <li className="item done-row">
              <Station kind="done" />
              <span className="two">
                <b>Applied to {homely(task.repo)}</b>
                <span>No commit was made. Your folder has every step.</span>
              </span>
            </li>
          )}
          {applied && prRow}
          <li>
            <button className="item" onClick={() => props.onOpen("whole")}>
              <Icon name="eye" />
              <span className="two">
                <b>Review the whole change</b>
                <span>Every file as one diff, with a summary you can copy for a commit.</span>
              </span>
              <span className="go-mark">
                <Icon name="chev" />
              </span>
            </button>
          </li>
          {!applied && prRow}
        </ul>
      </div>
      <div className="actions">
        <p className="what">
          {canApply
            ? `Apply writes the ${failing ? "last good version" : "finished change"} into ${nameOf(task.repo)}. Your own edits are never overwritten.`
            : applied
              ? "Your folder has every step. Make a pull request when you want."
              : "Nothing is ready to apply yet."}
        </p>
        <div className="btns">
          <button className="large" onClick={() => props.onOpen("whole")}>
            Review the whole change
          </button>
          <span className="space" />
          {canApply ? (
            <button className="go large wide-default" onClick={() => props.onOpen("apply")}>
              {task.can_apply_anyway && task.can_apply ? "Apply the last good version" : "Apply to my folder"}
              <kbd aria-hidden="true">↩</kbd>
            </button>
          ) : (
            pr &&
            applied && (
              <button className="primary large wide-default" onClick={() => props.onSelect(pr.id)}>
                Make a pull request
              </button>
            )
          )}
        </div>
      </div>
    </>
  );
}

function Top({ task, lost, onOpen }: { task: Task; lost: boolean; onOpen: (open: Open) => void }) {
  const { words, station } = savedWords(task);
  const { busy, error, run } = useAction();
  const auto = (on: boolean) => run(() => post(`tasks/${task.id}/auto`, { auto: on }));
  const waiting = task.steps.some((step) => step.status === "waiting" && step.type === "code");
  const { all, done, over } = progress(task);
  const applied = isApplied(task);
  const can = !applied && !lost && (task.can_apply || task.can_apply_anyway);
  const label = over || !done ? "Apply to my folder" : `Apply ${done} of ${count(all, "step")}`;
  return (
    <header className="top pywebview-drag-region">
      <a href="#/" className="button quiet icon" aria-label="All tasks" title="All tasks">
        <Icon name="back" />
      </a>
      <span className="crumb" title={`${task.repo}\n${task.title}`}>
        <b className="repo">{nameOf(task.repo)}</b>
        <span className="sep">/</span>
        <span className="taskname">{task.title}</span>
      </span>
      {error && <span className="error clip">{error}</span>}
      <span className="saved" aria-live="polite" id="saved" title={words}>
        <Station kind={station} size="tiny" />
        <span className="savedwords">{words}</span>
      </span>
      <span className="rule" />
      <span className="seg" role="group" aria-label="How code is accepted">
        <button aria-pressed={!task.auto} disabled={busy || lost} onClick={() => void auto(false)}>
          Approve each step
        </button>
        <button
          aria-pressed={task.auto}
          disabled={busy || lost}
          title="New code is written and run in the safe copy without asking. Commands still ask."
          onClick={() => (waiting && !task.auto ? onOpen("rest") : void auto(true))}
        >
          Automatic
        </button>
      </span>
      <button className="quiet icon" title="Keyboard (?)" aria-label="Keyboard" onClick={() => onOpen("keys")}>
        <Icon name="keys" />
      </button>
      <button
        className="quiet icon"
        title="Commands"
        aria-label="Commands"
        disabled={lost}
        onClick={() => onOpen("commands")}
      >
        <Icon name="term" />
      </button>
      <button className="quiet icon" title="Settings" aria-label="Settings" onClick={openSettings}>
        <Icon name="gear" />
      </button>
      <button disabled={!can} onClick={() => onOpen("apply")}>
        {task.can_apply_anyway && task.can_apply && over ? "Apply the last good version" : label}
      </button>
    </header>
  );
}

function Rest({ task, onClose }: { task: Task; onClose: () => void }) {
  const { busy, error, run } = useAction();
  const waiting = task.steps.filter((step) => step.status === "waiting" && step.type === "code");
  const act = async (what: string, body: object) => {
    if (await run(() => post(`tasks/${task.id}/${what}`, body))) onClose();
  };
  return (
    <Dialog
      title="Automatic"
      lead="New code is written and run in the safe copy without asking. Commands still ask. Sending a step back turns this off."
      onClose={onClose}
    >
      <div className="note you with">
        <Station kind="you" />
        <div>
          <b className="strong">Waiting now:</b> {waiting.map((step) => step.title).join(", ")}
        </div>
      </div>
      <Problem text={error} />
      <div className="dfoot">
        <button className="large" onClick={onClose}>
          Cancel
        </button>
        <span className="space" />
        <button className="large" disabled={busy} onClick={() => void act("auto", { auto: true })}>
          Only what comes next
        </button>
        <button
          className="go large"
          autoFocus
          disabled={busy}
          onClick={() => void act("accept_rest", {})}
        >
          Accept these and the rest
        </button>
      </div>
    </Dialog>
  );
}

/** The apply was refused because the person's own files are in the way. */
const isBlocked = (error: string) => /so nothing was changed/.test(error);

function Apply({ task, onClose }: { task: Task; onClose: () => void }) {
  const { busy, error, run } = useAction();
  const [paths, setPaths] = useState<string[] | null>(null);
  const files = useWhole(task);
  const apply = (anyway: boolean) =>
    run(async () => {
      const done = await post<{ paths: string[] }>(`tasks/${task.id}/apply`, { anyway });
      setPaths(done.paths);
    });
  const lastGood = task.can_apply_anyway && task.can_apply;
  return (
    <Dialog
      title="Apply to my folder"
      lead={
        paths ? null : (
          <>
            Writes the {lastGood ? "last good version" : "finished change"} from the safe copy into{" "}
            <code title={task.repo}>{homely(task.repo)}</code>.
          </>
        )
      }
      onClose={onClose}
    >
      {paths ? (
        <div className="note ok with" role="status">
          <Station kind="done" />
          <div>
            Done. These files changed in your folder:
            <ul className="plainlist">
              {paths.map((path) => (
                <li key={path}>
                  <code>{path}</code>
                </li>
              ))}
            </ul>
          </div>
        </div>
      ) : (
        <>
          {files && files.length > 0 && <FileList files={files} />}
          {task.check && task.can_apply_anyway && (
            <p className="note bad with">
              <Station kind="fail" />
              <span>The newest version has not passed its check.</span>
            </p>
          )}
          <ul className="facts">
            <li>
              <Icon name="shield" />
              <span>Your own edits are never overwritten. If one is in the way, nothing is applied.</span>
            </li>
            <li>
              <Icon name="branch" />
              <span>No commit is made and nothing is pushed.</span>
            </li>
          </ul>
        </>
      )}
      {error && !paths && (
        <div className="note bad with" role="alert">
          <Station kind="fail" />
          <div className="grow">
            {isBlocked(error) ? (
              <>
                <b className="strong">Nothing was applied.</b> Your own edits are in the way.
                Commit or stash them, then try again.
                <details className="more-detail">
                  <summary>What git said</summary>
                  <pre>{error}</pre>
                </details>
              </>
            ) : (
              <Problem text={error} />
            )}
          </div>
        </div>
      )}
      <div className="dfoot">
        {!paths && task.can_apply_anyway && (
          <button className="large danger" disabled={busy} onClick={() => void apply(true)}>
            Apply the newest anyway
          </button>
        )}
        <span className="space" />
        {paths ? (
          <button className="large primary" autoFocus onClick={onClose}>
            Close
          </button>
        ) : (
          <>
            <button className="large" onClick={onClose}>
              Cancel
              <kbd aria-hidden="true">esc</kbd>
            </button>
            {task.can_apply && (
              <button className="go large" autoFocus disabled={busy} onClick={() => void apply(false)}>
                {error ? "Try again" : lastGood ? "Apply the last good version" : "Apply to my folder"}
                <kbd aria-hidden="true">↩</kbd>
              </button>
            )}
          </>
        )}
      </div>
    </Dialog>
  );
}

function Commands({ task, onClose }: { task: Task; onClose: () => void }) {
  const { busy, error, run } = useAction();
  const [setup, setSetup] = useState(task.setup);
  const [check, setCheck] = useState(task.check);
  return (
    <Dialog
      title="Commands"
      lead="Stepwise runs these in the safe copy. They run your code."
      onClose={onClose}
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void run(() => post(`tasks/${task.id}/commands`, { setup, check })).then(
            (worked) => worked && onClose(),
          );
        }}
      >
        <CommandFields
          path={task.repo}
          setup={setup}
          check={check}
          onSetup={setSetup}
          onCheck={setCheck}
        />
        <Problem text={error} />
        <div className="dfoot">
          <button type="button" className="large" onClick={onClose}>
            Cancel
          </button>
          <button className="primary large" disabled={busy}>
            Use these
          </button>
        </div>
      </form>
    </Dialog>
  );
}
