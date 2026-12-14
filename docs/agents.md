# Telling your coding agent about Stepwise

Paste this into `AGENTS.md`, `CLAUDE.md` or `.kiro/steering/stepwise.md` in your repo:

```markdown
## Stepwise

When the user asks to do work in Stepwise, hand the task over; do not start the work yourself.

- A plan in a file, to be done step by step: `stepwise new --repo "$PWD" --plan --file <plan.md>`
- A task in a sentence or two: `stepwise new --repo "$PWD" "<task>"`

Stepwise opens with the repo and the task filled in and waits for the user to press Start.
Nothing runs until they do. Then tell the user it is waiting for them in Stepwise.
```

Notes:

- `stepwise` is installed by the Mac installer in `~/.local/bin`. From a source checkout, use
  `uv run stepwise-app new ...` instead.
- `-` as the task reads it from standard input.
- The request only fills in the form. Stepwise still asks the person to confirm the repo's setup
  and check commands, and starts nothing until they press the button.
