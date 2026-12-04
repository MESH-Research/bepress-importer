"""Data files for the tests of the record-checking app.

Everything here is invented. The files are made by executing the app's own
`schema.sql`, the one definition of the data file, so a fixture cannot drift
from what the generator writes.

Run as a script to write the larger demonstration file used when looking at
the pages by hand, with some sign-offs if a second path is given, and with
its files linked under another address if a third is:

    uv run python tests/testing_app_data.py /tmp/demo/testing.sqlite3 \
        /tmp/demo/signoffs.sqlite3 http://127.0.0.1:8766
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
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


# --- a record with parts of its JSON left out -------------------------------------

SPARSE = "sparse"


def sparse_record() -> dict:
    """A record whose cells, fields and files say less than the schema
    describes: keys left out, and null where a list is expected."""
    server_id = "rse1-x9k2m"
    cells = [
        {"column": "title", "letter": "A", "value": "A sparse record", "targets": None},
        {"column": "notes", "letter": "B", "value": "kept by hand"},
        {
            "column": "publication_date",
            "letter": "C",
            "value": "1999",
            "targets": [{"pointer": DATE["pointer"]}],
        },
    ]
    fields = [
        {"pointer": TITLE["pointer"], "label": "Title"},
        {"pointer": DATE["pointer"], "values": [{"text": "1999"}], "columns": None},
        {"pointer": SUBJECTS["pointer"], "label": None, "values": None, "columns": ["keywords"]},
    ]
    files = [
        {**file_entry(server_id, "no-type.bin", 5000, "", "other")},
        {**file_entry(server_id, "no-size.bin", None, "application/octet-stream", "other")},
        {"name": "bare.bin"},
    ]
    return record(
        SPARSE,
        "1",
        title="A sparse record",
        series="odds",
        cells=cells,
        fields=fields,
        files=files,
    )


def sparse_data_file(path) -> Path:
    return build_data_file(
        path,
        collections=[collection(SPARSE, "Odds and ends", 0, workbook="odds.xlsx")],
        records=[sparse_record()],
    )


# --- a file that is there and cannot be used ------------------------------------

UNUSABLE = (
    "not-a-database",
    "empty",
    "another-schema",
    "unreadable",
    "in-an-unreadable-directory",
)


def permissions_are_not_enforced(how: str) -> bool:
    """Whether this user reads files whatever their permissions say (root
    does), so that the two unreadable kinds cannot be made."""
    return how in ("unreadable", "in-an-unreadable-directory") and os.geteuid() == 0


@contextmanager
def unusable_data_file(path, how: str) -> Iterator[Path]:
    """A data file at `path` that exists and cannot be read as one, in one of
    the ways in `UNUSABLE`. Permissions are put back afterwards."""
    path = small_data_file(path)
    locked: Path | None = None
    if how == "not-a-database":
        path.write_text("Notes for Tuesday: ask about the almanack.\n" * 40, encoding="utf-8")
    elif how == "empty":
        path.write_bytes(b"")
    elif how == "another-schema":
        path.unlink()
        conn = sqlite3.connect(path)
        try:
            conn.executescript(
                "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                "INSERT INTO meta VALUES ('title', 'Something else altogether');"
                "CREATE TABLE records (id INTEGER PRIMARY KEY, name TEXT);"
            )
        finally:
            conn.close()
    elif how == "unreadable":
        locked = path
    elif how == "in-an-unreadable-directory":
        locked = path.parent
    else:
        raise ValueError(how)
    before = locked.stat().st_mode if locked else None
    if locked:
        locked.chmod(0)
    try:
        yield path
    finally:
        if locked:
            locked.chmod(before)


# --- a larger file, for looking at the pages by hand ------------------------------

STUDENT = "larkspur-student"

_SUBJECTS = [
    "Tidal marshes",
    "Slate roofs",
    "Hedgerows",
    "Moths",
    "Water meadows",
    "Bell-ringing",
    "Drystone walls",
    "Chalk streams",
    "Coppiced woodland",
    "Parish boundaries",
    "Lichens",
    "Salt pans",
    "Orchards",
    "Canal locks",
    "Weather diaries",
    "Field names",
]
_ANGLES = [
    "a survey of {} in the northern estuary",
    "{} and the people who keep them",
    "counting {} over nine seasons",
    "what the parish records say about {}",
    "{}: a comparison of three valleys",
    "notes towards a history of {}",
    "{} after the enclosure, with maps and a gazetteer of every site visited",
]
_PEOPLE = [
    ("Ottoline", "Quillfeather"),
    ("Barnaby", "Thistlewood"),
    ("Marguerite", "Ashdown"),
    ("Caspian", "Wetherby"),
    ("Philippa", "Larkin-Rhodes"),
    ("Ignatius", "Fennimore"),
]

LONG_ABSTRACT = (
    "This paper reports nine seasons of counts of rails, sparrows and wrens on the tidal "
    "marshes of the northern estuary, made on foot along fixed transects at dawn. "
    "Counts were made by the same two observers throughout, and are set beside the tide "
    "tables and the weather diary kept at the field station. We find that the number of "
    "singing males follows the height of the spring tides in the weeks before nesting far "
    "more closely than it follows temperature or rainfall, and that the effect is strongest "
    "on the lower marsh, where a single high tide can take every nest.\n\n"
    "The second half of the paper compares our counts with those made on the same marshes "
    "in the 1950s by the Larkspur Field Club, whose notebooks survive in the college "
    "archive. Allowing for the differences in method, the lower marsh holds about a third "
    "of the birds it held then, and the upper marsh rather more. We discuss what this means "
    "for the management of the sea wall, and give the full counts in an appendix so that "
    "others may check our arithmetic. See also https://archive.example/field-club/notebooks "
    "for the scanned notebooks."
)


def _title(number: int) -> str:
    subject = _SUBJECTS[number % len(_SUBJECTS)]
    text = _ANGLES[(number * 5 + number // 3) % len(_ANGLES)].format(subject.lower())
    return text[0].upper() + text[1:]


def _plain_record(slug, source_id, number, series, resource_type, label, workbook, row_number):
    title = _title(number)
    first, last = _PEOPLE[number % len(_PEOPLE)]
    year = str(1998 + number % 27)
    cells = [
        cell("title", "A", title, [TITLE]),
        cell("author1_fname", "B", first, [CREATORS]),
        cell("author1_lname", "C", last, [CREATORS]),
        cell("publication_date", "E", f"{year}-01-01", [DATE]),
        cell("publication", "H", series, role=SERIES_ROLE),
        cell("document_type", "J", label.lower(), [TYPE]),
        cell("state", "L", "published", role=STATE_ROLE),
        cell("submitted_by", "P", "A. Clerk"),
        cell("context_key", "VM", source_id, [IMPORT_ID]),
    ]
    fields = [
        field(TITLE, [title], ["title"]),
        field(TYPE, [label], ["document_type"]),
        field(
            CREATORS,
            [f"{last}, {first} — Author — Larkspur College"],
            ["author1_fname", "author1_mname", "author1_lname", "author1_institution"],
        ),
        field(DATE, [year], ["publication_date"]),
        field(PUBLISHER, ["Larkspur College"], []),
        field(IMPORT_ID, [source_id], ["context_key"]),
    ]
    return record(
        slug,
        source_id,
        title=title,
        series=series,
        resource_type=resource_type,
        label=label,
        row_number=row_number,
        workbook=workbook,
        cells=cells,
        fields=fields,
    )


def demo_rich_record(server=SERVER) -> dict:
    """Fifteen filled cells, a long abstract, files of every kind."""
    server_id = "lty7001-x9k2m"
    title = "Tidal marsh birds of the northern estuary: nine seasons of counts on foot"
    files_base = f"{server}/records/{server_id}/files"
    cells = [
        cell("title", "A", title, [TITLE]),
        cell("author1_fname", "B", "Ottoline", [CREATORS]),
        cell("author1_lname", "C", "Quillfeather", [CREATORS]),
        cell("author1_email", "D", "", [], withheld=True),
        cell("author1_institution", "E", "Larkspur College", [CREATORS]),
        cell("author2_fname", "G", "Barnaby", [CREATORS]),
        cell("author2_lname", "H", "Thistlewood", [CREATORS]),
        cell("publication_date", "M", "2019-04-01", [DATE]),
        cell("abstract", "N", LONG_ABSTRACT, [DESCRIPTION]),
        cell("keywords", "O", "rails; sparrows; tides; salt marsh", [SUBJECTS]),
        cell("publication", "Q", "fac_journ", role=SERIES_ROLE),
        cell("document_type", "R", "article", [TYPE]),
        cell("source_publication", "S", "Journal of Estuarine Ornithology", [JOURNAL]),
        cell("volnum", "T", "12", [JOURNAL]),
        cell("doi", "U", "10.5555/jeo.2019.0412", [IDENTIFIERS]),
        cell("fulltext_url", "W", f"{files_base}/birds.pdf", [FILES]),
        cell("state", "X", "published", role=STATE_ROLE),
        cell("submitted_by", "AB", "A. Clerk"),
        cell("comments", "AC", "<p>Checked against the <i>print</i> issue & the PDF.</p>"),
        cell("context_key", "VM", "7001", [IMPORT_ID]),
    ]
    fields = [
        field(TITLE, [title], ["title"]),
        field(TYPE, ["Journal article"], ["document_type"]),
        field(
            CREATORS,
            [
                (
                    "Quillfeather, Ottoline — Author — Larkspur College",
                    "https://orcid.example/0000-0001",
                ),
                "Thistlewood, Barnaby — Author",
            ],
            [
                "author1_fname",
                "author1_mname",
                "author1_lname",
                "author1_institution",
                "author2_fname",
                "author2_mname",
                "author2_lname",
                "author2_institution",
            ],
        ),
        field(DATE, ["2019-04-01"], ["publication_date"]),
        field(PUBLISHER, ["Larkspur College"], []),
        field(DESCRIPTION, [LONG_ABSTRACT], ["abstract"]),
        field(
            IDENTIFIERS,
            [("doi: 10.5555/jeo.2019.0412", "https://doi.example/10.5555/jeo.2019.0412")],
            ["doi"],
        ),
        field(RIGHTS, ["Creative Commons Attribution 4.0 International"], ["distribution_license"]),
        field(
            JOURNAL,
            ["Title: Journal of Estuarine Ornithology", "Volume: 12", "Pages: 41–67"],
            ["source_publication", "volnum", "issnum", "fpage", "lpage"],
        ),
        field(IMPORT_ID, ["7001"], ["context_key"]),
    ]
    files = [
        {
            "name": "birds.pdf",
            "size": 2_411_520,
            "mimetype": "application/pdf",
            "url": f"{files_base}/birds.pdf",
            "kind": "document",
        },
        {
            "name": "marsh-at-dawn.png",
            "size": 380_112,
            "mimetype": "image/png",
            "url": f"{files_base}/marsh-at-dawn.png",
            "kind": "image",
        },
        {
            "name": "rail-call.mp3",
            "size": 1_048_576,
            "mimetype": "audio/mpeg",
            "url": f"{files_base}/rail-call.mp3",
            "kind": "audio",
        },
        {
            "name": "transect-walk.mp4",
            "size": 52_428_800,
            "mimetype": "video/mp4",
            "url": f"{files_base}/transect-walk.mp4",
            "kind": "video",
        },
    ]
    made = record(
        FACULTY,
        "7001",
        title=title,
        series="fac_journ",
        row_number=14,
        cells=cells,
        fields=fields,
        files=files,
        files_columns=["fulltext_url"],
    )
    made["server_id"] = server_id
    made["server_url"] = f"{server}/records/{server_id}"
    return made


def demo_records(server=SERVER) -> list[dict]:
    records = [demo_rich_record(server)]
    number = 1
    plan = [
        (
            FACULTY,
            "faculty.xlsx",
            "fac_journ",
            "textDocument-journalArticle",
            "Journal article",
            31,
        ),
        (FACULTY, "faculty.xlsx", "fac_journ", "textDocument-review", "Review", 3),
        (FACULTY, "faculty.xlsx", "fac_books", "textDocument-book", "Book", 5),
        (
            FACULTY,
            "faculty.xlsx",
            "fac_conf",
            "presentation-conferencePaper",
            "Conference paper",
            6,
        ),
        (THESES, "theses.xlsx", "masters_theses", "textDocument-thesis", "Thesis", 6),
        (THESES, "theses.xlsx", "honors_theses", "textDocument-thesis", "Thesis", 4),
        (STUDENT, "student.xlsx", "student_posters", "presentation-poster", "Poster", 4),
        (STUDENT, "student.xlsx", "student_films", "audiovisual-video", "Video", 3),
        (PRESS, "press.xlsx", "press_books", "textDocument-book", "Book", 4),
    ]
    for slug, workbook, series, resource_type, label, how_many in plan:
        for _ in range(how_many):
            number += 1
            made = _plain_record(
                slug,
                str(7000 + number),
                number,
                series,
                resource_type,
                label,
                workbook,
                row_number=2 + number * 7 % 613,
            )
            if slug == THESES and series == "masters_theses" and number % 3 == 0:
                made["imported"]["files"] = [
                    file_entry(
                        made["server_id"], "thesis.pdf", 4_812_330, "application/pdf", "document"
                    )
                ]
                made["imported"]["files_note"] = (
                    "The files of this record are restricted. Their links work only for"
                    " someone who is logged in to the server and may see them."
                )
            records.append(made)
    return records


def demo_data_file(path, *, server=SERVER) -> Path:
    """About seventy records in four collections under a parent."""
    records = demo_records(server)
    counts = {
        FACULTY: (3055, 2980, 2981, 2979),
        THESES: (1030, 1030, 1030, 1030),
        STUDENT: (167, 160, 160, 160),
        PRESS: (136, 136, 136, 136),
    }
    names = {
        FACULTY: "Faculty and staff scholarship",
        THESES: "Theses and dissertations",
        STUDENT: "Student scholarship",
        PRESS: "Larkspur College Press",
    }
    workbooks = {
        FACULTY: "faculty.xlsx",
        THESES: "theses.xlsx",
        STUDENT: "student.xlsx",
        PRESS: "press.xlsx",
    }
    collections = [collection(PARENT, "Larkspur College", 0)]
    for position, slug in enumerate((FACULTY, THESES, STUDENT, PRESS), start=1):
        rows_read, rows_kept, server_records, matched = counts[slug]
        collections.append(
            collection(
                slug,
                names[slug],
                position,
                parent=PARENT,
                workbook=workbooks[slug],
                rows_read=rows_read,
                rows_kept=rows_kept,
                server_records=server_records,
                matched=matched,
            )
        )
    meta = {**META, "server_url": server}
    return build_data_file(
        path, collections=collections, records=records, unmatched=small_unmatched(), meta=meta
    )


def demo_signoffs(signoffs_path, data_path) -> None:
    """Sign some of the demonstration records, as a few testers would have."""
    from types import SimpleNamespace

    from bepress_importer.testing_template.recordcheck.data import DataFile
    from bepress_importer.testing_template.recordcheck.signoffs import Signoffs

    records = DataFile(data_path).records()
    store = Signoffs(signoffs_path)
    for index, found in enumerate(records):
        if index in (2, 9, 40):
            notes = {
                2: "The second author is missing from the record.",
                9: "Publication date is 2004 in the spreadsheet and 2014 in the record.",
                40: "- the advisor is not on the record\n- the abstract stops half way",
            }
            store.add(found, "JQ" if index == 9 else "MPE", "problem", notes[index])
        elif index == 5:
            # signed before the record was imported again: no longer its fingerprint
            earlier = SimpleNamespace(key=found.key, fingerprint="0" * 16)
            store.add(earlier, "RD", "checked", "Agrees, apart from the capital letters.")
        elif index % 3 == 0 or index < 8:
            store.add(found, ("MPE", "JQ", "RD")[index % 3], "checked")
            if index % 12 == 0:
                store.add(found, "JQ", "checked", "Looked at the PDF as well.")


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data/testing.sqlite3")
    server = sys.argv[3] if len(sys.argv) > 3 else SERVER
    print(demo_data_file(target, server=server))
    if len(sys.argv) > 2:
        demo_signoffs(Path(sys.argv[2]), target)
        print(sys.argv[2])
