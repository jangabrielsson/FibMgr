"""CLI entry point for fibmgr."""

from __future__ import annotations

from pathlib import Path

import click

from . import __version__
from .backup.backup import RESOURCE_DEFS, RESOURCE_TYPES, backup_all, backup_type
from .backup.restore import restore_all, restore_type
from .client import HC3Client
from .config import get_config

ALL_TYPES = ["all"] + RESOURCE_TYPES


# ------------------------------------------------------------------
# Root group
# ------------------------------------------------------------------

@click.group(invoke_without_command=True)
@click.version_option(version=__version__, prog_name="fibmgr")
@click.pass_context
def main(ctx: click.Context) -> None:
    """fibmgr — HC3 HomeCenter manager.

    Run without arguments to open the graphical interface.
    """
    if ctx.invoked_subcommand is None:
        from .gui import run_gui
        run_gui()


# ------------------------------------------------------------------
# backup command
# ------------------------------------------------------------------

@main.command()
@click.option(
    "--output", "-o",
    default="./backups",
    show_default=True,
    type=click.Path(),
    help="Directory to write backup files into.",
)
@click.option(
    "--type", "-t", "resource_type",
    default="all",
    show_default=True,
    type=click.Choice(ALL_TYPES, case_sensitive=False),
    help="Resource type to back up.",
)
@click.option(
    "--id", "-i", "resource_id",
    default=None,
    help="Back up only the resource with this ID (requires --type).",
)
@click.option(
    "--full",
    is_flag=True,
    default=False,
    help="Re-download everything, ignoring incremental checks.",
)
@click.option(
    "--keep", "-k",
    default=None,
    type=int,
    help="Versions to keep per resource (overrides HC3_BACKUP_KEEP, default 5).",
)
def backup(
    output: str,
    resource_type: str,
    resource_id: str | None,
    full: bool,
    keep: int | None,
) -> None:
    """Back up HC3 resources to JSON/FQA files."""
    if resource_id and resource_type == "all":
        raise click.UsageError("--id requires --type to be a specific type, not 'all'.")

    config = get_config()
    client = HC3Client.from_config(config)
    output_dir = Path(output)
    keep_n = keep if keep is not None else config["keep_n"]

    types = RESOURCE_TYPES if resource_type == "all" else [resource_type]

    if resource_id:
        type_name = types[0]
        label = RESOURCE_DEFS[type_name]["label"]
        click.echo(f"Backing up {label} {resource_id}...")
        saved, skipped = backup_type(
            client, type_name, output_dir, keep_n, full=full, only_id=resource_id
        )
        click.echo(f"  Saved: {saved},  Skipped (unchanged): {skipped}")
    else:
        backup_all(client, output_dir, keep_n, full=full, types=types)


# ------------------------------------------------------------------
# restore command
# ------------------------------------------------------------------

@main.command()
@click.option(
    "--input", "-i", "input_dir",
    default="./backups",
    show_default=True,
    type=click.Path(),
    help="Directory containing backup files.",
)
@click.option(
    "--type", "-t", "resource_type",
    default="all",
    show_default=True,
    type=click.Choice(ALL_TYPES, case_sensitive=False),
    help="Resource type to restore.",
)
@click.option(
    "--id", "resource_id",
    default=None,
    help="Restore only the resource with this ID (requires --type).",
)
@click.option(
    "--force", "-f",
    is_flag=True,
    default=False,
    help="Overwrite existing HC3 resources without prompting.",
)
@click.option(
    "--create-missing",
    is_flag=True,
    default=False,
    help="Create resources missing from HC3 without prompting (new ID assigned).",
)
def restore(
    input_dir: str,
    resource_type: str,
    resource_id: str | None,
    force: bool,
    create_missing: bool,
) -> None:
    """Restore HC3 resources from backup JSON/FQA files."""
    if resource_id and resource_type == "all":
        raise click.UsageError("--id requires --type to be a specific type, not 'all'.")

    config = get_config()
    client = HC3Client.from_config(config)
    input_path = Path(input_dir)

    types = RESOURCE_TYPES if resource_type == "all" else [resource_type]

    restore_all(
        client,
        input_path,
        force=force,
        create_missing=create_missing,
        types=types,
        resource_id=resource_id,
    )
