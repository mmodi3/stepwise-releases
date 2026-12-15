---
name: stepwise
description: Hand an already decided, concrete code change in one repo to Stepwise, the Mac app that implements it step by step while the person approves each step. Use when the user says "start a stepwise for this change", "hand this to stepwise", "plan this in stepwise", "do this in stepwise", "send this to stepwise", types /stepwise, or asks how their stepwise is going. Not for specs, design, research or deciding what to build, which stay with you. Writes a low-level implementation plan and sends it to Stepwise; does not make the change itself.
---
<!-- installed by Stepwise; stepwise-app install-skill updates it -->

# Hand a change to Stepwise

Stepwise is a Mac app that makes a change step by step, with the person looking at and approving
each step. When the user asks for a stepwise, your job is to **write the implementation plan and
hand it over**.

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
- So the plan you hand over is an implementation plan for a change that is already decided, and
  its decisions are the ones the conversation already made. If the change is not decided yet, say
  so to the person and keep working on it with them here first.

## Changes across packages

Stepwise works on one repo at a time. When a decided change spans several packages or repos (a
library and its callers, a service and its client, stacks in different accounts), you own the
order and the hand-offs; Stepwise does each package's implementation.

- Work out the order with the person first: which package must change before which.
- Hand over **one package at a time**, in that order, each with its own plan and commands.
- Before handing over the next one, run `stepwise status --repo "<upstream root>" --json` and wait
  until the upstream task shows `applied` (or `pushed`, if the next package builds against the
  pushed code). Tell the person what you are waiting for; do not poll in a tight loop.
- Never send a downstream plan that needs upstream code that is not applied or pushed yet. Name the
  upstream change in the downstream plan's Decisions, e.g. "Uses PaymentsService's new retry API
  (applied in PaymentsService)".
- Deploys, cross-account permissions and wiring between accounts stay with you and the person,
  outside Stepwise. Stepwise never deploys anything.

## 1. Find the repo

Run `git rev-parse --show-toplevel`. If that fails (not a git repo), use the current folder (`$PWD`). Call it
ROOT.

If ROOT may already have a Stepwise task, run `stepwise status --repo "ROOT" --json` (see "How is it
going" below). If it has an unfinished task (`needs_you` is not empty, or code steps are still
planned and nothing was applied), say so in one line and ask the person whether to send a new plan
anyway.

## 2. Write the plan

Use what the conversation has already decided, and nothing more. If it is not clear what the change
is, ask the person one question first and wait for the answer.

Write the plan in this shape (Stepwise turns each numbered step into a box on its graph):

```markdown
# Short title of the change

## Decisions
- One line for each choice the conversation already made.

## Steps
1. Small first step, in a sentence. Change `src/example/thing.py`: say what changes. Check: how
   to see that it works, such as a command or what to look at.
2. Next step. Change `src/example/other.py` and `src/example/routes.py`. Needs step 1.
   Check: how to see that it works.
3. Add tests in `tests/test_thing.py` for what steps 1 and 2 do. Check: run the test command of
   the repo and see them pass.
```

Rules for the plan:

- A title line starting with `#`, then an optional `## Decisions` section (a bullet list), then a
  `## Steps` section with a numbered list. Number the steps `1.` `2.` `3.`
- Each step is small and can be reviewed alone: one idea, a few files at most.
- Name the files a step touches in backticks, with their path from ROOT, and say how to check it.
- Say `Needs step N.` when a step depends on an earlier one other than the one before it.
- If tests are relevant, make the last step the one that adds or updates them.
- Do not add sections called Context, Background, Risks, Testing or Notes. Put anything the
  steps need into the steps or into Decisions.
- Do not invent work the conversation did not ask for.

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

Save the plan to a temporary file outside the repo, then send it:

```sh
plan="$(mktemp "${TMPDIR:-/tmp}/stepwise-plan.XXXXXX")"
# write the plan to "$plan", then:
stepwise new --repo "ROOT" --plan --file "$plan" --setup "<set up>" --check "<build and test>" --json
```

For example, for an npm package built with Brazil:

```sh
stepwise new --repo "ROOT" --plan --file "$plan" --setup "brazil-build" \
  --check "brazil-build release && npm test" --json
```

If `stepwise` is not found, use the app itself, with the same flags, trying these in turn:

1. `/Applications/Stepwise.app/Contents/MacOS/stepwise-app new --repo "ROOT" --plan --file "$plan" ...`
2. `~/Applications/Stepwise.app/Contents/MacOS/stepwise-app new --repo "ROOT" --plan --file "$plan" ...`

If neither exists, tell the person that Stepwise is not installed and to install it with the
one-line installer in the Stepwise README. Do not run the installer or download anything yourself.

For a change of one line that needs no plan, send it as a task instead:
`stepwise new --repo "ROOT" "<the task>"` (no `--plan`, no file), with the same command flags.

## 5. Report

When the command succeeds, say one line with what was filled in, and stop. For example:

> Sent to Stepwise with set up `brazil-build` and build and test `brazil-build release && npm test`.
> Check them and the plan, then press Use this plan.

If the command fails, say what it printed. Do nothing else.

## How is it going

When the person asks how their stepwise is going, run `stepwise status --repo "ROOT" --json` (or
`stepwise tasks --json` to list them all) and tell them in a sentence or two: what needs them now
and why (`needs_you`), how many code steps passed, and whether it was applied. These commands only
read. Never try to accept, apply, answer or press anything yourself: point the person to Stepwise.
