import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { post, useAction } from "./api";
import { Icon } from "./Icon";
import { isMac } from "./nav";
import { PlanOffer, usePasted } from "./Plan";
import { Station } from "./Station";
import type { Step, Task } from "./types";
import { numberOf, stationOf, TYPE_NAMES, yourTurn } from "./words";

/** What the box to write in says, for where the task is. */
function placeholderOf(task: Task): string {
  const code = task.steps.filter((step) => step.type === "code" && step.status !== "later");
  if (task.agent) return "The agent reads this next";
  if (code.length && !task.started) return "Ask for a different plan";
  if (code.length && code.every((step) => step.status === "done")) return "Ask for more";
  return "Message";
}

export function Chat(props: {
  task: Task;
  line: number | null;
  selected: string | null;
  onSelect: (id: string) => void;
  onCommands: () => void;
  onFold: () => void;
  /** Counts up when the person asks to write: the box to write in gets the focus. */
  focus: number;
  hidden?: boolean;
  className?: string;
}) {
  const { task } = props;
  const [text, setText] = useState("");
  const [asPlan, setAsPlan] = useState<boolean | null>(null);
  const plan = usePasted(text);
  const usePlan = plan !== null && (asPlan ?? !task.started);
  const { busy, error, run } = useAction();
  const end = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const count = task.lines.length;
  const turn = new Set(yourTurn(task).map((step) => step.id));

  useEffect(() => {
    // A block body: newer browsers return a Promise from scrollIntoView, which React would take
    // for a cleanup function.
    end.current?.scrollIntoView({ block: "nearest" });
  }, [count, task.doing]);
  useEffect(() => {
    if (props.line !== null)
      document.getElementById(`line-${props.line}`)?.scrollIntoView({ block: "nearest" });
  }, [props.line]);
  // The box grows with what is written in it, up to a point.
  useLayoutEffect(() => {
    const at = box.current;
    if (!at) return;
    at.style.height = "auto";
    at.style.height = `${Math.min(160, Math.max(64, at.scrollHeight + 2))}px`;
  }, [text]);

  const send = () =>
    run(async () => {
      await post(`tasks/${task.id}/${usePlan ? "paste" : "message"}`, { text });
      setText("");
      setAsPlan(null);
    });
  const act = (what: string) => run(() => post(`tasks/${task.id}/${what}`));
  const working = isWorking(task);
  useEffect(() => {
    if (props.focus) box.current?.focus();
  }, [props.focus]);

  return (
    <section className={`chat ${props.className ?? ""}`} aria-label="Chat" hidden={props.hidden}>
      <div className="chathead">
        <h2 className="grow">Chat</h2>
        <button
          className="quiet icon"
          title={`Hide the chat (${isMac ? "⌘" : "Ctrl+"}\\)`}
          aria-label="Hide the chat"
          onClick={props.onFold}
        >
          <Icon name="side" />
        </button>
      </div>
      <div className="lines" role="log" aria-live="polite">
        {task.lines.map((line) => {
          const about = task.steps.filter((step) => step.id === line.step);
          const boxes = task.steps.filter(
            (step) =>
              step.line === line.id && !["goal", "check", "pr"].includes(step.type),
          );
          const lit = props.line === line.id ? "lit" : "";
          if (line.who === "app")
            return (
              <div key={line.id} id={`line-${line.id}`} className={`line event ${lit}`}>
                <Station
                  kind={/could not|not kept|no longer fits|fail/i.test(line.text) ? "fail" : "done"}
                  size="tiny"
                />
                <span className="text">{line.text}</span>
              </div>
            );
          return (
            <div key={line.id} id={`line-${line.id}`} className={`line ${line.who} ${lit}`}>
              {line.who === "agent" && <span className="who">Claude Code</span>}
              <div className="text">{line.text}</div>
              <Chips steps={[...about, ...boxes]} about={line.step} turn={turn} {...props} />
            </div>
          );
        })}
        {task.baseline_output && (
          <div className="note bad with">
            <Station kind="fail" />
            <div className="grow">
              <b className="strong">The check fails before your first change.</b>
              <details open>
                <summary>Output</summary>
                <pre className="output">{task.baseline_output}</pre>
              </details>
              <div className="row">
                <button className="small" onClick={props.onCommands}>
                  Change the commands
                </button>
              </div>
            </div>
          </div>
        )}
        {task.outside.length > 0 ? (
          <div className="note bad with" role="alert">
            <Station kind="fail" />
            <div className="grow">
              Somebody else changed files in the safe copy: {task.outside.join(", ")}
              <div className="row">
                <button className="small" disabled={busy} onClick={() => void act("outside/keep")}>
                  Keep as my step
                </button>
                <button className="small" disabled={busy} onClick={() => void act("outside/drop")}>
                  Drop those changes
                </button>
              </div>
            </div>
          </div>
        ) : (
          task.paused && (
            <div className="note bad with" role="alert">
              <Station kind="fail" />
              <div className="grow">
                {task.paused}
                <div className="row">
                  <button className="small primary" disabled={busy} onClick={() => void act("resume")}>
                    Continue
                  </button>
                </div>
              </div>
            </div>
          )
        )}
        <div ref={end} />
      </div>
      {error && (
        <p className="error chaterror" role="alert">
          {error}
        </p>
      )}
      <div className="doing" role="status">
        <Station kind={working ? "work" : "idle"} size="tiny" />
        <span className="clip grow">
          {working
            ? [task.doing, task.building].filter(Boolean).join(" · ") || "Working…"
            : "Idle. No agent is running."}
        </span>
        {working && (
          <button className="quiet small" disabled={busy} onClick={() => void act("stop")}>
            Stop
          </button>
        )}
      </div>
      <form
        className="compose"
        onSubmit={(event) => {
          event.preventDefault();
          if (text.trim() && !busy) void send();
        }}
      >
        {plan && <PlanOffer plan={plan} use={usePlan} onUse={setAsPlan} />}
        <textarea
          ref={box}
          aria-label="Message"
          placeholder={placeholderOf(task)}
          rows={3}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              event.currentTarget.form?.requestSubmit();
            }
          }}
        />
        <div className="row">
          <span className="small faint grow">Return to send</span>
          <button className={usePlan ? "primary" : ""} disabled={busy || !text.trim()}>
            {usePlan ? "Use this plan" : "Send"}
          </button>
        </div>
      </form>
    </section>
  );
}

