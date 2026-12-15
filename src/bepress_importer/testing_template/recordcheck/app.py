"""The pages: overview, collections, records, problems, coverage, sign-off."""

from __future__ import annotations

import csv
import io
import os
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

from flask import Flask, Response, abort, g, redirect, render_template, request, url_for
from markupsafe import Markup, escape

from .auth import allowed
from .data import Collection, DataFile, DataFileMissing, DataFileUnusable, Record, neighbours
from .signoffs import (
    CHECKED,
    PROBLEM,
    RECHECK,
    TODO,
    WITHDRAWN,
    SignoffError,
    Signoffs,
    SignoffsUnavailable,
    clean_initials,
)

COOKIE = "initials"
A_YEAR = 60 * 60 * 24 * 365
FILES_POINTER = "/files"
STATUSES = (TODO, RECHECK, CHECKED, PROBLEM)

_ADDRESS = re.compile(r"https?://[^\s<>\"']+")
_TRAILING = ".,;:!?)]}"

EXPORT_COLUMNS = (
    "record_key",
    "collection",
    "series",
    "type",
    "title",
    "row_number",
    "server_url",
    "initials",
    "status",
    "note",
    "created_at",
    "in_date",  # made on the record as the data file now holds it
    "counts",  # decides the record's status: in date, and not replaced, withdrawn or set aside
    # another tester marked the problem as resolved, or removed the check
    "set_aside_by",
    "set_aside_at",
    "set_aside_note",
)


@dataclass(frozen=True)
class Section:
    """Collections shown together: under their parent's name, or under none."""

    heading: Collection | None
    collections: tuple[Collection, ...]


def sections(collections: list[Collection]) -> list[Section]:
    """The collections as they are listed: a parent that holds no records of
    its own is the heading of its children, not a row among them."""
    slugs = {c.slug for c in collections}
    children: dict[str | None, list[Collection]] = {}
    for c in collections:
        parent = c.parent_slug if c.parent_slug in slugs else None
        children.setdefault(parent, []).append(c)

    def descendants(slug: str) -> list[Collection]:
        found = []
        for child in children.get(slug, []):
            found.append(child)
            found.extend(descendants(child.slug))
        return found

    made: list[Section] = []
    for top in children.get(None, []):
        below = descendants(top.slug)
        has_records = bool(top.workbook) or top.sampled > 0
        if below:
            rows = ([top] if has_records else []) + below
            made.append(Section(top, tuple(rows)))
        elif made and made[-1].heading is None:
            made[-1] = Section(None, (*made[-1].collections, top))
        else:
            made.append(Section(None, (top,)))
    return made


def ties(record: Record) -> tuple[list[list[str]], list[list[str]], list[str]]:
    """Which parts of a record's page belong together, by their ids.

    A cell and a field are tied when the cell names the field among its
    targets or the field names the cell's column among its columns. Returns,
    for each cell, the ids of what it fed; for each field, the ids of its
    cells; and the ids of the cells behind the files.
    """
    cell_links: list[list[str]] = [[] for _ in record.cells]
    field_links: list[list[str]] = [[] for _ in record.fields]
    files_links: list[str] = []
    for c, cell in enumerate(record.cells):
        column = cell.get("column")
        pointers = {target.get("pointer") for target in cell.get("targets") or ()}
        for f, field in enumerate(record.fields):
            if field.get("pointer") in pointers or column in (field.get("columns") or ()):
                cell_links[c].append(f"field-{f + 1}")
                field_links[f].append(f"cell-{c + 1}")
        if FILES_POINTER in pointers or column in record.files_columns:
            cell_links[c].append("files")
            files_links.append(f"cell-{c + 1}")
    return cell_links, field_links, files_links


def linked(text) -> Markup:
    """Text with the web addresses in it made into links. Everything else,
    markup included, stays text."""
    text = "" if text is None else str(text)
    parts = []
    at = 0
    for found in _ADDRESS.finditer(text):
        address = found.group().rstrip(_TRAILING)
        end = found.start() + len(address)
        parts.append(escape(text[at : found.start()]))
        parts.append(
            Markup('<a href="{0}" target="_blank" rel="noopener noreferrer">{0}</a>').format(
                address
            )
        )
        at = end
    parts.append(escape(text[at:]))
    return Markup("").join(parts)


