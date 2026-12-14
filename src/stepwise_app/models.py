"""What a task is made of. The store keeps it, the engine changes it, the window shows it."""

from typing import Literal

from pydantic import BaseModel

type StepType = Literal["goal", "decision", "command", "code", "check", "pr"]
type Phase = Literal["plan", "code", "build"]
type Status = Literal[
    "planned",  # not drafted yet, or sent back to be drafted again
    "waiting",  # only the person can move it on
    "accepted",  # approved, not written or run yet
    "working",  # being written, run or checked right now
    "failed",  # its check or command failed
    "done",
    "declined",
    "later",  # taken out of this change for now, by the person
    "redo",  # an edit reached it, and the agent has not looked at it yet
    "drafted",  # changed by an edit, written, and not run until the person accepts the edit
]
type Cause = Literal["", "edited", "changed", "same", "added"]
"""What the latest edit did to a step."""
type Label = Literal["Found in code", "Maybe", "Agent says"]
type Result = Literal["passed", "failed", "not run"]


class FileChange(BaseModel):
    """One whole file before and after. None means the file does not exist."""

    path: str
    old: str | None
    new: str | None

    # A file that is not text is kept by git instead: which commit has it, and which contents.
    source: str = ""
    old_blob: str = ""
    new_blob: str = ""
    size: int = 0


class Found(BaseModel):
    """A file the plan does not cover, which a step's change may reach."""

    id: str
    path: str
    name: str
    """What changed, such as a function's name."""
    lines: list[tuple[int, str]]
    label: Label
    fix: bool | None = None
    """None until the agent has looked."""
    why: str = ""


class Outcome(BaseModel):
    """How a command or a check ended."""

    result: Result
    output: str = ""
    seconds: float = 0


class Step(BaseModel):
    id: str
    type: StepType
    phase: Phase = "plan"
    status: Status = "planned"
    title: str
    note: str = ""
    needs: list[str] = []
    line: int = 0
    """The chat line this box belongs to."""

    # Decisions
    question: str = ""
    options: list[str] = []
    answer: str = ""

    # Commands
    command: str = ""

    # Code
    paths: list[str] = []
    files: list[FileChange] = []
    revision: int = 0
    edited: bool = False
    """The person changed the code before accepting it."""
    tries: int = 0
    """How often the agent has been asked to fix a failed check."""

    mine: bool = False
    """The person added this step."""
    pasted: bool = False
    """It comes from a plan the person pasted."""
    checked: str = ""
    """What the agent says it checked before proposing."""
    boilerplate: bool = False
    """Only tests, renames or formatting, says the agent."""
    written: bool = False
    """Its code is in the safe copy."""
    cause: Cause = ""
    why: str = ""
    """Why the agent says an edit changes nothing here."""
    redo_files: list[FileChange] = []
    """What the latest edit changed in this step."""
    found: list[Found] = []
    label: Label | Literal[""] = ""
    """Why a step was added after Start."""

    # Code, commands and checks
    outcome: Outcome | None = None


class Line(BaseModel):
    """One line of the chat."""

    id: int
    who: Literal["you", "agent", "app"]
    text: str
    at: float
    step: str = ""
    """The box this is about, when the person talked about one."""


class Wake(BaseModel):
    """Something the agent has to hear about the next time it runs."""

    text: str
    now: bool
    """Worth starting the agent for."""
    edit: bool = False
    """About the open edit, so of no use once that is undone."""


class Repo(BaseModel):
    """What the person confirmed once for a repo."""

    path: str
    setup: str = ""
    check: str = ""
    opened: float = 0


def _is_over(step: Step) -> bool:
    failed_command = step.type == "command" and step.status == "failed"
    return failed_command or step.status in ("done", "declined")


class Redo(BaseModel):
    """An edit to something earlier, and everything it caused."""

    state: Literal["open", "checking", "failed", "done"] = "open"
    roots: list[str]
    since: str
    """The commit before the edit."""
    before: dict[str, Step | None] = {}
    """Each step it reached as it was. None for one it added."""
    tries: int = 0
    by_agent: bool = False
    """The agent wrote some of it, so the person has to look."""


class ReviewRun(BaseModel):
    """The last time the person's own review command was run for a branch."""

    commit: str
    """The commit of the branch it was run for."""
    code: int
    seconds: float
    url: str | None = None
    output: str = ""
    """The end of what it printed."""
    timed_out: bool = False
    at: float = 0.0


class PullRequest(BaseModel):
    """The branch for other people to look at."""

    title: str
    body: str
    branch: str
    remote: str
    """Empty when the repo has none, so that it is only a branch here."""
    base: str
    """The branch it should be merged into."""
    commit: str = ""
    source: str = ""
    """The commit of the safe copy it was made from."""
    pushed: str = ""
    """The commit the remote has."""
    review: ReviewRun | None = None


class Task(BaseModel):
    id: str
    repo: str
    title: str
    created: float
    base: str
    """The commit the person's folder was on."""
    branch: str
    copy_path: str
    setup: str = ""
    check: str = ""

    auto: bool = False
    started: bool = False
    finished: bool = False
    """The agent has nothing more to plan."""
    ready: bool = False
    """The safe copy exists and its setup command has run."""
    baseline: Outcome | None = None
    commits: list[str]
    """Where the safe copy has been, oldest first. The first is `base`."""
    good: str = ""
    """The last commit whose check passed."""
    applied: str = ""
    """The commit already copied into the person's folder."""

    chat: str = ""
    """The agent's chat id, once a run has begun it."""
    running: bool = False
    """The agent was at work when this was saved."""
    inbox: list[Wake] = []
    paused: str = ""
    """Why nothing runs until the person says so, or empty."""
    nudged: bool = False

    pr: PullRequest | None = None
    remotes: list[str] = []
    redo: Redo | None = None
    outside: list[str] = []
    """Files somebody else changed in the safe copy."""
    dropped: list[str] = []
    """Steps the person took out of the plan, which the agent may not bring back."""
    plan_before: list[Step] | None = None
    """The plan before the person's last edit of it."""
    searching: list[str] = []
    """Steps whose reach still has to be looked up."""
    steps: list[Step] = []
    lines: list[Line] = []
    seq: int = 0
    """Counts every saved change."""

    @property
    def head(self) -> str:
        return self.commits[-1]

    def is_newer(self, commit: str, than: str) -> bool:
        return self.commits.index(commit) > self.commits.index(than)

    def step(self, id: str) -> Step | None:
        return next((step for step in self.steps if step.id == id), None)

    def is_open(self, step: Step) -> bool:
        """Everything this step needs is finished."""
        needed = [self.step(id) for id in step.needs]
        return all(need is None or _is_over(need) for need in needed)

    def to_draft(self) -> list[Step]:
        """Code steps the agent can write now."""
        if not self.started or self.redoing:
            return []
        return [
            s for s in self.steps if s.type == "code" and s.status == "planned" and self.is_open(s)
        ]

    @property
    def redoing(self) -> bool:
        return self.redo is not None and self.redo.state != "done"

    def pending(self) -> list[Step]:
        """What an edit reached and the agent has not settled, in plan order."""
        return [step for step in self.steps if step.status == "redo"]

    def unchecked(self) -> list[tuple[Step, Found]]:
        return [(step, f) for step in self.code() for f in step.found if f.fix is None]

    def waiting(self) -> list[Step]:
        return [step for step in self.steps if step.status == "waiting"]

    def code(self) -> list[Step]:
        return [step for step in self.steps if step.type == "code"]
