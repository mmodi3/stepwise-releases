import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { get, post, useAction } from "./api";
import { Problem } from "./Dialog";
import { Logs } from "./Logs";
import { leaveSettings } from "./nav";
import { applyTheme } from "./theme";
import { Download, whenChecked } from "./Update";
import { LEVELS, THEMES } from "./words";
import type { About, SettingValues, Settings as Data, ThemeSetting, Update } from "./types";
import { Icon, type IconName } from "./Icon";

type Key = keyof SettingValues;
type Status = { state: "saving" | "saved" | "error"; text: string };

/** The saved settings, and saving one at a time with what the server said about each. */
function useSettings() {
  const [data, setData] = useState<Data | null>(null);
  const [status, setStatus] = useState<Partial<Record<Key, Status>>>({});
  const [problem, setProblem] = useState("");
  useEffect(() => {
    get<Data>("settings").then(setData, (error: Error) => setProblem(error.message));
  }, []);
  const mark = (key: Key, next: Status | undefined) =>
    setStatus((was) => ({ ...was, [key]: next }));
  const save = async <K extends Key>(key: K, value: SettingValues[K]): Promise<boolean> => {
    mark(key, { state: "saving", text: "Saving…" });
    try {
      setData(await post<Data>("settings", { values: { [key]: value } }));
      mark(key, { state: "saved", text: "Saved." });
      return true;
    } catch (error) {
      mark(key, { state: "error", text: error instanceof Error ? error.message : String(error) });
      return false;
    }
  };
  return { data, problem, status, save };
}
type Saver = ReturnType<typeof useSettings>;

function StatusLine({ status, restart }: { status?: Status; restart: boolean }) {
  if (!status?.text && !restart) return null;
  return (
    <>
      {restart && <span className="dim">Applies after you restart Stepwise.</span>}
      <span
        className={`status ${status?.state === "error" ? "bad" : status?.state === "saved" ? "ok" : "dim"}`}
        role={status?.state === "error" ? "alert" : "status"}
      >
        {status?.text ?? ""}
      </span>
    </>
  );
}

function Reset(props: { show: boolean; label: string; text?: string; onReset: () => void }) {
  return props.show ? (
    <button type="button" className="link" aria-label={`${props.text ?? "Reset to default"} for ${props.label.toLowerCase()}`} onClick={props.onReset}>
      {props.text ?? "Reset to default"}
    </button>
  ) : null;
}

type FieldProps = {
  s: Saver;
  name: Key;
  label: string;
  note?: ReactNode;
  placeholder?: string;
  extra?: ReactNode;
  resetText?: string;
  lines?: boolean;
  number?: boolean;
  /** A long single line, such as a path: it keeps the whole width. */
  long?: boolean;
};

/** Text that is saved a moment after the typing stops, and when the field is left. */
function TextField({ s, name, label, note, placeholder, extra, resetText, lines, number, long }: FieldProps) {
  const { data } = s;
  const id = useId();
  const asText = (value: unknown) => (Array.isArray(value) ? value.join("\n") : String(value ?? ""));
  const server = data ? asText(data.values[name]) : "";
  const [draft, setDraft] = useState(server);
  const dirty = useRef(false);
  const timer = useRef<number | undefined>(undefined);
  const latest = useRef({ draft, save: s.save });
  latest.current = { draft, save: s.save };

  useEffect(() => {
    if (!dirty.current) setDraft(server);
  }, [server]);

  const write = (text: string) => {
    window.clearTimeout(timer.current);
    if (!dirty.current) return;
    dirty.current = false;
    const value = lines
      ? text
          .split("\n")
          .map((line) => line.trim())
          .filter(Boolean)
      : number && /^\d+$/.test(text.trim())
        ? Number(text.trim())
        : text.trim(); // anything else goes as typed, and the server says what is wrong
    void (latest.current.save as (key: Key, value: unknown) => Promise<boolean>)(name, value);
  };
  // Leaving the page must not lose what was just typed.
  useEffect(
    () => () => {
      if (dirty.current) write(latest.current.draft);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );
  if (!data) return null;
  const change = (text: string) => {
    dirty.current = true;
    setDraft(text);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => write(text), 800);
  };
  const standard = asText(data.defaults[name]);
  const input = { id, value: draft, spellCheck: false, placeholder, onBlur: () => write(draft) };
  return (
    <div className={`field ${lines || long ? "" : "short"}`}>
      <label htmlFor={id}>{label}</label>
      {lines ? (
        <textarea
          rows={name === "review_command" ? 5 : 3}
          {...input}
          onChange={(event) => change(event.target.value)}
          style={{ fontFamily: "Consolas, 'Cascadia Mono', monospace" }}
        />
      ) : (
        <input {...input} onChange={(event) => change(event.target.value)} />
      )}
      {note && <span className="dim">{note}</span>}
      <div className="row tight">
        {extra}
        <Reset
          show={server !== standard || draft !== standard}
          label={label}
          text={resetText}
          onReset={() => {
            dirty.current = false;
            window.clearTimeout(timer.current);
            setDraft(standard);
            void s.save(name, data.defaults[name]);
          }}
        />
        <StatusLine status={s.status[name]} restart={data.restart.includes(name)} />
      </div>
    </div>
  );
}

