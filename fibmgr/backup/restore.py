"""Restore logic for HC3 resources.

Restore strategy
----------------
For each backed-up resource ID the latest version of its file is used.

* **Resource exists on HC3** (matched by ID):
    - Default: prompt the user whether to overwrite.
    - ``--force``: silently overwrite without prompting.

* **Resource is missing from HC3**:
    - Default: prompt the user whether to create a new one.
    - ``--create-missing``: silently create (HC3 assigns a new ID).

QuickApp restore details
------------------------
* Existing QA  → ``PUT /api/quickApp/{id}/files`` restores all Lua source files
  in-place, preserving the device ID, room, name and all other properties.
* Missing QA   → ``POST /api/quickApp/import`` with the base64-encoded .fqa JSON;
  HC3 creates a brand-new device with a new ID.
"""

from __future__ import annotations

import json
from pathlib import Path

import click

from .backup import RESOURCE_DEFS, RESOURCE_TYPES, TS_PATTERN, find_latest


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _get_all_ids_in_dir(type_dir: Path, ext: str) -> list[str]:
    """Return all unique resource IDs represented in *type_dir*, sorted."""
    ids: set[str] = set()
    if not type_dir.exists():
        return []
    for f in type_dir.iterdir():
        if f.suffix != ext:
            continue
        stem = f.stem
        prefix, _, ts = stem.rpartition("_")
        if TS_PATTERN.match(ts) and prefix:
            ids.add(prefix)
    return sorted(ids)


# ------------------------------------------------------------------
# QuickApp-specific restore helpers
# ------------------------------------------------------------------

def _is_encrypted_fqa(fqa: dict) -> bool:
    """Return True if fqa contains encrypted file content (encodedFiles payload)."""
    for f in fqa.get("files", []):
        content = f.get("content", "")
        if isinstance(content, str) and '"encodedFiles"' in content:
            return True
    return False


# Properties from initialProperties that are safe to restore via updateProperty.
# Order matters: set uiView-related props before files are pushed.
_QA_PROPERTIES = [
    "userDescription",
    "quickAppVariables",
    "uiCallbacks",
    "useUiView",
    "uiView",
    "viewLayout",
]

# Interfaces that are always present on a QA and must not be touched.
_SYSTEM_INTERFACES = {"quickApp", "quickAppChild"}


def _restore_quickapp_existing(client, rid: str, fqa: dict) -> None:
    """Restore files, properties and interfaces of an existing plain QuickApp.

    Steps:
    1. PUT /quickApp/{id}/files     — Lua source files
    2. POST /plugins/updateProperty — each property present in the .fqa
    3. POST /plugins/interfaces     — sync interfaces (add/delete as needed)
    """
    device_id = int(rid)

    # 1. Restore Lua files
    files = fqa.get("files", [])
    if not files:
        click.echo(f"  Warning: no files in backup for QuickApp {rid}")
    else:
        client.put(f"/quickApp/{rid}/files", files)

    # 2. Restore properties
    initial_props = fqa.get("initialProperties", {})
    for prop in _QA_PROPERTIES:
        if prop not in initial_props:
            continue
        try:
            client.post("/plugins/updateProperty", {
                "deviceId": device_id,
                "propertyName": prop,
                "value": initial_props[prop],
            })
        except Exception as exc:  # noqa: BLE001
            click.echo(f"  Warning: could not restore property {prop}: {exc}", err=True)

    # 3. Sync interfaces
    try:
        device = client.get(f"/devices/{rid}")
        current_interfaces = set(device.get("interfaces", [])) - _SYSTEM_INTERFACES
        desired_interfaces = set(fqa.get("initialInterfaces", []))

        to_add = desired_interfaces - current_interfaces
        to_delete = current_interfaces - desired_interfaces

        if to_add:
            client.post("/plugins/interfaces", {
                "action": "add",
                "deviceId": device_id,
                "interfaces": sorted(to_add),
            })
        if to_delete:
            client.post("/plugins/interfaces", {
                "action": "delete",
                "deviceId": device_id,
                "interfaces": sorted(to_delete),
            })
    except Exception as exc:  # noqa: BLE001
        click.echo(f"  Warning: could not sync interfaces: {exc}", err=True)


