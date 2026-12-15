import { useCallback, useEffect, useRef, useState } from "react";
import { post, useAction, useLive } from "./api";
import { Chat } from "./Chat";
import { Dialog, Problem } from "./Dialog";
import { Rail } from "./Rail";
import { Station } from "./Station";
import { CommandFields, nameOf } from "./Home";
import { Keys } from "./Keys";
import { Own } from "./Own";
import { Panel } from "./Panel";
import { AddStep, PlanMenu } from "./PlanMenu";
import { ThemeButton } from "./theme";
import type { Step, Task } from "./types";
import { Whole } from "./Whole";
import { savedWords, yourTurn } from "./words";
import { Brand, Icon } from "./Icon";

type Open = "" | "apply" | "commands" | "own" | "whole" | "keys" | "add" | "rest";

const count = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** The plan header's button: how many steps need the person, or that one failed. */
function headWords(turn: Step[]): string {
  const failed = turn.filter((step) => step.status === "failed").length;
  if (turn[0]?.status === "failed") return `${count(failed, "step")} failed`;
  return turn.length === 1 ? "1 step needs you" : `${turn.length} steps need you`;
}

export function TaskView({ id }: { id: string }) {
  const { task, output, lost, gone } = useLive(id);
  const [selected, setSelected] = useState<string | null>(null);
  const [line, setLine] = useState<number | null>(null);
  const [wide, setWide] = useState(false);
  const [menu, setMenu] = useState<string | null>(null);
  const [open, setOpen] = useState<Open>("");
  const [go, setGo] = useState(0);
  // A box the person opened stays open. Otherwise the next thing to do opens by itself.
  const chosen = useRef(false);

  const turn = task ? yourTurn(task) : [];
  const next = turn[0]?.id ?? null;
  useEffect(() => {
    if (next && !chosen.current) setSelected(next);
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
        <header className="top">
          <a href="#/">
            <Brand />
          </a>
        </header>
        <main>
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
    <div className="task">
      <Top task={task} onOpen={setOpen} />
      {lost && (
        <p className="note bad" role="alert">
          Stepwise has closed or is not answering. Open it again.
        </p>
      )}
      <div className="body">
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
              <button className={turn[0]?.status === "failed" ? "failing" : "you"} onClick={jump}>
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
        <aside className={`side ${wide ? "wide" : ""}`} aria-label="Step">
          {step ? (
            <>
              <button
                className="quiet widen"
                aria-pressed={wide}
                title={wide ? "Make this smaller" : "Make this wider"}
                aria-label={wide ? "Make this smaller" : "Make this wider"}
                onClick={() => setWide(!wide)}
              >
                <Icon name={wide ? "narrow" : "widen"} />
              </button>
              <Panel
                key={step.id}
                task={task}
                step={step}
                output={output}
                onShowLine={() => setLine(step.line)}
                onSelect={select}
                onDone={done}
                onWide={setWide}
              />
            </>
          ) : (
            <Summary task={task} onSelect={select} onOpen={setOpen} />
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

/** The last two parts of a path; the whole of it stays in the title. */
const tail = (path: string) => {
  const parts = path.split(/[\\/]/).filter(Boolean);
  return parts.length > 2 ? `…/${parts.slice(-2).join("/")}` : path;
};

function Summary(props: { task: Task; onSelect: (id: string) => void; onOpen: (open: Open) => void }) {
  const { task } = props;
  const turn = yourTurn(task);
  const code = task.steps.filter((step) => step.type === "code" && step.status !== "later");
  const over = code.length > 0 && code.every((step) => step.status === "done");
  const decisions = task.steps.filter((step) => step.type === "decision").length;
  const count = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
  const plan = code.length
    ? [count(code.length, "code step"), decisions ? count(decisions, "decision") : ""]
        .filter(Boolean)
        .join(", ")
    : "";
  return (
    <>
      <h2>
        {turn.length
          ? "Your turn"
          : over
            ? "All steps are done"
            : code.length && !task.started
              ? "Plan ready"
              : "Nothing needs you"}
      </h2>
      {turn.map((step) => (
        <button key={step.id} onClick={() => props.onSelect(step.id)}>
          {step.title}
        </button>
      ))}
      {!turn.length && over && (
        <>
          <p className="dim">Look at it whole, apply it to your folder, or ask for more.</p>
          <button onClick={() => props.onOpen("whole")}>Review the whole change</button>
          <button onClick={() => props.onSelect("pr")}>Pull request</button>
        </>
      )}
      {!turn.length && !over && plan && <p className="dim">{plan}.</p>}
      {!turn.length && !over && <p className="dim">Choose a box to see what is in it.</p>}
      <p className="dim" title={task.copy_path}>
        Safe copy: <code>{tail(task.copy_path)}</code>
      </p>
    </>
  );
}

function Top({ task, onOpen }: { task: Task; onOpen: (open: Open) => void }) {
  const { words, station } = savedWords(task);
  const { busy, error, run } = useAction();
  const auto = (on: boolean) => run(() => post(`tasks/${task.id}/auto`, { auto: on }));
  const waiting = task.steps.some((step) => step.status === "waiting" && step.type === "code");
  return (
    <header className="top">
      <a href="#/" title="All tasks">
        <Brand />
      </a>
      <span className="dim title">
        {nameOf(task.repo)} / {task.title}
      </span>
      <span className="space" />
      {error && <span className="error">{error}</span>}
      <span className="saved" aria-live="polite" id="saved">
        <Station kind={station} size="tiny" />
        {words}
      </span>
      <button className="quiet" title="Keyboard (?)" aria-label="Keyboard" onClick={() => onOpen("keys")}>
        <Icon name="keys" />
      </button>
      <button className="quiet" title="Commands" aria-label="Commands" onClick={() => onOpen("commands")}>
        <Icon name="gear" />
      </button>
      <span className="seg" role="group" aria-label="How code is accepted">
        <button aria-pressed={!task.auto} disabled={busy} onClick={() => void auto(false)}>
          Approve each step
        </button>
        <button
          aria-pressed={task.auto}
          disabled={busy}
          title="New code is written and run in the safe copy without asking. Commands still ask."
          onClick={() => (waiting && !task.auto ? onOpen("rest") : void auto(true))}
        >
          Automatic
        </button>
      </span>
      <button
        className="go"
        disabled={!task.can_apply && !task.can_apply_anyway}
        onClick={() => onOpen("apply")}
      >
        Apply to my folder
      </button>
      <ThemeButton />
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
    <Dialog title="Automatic" onClose={onClose}>
      <p>
        New code is written and run in the safe copy without asking. Commands still ask. Sending a
        step back turns this off.
      </p>
      <p>Waiting now: {waiting.map((step) => step.title).join(", ")}</p>
      <Problem text={error} />
      <div className="row">
        <button className="go" disabled={busy} onClick={() => void act("accept_rest", {})}>
          Accept these and the rest
        </button>
        <button disabled={busy} onClick={() => void act("auto", { auto: true })}>
          Only what comes next
        </button>
        <button onClick={onClose}>Cancel</button>
      </div>
    </Dialog>
  );
}

function Apply({ task, onClose }: { task: Task; onClose: () => void }) {
  const { busy, error, run } = useAction();
  const [paths, setPaths] = useState<string[] | null>(null);
  const apply = (anyway: boolean) =>
    run(async () => {
      const done = await post<{ paths: string[] }>(`tasks/${task.id}/apply`, { anyway });
      setPaths(done.paths);
    });
  return (
    <Dialog title="Apply to my folder" onClose={onClose}>
      {paths ? (
        <>
          <p>Done. These files changed in your folder:</p>
          <ul>
            {paths.map((path) => (
              <li key={path}>
                <code>{path}</code>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p title={task.repo}>
          Writes the finished change into <code>{nameOf(task.repo)}</code>. Your own edits are never
          overwritten. If one is in the way, nothing is applied.
        </p>
      )}
      {!paths && task.check && task.can_apply_anyway && (
        <p className="note">The newest version has not passed its check.</p>
      )}
      <Problem text={error} />
      <div className="row">
        {!paths && task.can_apply && (
          <button className="go" disabled={busy} onClick={() => void apply(false)}>
            {task.can_apply_anyway ? "Apply the last good version" : "Apply to my folder"}
          </button>
        )}
        {!paths && task.can_apply_anyway && (
          <button disabled={busy} onClick={() => void apply(true)}>
            Apply the newest anyway
          </button>
        )}
        <button onClick={onClose}>{paths ? "Close" : "Cancel"}</button>
      </div>
    </Dialog>
  );
}

function Commands({ task, onClose }: { task: Task; onClose: () => void }) {
  const { busy, error, run } = useAction();
  const [setup, setSetup] = useState(task.setup);
  const [check, setCheck] = useState(task.check);
  return (
    <Dialog title="Commands" onClose={onClose}>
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
        <div className="row">
          <button className="go" disabled={busy}>
            Use these
          </button>
          <button type="button" onClick={onClose}>
            Cancel
          </button>
        </div>
      </form>
    </Dialog>
  );
}
