import { useCallback, useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { get, post, useAction, useLive } from "./api";
import { Chat, ChatRail } from "./Chat";
import { countFiles, countLines, CountsView, tagOf } from "./counts";
import { Dialog, Problem } from "./Dialog";
import { CommandFields, homely, nameOf } from "./Home";
import { Brand, Icon } from "./Icon";
import { Keys } from "./Keys";
import { openSettings } from "./nav";
import { Own } from "./Own";
import { Panel } from "./Panel";
import { AddStep, PlanMenu } from "./PlanMenu";
import { Graph, progressOf } from "./Graph";
import { Station, type StationKind } from "./Station";
import type { Details, FileChange, Step, Task } from "./types";
import { Whole } from "./Whole";
import { isKept, savedWords, yourTurn } from "./words";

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

const DRAWER = { least: 380, most: 640, usual: 460 };
const CANVAS_LEAST = 560;
const RAIL = 44;

function storedWidth(): number {
  try {
    const kept = Number(localStorage.getItem("stepwise.drawer"));
    return kept >= DRAWER.least && kept <= DRAWER.most ? kept : DRAWER.usual;
  } catch {
    return DRAWER.usual;
  }
}

function keepWidth(width: number) {
  try {
    localStorage.setItem("stepwise.drawer", String(width));
  } catch {
    // Not remembered: the next window starts at the usual width.
  }
}

function useWindowWidth(): number {
  const [width, setWidth] = useState(innerWidth);
  useEffect(() => {
    const changed = () => setWidth(innerWidth);
    addEventListener("resize", changed);
    return () => removeEventListener("resize", changed);
  }, []);
  return width;
}

type ChatMode = "open" | "rail" | "over";

/**
 * Who gets the room. The canvas is always there and the widest; the drawer sits beside it; the
 * chat gives way. With too little room the drawer narrows toward its least first, then the chat
 * folds to its rail, and only then does the canvas get less than its least (and pans).
 */
export function roomOf(props: {
  width: number;
  drawer: number;
  drawerOpen: boolean;
  wide: boolean;
  talking: boolean;
  manual: boolean | null;
}): { chat: ChatMode; chatWidth: number; drawer: number } {
  const narrow = props.width < 1280;
  const chatWidth = props.talking ? (narrow ? 300 : 344) : narrow ? 264 : 288;
  const wanted = props.wide ? DRAWER.most : props.drawer;
  if (!props.drawerOpen)
    return { chat: props.manual === false ? "rail" : "open", chatWidth, drawer: 0 };
  if (props.manual === false)
    return { chat: "rail", chatWidth, drawer: Math.min(wanted, Math.max(DRAWER.least, props.width - RAIL - CANVAS_LEAST)) };
  const left = props.width - chatWidth - CANVAS_LEAST;
  if (!props.wide && left >= wanted) return { chat: "open", chatWidth, drawer: wanted };
  if (!props.wide && left >= DRAWER.least) return { chat: "open", chatWidth, drawer: left };
  const drawer = Math.min(wanted, Math.max(DRAWER.least, props.width - RAIL - CANVAS_LEAST));
  return { chat: props.manual ? "over" : "rail", chatWidth, drawer };
}

export function TaskView({ id }: { id: string }) {
  const { task, output, lost, gone } = useLive(id);
  const [selected, setSelected] = useState<string | null>(null);
  const [line, setLine] = useState<number | null>(null);
  const [wide, setWide] = useState(false);
  const [menu, setMenu] = useState<string | null>(null);
  const [open, setOpen] = useState<Open>("");
  const [go, setGo] = useState(0);
  const [drawer, setDrawer] = useState(storedWidth);
  const [manual, setManual] = useState<boolean | null>(null);
  const [wholeShut, setWholeShut] = useState(false);
  const width = useWindowWidth();
  // A step the person opened stays open. Otherwise the next thing to do opens by itself.
  const chosen = useRef(false);

  const turn = task ? yourTurn(task) : [];
  const next = turn[0]?.id ?? null;
  const nextNow = useRef(next);
  nextNow.current = next;
  useEffect(() => {
    if (!chosen.current) setSelected(next);
  }, [next]);

  const select = useCallback((box: string) => {
    chosen.current = true;
    setSelected(box);
    setLine(null);
    setWholeShut(false);
  }, []);
  const done = () => {
    chosen.current = false;
    setWide(false);
    // The task may have moved on before the answer came: the next thing opens either way.
    setSelected(nextNow.current);
  };
  const close = useCallback(() => {
    chosen.current = false;
    setSelected((was) => {
      if (!was) setWholeShut(true);
      return null;
    });
    setWide(false);
  }, []);
  const jump = () => {
    if (!turn.length) return;
    const at = turn.findIndex((step) => step.id === selected);
    const target = turn[(at + 1) % turn.length];
    if (!target) return;
    setSelected(target.id);
    setLine(null);
    setGo((was) => was + 1);
  };

  const step = task?.steps.find((box) => box.id === selected);
  const over = task ? progressOf(task).over : false;
  const drawerOpen = !!step || (over && !wholeShut);
  const room = roomOf({
    width,
    drawer,
    drawerOpen,
    wide,
    talking: !!task && !task.started && !step,
    manual,
  });
  const chatShown = room.chat !== "rail";
  const toggleChat = () => setManual(!chatShown);

  // Agent messages that came while the chat was folded.
  const agentLines = task?.lines.filter((one) => one.who === "agent").length ?? 0;
  const [seen, setSeen] = useState(agentLines);
  useEffect(() => {
    if (chatShown) setSeen(agentLines);
  }, [chatShown, agentLines]);

  const keys = useRef<(event: KeyboardEvent) => void>(() => undefined);
  keys.current = (event) => {
    const at = event.target as HTMLElement;
    if ((event.metaKey || event.ctrlKey) && event.key === "\\") {
      event.preventDefault();
      toggleChat();
      return;
    }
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
    else if (event.key === "Escape" && drawerOpen && at.closest(".canvas, .drawer")) close();
    else if (event.key === "Enter" && at === document.body) press("start");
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

  const planned = task.steps.some((box) => box.type === "code");
  const menuStep = task.steps.find((box) => box.id === menu);
  const shut = () => setOpen("");
  const chat = (
    <Chat
      task={task}
      line={line ?? step?.line ?? null}
      selected={selected}
      onSelect={select}
      onCommands={() => setOpen("commands")}
      onFold={() => setManual(false)}
      focus={0}
      hidden={room.chat === "rail"}
      className={room.chat === "over" ? "over" : ""}
    />
  );
  const frame = `${room.chat} ${room.chatWidth} ${drawerOpen ? room.drawer : 0}`;
  return (
    <div className={`task ${wide ? "is-wide" : ""}`}>
      <Top task={task} lost={lost} onOpen={setOpen} />
      {lost && (
        <p className="note bad with lostnote" role="alert">
          <Station kind="fail" />
          <span>Stepwise has closed or is not answering. Open it again.</span>
        </p>
      )}
      <div
        className={`body chat-${room.chat}`}
        inert={lost}
        style={{ "--chat-w": `${room.chatWidth}px`, "--drawer-w": `${room.drawer}px` } as CSSProperties}
      >
        {room.chat !== "open" && (
          <ChatRail task={task} unread={agentLines > seen} onOpen={() => setManual(true)} />
        )}
        {chat}
        <section className="canvas" aria-label="Graph">
          <Graph
            task={task}
            selected={selected}
            onSelect={select}
            onMenu={setMenu}
            go={go}
            frame={frame}
            topLeft={<Summit task={task} turn={turn} onJump={jump} />}
            top={
              planned && !task.started
                ? ({ parallel }) => <StartBar task={task} parallel={parallel} />
                : undefined
            }
            topRight={
              <button className="quiet" onClick={() => setOpen("whole")}>
                <Icon name="eye" />
                Whole change
              </button>
            }
            bottomRight={
              planned || task.ready || task.can_undo_plan ? (
                <>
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
                </>
              ) : undefined
            }
          >
            {!planned && (
              <p className="canvas-hint">
                <Station kind={task.agent ? "work" : "plan"} size="tiny" />
                {task.agent ? "Reading your repo…" : "Steps appear here as you chat."}
              </p>
            )}
            <Boilerplate task={task} />
            <UndoBar task={task} />
          </Graph>
        </section>
        {drawerOpen && (
          <aside className="side drawer" aria-label="Step">
            <Grip
              width={room.drawer}
              onWidth={(next) => setDrawer(next)}
              onDone={(next) => keepWidth(next)}
            />
            {step ? (
              <Panel
                key={step.id}
                task={task}
                step={step}
                output={output}
                wide={wide}
                onShowLine={() => {
                  setLine(step.line);
                  if (!chatShown) setManual(true);
                }}
                onSelect={select}
                onDone={done}
                onWide={setWide}
                onClose={close}
              />
            ) : (
              <Finished task={task} onSelect={select} onOpen={setOpen} onClose={close} />
            )}
          </aside>
        )}
      </div>
      {menuStep && <PlanMenu task={task} step={menuStep} onClose={() => setMenu(null)} />}
      {open === "apply" && <Apply task={task} onClose={shut} />}
      {open === "commands" && <Commands task={task} onClose={shut} />}
      {open === "own" && <Own task={task} onClose={shut} onAdded={select} />}
      {open === "whole" && <Whole task={task} onClose={shut} />}
      {open === "keys" && <Keys onClose={shut} />}
      {open === "add" && <AddStep task={task} onClose={shut} />}
      {open === "rest" && <Rest task={task} onClose={shut} />}
    </div>
  );
}

/** The drawer's left edge: drag to resize, double-click for the usual width. */
function Grip(props: { width: number; onWidth: (width: number) => void; onDone: (width: number) => void }) {
  const from = useRef<{ x: number; width: number } | null>(null);
  const last = useRef(props.width);
  const clamp = (value: number) => Math.round(Math.min(DRAWER.most, Math.max(DRAWER.least, value)));
  const set = (value: number) => {
    last.current = clamp(value);
    props.onWidth(last.current);
  };
  return (
    <div
      className="grip"
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize the step panel"
      aria-valuemin={DRAWER.least}
      aria-valuemax={DRAWER.most}
      aria-valuenow={props.width}
      tabIndex={0}
      onPointerDown={(event) => {
        from.current = { x: event.clientX, width: props.width };
        event.currentTarget.setPointerCapture(event.pointerId);
      }}
      onPointerMove={(event) => {
        if (from.current) set(from.current.width + from.current.x - event.clientX);
      }}
      onPointerUp={() => {
        if (from.current) props.onDone(last.current);
        from.current = null;
      }}
      onDoubleClick={() => {
        set(DRAWER.usual);
        props.onDone(DRAWER.usual);
      }}
      onKeyDown={(event) => {
        if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
        event.preventDefault();
        set(props.width + (event.key === "ArrowLeft" ? 16 : -16));
        props.onDone(last.current);
      }}
    />
  );
}

/** Top left of the canvas: what needs the person, then a count of everything else. */
function Summit({ task, turn, onJump }: { task: Task; turn: Step[]; onJump: () => void }) {
  const mine = turn.filter((step) => step.type !== "pr");
  const { all, over } = progressOf(task);
  const code = task.steps.filter(
    (step) => step.type === "code" && step.status !== "later" && step.status !== "declined",
  );
  const mineIds = new Set(mine.map((step) => step.id));
  const counted: Record<string, number> = { kept: 0, failed: 0, you: 0, work: 0, plan: 0 };
  for (const step of code) {
    if (isKept(step)) counted.kept = (counted.kept ?? 0) + 1;
    else if (step.status === "failed" || step.result === "failed") counted.failed = (counted.failed ?? 0) + 1;
    else if (mineIds.has(step.id)) counted.you = (counted.you ?? 0) + 1;
    else if (step.status === "working" || step.status === "redo") counted.work = (counted.work ?? 0) + 1;
    else counted.plan = (counted.plan ?? 0) + 1;
  }
  counted.you = (counted.you ?? 0) + mine.filter((step) => step.type !== "code").length;
  const tally: [StationKind, number, string][] = [
    ["done", counted.kept ?? 0, "kept"],
    ["fail", counted.failed ?? 0, "failed"],
    ["you", counted.you ?? 0, "for you"],
    ["work", counted.work ?? 0, "in work"],
    ["plan", counted.plan ?? 0, "planned"],
  ];
  const quietWords = task.auto ? "Automatic. Commands still ask." : "Nothing needs you";
  let chip: ReactNode = null;
  if (mine.length) {
    const failing = mine[0]?.status === "failed";
    chip = (
      <button className={`jump ${failing ? "bad" : "you"}`} aria-keyshortcuts="N" onClick={onJump}>
        <Station kind={failing ? "fail" : "you"} size="mid" />
        {headWords(mine)}
        <Icon name="chev" />
      </button>
    );
  } else if (over && task.saved !== "failing") {
    chip = (
      <span className="jump ok">
        <Station kind="done" size="mid" />
        All {count(all, "step")} passed and kept
      </span>
    );
  } else if (task.started || !code.length) {
    chip = <span className="jump calm">{quietWords}</span>;
  }
  const shown = tally.filter(([, n]) => n > 0);
  if (!chip && !shown.length) return null;
  return (
    <>
      {chip}
      {shown.length > 0 && !(over && !mine.length) && (
        <span className="tally">
          {shown.map(([kind, n, word]) => (
            <span key={word}>
              <Station kind={kind} size="tiny" />
              <b>{n}</b> {word}
            </span>
          ))}
        </span>
      )}
    </>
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

function StartBar({ task, parallel }: { task: Task; parallel: number }) {
  const { busy, error, run } = useAction();
  const steps = task.steps.filter((box) => box.type === "code").length;
  return (
    <div className="startbar" role="group" aria-label="Plan ready">
      <Station kind="you" />
      <b className="strong">Plan ready</b>
      <span className={`sub clip ${error ? "error" : ""}`}>
        {error ||
          `${count(steps, "step")}${parallel > 1 ? `, ${parallel} side by side` : ""}. Change it by chatting, or start.`}
      </span>
      <button
        id="start"
        className="primary"
        disabled={busy}
        onClick={() => void run(() => post(`tasks/${task.id}/start`))}
      >
        Start
        <kbd aria-hidden="true">↩</kbd>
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
    <div className="startbar lower" role="group" aria-label="Small steps">
      <Station kind="you" />
      <span className="sub">{ids.length} steps are only tests, renames or formatting.</span>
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

/** The drawer when every step is done: the whole change, and the finish line. */
function Finished(props: {
  task: Task;
  onSelect: (id: string) => void;
  onOpen: (open: Open) => void;
  onClose: () => void;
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
          <Icon name="files" />
          <span>The whole change</span>
          <span className="space" />
          <button className="quiet icon" title="Close (Esc)" aria-label="Close the step panel" onClick={props.onClose}>
            <Icon name="close" />
          </button>
        </div>
        <h2 className="ptitle">All {count(progressOf(task).all, "step")} are done</h2>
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
                : "Nothing is in your folder yet."}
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
  const { all, done, over } = progressOf(task);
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

/** The files git named as in the way, if it named any. */
export function blockingFiles(error: string): string[] {
  const found = new Set<string>();
  for (const match of error.matchAll(/patch failed: ([^\s:]+):\d+/g)) if (match[1]) found.add(match[1]);
  for (const match of error.matchAll(/(?:error: )?([^\s:]+): (?:patch does not apply|already exists in working directory|does not exist in index)/g))
    if (match[1] && match[1] !== "error") found.add(match[1]);
  return [...found];
}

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
                <b className="strong">Nothing was applied.</b> Your own edits are in the way
                {blockingFiles(error).length ? (
                  <>
                    {" "}in: <code>{blockingFiles(error).join(", ")}</code>.
                  </>
                ) : (
                  "."
                )}{" "}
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
