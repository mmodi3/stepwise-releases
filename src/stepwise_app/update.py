"""Looks for a newer release on GitHub. Never raises: a problem becomes a message."""

import json
import logging
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

log = logging.getLogger(__name__)

type Fetch = Callable[[str], dict[str, Any]]
"""Gets the JSON at an address, or raises."""

_TIMEOUT = 5
_LIMIT = 1_000_000


def fetch_json(url: str) -> dict[str, Any]:
    from stepwise_app import __version__

    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"stepwise-app/{__version__}",
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(request, timeout=_TIMEOUT) as answer:
        found = json.loads(answer.read(_LIMIT))
    if not isinstance(found, dict):
        raise ValueError("GitHub did not answer with a release")
    return found  # pyright: ignore[reportUnknownVariableType]


def numbers(version: str) -> tuple[int, ...] | None:
    """1.2.3 (or v1.2.3-rc1) as numbers to compare, or None when there are none."""
    found = re.match(r"v?(\d+(?:\.\d+)*)", version.strip())
    return tuple(int(part) for part in found[1].split(".")) if found else None


def _padded(version: tuple[int, ...], size: int) -> tuple[int, ...]:
    return version + (0,) * (size - len(version))


def is_newer(latest: str, current: str) -> bool:
    a, b = numbers(latest), numbers(current)
    if a is None or b is None:
        return False
    size = max(len(a), len(b))
    return _padded(a, size) > _padded(b, size)


def _download(release: dict[str, Any], platform: str) -> str | None:
    kinds = (".dmg",) if platform == "darwin" else (".exe", ".msi") if platform == "win32" else ()
    listed: list[Any] = release.get("assets") or []
    assets: list[dict[str, Any]] = [a for a in listed if isinstance(a, dict)]  # pyright: ignore[reportUnknownVariableType]
    for kind in kinds:  # the first kind wanted is preferred
        for asset in assets:
            name, url = asset.get("name"), asset.get("browser_download_url")
            if isinstance(name, str) and isinstance(url, str) and name.lower().endswith(kind):
                if url.startswith("https://"):
                    return url
    return None


def _problem(error: Exception, repo: str) -> str:
    if isinstance(error, urllib.error.HTTPError):
        if error.code == 404:
            return f"No release was found at github.com/{repo}."
        if error.code in (403, 429):
            return "GitHub is limiting requests from this computer. Try again later."
        return f"GitHub answered {error.code}."
    if isinstance(error, urllib.error.URLError):
        return f"Could not reach GitHub: {error.reason}"
    if isinstance(error, TimeoutError):
        return "GitHub did not answer in time."
    return f"Could not check for updates: {error}"


class Updates:
    """Asks GitHub only when the person presses Check for updates; nothing is checked by itself."""

    def __init__(self, fetch: Fetch = fetch_json, clock: Callable[[], float] = time.time) -> None:
        self._fetch = fetch
        self._clock = clock
        self._lock = threading.Lock()

    def check(self, current: str, repo: str, platform: str = "") -> dict[str, Any]:
        """Blocks while it asks GitHub, so call it from a thread."""
        platform = platform or sys.platform
        answer: dict[str, Any] = {
            "current": current,
            "latest": None,
            "newer": False,
            "page": None,
            "download": None,
            "checked": None,
            "error": None,
        }
        with self._lock:
            return self._fresh(answer, self._ask(repo), current, platform)

    def _fresh(
        self, answer: dict[str, Any], kept: dict[str, Any], current: str, platform: str
    ) -> dict[str, Any]:
        answer.update(
            checked=kept["checked"],
            error=kept["error"],
            latest=kept["latest"],
            page=kept["page"],
            newer=kept["latest"] is not None and is_newer(kept["latest"], current),
            download=_download(kept["release"], platform) if kept["release"] else None,
        )
        return answer

    def _ask(self, repo: str) -> dict[str, Any]:
        found: dict[str, Any] = {
            "latest": None,
            "page": None,
            "release": None,
            "error": None,
            "checked": datetime.fromtimestamp(self._clock(), UTC).isoformat(timespec="seconds"),
        }
        try:
            release = self._fetch(f"https://api.github.com/repos/{repo}/releases/latest")
            tag = str(release.get("tag_name") or "")
            if numbers(tag) is None:
                raise ValueError(f"the release is named {tag!r}, which is not a version")
            page = release.get("html_url")
            found.update(
                latest=tag.strip().removeprefix("v"),
                page=page if isinstance(page, str) and page.startswith("https://") else None,
                release=release,
            )
            log.info("update check of %s: latest is %s", repo, found["latest"])
        except Exception as error:
            found["error"] = _problem(error, repo)
            log.warning("update check of %s failed: %s", repo, error)
        return found