def web_address(url) -> str | None:
    """The address, if it is one a link may point at."""
    if isinstance(url, str) and url.startswith(("http://", "https://")):
        return url
    return None


def file_size(size) -> str:
    """A number of bytes as a person reads it: 2.3 MB."""
    if not isinstance(size, int | float) or size < 0:
        return ""
    amount = float(size)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if amount < 1024 or unit == "TB":
            break
        amount /= 1024
    if unit == "bytes":
        return f"{int(amount)} bytes"
    return f"{amount:.1f} {unit}" if amount < 10 else f"{amount:.0f} {unit}"


def when(stamp) -> str:
    """An ISO 8601 time as a person reads it: 30 Nov 2026, 09:15 UTC."""
    try:
        moment = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return str(stamp or "")
    zone = " UTC" if moment.utcoffset() is not None and not moment.utcoffset() else ""
    return f"{moment.day} {moment:%b %Y, %H:%M}{zone}"


def _local(target: str | None) -> str:
    """Where to go back to on this site; the front page if `target` leads off it.

    An address on this site is a path: one "/" and then something other than
    a second. A browser reads "\\" as "/" and drops tabs and line ends, so an
    address with any of those in it is not taken at its word.
    """
    if not target or not target.startswith("/") or target.startswith("//"):
        return "/"
    if "\\" in target or any(char < " " or char == "\x7f" for char in target):
        return "/"
    return target


_PLAIN = Markup(
    "<!doctype html>\n"
    '<html lang="en"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    "<title>{heading}</title></head>"
    '<body style="font: 1.1rem/1.5 Georgia, serif; max-width: 34rem; margin: 15vh auto;'
    ' padding: 0 1rem"><h1 style="font-size: 1.5rem">{heading}</h1><p>{message}</p></body></html>\n'
)


def sent_from_here(headers, host: str) -> bool:
    """Whether a form was sent from one of the app's own pages.

    A browser says so in `Sec-Fetch-Site`. One that does not send that header
    is believed when `Origin`, or failing that `Referer`, names the host the
    request was sent to. A request that says nothing is not believed.
    """
    site = headers.get("Sec-Fetch-Site")
    if site is not None:
        return site in ("same-origin", "none")
    source = headers.get("Origin") or headers.get("Referer")
    if not source:
        return False
    try:
        named = urlsplit(source).netloc
    except ValueError:
        return False
    return bool(named) and named.lower() == host.lower()


def inert(note: str) -> str:
    """A note as the export holds it: never a formula to a spreadsheet.

    A cell that starts with one of these characters is worked out, not
    shown, when the file is opened; a single quote in front keeps it text.
    """
    return f"'{note}" if note[:1] in ("=", "+", "-", "@", "\t", "\r") else note


def _plain(status: int, heading: str, message: str) -> Response:
    """A page that needs nothing but itself: no data file, no style sheet."""
    body = _PLAIN.format(heading=heading, message=message)
    return Response(str(body), status=status, mimetype="text/html")


