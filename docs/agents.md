# Telling your coding agent about Stepwise

Claude Code and Kiro: run `stepwise install-skill` (the Mac installer does it when it finds
`~/.claude` or `~/.kiro`). Then say "start a stepwise for this change" (in Claude Code, also
`/stepwise`). The agent writes a step-by-step plan from the conversation and sends it to Stepwise.
Nothing runs until you press the button. To undo, delete `~/.claude/skills/stepwise/SKILL.md` or
`~/.kiro/steering/stepwise.md`. `stepwise install-skill --print claude` (or `kiro`) prints the text.

For any other agent, paste this into `AGENTS.md` in your repo:

```markdown
## Stepwise

When the user asks to do work in Stepwise, hand the task over; do not start the work yourself.

- Plan: a title line, an optional `## Decisions` bullet list, then a `## Steps` numbered list. Each
  step is small, names the files it touches in backticks and says how to check it. Say
  `Needs step N.` for a step that depends on an earlier one that is not the one before it.
- A plan in a file, to be done step by step: `stepwise new --repo "$PWD" --plan --file <plan.md>`
  (put the file outside the repo, for example with `mktemp`)
- A task in a sentence or two: `stepwise new --repo "$PWD" "<task>"`

Stepwise opens with the repo and the task filled in and waits for the user to press Start.
Nothing runs until they do. Then say one line: "Sent to Stepwise. Check the plan and press Use this
plan."
```

Notes:

- `stepwise` is installed by the Mac installer in `~/.local/bin`. From a source checkout, use
  `uv run stepwise-app new ...` instead.
- `-` as the task reads it from standard input.
- The request only fills in the form. Stepwise still asks the person to confirm the repo's setup
  and check commands, and starts nothing until they press the button.
