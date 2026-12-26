import os
import random
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))
import ytm_radio
import ytm_preferences


class RadioPolicyTests(unittest.TestCase):
    def test_banned_and_duplicate_ids_are_never_returned(self):
        rows = [
            {"id": "blocked", "title": "Banned", "artist": "A"},
            {"id": "seen", "title": "Played", "artist": "B"},
            {"id": "new", "title": "New", "artist": "C"},
            {"id": "new", "title": "Duplicate", "artist": "D"},
        ]
        result = ytm_radio.filter_banned(rows, {"blocked"}, {"seen"})
        self.assertEqual([row["id"] for row in result], ["new"])

    def test_recommendations_favor_liked_artists_and_cooldown_recent_tracks(self):
        rows = [
            {"id": "liked", "title": "Liked artist", "artist": "Artist A"},
            {"id": "disliked", "title": "Disliked artist", "artist": "Artist B"},
            {"id": "recent", "title": "Recent play", "artist": "Artist C"},
        ]
        prefs = {
            "artists": {"artist a": 20, "artist b": -20},
            "tracks": {},
            "seed_uses": {},
            "banned": [],
        }
        random.seed(7)
        ranked = ytm_radio.rank_recommendations(rows, prefs, recent={"recent"})
        self.assertEqual(ranked[0]["id"], "liked")
        self.assertNotEqual(ranked[0]["id"], "recent")

    def test_seed_picker_never_returns_a_banned_search_result(self):
        rows = [
            {"id": "blocked", "title": "Banned", "artist": "Artist A"},
            {"id": "allowed", "title": "Allowed", "artist": "Artist B"},
        ]
        data = {"artists": {}, "tracks": {}, "seed_uses": {}, "banned": ["blocked"]}
        with mock.patch.object(ytm_preferences, "search", return_value=rows), \
             mock.patch.object(ytm_preferences, "load", return_value=data), \
             mock.patch.object(ytm_preferences, "save"):
            self.assertEqual(ytm_preferences.pick_seed("test query"), "allowed")

    def test_seed_picker_saves_metadata_for_first_track_title(self):
        rows = [{"id": "seed", "title": "Seed title", "artist": "Seed artist"}]
        data = {"artists": {}, "tracks": {}, "seed_uses": {}, "banned": []}
        with tempfile.TemporaryDirectory() as tmp:
            pref_path = os.path.join(tmp, "preferences.json")
            current_path = os.path.join(tmp, "current.json")
            with mock.patch.object(ytm_preferences, "PREF_PATH", pref_path), \
                 mock.patch.object(ytm_preferences, "CURRENT_PATH", current_path), \
                 mock.patch.object(ytm_preferences, "search", return_value=rows), \
                 mock.patch.object(ytm_preferences, "load", return_value=data):
                self.assertEqual(ytm_preferences.pick_seed("genre query"), "seed")
                with open(current_path, encoding="utf-8") as handle:
                    current = __import__("json").load(handle)
                self.assertEqual(current["title"], "Seed title")
                self.assertEqual(current["artist"], "Seed artist")


if __name__ == "__main__":
    unittest.main()
