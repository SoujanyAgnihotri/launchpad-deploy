"""Your choices, kept in settings.json next to this file. Never committed to Git."""

import json
import os
from pathlib import Path

FILE = Path(__file__).with_name("settings.json")


def load() -> dict:
    try:
        # utf-8-sig copes with the marker Windows PowerShell adds to files
        return json.loads(FILE.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, ValueError):
        return {}


def save(**changes) -> None:
    FILE.write_text(json.dumps(load() | changes, indent=2), encoding="utf-8")


def owner() -> str | None:
    """The only GitHub account LaunchPad deploys from."""
    return os.getenv("LAUNCHPAD_OWNER") or load().get("owner")


def subscription() -> str | None:
    return os.getenv("AZURE_SUBSCRIPTION_ID") or load().get("subscription")
