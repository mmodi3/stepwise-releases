export type StepType = "goal" | "decision" | "command" | "code" | "check" | "pr";
export type Phase = "plan" | "code" | "build";
export type Status =
  | "planned"
  | "waiting"
  | "accepted"
  | "working"
  | "failed"
  | "done"
  | "declined"
  | "later"
  | "redo"
  | "drafted";
export type Result = "passed" | "failed" | "not run";
export type Cause = "" | "edited" | "changed" | "same" | "added";
export type Label = "Found in code" | "Maybe" | "Agent says";

export type Found = {
  id: string;
  path: string;
  name: string;
  lines: [number, string][];
  label: Label;
  fix: boolean | null;
  why: string;
};

export type Step = {
  id: string;
  type: StepType;
  phase: Phase;
  status: Status;
  title: string;
  note: string;
  needs: string[];
  line: number;
  question: string;
  options: string[];
  answer: string;
  command: string;
  paths: string[];
  revision: number;
  edited: boolean;
  tries: number;
  mine: boolean;
  pasted: boolean;
  checked: string;
  boilerplate: boolean;
  written: boolean;
  cause: Cause;
  why: string;
  found: Found[];
  label: Label | "";
  open: boolean;
  result: Result | null;
  seconds: number;
  /** Lines added and removed by the step's code, once it is written. */
  counts: [number, number] | null;
};

export type Line = {
  id: number;
  who: "you" | "agent" | "app";
  text: string;
  at: number;
  step: string;
};

export type Redo = {
  state: "open" | "checking" | "failed" | "done";
  roots: string[];
  caused: string[];
  pending: number;
  complete: boolean;
};

export type ReviewRun = {
  commit: string;
  code: number;
  seconds: number;
  url: string | null;
  output: string;
  timed_out: boolean;
  at: number;
};

export type PullRequest = {
  title: string;
  body: string;
  branch: string;
  remote: string;
  base: string;
  commit: string;
  source: string;
  pushed: string;
  review: ReviewRun | null;
};

export type Task = {
  id: string;
  repo: string;
  title: string;
  branch: string;
  copy_path: string;
  setup: string;
  check: string;
  auto: boolean;
  started: boolean;
  finished: boolean;
  ready: boolean;
  baseline: Result | null;
  baseline_output: string;
  paused: string;
  outside: string[];
  can_undo_plan: boolean;
  redo: Redo | null;
  undo: { id: string; left: number } | null;
  pr: PullRequest | null;
  head: string;
  steps: Step[];
  lines: Line[];
  seq: number;
  applied: string;
  doing: string;
  agent: boolean;
  building: string;
  saved: "empty" | "unchecked" | "ready" | "updating" | "failing";
  queued: number;
  can_pull: boolean;
  can_apply: boolean;
  can_apply_anyway: boolean;
};

export type FileChange = {
  path: string;
  old: string | null;
  new: string | null;
  source: string;
  size: number;
};

export type Edits = Record<string, { seen: string | null; new: string }>;

export type Details = {
  id: string;
  revision: number;
  status: Status;
  files: FileChange[];
  output: string;
  now: FileChange[];
  redo_files: FileChange[];
  caused: {
    id: string;
    title: string;
    cause: Cause;
    label: string;
    was_accepted: boolean;
    files: FileChange[];
  }[];
  draft: { revision: number; edits: Edits } | null;
};

export type Repo = { path: string; setup: string; check: string; opened: number };

export type Agents = {
  agents: { kind: string; name: string; version: string; path: string }[];
  used: string;
  problem: string;
  can_pick: boolean;
};

export type Home = {
  tasks: {
    id: string;
    title: string;
    repo: string;
    created: number;
    steps: number;
    done: number;
    /** Steps only the person can move on. */
    waiting: number;
    /** The status of each code step, in plan order. */
    line: Status[];
    /** Everything kept is in the person's folder. */
    applied: boolean;
  }[];
  repos: Repo[];
  can_pick: boolean;
};

export type Opened = {
  path: string;
  dirty: boolean;
  confirmed: boolean;
  setup: string;
  check: string;
  missing: string[];
};

/** A task left by the command line: it only fills in the form. Commands and mode are null when
 * the request does not say them; a command of "" means none. */
export type Inbox = {
  id: string;
  path: string;
  message: string;
  plan: boolean;
  setup: string | null;
  check: string | null;
  mode: "approve" | "automatic" | null;
  /** The newest request waiting: another one may have come behind this one. */
  newest: string;
};

export type ThemeSetting = "system" | "light" | "dark";
export type LogLevel = "DEBUG" | "INFO" | "WARNING" | "ERROR";

export type SettingValues = {
  claude_path: string;
  model: string;
  extra_args: string[];
  theme: ThemeSetting;
  log_level: LogLevel;
  debug: boolean;
  pull_remote: string;
  pull_base: string;
  review_command: string[];
  review_label: string;
  review_timeout: number;
  update_repo: string;
};

export type Settings = {
  values: SettingValues;
  defaults: SettingValues;
  file: string;
  restart: (keyof SettingValues)[];
};

export type LogLine = { time: string; level: string; logger: string; message: string };
export type Logs = { file: string; lines: LogLine[] };

export type About = {
  version: string;
  platform: string;
  python: string;
  claude: { path: string; version: string };
  data: string;
  debug: boolean;
};

export type Update = {
  current: string;
  latest: string | null;
  newer: boolean;
  page: string | null;
  download: string | null;
  checked: string | number | null;
  error: string | null;
};
