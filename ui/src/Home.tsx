import { useEffect, useRef, useState, type ReactNode } from "react";
import { get, post, useAction, useLive } from "./api";
import { Dialog, Problem } from "./Dialog";
import { PlanOffer, usePasted } from "./Plan";
import { isMac, openSettings } from "./nav";
import { ThemeButton } from "./theme";
import type { Agents, Home as HomeData, Inbox, Opened, Status } from "./types";
import { Brand, Icon } from "./Icon";
import { Station, type StationKind } from "./Station";

export const nameOf = (path: string) => path.split(/[\\/]/).filter(Boolean).pop() ?? path;

/** A path as the person thinks of it: their home folder is ~. */
export const homely = (path: string) =>
  path.replace(/^\/(?:Users|home)\/[^/]+(?=\/|$)/, "~").replace(/^[A-Za-z]:\\Users\\[^\\]+(?=\\|$)/, "~");

type Row = HomeData["tasks"][number];

/** One stop on a line of stations: the line above it, the line below it, its station, its words. */
export function Stop(props: {
  station: StationKind;
  big?: boolean;
  up?: string;
  down?: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <li className={`stop ${props.className ?? ""}`}>
      {props.up && <span className={`seg-up ${props.up}`} />}
      {props.down && <span className={`seg-dn ${props.down}`} />}
      <Station kind={props.station} size={props.big ? "big" : "normal"} />
      {props.children}
    </li>
  );
}

