"""Looking for a newer release: the version check, the cache, and that no problem is a 500."""

import urllib.error
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest

from stepwise_app import __version__
from stepwise_app.server import Service
from stepwise_app.update import Updates, is_newer, numbers
from test_server import auth, play

RELEASE: dict[str, Any] = {
    "tag_name": "v0.4.0",
    "html_url": "https://github.com/mmodi3/stepwise-releases/releases/tag/v0.4.0",
    "assets": [
        {"name": "Stepwise-0.4.0.zip", "browser_download_url": "https://x/Stepwise-0.4.0.zip"},
        {"name": "Stepwise-0.4.0.dmg", "browser_download_url": "https://x/Stepwise-0.4.0.dmg"},
        {"name": "Stepwise-0.4.0.msi", "browser_download_url": "https://x/Stepwise-0.4.0.msi"},
        {"name": "Stepwise-0.4.0.exe", "browser_download_url": "https://x/Stepwise-0.4.0.exe"},
    ],
}


class Net:
    """A pretend GitHub that counts how often it is asked."""

    def __init__(self, answer: Any = RELEASE) -> None:
        self.answer = answer
        self.asked: list[str] = []

    def __call__(self, url: str) -> dict[str, Any]:
        self.asked.append(url)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


def test_versions_are_compared_as_numbers() -> None:
    assert numbers("v1.2.3") == (1, 2, 3)
    assert numbers("0.10.0-rc1") == (0, 10, 0)
    assert numbers("nightly") is None
    assert is_newer("0.10.0", "0.9.0")  # not as text
    assert is_newer("1.0", "0.9.9")
    assert not is_newer("1.0.0", "1.0")
    assert not is_newer("0.3.0", "0.3.0")
    assert not is_newer("0.2.9", "0.3.0")
    assert not is_newer("junk", "0.3.0")


def test_a_newer_release_is_found() -> None:
    net = Net()
    answer = Updates(net, Clock()).check("0.3.0", "mmodi3/stepwise-releases", platform="darwin")
    assert net.asked == ["https://api.github.com/repos/mmodi3/stepwise-releases/releases/latest"]
    assert answer["latest"] == "0.4.0" and answer["newer"] is True
    assert answer["page"] == RELEASE["html_url"]
    assert answer["download"] == "https://x/Stepwise-0.4.0.dmg"
    assert answer["error"] is None and answer["current"] == "0.3.0"
    assert answer["checked"].startswith("2027-") and "+00:00" in answer["checked"]
    assert set(answer) == {"current", "latest", "newer", "page", "download", "checked", "error"}


def test_the_download_is_the_one_for_this_computer() -> None:
    def download(platform: str) -> str | None:
        return Updates(Net(), Clock()).check("0.3.0", "a/b", platform=platform)["download"]

    assert download("darwin") == "https://x/Stepwise-0.4.0.dmg"
    assert download("win32") == "https://x/Stepwise-0.4.0.exe"
    assert download("linux") is None
    only_msi = {**RELEASE, "assets": [RELEASE["assets"][2]]}
    assert (
        Updates(Net(only_msi), Clock()).check("0", "a/b", platform="win32")["download"]
        == "https://x/Stepwise-0.4.0.msi"
    )
    unsafe = {**RELEASE, "assets": [{"name": "a.dmg", "browser_download_url": "file:///etc"}]}
    assert Updates(Net(unsafe), Clock()).check("0", "a/b", platform="darwin")["download"] is None


def test_the_same_version_is_not_newer() -> None:
    answer = Updates(Net({**RELEASE, "tag_name": "0.3.0"}), Clock()).check("0.3.0", "a/b")
    assert (answer["latest"], answer["newer"]) == ("0.3.0", False)


def test_a_failure_is_an_error_message_not_an_exception() -> None:
    errors: Sequence[Exception] = [
        urllib.error.HTTPError("u", 404, "Not Found", {}, None),  # pyright: ignore[reportArgumentType]
        urllib.error.HTTPError("u", 403, "Forbidden", {}, None),  # pyright: ignore[reportArgumentType]
        urllib.error.HTTPError("u", 500, "Oops", {}, None),  # pyright: ignore[reportArgumentType]
        urllib.error.URLError("no network"),
        TimeoutError(),
        ValueError("not json"),
        RuntimeError("anything"),
    ]
    seen: set[str] = set()
    for error in errors:
        answer = Updates(Net(error), Clock()).check("0.3.0", "a/b")
        assert isinstance(answer["error"], str) and answer["error"]
        assert (answer["latest"], answer["newer"], answer["download"]) == (None, False, None)
        assert answer["checked"] is not None
        seen.add(answer["error"])
    assert len(seen) == len(errors)
    nameless = Updates(Net({"tag_name": "nightly"}), Clock()).check("0.3.0", "a/b")
    assert nameless["error"] and nameless["latest"] is None


def test_every_press_asks_again() -> None:
    net = Net()
    updates = Updates(net, Clock())
    updates.check("0.3.0", "a/b")
    updates.check("0.3.0", "a/b")
    assert len(net.asked) == 2


def test_nothing_is_asked_until_the_button_is_pressed(tmp_path: Path) -> None:
    net = Net()

    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        it.updates = Updates(net)
        for path in ("/api/home", "/api/settings", "/api/about", "/api/logs"):
            await web.get(path, headers=auth(it))
        assert net.asked == []

    play(tmp_path, scene)


def test_the_route(tmp_path: Path) -> None:
    net = Net()

    async def scene(it: Service, web: httpx.AsyncClient) -> None:
        it.updates = Updates(net)
        found = (await web.get("/api/update", headers=auth(it))).json()
        assert found["current"] == __version__
        assert found["latest"] == "0.4.0" and found["newer"] is True
        assert net.asked[-1].startswith("https://api.github.com/repos/mmodi3/stepwise-releases/")
        await web.post(
            "/api/settings", json={"values": {"update_repo": "me/mine"}}, headers=auth(it)
        )
        net.answer = urllib.error.URLError("offline")
        failed = await web.get("/api/update", headers=auth(it))
        assert failed.status_code == 200 and "offline" in failed.json()["error"]
        assert net.asked[-1].startswith("https://api.github.com/repos/me/mine/")
        assert (await web.get("/api/update")).status_code == 403

    play(tmp_path, scene)


def test_the_default_fetcher_is_not_used_by_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("the network was used")

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    answer = Updates(Net(), Clock()).check("0.3.0", "a/b")
    assert answer["latest"] == "0.4.0"
