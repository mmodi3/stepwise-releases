import { useEffect, useRef, useState } from "react";
import { post, useAction } from "./api";
import { PlanOffer, usePasted } from "./Plan";
import type { Step, Task } from "./types";
import { TYPE_NAMES } from "./words";

export function Chat(props: {
  task: Task;
  line: number | null;
  selected: string | null;
  onSelect: (id: string) => void;
  onCommands: () => void;
}) {
  const { task } = props;
  const [text, setText] = useState("");
  const [asPlan, setAsPlan] = useState<boolean | null>(null);
  const plan = usePasted(text);
  const usePlan = plan !== null && (asPlan ?? !task.started);
  const { busy, error, run } = useAction();
  const end = useRef<HTMLDivElement>(null);
  const count = task.lines.length;

  useEffect(() => {
    // A block body: newer browsers return a Promise from scrollIntoView, which React would take
    // for a cleanup function.
    end.current?.scrollIntoView({ block: "nearest" });
  }, [count, task.doing]);
  useEffect(() => {
    if (props.line !== null)
      document.getElementById(`line-${props.line}`)?.scrollIntoView({ block: "nearest" });
  }, [props.line]);

  const send = () =>
    run(async () => {
      await post(`tasks/${task.id}/${usePlan ? "paste" : "message"}`, { text });
      setText("");
      setAsPlan(null);
    });
  const act = (what: string) => run(() => post(`tasks/${task.id}/${what}`));

  return (
    <section className="chat" aria-label="Chat">
      <div className="lines" role="log" aria-live="polite">
        {task.lines.map((line) => {
          const about = task.steps.filter((step) => step.id === line.step);
          const boxes = task.steps.filter(
            (step) => step.line === line.id && step.type !== "check" && step.type !== "pr",
          );
          return (
            <div
              key={line.id}
              id={`line-${line.id}`}
              className={`line ${line.who} ${props.line === line.id ? "lit" : ""}`}
            >
              <div className="text">{line.text}</div>
              <Chips steps={[...about, ...boxes]} about={line.step} {...props} />
            </div>
          );
        })}
        {task.baseline_output && (
          <div className="note bad">
            The check fails before your first change.
            <details open>
              <summary>Output</summary>
              <pre className="output">{task.baseline_output}</pre>
            </details>
            <div className="row">
              <button onClick={props.onCommands}>Change the commands</button>
            </div>
          </div>
        )}
        {task.outside.length > 0 ? (
          <div className="note bad" role="alert">
            Somebody else changed files in the safe copy: {task.outside.join(", ")}
            <div className="row">
              <button className="go" disabled={busy} onClick={() => void act("outside/keep")}>
                Keep as my step
              </button>
              <button disabled={busy} onClick={() => void act("outside/drop")}>
                Drop those changes
              </button>
            </div>
          </div>
        ) : (
          task.paused && (
            <div className="note bad" role="alert">
              {task.paused}
              <div className="row">
                <button className="go" disabled={busy} onClick={() => void act("resume")}>
                  Continue
                </button>
              </div>
            </div>
          )
        )}
        {!task.paused && (task.agent || task.building || task.doing) && (
          <div className="doing">
            <span className="spin" aria-hidden="true" />
            <span>{[task.doing, task.building].filter(Boolean).join(" · ")}</span>
            <button className="link" disabled={busy} onClick={() => void act("stop")}>
              Stop
            </button>
          </div>
        )}
        <div ref={end} />
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (text.trim() && !busy) void send();
        }}
      >
        {plan && <PlanOffer plan={plan} use={usePlan} onUse={setAsPlan} />}
        <textarea
          aria-label="Message"
          placeholder={task.agent ? "The agent reads this next" : "Message"}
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
        <button className="go" disabled={busy || !text.trim()}>
          {usePlan ? "Use this plan" : "Send"}
        </button>
      </form>
    </section>
  );
}

/** The boxes of a chat line. Many of them are folded away. */
function Chips(props: {
  steps: Step[];
  about: string;
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const chip = (step: Step) => (
    <button
      key={step.id}
      className={`chip ${step.type}`}
      aria-pressed={props.selected === step.id}
      onClick={() => props.onSelect(step.id)}
    >
      {props.about === step.id ? "About" : TYPE_NAMES[step.type]}: {step.title}
    </button>
  );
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
