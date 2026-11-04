"""Check the project's public Windows releases without affecting playback."""

import json
import re
from threading import Lock
from time import monotonic
from urllib.request import Request, urlopen

from retrotv import __version__


RELEASES_URL = "https://github.com/pinesal/CRTV-Sim/releases"
RELEASES_API = "https://api.github.com/repos/pinesal/CRTV-Sim/releases?per_page=20"
CHECK_INTERVAL_SECONDS = 24 * 60 * 60
MAX_RESPONSE_BYTES = 1024 * 1024
VERSION_TAG = re.compile(r"v([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})")


def _available_update():
    request = Request(RELEASES_API, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "CRTV-Sim",
    })
    with urlopen(request, timeout=5) as response:
        body = response.read(MAX_RESPONSE_BYTES + 1)
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError("GitHub release response exceeded size limit")
    releases = json.loads(body)
    if not isinstance(releases, list):
        raise ValueError("Expected a list of GitHub releases")

    # Public builds are currently published as GitHub pre-releases. The
    # 'latest release' endpoint excludes them, so compare published tags here.
    newest = tuple(map(int, __version__.split(".")))
    update = None
    for release in releases:
        if not isinstance(release, dict) or release.get("draft"):
            continue
        tag = release.get("tag_name")
        match = VERSION_TAG.fullmatch(tag) if isinstance(tag, str) else None
        if match is None:
            continue
        version = tuple(map(int, match.groups()))
        if version <= newest:
            continue
        assets = release.get("assets")
        if not isinstance(assets, list) or not any(
            isinstance(asset, dict)
            and asset.get("state") == "uploaded"
            and asset.get("name") == f"CRTV-Sim-{tag[1:]}-Windows.zip"
            for asset in assets
        ):
            continue
        newest = version
        update = {"version": tag[1:], "release_url": f"{RELEASES_URL}/tag/{tag}"}
    return update


class ReleaseUpdateCheck:
    """Share a daily result across Dashboard sessions in this process."""

    def __init__(self):
        self._lock = Lock()
        self._next_check = 0
        self._update = None

    def status(self):
        if monotonic() >= self._next_check and self._lock.acquire(blocking=False):
            try:
                if monotonic() >= self._next_check:
                    self._next_check = monotonic() + CHECK_INTERVAL_SECONDS
                    try:
                        self._update = _available_update()
                    except (OSError, ValueError):
                        # An offline PC can keep using its last known result.
                        pass
            finally:
                self._lock.release()
        return {"installed_version": __version__, "update": self._update}
