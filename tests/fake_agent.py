"""A pretend Claude Code: the prompt says which scene to act out. It never uses a plan."""

import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from typing import Any


def say(**data: object) -> None:
    sys.stdout.buffer.write(json.dumps(data).encode() + b"\n")
    sys.stdout.buffer.flush()


def message(text: str) -> None:
    say(type="assistant", message={"content": [{"type": "text", "text": text}]})


class Tools:
    """Uses Stepwise's tools as Claude Code does: over HTTP, with the secret it was given."""

    def __init__(self) -> None:
        config = json.loads(sys.argv[sys.argv.index("--mcp-config") + 1])
        server = config["mcpServers"]["stepwise"]
        self.url = server["url"]
        secret = server["headers"]["Authorization"]
        self.secret = re.sub(r"\$\{(\w+)\}", lambda name: os.environ[name[1]], secret)

    def use(self, name: str, **arguments: Any) -> str:
        say(
            type="assistant",
            message={"content": [{"type": "tool_use", "name": f"mcp__stepwise__{name}"}]},
        )
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        request = urllib.request.Request(
            self.url,
            json.dumps(body).encode(),
            {"Authorization": self.secret, "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=30) as answer:
            result = json.load(answer)["result"]
        text = result["content"][0]["text"]
        if result["isError"]:
            message(f"refused: {text}")
        return text


CODE: dict[str, list[dict[str, Any]]] = {
    "greet": [
        {"path": "app.py", "edits": [{"old": "return 'hi'", "new": "return 'hello'"}]},
        {"path": "test_app.py", "edits": [{"old": "== 'hi'", "new": "== 'hello'"}]},
    ],
    "shout": [
        {"path": "shout.py", "content": "def shout(text):\n    return text.upper() + '!'\n"},
    ],
    "bad": [{"path": "app.py", "edits": [{"old": "return 'hi'", "new": "return 'oops'"}]}],
    "method": [
        {
            "path": "fields.py",
            "edits": [
                {
                    "old": "        return value\n",
                    "new": "        return value\n\n"
                    "    def shout_loudly(self, times: int) -> str:\n"
                    '        """Says it very loudly."""\n        return "!" * times\n',
                }
            ],
        }
    ],
    "user": [
        {
            "path": "user.py",
            "content": "from fields import Email, Field\n\nfield = Email()\n"
            "print(field.load('x'))\n",
        }
    ],
    "limit": [{"path": "limit.py", "content": "LIMIT = 500\n"}],
    "rule": [
        {
            "path": "check.py",
            "content": "from limit import LIMIT\n\n\n"
            "def can(amount):\n    return amount <= LIMIT\n",
        }
    ],
    "api": [
        {
            "path": "api.py",
            "content": "from check import can\n\n\ndef refund(amount):\n"
            "    if not can(amount):\n        return 'No'\n    return 'Yes'\n",
        },
        {
            "path": "test_api.py",
            "content": "from api import refund\n\n\ndef test_refund():\n"
            "    assert refund(501) == 'No'\n    assert refund(5) == 'Yes'\n",
        },
    ],
    "note": [{"path": "note.py", "content": "from api import refund\n\nNOTE = refund(1)\n"}],
    "evil": [{"path": "../evil.py", "content": "x"}],
    # The branching plan of the design screenshots: a decision, a fork and a join.
    "backoff": [
        {
            "path": "uploader/backoff.py",
            "content": '"""How long to wait before trying again."""\n\nimport random\n\n\n'
            "def delays(tries: int, base: float = 0.5, most: float = 30.0):\n"
            "    for n in range(tries):\n"
            "        yield min(most, base * 2**n) * random.uniform(0.5, 1)\n",
        }
    ],
    "wrap": [
        {
            "path": "uploader/client.py",
            "content": "from uploader.backoff import delays\n\n\n"
            "def upload(send, data, tries=3):\n    for wait in delays(tries):\n"
            "        try:\n            return send(data)\n        except OSError:\n"
            "            continue\n    return send(data)\n",
        }
    ],
    "setting": [
        {
            "path": "uploader/settings.py",
            "content": "from dataclasses import dataclass\n\n\n@dataclass(frozen=True)\n"
            "class UploadSettings:\n    timeout_s: float = 30.0\n    max_retries: int = 3\n",
        },
        {"path": "docs/settings.md", "content": "UPLOAD_MAX_RETRIES   tries again, default 3\n"},
    ],
    "logretry": [
        {
            "path": "uploader/retry_log.py",
            "content": "import logging\n\nlog = logging.getLogger(__name__)\n\n\n"
            "def retrying(n, wait):\n    log.info('try %s in %.1fs', n, wait)\n",
        }
    ],
    "tests": [
        {
            "path": "test_retry.py",
            "content": "def test_gives_up_after_max():\n    assert 3 + 1 == 4\n",
        }
    ],
}

RETRY: list[tuple[str, str, list[str], list[str]]] = [
    ("backoff", "Add backoff helper", ["uploader/backoff.py"], ["d1"]),
    ("wrap", "Wrap the upload call", ["uploader/client.py"], ["backoff"]),
    ("setting", "Add a setting for max retries", ["uploader/settings.py"], ["d1"]),
    ("logretry", "Log each retry", ["uploader/client.py"], ["wrap"]),
    ("tests", "Tests for retry", ["tests/test_retry.py"], ["wrap", "setting"]),
]


def settle(tools: "Tools", said: str) -> None:
    """Looks at the code Stepwise found: what is in payout.py has to change too."""
    for step, places in re.findall(
        r"The change in (\w+) may reach(.*?)(?=The change in|\Z)", said, re.S
    ):
        found = re.findall(r"^- (\S+) \(", places, re.M)
        fix = [p for p in found if p == "payout.py" and os.environ.get("FAKE_SCENE") != "same"]
        if fix:
            tools.use(
                "plan",
                steps=[
                    {
                        "id": "payout",
                        "title": "Fix the payout job",
                        "sketch": "use the new answer",
                        "paths": fix,
                        "needs": [step],
                    }
                ],
            )
        tools.use(
            "checked",
            step=step,
            places=[{"id": p, "fix": p in fix, "why": "I read it."} for p in found],
        )


def redo(tools: "Tools", prompt: str) -> None:
    """Carries an edit of `check` through: it now gives back (ok, reason)."""
    settle(tools, prompt)
    pending = re.search(r"or `no_change`: (.*)", prompt)
    steps = re.findall(r"(\w+) \(", pending[1]) if pending else []
    fixes: dict[str, list[dict[str, Any]]] = {
        "rule": [
            {
                "path": "check.py",
                "edits": [
                    {"old": "return amount <= LIMIT", "new": "return amount <= LIMIT, 'Too big'"}
                ],
            }
        ],
        "api": [
            {
                "path": "api.py",
                "edits": [
                    {
                        "old": "    if not can(amount):\n        return 'No'",
                        "new": "    ok, why = can(amount)\n    if not ok:\n        return why",
                    }
                ],
            },
            {"path": "test_api.py", "edits": [{"old": "'No'", "new": "'Too big'"}]},
        ],
    }
    if "to: moin" in prompt or "to: broken" in prompt:
        word = "moin" if "to: moin" in prompt else "broken"
        fixes["greet"] = [
            {"path": "app.py", "edits": [{"old": "'hello'", "new": f"'{word}'"}]},
            {"path": "test_app.py", "edits": [{"old": "'hello'", "new": "'moin'"}]},
        ]
    if "lazy" in prompt:
        return
    if "slow edit" in prompt:
        time.sleep(60)
    for step in steps:
        if step == "payout":
            payout(tools)
        elif step == "word":
            tools.use("no_change", step=step, why="Still right.")
        elif (
            step in fixes
            and "nothing else" not in prompt
            and os.environ.get("FAKE_SCENE") != "same"
        ):
            said = tools.use("propose_code", step=step, note="Fits the edit.", files=fixes[step])
            settle(tools, said)
        else:
            tools.use("no_change", step=step, why="It does not use this.")


def payout(tools: "Tools") -> None:
    tools.use(
        "propose_code",
        step="payout",
        note="Uses the new answer.",
        files=[{"path": "payout.py", "edits": [{"old": "if can(5):", "new": "if can(5)[0]:"}]}],
    )


def pasted(tools: "Tools", prompt: str) -> None:
    """Loosens the order, and tries what it may not do to the person's own plan."""
    boxes = re.findall(r"^- ([\w-]+): (.*) \(files: (.*?); needs: (.*?)\)$", prompt, re.M)
    for id in [id for id, title, _, _ in boxes if "Write about" in title]:
        step = {"id": id, "title": "Renamed", "sketch": "other", "paths": ["docs/shout.md"]}
        tools.use("plan", steps=[step])
        tools.use("plan", remove=[id])
        tools.use("decision", id="d-say-hello-not-hey", title="No", choice="hey")
    said = tools.use("decision", id="seen", title="Read the plan", choice="Yes")
    if ready := re.search(r"You can propose code now for: ([\w, -]+)", said + prompt):
        for step in ready[1].split(", "):
            if step.startswith("change-the-greeting"):
                tools.use("propose_code", step=step, note="Hello.", files=CODE["greet"])


def flow(prompt: str) -> None:
    """Plays an agent that plans two steps and proposes each once it may."""
    tools = Tools()
    if "or `no_change`: " in prompt or "may reach code" in prompt:
        redo(tools, prompt)
        if "payout.py (" in prompt:
            payout(tools)
        return
    # A later run, after Start, is only told which steps it may write now.
    if "pasted a full plan" in prompt or "propose code now for: change-the-greeting" in prompt:
        pasted(tools, prompt)
        return
    if "answer by chat" in prompt:
        tools.use("decision", id="tone", title="Which greeting", choice="Howdy")
        return
    if "a plan with notes" in prompt:
        for id, title in [
            ("p", "Partition keys are year, month, day"),
            ("s", "Store the dataset config in the stack"),
            ("g", "Glue role name is set explicitly"),
            ("f", "Failure alerts: no new alarm"),
            ("o", "Deploy order: this stack first"),
        ]:
            tools.use("decision", id=f"note-{id}", title=title, choice="As proposed")
        titles = [
            "Add the dataset config",
            "Create the load job",
            "Extend the stack",
            "Extend the role",
            "Wire the stack into the app",
            "Add tests",
        ]
        tools.use(
            "plan",
            steps=[
                {
                    "id": f"n{n}",
                    "title": title,
                    "sketch": "...",
                    "paths": [f"n{n}.py"],
                    "needs": [f"n{n - 1}"] if n else [],
                }
                for n, title in enumerate(titles)
            ],
        )
        return
    if many := re.search(r"big plan of (\d+)", prompt):
        count = int(many[1])
        for number in range(count // 4):
            tools.use("decision", id=f"d{number}", title=f"Choice number {number}", choice="This")
        steps = [
            {
                "id": f"s{n}",
                "title": f"Step number {n} of the big plan",
                "sketch": "...",
                "paths": [f"file{n}.py"],
                "needs": ([f"s{(n - 1) // 2}"] if n else [])
                + ([f"d{n}"] if n < count // 4 else []),
            }
            for n in range(count)
        ]
        for at in range(0, count, 40):
            tools.use("plan", steps=steps[at : at + 40])
        return
    if "add a method" in prompt:
        message("First the method, then its use.")
        tools.use(
            "plan",
            steps=[
                {
                    "id": "method",
                    "title": "Add the method",
                    "sketch": "shout",
                    "paths": ["fields.py"],
                },
                {
                    "id": "user",
                    "title": "Use the method",
                    "sketch": "call it",
                    "paths": ["user.py"],
                    "needs": ["method"],
                },
            ],
        )
        return
    if "refund limit" in prompt:
        chain: list[tuple[str, list[str]]] = [
            ("limit", []),
            ("rule", ["limit"]),
            ("api", ["rule"]),
            ("note", ["api"]),
        ]
        tools.use(
            "plan",
            steps=[
                {
                    "id": id,
                    "title": f"The {id}",
                    "sketch": id,
                    "paths": [file["path"] for file in CODE[id]],
                    "needs": needs,
                }
                for id, needs in chain
            ],
        )
        return
    if "retry with backoff" in prompt:
        message(
            "Two branches: the retry itself, and a setting for how many tries. "
            "They meet at the tests."
        )
        tools.use(
            "decision",
            id="d1",
            title="Retry on 5xx and timeouts only",
            why="A 4xx will not get better by trying again.",
            choice="5xx and timeouts",
        )
        tools.use(
            "plan",
            steps=[
                {"id": id, "title": title, "sketch": title, "paths": paths, "needs": needs}
                for id, title, paths, needs in RETRY
            ],
        )
        return
    if "<img" in prompt:
        message("<img src=x onerror=\"document.title='broken in'\"> **not bold**")
    elif "ask me" in prompt:
        message("One question first.")
        tools.use(
            "decision",
            id="tone",
            title="Which greeting",
            ask="Hello or hey?",
            options=["Hello", "Hey"],
        )
        if "linger" in prompt:
            time.sleep(60)
    elif "break it" in prompt:
        tools.use("plan", steps=[{"id": "bad", "title": "Break it", "sketch": "oops"}])
    elif "attack" in prompt:
        tools.use("plan", steps=[{"id": "evil", "title": "Attack", "sketch": "write outside"}])
    elif "run a command" in prompt:
        tools.use("plan", steps=[{"id": "shout", "title": "Shout", "sketch": "..."}])
    elif "greeting" in prompt:
        message("I will change the greeting, then add a shout.")
        tools.use("decision", id="word", title="Say hello", why="It is friendlier.", choice="hello")
        tools.use(
            "plan",
            steps=[
                {
                    "id": "greet",
                    "title": "Change the greeting",
                    "sketch": "greet() returns hello",
                    "paths": ["app.py"],
                    "needs": ["word"],
                },
                {
                    "id": "shout",
                    "title": "Add a shout",
                    "sketch": "shout(text) is loud",
                    "paths": ["shout.py"],
                    "needs": ["greet"],
                },
            ],
        )
    if failed := re.search(r"Propose a fix for step (\w+)\. This is try (\d)", prompt):
        word = "'hi'" if failed[2] == "2" and "no fix" not in prompt else f"'worse {failed[2]}'"
        edits = [{"old": "'oops'" if failed[2] == "1" else "'worse 1'", "new": word}]
        edits.append({"old": "def greet():", "new": f"def greet():  # try {failed[2]}"})
        if failed[2] == "2":
            edits[1]["old"] += "  # try 1"
        tools.use(
            "propose_code", step=failed[1], note="A fix", files=[{"path": "app.py", "edits": edits}]
        )
    elif "pressed Start" in prompt and "PATH_TO_COMMAND" in os.environ:
        tools.use(
            "propose_command",
            id="make",
            title="Make a file",
            command=os.environ["PATH_TO_COMMAND"],
            why="It makes a file.",
        )
    elif ready := re.search(r"You can propose code now for: ([\w, ]+)", prompt):
        if ready[1].startswith("s0"):
            CODE["s0"] = [{"path": "file0.py", "content": "x = 1\n"}]
            ready = re.match(r"(s0)", "s0") or ready
        for step in ready[1].split(", "):
            said = tools.use(
                "propose_code", step=step, note=f"The code of {step}.", files=CODE[step]
            )
            settle(tools, said)


def main() -> int:
    if sys.argv[1:] == ["auth", "status"]:
        print(json.dumps({"loggedIn": "FAKE_SIGNED_OUT" not in os.environ}))
        return 0
    prompt = sys.stdin.buffer.read().decode()
    if "forget" in os.environ.get("FAKE_SCENE", "") and "--resume" in sys.argv:
        sys.stderr.write("No conversation found with session ID\n")
        return 1
    say(type="system", subtype="init", session_id=sys.argv[-1])  # the chat id is always last
    if os.environ.get("FAKE_SCENE") == "limit":
        say(type="result", is_error=True, result="You've hit your limit")
        return 1
    if "--mcp-config" in sys.argv:
        flow(prompt)
    elif prompt == "slow":
        message("first")
        time.sleep(60)
    elif prompt in ("family", "family then end"):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        message(f"child {child.pid}")
        if prompt == "family":
            time.sleep(60)
    elif prompt == "fail":
        sys.stderr.write("it broke\n")
        say(type="result", is_error=True, result="no luck")
        return 3
    elif prompt == "long":
        message("y" * 5_000_000)
    elif prompt == "noise":
        sys.stderr.write("x" * 3_000_000 + "\n")
    elif prompt == "broken":
        sys.stdout.buffer.write(b'{"type": "result"\n\xff\xfe\nno ending')
        sys.stdout.buffer.flush()
        return 0
    else:
        message(json.dumps({"prompt": prompt, "args": sys.argv[1:]}))
    say(type="result", is_error=False, result="done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
