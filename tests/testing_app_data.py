"""Data files for the tests of the record-checking app.

Everything here is invented. The files are made by executing the app's own
`schema.sql`, the one definition of the data file, so a fixture cannot drift
from what the generator writes.

Run as a script to write the larger demonstration file used when looking at
the pages by hand:

    uv run python tests/testing_app_data.py /tmp/demo/testing.sqlite3
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from pathlib import Path

SCHEMA = (
    Path(__file__).resolve().parent.parent
    / "src"
    / "bepress_importer"
    / "testing_template"
    / "recordcheck"
    / "schema.sql"
)

SERVER = "https://repository.example"

META = {
    "title": "Larkspur import check",
    "manifest": "larkspur",
    "server_url": SERVER,
    "generated_at": "2026-11-30T09:15:00+00:00",
    "per_kind": "3",
    "percent": "10",
    "seed": "larkspur",
    "importer_version": "1.12.2",
}

TITLE = {"pointer": "/metadata/title", "label": "Title"}
CREATORS = {"pointer": "/metadata/creators", "label": "Creators"}
DATE = {"pointer": "/metadata/publication_date", "label": "Publication date"}
DESCRIPTION = {"pointer": "/metadata/description", "label": "Description"}
TYPE = {"pointer": "/metadata/resource_type", "label": "Record type"}
JOURNAL = {"pointer": "/custom_fields/journal:journal", "label": "Journal"}
IDENTIFIERS = {"pointer": "/metadata/identifiers", "label": "Identifiers"}
SUBJECTS = {"pointer": "/metadata/subjects", "label": "Subjects"}
RIGHTS = {"pointer": "/metadata/rights", "label": "Rights"}
PUBLISHER = {"pointer": "/metadata/publisher", "label": "Publisher"}
FILES = {"pointer": "/files", "label": "Files"}
IMPORT_ID = {"pointer": "/metadata/identifiers/import-recid", "label": "Import id"}

SERIES_ROLE = "decides which mapping rules apply"
STATE_ROLE = "decides whether the row is imported"


def fingerprint(source_json: str, imported_json: str) -> str:
    """The fingerprint the schema describes."""
    return hashlib.sha256((source_json + imported_json).encode("utf-8")).hexdigest()[:16]


def cell(column, letter, value, targets=(), role=None, withheld=False) -> dict:
    """One filled cell of a row."""
    return {
        "column": column,
        "letter": letter,
        "value": "" if withheld else value,
        "targets": list(targets),
        "role": role,
        "withheld": withheld,
    }


def field(target, values, columns=()) -> dict:
    """One labelled field of an imported record.

    A value is text, or a (text, url) pair.
    """
    made = []
    for value in values:
        text, url = value if isinstance(value, tuple) else (value, None)
        made.append({"text": text, "url": url})
    return {
        "pointer": target["pointer"],
        "label": target["label"],
        "values": made,
        "columns": list(columns),
    }


def file_entry(server_id, name, size, mimetype, kind) -> dict:
    return {
        "name": name,
        "size": size,
        "mimetype": mimetype,
        "url": f"{SERVER}/records/{server_id}/files/{name}",
        "kind": kind,
    }


def collection(slug, name, position, *, parent=None, workbook=None, **counts) -> dict:
    return {
        "slug": slug,
        "name": name,
        "parent_slug": parent,
        "position": position,
        "workbook": workbook,
        "server_url": f"{SERVER}/collections/{slug}",
        "rows_read": counts.get("rows_read", 0),
        "rows_kept": counts.get("rows_kept", 0),
        "server_records": counts.get("server_records", 0),
        "matched": counts.get("matched", 0),
        "sampled": counts.get("sampled"),
    }


def record(
    slug,
    source_id,
    *,
    title,
    series,
    resource_type="textDocument-journalArticle",
    label="Journal article",
    row_number=2,
    workbook="faculty.xlsx",
    sheet="Sheet1",
    cells=None,
    fields=None,
    files=None,
    files_note="",
    files_columns=None,
) -> dict:
    """A sampled record: its row and what the server holds."""
    server_id = f"{slug[-3:]}{source_id}-x9k2m"
    if cells is None:
        cells = [
            cell("title", "A", title, [TITLE]),
            cell("publication", "C", series, role=SERIES_ROLE),
            cell("context_key", "F", source_id, [IMPORT_ID]),
        ]
    if fields is None:
        fields = [
            field(TITLE, [title], ["title"]),
            field(TYPE, [label], ["document_type"]),
            field(IMPORT_ID, [source_id], ["context_key"]),
        ]
    imported = {"fields": fields, "files": files or [], "files_note": files_note}
    if files_columns is not None:
        imported["files_columns"] = list(files_columns)
    return {
        "key": f"{slug}:{source_id}",
        "collection_slug": slug,
        "series": series,
        "resource_type": resource_type,
        "resource_type_label": label,
        "title": title,
        "source_id": source_id,
        "workbook": workbook,
        "sheet": sheet,
        "row_number": row_number,
        "server_id": server_id,
        "server_url": f"{SERVER}/records/{server_id}",
        "source": cells,
        "imported": imported,
    }


def unmatched_row(slug, kind, **values) -> dict:
    return {
        "collection_slug": slug,
        "kind": kind,
        "source_id": values.get("source_id"),
        "sheet": values.get("sheet"),
        "row_number": values.get("row_number"),
        "server_id": values.get("server_id"),
        "server_url": values.get("server_url"),
        "title": values.get("title"),
    }


def build_data_file(path, *, collections, records, unmatched=(), meta=None) -> Path:
    """Write a data file at `path`, replacing any that is there.

    Records get their id and position from their order in `records`,
    counting from 1. A collection's `sampled` count is taken from the records
    unless it was given.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(path)
    try:
        conn.executescript(SCHEMA.read_text(encoding="utf-8"))
        conn.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            list((META if meta is None else meta).items()),
        )
        for item in collections:
            sampled = item["sampled"]
            if sampled is None:
                sampled = sum(1 for r in records if r["collection_slug"] == item["slug"])
            conn.execute(
                "INSERT INTO collections (slug, name, parent_slug, position, workbook,"
                " server_url, rows_read, rows_kept, server_records, matched, sampled)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    item["slug"],
                    item["name"],
                    item["parent_slug"],
                    item["position"],
                    item["workbook"],
                    item["server_url"],
                    item["rows_read"],
                    item["rows_kept"],
                    item["server_records"],
                    item["matched"],
                    sampled,
                ),
            )
        for position, item in enumerate(records, start=1):
            source_json = json.dumps(item["source"], ensure_ascii=False)
            imported_json = json.dumps(item["imported"], ensure_ascii=False)
            conn.execute(
                "INSERT INTO records (id, key, collection_slug, series, resource_type,"
                " resource_type_label, title, source_id, workbook, sheet, row_number,"
                " server_id, server_url, position, source_json, imported_json, fingerprint)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    position,
                    item["key"],
                    item["collection_slug"],
                    item["series"],
                    item["resource_type"],
                    item["resource_type_label"],
                    item["title"],
                    item["source_id"],
                    item["workbook"],
                    item["sheet"],
                    item["row_number"],
                    item["server_id"],
                    item["server_url"],
                    position,
                    source_json,
                    imported_json,
                    fingerprint(source_json, imported_json),
                ),
            )
        for item in unmatched:
            conn.execute(
                "INSERT INTO unmatched (collection_slug, kind, source_id, sheet, row_number,"
                " server_id, server_url, title) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    item["collection_slug"],
                    item["kind"],
                    item["source_id"],
                    item["sheet"],
                    item["row_number"],
                    item["server_id"],
                    item["server_url"],
                    item["title"],
                ),
            )
        conn.commit()
    finally:
        conn.close()
    return path