def create_app(
    data_path: str | None = None,
    signoffs_path: str | None = None,
    password: str | None = None,
    username: str | None = None,
) -> Flask:
    """The app. Each argument falls back to its environment variable:
    `TESTING_DATA`, `TESTING_SIGNOFFS`, `TESTING_PASSWORD`, `TESTING_USERNAME`.
    """
    app = Flask(__name__)
    data = DataFile(data_path or os.environ.get("TESTING_DATA") or "data/testing.sqlite3")
    signoffs = Signoffs(
        signoffs_path or os.environ.get("TESTING_SIGNOFFS") or "/data/signoffs.sqlite3"
    )
    password = password or os.environ.get("TESTING_PASSWORD") or ""
    username = username or os.environ.get("TESTING_USERNAME") or None

    app.jinja_env.filters["linked"] = linked
    app.jinja_env.filters["web_address"] = web_address
    app.jinja_env.filters["file_size"] = file_size
    app.jinja_env.filters["when"] = when
    app.jinja_env.trim_blocks = True
    app.jinja_env.lstrip_blocks = True

    # --- who gets in ---------------------------------------------------------

    @app.before_request
    def let_in():
        if request.endpoint == "healthz":
            return None
        if not password:
            return _plain(
                503,
                "No password has been set",
                "Set TESTING_PASSWORD in the environment of this app and start it again."
                " Until then nothing is shown.",
            )
        if not allowed(request.authorization, password, username):
            response = _plain(
                401, "A password is needed", "Ask whoever sent you this address for it."
            )
            response.headers["WWW-Authenticate"] = 'Basic realm="Record check", charset="UTF-8"'
            return response
        if request.method == "POST" and not sent_from_here(request.headers, request.host):
            return _plain(
                403,
                "That was not sent from this site",
                "A form is accepted only from this tool's own pages. Go back to the record,"
                " reload it, and sign it off again.",
            )
        return None

    @app.after_request
    def never_stale(response):
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(DataFileMissing)
    def no_data(error):
        return _plain(
            503,
            "There is no data to check",
            f"{error} Make it with `bepress-importer create-testing`, or set TESTING_DATA"
            " to where it is.",
        )

    @app.errorhandler(DataFileUnusable)
    def bad_data(error):
        return _plain(
            503,
            "The data cannot be read",
            f"{error} Make it again with `bepress-importer create-testing`, and see that"
            " this app may read the file.",
        )

    @app.errorhandler(SignoffsUnavailable)
    def no_signoffs(error):
        return _plain(
            503,
            "The sign-offs cannot be read or written",
            f"{error} Set TESTING_SIGNOFFS to a file in a directory this app may write to.",
        )

    @app.errorhandler(404)
    def not_found(error):
        return render_template("missing.html"), 404

    # --- what every page knows ---------------------------------------------------

    def meta() -> dict[str, str]:
        if "meta" not in g:
            try:
                g.meta = data.meta()
            except (DataFileMissing, DataFileUnusable):
                return {}
        return g.meta

    def tester() -> str | None:
        """The initials just given, or those in the cookie if they are initials."""
        if "who" in g:
            return g.who
        try:
            return clean_initials(request.cookies.get(COOKIE, ""))
        except SignoffError:
            return None

    def here() -> str:
        """The page to come back to once the initials are changed: the one
        being read, or the one a form that was sent belongs to."""
        if "here" in g:
            return _local(g.here)
        if request.method == "GET":
            return _local(request.full_path.rstrip("?"))
        if request.endpoint in ("signoff", "set_aside") and request.view_args:
            return url_for("record", record_id=request.view_args["record_id"])
        return "/"

    @app.context_processor
    def for_every_page():
        return {
            "check_title": meta().get("title") or "Import check",
            "meta": meta(),
            "tester": tester(),
            "here": here(),
        }

    def remember(response, initials: str):
        response.set_cookie(
            COOKIE,
            initials,
            max_age=A_YEAR,
            samesite="Lax",
            httponly=True,
            secure=request.is_secure,
        )
        return response

    # --- the pages -----------------------------------------------------------------

    @app.get("/healthz")
    def healthz():
        return Response("ok\n", mimetype="text/plain")

    @app.get("/")
    def overview():
        records = data.records()
        view = signoffs.view(records)
        listed = sections(data.collections())
        return render_template(
            "overview.html",
            sections=listed,
            progress={
                c.slug: view.progress(c.slug) for section in listed for c in section.collections
            },
            overall=view.progress(),
            testers=view.testers(),
            problems=len(view.problems()),
        )

    @app.get("/c/<slug>")
    def collection(slug: str):
        found = data.collection(slug)
        if found is None:
            abort(404)
        records = data.records(slug)
        view = signoffs.view(records)
        chosen = {
            "status": request.args.get("status", ""),
            "series": request.args.get("series", ""),
            "type": request.args.get("type", ""),
        }
        if chosen["status"] not in STATUSES:
            chosen["status"] = ""
        groups: dict[tuple[str, str], dict] = {}
        for record in records:
            status = view.status(record.key)
            changed = view.changed(record.key)
            if chosen["status"] and status != chosen["status"]:
                continue
            if chosen["series"] and record.series != chosen["series"]:
                continue
            if chosen["type"] and record.resource_type != chosen["type"]:
                continue
            group = groups.setdefault(
                (record.series, record.resource_type),
                {
                    "series": record.series,
                    "type": record.resource_type,
                    "label": record.resource_type_label,
                    "rows": [],
                    "counts": {TODO: 0, RECHECK: 0, CHECKED: 0, PROBLEM: 0},
                },
            )
            group["counts"][status] += 1
            group["rows"].append(
                {
                    "record": record,
                    "status": status,
                    "changed": changed,
                    "signers": view.current(record.key),
                }
            )
        return render_template(
            "collection.html",
            collection=found,
            groups=list(groups.values()),
            shown=sum(len(group["rows"]) for group in groups.values()),
            progress=view.progress(slug),
            chosen=chosen,
            series=list(dict.fromkeys(r.series for r in records)),
            types=list(dict.fromkeys((r.resource_type, r.resource_type_label) for r in records)),
        )

    def record_page(
        record: Record, *, error: str = "", note: str = "", choose: bool = False, status: int = 200
    ):
        siblings = data.records(record.collection_slug)
        view = signoffs.view(siblings)
        made = view.current(record.key)
        who = tester()
        letters = {cell["column"]: cell.get("letter", "") for cell in record.cells}
        anchors = {}
        for number, field in enumerate(record.fields, start=1):
            anchors.setdefault(field.get("pointer"), f"field-{number}")
        if record.files:
            anchors[FILES_POINTER] = "files"
        cell_links, field_links, files_links = ties(record)
        return (
            render_template(
                "record.html",
                record=record,
                collection=data.collection(record.collection_slug),
                status=view.status(record.key),
                signoffs=made,
                mine=next((s for s in made if s.initials == who), None),
                near=neighbours(siblings, record.id, view.statuses()),
                letters=letters,
                anchors=anchors,
                files_pointer=FILES_POINTER,
                cell_links=cell_links,
                field_links=field_links,
                files_links=files_links,
                show_media=not record.files_note,
                error=error,
                note=note,
                choose=choose,
            ),
            status,
        )

    @app.get("/r/<int:record_id>")
    def record(record_id: int):
        found = data.record(record_id)
        if found is None:
            abort(404)
        return record_page(found)

    def changed_page(key: str, note: str):
        """The answer to a sign-off for a record that is not the one shown."""
        now = next((r for r in data.records() if r.key == key), None) if key else None
        within = [c for c in data.collections() if key.startswith(f"{c.slug}:")]
        home = max(within, key=lambda c: len(c.slug), default=None)
        if now:
            g.here = url_for("record", record_id=now.id)
        else:
            g.here = url_for("collection", slug=home.slug) if home else "/"
        return render_template("changed.html", now=now, home=home, note=note), 409

    @app.post("/r/<int:record_id>/signoff")
    def signoff(record_id: int):
        found = data.record(record_id)
        key = request.form.get("key", "")
        if found is None and not key:
            abort(404)
        # The page the form was on showed one record in one state. The data
        # file may have been made again since, with other ids: sign nothing
        # unless this id still names that record, unchanged.
        if (
            found is None
            or key != found.key
            or request.form.get("fingerprint", "") != found.fingerprint
        ):
            return changed_page(key, request.form.get("note", ""))
        typed = request.form.get("initials", "").strip()
        status = request.form.get("status", "")
        note = request.form.get("note", "")
        try:
            who = clean_initials(typed) if typed else tester()
            if status not in (CHECKED, PROBLEM, WITHDRAWN):
                # Enter was pressed in a field, or nothing was chosen: that
                # signs nothing. Initials typed on the way are kept.
                if typed:
                    g.who = who
                again = app.make_response(record_page(found, note=note, choose=True))
                return remember(again, who) if typed else again
            if not who:
                raise SignoffError("Type your initials, so that the sign-off has a name on it.")
            standing = signoffs.view([found]).current(found.key)
            if status != WITHDRAWN or any(s.initials == who for s in standing):
                signoffs.add(found, who, status, note)
        except SignoffError as refused:
            return record_page(found, error=str(refused), note=note, status=400)
        response = redirect(url_for("record", record_id=found.id) + "#signoffs", code=303)
        return remember(response, who) if typed else response

    @app.post("/r/<int:record_id>/set-aside")
    def set_aside(record_id: int):
        """Another tester's sign-off is set aside: a problem marked as
        resolved, a check removed."""
        found = data.record(record_id)
        key = request.form.get("key", "")
        if found is None and not key:
            abort(404)
        # As for a sign-off: nothing is done unless the page the button was
        # on showed this record as it now is.
        if (
            found is None
            or key != found.key
            or request.form.get("fingerprint", "") != found.fingerprint
        ):
            return changed_page(key, request.form.get("note", ""))
        typed = request.form.get("initials", "").strip()
        note = request.form.get("note", "")
        try:
            who = clean_initials(typed) if typed else tester()
            if not who:
                raise SignoffError(
                    "Type your initials, so that it is known who set the sign-off aside."
                )
            try:
                signoff_id = int(request.form.get("signoff", ""))
            except ValueError:
                raise SignoffError("That is not a sign-off on this record.") from None
            signoffs.set_aside(found, signoff_id, who, note)
        except SignoffError as refused:
            return record_page(found, error=str(refused), note=note, status=400)
        response = redirect(url_for("record", record_id=found.id) + "#signoffs", code=303)
        return remember(response, who) if typed else response

    @app.post("/initials")
    def initials():
        try:
            who = clean_initials(request.form.get("initials", ""))
        except SignoffError as refused:
            return (
                render_template(
                    "initials.html",
                    error=str(refused),
                    next=_local(request.form.get("next")),
                ),
                400,
            )
        return remember(redirect(_local(request.form.get("next")), code=303), who)

    @app.get("/problems")
    def problems():
        view = signoffs.view(data.records())
        names = {c.slug: c.name for c in data.collections()}
        return render_template("problems.html", problems=view.problems(), names=names)

    @app.get("/export.csv")
    def export():
        view = signoffs.view(data.records())
        names = {c.slug: c.name for c in data.collections()}
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(EXPORT_COLUMNS)
        for made, record in view.rows():
            about = (
                (
                    names.get(record.collection_slug, record.collection_slug),
                    record.series,
                    record.resource_type_label,
                    record.title,
                    record.row_number,
                    record.server_url,
                )
                if record is not None
                else ("", "", "", "", "", "")
            )
            writer.writerow(
                (
                    made.record_key,
                    *about,
                    made.initials,
                    made.status,
                    inert(made.note),
                    made.created_at,
                    "yes" if made.in_date else "no",
                    "yes" if view.counts(made) else "no",
                    made.aside.initials if made.aside else "",
                    made.aside.created_at if made.aside else "",
                    inert(made.aside.note) if made.aside else "",
                )
            )
        name = re.sub(r"[^A-Za-z0-9_-]+", "-", meta().get("manifest", "")).strip("-")
        # The byte-order mark is for Excel, which otherwise reads the file as
        # Windows-1252 and garbles every accent.
        response = Response(out.getvalue().encode("utf-8-sig"), mimetype="text/csv")
        response.headers["Content-Disposition"] = (
            f'attachment; filename="{name or "import"}-sign-offs.csv"'
        )
        return response

    @app.get("/coverage")
    def coverage():
        unmatched = data.unmatched()
        names = {c.slug: c.name for c in data.collections()}
        return render_template(
            "coverage.html",
            sections=sections(data.collections()),
            names=names,
            rows_without=[u for u in unmatched if u.kind == "row-without-record"],
            records_without=[u for u in unmatched if u.kind == "record-without-row"],
        )

    return app
