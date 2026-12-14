"""Everything that must outlive the app: an event log, and the state it led to."""

import json
import sqlite3
from pathlib import Path
from typing import Any

from stepwise_app.models import Repo, Task

_SCHEMA = """
create table if not exists repos (path text primary key, body text not null);
create table if not exists tasks (id text primary key, body text not null);
create table if not exists settings (name text primary key, value text not null);
create table if not exists events (
    number integer primary key, task text not null, seq integer not null,
    at real not null default (unixepoch('subsec')), kind text not null, body text not null,
    unique (task, seq)
);
"""


class Store:
    def __init__(self, file: Path) -> None:
        file.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(file)
        self._db.execute("pragma journal_mode = wal")
        self._db.execute("pragma synchronous = full")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        self._db.close()

    def save(self, task: Task, kind: str, **body: Any) -> None:
        """The event and the state it led to are kept together or not at all."""
        task.seq += 1
        with self._db:
            self._db.execute(
                "insert into events (task, seq, kind, body) values (?, ?, ?, ?)",
                (task.id, task.seq, kind, json.dumps(body)),
            )
            self._db.execute(
                "insert or replace into tasks values (?, ?)", (task.id, task.model_dump_json())
            )

    def tasks(self) -> list[Task]:
        rows = self._db.execute("select body from tasks")
        found = [Task.model_validate_json(body) for (body,) in rows]
        return sorted(found, key=lambda task: task.created, reverse=True)

    def events(self, task: str) -> list[tuple[str, dict[str, Any]]]:
        rows = self._db.execute("select kind, body from events where task = ? order by seq", [task])
        return [(kind, json.loads(body)) for kind, body in rows]

    def delete(self, task: str) -> None:
        with self._db:
            self._db.execute("delete from tasks where id = ?", [task])
            self._db.execute("delete from events where task = ?", [task])
            self._db.execute("delete from settings where name glob ?", [f"draft {task} *"])

    def setting(self, name: str) -> str:
        found = self._db.execute("select value from settings where name = ?", [name]).fetchone()
        return found[0] if found else ""

    def set(self, name: str, value: str) -> None:
        with self._db:
            self._db.execute("insert or replace into settings values (?, ?)", (name, value))

    def save_repo(self, repo: Repo) -> None:
        with self._db:
            self._db.execute(
                "insert or replace into repos values (?, ?)", (repo.path, repo.model_dump_json())
            )

    def repos(self) -> list[Repo]:
        rows = self._db.execute("select body from repos")
        found = [Repo.model_validate_json(body) for (body,) in rows]
        return sorted(found, key=lambda repo: repo.opened, reverse=True)
