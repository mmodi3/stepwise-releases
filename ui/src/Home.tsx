import { useEffect, useRef, useState } from "react";
import { get, post, useAction, useLive } from "./api";
import { Dialog, Problem } from "./Dialog";
import { PlanOffer, usePasted } from "./Plan";
import { openSettings } from "./nav";
import { ThemeButton } from "./theme";
import type { Agents, Home as HomeData, Inbox, Opened } from "./types";
import { Brand, Icon } from "./Icon";

export const nameOf = (path: string) => path.split(/[\\/]/).filter(Boolean).pop() ?? path;

/** A task from the command line, applied to the form: its id, and what to fill in. */
type Prefill = Pick<Inbox, "id" | "message" | "plan">;

export function Home() {
  const { lost } = useLive(null);
  const [home, setHome] = useState<HomeData | null>(null);
  const [agents, setAgents] = useState<Agents | null>(null);
  const [path, setPath] = useState("");
  const [repo, setRepo] = useState<Opened | null>(null);
  const [removing, setRemoving] = useState<HomeData["tasks"][number] | null>(null);
  const [prefill, setPrefill] = useState<Prefill | null>(null);
  const [waiting, setWaiting] = useState<Inbox | null>(null);
  const loading = useAction();
  const opening = useAction();
  // What the interval below needs to know, without starting it over at every key press.
  const typed = useRef({ message: false, path: false });
  const seen = useRef(new Set<string>());
  const busy = useRef(false);
  const shown = useRef({ repo: false });
  shown.current.repo = repo !== null;

  const load = () => loading.run(async () => setHome(await get<HomeData>("home")));
  useEffect(() => {
    void load();
  }, []);

  const open = (folder: string) =>
    opening.run(async () => {
      typed.current.path = false;
      setPath(folder);
      setRepo(await post<Opened>("repo/open", { path: folder }));
    });
  const finish = (id: string) => {
    seen.current.add(id);
    return post(`inbox/${id}/done`).catch(() => undefined); // gone already is as good as done
  };
  const use = (request: Inbox) =>
    opening.run(async () => {
      seen.current.add(request.id);
      setWaiting(null);
      typed.current.path = false;
      setPath(request.path);
      setRepo(await post<Opened>("repo/open", { path: request.path }));
      setPrefill({ id: request.id, message: request.message, plan: request.plan });
    });
  const look = async () => {
    if (busy.current) return;
    busy.current = true;
    try {
      const request = await get<Inbox | null>("inbox");
      if (!request || seen.current.has(request.id)) return;
      const typing = shown.current.repo ? typed.current.message : typed.current.path;
      if (typing) {
        seen.current.add(request.id);
        setWaiting(request);
      } else {
        await use(request);
      }
    } catch {
      // Not answering now: the next look tries again.
    } finally {
      busy.current = false;
    }
  };
  useEffect(() => {
    void look();
    const timer = window.setInterval(() => void look(), 2000);
    window.addEventListener("focus", look);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", look);
    };
  }, []);
  const pick = () =>
    opening.run(async () => {
      const { path: chosen } = await post<{ path: string | null }>("pick");
      if (!chosen) return;
      typed.current.path = false;
      setPath(chosen);
      setRepo(await post<Opened>("repo/open", { path: chosen }));
    });

  return (
    <div className="home">
      <header className="top">
        <Brand />
        <span className="space" />
        <button className="quiet" title="Settings (Ctrl+,)" onClick={openSettings}>
          <Icon name="gear" />
          Settings
        </button>
        <ThemeButton />
      </header>
      <main>
        {lost && <p className="note bad">Stepwise has closed. Open it again.</p>}
        {waiting && (
          <div className="note" role="group" aria-label="A task is waiting">
            <div>
              A task is waiting from the command line: <b>{nameOf(waiting.path)}</b>
            </div>
            <div className="said dim" title={waiting.message}>
              {waiting.message.trim().split("\n")[0]}
            </div>
            <div className="row">
              <button className="go" disabled={opening.busy} onClick={() => void use(waiting)}>
                Load it
              </button>
              <button
                disabled={opening.busy}
                onClick={() => {
                  void finish(waiting.id);
                  setWaiting(null);
                }}
              >
                Discard
              </button>
            </div>
          </div>
        )}
        {repo ? (
          <Begin
            repo={repo}
            prefill={prefill}
            onTyped={(has) => (typed.current.message = has)}
            onFinished={(id) => {
              void finish(id);
              setPrefill(null);
            }}
            onBack={() => {
              if (prefill) void finish(prefill.id);
              typed.current.message = false;
              setPrefill(null);
              setRepo(null);
            }}
            onChange={setRepo}
            blocked={!agents || !!agents.problem}
          />
        ) : (
          <>
          {!home?.tasks.length && (
          <div className="welcome">
            <h1>Change code one reviewed step at a time</h1>
            <p>
              Say what you want changed. Claude Code plans it as steps, and nothing is written until you
              accept each one.
            </p>
          </div>
          )}
          <section className="card">
            <h2>Choose a repo</h2>
            <form
              className="row"
              onSubmit={(event) => {
                event.preventDefault();
                if (path.trim()) void open(path.trim());
              }}
            >
              <input
                aria-label="Repo folder"
                placeholder={/Mac/.test(navigator.platform) ? "~/code/my-project" : "C:\\code\\my-project"}
                value={path}
                onChange={(event) => {
                  typed.current.path = event.target.value.trim() !== "";
                  setPath(event.target.value);
                }}
                spellCheck={false}
                autoFocus
              />
              <button className="go" disabled={opening.busy || !path.trim()}>
                Open
              </button>
              {home?.can_pick && (
                <button type="button" disabled={opening.busy} onClick={() => void pick()}>
                  Browse
                </button>
              )}
            </form>
            <Problem text={opening.error || loading.error} />
            {!!home?.repos.length && (
              <>
                <h3>Recent repos</h3>
                <ul className="list">
                  {home.repos.slice(0, 8).map((known) => (
                    <li key={known.path}>
                      <button onClick={() => void open(known.path)}>
                        <b>{nameOf(known.path)}</b>
                        <span className="dim">{known.path}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </section>
          </>
        )}
        {!repo && !!home?.tasks.length && (
          <section className="card">
            <h3>Your tasks</h3>
            <ul className="list">
              {home.tasks.map((task) => (
                <li key={task.id} className="with">
                  <a href={`#/task/${task.id}`}>
                    <b>{task.title}</b>
                    <span className="dim">
                      {nameOf(task.repo)} ·{" "}
                      {task.steps > 0 && task.done === task.steps
                        ? `All ${task.steps} steps done`
                        : `${task.done} of ${task.steps} steps done`}
                    </span>
                  </a>
                  <button
                    className="quiet"
                    aria-label={`Delete ${task.title}`}
                    title="Delete this task"
                    onClick={() => setRemoving(task)}
                  >
                    <Icon name="close" />
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}
        <AgentCard agents={agents} onFound={setAgents} />
      </main>
      {removing && (
        <Remove
          task={removing}
          onClose={() => {
            setRemoving(null);
            void load();
          }}
        />
      )}
    </div>
  );
}

function Remove(props: { task: HomeData["tasks"][number]; onClose: () => void }) {
  const { busy, error, run } = useAction();
  const { task } = props;
  return (
    <Dialog title="Delete this task?" onClose={props.onClose}>
      <p>
        <b>{task.title}</b>
      </p>
      <p>
        Its chat, its safe copy and its own branch are deleted. Work you did not apply is lost. Your
        folder <code>{task.repo}</code> and a pull request branch stay as they are.
      </p>
      <Problem text={error} />
      <div className="row">
        <button
          className="danger"
          disabled={busy}
          onClick={() =>
            void run(() => post(`tasks/${task.id}/delete`)).then((done) => done && props.onClose())
          }
        >
          {busy ? "Deleting…" : "Delete it"}
        </button>
        <button onClick={props.onClose}>Keep it</button>
      </div>
    </Dialog>
  );
}

/** Which agent is used, found anew each time. */
function AgentCard(props: { agents: Agents | null; onFound: (agents: Agents) => void }) {
  const { agents } = props;
  const { busy, error, run } = useAction();
  const [typed, setTyped] = useState("");
  const look = () => run(async () => props.onFound(await get<Agents>("agent")));
  const use = (path: string) =>
    run(async () => {
      await post("agent/use", { path });
      props.onFound(await get<Agents>("agent"));
    });
  const browse = () =>
    run(async () => {
      const { path } = await post<{ path: string | null }>("pick/file");
      if (!path) return;
      await post("agent/use", { path });
      props.onFound(await get<Agents>("agent"));
    });
  useEffect(() => {
    void look();
  }, []);

  if (!agents) return <p className="dim">{error || "Looking for agents…"}</p>;
  const choose = agents.agents.length > 1;
  const only = agents.agents[0];
  if (!agents.problem && !choose && only)
    return (
      <div className="agent-line dim" role="group" aria-label="Agent">
        <span>
          Using <b>{only.name}</b> {only.version}
        </span>
        <span aria-hidden="true">·</span>
        <button className="link" disabled={busy} onClick={() => void look()}>
          {busy ? "Looking…" : "Check again"}
        </button>
        <Problem text={error} />
      </div>
    );
  return (
    <section className={`card agents ${agents.problem ? "bad" : ""}`} aria-label="Agent">
      {agents.problem && (
        <p className="error" role="alert">
          {agents.problem}
        </p>
      )}
      {agents.agents.map((agent) => (
        <label key={agent.path} className="pick">
          {choose && (
            <input
              type="radio"
              name="agent"
              checked={agent.path === agents.used}
              disabled={busy}
              onChange={() => void use(agent.path)}
            />
          )}
          <span>
            <b>{agent.name}</b> {agent.version} <span className="dim">{agent.path}</span>
          </span>
        </label>
      ))}
      <Problem text={error} />
      <div className="row">
        <button disabled={busy} onClick={() => void look()}>
          {busy ? "Looking…" : "Check again"}
        </button>
        {agents.can_pick ? (
          <button disabled={busy} onClick={() => void browse()}>
            Choose a program
          </button>
        ) : (
          !agents.agents.length && (
            <form
              className="row"
              onSubmit={(event) => {
                event.preventDefault();
                if (typed.trim()) void use(typed.trim());
              }}
            >
              <input
                aria-label="Program of the agent"
                placeholder="Where its program is"
                value={typed}
                spellCheck={false}
                onChange={(event) => setTyped(event.target.value)}
              />
              <button disabled={busy || !typed.trim()}>Use it</button>
            </form>
          )
        )}
      </div>
    </section>
  );
}

function Begin(props: {
  repo: Opened;
  blocked: boolean;
  prefill: Prefill | null;
  onTyped: (typed: boolean) => void;
  onFinished: (id: string) => void;
  onBack: () => void;
  onChange: (repo: Opened) => void;
}) {
  const { repo } = props;
  const [setup, setSetup] = useState(repo.setup);
  const [check, setCheck] = useState(repo.check);
  const [editing, setEditing] = useState(!repo.confirmed);
  const [message, setMessage] = useState("");
  const [asPlan, setAsPlan] = useState(true);
  const plan = usePasted(message);
  const { busy, error, run } = useAction();
  const { prefill } = props;

  // A task from the command line fills in the form, also when this repo was open already.
  useEffect(() => {
    if (!prefill) return;
    setMessage(prefill.message);
    setAsPlan(prefill.plan);
  }, [prefill?.id]);
  useEffect(() => {
    props.onTyped(message.trim() !== "" || setup !== repo.setup || check !== repo.check);
  }, [message, setup, check, repo.setup, repo.check]);
  useEffect(() => () => props.onTyped(false), []);

  const label = plan && asPlan ? "Use this plan" : "Plan it";
  const confirm = () =>
    run(async () => {
      await post("repo/confirm", { path: repo.path, setup, check });
      props.onChange({ ...repo, setup, check, confirmed: true });
      setEditing(false);
    });
  const begin = () =>
    run(async () => {
      const { id } = await post<{ id: string }>("tasks", {
        path: repo.path,
        message,
        plan: plan !== null && asPlan,
      });
      if (prefill) props.onFinished(prefill.id);
      location.hash = `/task/${id}`;
    });

  return (
    <section className="card">
      <button className="link" onClick={props.onBack}>
        <Icon name="back" />
        Other repo
      </button>
      <h1>{nameOf(repo.path)}</h1>
      <p className="dim path-line">{repo.path}</p>
      {prefill && (
        <p className="note" role="status">
          {editing
            ? "Filled in from the command line. Confirm these commands first, then plan the change."
            : `Filled in from the command line. Review it, then press ${label}.`}
        </p>
      )}
      {editing ? (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void confirm();
          }}
        >
          <p>Stepwise runs these in a safe copy of the repo. They run your code, so confirm them once.</p>
          <CommandFields
            path={repo.path}
            setup={setup}
            check={check}
            onSetup={setSetup}
            onCheck={setCheck}
          />
          <button className="go" disabled={busy}>
            Use these
          </button>
        </form>
      ) : (
        <>
          <p className="dim">
            Build and test: <code>{repo.check || "none"}</code>{" "}
            <button className="link" onClick={() => setEditing(true)}>
              Change
            </button>
          </p>
          <Missing path={repo.path} setup={repo.setup} check={repo.check} />
          {repo.dirty && (
            <p className="note">
              You have changes that are not committed. Stepwise leaves them alone and starts from
              your last commit.
            </p>
          )}
          <form
            onSubmit={(event) => {
              event.preventDefault();
              if (message.trim()) void begin();
            }}
          >
            <label>
              What do you want to change? Or paste a plan.
              <textarea
                autoFocus
                rows={5}
                value={message}
                onChange={(event) => setMessage(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && (event.ctrlKey || event.metaKey))
                    event.currentTarget.form?.requestSubmit();
                }}
              />
            </label>
            {plan && <PlanOffer plan={plan} use={asPlan} onUse={setAsPlan} />}
            <button className="go" disabled={busy || props.blocked || !message.trim()}>
              {busy ? "Starting…" : label}
            </button>
          </form>
        </>
      )}
      <Problem text={error} />
    </section>
  );
}

/** Programs the commands name that are not on this computer. */
function Missing(props: { path: string; setup: string; check: string }) {
  const { path, setup, check } = props;
  const [missing, setMissing] = useState<string[]>([]);
  const [places, setPlaces] = useState<Record<string, string>>({});
  const { busy, error, run } = useAction();
  const look = () =>
    post<{ missing: string[] }>("repo/missing", { path, setup, check }).then(
      (said) => setMissing(said.missing),
      () => setMissing([]),
    );
  useEffect(() => {
    const timer = window.setTimeout(() => void look(), 300);
    return () => window.clearTimeout(timer);
  }, [path, setup, check]);
  if (!missing.length) return null;
  const use = (name: string, at: string) =>
    run(async () => {
      await post("tool", { name, path: at });
      await look();
    });
  return (
    <div className="note bad">
      {missing.map((name) => (
        <div key={name}>
          <b>{name}</b> was not found on this computer.
          <div className="row">
            <input
              aria-label={`Where ${name} is`}
              placeholder={`Where ${name} is`}
              value={places[name] ?? ""}
              spellCheck={false}
              onChange={(event) => setPlaces({ ...places, [name]: event.target.value })}
            />
            <button
              type="button"
              disabled={busy || !places[name]?.trim()}
              onClick={() => void use(name, places[name]?.trim() ?? "")}
            >
              Use it
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  const { path: at } = await post<{ path: string | null }>("pick/file");
                  if (at) {
                    await post("tool", { name, path: at });
                    await look();
                  }
                })
              }
            >
              Browse
            </button>
            <button type="button" disabled={busy} onClick={() => void look()}>
              Check again
            </button>
          </div>
        </div>
      ))}
      <Problem text={error} />
    </div>
  );
}

export function CommandFields(props: {
  path: string;
  setup: string;
  check: string;
  onSetup: (text: string) => void;
  onCheck: (text: string) => void;
}) {
  return (
    <>
      <label>
        Set up (once per task)
        <input
          value={props.setup}
          placeholder="Nothing"
          onChange={(event) => props.onSetup(event.target.value)}
          spellCheck={false}
        />
      </label>
      <label>
        Build and test (after each step)
        <input
          value={props.check}
          placeholder="Nothing: steps are saved but not checked"
          onChange={(event) => props.onCheck(event.target.value)}
          spellCheck={false}
        />
      </label>
      <Missing path={props.path} setup={props.setup} check={props.check} />
    </>
  );
}
