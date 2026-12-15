import { useEffect, useState } from "react";
import { get, post, useAction } from "./api";
import { Problem } from "./Dialog";
import { Note } from "./Note";
import { Station } from "./Station";
import type { ReviewRun, Settings, Task } from "./types";

type Look = {
  ready: boolean;
  remotes: { name: string; url: string }[];
  remote: string;
  base: string;
  bases: string[];
  branch: string;
  title: string;
  body: string;
  author: string;
  files: string[];
  passed: boolean;
  extra: string[];
  conflict: boolean;
  link: string;
};
type Fields = { title: string; body: string; branch: string; remote: string; base: string };

/** The one pull request of the change: a branch here first, then a push if the person presses. */
export function Pull(props: { task: Task; onSelect: (id: string) => void }) {
  const { task } = props;
  const [look, setLook] = useState<Look | null>(null);
  const [typed, setTyped] = useState<Partial<Fields>>({});
  const [settings, setSettings] = useState<Settings | null>(null);
  const [ran, setRan] = useState<ReviewRun | null>(null);
  const looking = useAction();
  const reviewing = useAction();
  const { busy, error, run } = useAction();
  const pr = task.pr;
  const place = new URLSearchParams({ remote: typed.remote ?? "", base: typed.base ?? "" });
  const asked = `tasks/${task.id}/pr?${place.toString()}`;
  useEffect(() => {
    let old = false;
    void looking.run(async () => {
      const found = await get<Look>(asked);
      if (!old) setLook(found);
    });
    get<Settings>("settings").then(
      (found) => {
        if (!old) setSettings(found);
      },
      () => undefined, // the button is only not shown; the pull request itself is not affected
    );
    return () => {
      old = true;
    };
  }, [asked, task.seq]);

  if (!look) return <Problem text={looking.error} />;
  const { title, body, branch, remote, base } = look;
  const fields: Fields = { title, body, branch, remote, base, ...typed };
  if (!fields.base) fields.base = base;
  const set = (some: Partial<Fields>) => setTyped({ ...typed, ...some });
  const url = look.remotes.find((known) => known.name === fields.remote)?.url ?? "";
  const names = Object.keys(fields) as (keyof Fields)[];
  const current = !!pr && pr.source === task.head && names.every((name) => fields[name] === pr[name]);
  const pushed = !!pr?.pushed;
  const sent = current && pr.pushed === pr.commit;

  const make = () =>
    run(async () => {
      await post(`tasks/${task.id}/pr`, fields);
      setTyped({});
    });
  const push = () =>
    run(() => post(`tasks/${task.id}/pr/push`, { commit: pr?.commit ?? "", url }));
  const publish = () =>
    reviewing.run(async () => {
      const done = await post<Omit<ReviewRun, "commit" | "output" | "at"> & { output: string }>(
        `tasks/${task.id}/pr/review-command`,
        { commit: pr?.commit ?? "" },
      );
      setRan({ ...done, commit: pr?.commit ?? "", at: Date.now() / 1000 });
    });
  const command = settings?.values.review_command ?? [];
  const last = [ran, pr?.review].find((found) => found && found.commit === pr?.commit) ?? null;
  const review = (text: string) =>
    run(async () => {
      const { step } = await post<{ step: string }>(`tasks/${task.id}/pr/review`, { text });
      if (step) props.onSelect(step);
    });

  return (
    <>
      {!look.ready && (
        <p className="dim">
          {pr ? "It can be updated once every step is accepted." : "Comes once every step is accepted."}
        </p>
      )}
      {look.ready && (
        <form
          className="pull"
          onSubmit={(event) => {
            event.preventDefault();
            void make();
          }}
        >
          <label>
            Title
            <input value={fields.title} onChange={(event) => set({ title: event.target.value })} />
          </label>
          <label>
            Text
            <textarea
              rows={9}
              value={fields.body}
              onChange={(event) => set({ body: event.target.value })}
            />
          </label>
          <label>
            Branch
            <input
              value={fields.branch}
              disabled={pushed}
              spellCheck={false}
              onChange={(event) => set({ branch: event.target.value })}
            />
          </label>
          <label>
            Merge into
            {look.bases.length ? (
              <select value={fields.base} onChange={(event) => set({ base: event.target.value })}>
                {[...new Set([fields.base, ...look.bases])].map((name) => (
                  <option key={name}>{name}</option>
                ))}
              </select>
            ) : (
              <input
                value={fields.base}
                spellCheck={false}
                onChange={(event) => set({ base: event.target.value })}
              />
            )}
          </label>
          {look.remotes.length > 1 && (
            <label>
              Remote
              <select
                value={fields.remote}
                disabled={pushed}
                onChange={(event) => setTyped({ ...typed, remote: event.target.value, base: "" })}
              >
                {look.remotes.map((known) => (
                  <option key={known.name}>{known.name}</option>
                ))}
              </select>
            </label>
          )}
          <details>
            <summary>
              One commit, {look.files.length} file{look.files.length === 1 ? "" : "s"}
            </summary>
            {look.files.map((path) => (
              <code key={path} className="line-of">
                {path}
              </code>
            ))}
          </details>
          <p className="dim">
            {look.author ? `By ${look.author}` : "Git does not know your name and email yet."}
          </p>
          {!task.check && <p className="note">No check command is set.</p>}
          {task.check && !look.passed && <p className="note bad">The check fails.</p>}
          {look.conflict && (
            <p className="note bad">
              It conflicts with {fields.base}, as last fetched. You can still send it.
            </p>
          )}
          {look.extra.length > 0 && (
            <div className="note">
              Also yours, and not in {fields.base} yet, so they come along:
              {look.extra.map((line) => (
                <code key={line} className="line-of">
                  {line}
                </code>
              ))}
            </div>
          )}
          {current ? (
            <p className="note ok with">
              <Station kind="done" />
              <span>
                The branch <code>{pr.branch}</code> is in your repo.
              </span>
            </p>
          ) : (
            <div className="row">
              <button
                className="primary large"
                disabled={busy || !fields.title.trim() || !fields.branch.trim()}
              >
                {pr ? "Update the branch" : "Make the branch"}
              </button>
              <span className="dim">Only on this computer.</span>
            </div>
          )}
        </form>
      )}
      {look.ready && current && !sent && pr.remote && (
        <div className="note pushnote">
          <p>
            Sends <code>{pr.branch}</code> to <code>{url}</code>. Other people may see it.
          </p>
          <button className="primary" disabled={busy} onClick={() => void push()}>
            {busy ? "Pushing…" : `Push to ${pr.remote}`}
          </button>
        </div>
      )}
      {look.ready && current && command.length > 0 && (
        <div className="note">
          <p>
            Runs your review command for <code>{pr.branch}</code>. Your own files are left as they
            are.
          </p>
          <button disabled={reviewing.busy} onClick={() => void publish()}>
            {reviewing.busy ? "Running…" : (settings?.values.review_label ?? "Publish review")}
          </button>
          {last && !reviewing.busy && <Ran run={last} />}
        </div>
      )}
      {look.ready && look.remotes.length === 0 && (
        <p className="dim">This repo has no remote, so nothing can be sent.</p>
      )}
      {pushed && (
        <>
          <p className={sent ? "ok" : "dim"}>{sent ? "Pushed." : "An older version is pushed."}</p>
          {look.link ? (
            <p>
              <a href={look.link} target="_blank" rel="noreferrer">
                Open the pull request page
              </a>
            </p>
          ) : (
            <p className="dim">Open the pull request on your server.</p>
          )}
          <Note
            open="Paste a review comment"
            send="Send to the agent"
            hint="A comment, or what failed there. Name the file if you can."
            busy={busy}
            onSend={(text) => void review(text)}
          />
        </>
      )}
      <Problem text={error || looking.error || reviewing.error} />
    </>
  );
}

/** What the review command did: how it ended, what it printed, and the address it gave. */
function Ran({ run }: { run: ReviewRun }) {
  return (
    <div>
      <p className={run.code === 0 ? "ok" : "bad"}>
        {run.timed_out ? "Stopped for taking too long" : `Exit code ${run.code}`}, {run.seconds} s
      </p>
      {run.url && (
        <p>
          <a href={run.url} target="_blank" rel="noreferrer">
            {run.url}
          </a>
        </p>
      )}
      <details>
        <summary>Output</summary>
        <pre className="output" style={{ fontFamily: "Consolas, 'Cascadia Mono', monospace" }}>
          {run.output || "(nothing)"}
        </pre>
      </details>
    </div>
  );
}