# --- a small file: three collections under a parent, seven records -----------

PARENT = "larkspur"
FACULTY = "larkspur-faculty"
THESES = "larkspur-theses"
PRESS = "larkspur-press"

RICH_KEY = f"{FACULTY}:7001"


def small_collections() -> list[dict]:
    return [
        collection(PARENT, "Larkspur College", 0),
        collection(
            FACULTY,
            "Faculty and staff scholarship",
            1,
            parent=PARENT,
            workbook="faculty.xlsx",
            rows_read=62,
            rows_kept=57,
            server_records=58,
            matched=56,
        ),
        collection(
            THESES,
            "Theses and dissertations",
            2,
            parent=PARENT,
            workbook="theses.xlsx",
            rows_read=23,
            rows_kept=23,
            server_records=23,
            matched=23,
        ),
        collection(
            PRESS,
            "Larkspur College Press",
            3,
            parent=PARENT,
            workbook="press.xlsx",
            rows_read=9,
            rows_kept=8,
            server_records=8,
            matched=8,
        ),
    ]


def rich_record() -> dict:
    """A record that uses every part of the two JSON shapes."""
    server_id = "lty7001-x9k2m"
    cells = [
        cell("title", "A", "Tidal marsh birds of the northern estuary", [TITLE]),
        cell("author1_fname", "B", "Ottoline", [CREATORS]),
        cell("author1_lname", "C", "Quillfeather", [CREATORS]),
        cell("author1_email", "D", "", [], withheld=True),
        cell("publication_date", "E", "2019-04-01", [DATE]),
        cell(
            "abstract", "G", "<b>Counts</b> of rails & sparrows over nine seasons.", [DESCRIPTION]
        ),
        cell("publication", "H", "fac_journ", role=SERIES_ROLE),
        cell("document_type", "J", "article", [TYPE]),
        cell("source_publication", "K", "Journal of Estuarine Ornithology", [JOURNAL]),
        cell("fulltext_url", "M", "https://archive.example/marsh/birds.pdf", [FILES]),
        cell("submitted_by", "P", "A. Clerk"),
        cell("context_key", "VM", "7001", [IMPORT_ID]),
    ]
    fields = [
        field(TITLE, ["Tidal marsh birds of the northern estuary"], ["title"]),
        field(TYPE, ["Journal article"], ["document_type"]),
        field(
            CREATORS,
            [
                (
                    "Quillfeather, Ottoline — Author — Larkspur College",
                    "https://orcid.example/0000-0001",
                )
            ],
            ["author1_fname", "author1_lname", "author1_institution"],
        ),
        field(DATE, ["2019-04-01"], ["publication_date"]),
        field(
            DESCRIPTION,
            ["<b>Counts</b> of rails & sparrows over nine seasons."],
            ["abstract"],
        ),
        field(
            JOURNAL,
            ["Title: Journal of Estuarine Ornithology", "Volume: 12"],
            ["source_publication", "volnum"],
        ),
        field(RIGHTS, ["Creative Commons Attribution 4.0 International"], []),
        field(IMPORT_ID, ["7001"], ["context_key"]),
    ]
    files = [
        file_entry(server_id, "birds.pdf", 2_411_520, "application/pdf", "document"),
        file_entry(server_id, "marsh-at-dawn.jpg", 380_112, "image/jpeg", "image"),
        file_entry(server_id, "rail-call.mp3", 1_048_576, "audio/mpeg", "audio"),
        file_entry(server_id, "transect-walk.mp4", 52_428_800, "video/mp4", "video"),
    ]
    made = record(
        FACULTY,
        "7001",
        title="Tidal marsh birds of the northern estuary",
        series="fac_journ",
        row_number=14,
        cells=cells,
        fields=fields,
        files=files,
        files_columns=["fulltext_url"],
    )
    return made


