import { useState } from "react";
import { post, useAction } from "./api";
import { Dialog, Problem } from "./Dialog";
import type { Step, Task } from "./types";

/** Planned steps that need this one, also by way of others. */
function usersOf(task: Task, id: string): Step[] {
  const reached = new Set([id]);
  for (let size = 0; size !== reached.size; ) {
    size = reached.size;
    for (const step of task.steps)
      if (step.type === "code" && step.needs.some((need) => reached.has(need)))
        reached.add(step.id);
  }
  reached.delete(id);
  return task.steps.filter((step) => reached.has(step.id) && step.status === "planned");
}

export function PlanMenu(props: { task: Task; step: Step; onClose: () => void }) {
  const { task, step } = props;
  const { busy, error, run } = useAction();
  const [others, setOthers] = useState<"with" | "unlink">("with");
  const users = usersOf(task, step.id);
  const act = async (what: string) => {
    if (await run(() => post(`tasks/${task.id}/plan/${step.id}/${what}`, { others })))
      props.onClose();
  };
  return (
    <Dialog title={step.title} onClose={props.onClose}>
      {step.status === "later" ? (
        <div className="row">
          <button className="go" disabled={busy} onClick={() => void act("back")}>
            Bring back
          </button>
          <button onClick={props.onClose}>Cancel</button>
        </div>
      ) : (
        <>
          {users.length > 0 && (
            <fieldset>
              <legend>Needed by {users.map((user) => user.title).join(", ")}</legend>
              <label className="pick">
                <input
                  type="radio"
                  name="others"
                  checked={others === "with"}
                  onChange={() => setOthers("with")}
                />
                These go too
              </label>
              <label className="pick">
                <input
                  type="radio"
                  name="others"
                  checked={others === "unlink"}
                  onChange={() => setOthers("unlink")}
                />
                Keep these, without it
              </label>
            </fieldset>
          )}
          <div className="row">
            <button disabled={busy} onClick={() => void act("remove")}>
              Take out of the plan
            </button>
            <button disabled={busy} onClick={() => void act("later")}>
              Move to later
            </button>
            <button onClick={props.onClose}>Cancel</button>
          </div>
        </>
      )}
      <Problem text={error} />
    </Dialog>
  );
}

export function AddStep({ task, onClose }: { task: Task; onClose: () => void }) {
  const { busy, error, run } = useAction();
  const [title, setTitle] = useState("");
  const [note, setNote] = useState("");
  const [path, setPath] = useState("");
  const [needs, setNeeds] = useState<string[]>([]);
  const code = task.steps.filter((step) => step.type === "code");
  return (
    <Dialog title="Add a step" onClose={onClose}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void run(() => post(`tasks/${task.id}/plan/add`, { title, note, path, needs })).then(
            (worked) => worked && onClose(),
          );
        }}
      >
        <label>
          What it does
          <input value={title} autoFocus onChange={(event) => setTitle(event.target.value)} />
        </label>
        <label>
          Why
          <input value={note} onChange={(event) => setNote(event.target.value)} />
        </label>
        <label>
          File
          <input value={path} spellCheck={false} onChange={(event) => setPath(event.target.value)} />
        </label>
        {code.length > 0 && (
          <fieldset>
            <legend>Comes after</legend>
            {code.map((step) => (
              <label key={step.id} className="pick">
                <input
                  type="checkbox"
                  checked={needs.includes(step.id)}
                  onChange={(event) =>
                    setNeeds(
                      event.target.checked
                        ? [...needs, step.id]
                        : needs.filter((need) => need !== step.id),
                    )
                  }
                />
                {step.title}
              </label>
            ))}
          </fieldset>
        )}
        <Problem text={error} />
        <div className="row">
          <button className="go" disabled={busy || !title.trim()}>
            Add it
          </button>
          <button type="button" onClick={onClose}>
            Cancel
          </button>
        </div>
      </form>
    </Dialog>
  );
}
