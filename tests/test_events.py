"""Lines become the right events, and nothing makes the reader fail."""

import pytest

from stepwise_app.events import Event, Message, Other, Result, Started, parse_line


@pytest.mark.parametrize(
    ("line", "event"),
    [
        ('{"type":"system","subtype":"init","session_id":"abc"}', Started("abc")),
        (
            '{"type":"assistant","message":{"content":['
            '{"type":"text","text":"a"},{"type":"tool_use","name":"Read"},'
            '{"type":"thinking"},{"type":"text","text":"b"}]}}',
            Message("a\nb", ("Read",)),
        ),
        ('{"type":"result","is_error":false,"result":"done"}', Result(True, "done")),
        ('{"type":"result","is_error":true,"result":"no"}', Result(False, "no")),
        (
            '{"type":"result","is_error":true,"subtype":"error_max_turns"}',
            Result(False, "error_max_turns"),
        ),
    ],
)
def test_known_lines(line: str, event: Event) -> None:
    assert parse_line(line) == event


@pytest.mark.parametrize(
    "line",
    [
        "",
        "plain words",
        '{"type":"result"',
        "null",
        "[" * 100_000,
        "9" * 5_000,
        '{"type":"new kind"}',
        '{"type":"system","subtype":"init","session_id":7}',
        '{"type":"result","is_error":"yes","result":"x"}',
        '{"type":"assistant","message":{"content":"words"}}',
        '{"type":"assistant","message":{"content":[{"type":"thinking"}]}}',
    ],
)
def test_surprises_are_kept_whole(line: str) -> None:
    assert parse_line(line) == Other(line)
