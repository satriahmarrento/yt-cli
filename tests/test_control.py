import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))
import ytm_control
import ytm_radio


class FakePlayer:
    sock = None

    def __init__(self):
        self.commands = []
        self.props = {
            "playlist-pos": 0,
            "time-pos": 12.5,
            "duration": 180.0,
            "pause": False,
        }

    def query(self, sock, prop):
        return self.props.get(prop)

    def command(self, *args):
        self.commands.append(args)
        if args == ("cycle", "pause"):
            self.props["pause"] = not self.props["pause"]
        elif args[:2] == ("set_property", "pause"):
            self.props["pause"] = bool(args[2])
        elif args[:2] == ("set_property", "mute"):
            self.props["mute"] = bool(args[2])
        return True


class ControlServerTests(unittest.TestCase):
    def test_page_state_and_action_endpoints(self):
        class Controller:
            def __init__(self):
                self.calls = []

            def state(self):
                return {"title": "Song", "artist": "Artist", "paused": False,
                        "position": 1, "duration": 10}

            def action(self, name):
                self.calls.append(name)
                return {"ok": True, "message": name}

        controller = Controller()
        server = ytm_control.start_server(controller, port=0)
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            page = urllib.request.urlopen(base + "/").read().decode()
            for marker in ("toggle", "prev", "next", "like", "dislike", "ban",
                           "mediaSession", "setActionHandler", "MediaMetadata",
                           "/art/", "/stream/", "id=\"audio\""):
                self.assertIn(marker, page)

            state = json.loads(urllib.request.urlopen(base + "/state").read())
            self.assertEqual(state["title"], "Song")

            result = json.loads(urllib.request.urlopen(base + "/action/next").read())
            self.assertEqual(result["ok"], True)
            self.assertEqual(controller.calls, ["next"])

            with mock.patch.object(ytm_control, "fetch_art", return_value=b"\xff\xd8jpeg"):
                with urllib.request.urlopen(base + "/art/abc123.jpg") as art:
                    self.assertEqual(art.status, 200)
                    self.assertEqual(art.headers.get_content_type(), "image/jpeg")

            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(base + "/action/nope")
            caught.exception.close()
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(base + "/stream/abc123")
            caught.exception.close()
        finally:
            server.shutdown()
            server.server_close()


class RadioControlTests(unittest.TestCase):
    def setUp(self):
        self.player = FakePlayer()
        self.entries = [{"id": "abc", "title": "Song", "artist": "Artist"}]
        self.control = ytm_radio.RadioControl(self.player, self.entries, threading.Lock())

    def test_state_returns_current_track_and_playback_properties(self):
        state = self.control.state()
        self.assertEqual(state["title"], "Song")
        self.assertEqual(state["artist"], "Artist")
        self.assertEqual(state["position"], 12.5)
        self.assertFalse(state["paused"])

    def test_transport_actions(self):
        self.control.action("toggle")
        self.assertEqual(self.player.commands[-1], ("cycle", "pause"))
        self.control.action("pause")
        self.assertEqual(self.player.commands[-1], ("set_property", "pause", True))
        self.assertTrue(self.player.props["pause"])
        self.control.action("play")
        self.assertEqual(self.player.commands[-1], ("set_property", "pause", False))
        self.assertFalse(self.player.props["pause"])
        self.control.action("next")
        self.assertEqual(self.player.commands[-1], ("playlist-next", "force"))
        self.control.action("prev")
        self.assertEqual(self.player.commands[-1], ("playlist-prev", "force"))
        self.control.action("stop")
        self.assertEqual(self.player.commands[-1], ("quit",))

    def test_browser_audio_mutes_mpv(self):
        self.control.action("browser-audio")
        self.assertEqual(self.player.commands[-1], ("set_property", "mute", True))
        self.assertTrue(self.player.props["mute"])

    def test_like_and_ban_feedback(self):
        with mock.patch.object(ytm_radio.prefs, "log_event") as log_event:
            self.control.action("like")
            log_event.assert_called_with("like", "abc", "Song", "Artist")
            self.control.action("ban")
            log_event.assert_called_with("ban", "abc", "Song", "Artist")
        self.assertEqual(self.player.commands[-1], ("playlist-next", "force"))


if __name__ == "__main__":
    unittest.main()
