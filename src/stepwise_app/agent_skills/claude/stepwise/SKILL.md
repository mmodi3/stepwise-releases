---
name: stepwise
description: Hand an already decided, concrete code change in one repo to Stepwise, the Mac app that implements it step by step while the person approves each step. Use when the user says "start a stepwise for this change", "hand this to stepwise", "plan this in stepwise", "do this in stepwise", "send this to stepwise", types /stepwise, or asks how their stepwise is going. Not for specs, design, research or deciding what to build, which stay with you. Sends Stepwise a short brief of the decided change, and Stepwise plans the steps; does not make the change itself.
---
<!-- installed by Stepwise; stepwise-app install-skill updates it -->

# Hand a change to Stepwise

Stepwise is a Mac app that makes a change step by step, with the person looking at and approving
each step. When the user asks for a stepwise, your job is to **write a short brief of the decided
change and hand it over**. Stepwise's own planner reads the repo and works out the steps.

**Do not make the change yourself.** Do not edit files, run the tests or start any of the steps.
Do not press anything in Stepwise: it starts nothing until the person presses the button.

## What Stepwise is for

Stepwise is not a spec writer or a high-level planner: that is your job. Stepwise is for low-level
implementation planning of one change that is already decided.

- **You own the what and the why**: requirements, specs, design, choosing an approach, and breaking
  a project into changes. Stepwise does none of that.
- **Hand a change to Stepwise once it is decided and concrete**: one reviewable change in one repo,
  where the person wants to see and approve the implementation step by step (the exact code steps,
  their order and what each needs, the files each touches, and how each is checked).
- Good fits: "add retry with backoff to uploads", "move X behind a setting", "rename this API and
  update its callers".
- Poor fits: "design the new service", "write a spec for ...", "figure out what we should build",
  research, work across several repos, or a one-line change you can just make.
- So you hand over **what** to change and the decisions already made, not the steps. Breaking it
  into steps, ordering them and choosing the files is Stepwise's job: its planner reads the code
  closely, and the person reshapes the plan there before anything starts. If the change is not
  decided yet, say so to the person and keep working on it with them here first.

## Changes across packages

Stepwise works on one repo at a time. When a decided change spans several packages or repos (a
library and its callers, a service and its client, stacks in different accounts), you own the
order and the hand-offs; Stepwise does each package's implementation.

- Work out the order with the person first: which package must change before which.
- Hand over **one package at a time**, in that order, each with its own brief and commands.
- Before handing over the next one, run `stepwise status --repo "<upstream root>" --json` and wait
  until the upstream task shows `applied` (or `pushed`, if the next package builds against the
  pushed code). Tell the person what you are waiting for; do not poll in a tight loop.
- Never send a downstream brief that needs upstream code that is not applied or pushed yet. Name
  the upstream change in the downstream brief's Decisions, e.g. "Uses PaymentsService's new retry API
  (applied in PaymentsService)".
- Deploys, cross-account permissions and wiring between accounts stay with you and the person,
  outside Stepwise. Stepwise never deploys anything.

## 1. Find the repo

Run `git rev-parse --show-toplevel`. If that fails (not a git repo), use the current folder (`$PWD`). Call it
ROOT.

If ROOT may already have a Stepwise task, run `stepwise status --repo "ROOT" --json` (see "How is it
going" below). If it has an unfinished task (`needs_you` is not empty, or code steps are still
planned and nothing was applied), say so in one line and ask the person whether to send a new
brief anyway.

## 2. Write the brief

Use what the conversation has already decided, and nothing more. If it is not clear what the change
is, ask the person one question first and wait for the answer.

Write the brief in this shape. Keep it short: a few lines per section, no numbered steps.

```markdown
# Short title of the change

One or two sentences: what changes and why, as the conversation decided it.

## Decisions
- One line for each choice the conversation already made: an approach, a name, a library.

## Scope
- Files, modules or areas you already know are involved, in backticks with their path from ROOT.
- What is out of scope, such as deploys or other packages.

## Done when
- How the person will know it works, such as a test that passes or a behaviour to see.
```

Rules for the brief:

