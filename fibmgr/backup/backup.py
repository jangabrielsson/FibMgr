"""Backup logic for HC3 resources.

Filename convention
-------------------
Each backed-up entity is stored as a single JSON file whose name encodes
the resource ID and the HC3 ``modified`` timestamp (or the backup time for
resources without a modified field):

    {resource_id}_{YYYY-MM-DDTHH-MM-SS}{ext}

Examples:
    42_2026-03-12T10-00-00.fqa     (QuickApp ID 42)
    7_2026-03-11T08-30-00.json     (Scene ID 7)
    MyVar_2026-03-12T10-00-00.json (GlobalVariable named "MyVar")

The timestamp uses ``-`` instead of ``:`` in the time part so filenames are
safe on all filesystems.  ISO-format dates sort lexicographically, so
``sorted()`` on the filenames for a given ID yields oldest → newest.

Incremental backup
------------------
* Resources with a ``modified`` field (QuickApps, Scenes): compare the HC3
  timestamp to the timestamp in the latest filename — skip if equal.
* Resources without a ``modified`` field (Variables, CustomEvents, Profiles):
  fetch full data and compare JSON content with the latest backup file —
  skip if identical.

Version pruning
---------------
After each successful save, files older than the ``keep_n`` most recent
versions for that ID are deleted.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import click

# ------------------------------------------------------------------
# Timestamp helpers
# ------------------------------------------------------------------

TS_FMT = "%Y-%m-%dT%H-%M-%S"
TS_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}$")


def _dt_to_ts(dt: datetime) -> str:
    return dt.strftime(TS_FMT)


def _ts_to_dt(ts: str) -> datetime:
    return datetime.strptime(ts, TS_FMT).replace(tzinfo=timezone.utc)


def make_filename(resource_id: str, dt: datetime, ext: str) -> str:
    """Return a filename encoding the resource ID and timestamp."""
    return f"{resource_id}_{_dt_to_ts(dt)}{ext}"


def parse_timestamp(filename: str) -> datetime | None:
    """Extract the datetime encoded in a backup filename, or None if not parseable."""
    stem = Path(filename).stem
    # Split on the LAST underscore — timestamp is always the rightmost token.
    # rsplit('_', 1) handles IDs/names that themselves contain underscores.
    parts = stem.rsplit("_", 1)
    if len(parts) != 2:
        return None
    ts_str = parts[1]
    if not TS_PATTERN.match(ts_str):
        return None
    return _ts_to_dt(ts_str)


def find_files_for_id(type_dir: Path, resource_id: str, ext: str) -> list[Path]:
    """Return all backup files for *resource_id* in *type_dir*, oldest-first.

    Uses strict matching: the token after the last ``_`` must be a valid
    timestamp, preventing a resource named ``Foo`` from accidentally matching
    files for ``Foo_Bar``.
    """
    prefix = f"{resource_id}_"
    files: list[Path] = []
    if not type_dir.exists():
        return files
    for f in type_dir.iterdir():
        if f.suffix != ext:
            continue
        stem = f.stem
        if not stem.startswith(prefix):
            continue
        ts_part = stem[len(prefix):]
        if TS_PATTERN.match(ts_part):
            files.append(f)
    return sorted(files)


def find_latest(type_dir: Path, resource_id: str, ext: str) -> Path | None:
    """Return the most recent backup file for *resource_id*, or None."""
    files = find_files_for_id(type_dir, resource_id, ext)
    return files[-1] if files else None


def prune(type_dir: Path, resource_id: str, ext: str, keep_n: int) -> None:
    """Delete the oldest backup files for *resource_id*, keeping *keep_n*."""
    if keep_n <= 0:
        return
    files = find_files_for_id(type_dir, resource_id, ext)
    for old_file in files[:-keep_n]:
        old_file.unlink()


# ------------------------------------------------------------------
# Resource definitions
# ------------------------------------------------------------------

RESOURCE_DEFS: dict[str, dict] = {
    "quickapps": {
        "list_endpoint": "/devices?interface=quickApp",
        # GET /api/quickApp/export/{id} returns the full .fqa JSON
        "detail_endpoint": "/quickApp/export/{id}",
        # item_endpoint is used for per-item existence checks and updates
        "item_endpoint": "/devices/{id}",
        "id_field": "id",
        "modified_field": "modified",   # Unix timestamp on device record
        "ext": ".fqa",
        "list_key": None,
        "label": "QuickApp",
    },
    "scenes": {
        "list_endpoint": "/scenes",
        "detail_endpoint": "/scenes/{id}",
        "item_endpoint": "/scenes/{id}",
        "id_field": "id",
        "modified_field": "updated",    # Unix timestamp on scene record
        "ext": ".json",
        "list_key": None,
        "label": "Scene",
    },
    "variables": {
        "list_endpoint": "/globalVariables",
        # List already contains full variable data; no separate detail endpoint
        "detail_endpoint": None,
        "item_endpoint": "/globalVariables/{id}",
        "id_field": "name",
        "modified_field": None,
        "ext": ".json",
        "list_key": None,
        "label": "Variable",
    },
    "customevents": {
        "list_endpoint": "/customEvents",
        "detail_endpoint": None,
        "item_endpoint": "/customEvents/{id}",
        "id_field": "name",
        "modified_field": None,
        "ext": ".json",
        "list_key": None,
        "label": "CustomEvent",
    },
    "profiles": {
        "list_endpoint": "/profiles",
        # HC3 returns {"activeProfile": N, "profiles": [...]} for list
        # Fetch each profile individually to get full detail (device actions etc.)
        "detail_endpoint": "/profiles/{id}",
        "item_endpoint": "/profiles/{id}",
        "id_field": "id",
        "modified_field": None,
        "ext": ".json",
        "list_key": "profiles",
        "label": "Profile",
    },
}

RESOURCE_TYPES: list[str] = list(RESOURCE_DEFS.keys())


# ------------------------------------------------------------------
# Core backup logic
# ------------------------------------------------------------------

def backup_type(
    client,
    type_name: str,
    output_dir: Path,
    keep_n: int,
    full: bool = False,
    only_id: str | None = None,
) -> tuple[int, int]:
    """Back up all (or one) resource of *type_name* to *output_dir/{type_name}/*.

    Returns ``(saved, skipped)`` counts.
    """
    defn = RESOURCE_DEFS[type_name]
    type_dir = output_dir / type_name
    type_dir.mkdir(parents=True, exist_ok=True)

    raw = client.get(defn["list_endpoint"])
    items: list[dict] = raw[defn["list_key"]] if defn.get("list_key") else raw

    if only_id is not None:
        items = [it for it in items if str(it[defn["id_field"]]) == str(only_id)]

    saved = skipped = 0

    for item in items:
        resource_id = str(item[defn["id_field"]])
        detail: dict | None = None

        if not full:
            latest = find_latest(type_dir, resource_id, defn["ext"])
            if latest:
                modified_field = defn.get("modified_field")
                if modified_field and item.get(modified_field):
                    # --- Incremental check via timestamp ---
                    hc3_dt = datetime.fromtimestamp(
                        item[modified_field], tz=timezone.utc
                    )
                    latest_dt = parse_timestamp(latest.name)
                    if latest_dt and latest_dt >= hc3_dt:
                        skipped += 1
                        continue
                else:
                    # --- Incremental check via content comparison ---
                    if defn["detail_endpoint"]:
                        detail = client.get(
                            defn["detail_endpoint"].format(id=resource_id)
                        )
                    else:
                        detail = item
                    existing = json.loads(latest.read_text(encoding="utf-8"))
                    if existing == detail:
                        skipped += 1
                        continue

        # Fetch full detail if not already loaded
        if detail is None:
            if defn["detail_endpoint"]:
                detail = client.get(
                    defn["detail_endpoint"].format(id=resource_id)
                )
            else:
                detail = item

        # Determine the timestamp to encode in the filename
        modified_field = defn.get("modified_field")
        if modified_field and item.get(modified_field):
            file_dt = datetime.fromtimestamp(item[modified_field], tz=timezone.utc)
        else:
            file_dt = datetime.now(tz=timezone.utc)

        fname = make_filename(resource_id, file_dt, defn["ext"])
        (type_dir / fname).write_text(
            json.dumps(detail, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        prune(type_dir, resource_id, defn["ext"], keep_n)
        saved += 1

    return saved, skipped


def backup_all(
    client,
    output_dir: Path,
    keep_n: int,
    full: bool = False,
    types: list[str] | None = None,
) -> None:
    """Back up all resource types (or a subset) to *output_dir*."""
    if types is None:
        types = RESOURCE_TYPES
    for type_name in types:
        label = RESOURCE_DEFS[type_name]["label"]
        click.echo(f"Backing up {label}s...")
        try:
            saved, skipped = backup_type(
                client, type_name, output_dir, keep_n, full=full
            )
            click.echo(f"  Saved: {saved},  Skipped (unchanged): {skipped}")
        except Exception as exc:  # noqa: BLE001
            click.echo(f"  Error: {exc}", err=True)