def _create_quickapp_from_fqa(client, rid: str, fqa: dict) -> str:
    """Import a QuickApp by POSTing the .fqa JSON directly to /quickApp.

    Returns the new device ID assigned by HC3.
    """
    result = client.post("/quickApp", fqa)
    return str(result.get("id", "?") if result else "?")


# ------------------------------------------------------------------
# Scene-specific restore helpers
# ------------------------------------------------------------------

# Fields sent to PUT /scenes/{id} or POST /scenes.
# Server-managed fields (id, isRunning, started, created, updated) are excluded.
_SCENE_WRITABLE_FIELDS = [
    "name", "description", "type", "roomId", "mode", "maxRunningInstances",
    "icon", "iconExtension", "hidden", "protectedByPin", "stopOnAlarm",
    "restart", "enabled", "content", "categories", "sortOrder",
]


def _scene_payload(scene: dict) -> dict:
    """Return only the writable fields from a scene backup."""
    return {k: v for k, v in scene.items() if k in _SCENE_WRITABLE_FIELDS}


def _restore_scene_existing(client, rid: str, scene: dict) -> None:
    """Restore an existing scene via PUT /scenes/{id} (writable fields only)."""
    client.put(f"/scenes/{rid}", _scene_payload(scene))


def _create_scene(client, scene: dict) -> str:
    """Create a new scene via POST /scenes. Returns the new ID."""
    result = client.post("/scenes", _scene_payload(scene))
    return str(result.get("id", "?") if result else "?")


# ------------------------------------------------------------------
# Variable-specific restore helpers
# ------------------------------------------------------------------

_VARIABLE_SERVER_FIELDS = {"created", "modified"}


def _variable_payload(var: dict) -> dict:
    return {k: v for k, v in var.items() if k not in _VARIABLE_SERVER_FIELDS}


# ------------------------------------------------------------------
# Profile-specific restore helpers
# ------------------------------------------------------------------

_PROFILE_WRITABLE_FIELDS = {"name", "iconId", "devices", "scenes", "climateZones", "partitions"}


def _profile_payload(profile: dict) -> dict:
    return {k: v for k, v in profile.items() if k in _PROFILE_WRITABLE_FIELDS}


# ------------------------------------------------------------------
# Per-type restore dispatch
# ------------------------------------------------------------------

