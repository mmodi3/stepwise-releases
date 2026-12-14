---
name: stepwise
description: Hand a change to Stepwise, the Mac app that does it step by step while the person approves each step. Use when the user says "start a stepwise for this change", "hand this to stepwise", "plan this in stepwise", "do this in stepwise", "send this to stepwise", or types /stepwise. Writes a step-by-step plan from the conversation and sends it to Stepwise; does not make the change itself.
---
<!-- installed by Stepwise; stepwise-app install-skill updates it -->

# Hand a change to Stepwise

Stepwise is a Mac app that makes a change step by step, with the person looking at and approving
each step. When the user asks for a stepwise, your job is to **write the plan and hand it over**.

**Do not make the change yourself.** Do not edit files, run the tests or start any of the steps.
Do not press anything in Stepwise: it starts nothing until the person presses the button.

## 1. Find the repo

Run `git rev-parse --show-toplevel`. If that fails (not a git repo), use the current folder (`$PWD`).
Call it ROOT.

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

## 3. Hand it over

Save the plan to a temporary file outside the repo, then send it:

```sh
plan="$(mktemp "${TMPDIR:-/tmp}/stepwise-plan.XXXXXX")"
# write the plan to "$plan", then:
stepwise new --repo "ROOT" --plan --file "$plan"
```

If `stepwise` is not found, use the app itself, trying these in turn:

1. `/Applications/Stepwise.app/Contents/MacOS/stepwise-app new --repo "ROOT" --plan --file "$plan"`
2. `~/Applications/Stepwise.app/Contents/MacOS/stepwise-app new --repo "ROOT" --plan --file "$plan"`

If neither exists, tell the person that Stepwise is not installed and to install it with the
one-line installer in the Stepwise README. Do not run the installer or download anything yourself.

For a change of one line that needs no plan, send it as a task instead:
`stepwise new --repo "ROOT" "<the task>"` (no `--plan`, no file).

## 4. Report

When the command succeeds, say one line and stop:

> Sent to Stepwise. Check the plan and press Use this plan.

(For a task without a plan: "Sent to Stepwise. Check it and press Start.") If the command fails,
say what it printed. Do nothing else.
