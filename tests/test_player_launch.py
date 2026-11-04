import subprocess
import os
import shutil
import uuid
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from retrotv.config import AppConfig
from retrotv.playback import (
    FfplayPlayer, MpvIpcPlayer, PlaybackError, PlaybackTarget, create_player,
    _focus_windows_process_window,
)


class PlayerLaunchTests(unittest.TestCase):
    def config(self, player):
        root = Path(__file__).resolve().parents[1]
        return AppConfig(
            profile_path=root / "test.toml",
            project_root=root,
            data={
                "application": {"database_path": "unused.sqlite3"},
                "storage_roots": {"media": "unused"},
                "player": player,
            },
        )

    def test_auto_backend_resolves_bundled_mpv_relative_to_project(self):
        config = self.config({"backend": "auto", "mpv": "./tools/mpv.exe"})
        with patch.object(Path, "is_file", return_value=True):
            player = create_player(config, "auto")
        self.assertIsInstance(player, MpvIpcPlayer)
        self.assertTrue(Path(player.executable).is_absolute())

    def test_crt_safe_osd_margins_have_inset_defaults(self):
        player = MpvIpcPlayer(self.config({"mpv": "mpv"}))
        self.assertEqual(player.osd_margin_x, 48)
        self.assertEqual(player.osd_margin_y, 36)

    def test_mpv_uses_current_focus_option(self):
        player = MpvIpcPlayer(self.config({"mpv": "mpv", "foreground_on_start": True}))
        player._input_config = MagicMock(return_value="input.conf")
        process = MagicMock()
        process.poll.return_value = None
        process.pid = 1234
        connection = MagicMock()
        connection.readline.return_value = b""
        player._has_loaded_media = True  # A stopped process may have played before.
        with (
            patch("retrotv.playback.subprocess.Popen", return_value=process) as popen,
            patch("retrotv.playback._open_windows_pipe", return_value=connection),
            patch("retrotv.playback._focus_windows_process_window") as focus,
            patch.object(player, "_command", return_value=None),
        ):
            player.start()
        args = popen.call_args.args[0]
        self.assertIn("--focus-on=open", args)
        self.assertNotIn("--focus-on-open=yes", args)
        focus.assert_not_called()
        self.assertFalse(player._has_loaded_media)

    def playback_fixture(self, *, foreground=True):
        player = MpvIpcPlayer(self.config({"foreground_on_start": foreground}))
        player.process = MagicMock(pid=1234)
        player.start = MagicMock()
        player._remember_track_choices = MagicMock()
        player._restore_track_choices = MagicMock()
        player._request_live_cover = MagicMock()
        player._update_live_cover = MagicMock()

        def command(args, **kwargs):
            if args[0] == "loadfile":
                player.file_loaded.set()
            if args == ["get_property", "time-pos"]:
                return 0
        player._command = MagicMock(side_effect=command)
        target = PlaybackTarget(1, 1, "Test", "episode", None, None,
                                Path("test.mp4"), "source", 0, 60)
        return player, target

    def test_first_local_load_focuses_after_unpause_but_later_loads_do_not(self):
        player, target = self.playback_fixture()
        def focused(pid):
            self.assertEqual(player._command.call_args.args[0], ["set_property", "pause", False])
        with patch("retrotv.playback._focus_windows_process_window", side_effect=focused) as focus:
            player.load(target)
            player.load(target)
        focus.assert_called_once_with(1234)

    def test_first_live_load_focuses_without_waiting_for_network(self):
        from dataclasses import replace
        player, target = self.playback_fixture()
        live = replace(target, path=None, stream_url="http://lan/live.ts")
        with patch("retrotv.playback._focus_windows_process_window") as focus:
            player.load(live)
            player.load(live)
            player.load(target)
        focus.assert_called_once_with(1234)

    def test_foreground_preference_can_disable_local_and_live_activation(self):
        from dataclasses import replace
        for live in (False, True):
            with self.subTest(live=live):
                player, target = self.playback_fixture(foreground=False)
                if live:
                    target = replace(target, path=None, stream_url="http://lan/live.ts")
                with patch("retrotv.playback._focus_windows_process_window") as focus:
                    player.load(target)
                focus.assert_not_called()

    def test_failed_load_does_not_consume_startup_activation(self):
        player, target = self.playback_fixture()
        original = player._command.side_effect
        def failed(args, **kwargs):
            if args[0] == "loadfile":
                raise PlaybackError("load failed")
            return original(args, **kwargs)
        player._command.side_effect = failed
        with patch("retrotv.playback._focus_windows_process_window") as focus:
            with self.assertRaises(PlaybackError):
                player.load(target)
            focus.assert_not_called()
            self.assertFalse(player._has_loaded_media)
            player._command.side_effect = original
            player.load(target)
        focus.assert_called_once_with(1234)

    @unittest.skipUnless(os.name == "nt", "Windows window activation")
    def test_windows_activation_preserves_64_bit_handles_and_detaches_input(self):
        import ctypes
        from ctypes import wintypes
        hwnd = 0x123456789
        foreground = 0x234567890
        for activation_error in (False, True):
            with self.subTest(activation_error=activation_error):
                user32, kernel32 = MagicMock(), MagicMock()
                def thread_id(window, process_id):
                    if process_id is not None:
                        ctypes.cast(process_id, ctypes.POINTER(wintypes.DWORD)).contents.value = 1234
                    return 20 if window == hwnd else 30
                user32.GetWindowThreadProcessId.side_effect = thread_id
                user32.EnumWindows.side_effect = lambda callback, _: callback(hwnd, 0)
                user32.IsWindowVisible.return_value = True
                user32.GetWindow.return_value = 0
                user32.GetForegroundWindow.return_value = foreground
                kernel32.GetCurrentThreadId.return_value = 10
                user32.AttachThreadInput.return_value = True
                user32.SetForegroundWindow.return_value = True
                if activation_error:
                    user32.SetForegroundWindow.side_effect = OSError("activation refused")
                with patch.object(ctypes.windll, "user32", user32), patch.object(ctypes.windll, "kernel32", kernel32):
                    self.assertEqual(_focus_windows_process_window(1234), not activation_error)
                self.assertIs(user32.GetForegroundWindow.restype, wintypes.HWND)
                self.assertEqual(user32.SetForegroundWindow.argtypes, (wintypes.HWND,))
                user32.SetForegroundWindow.assert_called_once_with(hwnd)
                self.assertEqual(user32.AttachThreadInput.call_args_list[-2].args, (10, 20, False))
                self.assertEqual(user32.AttachThreadInput.call_args_list[-1].args, (10, 30, False))

    def test_ffplay_uses_no_console_and_redirected_streams(self):
        config = self.config({"ffplay": "ffplay", "fullscreen": False})
        player = FfplayPlayer(config)
        target = PlaybackTarget(
            entry_id=1,
            asset_id=1,
            channel_slug="fox",
            title="Test",
            entry_type="episode",
            representation="source",
            path=Path("test.mp4"),
            starts_at=None,
            ends_at=None,
            media_offset_seconds=0.0,
            remaining_seconds=10.0,
        )
        with patch("retrotv.playback.subprocess.Popen") as popen:
            player.load(target)
        options = popen.call_args.kwargs
        self.assertEqual(options["stdin"], subprocess.DEVNULL)
        self.assertEqual(options["stdout"], subprocess.DEVNULL)
        self.assertEqual(options["stderr"], subprocess.DEVNULL)
        self.assertEqual(
            options["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )

    def test_portable_runtime_forces_bundled_mpv_even_if_ffplay_is_selected(self):
        config = self.config({"backend": "ffplay", "ffplay": "ffplay"})
        root = Path(__file__).resolve().parents[1] / ".test-tmp" / f"portable-player-{uuid.uuid4().hex}"
        try:
            bundled = root / "tools" / "mpv" / "mpv.exe"
            bundled.parent.mkdir(parents=True)
            bundled.write_bytes(b"mpv")
            with patch.dict(os.environ, {"RETROTV_PORTABLE_ROOT": str(root)}):
                player = create_player(config, "ffplay")
        finally:
            shutil.rmtree(root, ignore_errors=True)
        self.assertIsInstance(player, MpvIpcPlayer)
        self.assertEqual(Path(player.executable), bundled.resolve())


if __name__ == "__main__":
    unittest.main()