def _restore_one(
    client,
    type_name: str,
    defn: dict,
    rid: str,
    data: dict,
    force: bool,
    create_missing: bool,
) -> str:
    """Restore a single resource. Returns 'updated', 'created', or 'skipped'."""
    check_path = defn["item_endpoint"].format(id=rid)
    encrypted = type_name == "quickapps" and _is_encrypted_fqa(data)

    if client.exists(check_path):
        # Encrypted QAs cannot have their files PUT back.
        if encrypted:
            if not create_missing and not click.confirm(
                f"  QuickApp {rid} is encrypted — cannot overwrite in place."
                " Import a new copy (will receive a new ID)?",
                default=False,
            ):
                return "skipped"
            new_id = _create_quickapp_from_fqa(client, rid, data)
            click.echo(
                f"  Created QuickApp (encrypted copy; backup ID: {rid} → new ID: {new_id})"
            )
            return "created"

        # Resource exists on HC3 → update in place
        if not force and not click.confirm(
            f"  {defn['label']} {rid} already exists on HC3. Overwrite?",
            default=False,
        ):
            return "skipped"

        if type_name == "quickapps":
            _restore_quickapp_existing(client, rid, data)
        elif type_name == "scenes":
            _restore_scene_existing(client, rid, data)
        elif type_name == "variables":
            client.put(f"/globalVariables/{rid}", _variable_payload(data))
        elif type_name == "customevents":
            client.put(f"/customEvents/{rid}", data)
        elif type_name == "profiles":
            client.put(f"/profiles/{rid}", _profile_payload(data))
        else:
            put_path = defn["item_endpoint"].format(id=rid)
            client.put(put_path, data)
        click.echo(f"  Updated {defn['label']} {rid}")
        return "updated"

    else:
        # Resource missing from HC3 → create new
        if not create_missing and not click.confirm(
            f"  {defn['label']} {rid} not found on HC3."
            " Create new (will receive a new ID)?",
            default=False,
        ):
            return "skipped"

        if type_name == "quickapps":
            new_id = _create_quickapp_from_fqa(client, rid, data)
        elif type_name == "scenes":
            new_id = _create_scene(client, data)
        elif type_name == "variables":
            client.post("/globalVariables", _variable_payload(data))
            new_id = data["name"]   # variables are keyed by name, not a numeric ID
        elif type_name == "customevents":
            client.post("/customEvents", data)
            new_id = data["name"]
        elif type_name == "profiles":
            result = client.post("/profiles", _profile_payload(data))
            new_id = str(result.get("id", "?") if result else "?")
        else:
            result = client.post(defn["list_endpoint"], data)
            new_id = str(result.get(defn["id_field"], "?") if result else "?")

        click.echo(
            f"  Created {defn['label']} (backup ID: {rid} → new ID: {new_id})"
        )
        return "created"


# ------------------------------------------------------------------
# Public API
# ------------------------------------------------------------------

def restore_type(
    client,
    type_name: str,
    input_dir: Path,
    resource_id: str | None = None,
    force: bool = False,
    create_missing: bool = False,
) -> tuple[int, int, int]:
    """Restore resources of *type_name* from *input_dir/{type_name}/*.

    Returns ``(updated, created, skipped)`` counts.
    """
    defn = RESOURCE_DEFS[type_name]
    type_dir = input_dir / type_name
    ext = defn["ext"]

    ids = [str(resource_id)] if resource_id else _get_all_ids_in_dir(type_dir, ext)
    if not ids:
        click.echo(f"  No backed-up {defn['label']}s found in {type_dir}")
        return 0, 0, 0

    updated = created = skipped = 0

    for rid in ids:
        latest = find_latest(type_dir, rid, ext)
        if not latest:
            click.echo(
                f"  Warning: no backup file found for {defn['label']} {rid}",
                err=True,
            )
            skipped += 1
            continue

        data = json.loads(latest.read_text(encoding="utf-8"))

        try:
            outcome = _restore_one(
                client, type_name, defn, rid, data, force, create_missing
            )
        except Exception as exc:  # noqa: BLE001
            click.echo(f"  Error restoring {defn['label']} {rid}: {exc}", err=True)
            skipped += 1
            continue

        if outcome == "updated":
            updated += 1
        elif outcome == "created":
            created += 1
        else:
            skipped += 1

    return updated, created, skipped


def restore_all(
    client,
    input_dir: Path,
    force: bool = False,
    create_missing: bool = False,
    types: list[str] | None = None,
    resource_id: str | None = None,
) -> None:
    """Restore all resource types (or a subset) from *input_dir*."""
    if types is None:
        types = RESOURCE_TYPES
    for type_name in types:
        label = RESOURCE_DEFS[type_name]["label"]
        click.echo(f"Restoring {label}s...")
        try:
            updated, created, skipped = restore_type(
                client,
                type_name,
                input_dir,
                resource_id=resource_id,
                force=force,
                create_missing=create_missing,
            )
            click.echo(
                f"  Updated: {updated},  Created: {created},  Skipped: {skipped}"
            )
        except Exception as exc:  # noqa: BLE001
            click.echo(f"  Error: {exc}", err=True)
