import io
import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from retrotv.config import AppConfig
from retrotv.release_updates import CHECK_INTERVAL_SECONDS, ReleaseUpdateCheck
from retrotv.web import make_handler


def release(version, *, draft=False, has_zip=True):
    return {
        "tag_name": f"v{version}",
        "draft": draft,
        "prerelease": True,
        "assets": [{"name": f"CRTV-Sim-{version}-Windows.zip", "state": "uploaded"}]
        if has_zip else [],
    }


class ReleaseUpdateTests(unittest.TestCase):
    @patch("retrotv.release_updates.__version__", "0.9.9")
    @patch("retrotv.release_updates.urlopen")
    def test_selects_newest_downloadable_public_build_including_betas(self, urlopen):
        urlopen.return_value = io.BytesIO(json.dumps([
            release("0.9.12", draft=True), release("0.9.10"),
            release("0.9.11", has_zip=False), release("0.9.2"),
            release("0.9.20-test-1"),
        ]).encode())
        self.assertEqual(ReleaseUpdateCheck().status(), {
            "installed_version": "0.9.9",
            "update": {
                "version": "0.9.10",
                "release_url": "https://github.com/pinesal/CRTV-Sim/releases/tag/v0.9.10",
            },
        })
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 5)

    @patch("retrotv.release_updates.monotonic")
    @patch("retrotv.release_updates._available_update")
    def test_checks_daily_and_retains_result_during_outage(self, fetch, clock):
        clock.return_value = 10
        update = {"version": "1.0.0"}
        fetch.side_effect = [update, TimeoutError(), None]
        checker = ReleaseUpdateCheck()
        self.assertEqual(checker.status()["update"], update)
        self.assertEqual(checker.status()["update"], update)
        fetch.assert_called_once()
        clock.return_value += CHECK_INTERVAL_SECONDS
        self.assertEqual(checker.status()["update"], update)
        clock.return_value += CHECK_INTERVAL_SECONDS
        self.assertIsNone(checker.status()["update"])
        self.assertEqual(fetch.call_count, 3)

    @patch("retrotv.web.ReleaseUpdateCheck")
    def test_dashboard_endpoint_requires_opt_in_and_skips_shutdown(self, checker):
        config = AppConfig(Path("profile.toml"), Path.cwd(), {
            "application": {"database_path": "test.db"},
        })
        runtime = Mock()
        runtime.stop_event.is_set.return_value = False
        handler_class = make_handler(config, runtime)
        handler = handler_class.__new__(handler_class)
        handler.path = "/api/release-update"
        handler._json = Mock()
        handler.do_GET()
        handler._json.assert_called_with({"update": None})
        checker.return_value.status.assert_not_called()
        config.data["web"] = {"check_for_updates": True}
        handler.do_GET()
        checker.return_value.status.assert_called_once()
        handler._json.assert_called_with(checker.return_value.status.return_value)
        runtime.stop_event.is_set.return_value = True
        handler.do_GET()
        handler._json.assert_called_with({"update": None})
        checker.return_value.status.assert_called_once()
