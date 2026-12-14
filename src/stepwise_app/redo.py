"""What an edit to something earlier does to the later boxes. Only bookkeeping: no files here."""

from stepwise_app.models import FileChange, Redo, Step, Task


def later(task: Task, root: Step) -> list[Step]:
    """What depends on this box, through the plan or by changing the same files after it."""
    touched = {path.casefold() for path in root.paths} if root.type == "code" else set[str]()
    start = next(index for index, step in enumerate(task.steps) if step is root)
    reached = {root.id} | {
        step.id
        for step in task.steps[start + 1 :]
        if step.type == "code" and touched & {path.casefold() for path in step.paths}
    }
    size = 0
    while size != len(reached):
        size = len(reached)
        reached |= {step.id for step in task.steps if reached & set(step.needs)}
    return [
        step
        for step in task.steps
        if step.id in reached and step is not root and step.type not in ("goal", "check", "pr")
    ]


def begin(task: Task, root: Step) -> Redo:
    """Open the edit, or let this edit join the one that is still open."""
    if task.redo is None or not task.redoing:
        for step in task.steps:
            step.cause, step.redo_files, step.why = "", [], ""
        task.redo = Redo(roots=[], since=task.head)
    redo = task.redo
    redo.state, redo.tries = "open", 0
    _remember(redo, root)
    if root.id not in redo.roots:
        redo.roots.append(root.id)
    if root.cause != "added":
        root.cause = "edited"
    root.found = []  # what needed no change before may need one now
    for step in later(task, root):
        reach(task, step)
    return redo


def reach(task: Task, step: Step) -> None:
    """Mark one box as something the open edit may change."""
    redo = task.redo
    if redo is None or step.type in ("goal", "check", "pr", "command"):
        return  # a command that has run cannot be run differently
    if step.type == "decision":
        if step.status == "done" and step.id not in redo.roots:
            _remember(redo, step)
            step.status = "redo"
    elif step.written:
        _remember(redo, step)
        step.status, step.phase, step.found = "redo", "code", []
    elif step.status in ("waiting", "accepted", "failed", "working"):
        # Nothing of it is written, so it is simply drafted again once the edit is accepted.
        _remember(redo, step)
        step.status, step.phase, step.files = "planned", "plan", []
        step.cause = "changed"


def _remember(redo: Redo, step: Step) -> None:
    if step.id not in redo.before:
        redo.before[step.id] = step.model_copy(deep=True)


def add(task: Task, step: Step) -> None:
    """A step the open edit needs and the plan did not have."""
    if task.redo is not None and task.redoing:
        task.redo.before[step.id] = None
        step.cause, step.status, step.phase = "added", "redo", "code"


def settle(step: Step) -> None:
    """The agent looked, and this box still fits."""
    step.status = "drafted" if step.redo_files else "done"
    if step.type == "code":
        step.phase = "build"
    if step.cause == "":
        step.cause = "same"


def drafted(step: Step, files: list[FileChange]) -> None:
    """The open edit changed this step's code to this."""
    step.redo_files = joined(step.redo_files, files)
    step.files = joined(step.files, files)
    step.paths = list(dict.fromkeys([*step.paths, *(file.path for file in files)]))
    step.revision += 1
    step.status, step.phase, step.written = "drafted", "code", True
    if step.cause in ("", "same"):
        step.cause = "changed"


def joined(first: list[FileChange], then: list[FileChange]) -> list[FileChange]:
    """Two changes after each other as one."""
    both = {file.path: file.model_copy() for file in first}
    for file in then:
        if file.path in both and not file.source:
            both[file.path].new = file.new
        else:
            both[file.path] = file.model_copy()
    return [file for file in both.values() if file.source or file.old != file.new]


def undo(task: Task) -> str:
    """Put every box back as it was before the edit. Gives the commit to go back to."""
    redo = task.redo
    assert redo is not None
    kept: list[Step] = []
    for step in task.steps:
        was = redo.before.get(step.id, step)
        if was is not None:
            kept.append(was)
    ids = {step.id for step in kept}
    for step in kept:
        step.needs = [need for need in step.needs if need in ids]
        step.cause, step.redo_files = "", []
        if step.status == "working":
            step.status = "accepted"
    task.steps = kept
    del task.commits[task.commits.index(redo.since) + 1 :]
    task.searching = [id for id in task.searching if id in ids]
    task.redo = None
    return redo.since


def caused(task: Task) -> list[Step]:
    """Everything the edit changed or added, besides what the person edited."""
    roots = task.redo.roots if task.redo else []
    return [s for s in task.steps if s.cause in ("changed", "added") and s.id not in roots]