function Choice(props: { s: Saver; name: "theme" | "log_level"; label: string; options: [string, string][]; after?: (value: string) => void }) {
  const { s, name } = props;
  const id = useId();
  if (!s.data) return null;
  const value = s.data.values[name];
  const standard = s.data.defaults[name];
  const set = async (next: string) => {
    if (name === "theme") applyTheme(next as ThemeSetting);
    const saved = await (s.save as (key: Key, value: unknown) => Promise<boolean>)(name, next);
    if (!saved && name === "theme") applyTheme(s.data?.values.theme ?? "system");
  };
  return (
    <div className="field short">
      {name === "theme" ? (
        <>
          <span className="lab" id={id}>
            {props.label}
          </span>
          <span className="seg" role="group" aria-labelledby={id}>
            {props.options.map(([key, words]) => (
              <button key={key} aria-pressed={value === key} onClick={() => void set(key)}>
                {words}
              </button>
            ))}
          </span>
        </>
      ) : (
        <>
          <label htmlFor={id}>{props.label}</label>
          <select id={id} value={value} onChange={(event) => void set(event.target.value)}>
            {props.options.map(([key, words]) => (
              <option key={key} value={key}>
                {words}
              </option>
            ))}
          </select>
        </>
      )}
      <div className="row tight">
        <Reset show={value !== standard} label={props.label} onReset={() => void set(standard)} />
        <StatusLine status={s.status[name]} restart={s.data.restart.includes(name)} />
      </div>
    </div>
  );
}

function Toggle(props: { s: Saver; name: "debug"; label: string; note?: string }) {
  const { s, name } = props;
  if (!s.data) return null;
  const value = s.data.values[name];
  const standard = s.data.defaults[name];
  return (
    <div className="field">
      <label className="pick">
        <input
          type="checkbox"
          checked={value}
          onChange={(event) => void s.save(name, event.target.checked)}
        />
        {props.label}
      </label>
      {props.note && <span className="dim">{props.note}</span>}
      <div className="row tight">
        <Reset show={value !== standard} label={props.label} onReset={() => void s.save(name, standard)} />
        <StatusLine status={s.status[name]} restart={s.data.restart.includes(name)} />
      </div>
    </div>
  );
}

const SECTIONS: [string, string, IconName][] = [
  ["agent", "Agent", "agent"],
  ["look", "Appearance", "brush"],
  ["pr", "Pull requests", "branch"],
  ["debug", "Debugging", "bug"],
  ["log", "Log", "files"],
  ["about", "Updates and about", "info"],
];

