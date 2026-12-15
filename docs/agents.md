# Telling your coding agent about Stepwise

Claude Code and Kiro: run `stepwise install-skill` (the Mac installer does it when it finds
`~/.claude` or `~/.kiro`). Then say "start a stepwise for this change" (in Claude Code, also
`/stepwise`). The agent writes a short brief of the decided change (no steps: Stepwise's planner works
those out), works out the repo's set up and build and test commands, and sends them to Stepwise. Nothing runs until you
confirm the commands and press the button. To undo, delete `~/.claude/skills/stepwise/SKILL.md` or
`~/.kiro/steering/stepwise.md` (Kiro loads it always: `inclusion: always`).
`stepwise install-skill --print claude` (or `kiro`) prints the text; running `install-skill` again
updates a file Stepwise wrote.

## What Stepwise is for

Stepwise is not a spec writer or a high-level planner; that is the main agent's job. The main agent
owns the what and the why: requirements, specs, design, choosing an approach and breaking a project
into changes. Hand a change to Stepwise once it is decided and concrete, one reviewable change in
one repo, when the person wants to see and approve the implementation step by step: the exact code
steps, their order and what each needs, the files each touches and how each is checked.

- Good fits: "add retry with backoff to uploads", "move X behind a setting", "rename this API and
  update its callers".
- Poor fits: "design the new service", "write a spec for ...", "figure out what we should build",
  research, work across several repos, or a one-line change the agent can just make.

## `stepwise new`

```sh
stepwise new --repo "$PWD" --file "$brief" \
  --setup "brazil-build" --check "brazil-build release && npm test" --json
```

| Flag | What it fills in |
|---|---|
| `--repo DIR` | The repo (required). |
| `TASK`, `--file PATH`, `-` | The task: as text, from a file, or (`-`) from standard input. |
| `--plan` | The task is a step-by-step plan. |
| `--setup CMD` / `--no-setup` | The set up command, run once per task in the safe copy, or none. |
| `--check CMD` / `--no-check` | The build and test command, run after each step, or none. |
| `--mode approve\|automatic` | How code is accepted once the task starts. |
| `--json` | Print `{"id", "repo", "plan", "prefilled", "app"}`: `prefilled` holds the given `setup`, `check` and `mode`. |

Commands are one line each, at most 2,000 letters; join several with `&&`. They replace Stepwise's
guesses, are marked "From the command line", and still need the person's **Use these**. Exit codes:
0 sent, 1 could not be left or Stepwise could not start, 2 a bad task or command.

## `stepwise status` and `stepwise tasks`

Only read, from the data folder, whether or not Stepwise is open; they change nothing.

- `stepwise status [--task ID | --repo DIR] [--json]`: one task (by id, the newest for the repo, or
  the newest of all): its goal, mode, what needs the person now and why (`needs_you`: review,
  decision, question, command, pull request, failed check with the end of its output), counts of
  code steps (`passed`, `kept`, `waiting`, `planned`, `failed`, `out`), every step with its kind,
  status and needs, the decisions and their answers, and whether it was applied, a branch made and
  pushed. Exit code 1 when there is no such task.
- `stepwise tasks [--repo DIR] [--json]`: id, repo, title, code steps done and in all, how many
  wait for the person, and when each last changed, newest first.

## For any other agent

Paste this into `AGENTS.md` in your repo:

```markdown
## Stepwise

Stepwise does low-level implementation planning for one decided, concrete change in this repo. It
is not for specs, design or deciding what to build: do that here first. When the user asks to do a
decided change in Stepwise, hand it over; do not start the work yourself.

- Brief: a title line, a sentence or two on what changes and why, then optional `## Decisions`
  (only choices already made), `## Scope` (files or areas known to be involved, in backticks, and
  what is out of scope) and `## Done when` bullet lists. No numbered steps: Stepwise plans them.
  Only if the user asks for their exact steps, send a `## Steps` numbered list instead, with
  `--plan`.
- Commands: work out the repo's real set up and build and test commands from the repo (README,
  package.json scripts, Makefile, pyproject, build tool files) or from what the user said. Ask the
  user if unsure. Pass them with `--setup "<cmd>"` (or `--no-setup`) and `--check "<cmd>"`.
- Send it: `stepwise new --repo "$PWD" --file <brief.md> --setup "<cmd>" --check "<cmd>"`
  (put the file outside the repo, for example with `mktemp`). Add `--mode automatic` only if the
  user asked for it.
- Then say one line with what was filled in, such as: "Sent to Stepwise with build and test
  `make test`. Check them and the brief, then press Plan it."
- Asked how it is going: run `stepwise status --repo "$PWD" --json` and say in a sentence or two
  what needs the user and how many steps passed. Never accept, apply or answer anything yourself.
```

Notes:

- `stepwise` is installed by the Mac installer in `~/.local/bin`. From a source checkout, use
  `uv run stepwise-app new ...` instead.
- The request only fills in the form. Stepwise still asks the person to confirm the repo's set up
  and build and test commands, and starts nothing until they press the button.
