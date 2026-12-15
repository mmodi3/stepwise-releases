# Stepwise

[![CI](https://github.com/mmodi3/stepwise-releases/actions/workflows/ci.yml/badge.svg)](https://github.com/mmodi3/stepwise-releases/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/mmodi3/stepwise-releases)](../../releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A desktop app for working with a coding agent one reviewable step at a time. Point it at a git
repo, chat about a change, watch the plan grow as a graph, approve each step, and always keep a
version that passes your checks. It runs the Claude Code you already have.

<!-- Screenshot: add docs/screenshot.png (the plan graph beside a step under review) and link it here. -->

- The agent can only read. Its code arrives as a proposal, and Stepwise writes it once you accept.
- Everything is written to a safe copy: a git worktree outside your folder, on its own branch
  `stepwise/<id>`. Your folder changes only when you press **Apply to my folder**, and never over
  your own changes.
- A pasted plan becomes boxes at once, and the agent asks only about gaps.
- One pull request per change: a branch in your repo, and a push only when you press it.
- While it waits for you, no agent runs.

## What Stepwise is for

Stepwise is not a spec writer or a high-level planner: that stays with your main coding agent
(Claude Code, Kiro) and you. Requirements, specs, design, choosing an approach and breaking a
project into changes happen there. Stepwise is for low-level implementation planning: once one
change in one repo is decided and concrete, it lays out the exact code steps, their order and what
each needs, the files each touches and how each is checked, and you approve them one by one.

Good fits: "add retry with backoff to uploads", "move X behind a setting", "rename this API and
update its callers". Poor fits: "design the new service", "write a spec for ...", "figure out what
we should build", research, work across several repos, or a one-line change an agent can just make.

Stepwise works on one repo at a time. A change across several packages (or accounts) is handed
over one package at a time by your main agent, in order, using `stepwise status` to see when the
upstream one is applied.

## Install

On a Mac (Apple silicon), in Terminal:

    curl -fsSL https://raw.githubusercontent.com/mmodi3/stepwise-releases/main/install.sh | sh

This installs or updates Stepwise in Applications and opens it. Needs Git and Claude Code
(signed in). Releases are also on the [releases page](../../releases/latest).

Stepwise is open source under the [MIT license](LICENSE).

## How it works

```mermaid
flowchart LR
    W["Window<br/>(React, in a native webview)"] <-->|"HTTP + WebSocket<br/>127.0.0.1, per-start token"| S["Local server<br/>(FastAPI)"]
    S --> E["Task engine"]
    E -->|agent lane| A["Claude Code<br/>read-only tools"]
    A -->|"proposals over MCP<br/>per-run token"| S
    E -->|build lane| C["Safe copy<br/>git worktree, branch stepwise/&lt;id&gt;"]
    C -->|setup and check commands| C
    C -->|"Apply to my folder"| F["Your folder"]
    C -->|"branch, push, or your review command"| R["Remote / review tool"]
```

- **Two lanes.** The agent lane reads code and proposes steps; the build lane writes accepted steps
  to the safe copy and runs your setup and check commands there. When both are idle, nothing runs.
- **Edits carry through.** Change an accepted step and Stepwise carries the edit through every later
  step that touches the same code (found with bundled language servers), then checks the result.

## Design decisions

- **The agent proposes; Stepwise writes.** The agent gets read-only tools plus a few tools to
  propose code, so every change to disk passes through a person's accept.
- **A safe copy, not your folder.** Work happens in a git worktree on its own branch. Applying to
  your folder is a separate step and never overwrites your own uncommitted changes.
- **Idle means idle.** No agent runs while Stepwise waits for you, so nothing burns tokens or
  changes state behind your back.
- **A locked-down local server.** It answers only on 127.0.0.1 under its own host name, only to its
  own page, with a secret made at each start; the agent gets a separate secret for each run.
- **No shell for your commands.** A custom review command is a list of words started as a program,
  so text in a title cannot change what runs.
- **No network unless asked.** Stepwise never phones home; updates are checked only when you press
  **Check for updates**.

## Hand a task to Stepwise from your agent

**In Claude Code: say "start a stepwise for this change" (or type `/stepwise`).** Claude Code writes
a short brief of the decided change (what, the decisions already made, scope, and how you'll know it
works), works out the repo's real set up and build and test commands, and sends both to Stepwise.
Stepwise's planner then works out the steps; you check the commands and press **Plan it**. If you
want your agent's exact steps used instead, say so and it sends them as a plan (**Use this plan**). Ask it "how is my stepwise going?" and it reads
`stepwise status`. Kiro works the same way (its steering file is always loaded). The Mac installer sets this up when it finds
`~/.claude` or `~/.kiro`. If you installed another way, run `stepwise install-skill` (or
`--claude` / `--kiro` for one of them; `--print claude` shows the text to copy by hand). It writes
`~/.claude/skills/stepwise/SKILL.md` and `~/.kiro/steering/stepwise.md`, never replaces a file that
is not Stepwise's unless you add `--force`, and is undone by deleting the file. Nothing here uses
the network.

To do the same by hand, or from another coding agent, tell it to open Stepwise with a task, and
Stepwise opens with the repo, the task and (if given) the repo's commands already filled in:

    stepwise new --repo "$PWD" --file brief.md \
      --setup "brazil-build" --check "brazil-build release && npm test"
    stepwise new --repo "$PWD" --no-setup --check "make test" "Add a retry to the upload"

| `stepwise new` | What it fills in |
|---|---|
| `--repo DIR` | The repo (required). |
| `TASK`, `--file PATH`, `-` | The task: as text, from a file, or (`-`) from standard input. |
| `--plan` | The task is a step-by-step plan: it becomes boxes at once. |
| `--setup CMD` / `--no-setup` | The repo's set up command, run once per task, or none. |
| `--check CMD` / `--no-check` | The build and test command, run after each step, or none. |
| `--mode approve\|automatic` | How the task's code is accepted once started (Approve each step is the usual). |
| `--json` | Print `{"id", "repo", "plan", "prefilled", "app"}` instead of a sentence. |

Commands are one line each (2,000 letters at most); join several with `&&`. Given commands replace
Stepwise's guesses and are marked "From the command line", and the person still presses
**Use these** for them. A mode shows in the start note, where the person can change it.

`stepwise` is a short command the installer puts in `~/.local/bin` (add that folder to your PATH if
it is not there); from source, use `uv run stepwise-app new ...`. If Stepwise is not open, it is
started; if it is, its window comes forward and shows the request, from whatever screen it was on.

**Nothing runs until you press the start button.** A request only fills in the form, and Stepwise
still asks you to confirm the repo's setup and check commands. If you are already typing a task,
Stepwise offers the new one in a banner (**Use it** or **Dismiss**) instead of replacing yours.
Requests wait in `inbox/` in the data folder for a day, at most 20 of them.

Two commands only read, and work whether or not Stepwise is open:

    stepwise status --repo "$PWD"   # the newest task there: what needs you and why, steps, decisions
    stepwise tasks                  # every task, changed last first

`status` takes `--task ID` instead, and both take `--json` for agents. They never accept, answer or
change anything.

To teach another agent, add this to `AGENTS.md`, `CLAUDE.md` or `.kiro/steering/stepwise.md` (the
fuller text is in [docs/agents.md](docs/agents.md)):

```markdown
When the user asks to do a decided, concrete change in Stepwise, write a short brief (what to
change, the decisions already made, scope, how to tell it works; no steps, Stepwise plans those)
and run `stepwise new --repo "$PWD" --file <brief.md> --setup "<set up>" --check "<build and test>"`, with the repo's real commands (from its README, package.json, Makefile
or build files; ask if unsure). Do not start the work yourself: Stepwise waits for the user to
press the button. `stepwise status --repo "$PWD" --json` says how it is going.
```

## Run

Needs Windows or a Mac, Git and Claude Code (signed in). To run from source, also uv and Node.js.

The app is not notarized, so a disk image downloaded in a browser is blocked on its first start
(System Settings, Privacy & Security, Open Anyway); the installer above avoids that.
Data is kept in `~/Library/Application Support/Stepwise`.

    uv run scripts/build.py --ui    # once, and after changes in ui/
    uv run stepwise-app             # or: stepwise-app open --browser

On Windows data is kept in `%LOCALAPPDATA%\Stepwise` (`STEPWISE_HOME` changes that).

## Work on it

    uv run pytest                   # the window tests use Edge, and no plan is ever used
    uv run ruff check; uv run pyright; uv run pyright -p pyright-windows.json
    uv run scripts/build.py         # the compiled app, tested; needs the Microsoft C++ compiler
    uv run scripts/installer.py     # the installer, from the compiled app
    uv run scripts/try_installer.py # installs, updates and removes it for real
    uv run scripts/third_party.py   # after changing packages

To release: raise the version in `pyproject.toml`, add `release-notes/<version>.md`, push to main,
then run the Release workflow (Actions, Run workflow, or `gh workflow run release.yml`). It builds
the Mac app, tests it and publishes the `.dmg` as a GitHub release. The Mac build workflow builds
and tries the app without publishing it.

| Part | Where in `src/stepwise_app` |
|---|---|
| Starting and ending Claude Code | `claude.py`, `run.py`, `process_tree.py` |
| What the agent may send | `agent_tools.py`, `mcp.py` |
| What happens next in a task | `engine.py` puts together the parts in `work/`: the build lane, the agent lane, carrying edits, the person's actions, the pull request, and the window's view. Also `models.py`, `store.py` |
| Pasted plans, and the pull request | `pasted.py`, `pull_request.py` |
| The safe copy, and applying it | `safe_copy.py`, `git.py` |
| Tasks handed over from the command line | `inbox.py`, `cli.py` (`new`) |
| Local server and window | `server.py` (security and sockets), `service.py`, routes in `api_app.py` and `api_tasks.py`, `window.py`, and `ui/` |

## Debugging

Everything below works without a new build, also in the compiled app.

**Settings** are in `settings.json` in the data folder (Windows `%LOCALAPPDATA%\Stepwise`, Mac
`~/Library/Application Support/Stepwise`, or `STEPWISE_HOME`). The window's Settings page edits it,
and so can you with a text editor while Stepwise runs: it reads the file again when it changes. A
missing or broken file means the defaults, and a warning in the log. A value that is not allowed is
ignored and logged; the rest of the file still counts.

| Setting | Default | |
|---|---|---|
| `claude_path` | `""` | Claude Code to use; empty looks for it. Same as the choice in the window |
| `model` | `""` | passed as `--model` to Claude Code; empty is its own default |
| `extra_args` | `[]` | added to Claude Code's command line, only from a short list that cannot loosen the read-only limits: `--max-turns`, `--max-budget-usd`, `--fallback-model`, `--betas`, `--debug`, `--verbose` |
| `theme` | `"system"` | `system`, `light` or `dark` |
| `log_level` | `"INFO"` | `DEBUG`, `INFO`, `WARNING` or `ERROR`; applies at once |
| `debug` | `false` | DEBUG log (every line the agent sends, every command line), tracebacks in API errors as `detail`, and the window's developer tools; the tools need a restart |
| `pull_remote`, `pull_base` | `"origin"`, `""` | remote and base the pull request starts with; empty base is the repo's own |
| `review_command` | `[]` | a command to run after the branch is made, instead of or as well as a push; see below. Empty: no button |
| `review_label` | `"Publish review"` | the button's label (up to 40 letters) |
| `review_timeout` | `300` | seconds before the command is stopped, with everything it started; 10 to 3600 |
| `update_repo` | `"mmodi3/stepwise-releases"` | where **Check for updates** looks. Stepwise never looks by itself: GitHub is asked only when you press the button |

**Your own review command.** Where code review is not a pull request on a git server (a command-line
review tool of your own, say), `review_command` runs your tool once the branch is made. The window
then shows a button with `review_label` beside Push; the command runs only when you press it, in
your repo folder, with your own checkout left as it is (the branch is passed by name, and your tool
decides what to do with it). It is a list of words, started as a program and never through a shell,
so quotes and spaces in the title cannot change what runs. On Windows, write `["cmd", "/c", ...]`
yourself if you need a `.cmd` or `.bat` file. The program is looked for the way Stepwise looks for
git, with the PATH of a new terminal; a word with a slash or backslash is a path, from the repo if it
is not whole. Each word may hold these placeholders, filled in per word (`{{` and `}}` give a brace):

| | |
|---|---|
| `{repo}` | your repo folder |
| `{branch}`, `{base}`, `{commit}`, `{remote}` | the branch made, what it merges into, its commit, and the remote (empty when there is none) |
| `{title}` | the title, as one word |
| `{body_file}` | a temporary UTF-8 file with the title, a blank line, then the text; deleted when the command ends |

```json
{
  "review_command": ["my-review-tool", "submit", "--base", "{base}", "--description-file", "{body_file}"],
  "review_label": "Send for review",
  "review_timeout": 300
}
```

or, for any other tool: `"review_command": ["my-review-tool", "publish", "--branch", "{branch}"]`.
The exact flags depend on your tool; these are examples, not what any particular tool accepts. An
unknown placeholder is refused when saved. The window shows the exit code, the time, what the
command printed (the last 200 KB), and the first `https://` address in it as a link. A non-zero exit
is shown, not hidden. The command is stopped, with everything it started, after `review_timeout`
seconds. The log has the words as run (not the text of the change), the exit code and the time.
Only you can set it: it lives in the settings file, which the agent cannot change.

These environment variables win over the file: `STEPWISE_LOG_LEVEL`, `STEPWISE_DEBUG=1`,
`STEPWISE_CLAUDE` (a program, and what it needs first, separated like PATH) and `STEPWISE_HOME`.

**The log** is `logs/stepwise.log` in the data folder, 2 MB in each of 6 files, one record per line
(`time | LEVEL | logger | message`); the lines of a traceback start with a tab. It holds starts and
ends of the app and of every agent run (with exit code and time), refused requests, errors with
their tracebacks, settings changes (names only) and update checks. Tokens are never written to it.

**Diagnostics**: the window's Diagnostics button (or `POST /api/diagnostics`) writes
`diagnostics/stepwise-diagnostics-<date>.zip` in the data folder with the logs, the settings (words
that look like secrets hidden), `about.json` (versions, computer, programs found, which `STEPWISE_*`
variables are set) and `tasks.json` (each task and the state of its steps; its whole event log only
when you ask for it). Nothing is sent anywhere; look at the zip before you share it.

## License

MIT. See [LICENSE](LICENSE). Third-party notices are in [THIRD_PARTY.md](THIRD_PARTY.md).
