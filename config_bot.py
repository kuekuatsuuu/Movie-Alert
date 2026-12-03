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

from tracking import config_without_targets, target_key, targets_from_config

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get("CONFIG_PATH", ROOT / "config.json"))
STATE_PATH = Path(os.environ.get("STATE_PATH", ROOT / "state.json"))
USAGE = (
    "Send:\n"
    "/track Movie | YYYYMMDD | VENUE_CODE[,CODE2] | Venue name(s) | BookMyShow URL\n"
    "/list\n"
    "/untrack NUMBER"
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

    movie, requested_date, venue_codes_text, venue_label, movie_url = fields
    if not movie or len(movie) > 120:
        raise ValueError("Movie name must be between 1 and 120 characters.")
    if not re.fullmatch(r"\d{8}", requested_date):
        raise ValueError("Date must use YYYYMMDD format.")
    try:
        datetime.strptime(requested_date, "%Y%m%d")
    except ValueError as exc:
        raise ValueError("Date must be a valid calendar date.") from exc
    venue_codes = [code.strip().upper() for code in venue_codes_text.split(",")]
    if not venue_codes or any(
        not re.fullmatch(r"[A-Za-z0-9]{2,12}", code) for code in venue_codes
    ):
        raise ValueError("Venue codes must be 2-12 letters or digits.")
    if len(set(venue_codes)) != len(venue_codes):
        raise ValueError("Venue codes must be unique.")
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
    target = {
        "detector": "venue_date",
        "movie": movie,
        "requested_date": requested_date,
        "venue_label": venue_label,
        "url_template": url_template,
    }
    if len(venue_codes) == 1:
        target["venue_code"] = venue_codes[0]
    else:
        target["venue_codes"] = venue_codes
    return target


def migrate_legacy_state(config, targets, state):
    if "targets" in config or not targets:
        return

    target_states = state.setdefault("target_states", {})
    if not isinstance(target_states, dict):
        raise ValueError("'target_states' in state.json must be an object.")
    key = target_key(targets[0])
    if key not in target_states:
        target_state = {"available": state.get("available", False)}
        if "checked_at" in state:
            target_state["checked_at"] = state["checked_at"]
        target_states[key] = target_state
    state.pop("available", None)
    state.pop("checked_at", None)


def save_targets(config, targets):
    updated = config_without_targets(config)
    updated["targets"] = targets
    write_json(CONFIG_PATH, updated)


def format_targets(targets):
    if not targets:
        return "No movies are currently being tracked."

    lines = ["Currently tracking:"]
    for index, target in enumerate(targets, start=1):
        date = target.get("requested_date", "any date")
        venue = target.get("venue_label") or target.get("venue_code") or ", ".join(
            target.get("venue_codes", [])
        )
        lines.append(f"{index}. {target.get('movie', 'Movie')} - {date} - {venue}")
    return "\n".join(lines)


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
    state = read_json(STATE_PATH, {}) or {}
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

        command, _, arguments = text.strip().partition(" ")
        command = command.split("@", 1)[0].lower()
        reply = USAGE
        if command == "/track":
            try:
                new_target = parse_track_command(text)
            except ValueError as exc:
                reply = f"Couldn't add the target: {exc}\n\n{USAGE}"
            else:
                config = read_json(CONFIG_PATH, {})
                targets = targets_from_config(config)
                migrate_legacy_state(config, targets, state)
                key = target_key(new_target)
                existing_index = next(
                    (
                        index
                        for index, target in enumerate(targets)
                        if target_key(target) == key
                    ),
                    None,
                )
                if existing_index is None:
                    targets.append(new_target)
                    action = "Added"
                    target_number = len(targets)
                else:
                    targets[existing_index] = new_target
                    action = "Updated"
                    target_number = existing_index + 1

                save_targets(config, targets)
                target_states = state.setdefault("target_states", {})
                if not isinstance(target_states, dict):
                    raise ValueError("'target_states' in state.json must be an object.")
                if existing_index is None:
                    target_states[key] = {"available": False}
                else:
                    target_states.setdefault(key, {"available": False})
                state.pop("available", None)
                state.pop("checked_at", None)
                reply = (
                    f"{action} tracking #{target_number}:\n"
                    f"{new_target['movie']} - {new_target['requested_date']}\n"
                    f"{new_target['venue_label']}"
                )
        elif command == "/list":
            config = read_json(CONFIG_PATH, {})
            reply = format_targets(targets_from_config(config))
        elif command == "/untrack":
            config = read_json(CONFIG_PATH, {})
            targets = targets_from_config(config)
            migrate_legacy_state(config, targets, state)
            try:
                target_number = int(arguments.strip())
                if target_number < 1 or target_number > len(targets):
                    raise ValueError
            except ValueError:
                reply = f"Use /untrack NUMBER from /list.\n\n{format_targets(targets)}"
            else:
                removed = targets.pop(target_number - 1)
                target_states = state.setdefault("target_states", {})
                if not isinstance(target_states, dict):
                    raise ValueError("'target_states' in state.json must be an object.")
                target_states.pop(target_key(removed), None)
                save_targets(config, targets)
                reply = f"Stopped tracking {removed.get('movie', 'Movie')}."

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
