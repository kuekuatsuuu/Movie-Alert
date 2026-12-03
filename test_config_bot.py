import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from config_bot import parse_track_command, process_updates
from tracking import target_key


class ParseTrackCommandTests(unittest.TestCase):
    def test_builds_venue_date_config_from_bms_url(self):
        config = parse_track_command(
            "/track The Odyssey (IMAX 2D) | 20260722 | inpr | "
            "INOX: LUXE Phoenix Market City | "
            "https://in.bookmyshow.com/movies/chennai/the-odyssey/"
            "buytickets/ET00480917/20260630"
        )

        self.assertEqual(config["detector"], "venue_date")
        self.assertEqual(config["movie"], "The Odyssey (IMAX 2D)")
        self.assertEqual(config["requested_date"], "20260722")
        self.assertEqual(config["venue_code"], "INPR")
        self.assertEqual(
            config["url_template"],
            "https://in.bookmyshow.com/movies/chennai/the-odyssey/"
            "buytickets/ET00480917/{date}",
        )

    def test_accepts_command_with_bot_suffix(self):
        config = parse_track_command(
            "/track@MovieAlertBot Film | 20261217 | RAKK | Cinema | "
            "https://in.bookmyshow.com/movies/chennai/film/"
            "buytickets/ET12345"
        )

        self.assertEqual(config["requested_date"], "20261217")

    def test_accepts_multiple_venue_codes(self):
        config = parse_track_command(
            "/track Film | 20261217 | RAKK,PMNK | Two cinemas | "
            "https://in.bookmyshow.com/movies/chennai/film/"
            "buytickets/ET12345"
        )

        self.assertEqual(config["venue_codes"], ["RAKK", "PMNK"])

    def test_rejects_invalid_date_and_non_bookmyshow_url(self):
        with self.assertRaisesRegex(ValueError, "valid calendar date"):
            parse_track_command(
                "/track Film | 20260230 | RAKK | Cinema | "
                "https://in.bookmyshow.com/movies/chennai/film/"
                "buytickets/ET12345"
            )

        with self.assertRaisesRegex(ValueError, "BookMyShow"):
            parse_track_command(
                "/track Film | 20261217 | RAKK | Cinema | "
                "https://example.com/movies/chennai/film/"
                "buytickets/ET12345"
            )

    def test_authorized_command_updates_config_and_resets_state(self):
        command = (
            "/track Film | 20261217 | RAKK | Cinema | "
            "https://in.bookmyshow.com/movies/chennai/film/"
            "buytickets/ET12345/20261217"
        )
        updates = [
            {
                "update_id": 41,
                "message": {"chat": {"id": 1234}, "text": command},
            }
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            state_path = Path(temp_dir) / "state.json"
            config_path.write_text(
                json.dumps(
                    {
                        "detector": "venue_date",
                        "movie": "Original",
                        "requested_date": "20261216",
                        "venue_code": "PMNK",
                        "venue_label": "Cinema",
                        "url_template": (
                            "https://in.bookmyshow.com/movies/kochi/original/"
                            "buytickets/ET11111/{date}"
                        ),
                        "min_references": 10,
                    }
                ),
                encoding="utf-8",
            )
            state_path.write_text(
                '{"available": true, "checked_at": 123}\n', encoding="utf-8"
            )

            with (
                patch("config_bot.CONFIG_PATH", config_path),
                patch("config_bot.STATE_PATH", state_path),
                patch("config_bot.telegram_call", side_effect=[updates, {}]) as call,
            ):
                process_updates("token", "1234")

            config = json.loads(config_path.read_text(encoding="utf-8"))
            state = json.loads(state_path.read_text(encoding="utf-8"))

        self.assertEqual(len(config["targets"]), 2)
        self.assertEqual(config["targets"][0]["movie"], "Original")
        self.assertEqual(config["targets"][0]["min_references"], 10)
        self.assertEqual(config["targets"][1]["movie"], "Film")
        self.assertEqual(config["targets"][1]["requested_date"], "20261217")
        self.assertEqual(
            state["target_states"][target_key(config["targets"][0])],
            {"available": True, "checked_at": 123},
        )
        self.assertEqual(
            state["target_states"][target_key(config["targets"][1])],
            {"available": False},
        )
        self.assertEqual(state["telegram_update_offset"], 42)
        self.assertEqual(call.call_args_list[1].kwargs["payload"]["chat_id"], 1234)

    def test_ignores_command_from_another_chat(self):
        updates = [
            {
                "update_id": 41,
                "message": {
                    "chat": {"id": 5678},
                    "text": (
                        "/track Film | 20261217 | RAKK | Cinema | "
                        "https://in.bookmyshow.com/movies/chennai/film/"
                        "buytickets/ET12345"
                    ),
                },
            }
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            state_path = Path(temp_dir) / "state.json"
            config_path.write_text('{"movie": "Original"}\n', encoding="utf-8")
            state_path.write_text('{"available": true}\n', encoding="utf-8")

            with (
                patch("config_bot.CONFIG_PATH", config_path),
                patch("config_bot.STATE_PATH", state_path),
                patch("config_bot.telegram_call", return_value=updates) as call,
            ):
                process_updates("token", "1234")

            config = json.loads(config_path.read_text(encoding="utf-8"))
            state = json.loads(state_path.read_text(encoding="utf-8"))

        self.assertEqual(config, {"movie": "Original"})
        self.assertEqual(state, {"available": True, "telegram_update_offset": 42})
        call.assert_called_once()

    def test_list_and_untrack_manage_targets(self):
        first = parse_track_command(
            "/track Film One | 20261216 | PMNK | Cinema One | "
            "https://in.bookmyshow.com/movies/kochi/one/"
            "buytickets/ET11111"
        )
        second = parse_track_command(
            "/track Film Two | 20261217 | INPR | Cinema Two | "
            "https://in.bookmyshow.com/movies/chennai/two/"
            "buytickets/ET22222"
        )
        updates = [
            {
                "update_id": 41,
                "message": {"chat": {"id": 1234}, "text": "/list"},
            },
            {
                "update_id": 42,
                "message": {"chat": {"id": 1234}, "text": "/untrack 1"},
            },
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            state_path = Path(temp_dir) / "state.json"
            config_path.write_text(
                json.dumps({"targets": [first, second]}), encoding="utf-8"
            )
            state_path.write_text(
                json.dumps(
                    {
                        "telegram_update_offset": 41,
                        "target_states": {
                            target_key(first): {"available": True},
                            target_key(second): {"available": False},
                        },
                    }
                ),
                encoding="utf-8",
            )

            with (
                patch("config_bot.CONFIG_PATH", config_path),
                patch("config_bot.STATE_PATH", state_path),
                patch(
                    "config_bot.telegram_call",
                    side_effect=[updates, {}, {}],
                ) as call,
            ):
                process_updates("token", "1234")

            config = json.loads(config_path.read_text(encoding="utf-8"))
            state = json.loads(state_path.read_text(encoding="utf-8"))

        self.assertEqual(config["targets"], [second])
        self.assertEqual(
            state["target_states"], {target_key(second): {"available": False}}
        )
        self.assertEqual(state["telegram_update_offset"], 43)
        first_reply = call.call_args_list[1].kwargs["payload"]["text"]
        second_reply = call.call_args_list[2].kwargs["payload"]["text"]
        self.assertIn("Film One", first_reply)
        self.assertIn("Stopped tracking Film One", second_reply)


if __name__ == "__main__":
    unittest.main()
