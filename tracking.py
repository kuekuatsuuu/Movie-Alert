"""Shared helpers for target configuration and per-target state."""

import hashlib
import json

TARGET_FIELDS = frozenset(
    {
        "detector",
        "movie",
        "requested_date",
        "venue_code",
        "venue_codes",
        "venue_label",
        "url_template",
        "target_url",
        "theatre",
        "min_references",
        "headers",
        "open_signals",
        "closed_signals",
    }
)


def targets_from_config(config):
    if "targets" in config:
        targets = config["targets"]
        if not isinstance(targets, list) or any(
            not isinstance(target, dict) for target in targets
        ):
            raise ValueError("'targets' must be a list of target objects.")
        return [dict(target) for target in targets]

    legacy_target = {
        key: value for key, value in config.items() if key in TARGET_FIELDS
    }
    return [legacy_target] if legacy_target else []


def config_without_targets(config):
    return {
        key: value
        for key, value in config.items()
        if key not in TARGET_FIELDS and key != "targets"
    }


def target_key(target):
    venue_codes = target.get("venue_codes") or (
        [target["venue_code"]] if target.get("venue_code") else []
    )
    identity = {
        "detector": target.get("detector"),
        "movie": target.get("movie"),
        "requested_date": target.get("requested_date"),
        "url": target.get("url_template") or target.get("target_url"),
        "venue_codes": sorted(venue_codes),
        "theatre": target.get("theatre"),
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()[:16]