/** The agent is doing something, or a command or check is running. */
export const isWorking = (task: Task) => !task.paused && (task.agent || !!task.building || !!task.doing);

/** The chat folded to a strip: a way back to it, a dot for what is new, and what the agent is doing. */
export function ChatRail(props: { task: Task; unread: boolean; onOpen: () => void }) {
  const working = isWorking(props.task);
  return (
    <div className="chatrail">
      <button
        className={`quiet icon ${props.unread ? "badge" : ""}`}
        title={`Show the chat (${isMac ? "⌘" : "Ctrl+"}\\)`}
        onClick={props.onOpen}
      >
        <Icon name="chat" />
        <span className="sr">Show the chat{props.unread ? ", new messages" : ""}</span>
      </button>
      <span className="foot" title={working ? props.task.doing || "Working…" : "Idle. No agent is running."}>
        <Station kind={working ? "work" : "idle"} size="tiny" />
      </span>
    </div>
  );
}

/** The steps of a chat line, as chips. Many of them are folded away. */
function Chips(props: {
  task: Task;
  steps: Step[];
  about: string;
  turn: Set<string>;
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const { task } = props;
  const chip = (step: Step) => {
    const kind =
      props.about === step.id
        ? "About"
        : step.type === "code"
          ? `Step ${numberOf(step, task).trim()}`
          : TYPE_NAMES[step.type];
    return (
      <button
        key={step.id}
        className="chip"
        aria-label={`${kind}: ${step.title}`}
        aria-pressed={props.selected === step.id}
        onClick={() => props.onSelect(step.id)}
      >
        <Station kind={stationOf(step, task, props.turn)} size="tiny" />
        <span className="clip">
          <span className="kind">{kind}</span>{" "}
          {step.title}
        </span>
      </button>
    );
  };
  if (!props.steps.length) return null;
  const rest = props.steps.slice(8);
  return (
    <div className="chips">
      {props.steps.slice(0, 8).map(chip)}
      {rest.length > 0 && (
        <details>
          <summary className="dim">{rest.length} more</summary>
          <div className="chips">{rest.map(chip)}</div>
        </details>
      )}
    </div>
  );
}
