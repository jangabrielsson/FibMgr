"""Load HC3 credentials from ~/.env or environment variables."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv


def get_config() -> dict:
    """Load configuration from ~/.env and/or environment variables.

    Returns a dict with keys: host, user, password, keep_n.
    Raises SystemExit with a descriptive message if required vars are missing.
    """
    load_dotenv(Path.home() / ".env")

    host = os.environ.get("HC3_HOST")
    user = os.environ.get("HC3_USER")
    password = os.environ.get("HC3_PASSWORD")
    keep_n = int(os.environ.get("HC3_BACKUP_KEEP", "5"))

    missing = [
        name
        for name, val in [
            ("HC3_HOST", host),
            ("HC3_USER", user),
            ("HC3_PASSWORD", password),
        ]
        if not val
    ]
    if missing:
        raise SystemExit(
            f"Error: {', '.join(missing)} not set in environment or ~/.env"
        )

    return {
        "host": host,
        "user": user,
        "password": password,
        "keep_n": keep_n,
    }
