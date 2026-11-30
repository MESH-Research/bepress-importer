"""The only module that talks to S3: listing an archive and fetching a file.

Credentials are found the usual AWS ways (environment, shared config, SSO,
instance role). A client can be passed in, which is how the tests avoid S3.
"""

from __future__ import annotations

import contextlib
import re
from pathlib import Path

from bepress_importer.archive import ArchiveObject


class S3Unavailable(Exception):
    """S3 could not be reached, or refused: no credentials, no access, no such
    bucket or object, or a network failure."""


def parse_s3_url(url: str) -> tuple[str, str]:
    """("bucket", "key/or/prefix") of an s3:// address."""
    match = re.fullmatch(r"s3://([^/]+)(?:/(.*))?", url, flags=re.DOTALL)
    if match is None:
        raise ValueError(f"{url!r} is not an s3://bucket/key address")
    return match.group(1), match.group(2) or ""


def _client(client):
    """The S3 client to use: the one given, or one built from the caller's
    AWS credentials. boto3 is imported only here, when S3 is really needed."""
    if client is not None:
        return client
    import boto3

    return boto3.client("s3")


def _unavailable(action: str, error: Exception) -> S3Unavailable:
    return S3Unavailable(f"could not {action}: {error}")


def list_objects(url: str, client=None) -> list[ArchiveObject]:
    """Every object under an s3:// prefix."""
    import botocore.exceptions

    bucket, prefix = parse_s3_url(url)
    objects: list[ArchiveObject] = []
    request = {"Bucket": bucket, "Prefix": prefix}
    try:
        client = _client(client)
        while True:
            page = client.list_objects_v2(**request)
            objects += [
                ArchiveObject(item["Key"], item["Size"]) for item in page.get("Contents", [])
            ]
            if not page.get("IsTruncated"):
                return objects
            request["ContinuationToken"] = page["NextContinuationToken"]
    except (botocore.exceptions.BotoCoreError, botocore.exceptions.ClientError) as exc:
        raise _unavailable(f"list {url}", exc) from exc


def download(source: str, destination: Path, client=None) -> None:
    """Fetch one s3:// object to a local path.

    The bytes go to a ".part" file first, so a download that fails or is
    interrupted never leaves a half-written file under the real name.
    """
    import boto3.exceptions
    import botocore.exceptions

    bucket, key = parse_s3_url(source)
    destination = Path(destination)
    part = destination.with_name(destination.name + ".part")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        _client(client).download_file(Bucket=bucket, Key=key, Filename=str(part))
    except (
        botocore.exceptions.BotoCoreError,
        botocore.exceptions.ClientError,
        boto3.exceptions.Boto3Error,
    ) as exc:
        part.unlink(missing_ok=True)
        raise _unavailable(f"download {source}", exc) from exc
    except OSError as exc:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
        raise _unavailable(f"save {source} to {destination}", exc) from exc
    part.replace(destination)