def small_records() -> list[dict]:
    return [
        rich_record(),
        record(FACULTY, "7002", title="Lichens on slate roofs", series="fac_journ", row_number=15),
        record(
            FACULTY,
            "7003",
            title="A field guide to hedgerows",
            series="fac_books",
            resource_type="textDocument-book",
            label="Book",
            row_number=31,
        ),
        record(
            FACULTY,
            "7004",
            title="Counting moths by lamplight",
            series="fac_conf",
            resource_type="presentation-conferencePaper",
            label="Conference paper",
            row_number=48,
        ),
        record(
            THESES,
            "8001",
            title="Water meadows and their keepers",
            series="masters_theses",
            resource_type="textDocument-thesis",
            label="Thesis",
            row_number=3,
            workbook="theses.xlsx",
            files_note="The files of this record are restricted: the links need a login.",
        ),
        record(
            THESES,
            "8002",
            title="Bell-ringing in three parishes",
            series="masters_theses",
            resource_type="textDocument-thesis",
            label="Thesis",
            row_number=9,
            workbook="theses.xlsx",
        ),
        record(
            PRESS,
            "9001",
            title="The Larkspur almanack",
            series="press_books",
            resource_type="textDocument-book",
            label="Book",
            row_number=2,
            workbook="press.xlsx",
        ),
    ]


def small_unmatched() -> list[dict]:
    return [
        unmatched_row(
            FACULTY,
            "row-without-record",
            source_id="7099",
            sheet="Sheet1",
            row_number=61,
            title="An essay that never arrived",
        ),
        unmatched_row(
            FACULTY,
            "record-without-row",
            server_id="zz999-qq111",
            server_url=f"{SERVER}/records/zz999-qq111",
            title="A record nobody asked for",
        ),
    ]


def small_data_file(path, *, records=None, meta=None) -> Path:
    """The small file; pass `records` to stand in for a regenerated one."""
    return build_data_file(
        path,
        collections=small_collections(),
        records=small_records() if records is None else records,
        unmatched=small_unmatched(),
        meta=meta,
    )


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data/testing.sqlite3")
    print(small_data_file(target))