export function SettingsView() {
  const s = useSettings();
  const [here, setHere] = useState("agent");
  // The section in view is the one marked in the sidebar.
  useEffect(() => {
    const seen = new IntersectionObserver(
      (entries) => {
        const top = entries.filter((entry) => entry.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
        if (top) setHere(top.target.id.slice(2));
      },
      { rootMargin: "-52px 0px -60% 0px" },
    );
    for (const [key] of SECTIONS) {
      const at = document.getElementById(`s-${key}`);
      if (at) seen.observe(at);
    }
    return () => seen.disconnect();
  }, [s.data !== null]);
  const { data } = s;
  const [canPick, setCanPick] = useState(false);
  const [about, setAbout] = useState<About | null>(null);
  const [update, setUpdate] = useState<Update | null>(null);
  const opening = useAction();
  const picking = useAction();
  const making = useAction();
  const checking = useAction();
  const [withTasks, setWithTasks] = useState(false);
  const [made, setMade] = useState("");

  useEffect(() => {
    get<{ can_pick: boolean }>("home").then((home) => setCanPick(home.can_pick), () => undefined);
    get<About>("about").then(setAbout, () => undefined);
  }, []);

  // Escape goes back, unless it was meant for something that is open.
  useEffect(() => {
    const listen = (event: KeyboardEvent) => {
      const at = event.target as HTMLElement;
      if (event.key !== "Escape" || event.defaultPrevented) return;
      if (at.closest("select, dialog")) return;
      leaveSettings();
    };
    addEventListener("keydown", listen);
    return () => removeEventListener("keydown", listen);
  }, []);

  const open = (which: "logs" | "data" | "diagnostics") =>
    opening.run(() => post("open", { which }));

  return (
    <div className="home settings">
      <header className="top pywebview-drag-region">
        <a
          href="#/"
          className="button quiet backlink"
          onClick={(event) => (event.preventDefault(), leaveSettings())}
        >
          <Icon name="back" />
          Back
        </a>
        <h1 className="toptitle">Settings</h1>
        <span className="space" />
        <span className="small dim">Saved as you change them</span>
      </header>
      <div className="setwrap">
      <nav className="setnav" aria-label="Sections">
        {SECTIONS.map(([key, label, icon]) => (
          <a
            key={key}
            href={`#s-${key}`}
            className={`navrow ${here === key ? "here" : ""}`}
            aria-current={here === key ? "true" : undefined}
            onClick={(event) => {
              event.preventDefault();
              setHere(key);
              document.getElementById(`s-${key}`)?.scrollIntoView({ block: "start" });
            }}
          >
            <Icon name={icon} />
            {label}
          </a>
        ))}
      </nav>
      <main>
        {!data ? (
          <p className={s.problem ? "error" : "dim"} role={s.problem ? "alert" : undefined}>
            {s.problem || "Opening settings…"}
          </p>
        ) : (
          <>
            <section className="sect" id="s-agent" aria-labelledby="h-agent">
              <h2 id="h-agent">Agent</h2>
              <div className="card">
              <TextField
                s={s}
                name="claude_path"
                label="Claude Code program"
                placeholder="Found automatically"
                long
                note={
                  <>
                    Run <code>which claude</code> in Terminal and paste the path. ⌘⇧. in the file
                    chooser shows hidden folders.
                  </>
                }
                resetText="Find it myself"
                extra={
                  canPick && (
                    <button
                      type="button"
                      disabled={picking.busy}
                      onClick={() =>
                        void picking.run(async () => {
                          const { path } = await post<{ path: string | null }>("pick/file");
                          if (path) await s.save("claude_path", path);
                        })
                      }
                    >
                      Choose…
                    </button>
                  )
                }
              />
              <Problem text={picking.error} />
              <TextField s={s} name="model" label="Model" placeholder="Claude Code's own choice" />
              <TextField
                s={s}
                name="extra_args"
                label="Extra command-line arguments, one per line"
                lines
                note="Arguments that let the agent write or run things are refused. The agent can only read."
              />
              </div>
            </section>

            <section className="sect" id="s-look" aria-labelledby="h-look">
              <h2 id="h-look">Appearance</h2>
              <div className="card">
              <Choice s={s} name="theme" label="Theme" options={THEMES} />
              </div>
            </section>

            <section className="sect" id="s-pr" aria-labelledby="h-pr">
              <h2 id="h-pr">Pull requests</h2>
              <div className="card">
              <TextField s={s} name="pull_remote" label="Default remote" placeholder="origin" />
              <TextField
                s={s}
                name="pull_base"
                label="Default base branch"
                placeholder="The repo's own default"
              />
              <TextField
                s={s}
                name="review_command"
                label="Review command, one argument per line"
                lines
                placeholder={"my-review-tool\nsubmit\n--base\n{base}\n--description-file\n{body_file}"}
                note={
                  <>
                    Run by a button after the branch is made, in your repo, without a shell. The first
                    line is the program. Placeholders:{" "}
                    {["repo", "branch", "base", "commit", "remote", "title", "body_file"].map((name) => (
                      <span key={name}>
                        <code>{`{${name}}`}</code>{" "}
                      </span>
                    ))}
                    (<code>{"{body_file}"}</code> is a file with the title and text). Empty means no
                    button.
                  </>
                }
              />
              <TextField s={s} name="review_label" label="Review button label" placeholder="Publish review" />
              <TextField
                s={s}
                name="review_timeout"
                label="Review command timeout, in seconds"
                number
                placeholder="300"
                note="From 10 to 3600. The command is stopped after this."
              />
              </div>
            </section>

            <section className="sect" id="s-debug" aria-labelledby="h-debug">
              <h2 id="h-debug">Debugging</h2>
              <div className="card">
              <Choice s={s} name="log_level" label="How much to log" options={LEVELS} />
              <Toggle
                s={s}
                name="debug"
                label="Debug mode"
                note="Errors show more detail, and more is logged."
              />
              <div className="field">
                <h3>Diagnostics file</h3>
                <span className="dim">
                  A file with your settings, versions and recent log, to send when something is
                  wrong. It leaves out your code.
                </span>
                <label className="pick">
                  <input
                    type="checkbox"
                    checked={withTasks}
                    onChange={(event) => setWithTasks(event.target.checked)}
                  />
                  Include the full task history
                </label>
                <div className="row">
                  <button
                    disabled={making.busy}
                    onClick={() =>
                      void making.run(async () => {
                        const done = await post<{ path: string }>("diagnostics", {
                          include_tasks: withTasks,
                        });
                        setMade(done.path);
                      })
                    }
                  >
                    {making.busy ? "Making it…" : "Make a diagnostics file"}
                  </button>
                </div>
                <Problem text={making.error} />
                {made && (
                  <div className="row" role="status">
                    <span>
                      Made <code>{made}</code>
                    </span>
                    <button disabled={opening.busy} onClick={() => void open("diagnostics")}>
                      Open folder
                    </button>
                  </div>
                )}
              </div>
              </div>
            </section>

            <section className="sect" id="s-log" aria-labelledby="h-log">
              <h2 id="h-log">Log</h2>
              <div className="card">
              <Logs start={data.values.log_level} />
              </div>
            </section>

            <section className="sect" id="s-about" aria-labelledby="h-about">
              <h2 id="h-about">Updates and about</h2>
              <div className="card">
              <div className="row">
                <button
                  disabled={checking.busy}
                  onClick={() =>
                    void checking.run(async () => setUpdate(await get<Update>("update")))
                  }
                >
                  {checking.busy ? "Checking…" : "Check for updates"}
                </button>
                {update && (
                  <span role="status">
                    {update.error
                      ? `Could not check: ${update.error}`
                      : update.newer
                        ? `Stepwise ${update.latest} is out.`
                        : `You have the newest version (${update.current}).`}
                    {!update.error && whenChecked(update.checked) && (
                      <span className="dim"> Checked {whenChecked(update.checked)}.</span>
                    )}
                  </span>
                )}
                {update?.newer && <Download update={update} />}
              </div>
              <Problem text={checking.error} />
              {about && (
                <dl className="about">
                  <dt>Stepwise</dt>
                  <dd>{about.version}</dd>
                  <dt>Computer</dt>
                  <dd>
                    {about.platform}, Python {about.python}
                  </dd>
                  <dt>Claude Code</dt>
                  <dd>
                    {about.claude.version || <span className="busy">Not found</span>}{" "}
                    <span className="dim">{about.claude.path}</span>
                  </dd>
                  <dt>Data folder</dt>
                  <dd>
                    <code>{about.data}</code>
                  </dd>
                </dl>
              )}
              <div className="row">
                <button className="quiet" disabled={opening.busy} onClick={() => void open("logs")}>
                  Open log folder
                </button>
                <button className="quiet" disabled={opening.busy} onClick={() => void open("data")}>
                  Open data folder
                </button>
              </div>
              <Problem text={opening.error} />
              <p className="dim">
                Settings file: <code>{data.file}</code>
                <br />
                You can edit it by hand while Stepwise runs. Changes are picked up.
              </p>
              <details className="advanced">
                <summary>Advanced</summary>
                <TextField
                  s={s}
                  name="update_repo"
                  label="Where updates are looked for (owner/name)"
                />
              </details>
              </div>
            </section>
          </>
        )}
      </main>
      </div>
    </div>
  );
}
