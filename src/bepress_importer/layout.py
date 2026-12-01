"""Where the files beside a conversion's record files live.

The root of a conversion directory holds record files only, so that every
JSON file in it is one to upload. Logs, replay payloads and receipts each
have a sub-directory. Nothing here creates a directory: whoever writes does.
"""

from __future__ import annotations

from pathlib import Path

LOGS = "logs"
PAYLOADS = "payloads"
RECEIPTS = "receipts"


def logs_dir(output_dir: str | Path) -> Path:
    """Where a conversion directory's logs and report go."""
    return Path(output_dir) / LOGS


def payload_path(metadata_file: str | Path, batch: int | None = None, width: int = 2) -> Path:
    """Where the replay payload of a metadata file (or of one of its batches) goes."""
    metadata_file = Path(metadata_file)
    part = "" if batch is None else f".batch-{batch:0{width}d}"
    return metadata_file.parent / PAYLOADS / f"{metadata_file.stem}{part}.payload.json"


def receipts_path(metadata_file: str | Path) -> Path:
    """Where a metadata file's receipts go unless the operator names a place."""
    metadata_file = Path(metadata_file)
    return metadata_file.parent / RECEIPTS / f"{metadata_file.stem}.receipts.json"