/** request: the oldest task request from the command line, looked for by the app. */
export function Home({ request }: { request: Inbox | null }) {
  const { lost } = useLive(null);
  const [home, setHome] = useState<HomeData | null>(null);
  const [agents, setAgents] = useState<Agents | null>(null);
  const [path, setPath] = useState("");
  const [repo, setRepo] = useState<Opened | null>(null);
  const [removing, setRemoving] = useState<Row | null>(null);
  const [prefill, setPrefill] = useState<Inbox | null>(null);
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
      setPrefill(request);
    });
  const receive = async (request: Inbox) => {
    if (busy.current || seen.current.has(request.id)) return;
    busy.current = true;
    try {
      const typing = shown.current.repo ? typed.current.message : typed.current.path;
      if (typing) {
        seen.current.add(request.id);
        setWaiting(request);
      } else {
        await use(request);
      }
    } finally {
      busy.current = false;
    }
  };
  useEffect(() => {
    if (request) void receive(request);
  }, [request?.id]);
  const pick = () =>
    opening.run(async () => {
      const { path: chosen } = await post<{ path: string | null }>("pick");
      if (!chosen) return;
      typed.current.path = false;
      setPath(chosen);
      setRepo(await post<Opened>("repo/open", { path: chosen }));
    });

  const tasks = home?.tasks ?? [];
  const returning = !repo && tasks.length > 0;
  const field = (
    <PathField
      path={path}
      busy={opening.busy}
      canPick={!!home?.can_pick}
      onPath={(text) => {
        typed.current.path = text.trim() !== "";
        setPath(text);
      }}
      onOpen={(folder) => void open(folder)}
      onPick={() => void pick()}
    />
  );
  const recent = !!home?.repos.length && (
    <RecentRepos repos={home.repos} busy={opening.busy} onOpen={(folder) => void open(folder)} />
  );
  const agentLine = <AgentLine agents={agents} onFound={setAgents} />;

  return (
    <div className="home">
      <header className="top pywebview-drag-region">
        <Brand />
        <span className="space" />
        <button className="quiet" onClick={openSettings}>
          <Icon name="gear" />
          Settings
          <kbd aria-hidden="true">{isMac ? "⌘," : "Ctrl+,"}</kbd>
        </button>
        <ThemeButton />
      </header>
      <main className={returning ? "wide" : repo ? "begin" : "first"}>
        {lost && <p className="note">Stepwise has closed. Open it again.</p>}
        {waiting && (
          <div className="note you with banner" role="group" aria-label="A task is waiting">
            <Station kind="you" />
            <div className="grow">
              <div>
                A task is waiting from the command line: <b>{nameOf(waiting.path)}</b>
              </div>
              <div className="said dim clip" title={waiting.message}>
                {waiting.message.trim().split("\n")[0]}
              </div>
            </div>
            <button className="small" disabled={opening.busy} onClick={() => void use(waiting)}>
              Use it
            </button>
            <button
              className="small quiet"
              disabled={opening.busy}
              onClick={() => {
                void finish(waiting.id);
                setWaiting(null);
              }}
            >
              Dismiss
            </button>
          </div>
        )}
        {repo ? (
          <Begin
            key={repo.path}
            repo={repo}
            prefill={prefill}
            onTyped={(has) => (typed.current.message = has)}
            onFinished={(id) => {
              void finish(id);
              setPrefill(null);
            }}
            onBack={() => {
              // A request from the command line is not thrown away: it waits as the banner.
              if (prefill) setWaiting(prefill);
              typed.current.message = false;
              setPrefill(null);
              setRepo(null);
              void load();
            }}
            onChange={setRepo}
            blocked={!agents || !!agents.problem}
          />
        ) : null}
        {repo ? (
          agentLine
        ) : returning ? (
          <>
            <section className="tasks" aria-labelledby="h-tasks">
              <div className="sect">
                <h2 id="h-tasks">Your tasks</h2>
                <span className="small dim">{countWords(tasks)}</span>
              </div>
              <ul className="group">
                {sorted(tasks).map((task) => (
                  <TaskRow key={task.id} task={task} onDelete={() => setRemoving(task)} />
                ))}
              </ul>
              <Problem text={loading.error} />
              {agentLine}
            </section>
            <section className="starter" aria-labelledby="h-start">
              <div className="sect">
                <h2 id="h-start">Start a change</h2>
              </div>
              {field}
              <Problem text={opening.error} />
              {recent && (
                <>
                  <h3 className="sub">Recent repos</h3>
                  {recent}
                </>
              )}
            </section>
          </>
        ) : (
          <>
            <h1>Change code one reviewed step at a time</h1>
            <p className="lead">
              Say what you want changed. Claude Code plans it as steps, and nothing is written until
              you accept each one.
            </p>
            <ol className="flowline">
              <Stop station="now" down="todo">
                <div className="head">
                  <h2>Choose a repo</h2>
                </div>
                <div className="body">
                  {field}
                  <p className="hint">
                    A folder with a git repo. Stepwise works in a safe copy of it, never in the
                    folder itself.
                  </p>
                  <Problem text={opening.error || loading.error} />
                  {recent}
                </div>
              </Stop>
              <Stop station="plan" up="todo" down="todo" className="later">
                <div className="head">
                  <h2>Confirm its commands</h2>
                  <span className="sum">Set up, and build and test. They run in the safe copy.</span>
                </div>
              </Stop>
              <Stop station="plan" up="todo" className="later">
                <div className="head">
                  <h2>Describe the change</h2>
                  <span className="sum">
                    Or paste a plan. Nothing runs until you press the button.
                  </span>
                </div>
              </Stop>
            </ol>
            {agentLine}
          </>
        )}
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

function PathField(props: {
  path: string;
  busy: boolean;
  canPick: boolean;
  onPath: (text: string) => void;
  onOpen: (path: string) => void;
  onPick: () => void;
}) {
  return (
    <form
      className="pathrow"
      onSubmit={(event) => {
        event.preventDefault();
        if (props.path.trim()) props.onOpen(props.path.trim());
      }}
    >
      <input
        className="mono"
        aria-label="Repo folder"
        placeholder={isMac ? "~/code/my-project" : "C:\\code\\my-project"}
        value={props.path}
        onChange={(event) => props.onPath(event.target.value)}
        spellCheck={false}
        autoFocus
      />
      {props.canPick && (
        <button type="button" disabled={props.busy} onClick={props.onPick}>
          <Icon name="folder" />
          Choose…
        </button>
      )}
      <button className="primary" disabled={props.busy || !props.path.trim()}>
        Open
      </button>
    </form>
  );
}

function RecentRepos(props: { repos: HomeData["repos"]; busy: boolean; onOpen: (path: string) => void }) {
  return (
    <ul className="group" aria-label="Recent repos">
      {props.repos.slice(0, 8).map((known) => (
        <li key={known.path}>
          <button className="item" disabled={props.busy} onClick={() => props.onOpen(known.path)}>
            <Icon name="folder" />
            <span className="two">
              <b>{nameOf(known.path)}</b>
              <span className="path clip" title={known.path}>
                {homely(known.path)}
              </span>
            </span>
            <span className="go-mark">
              <Icon name="chev" />
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

/** Tasks that need the person first, then the newest. */
const sorted = (tasks: Row[]) =>
  [...tasks].sort((a, b) => Number(b.waiting > 0) - Number(a.waiting > 0) || b.created - a.created);

function countWords(tasks: Row[]): string {
  const need = tasks.filter((task) => task.waiting > 0).length;
  const all = `${tasks.length} ${tasks.length === 1 ? "task" : "tasks"}`;
  return need ? `${all}, ${need} ${need === 1 ? "needs" : "need"} you` : all;
}

/** Where a task stands, in words, and the tone of those words. */
export function rowStatus(task: Row): { words: string; tone: string } {
  const at = task.line.findIndex((status) => status === "waiting");
  const failed = task.line.findIndex((status) => status === "failed");
  if (task.waiting > 1) return { words: `${task.waiting} steps need you`, tone: "you-t" };
  if (task.waiting === 1)
    return {
      words: at >= 0 ? `Step ${at + 1} needs your review` : "Needs your answer",
      tone: "you-t",
    };
  if (failed >= 0) return { words: `Step ${failed + 1} failed`, tone: "fail-t" };
  if (!task.steps) return { words: "No steps yet", tone: "" };
  if (task.done === task.steps)
    return task.applied
      ? { words: "Applied", tone: "" }
      : { words: `All ${task.steps} steps done, not applied yet`, tone: "" };
  return { words: `${task.done} of ${task.steps} steps done`, tone: "" };
}

const DOT: Partial<Record<Status, string>> = { done: "d", waiting: "y", failed: "f" };

/** The task's line in small: green done, amber needs you, red failed, hollow the rest. */
function MiniRail({ line }: { line: Status[] }) {
  const shown = line.slice(0, 8);
  return (
    <span className="minirail" aria-hidden="true">
      {shown.map((status, index) => (
        <i key={index} className={DOT[status] ?? ""} />
      ))}
      {line.length > 8 && <span className="more-dots">+{line.length - 8}</span>}
    </span>
  );
}

function TaskRow({ task, onDelete }: { task: Row; onDelete: () => void }) {
  const { words, tone } = rowStatus(task);
  return (
    <li className="taskrow">
      <a className="item" href={`#/task/${task.id}`}>
        <span className="two">
          <b className="clip">{task.title}</b>
          <span>
            <span className="strong repo">{nameOf(task.repo)}</span>{" "}
            <span className={tone}>{words}</span>
          </span>
        </span>
        <MiniRail line={task.line} />
        <span className="go-mark">
          <Icon name="chev" />
        </span>
      </a>
      <button
        className="quiet icon delete"
        aria-label={`Delete ${task.title}`}
        title="Delete this task"
        onClick={onDelete}
      >
        <Icon name="close" />
      </button>
    </li>
  );
}

function Remove(props: { task: Row; onClose: () => void }) {
  const { busy, error, run } = useAction();
  const { task } = props;
  return (
    <Dialog title="Delete this task?" onClose={props.onClose}>
      <p className="strong">{task.title}</p>
      <p className="dim">
        Its chat, its safe copy and its own branch are deleted. Work you did not apply is lost. Your
        folder <code>{homely(task.repo)}</code> and a pull request branch stay as they are.
      </p>
      <Problem text={error} />
      <div className="dfoot">
        <button className="large" onClick={props.onClose}>
          Keep it
        </button>
        <button
          className="large danger fill"
          autoFocus
          disabled={busy}
          onClick={() =>
            void run(() => post(`tasks/${task.id}/delete`)).then((done) => done && props.onClose())
          }
        >
          {busy ? "Deleting…" : "Delete it"}
        </button>
      </div>
    </Dialog>
  );
}

/** Which agent is used, found anew each time: one quiet line, or what to do about it. */
function AgentLine(props: { agents: Agents | null; onFound: (agents: Agents) => void }) {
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

  if (!agents)
    return (
      <p className="agent-line dim" role="group" aria-label="Agent">
        <Station kind="work" size="tiny" />
        {error || "Looking for Claude Code…"}
      </p>
    );
  const choose = agents.agents.length > 1;
  const only = agents.agents[0];
  const again = (
    <button className="link" disabled={busy} onClick={() => void look()}>
      {busy ? "Looking…" : "Check again"}
    </button>
  );
  if (!agents.problem && !choose && only)
    return (
      <div className="agent-line dim" role="group" aria-label="Agent">
        <Station kind="done" size="tiny" />
        <span>
          Using <b>{only.name}</b> {only.version}
        </span>
        {again}
        <Problem text={error} />
      </div>
    );
  return (
    <section
      className={`note with agents ${agents.problem ? "bad" : ""}`}
      role="group"
      aria-label="Agent"
    >
      <Station kind={agents.problem ? "fail" : "done"} />
      <div className="grow">
        {agents.problem && (
          <p className="strong" role="alert">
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
              <b>{agent.name}</b> {agent.version} <span className="dim mono">{agent.path}</span>
            </span>
          </label>
        ))}
        <Problem text={error} />
        <div className="row">
          {!agents.agents.length && (
            <form
              className="pathrow"
              onSubmit={(event) => {
                event.preventDefault();
                if (typed.trim()) void use(typed.trim());
              }}
            >
              <input
                className="mono"
                aria-label="Program of the agent"
                placeholder="Where its program is"
                value={typed}
                spellCheck={false}
                onChange={(event) => setTyped(event.target.value)}
              />
              <button disabled={busy || !typed.trim()}>Use it</button>
            </form>
          )}
          {agents.can_pick && (
            <button disabled={busy} onClick={() => void browse()}>
              Choose…
            </button>
          )}
          <button disabled={busy} onClick={() => void look()}>
            {busy ? "Looking…" : "Check again"}
          </button>
        </div>
      </div>
    </section>
  );
}

function Begin(props: {
  repo: Opened;
  blocked: boolean;
  prefill: Inbox | null;
  onTyped: (typed: boolean) => void;
  onFinished: (id: string) => void;
  onBack: () => void;
  onChange: (repo: Opened) => void;
}) {
  const { repo, prefill } = props;
  const [setup, setSetup] = useState(repo.setup);
  const [check, setCheck] = useState(repo.check);
  const [editing, setEditing] = useState(!repo.confirmed);
  const [message, setMessage] = useState("");
  const [asPlan, setAsPlan] = useState(true);
  const [auto, setAuto] = useState(false);
  const plan = usePasted(message);
  const { busy, error, run } = useAction();

  // A task from the command line fills in the form, also when this repo was open already. Its
  // commands replace the guesses or the confirmed ones, and still wait for Use these.
  useEffect(() => {
    if (!prefill) return;
    setMessage(prefill.message);
    setAsPlan(prefill.plan);
    setAuto(prefill.mode === "automatic");
    const wanted = { setup: prefill.setup ?? setup, check: prefill.check ?? check };
    setSetup(wanted.setup);
    setCheck(wanted.check);
    if (!repo.confirmed || wanted.setup !== repo.setup || wanted.check !== repo.check)
      setEditing(true);
  }, [prefill?.id]);
  const given = {
    setup: prefill?.setup != null && prefill.setup === setup,
    check: prefill?.check != null && prefill.check === check,
  };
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
        auto,
      });
      if (prefill) props.onFinished(prefill.id);
      location.hash = `/task/${id}`;
    });
  const arrived = prefill
    ? prefill.plan
      ? "A plan arrived from the command line"
      : "A task arrived from the command line"
    : "";

  return (
    <ol className="flowline">
      <Stop station="done" down="kept">
        <div className="head">
          <h1 className="t3">{nameOf(repo.path)}</h1>
          <span className="mono small dim clip" title={repo.path}>
            {homely(repo.path)}
          </span>
          <span className="space" />
          <button className="link" onClick={props.onBack}>
            Other repo
          </button>
        </div>
      </Stop>
      {editing ? (
        <Stop station="you" big up="kept" down="todo">
          <div className="head">
            <h2>Confirm the commands</h2>
          </div>
          <form
            className="body"
            onSubmit={(event) => {
              event.preventDefault();
              void confirm();
            }}
          >
            {prefill && (
              <p className="note you" role="status">
                A task arrived from the command line. Confirm these commands first; nothing has run.
                {(prefill.setup !== null || prefill.check !== null) &&
                  " The command line filled them in; check them before you press Use these."}
              </p>
            )}
            <p className="dim measure">
              Stepwise runs these in a safe copy of the repo. They run your code, so confirm them
              once.
            </p>
            <CommandFields
              path={repo.path}
              setup={setup}
              check={check}
              given={given}
              onSetup={setSetup}
              onCheck={setCheck}
            />
            <div className="row">
              <button className="primary large" disabled={busy}>
                Use these
              </button>
              <span className="space" />
              <span className="small dim">You can change them later from the task.</span>
            </div>
            <Problem text={error} />
          </form>
        </Stop>
      ) : (
        <Stop station="done" up="kept" down="kept">
          <div className="head">
            <h2>Commands</h2>
            <span className="sum">Build and test</span>
            {repo.check ? <code>{repo.check}</code> : <span className="sum">none</span>}
            <span className="space" />
            <button className="link" onClick={() => setEditing(true)}>
              Change
            </button>
          </div>
        </Stop>
      )}
      {editing ? (
        <Stop station="plan" up="todo" className="later">
          <div className="head">
            <h2>{arrived || "Describe the change"}</h2>
            {!prefill && (
              <span className="sum">Or paste a plan. Nothing runs until you press the button.</span>
            )}
          </div>
          {prefill && (
            <div className="body">
              <pre className="arrived">{prefill.message}</pre>
            </div>
          )}
        </Stop>
      ) : (
        <Stop station={prefill ? "you" : "now"} big={!!prefill} up="kept">
          <div className="head">
            <h2>{arrived || "Describe the change"}</h2>
          </div>
          <form
            className="body"
            onSubmit={(event) => {
              event.preventDefault();
              if (message.trim()) void begin();
            }}
          >
            {prefill && (
              <p className="note you" role="status">
                <b>Nothing has run.</b> <code>stepwise new</code> only filled this in. Read{" "}
                {prefill.plan ? "the plan" : "it"}, change it if you like, then press {label}.
                {prefill.mode && (
                  <>
                    {" "}
                    It starts in{" "}
                    <b>{auto ? "Automatic" : "Approve each step"}</b>
                    {auto && ": new code is accepted without asking; commands still ask"}.{" "}
                    <button type="button" className="link" onClick={() => setAuto(!auto)}>
                      {auto ? "Approve each step instead" : "Automatic instead"}
                    </button>
                  </>
                )}
              </p>
            )}
            <Missing path={repo.path} setup={repo.setup} check={repo.check} />
            {repo.dirty && (
              <p className="note">
                You have changes that are not committed. Stepwise leaves them alone and starts from
                your last commit.
              </p>
            )}
            <label>
              {prefill?.plan ? "The plan" : "What do you want to change? Or paste a plan."}
              <textarea
                className={`ask ${prefill?.plan ? "mono plan-text" : ""}`}
                autoFocus
                rows={prefill?.plan ? 10 : 5}
                value={message}
                onChange={(event) => setMessage(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && (event.ctrlKey || event.metaKey))
                    event.currentTarget.form?.requestSubmit();
                }}
              />
            </label>
            {plan && <PlanOffer plan={plan} use={asPlan} onUse={setAsPlan} />}
            <div className="row">
              <button
                className="primary large"
                disabled={busy || props.blocked || !message.trim()}
              >
                {busy ? "Starting…" : label}
              </button>
              {prefill && (
                <button
                  type="button"
                  className="quiet large"
                  onClick={() => {
                    props.onFinished(prefill.id);
                    setMessage("");
                  }}
                >
                  Discard it
                </button>
              )}
              <span className="space" />
              <span className="small dim">Claude Code reads the repo next. It cannot write.</span>
            </div>
            <Problem text={error} />
          </form>
        </Stop>
      )}
    </ol>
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
    <div className="note bad with">
      <Station kind="fail" />
      <div className="grow">
        {missing.map((name) => (
          <div key={name}>
            <b>{name}</b> was not found on this computer.
            <div className="row">
              <input
                className="mono"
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
                Choose…
              </button>
              <button type="button" disabled={busy} onClick={() => void look()}>
                Check again
              </button>
            </div>
          </div>
        ))}
        <Problem text={error} />
      </div>
    </div>
  );
}

/** Says that a field holds what the command line gave. */
const FromCli = () => <span className="small dim"> From the command line</span>;

export function CommandFields(props: {
  path: string;
  setup: string;
  check: string;
  given?: { setup: boolean; check: boolean };
  onSetup: (text: string) => void;
  onCheck: (text: string) => void;
}) {
  return (
    <>
      <label>
        <span>
          <b>Set up</b>, once per task
          {props.given?.setup && <FromCli />}
        </span>
        <input
          className="mono"
          value={props.setup}
          placeholder="Nothing"
          onChange={(event) => props.onSetup(event.target.value)}
          spellCheck={false}
        />
      </label>
      <div className="fieldset">
        <label>
          <span>
            <b>Build and test</b>, after each step
            {props.given?.check && <FromCli />}
          </span>
          <input
            className="mono"
            value={props.check}
            placeholder="Nothing"
            aria-describedby="check-hint"
            onChange={(event) => props.onCheck(event.target.value)}
            spellCheck={false}
          />
        </label>
        <span className="hint" id="check-hint">
          Leave it empty and steps are saved but not checked.
        </span>
      </div>
      <Missing path={props.path} setup={props.setup} check={props.check} />
    </>
  );
}
