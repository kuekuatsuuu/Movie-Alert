import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from poller import load_config, poll_target
from tracking import target_key


class PollTargetTests(unittest.TestCase):
    def test_load_config_builds_urls_for_multiple_targets(self):
        config = {
            "targets": [
                {
                    "detector": "venue_date",
                    "movie": "Film One",
                    "requested_date": "20261216",
                    "venue_code": "PMNK",
                    "venue_label": "Cinema One",
                    "url_template": (
                        "https://in.bookmyshow.com/movies/kochi/one/"
                        "buytickets/ET11111/{date}"
                    ),
                },
                {
                    "detector": "venue_date",
                    "movie": "Film Two",
                    "requested_date": "20261217",
                    "venue_code": "INPR",
                    "venue_label": "Cinema Two",
                    "url_template": (
                        "https://in.bookmyshow.com/movies/chennai/two/"
                        "buytickets/ET22222/{date}"
                    ),
                },
            ]
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            with (
                patch("poller.CONFIG_PATH", config_path),
                patch.dict(
                    os.environ,
                    {
                        "TELEGRAM_BOT_TOKEN": "token",
                        "TELEGRAM_CHAT_ID": "123",
                    },
                    clear=True,
                ),
            ):
                loaded = load_config()

        self.assertEqual(len(loaded["targets"]), 2)
        self.assertEqual(
            loaded["targets"][0]["target_url"],
            "https://in.bookmyshow.com/movies/kochi/one/"
            "buytickets/ET11111/20261216",
        )
        self.assertEqual(
            loaded["targets"][1]["target_url"],
            "https://in.bookmyshow.com/movies/chennai/two/"
            "buytickets/ET22222/20261217",
        )

    def test_multiple_targets_keep_independent_availability(self):
        open_page = "/cinemas/kochi/cinema/buytickets/PMNK/20261216"
        closed_page = "/cinemas/kochi/cinema/buytickets/NONE/20261216"
        first = {
            "detector": "venue_date",
            "movie": "Film One",
            "requested_date": "20261216",
            "venue_code": "PMNK",
            "venue_label": "Cinema One",
            "url_template": "https://in.bookmyshow.com/movies/kochi/one/"
            "buytickets/ET11111/{date}",
            "target_url": "https://in.bookmyshow.com/movies/kochi/one/"
            "buytickets/ET11111/20261216",
        }
        second = {
            "detector": "venue_date",
            "movie": "Film Two",
            "requested_date": "20261216",
            "venue_code": "OTHER",
            "venue_label": "Cinema Two",
            "url_template": "https://in.bookmyshow.com/movies/kochi/two/"
            "buytickets/ET22222/{date}",
            "target_url": "https://in.bookmyshow.com/movies/kochi/two/"
            "buytickets/ET22222/20261216",
        }
        config = {"telegram_bot_token": "token", "telegram_chat_id": "123"}
        state = {"target_states": {}}

        with (
            patch("poller.fetch", side_effect=[open_page, closed_page]),
            patch("poller.send_telegram") as send_telegram,
            patch("poller.save_json"),
        ):
            poll_target(first, config, state)
            poll_target(second, config, state)

        self.assertEqual(
            state["target_states"][target_key(first)]["available"], True
        )
        self.assertNotIn(target_key(second), state["target_states"])
        send_telegram.assert_called_once()


if __name__ == "__main__":
    unittest.main()
