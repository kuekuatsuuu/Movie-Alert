#!/usr/bin/env python3
"""Apply authorized Telegram commands to the tracked movie configuration."""

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import requests

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get("CONFIG_PATH", ROOT / "config.json"))
STATE_PATH = Path(os.environ.get("STATE_PATH", ROOT / "state.json"))
USAGE = (
    "Send:\n"
    "/track Movie Name | YYYYMMDD | VENUE_CODE | Venue name | BookMyShow URL\n\n"
    "Example:\n"
    "/track The Odyssey (IMAX 2D) | 20260722 | INPR | INOX: LUXE Phoenix "
    "Market City | https://in.bookmyshow.com/movies/chennai/the-odyssey/"
    "buytickets/ET00480917/20260722"
)


def parse_track_command(text):
    command, separator, arguments = text.strip().partition(" ")
    if command.split("@", 1)[0].lower() != "/track":
        raise ValueError("Unknown command.")
    if not separator:
        raise ValueError("Missing target details.")

    fields = [field.strip() for field in arguments.split("|")]
    if len(fields) != 5:
        raise ValueError("Expected five fields.")

    movie, requested_date, venue_code, venue_label, movie_url = fields
    if not movie or len(movie) > 120:
        raise ValueError("Movie name must be between 1 and 120 characters.")
    if not re.fullmatch(r"\d{8}", requested_date):
        raise ValueError("Date must use YYYYMMDD format.")
    try:
        datetime.strptime(requested_date, "%Y%m%d")
    except ValueError as exc:
        raise ValueError("Date must be a valid calendar date.") from exc
    if not re.fullmatch(r"[A-Za-z0-9]{2,12}", venue_code):
        raise ValueError("Venue code must be 2-12 letters or digits.")
    if not venue_label or len(venue_label) > 180:
        raise ValueError("Venue name must be between 1 and 180 characters.")

    parsed_url = urlsplit(movie_url)
    if (
        parsed_url.scheme != "https"
        or parsed_url.netloc.lower() != "in.bookmyshow.com"
        or parsed_url.query
        or parsed_url.fragment
    ):
        raise ValueError("Use a BookMyShow movie URL without query parameters.")

    segments = [segment for segment in parsed_url.path.split("/") if segment]
    if len(segments) < 5 or segments[0] != "movies":
        raise ValueError("The URL must be a BookMyShow movie booking URL.")
    has_date_suffix = segments[-1].isdigit() and len(segments[-1]) == 8
    code_index = len(segments) - (2 if has_date_suffix else 1)
    if (
        code_index < 3
        or segments[code_index - 1] != "buytickets"
        or not re.fullmatch(r"ET[A-Za-z0-9]+", segments[code_index])
    ):
        raise ValueError("The URL must include /buytickets/<movie-code>.")

    template_path = "/" + "/".join(segments[: code_index + 1]) + "/{date}"
    url_template = urlunsplit(
        (parsed_url.scheme, parsed_url.netloc, template_path, "", "")
    )
    return {
        "detector": "venue_date",
        "movie": movie,
        "requested_date": requested_date,
        "venue_code": venue_code.upper(),
        "venue_label": venue_label,
        "url_template": url_template,
    }


def telegram_call(token, method, *, params=None, payload=None):
    response = requests.post(
        f"https://api.telegram.org/bot{token}/{method}",
        params=params,
        json=payload,
        timeout=30,
    )
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram {method} failed: {result.get('description', 'unknown error')}"
        )
    return result["result"]


def read_json(path, default):
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def write_json(path, data):
    with path.open("w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)
        file.write("\n")


def process_updates(token, authorized_chat_id):
    state = read_json(STATE_PATH, {"available": False})
    last_update_id = state.get("telegram_update_offset")
    params = {"allowed_updates": json.dumps(["message"])}
    if last_update_id is not None:
        params["offset"] = last_update_id

    updates = telegram_call(token, "getUpdates", params=params)
    for update in updates:
        message = update.get("message", {})
        chat = message.get("chat", {})
        text = message.get("text", "")

        if str(chat.get("id", "")) != str(authorized_chat_id):
            continue
        if not text.startswith("/"):
            continue

        reply = USAGE
        if text.split(maxsplit=1)[0].split("@", 1)[0].lower() == "/track":
            try:
                new_config = parse_track_command(text)
            except ValueError as exc:
                reply = f"Couldn't update the target: {exc}\n\n{USAGE}"
            else:
                config = read_json(CONFIG_PATH, {})
                config.update(new_config)
                write_json(CONFIG_PATH, config)

                state["available"] = False
                state.pop("checked_at", None)
                reply = (
                    f"Tracking updated:\n{new_config['movie']}\n"
                    f"{new_config['venue_label']} - {new_config['requested_date']}"
                )

        telegram_call(
            token,
            "sendMessage",
            payload={"chat_id": chat["id"], "text": reply},
        )

    if updates:
        state["telegram_update_offset"] = max(
            update["update_id"] for update in updates
        ) + 1
        write_json(STATE_PATH, state)


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        sys.exit("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required.")
    process_updates(token, chat_id)


if __name__ == "__main__":
    main()