- Decisions are only the choices the conversation made. Do not add choices of your own, and do not
  list obvious ones: Stepwise shows each decision to the person.
- Do not write steps, their order, or what each step changes. That is what Stepwise is for.
- Leave out a section you have nothing for. Do not add Context, Background, Risks or Notes.
- Do not invent work the conversation did not ask for.

**Exact steps, only when the person asks.** If the person says to use their exact steps ("use this
plan", "these steps exactly"), or gave you a step-by-step plan to hand over, send that as a plan
instead, in this shape, and add `--plan` when you send it (section 4):

```markdown
# Short title of the change

## Decisions
- One line for each choice the conversation already made.

## Steps
1. Small first step, in a sentence. Change `src/example/thing.py`: say what changes. Check: how
   to see that it works.
2. Next step. Change `src/example/other.py` and `src/example/routes.py`. Needs step 1.
   Check: how to see that it works.
3. Add tests in `tests/test_thing.py` for what steps 1 and 2 do. Check: run the test command.
```

Number the steps `1.` `2.` `3.`, name each step's files in backticks, and say `Needs step N.` when
a step depends on one other than the step before it.

## 3. Work out the repo's commands

Stepwise runs two commands in its safe copy of the repo: **set up** (once per task, such as
installing dependencies) and **build and test** (after each step). Its own guess from the files is
often wrong, so work them out from the repo itself, by reading, not by running anything:

- how the person said they build and test it in this conversation, which wins over everything;
- the README or CONTRIBUTING, and scripts such as `package.json` "scripts", a `Makefile`,
  `pyproject.toml`, `tox.ini`, `Cargo.toml`, `go.mod`, `build.gradle` or `pom.xml`;
- a build tool's own file, such as a Brazil `Config` file (for example, one npm package built with
  Brazil sets up with `brazil-build` and builds and tests with `brazil-build release && npm test`).

Each command is one line (join several with `&&`). Pass them with `--setup "<command>"` and
`--check "<command>"`; use `--no-setup` when the repo needs no set up. If you are not sure of a
command, ask the person one question rather than guessing, or leave that flag out so that
Stepwise guesses and the person corrects it. The person still confirms both commands in Stepwise
before anything runs.

If the person said how the steps should be accepted, add `--mode approve` (they approve each step,
the usual) or `--mode automatic` (new code is accepted without asking; commands still ask).
Otherwise leave `--mode` out.

## 4. Hand it over

Save the brief to a temporary file outside the repo, then send it:

```sh
brief="$(mktemp "${TMPDIR:-/tmp}/stepwise-brief.XXXXXX")"
# write the brief to "$brief", then:
stepwise new --repo "ROOT" --file "$brief" --setup "<set up>" --check "<build and test>" --json
```

For example, for an npm package built with Brazil:

```sh
stepwise new --repo "ROOT" --file "$brief" --setup "brazil-build" \
  --check "brazil-build release && npm test" --json
```

For exact steps the person asked for, add `--plan`: `stepwise new --repo "ROOT" --plan --file ...`.

If `stepwise` is not found, use the app itself, with the same flags, trying these in turn:

1. `/Applications/Stepwise.app/Contents/MacOS/stepwise-app new --repo "ROOT" --file "$brief" ...`
2. `~/Applications/Stepwise.app/Contents/MacOS/stepwise-app new --repo "ROOT" --file "$brief" ...`

If neither exists, tell the person that Stepwise is not installed and to install it with the
one-line installer in the Stepwise README. Do not run the installer or download anything yourself.

## 5. Report

When the command succeeds, say one line with what was filled in, and stop. For example:

> Sent to Stepwise with set up `brazil-build` and build and test `brazil-build release && npm test`.
> Check them and the brief, then press Plan it.

(With `--plan`, the button is Use this plan.) If the command fails, say what it printed. Do
nothing else.

## How is it going

When the person asks how their stepwise is going, run `stepwise status --repo "ROOT" --json` (or
`stepwise tasks --json` to list them all) and tell them in a sentence or two: what needs them now
and why (`needs_you`), how many code steps passed, and whether it was applied. These commands only
read. Never try to accept, apply, answer or press anything yourself: point the person to Stepwise.
