"""The record-checking app: its pages, its password and signing off.

The pages are read as a tester's browser would read them: by what is in
them, found through the attributes the markup carries (`data-status`,
`data-column`, `data-pointer` and so on), not through their wording.
"""

from __future__ import annotations

import base64
import csv
import io
import re
from html.parser import HTMLParser

import pytest

import testing_app_data as fixtures
from bepress_importer.testing_template.recordcheck.app import create_app

FACULTY = fixtures.FACULTY
THESES = fixtures.THESES
PRESS = fixtures.PRESS
PASSWORD = "open-sesame-42"

RICH = 1  # ids follow the order of fixtures.small_records()
LICHENS = 2
HEDGEROWS = 3
MOTHS = 4
MEADOWS = 5

PAGES = ["/", f"/c/{FACULTY}", f"/r/{RICH}", "/problems", "/export.csv", "/coverage"]


# --- reading a page -----------------------------------------------------------

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source"}


class Element:
    def __init__(self, tag, attrs, parent=None):
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.children: list = []

    def __getitem__(self, name):
        return self.attrs[name]

    def get(self, name, default=None):
        return self.attrs.get(name, default)

    def walk(self):
        for child in self.children:
            if isinstance(child, Element):
                yield child
                yield from child.walk()

    def all(self, tag=None, **attrs):
        """Every element inside this one with that tag and those attributes.

        An attribute given as True only has to be present. Underscores in
        names stand for hyphens (`data_status` is `data-status`).
        """
        wanted = {name.rstrip("_").replace("_", "-"): value for name, value in attrs.items()}
        found = []
        for element in self.walk():
            if tag is not None and element.tag != tag:
                continue
            if all(
                (name in element.attrs) if value is True else (element.attrs.get(name) == value)
                for name, value in wanted.items()
            ):
                found.append(element)
        return found

    def one(self, tag=None, **attrs):
        found = self.all(tag, **attrs)
        assert len(found) == 1, f"expected one {tag or 'element'} {attrs}, found {len(found)}"
        return found[0]

    @property
    def text(self) -> str:
        parts = []

        def gather(element):
            for child in element.children:
                if isinstance(child, Element):
                    gather(child)
                else:
                    parts.append(child)

        gather(self)
        return re.sub(r"\s+", " ", "".join(parts)).strip()


class _Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Element("document", {})
        self.at = self.root

    def handle_starttag(self, tag, attrs):
        element = Element(tag, {name: value or "" for name, value in attrs}, self.at)
        self.at.children.append(element)
        if tag not in VOID:
            self.at = element

    def handle_endtag(self, tag):
        at = self.at
        while at is not self.root and at.tag != tag:
            at = at.parent
        if at is not self.root:
            self.at = at.parent

    def handle_data(self, data):
        self.at.children.append(data)


def page(response) -> Element:
    reader = _Reader()
    reader.feed(response.get_data(as_text=True))
    return reader.root


# --- fixtures -----------------------------------------------------------------


def basic(user: str, password: str) -> dict:
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


@pytest.fixture(autouse=True)
def no_settings_from_the_environment(monkeypatch):
    for name in ("TESTING_DATA", "TESTING_SIGNOFFS", "TESTING_PASSWORD", "TESTING_USERNAME"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def data_path(tmp_path):
    return fixtures.small_data_file(tmp_path / "data" / "testing.sqlite3")


@pytest.fixture
def signoffs_path(tmp_path):
    return tmp_path / "volume" / "signoffs.sqlite3"


HERE = "http://localhost"  # where Flask's test client says its requests come from


def make_client(
    data_path, signoffs_path, *, password=PASSWORD, username=None, signed_in=True, origin=HERE
):
    """A browser at the app. Like a browser, it says which site its forms
    were sent from (`origin`), unless told to say nothing."""
    app = create_app(
        data_path=str(data_path),
        signoffs_path=str(signoffs_path),
        password=password,
        username=username,
    )
    app.testing = True
    client = app.test_client()
    if signed_in:
        client.environ_base.update(
            {"HTTP_AUTHORIZATION": basic("anyone", PASSWORD)["Authorization"]}
        )
    if origin:
        client.environ_base["HTTP_ORIGIN"] = origin
    return client


@pytest.fixture
def client(data_path, signoffs_path):
    return make_client(data_path, signoffs_path)


@pytest.fixture
def anonymous(data_path, signoffs_path):
    return make_client(data_path, signoffs_path, signed_in=False)


def as_tester(client, initials: str):
    response = client.post("/initials", data={"initials": initials})
    assert response.status_code in (302, 303)
    return client


def shown(client, record_id) -> dict:
    """What a record's page says it is showing, as its sign-off form sends it
    back: the record's key and its fingerprint."""
    form = page(client.get(f"/r/{record_id}")).one("form", action=f"/r/{record_id}/signoff")
    return {
        name: form.one("input", type="hidden", name=name)["value"]
        for name in ("key", "fingerprint")
    }


def sign(client, record_id, status, note="", **more):
    """Sign a record from its own page, as a browser does."""
    return client.post(
        f"/r/{record_id}/signoff",
        data={**shown(client, record_id), "status": status, "note": note, **more},
        follow_redirects=True,
    )


def export_rows(client) -> list[dict]:
    return list(csv.DictReader(io.StringIO(export_text(client))))


def export_text(client) -> str:
    """The export as a spreadsheet program reads it: a byte-order mark at
    the start says how it is encoded and is not part of the first cell."""
    response = client.get("/export.csv")
    assert response.status_code == 200
    return response.get_data().decode("utf-8-sig")


# --- the password -------------------------------------------------------------


@pytest.mark.parametrize("path", PAGES)
def test_without_a_password_configured_every_page_says_one_must_be_set(
    data_path, signoffs_path, path
):
    client = make_client(data_path, signoffs_path, password=None)

    response = client.get(path)

    assert response.status_code == 503
    assert "TESTING_PASSWORD" in response.get_data(as_text=True)
    assert fixtures.META["title"] not in response.get_data(as_text=True)


def test_an_empty_password_is_no_password(data_path, signoffs_path):
    client = make_client(data_path, signoffs_path, password="", signed_in=False)

    assert client.get("/").status_code == 503
    assert client.get("/", headers=basic("anyone", "")).status_code == 503


def test_without_a_password_configured_nothing_can_be_signed(data_path, signoffs_path):
    client = make_client(data_path, signoffs_path, password=None)

    response = client.post(f"/r/{RICH}/signoff", data={"status": "checked", "initials": "MPE"})

    assert response.status_code == 503
    assert export_rows(make_client(data_path, signoffs_path)) == []


def test_the_health_check_answers_without_a_password_configured(data_path, signoffs_path):
    client = make_client(data_path, signoffs_path, password=None, signed_in=False)

    assert client.get("/healthz").status_code == 200


def test_the_health_check_answers_without_credentials(anonymous):
    assert anonymous.get("/healthz").status_code == 200


@pytest.mark.parametrize("path", [*PAGES, "/static/app.css"])
def test_no_credentials_are_asked_for_by_http_basic(anonymous, path):
    response = anonymous.get(path)

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"].startswith("Basic")
    assert fixtures.META["title"] not in response.get_data(as_text=True)


@pytest.mark.parametrize(
    "headers",
    [
        basic("anyone", "wrong"),
        basic("anyone", ""),
        basic(PASSWORD, "anyone"),
        basic("anyone", PASSWORD + "x"),
        {"Authorization": "Basic not-base64"},
        {"Authorization": f"Bearer {PASSWORD}"},
    ],
)
def test_the_wrong_password_is_refused(anonymous, headers):
    response = anonymous.get("/", headers=headers)

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"].startswith("Basic")


def test_signing_off_needs_the_password_too(anonymous, client):
    response = anonymous.post(f"/r/{RICH}/signoff", data={"status": "checked", "initials": "MPE"})

    assert response.status_code == 401
    assert export_rows(client) == []


@pytest.mark.parametrize("user", ["anyone", "", "bucknell", "Zoë"])
def test_the_right_password_with_any_user_name_gets_in(anonymous, user):
    response = anonymous.get("/", headers=basic(user, PASSWORD))

    assert response.status_code == 200


def test_a_password_with_a_colon_in_it_works(data_path, signoffs_path):
    client = make_client(data_path, signoffs_path, password="a:b:c", signed_in=False)

    assert client.get("/", headers=basic("anyone", "a:b:c")).status_code == 200
    assert client.get("/", headers=basic("anyone", "a")).status_code == 401


def test_with_a_user_name_configured_it_must_match(data_path, signoffs_path):
    client = make_client(data_path, signoffs_path, username="checkers", signed_in=False)

    assert client.get("/", headers=basic("checkers", PASSWORD)).status_code == 200
    assert client.get("/", headers=basic("anyone", PASSWORD)).status_code == 401
    assert client.get("/", headers=basic("", PASSWORD)).status_code == 401
    assert client.get("/", headers=basic("checkers", "wrong")).status_code == 401


def test_settings_come_from_the_environment_when_not_given(data_path, signoffs_path, monkeypatch):
    monkeypatch.setenv("TESTING_DATA", str(data_path))
    monkeypatch.setenv("TESTING_SIGNOFFS", str(signoffs_path))
    monkeypatch.setenv("TESTING_PASSWORD", "from-the-environment")
    monkeypatch.setenv("TESTING_USERNAME", "checkers")
    app = create_app()
    app.testing = True
    client = app.test_client()

    assert client.get("/", headers=basic("checkers", PASSWORD)).status_code == 401
    assert client.get("/", headers=basic("anyone", "from-the-environment")).status_code == 401
    good = basic("checkers", "from-the-environment")
    response = client.get("/", headers=good)
    assert response.status_code == 200
    assert fixtures.META["title"] in response.get_data(as_text=True)
    client.post(
        f"/r/{RICH}/signoff",
        data={"status": "checked", "initials": "MPE"},
        headers={**good, "Origin": HERE},
    )
    assert signoffs_path.is_file()


def test_the_data_file_is_looked_for_in_the_folder_by_default(data_path, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # the fixture is at data/testing.sqlite3 under it
    monkeypatch.setenv("TESTING_SIGNOFFS", str(tmp_path / "volume" / "signoffs.sqlite3"))
    app = create_app(password=PASSWORD)
    app.testing = True

    response = app.test_client().get("/", headers=basic("anyone", PASSWORD))

    assert response.status_code == 200
    assert fixtures.META["title"] in response.get_data(as_text=True)


def test_a_missing_data_file_is_reported_and_the_health_check_still_answers(
    tmp_path, signoffs_path
):
    missing = tmp_path / "nowhere" / "testing.sqlite3"
    client = make_client(missing, signoffs_path)

    response = client.get("/")

    assert response.status_code == 503
    assert str(missing) in response.get_data(as_text=True)
    assert client.get("/healthz").status_code == 200


@pytest.mark.parametrize("how", fixtures.UNUSABLE)
def test_a_data_file_that_cannot_be_used_is_reported_and_the_health_check_still_answers(
    tmp_path, signoffs_path, how
):
    if fixtures.permissions_are_not_enforced(how):
        pytest.skip("this user reads files whatever their permissions say")
    with fixtures.unusable_data_file(tmp_path / "data" / "testing.sqlite3", how) as path:
        client = make_client(path, signoffs_path)
        answers = {address: client.get(address) for address in [*PAGES, "/healthz"]}
        signed = client.post(
            f"/r/{RICH}/signoff", data={"status": "checked", "initials": "MPE", "key": "k"}
        )
        nowhere = client.get("/nothing-here")

    assert answers.pop("/healthz").status_code == 200
    assert {address: answer.status_code for address, answer in answers.items()} == dict.fromkeys(
        PAGES, 503
    )
    for answer in answers.values():
        assert str(path) in answer.get_data(as_text=True)
    assert signed.status_code == 503
    assert nowhere.status_code == 404


def test_a_sign_offs_file_that_cannot_be_made_is_reported(data_path, tmp_path):
    in_the_way = tmp_path / "in-the-way"
    in_the_way.write_text("a file where the directory should be")
    client = make_client(data_path, in_the_way / "signoffs.sqlite3")

    response = client.get("/")

    assert response.status_code == 503
    assert "signoffs.sqlite3" in response.get_data(as_text=True)


# --- pages in general ---------------------------------------------------------------


@pytest.mark.parametrize("path", ["/", f"/c/{FACULTY}", f"/r/{RICH}", "/problems", "/coverage"])
def test_pages_use_only_their_own_styles_and_scripts(client, path):
    found = page(client.get(path))

    sheets = [link["href"] for link in found.all("link", rel="stylesheet")]
    scripts = [script.get("src") for script in found.all("script")]
    assert sheets and all(href.startswith("/static/") for href in sheets)
    assert all(src and src.startswith("/static/") for src in scripts)
    for address in sheets + scripts:
        assert client.get(address).status_code == 200


@pytest.mark.parametrize("path", ["/", f"/c/{FACULTY}", f"/r/{RICH}", "/problems", "/coverage"])
def test_pages_are_fetched_afresh_so_a_status_is_never_stale(client, path):
    response = client.get(path)

    assert "no-cache" in response.headers.get("Cache-Control", "") or "no-store" in (
        response.headers.get("Cache-Control", "")
    )


@pytest.mark.parametrize("path", ["/", f"/c/{FACULTY}", f"/r/{RICH}", "/problems", "/coverage"])
def test_every_page_carries_the_title_of_the_check_and_a_way_home(client, path):
    found = page(client.get(path))

    assert fixtures.META["title"] in found.one("title").text
    assert found.all("a", href="/")


def test_unknown_pages_are_not_found(client):
    assert client.get("/r/999").status_code == 404
    assert client.get("/c/no-such-collection").status_code == 404
    assert client.get("/nothing-here").status_code == 404
    assert client.post("/r/999/signoff", data={"status": "checked"}).status_code == 404


def test_a_record_id_larger_than_any_there_could_be_is_not_found(client):
    huge = "9" * 23

    assert client.get(f"/r/{huge}").status_code == 404
    assert client.post(f"/r/{huge}/signoff", data={"status": "checked"}).status_code == 404
    seen = {**shown(client, RICH), "status": "checked", "initials": "MPE"}
    assert client.post(f"/r/{huge}/signoff", data=seen).status_code == 409
    assert export_rows(client) == []


# --- the overview -------------------------------------------------------------


def test_the_overview_says_what_is_being_checked_and_where_it_came_from(client):
    response = client.get("/")
    found = page(response)

    assert response.status_code == 200
    assert fixtures.META["title"] in found.one("h1").text
    assert found.all("a", href=fixtures.SERVER)
    assert found.one("time", datetime=fixtures.META["generated_at"])


def test_the_overview_lists_each_collection_with_its_progress(client):
    as_tester(client, "MPE")
    sign(client, RICH, "checked")
    sign(client, LICHENS, "problem", "title truncated")
    sign(client, MEADOWS, "checked")

    found = page(client.get("/"))

    faculty = found.one(data_progress=FACULTY)
    assert "Faculty and staff scholarship" in faculty.text
    assert faculty.all("a", href=f"/c/{FACULTY}")
    assert (faculty["data-total"], faculty["data-checked"]) == ("4", "1")
    assert (faculty["data-problem"], faculty["data-todo"]) == ("1", "2")
    theses = found.one(data_progress=THESES)
    assert (theses["data-total"], theses["data-checked"], theses["data-todo"]) == ("2", "1", "1")
    press = found.one(data_progress=PRESS)
    assert (press["data-total"], press["data-todo"]) == ("1", "1")
    overall = found.one(data_progress="all")
    assert (overall["data-total"], overall["data-checked"]) == ("7", "2")
    assert (overall["data-problem"], overall["data-todo"]) == ("1", "4")


def test_the_parent_collection_is_a_heading_and_not_an_empty_row(client):
    found = page(client.get("/"))

    assert found.all(data_progress=fixtures.PARENT) == []
    assert found.all("a", href=f"/c/{fixtures.PARENT}") == []
    assert any("Larkspur College" == heading.text for heading in found.all("h2") + found.all("h3"))


def test_a_collection_with_records_and_no_parent_is_a_row(tmp_path, signoffs_path):
    path = fixtures.build_data_file(
        tmp_path / "flat" / "testing.sqlite3",
        collections=[fixtures.collection("solo", "A collection alone", 0, workbook="solo.xlsx")],
        records=[fixtures.record("solo", "1", title="Only record", series="s")],
    )

    found = page(make_client(path, signoffs_path).get("/"))

    assert found.one(data_progress="solo")["data-total"] == "1"


def test_the_overview_says_who_has_signed_how_many(client):
    as_tester(client, "MPE")
    sign(client, RICH, "checked")
    sign(client, LICHENS, "problem", "title truncated")
    as_tester(client, "JQ")
    sign(client, RICH, "checked")

    found = page(client.get("/"))

    mpe = found.one(data_tester="MPE")
    assert (mpe["data-checked"], mpe["data-problem"]) == ("1", "1")
    jq = found.one(data_tester="JQ")
    assert (jq["data-checked"], jq["data-problem"]) == ("1", "0")


def test_the_overview_links_to_the_problems_the_coverage_and_the_export(client):
    found = page(client.get("/"))

    for address in ("/problems", "/coverage", "/export.csv"):
        assert found.all("a", href=address)


# --- a collection -----------------------------------------------------------------


def test_a_collection_lists_its_records_and_no_others(client):
    response = client.get(f"/c/{FACULTY}")
    found = page(response)

    assert response.status_code == 200
    assert "Faculty and staff scholarship" in found.one("h1").text
    rows = found.all(data_record=True)
    assert [row["data-record"] for row in rows] == ["1", "2", "3", "4"]
    assert "Water meadows and their keepers" not in found.text


def test_a_listed_record_shows_its_title_its_row_and_its_status(client):
    found = page(client.get(f"/c/{FACULTY}"))

    row = found.one(data_record=str(RICH))
    assert "Tidal marsh birds of the northern estuary" in row.text
    assert row.all("a", href=f"/r/{RICH}")
    assert re.search(r"\b14\b", row.text)
    assert row["data-status"] == "todo"


def test_a_listed_record_shows_who_signed_it(client):
    as_tester(client, "MPE")
    sign(client, RICH, "checked")
    as_tester(client, "JQ")
    sign(client, RICH, "problem", "wrong year")

    found = page(client.get(f"/c/{FACULTY}"))

    row = found.one(data_record=str(RICH))
    assert row["data-status"] == "problem"
    assert "MPE" in row.text and "JQ" in row.text
    assert found.one(data_record=str(LICHENS))["data-status"] == "todo"


def test_records_are_grouped_by_series_and_then_by_record_type(client):
    found = page(client.get(f"/c/{FACULTY}"))

    groups = found.all(data_group=True)
    assert [(g["data-series"], g["data-type"]) for g in groups] == [
        ("fac_journ", "textDocument-journalArticle"),
        ("fac_books", "textDocument-book"),
        ("fac_conf", "presentation-conferencePaper"),
    ]
    first = groups[0]
    assert [row["data-record"] for row in first.all(data_record=True)] == ["1", "2"]
    assert "fac_journ" in first.text and "Journal article" in first.text
    assert first["data-count"] == "2"


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("status=todo", ["3", "4"]),
        ("status=checked", ["1"]),
        ("status=problem", ["2"]),
        ("series=fac_journ", ["1", "2"]),
        ("series=fac_books", ["3"]),
        ("type=presentation-conferencePaper", ["4"]),
        ("series=fac_journ&status=problem", ["2"]),
        ("series=fac_books&type=presentation-conferencePaper", []),
        ("status=", ["1", "2", "3", "4"]),
        ("status=nonsense", ["1", "2", "3", "4"]),
    ],
)
def test_the_filters_narrow_the_list(client, query, expected):
    as_tester(client, "MPE")
    sign(client, RICH, "checked")
    sign(client, LICHENS, "problem", "title truncated")

    found = page(client.get(f"/c/{FACULTY}?{query}"))

    assert [row["data-record"] for row in found.all(data_record=True)] == expected


def test_the_filters_offer_the_series_and_types_the_collection_has(client):
    found = page(client.get(f"/c/{FACULTY}?series=fac_books"))

    series = found.one("select", name="series")
    assert [o["value"] for o in series.all("option") if o["value"]] == [
        "fac_journ",
        "fac_books",
        "fac_conf",
    ]
    assert [o["value"] for o in series.all("option") if "selected" in o.attrs] == ["fac_books"]
    types = found.one("select", name="type")
    assert "textDocument-book" in [o["value"] for o in types.all("option")]
    assert found.one("select", name="status")


def test_a_collection_shows_its_progress(client):
    as_tester(client, "MPE")
    sign(client, RICH, "checked")

    found = page(client.get(f"/c/{FACULTY}"))

    progress = found.one(data_progress=FACULTY)
    assert (progress["data-total"], progress["data-checked"], progress["data-todo"]) == (
        "4",
        "1",
        "3",
    )


# --- a record: the row ----------------------------------------------------------------


def test_a_record_says_which_workbook_sheet_and_row_it_came_from(client):
    response = client.get(f"/r/{RICH}")
    source = page(response).one(id="source")

    assert response.status_code == 200
    assert "faculty.xlsx" in source.text
    assert "Sheet1" in source.text
    assert source.one(data_row_number="14").text == "14"


def test_a_record_shows_every_filled_cell_with_its_letter_column_and_value(client):
    source = page(client.get(f"/r/{RICH}")).one(id="source")

    cells = source.all(data_column=True)
    assert [c["data-column"] for c in cells] == [
        "title",
        "author1_fname",
        "author1_lname",
        "author1_email",
        "publication_date",
        "abstract",
        "publication",
        "document_type",
        "source_publication",
        "fulltext_url",
        "submitted_by",
        "context_key",
    ]
    title = source.one(data_column="title")
    assert title.one(data_letter=True).text == "A"
    assert "Tidal marsh birds of the northern estuary" in title.text
    assert source.one(data_column="context_key").one(data_letter=True).text == "VM"
    assert "Quillfeather" in source.one(data_column="author1_lname").text


def test_each_cell_says_where_it_went(client):
    source = page(client.get(f"/r/{RICH}")).one(id="source")

    abstract = source.one(data_column="abstract")
    assert abstract["data-fate"] == "imported"
    assert "Description" in abstract.text
    assert "Journal" in source.one(data_column="source_publication").text
    steering = source.one(data_column="publication")
    assert steering["data-fate"] == "steers"
    assert fixtures.SERIES_ROLE in steering.text
    ignored = source.one(data_column="submitted_by")
    assert ignored["data-fate"] == "not-imported"
    assert "A. Clerk" in ignored.text


def test_a_cell_says_when_the_field_it_feeds_is_not_on_the_record(tmp_path, signoffs_path):
    cells = [
        fixtures.cell("title", "A", "Fed and unfed", [fixtures.TITLE]),
        fixtures.cell("keywords", "B", "moss; slate", [fixtures.SUBJECTS]),
        fixtures.cell("fulltext_url", "C", "https://archive.example/a.pdf", [fixtures.FILES]),
    ]
    with_files = fixtures.record(
        "solo",
        "1",
        title="Fed and unfed",
        series="s",
        cells=cells,
        files=[fixtures.file_entry("olo1-x9k2m", "a.pdf", 10, "application/pdf", "document")],
    )
    without_files = fixtures.record("solo", "2", title="Fed and unfed", series="s", cells=cells)
    path = fixtures.build_data_file(
        tmp_path / "unfed" / "testing.sqlite3",
        collections=[fixtures.collection("solo", "A collection alone", 0, workbook="solo.xlsx")],
        records=[with_files, without_files],
    )
    client = make_client(path, signoffs_path)

    first = page(client.get("/r/1")).one(id="source")
    second = page(client.get("/r/2")).one(id="source")

    assert first.one(data_target="/metadata/title")["data-present"] == "yes"
    assert first.one(data_target="/metadata/subjects")["data-present"] == "no"
    assert "Subjects" in first.one(data_target="/metadata/subjects").text
    assert first.one(data_target="/files")["data-present"] == "yes"
    assert second.one(data_target="/files")["data-present"] == "no"


def test_a_cell_that_both_steers_and_is_imported_says_both(tmp_path, signoffs_path):
    cells = [
        fixtures.cell("title", "A", "Both at once", [fixtures.TITLE]),
        fixtures.cell("document_type", "B", "article", [fixtures.TYPE], role=fixtures.SERIES_ROLE),
    ]
    path = fixtures.build_data_file(
        tmp_path / "both" / "testing.sqlite3",
        collections=[fixtures.collection("solo", "A collection alone", 0, workbook="solo.xlsx")],
        records=[fixtures.record("solo", "1", title="Both at once", series="s", cells=cells)],
    )

    source = page(make_client(path, signoffs_path).get("/r/1")).one(id="source")

    both = source.one(data_column="document_type")
    assert "Record type" in both.text
    assert fixtures.SERIES_ROLE in both.text


def test_a_withheld_cell_is_listed_without_a_value(client):
    source = page(client.get(f"/r/{RICH}")).one(id="source")

    withheld = source.one(data_column="author1_email")
    assert withheld["data-withheld"] == "yes"
    assert withheld.one(data_letter=True).text == "D"
    assert "withheld" in withheld.text.lower()
    assert source.one(data_column="title").get("data-withheld") != "yes"


def test_markup_in_a_cell_is_shown_as_text(client):
    response = client.get(f"/r/{RICH}")
    body = response.get_data(as_text=True)

    assert "&lt;b&gt;Counts&lt;/b&gt; of rails &amp; sparrows" in body
    assert "<b>Counts</b>" not in body
    abstract = page(response).one(id="source").one(data_column="abstract")
    assert "<b>Counts</b> of rails & sparrows over nine seasons." in abstract.text
    assert abstract.all("b") == []


def test_a_cell_holding_an_address_is_a_link(client):
    source = page(client.get(f"/r/{RICH}")).one(id="source")

    cell = source.one(data_column="fulltext_url")
    link = cell.one("a", href="https://archive.example/marsh/birds.pdf")
    assert link.text == "https://archive.example/marsh/birds.pdf"


def test_addresses_inside_a_longer_cell_are_links_and_the_rest_stays_text(tmp_path, signoffs_path):
    value = 'See https://one.example/a?b=1&c=2, then <i>https://two.example/x</i> "quoted".'
    cells = [fixtures.cell("comments", "A", value)]
    path = fixtures.build_data_file(
        tmp_path / "links" / "testing.sqlite3",
        collections=[fixtures.collection("solo", "A collection alone", 0, workbook="solo.xlsx")],
        records=[fixtures.record("solo", "1", title="Links", series="s", cells=cells)],
    )

    cell = page(make_client(path, signoffs_path).get("/r/1")).one(data_column="comments")

    assert [a["href"] for a in cell.all("a")] == [
        "https://one.example/a?b=1&c=2",
        "https://two.example/x",
    ]
    assert cell.all("i") == []
    assert value in cell.text


def test_a_script_in_a_cell_is_never_a_script(tmp_path, signoffs_path):
    value = '<script>alert("x")</script><img src=x onerror=alert(1)> javascript:alert(1)'
    cells = [fixtures.cell("title", "A", value, [fixtures.TITLE])]
    fields = [fixtures.field(fixtures.TITLE, [(value, "javascript:alert(1)")], ["title"])]
    path = fixtures.build_data_file(
        tmp_path / "script" / "testing.sqlite3",
        collections=[fixtures.collection("solo", "A collection alone", 0, workbook="solo.xlsx")],
        records=[fixtures.record("solo", "1", title=value, series="s", cells=cells, fields=fields)],
    )
    client = make_client(path, signoffs_path)

    for address in ("/r/1", "/c/solo", "/"):
        found = page(client.get(address))
        assert all((s.get("src") or "").startswith("/static/") for s in found.all("script"))
        assert found.all("img") == []
        assert not [a for a in found.all("a") if a.get("href", "").startswith("javascript")]


# --- a record: what was imported ------------------------------------------------------


def test_a_record_shows_every_imported_field_with_its_label_and_values(client):
    imported = page(client.get(f"/r/{RICH}")).one(id="imported")

    fields = imported.all(data_pointer=True, data_field=True)
    assert [f["data-pointer"] for f in fields] == [
        "/metadata/title",
        "/metadata/resource_type",
        "/metadata/creators",
        "/metadata/publication_date",
        "/metadata/description",
        "/custom_fields/journal:journal",
        "/metadata/rights",
        "/metadata/identifiers/import-recid",
    ]
    journal = imported.one(data_field=True, data_pointer="/custom_fields/journal:journal")
    assert "Journal" in journal.text
    assert "Title: Journal of Estuarine Ornithology" in journal.text
    assert "Volume: 12" in journal.text
    rights = imported.one(data_field=True, data_pointer="/metadata/rights")
    assert "Creative Commons Attribution 4.0 International" in rights.text


def test_each_imported_field_names_the_columns_it_came_from(client):
    imported = page(client.get(f"/r/{RICH}")).one(id="imported")

    creators = imported.one(data_field=True, data_pointer="/metadata/creators")
    for column in ("author1_fname", "author1_lname", "author1_institution"):
        assert column in creators.text
    assert creators["data-columns"].split() == [
        "author1_fname",
        "author1_lname",
        "author1_institution",
    ]
    assert "abstract" in imported.one(data_field=True, data_pointer="/metadata/description").text


def test_columns_that_are_blank_in_this_row_are_set_apart_from_the_filled_ones(client):
    imported = page(client.get(f"/r/{RICH}")).one(id="imported")

    creators = imported.one(data_field=True, data_pointer="/metadata/creators")
    aside = creators.one("details")
    filled = [e["data-from"] for e in creators.all(data_from=True) if e not in aside.all()]
    assert filled == ["author1_fname", "author1_lname"]
    assert [e["data-from"] for e in aside.all(data_from=True)] == ["author1_institution"]
    assert [e.text for e in creators.all(data_from="author1_fname")[0].all(data_letter=True)] == [
        "B"
    ]
    title = imported.one(data_field=True, data_pointer="/metadata/title")
    assert title.all("details") == []


def test_an_imported_value_with_an_address_is_a_link(client):
    imported = page(client.get(f"/r/{RICH}")).one(id="imported")

    creators = imported.one(data_field=True, data_pointer="/metadata/creators")
    link = creators.one("a", href="https://orcid.example/0000-0001")
    assert "Quillfeather, Ottoline" in link.text


def test_markup_in_an_imported_value_is_shown_as_text(client):
    imported = page(client.get(f"/r/{RICH}")).one(id="imported")

    description = imported.one(data_field=True, data_pointer="/metadata/description")
    assert "<b>Counts</b> of rails & sparrows over nine seasons." in description.text
    assert description.all("b") == []


def test_the_cells_and_the_fields_carry_what_ties_them_together(client):
    found = page(client.get(f"/r/{RICH}"))

    abstract = found.one(id="source").one(data_column="abstract")
    assert abstract["data-targets"].split() == ["/metadata/description"]
    description = found.one(id="imported").one(
        data_field=True, data_pointer="/metadata/description"
    )
    assert description["data-columns"].split() == ["abstract"]
    assert found.one(id="source").one(data_column="submitted_by")["data-targets"] == ""


def test_each_cell_points_at_the_fields_it_fed_and_each_field_at_its_cells(client):
    found = page(client.get(f"/r/{RICH}"))
    source, imported = found.one(id="source"), found.one(id="imported")

    def linked_from(element) -> set[str]:
        return set(element["data-links"].split())

    first_name = source.one(data_column="author1_fname")
    last_name = source.one(data_column="author1_lname")
    creators = imported.one(data_field=True, data_pointer="/metadata/creators")
    assert linked_from(first_name) == {creators["id"]}
    assert linked_from(creators) == {first_name["id"], last_name["id"]}
    address = source.one(data_column="fulltext_url")
    files = found.one(id="files")
    assert linked_from(address) == {"files"}
    assert linked_from(files) == {address["id"]}
    assert linked_from(source.one(data_column="submitted_by")) == set()
    assert linked_from(imported.one(data_field=True, data_pointer="/metadata/rights")) == set()
    ids = [e["id"] for e in found.all(id=True)]
    assert len(ids) == len(set(ids))


def test_a_column_named_in_several_words_is_still_tied_to_its_field(tmp_path, signoffs_path):
    cells = [
        fixtures.cell("Full Title", "A", "Words apart", [fixtures.TITLE]),
        fixtures.cell("Title", "B", "A different column"),
        fixtures.cell("Date Issued", "C", "1999", []),
    ]
    fields = [
        fixtures.field(fixtures.TITLE, ["Words apart"], ["Full Title"]),
        fixtures.field(fixtures.DATE, ["1999"], ["Date Issued"]),
    ]
    path = fixtures.build_data_file(
        tmp_path / "words" / "testing.sqlite3",
        collections=[fixtures.collection("solo", "A collection alone", 0, workbook="solo.xlsx")],
        records=[
            fixtures.record(
                "solo", "1", title="Words apart", series="s", cells=cells, fields=fields
            )
        ],
    )

    found = page(make_client(path, signoffs_path).get("/r/1"))

    full_title = found.one(data_column="Full Title")
    title = found.one(data_field=True, data_pointer="/metadata/title")
    date = found.one(data_field=True, data_pointer="/metadata/publication_date")
    assert full_title["data-links"].split() == [title["id"]]
    assert title["data-links"].split() == [full_title["id"]]
    assert found.one(data_column="Title")["data-links"] == ""
    assert date["data-links"].split() == [found.one(data_column="Date Issued")["id"]]


def test_a_record_lists_its_files_with_links_that_open_in_a_new_tab(client):
    files = page(client.get(f"/r/{RICH}")).one(id="files")

    base = f"{fixtures.SERVER}/records/lty7001-x9k2m/files"
    entries = files.all(data_file=True)
    assert [e["data-file"] for e in entries] == [
        "birds.pdf",
        "marsh-at-dawn.jpg",
        "rail-call.mp3",
        "transect-walk.mp4",
    ]
    pdf = entries[0]
    link = pdf.one("a", href=f"{base}/birds.pdf")
    assert link["target"] == "_blank"
    assert "birds.pdf" in pdf.text
    assert "application/pdf" in pdf.text
    assert "2.3 MB" in pdf.text
    assert "50 MB" in entries[3].text or "50.0 MB" in entries[3].text
    assert pdf.all("img") == [] and pdf.all("audio") == [] and pdf.all("video") == []


def test_a_record_with_parts_of_its_description_left_out_is_still_shown(tmp_path, signoffs_path):
    path = fixtures.sparse_data_file(tmp_path / "sparse" / "testing.sqlite3")
    client = make_client(path, signoffs_path)

    response = client.get("/r/1")
    found = page(response)

    assert response.status_code == 200
    assert [(c["data-column"], c["data-fate"]) for c in found.all(data_column=True)] == [
        ("title", "not-imported"),
        ("notes", "not-imported"),
        ("publication_date", "imported"),
    ]
    went = found.one(data_column="publication_date").one(data_target=True)
    assert went["data-present"] == "yes"
    assert "/metadata/publication_date" in went.text  # a field with no name goes by its pointer
    fields = found.all(data_field=True)
    assert [(f["data-pointer"], f["data-columns"]) for f in fields] == [
        ("/metadata/title", ""),
        ("/metadata/publication_date", ""),
        ("/metadata/subjects", "keywords"),
    ]
    assert [len(f.one("ul").all("li")) for f in fields] == [0, 1, 0]
    assert "1999" in fields[1].text
    assert [f["data-file"] for f in found.all(data_file=True)] == [
        "no-type.bin",
        "no-size.bin",
        "bare.bin",
    ]
    assert page(sign(client, 1, "checked", initials="MPE")).one(data_signoff="MPE")


def test_a_file_says_its_type_and_its_size_or_whichever_is_known(tmp_path, signoffs_path):
    path = fixtures.sparse_data_file(tmp_path / "sparse" / "testing.sqlite3")
    files = page(make_client(path, signoffs_path).get("/r/1")).one(id="files")

    def said(name: str) -> str:
        return files.one(data_file=name).text.removeprefix(name).strip()

    assert said("no-type.bin") == "4.9 KB"
    assert said("no-size.bin") == "application/octet-stream"
    assert said("bare.bin") == ""


def test_images_are_shown_and_audio_and_video_load_nothing_until_played(client):
    files = page(client.get(f"/r/{RICH}")).one(id="files")
    base = f"{fixtures.SERVER}/records/lty7001-x9k2m/files"

    image = files.one(data_file="marsh-at-dawn.jpg").one("img")
    assert image["src"] == f"{base}/marsh-at-dawn.jpg"
    assert image["loading"] == "lazy"
    audio = files.one(data_file="rail-call.mp3").one("audio")
    assert audio["preload"] == "none" and "controls" in audio.attrs
    assert audio.get("src") == f"{base}/rail-call.mp3" or audio.all(
        "source", src=f"{base}/rail-call.mp3"
    )
    video = files.one(data_file="transect-walk.mp4").one("video")
    assert video["preload"] == "none" and "controls" in video.attrs
    assert video.get("src") == f"{base}/transect-walk.mp4" or video.all(
        "source", src=f"{base}/transect-walk.mp4"
    )


def test_files_that_need_a_login_are_linked_and_not_shown(tmp_path, signoffs_path):
    files = [
        fixtures.file_entry("olo1-x9k2m", "plate.png", 2048, "image/png", "image"),
        fixtures.file_entry("olo1-x9k2m", "talk.mp3", 4096, "audio/mpeg", "audio"),
        fixtures.file_entry("olo1-x9k2m", "walk.mp4", 8192, "video/mp4", "video"),
    ]
    restricted = fixtures.record(
        "solo",
        "1",
        title="Kept back",
        series="s",
        files=files,
        files_note="The files of this record are restricted: the links need a login.",
    )
    path = fixtures.build_data_file(
        tmp_path / "restricted" / "testing.sqlite3",
        collections=[fixtures.collection("solo", "A collection alone", 0, workbook="solo.xlsx")],
        records=[restricted],
    )

    found = page(make_client(path, signoffs_path).get("/r/1")).one(id="files")

    assert [e["data-file"] for e in found.all(data_file=True)] == [
        "plate.png",
        "talk.mp3",
        "walk.mp4",
    ]
    assert len(found.all("a", target="_blank")) >= 3
    assert "The files of this record are restricted: the links need a login." in found.text
    assert found.all("img") == [] and found.all("audio") == [] and found.all("video") == []


def test_the_files_say_which_columns_they_came_from(client):
    found = page(client.get(f"/r/{RICH}"))

    files = found.one(id="files")
    assert "fulltext_url" in files.text
    assert files["data-columns"].split() == ["fulltext_url"]
    assert files["data-pointer"] == "/files"


def test_a_note_about_the_files_is_shown(client):
    files = page(client.get(f"/r/{MEADOWS}")).one(id="files")

    assert "The files of this record are restricted: the links need a login." in files.text
    assert files.all(data_file=True) == []


def test_a_record_links_to_the_live_record_in_a_new_tab(client):
    found = page(client.get(f"/r/{RICH}"))

    links = found.all("a", href=f"{fixtures.SERVER}/records/lty7001-x9k2m")
    assert links and all(link["target"] == "_blank" for link in links)


def test_a_record_page_names_its_record_and_its_collection(client):
    found = page(client.get(f"/r/{RICH}"))

    assert "Tidal marsh birds of the northern estuary" in found.one("h1").text
    assert found.all("a", href=f"/c/{FACULTY}")
    assert found.one(id="status")["data-status"] == "todo"


# --- a record: getting about -----------------------------------------------------------


def test_a_record_links_to_the_ones_before_and_after_it_in_its_collection(client):
    found = page(client.get(f"/r/{LICHENS}"))

    assert {a["href"] for a in found.all("a", rel="prev")} == {f"/r/{RICH}"}
    assert {a["href"] for a in found.all("a", rel="next")} == {f"/r/{HEDGEROWS}"}


def test_the_first_record_has_nothing_before_it_and_the_last_nothing_after(client):
    first = page(client.get(f"/r/{RICH}"))
    last = page(client.get(f"/r/{MOTHS}"))

    assert first.all("a", rel="prev") == []
    assert {a["href"] for a in first.all("a", rel="next")} == {f"/r/{LICHENS}"}
    assert last.all("a", rel="next") == []  # the next record belongs to another collection
    assert {a["href"] for a in last.all("a", rel="prev")} == {f"/r/{HEDGEROWS}"}


def test_a_record_links_to_the_next_one_still_to_do(client):
    as_tester(client, "MPE")
    sign(client, LICHENS, "checked")
    sign(client, HEDGEROWS, "problem", "no author")

    found = page(client.get(f"/r/{RICH}"))

    assert {a["href"] for a in found.all("a", data_nav="next-todo")} == {f"/r/{MOTHS}"}


def test_when_nothing_else_is_to_do_there_is_no_such_link(client):
    as_tester(client, "MPE")
    for record_id in (LICHENS, HEDGEROWS, MOTHS):
        sign(client, record_id, "checked")

    found = page(client.get(f"/r/{RICH}"))

    assert found.all("a", data_nav="next-todo") == []


# --- initials -------------------------------------------------------------------------


def test_posting_initials_keeps_them_in_a_long_lived_cookie(client):
    response = client.post("/initials", data={"initials": "mpe"})

    [cookie] = [c for c in response.headers.getlist("Set-Cookie") if c.startswith("initials=")]
    assert cookie.startswith("initials=MPE;")
    assert "SameSite=Lax" in cookie
    assert int(re.search(r"Max-Age=(\d+)", cookie).group(1)) >= 60 * 60 * 24 * 90


def test_later_pages_show_whose_initials_are_in_use(client):
    as_tester(client, "mpe")

    for address in ("/", f"/c/{FACULTY}", f"/r/{RICH}", "/problems", "/coverage"):
        assert page(client.get(address)).one(data_signing_as=True).text == "MPE"


def test_before_initials_are_given_nobody_is_named(client):
    assert page(client.get("/")).all(data_signing_as=True) == []


def test_posting_initials_goes_back_to_the_page_it_came_from(client):
    response = client.post("/initials", data={"initials": "MPE", "next": f"/r/{LICHENS}"})

    assert response.status_code in (302, 303)
    assert response.headers["Location"] == f"/r/{LICHENS}"


@pytest.mark.parametrize(
    "target",
    [
        "https://elsewhere.example/",
        "//elsewhere.example/",
        "elsewhere",
        "/\\elsewhere",
        "/\t/elsewhere.example/",  # a browser drops tabs and line ends from an address
        "/\n/elsewhere.example/",
        "/\r/elsewhere.example/",
        "\t//elsewhere.example/",
        " //elsewhere.example/",
        "javascript:alert(1)",
    ],
)
def test_posting_initials_never_leads_off_the_site(client, target):
    response = client.post("/initials", data={"initials": "MPE", "next": target})

    assert response.headers["Location"] == "/"


def return_address(found) -> str:
    """Where the masthead's initials form says to go back to."""
    return found.one("form", action="/initials").one("input", name="next")["value"]


def test_the_initials_form_comes_back_to_the_page_it_is_on(client):
    for address in ("/", f"/c/{FACULTY}?status=todo&series=fac_journ", f"/r/{RICH}", "/coverage"):
        assert return_address(page(client.get(address))) == address


def test_the_initials_form_never_offers_an_address_off_the_site(client):
    response = client.get("/", environ_overrides={"PATH_INFO": "//elsewhere.example/x"})

    address = return_address(page(response))
    assert response.status_code == 404
    assert address.startswith("/") and not address.startswith("//")


@pytest.mark.parametrize(
    "sent",
    [
        {"status": "problem", "note": ""},  # refused: a problem needs a note
        {"status": "checked", "initials": "not initials"},  # refused: not initials
        {"status": ""},  # nothing chosen
    ],
)
def test_after_a_sign_off_is_sent_back_the_initials_form_returns_to_the_record(client, sent):
    as_tester(client, "MPE")
    answer = client.post(f"/r/{RICH}/signoff", data={**shown(client, RICH), **sent})

    address = return_address(page(answer))
    back = client.post("/initials", data={"initials": "JQ", "next": address})

    assert address == f"/r/{RICH}"
    assert back.headers["Location"] == f"/r/{RICH}"
    assert client.get(back.headers["Location"]).status_code == 200
    assert export_rows(client) == []


def test_after_a_record_has_changed_the_initials_form_returns_to_where_it_now_is(
    client, tmp_path, signoffs_path
):
    seen = shown(client, LICHENS)
    again = fixtures.small_data_file(
        tmp_path / "again" / "testing.sqlite3", records=fixtures.small_records()[1:]
    )
    later = make_client(again, signoffs_path)

    moved = later.post(f"/r/{LICHENS}/signoff", data={**seen, "status": "checked"})
    gone = later.post(f"/r/{RICH}/signoff", data={**shown(client, RICH), "status": "checked"})
    unsaid = later.post(f"/r/{RICH}/signoff", data={"status": "checked"})

    assert (moved.status_code, gone.status_code, unsaid.status_code) == (409, 409, 409)
    assert return_address(page(moved)) == f"/r/{LICHENS - 1}"
    assert return_address(page(gone)) == f"/c/{FACULTY}"
    assert return_address(page(unsaid)) == "/"


@pytest.mark.parametrize("typed", ["", "abcdefg", "m.p.e", "<b>"])
def test_initials_that_will_not_do_are_refused_and_asked_for_again(client, typed):
    response = client.post("/initials", data={"initials": typed})

    assert response.status_code == 400
    assert not [c for c in response.headers.getlist("Set-Cookie") if c.startswith("initials=M")]
    form = page(response).one("form", action="/initials")
    assert form.one("input", name="initials")
    assert page(client.get("/")).all(data_signing_as=True) == []


def test_the_initials_can_be_changed_from_any_page(client):
    as_tester(client, "MPE")
    found = page(client.get(f"/r/{RICH}"))
    form = found.one("form", action="/initials")
    assert form["method"].lower() == "post"
    assert form.one("input", name="initials")

    as_tester(client, "JQ")

    assert page(client.get("/")).one(data_signing_as=True).text == "JQ"


def test_a_cookie_that_does_not_hold_initials_is_ignored(client):
    client.set_cookie("initials", "<script>")

    found = page(client.get(f"/r/{RICH}"))

    assert found.all(data_signing_as=True) == []
    assert found.one("form", action=f"/r/{RICH}/signoff").one("input", name="initials")


# --- signing off ------------------------------------------------------------------------


def test_the_sign_off_form_asks_for_initials_only_until_they_are_known(client):
    before = page(client.get(f"/r/{RICH}")).one("form", action=f"/r/{RICH}/signoff")
    as_tester(client, "MPE")
    after = page(client.get(f"/r/{RICH}")).one("form", action=f"/r/{RICH}/signoff")

    assert before["method"].lower() == "post"
    assert before.one("input", name="initials")
    assert after.all("input", name="initials") == []
    for form in (before, after):
        assert form.all(name="note")
        offered = {b.get("value") for b in form.all("button", name="status")} | {
            i.get("value") for i in form.all("input", name="status")
        }
        assert {"checked", "problem"} <= offered


def test_checking_a_record_shows_the_initials_and_the_status(client):
    as_tester(client, "MPE")

    response = sign(client, RICH, "checked")
    found = page(response)

    assert response.status_code == 200
    assert found.one(id="status")["data-status"] == "checked"
    entry = found.one(id="signoffs").one(data_signoff="MPE")
    assert entry["data-status"] == "checked"
    assert entry["data-in-date"] == "yes"
    assert "MPE" in entry.text
    assert entry.all("time", datetime=True)


def test_a_sign_off_answers_with_a_redirect_so_reloading_does_not_sign_twice(client):
    as_tester(client, "MPE")

    response = client.post(f"/r/{RICH}/signoff", data={**shown(client, RICH), "status": "checked"})

    assert response.status_code == 303
    assert response.headers["Location"].startswith(f"/r/{RICH}")


def test_a_check_can_carry_a_note(client):
    as_tester(client, "MPE")

    found = page(sign(client, RICH, "checked", "compared with the PDF as well"))

    assert "compared with the PDF as well" in found.one(data_signoff="MPE").text


def test_initials_typed_with_a_first_sign_off_are_kept_for_the_next(client):
    found = page(sign(client, RICH, "checked", initials="jq"))

    assert found.one(data_signoff="JQ")["data-status"] == "checked"
    assert found.one(data_signing_as=True).text == "JQ"
    assert page(sign(client, LICHENS, "checked")).one(data_signoff="JQ")


def test_signing_without_initials_asks_for_them_and_records_nothing(client):
    response = sign(client, RICH, "checked")
    found = page(response)

    assert response.status_code == 400
    assert found.one("form", action=f"/r/{RICH}/signoff").one("input", name="initials")
    assert found.all(role="alert")
    assert found.one(id="status")["data-status"] == "todo"
    assert export_rows(client) == []


def test_signing_with_initials_that_will_not_do_records_nothing(client):
    response = sign(client, RICH, "checked", initials="not initials")

    assert response.status_code == 400
    assert export_rows(client) == []


def test_a_problem_without_a_note_is_refused_and_says_so(client):
    as_tester(client, "MPE")

    response = sign(client, RICH, "problem", "   ")
    found = page(response)

    assert response.status_code == 400
    assert found.all(role="alert")
    assert found.one(id="status")["data-status"] == "todo"
    assert found.all(data_signoff=True) == []
    assert export_rows(client) == []


def test_a_refused_sign_off_keeps_what_was_typed(client):
    response = sign(client, RICH, "checked", "the year looks wrong to me", initials="x y z")

    form = page(response).one("form", action=f"/r/{RICH}/signoff")
    assert "the year looks wrong to me" in form.one("textarea", name="note").text


def test_initials_typed_with_a_refused_sign_off_are_still_in_the_form(client):
    response = sign(client, RICH, "problem", "", initials="jq")

    form = page(response).one("form", action=f"/r/{RICH}/signoff")
    assert response.status_code == 400
    assert form.one("input", name="initials")["value"] == "jq"

    again = client.post(
        f"/r/{RICH}/signoff",
        data={**shown(client, RICH), "status": "problem", "note": "no date", "initials": "jq"},
        follow_redirects=True,
    )
    assert page(again).one(data_signoff="JQ")["data-status"] == "problem"


# Pressing Enter in a field sends a form as if its first submit control had
# been pressed. In the sign-off form that must sign nothing.

SIGNING = {"checked", "problem", "withdrawn"}


def submit_controls(form) -> list:
    """The controls that send a form, in the order a browser finds them."""
    return [
        element
        for element in form.walk()
        if (element.tag == "button" and element.get("type", "submit") == "submit")
        or (element.tag == "input" and element.get("type") in ("submit", "image"))
    ]


def sent_by_enter(form) -> dict:
    """What the form's default control adds to what is sent."""
    first = submit_controls(form)[0]
    return {first["name"]: first.get("value", "")} if first.get("name") else {}


@pytest.mark.parametrize("signed_before", [False, True])
def test_the_sign_off_forms_default_control_is_not_one_that_signs(client, signed_before):
    if signed_before:
        as_tester(client, "MPE")
        sign(client, RICH, "checked")

    form = page(client.get(f"/r/{RICH}")).one("form", action=f"/r/{RICH}/signoff")

    assert sent_by_enter(form).get("status", "") not in SIGNING
    offered = {b.get("value") for b in form.all("button", name="status")}
    assert {"checked", "problem"} <= offered
    assert ("withdrawn" in offered) == signed_before


def test_pressing_enter_after_typing_initials_keeps_them_and_signs_nothing(client):
    form = page(client.get(f"/r/{RICH}")).one("form", action=f"/r/{RICH}/signoff")

    response = client.post(
        f"/r/{RICH}/signoff",
        data={**shown(client, RICH), "initials": "jq", "note": "", **sent_by_enter(form)},
    )
    found = page(response)

    assert response.status_code == 200
    assert export_rows(client) == []
    assert [c for c in response.headers.getlist("Set-Cookie") if c.startswith("initials=JQ;")]
    assert found.one(id="status")["data-status"] == "todo"
    assert found.one(data_signing_as=True).text == "JQ"
    again = found.one("form", action=f"/r/{RICH}/signoff")
    assert again.all(data_choose=True)
    assert again.all("input", name="initials") == []
    assert page(sign(client, RICH, "checked")).one(data_signoff="JQ")


@pytest.mark.parametrize("sent", [{"status": ""}, {}, {"status": "approved"}])
def test_a_form_sent_without_a_kind_of_sign_off_records_nothing(client, sent):
    as_tester(client, "MPE")

    response = client.post(
        f"/r/{RICH}/signoff",
        data={**shown(client, RICH), "note": "the year looks wrong to me", **sent},
        follow_redirects=True,
    )
    form = page(response).one("form", action=f"/r/{RICH}/signoff")

    assert response.status_code == 200
    assert export_rows(client) == []
    assert form.all(data_choose=True)
    assert "the year looks wrong to me" in form.one("textarea", name="note").text


def test_the_form_asks_for_a_choice_only_after_it_was_sent_without_one(client):
    form = page(client.get(f"/r/{RICH}")).one("form", action=f"/r/{RICH}/signoff")

    assert form.all(data_choose=True) == []


def test_a_problem_with_a_note_shows_on_the_record_and_on_the_problem_list(client):
    as_tester(client, "MPE")

    found = page(sign(client, LICHENS, "problem", "the title is cut short"))

    assert found.one(id="status")["data-status"] == "problem"
    entry = found.one(data_signoff="MPE")
    assert entry["data-status"] == "problem"
    assert "the title is cut short" in entry.text
    problems = page(client.get("/problems"))
    [listed] = problems.all(data_problem=True)
    assert "Lichens on slate roofs" in listed.text
    assert "the title is cut short" in listed.text
    assert "MPE" in listed.text
    assert listed.all("a", href=f"/r/{LICHENS}")
    assert listed.all("time", datetime=True)


def test_a_note_is_shown_as_text(client):
    as_tester(client, "MPE")

    found = page(sign(client, LICHENS, "problem", "<em>wrong</em> & odd"))

    entry = found.one(data_signoff="MPE")
    assert "<em>wrong</em> & odd" in entry.text
    assert entry.all("em") == []
    listed = page(client.get("/problems")).one(data_problem=True)
    assert "<em>wrong</em> & odd" in listed.text and listed.all("em") == []


def test_the_problem_list_is_empty_until_there_is_a_problem(client):
    as_tester(client, "MPE")
    sign(client, RICH, "checked")

    response = client.get("/problems")

    assert response.status_code == 200
    assert page(response).all(data_problem=True) == []


def test_two_testers_can_sign_one_record(client):
    as_tester(client, "MPE")
    sign(client, RICH, "checked")
    as_tester(client, "JQ")

    found = page(sign(client, RICH, "problem", "wrong year"))

    assert [e["data-signoff"] for e in found.all(data_signoff=True)] == ["MPE", "JQ"]
    assert found.one(id="status")["data-status"] == "problem"


def test_a_tester_can_change_their_mind(client):
    as_tester(client, "MPE")
    sign(client, RICH, "problem", "no abstract")

    found = page(sign(client, RICH, "checked", "it is there after all"))

    [entry] = found.all(data_signoff=True)
    assert entry["data-status"] == "checked"
    assert found.one(id="status")["data-status"] == "checked"
    assert page(client.get("/problems")).all(data_problem=True) == []


def test_a_tester_can_withdraw_their_own_sign_off(client):
    as_tester(client, "MPE")
    sign(client, LICHENS, "problem", "the title is cut short")
    offered = page(client.get(f"/r/{LICHENS}"))
    assert offered.all("button", name="status", value="withdrawn")

    found = page(sign(client, LICHENS, "withdrawn"))

    assert found.all(data_signoff=True) == []
    assert found.one(id="status")["data-status"] == "todo"
    assert page(client.get("/problems")).all(data_problem=True) == []


def test_withdrawing_is_offered_only_to_a_tester_who_has_signed(client):
    as_tester(client, "MPE")
    sign(client, RICH, "checked")
    as_tester(client, "JQ")

    found = page(client.get(f"/r/{RICH}"))

    assert found.all("button", name="status", value="withdrawn") == []


def test_withdrawing_what_was_never_signed_records_nothing(client):
    as_tester(client, "MPE")

    sign(client, RICH, "withdrawn")

    assert export_rows(client) == []


# Any tester can set another tester's sign-off aside: mark a problem as
# resolved, or remove a check. The button is beside the sign-off, and is sent
# with the record's own sign-off form.


def aside_button(found: Element, initials: str) -> Element:
    """The button beside one tester's sign-off that sets it aside."""
    return found.one(data_signoff=initials).one("button", data_set_aside=True)


def press(client, record_id, button: Element, note="", **more):
    """Press a set-aside button as a browser does: the form it belongs to is
    sent, to the address the button names, with the button's own value."""
    form = page(client.get(f"/r/{record_id}")).one("form", id=button["form"])
    sent = {i["name"]: i["value"] for i in form.all("input", type="hidden")}
    return client.post(
        button["formaction"],
        data={**sent, button["name"]: button["value"], "note": note, **more},
        follow_redirects=True,
    )


def set_aside(client, record_id, whose: str, note="", **more):
    """Set aside the sign-off that the tester `whose` made on a record."""
    button = aside_button(page(client.get(f"/r/{record_id}")), whose)
    return press(client, record_id, button, note, **more)


def reported_by_is(client, record_id=LICHENS):
    """IS reports a problem on a record; the client is then MPE's."""
    as_tester(client, "IS")
    sign(client, record_id, "problem", "the title is cut short")
    return as_tester(client, "MPE")


def test_another_testers_problem_can_be_marked_resolved(client):
    reported_by_is(client)
    sign(client, LICHENS, "checked")

    found = page(set_aside(client, LICHENS, "IS"))

    assert found.one(id="status")["data-status"] == "checked"
    assert found.one(data_signoff="IS")["data-aside"] == "MPE"
    assert found.one(data_signoff="IS")["data-status"] == "problem"
    assert "the title is cut short" in found.one(data_signoff="IS").text
    assert page(client.get("/problems")).all(data_problem=True) == []
    listed = page(client.get(f"/c/{FACULTY}"))
    assert listed.one(data_record=str(LICHENS))["data-status"] == "checked"
    overall = page(client.get("/")).one(data_progress="all")
    assert (overall["data-problem"], overall["data-checked"]) == ("0", "1")


def test_the_list_of_records_shows_a_sign_off_that_was_set_aside_as_such(client):
    reported_by_is(client)
    sign(client, LICHENS, "checked")
    as_tester(client, "JQ")
    sign(client, RICH, "checked")
    as_tester(client, "MPE")
    before = page(client.get(f"/c/{FACULTY}")).one(data_record=str(LICHENS))
    assert before.one(data_signer="IS").get("data-aside") is None

    set_aside(client, LICHENS, "IS")
    set_aside(client, RICH, "JQ")

    listed = page(client.get(f"/c/{FACULTY}"))
    resolved = listed.one(data_record=str(LICHENS))
    assert resolved.one(data_signer="IS")["data-aside"] == "MPE"
    assert resolved.one(data_signer="IS")["data-status"] == "problem"
    assert resolved.one(data_signer="MPE").get("data-aside") is None
    assert listed.one(data_record=str(RICH)).one(data_signer="JQ")["data-aside"] == "MPE"


def test_a_problem_resolved_on_a_record_nobody_has_checked_leaves_it_to_do(client):
    reported_by_is(client)

    found = page(set_aside(client, LICHENS, "IS"))

    assert found.one(id="status")["data-status"] == "todo"


def test_another_testers_check_can_be_removed(client):
    as_tester(client, "IS")
    sign(client, RICH, "checked")
    as_tester(client, "MPE")

    found = page(set_aside(client, RICH, "IS"))

    assert found.one(id="status")["data-status"] == "todo"
    assert found.one(data_signoff="IS")["data-aside"] == "MPE"


def test_setting_aside_answers_with_a_redirect_so_reloading_does_not_send_it_twice(client):
    reported_by_is(client)
    button = aside_button(page(client.get(f"/r/{LICHENS}")), "IS")

    response = client.post(
        button["formaction"], data={**shown(client, LICHENS), button["name"]: button["value"]}
    )

    assert response.status_code == 303
    assert response.headers["Location"].startswith(f"/r/{LICHENS}")


def test_the_button_is_on_other_testers_standing_sign_offs_only(client):
    reported_by_is(client)
    sign(client, LICHENS, "checked")

    found = page(client.get(f"/r/{LICHENS}"))

    assert found.one(data_signoff="IS").all("button", data_set_aside=True)
    assert found.one(data_signoff="MPE").all("button", data_set_aside=True) == []
    assert found.one(data_signoff="IS").get("data-aside") is None
    after = page(set_aside(client, LICHENS, "IS"))
    assert after.all("button", data_set_aside=True) == []


def test_a_tester_who_has_given_no_initials_is_offered_the_button_too(
    client, data_path, signoffs_path
):
    reported_by_is(client)
    stranger = make_client(data_path, signoffs_path)

    found = page(stranger.get(f"/r/{LICHENS}"))

    assert aside_button(found, "IS")


def test_the_note_typed_goes_with_the_resolution(client):
    reported_by_is(client)

    found = page(set_aside(client, LICHENS, "IS", "title corrected in the workbook"))

    assert "title corrected in the workbook" in found.one(data_signoff="IS").text
    [row] = export_rows(client)
    assert row["set_aside_note"] == "title corrected in the workbook"


def test_setting_aside_without_initials_asks_for_them_and_records_nothing(
    client, data_path, signoffs_path
):
    reported_by_is(client)
    stranger = make_client(data_path, signoffs_path)

    response = set_aside(stranger, LICHENS, "IS")
    found = page(response)

    assert response.status_code == 400
    assert found.all(role="alert")
    assert found.one("form", action=f"/r/{LICHENS}/signoff").one("input", name="initials")
    assert found.one(id="status")["data-status"] == "problem"
    assert export_rows(client)[0]["set_aside_by"] == ""


def test_initials_typed_with_it_are_used_and_remembered(client, data_path, signoffs_path):
    reported_by_is(client)
    stranger = make_client(data_path, signoffs_path)

    found = page(set_aside(stranger, LICHENS, "IS", initials="jq"))

    assert found.one(data_signoff="IS")["data-aside"] == "JQ"
    assert found.one(data_signing_as=True).text == "JQ"
    assert page(sign(stranger, RICH, "checked")).one(data_signoff="JQ")


def test_setting_aside_from_a_page_of_an_earlier_data_file_records_nothing(
    client, tmp_path, signoffs_path
):
    reported_by_is(client)
    button = aside_button(page(client.get(f"/r/{LICHENS}")), "IS")
    seen = shown(client, LICHENS)
    records = fixtures.small_records()
    records[1]["source"][0]["value"] = "Lichens on slate roofs and walls"
    later = as_tester(remade(tmp_path, signoffs_path, records), "MPE")

    response = later.post(button["formaction"], data={**seen, button["name"]: button["value"]})

    assert response.status_code == 409
    assert page(response).one("a", data_record_now=True)["href"] == f"/r/{LICHENS}"
    assert export_rows(later)[0]["set_aside_by"] == ""
    assert page(later.get(f"/r/{LICHENS}")).one(id="status")["data-status"] == "problem"


def test_setting_aside_for_a_record_that_is_not_there_is_not_found(client):
    as_tester(client, "MPE")

    assert client.post("/r/999/set-aside", data={"signoff": "1"}).status_code == 404


@pytest.mark.parametrize("which", ["own", "already set aside", "abc", "9999", ""])
def test_a_sign_off_that_cannot_be_set_aside_is_refused_and_says_so(client, which):
    reported_by_is(client)
    button = aside_button(page(client.get(f"/r/{LICHENS}")), "IS")
    sent = {**shown(client, LICHENS), "signoff": button["value"]}
    if which == "own":
        as_tester(client, "IS")
    elif which == "already set aside":
        as_tester(client, "JQ")
        press(client, LICHENS, button, "resolved")
        as_tester(client, "MPE")
    else:
        sent["signoff"] = which

    response = client.post(button["formaction"], data=sent)
    found = page(response)

    assert response.status_code == 400
    assert found.all(role="alert")
    [row] = export_rows(client)
    assert row["set_aside_by"] == ("JQ" if which == "already set aside" else "")


def test_the_export_says_who_set_a_sign_off_aside_and_that_it_does_not_count(client):
    reported_by_is(client)
    sign(client, LICHENS, "checked")
    set_aside(client, LICHENS, "IS", "title corrected")

    rows = export_rows(client)

    assert [(r["initials"], r["status"], r["counts"], r["set_aside_by"]) for r in rows] == [
        ("IS", "problem", "no", "MPE"),
        ("MPE", "checked", "yes", ""),
    ]
    assert rows[0]["set_aside_at"].startswith("20")
    assert (rows[1]["set_aside_at"], rows[1]["set_aside_note"]) == ("", "")
    assert rows[0]["note"] == "the title is cut short"


def test_a_resolution_note_is_never_read_as_a_formula_when_the_export_is_opened(client):
    reported_by_is(client)

    found = page(set_aside(client, LICHENS, "IS", "=1+1"))

    assert export_rows(client)[0]["set_aside_note"] == "'=1+1"
    assert "=1+1" in found.one(data_signoff="IS").text


def test_a_resolution_note_is_shown_as_text(client):
    reported_by_is(client)

    found = page(set_aside(client, LICHENS, "IS", "<em>fixed</em> & done"))

    entry = found.one(data_signoff="IS")
    assert "<em>fixed</em> & done" in entry.text
    assert entry.all("em") == []


def test_a_record_that_changes_after_a_problem_was_resolved_is_to_be_checked_again(
    client, tmp_path, signoffs_path
):
    reported_by_is(client)
    sign(client, LICHENS, "checked")
    set_aside(client, LICHENS, "IS")
    records = fixtures.small_records()
    records[1]["source"][0]["value"] = "Lichens on slate roofs and walls"
    later = as_tester(remade(tmp_path, signoffs_path, records), "MPE")

    found = page(later.get(f"/r/{LICHENS}"))

    assert found.one(id="status")["data-status"] == "recheck"
    assert found.one(data_signoff="IS")["data-aside"] == "MPE"
    assert page(later.get("/problems")).all(data_problem=True) == []


def test_the_tester_whose_problem_was_resolved_can_report_it_again(client):
    reported_by_is(client)
    set_aside(client, LICHENS, "IS")
    as_tester(client, "IS")

    found = page(sign(client, LICHENS, "problem", "still cut short"))

    assert found.one(id="status")["data-status"] == "problem"
    assert found.one(data_signoff="IS").get("data-aside") is None
    assert len(page(client.get("/problems")).all(data_problem=True)) == 1


# A sign-off is for the record the tester was shown. The form carries that
# record's key and fingerprint; the data file may have been made again, with
# its ids handed out afresh, while the page was open.


def remade(tmp_path, signoffs_path, records):
    """The app after the data file was made again from `records`."""
    again = fixtures.small_data_file(tmp_path / "again" / "testing.sqlite3", records=records)
    return make_client(again, signoffs_path)


def test_a_sign_off_carrying_what_the_page_showed_is_recorded(client):
    seen = shown(client, LICHENS)

    response = client.post(
        f"/r/{LICHENS}/signoff", data={**seen, "status": "checked", "initials": "MPE"}
    )

    assert seen["key"] == f"{FACULTY}:7002"
    assert response.status_code == 303
    [row] = export_rows(client)
    assert (row["record_key"], row["status"]) == (f"{FACULTY}:7002", "checked")


def test_a_sign_off_for_another_records_key_is_refused_and_signs_neither(client):
    seen = shown(client, LICHENS)

    response = client.post(
        f"/r/{HEDGEROWS}/signoff", data={**seen, "status": "checked", "initials": "MPE"}
    )

    assert response.status_code == 409
    assert export_rows(client) == []
    for record_id in (LICHENS, HEDGEROWS):
        assert page(client.get(f"/r/{record_id}")).one(id="status")["data-status"] == "todo"


def test_a_sign_off_made_on_a_page_of_an_earlier_version_is_refused(
    client, tmp_path, signoffs_path
):
    seen = shown(client, LICHENS)
    records = fixtures.small_records()
    records[1]["source"][0]["value"] = "Lichens on slate roofs and walls"
    later = remade(tmp_path, signoffs_path, records)

    response = later.post(
        f"/r/{LICHENS}/signoff", data={**seen, "status": "checked", "initials": "MPE"}
    )

    assert response.status_code == 409
    assert export_rows(later) == []
    assert page(response).one("a", data_record_now=True)["href"] == f"/r/{LICHENS}"


@pytest.mark.parametrize("left_out", ["key", "fingerprint", "both"])
def test_a_sign_off_that_does_not_say_what_was_shown_is_refused(client, left_out):
    sent = {
        name: value for name, value in shown(client, RICH).items() if left_out not in (name, "both")
    }

    response = client.post(
        f"/r/{RICH}/signoff", data={**sent, "status": "checked", "initials": "MPE"}
    )

    assert response.status_code == 409
    assert export_rows(client) == []


def test_a_refused_sign_off_leads_to_the_record_wherever_it_now_is(client, tmp_path, signoffs_path):
    seen = shown(client, LICHENS)
    later = remade(tmp_path, signoffs_path, fixtures.small_records()[1:])  # ids move up by one

    response = later.post(
        f"/r/{LICHENS}/signoff", data={**seen, "status": "checked", "initials": "MPE"}
    )

    assert response.status_code == 409
    assert export_rows(later) == []
    assert page(response).one("a", data_record_now=True)["href"] == f"/r/{LICHENS - 1}"


def test_a_sign_off_for_an_id_that_is_gone_leads_to_the_record_too(client, tmp_path, signoffs_path):
    seen = shown(client, 7)
    later = remade(tmp_path, signoffs_path, fixtures.small_records()[1:])  # now six records

    response = later.post("/r/7/signoff", data={**seen, "status": "checked", "initials": "MPE"})

    assert response.status_code == 409
    assert export_rows(later) == []
    assert page(response).one("a", data_record_now=True)["href"] == "/r/6"


def test_a_refused_sign_off_for_a_record_that_has_left_the_sample_leads_to_its_collection(
    client, tmp_path, signoffs_path
):
    seen = shown(client, LICHENS)
    records = [r for r in fixtures.small_records() if r["source_id"] != "7002"]
    later = remade(tmp_path, signoffs_path, records)

    response = later.post(
        f"/r/{LICHENS}/signoff", data={**seen, "status": "checked", "initials": "MPE"}
    )
    found = page(response)

    assert response.status_code == 409
    assert export_rows(later) == []
    assert found.all("a", data_record_now=True) == []
    assert found.all("a", href=f"/c/{FACULTY}")


def test_a_refused_sign_off_gives_back_the_note_that_was_typed(client):
    seen = shown(client, LICHENS)

    response = client.post(
        f"/r/{HEDGEROWS}/signoff",
        data={**seen, "status": "problem", "note": "the year is <1899>", "initials": "MPE"},
    )

    assert response.status_code == 409
    assert page(response).one(data_note=True).text == "the year is <1899>"


# A form may only be sent from the app's own pages. The browser says where a
# form was sent from in Sec-Fetch-Site, and in Origin or Referer.

SIGN = {"status": "checked", "initials": "MPE"}


@pytest.fixture
def silent(data_path, signoffs_path):
    """A client that says nothing of where its requests come from."""
    return make_client(data_path, signoffs_path, origin=None)


@pytest.mark.parametrize("site", ["same-origin", "none"])
def test_a_form_sent_from_the_app_itself_is_accepted(silent, site):
    response = silent.post(
        f"/r/{RICH}/signoff",
        data={**SIGN, **shown(silent, RICH)},
        headers={"Sec-Fetch-Site": site},
    )

    assert response.status_code == 303
    assert len(export_rows(silent)) == 1


@pytest.mark.parametrize("site", ["cross-site", "same-site", "something-new"])
def test_a_form_sent_from_another_site_is_refused(silent, site):
    response = silent.post(
        f"/r/{RICH}/signoff",
        data=SIGN,
        headers={"Sec-Fetch-Site": site, "Origin": HERE, "Referer": f"{HERE}/r/{RICH}"},
    )

    assert response.status_code == 403
    assert export_rows(silent) == []


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": HERE},
        {"Origin": "https://localhost"},  # a proxy in front may be the one speaking https
        {"Referer": f"{HERE}/r/{RICH}?from=list"},
        {"Origin": HERE, "Referer": "https://elsewhere.example/"},  # Origin is the one believed
    ],
)
def test_an_older_browser_is_believed_when_it_names_the_apps_own_address(silent, headers):
    response = silent.post(
        f"/r/{RICH}/signoff", data={**SIGN, **shown(silent, RICH)}, headers=headers
    )

    assert response.status_code == 303
    assert len(export_rows(silent)) == 1


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "https://elsewhere.example"},
        {"Origin": "null"},
        {"Origin": "http://localhost:8000"},
        {"Origin": "http://localhost.elsewhere.example"},
        {"Origin": "https://elsewhere.example", "Referer": f"{HERE}/r/{RICH}"},
        {"Referer": "https://elsewhere.example/localhost"},
        {"Referer": "not an address"},
    ],
)
def test_a_form_that_does_not_name_the_apps_own_address_is_refused(silent, headers):
    response = silent.post(f"/r/{RICH}/signoff", data=SIGN, headers=headers)

    assert response.status_code == 403
    assert export_rows(silent) == []


def test_the_apps_own_address_is_the_one_the_request_was_sent_to(silent):
    there = "http://check.example:8443"

    accepted = silent.post(
        f"/r/{RICH}/signoff",
        data={**SIGN, **shown(silent, RICH)},
        base_url=there,
        headers={"Origin": "https://check.example:8443"},
    )
    refused = silent.post(
        f"/r/{LICHENS}/signoff", data=SIGN, base_url=there, headers={"Origin": HERE}
    )

    assert accepted.status_code == 303
    assert refused.status_code == 403


def test_initials_cannot_be_set_from_another_site_either(silent):
    refused = silent.post("/initials", data={"initials": "MPE"})
    foreign = silent.post(
        "/initials", data={"initials": "MPE"}, headers={"Sec-Fetch-Site": "cross-site"}
    )
    accepted = silent.post(
        "/initials", data={"initials": "MPE"}, headers={"Sec-Fetch-Site": "same-origin"}
    )

    assert (refused.status_code, foreign.status_code, accepted.status_code) == (403, 403, 303)
    assert not [c for c in refused.headers.getlist("Set-Cookie") if c.startswith("initials=")]


@pytest.mark.parametrize(
    "headers",
    [{}, {"Sec-Fetch-Site": "cross-site"}, {"Origin": "https://elsewhere.example"}],
)
def test_pages_can_be_opened_from_anywhere(silent, headers):
    for address in ("/", f"/r/{RICH}", "/export.csv"):
        assert silent.get(address, headers=headers).status_code == 200


def test_a_problem_reported_on_an_earlier_version_is_kept_and_marked(
    client, tmp_path, signoffs_path
):
    as_tester(client, "MPE")
    sign(client, LICHENS, "problem", "the title is cut short")
    sign(client, RICH, "checked")
    records = fixtures.small_records()
    records[1]["source"][0]["value"] = "Lichens on slate roofs and walls"
    again = fixtures.small_data_file(tmp_path / "again" / "testing.sqlite3", records=records)
    later = as_tester(make_client(again, signoffs_path), "MPE")

    found = page(later.get(f"/r/{LICHENS}"))

    assert found.one(id="status")["data-status"] == "problem"
    entry = found.one(data_signoff="MPE")
    assert entry["data-in-date"] == "no"
    assert "the title is cut short" in entry.text
    [problem] = page(later.get("/problems")).all(data_problem=True)
    assert problem["data-in-date"] == "no"
    assert problem.one(data_note=True).text == "the title is cut short"
    listed = page(later.get(f"/c/{FACULTY}"))
    assert listed.one(data_record=str(LICHENS))["data-status"] == "problem"
    assert listed.one(data_record=str(LICHENS))["data-changed"] == "yes"
    assert listed.one(data_record=str(RICH))["data-status"] == "checked"
    assert listed.one(data_record=str(RICH))["data-changed"] == "no"
    unchanged = page(later.get(f"/r/{RICH}")).one(data_signoff="MPE")
    assert unchanged["data-in-date"] == "yes"
    overall = page(later.get("/")).one(data_progress="all")
    assert (overall["data-problem"], overall["data-checked"], overall["data-recheck"]) == (
        "1", "1", "0",
    )


def test_a_problem_reported_on_the_record_as_it_is_is_not_marked(client):
    as_tester(client, "MPE")
    sign(client, LICHENS, "problem", "the title is cut short")

    [problem] = page(client.get("/problems")).all(data_problem=True)

    assert problem["data-in-date"] == "yes"


def test_a_record_checked_before_it_changed_is_to_be_checked_again(
    client, tmp_path, signoffs_path
):
    as_tester(client, "MPE")
    sign(client, LICHENS, "checked", "all in order")
    sign(client, RICH, "checked")
    records = fixtures.small_records()
    records[1]["source"][0]["value"] = "Lichens on slate roofs and walls"
    again = fixtures.small_data_file(tmp_path / "again" / "testing.sqlite3", records=records)
    later = as_tester(make_client(again, signoffs_path), "MPE")

    found = page(later.get(f"/r/{LICHENS}"))
    assert found.one(id="status")["data-status"] == "recheck"
    entry = found.one(data_signoff="MPE")  # cancelled, and still there to be read
    assert (entry["data-status"], entry["data-in-date"]) == ("checked", "no")
    assert "all in order" in entry.text
    everything = page(later.get(f"/c/{FACULTY}"))
    assert everything.one(data_record=str(LICHENS))["data-status"] == "recheck"
    assert everything.one(data_record=str(RICH))["data-status"] == "checked"
    narrowed = page(later.get(f"/c/{FACULTY}?status=recheck"))
    assert [row["data-record"] for row in narrowed.all(data_record=True)] == [str(LICHENS)]
    overall = page(later.get("/")).one(data_progress="all")
    assert (overall["data-checked"], overall["data-recheck"], overall["data-todo"]) == (
        "1", "1", "5",
    )


def test_signing_a_changed_record_again_clears_the_mark(client, tmp_path, signoffs_path):
    as_tester(client, "MPE")
    sign(client, LICHENS, "problem", "the title is cut short")
    records = fixtures.small_records()
    records[1]["source"][0]["value"] = "Lichens on slate roofs and walls"
    again = fixtures.small_data_file(tmp_path / "again" / "testing.sqlite3", records=records)
    later = as_tester(make_client(again, signoffs_path), "MPE")

    sign(later, LICHENS, "checked", "now right")

    listed = page(later.get(f"/c/{FACULTY}"))
    assert listed.one(data_record=str(LICHENS))["data-status"] == "checked"
    assert listed.one(data_record=str(LICHENS))["data-changed"] == "no"
    assert page(later.get("/problems")).all(data_problem=True) == []


# --- the export -----------------------------------------------------------------------


def test_the_export_is_csv_with_a_header_and_a_line_for_every_action(client):
    as_tester(client, "MPE")
    sign(client, LICHENS, "problem", 'the title is cut short, after "roofs"')
    sign(client, LICHENS, "checked")
    sign(client, LICHENS, "withdrawn")
    as_tester(client, "JQ")
    sign(client, MEADOWS, "checked", "fine")

    response = client.get("/export.csv")
    lines = list(csv.reader(io.StringIO(export_text(client))))

    assert response.mimetype == "text/csv"
    assert "attachment" in response.headers["Content-Disposition"]
    assert lines[0] == [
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
        "in_date",
        "counts",
        "set_aside_by",
        "set_aside_at",
        "set_aside_note",
    ]
    assert len(lines) == 5
    rows = export_rows(client)
    assert [(r["initials"], r["status"]) for r in rows] == [
        ("MPE", "problem"),
        ("MPE", "checked"),
        ("MPE", "withdrawn"),
        ("JQ", "checked"),
    ]
    first = rows[0]
    assert first["record_key"] == f"{FACULTY}:7002"
    assert first["collection"] == "Faculty and staff scholarship"
    assert (first["series"], first["type"]) == ("fac_journ", "Journal article")
    assert first["title"] == "Lichens on slate roofs"
    assert first["row_number"] == "15"
    assert first["server_url"] == f"{fixtures.SERVER}/records/lty7002-x9k2m"
    assert first["note"] == 'the title is cut short, after "roofs"'
    assert first["created_at"].startswith("20")
    assert {r["in_date"] for r in rows} == {"yes"}  # all made on the records as they are
    assert [r["counts"] for r in rows] == ["no", "no", "no", "yes"]
    assert rows[3]["collection"] == "Theses and dissertations"


def test_the_export_marks_only_the_sign_off_that_took_the_place_of_another(client):
    as_tester(client, "MPE")
    sign(client, RICH, "checked")
    sign(client, RICH, "problem", "no abstract")

    rows = export_rows(client)

    assert [(r["status"], r["counts"]) for r in rows] == [("checked", "no"), ("problem", "yes")]
    assert sum(r["counts"] == "yes" for r in rows) == 1
    assert page(client.get("/")).one(data_progress="all")["data-problem"] == "1"


def test_the_export_marks_nothing_once_a_sign_off_is_withdrawn(client):
    as_tester(client, "MPE")
    sign(client, RICH, "checked")
    sign(client, RICH, "withdrawn")

    assert [r["counts"] for r in export_rows(client)] == ["no", "no"]


def test_the_export_marks_each_testers_standing_sign_off(client):
    as_tester(client, "MPE")
    sign(client, RICH, "checked")
    as_tester(client, "JQ")
    sign(client, RICH, "checked")

    assert [(r["initials"], r["counts"]) for r in export_rows(client)] == [
        ("MPE", "yes"),
        ("JQ", "yes"),
    ]


def test_the_export_opens_in_a_spreadsheet_program_with_its_accents_whole(tmp_path, signoffs_path):
    title = "Études sur les marées à Saint-Malo: ça dépend, naïvement"
    path = fixtures.build_data_file(
        tmp_path / "accents" / "testing.sqlite3",
        collections=[fixtures.collection("solo", "Thèses", 0, workbook="solo.xlsx")],
        records=[fixtures.record("solo", "1", title=title, series="thèses")],
    )
    client = as_tester(make_client(path, signoffs_path), "MPE")
    sign(client, 1, "problem", "le titre est tronqué")

    response = client.get("/export.csv")
    body = response.get_data()
    [row] = csv.DictReader(io.StringIO(body.decode("utf-8-sig")))

    assert body.startswith(b"\xef\xbb\xbf")  # without it Excel reads Windows-1252
    assert not body.startswith(b"\xef\xbb\xbf\xef\xbb\xbf")
    assert response.headers["Content-Type"] == "text/csv; charset=utf-8"
    disposition = response.headers["Content-Disposition"]
    assert disposition.startswith("attachment") and ".csv" in disposition
    assert (row["title"], row["collection"], row["series"]) == (title, "Thèses", "thèses")
    assert row["note"] == "le titre est tronqué"
    assert row["record_key"] == "solo:1"


@pytest.mark.parametrize(
    ("note", "written"),
    [
        ("=1+1", "'=1+1"),
        ("- wrong title", "'- wrong title"),
        ("+44 is not a year", "'+44 is not a year"),
        ("@ sign in the title", "'@ sign in the title"),
        ("fine", "fine"),
        ("the date - 1999 - is wrong", "the date - 1999 - is wrong"),
        ("'quoted' already", "'quoted' already"),
    ],
)
def test_a_note_is_never_read_as_a_formula_when_the_export_is_opened(client, note, written):
    as_tester(client, "MPE")
    found = page(sign(client, LICHENS, "problem", note))

    [row] = export_rows(client)

    assert row["note"] == written
    assert found.one(data_signoff="MPE").one(data_note=True).text == note
    assert page(client.get("/problems")).one(data_problem=True).one(data_note=True).text == note


def test_only_the_note_is_changed_in_the_export(tmp_path, signoffs_path):
    path = fixtures.build_data_file(
        tmp_path / "minus" / "testing.sqlite3",
        collections=[fixtures.collection("solo", "=A collection", 0, workbook="solo.xlsx")],
        records=[fixtures.record("solo", "1", title="-1 degrees", series="+series")],
    )
    client = as_tester(make_client(path, signoffs_path), "MPE")
    sign(client, 1, "checked")

    [row] = export_rows(client)

    assert (row["title"], row["series"], row["collection"]) == (
        "-1 degrees",
        "+series",
        "=A collection",
    )
    assert row["note"] == ""


def test_the_export_keeps_sign_offs_whose_record_has_changed_or_gone(
    client, tmp_path, signoffs_path
):
    as_tester(client, "MPE")
    sign(client, LICHENS, "problem", "the title is cut short")
    sign(client, RICH, "checked")
    sign(client, 7, "checked")
    records = [r for r in fixtures.small_records() if r["collection_slug"] != PRESS]
    records[1]["source"][0]["value"] = "Lichens on slate roofs and walls"
    again = fixtures.small_data_file(tmp_path / "again" / "testing.sqlite3", records=records)
    later = make_client(again, signoffs_path)

    rows = export_rows(later)

    assert [(r["record_key"], r["in_date"], r["counts"]) for r in rows] == [
        (f"{FACULTY}:7002", "no", "yes"),
        (f"{FACULTY}:7001", "yes", "yes"),
        (f"{PRESS}:9001", "no", "no"),
    ]
    assert (rows[2]["title"], rows[2]["collection"], rows[2]["row_number"]) == ("", "", "")
    assert page(later.get("/")).one(data_progress="all")["data-checked"] == "1"


# --- coverage -------------------------------------------------------------------------


def test_coverage_gives_the_counts_for_each_collection(client):
    response = client.get("/coverage")
    found = page(response)

    assert response.status_code == 200
    faculty = found.one(data_coverage=FACULTY)
    assert "Faculty and staff scholarship" in faculty.text
    numbers = [cell.text for cell in faculty.all("td")]
    assert numbers[-5:] == ["62", "57", "58", "56", "4"]
    assert found.all(data_coverage=fixtures.PARENT) == []
    assert [cell.text for cell in found.one(data_coverage=PRESS).all("td")][-5:] == [
        "9",
        "8",
        "8",
        "8",
        "1",
    ]


def test_coverage_lists_the_rows_without_a_record_and_the_records_without_a_row(client):
    found = page(client.get("/coverage"))

    [row] = found.all(data_unmatched="row-without-record")
    assert "An essay that never arrived" in row.text
    assert "7099" in row.text and "61" in row.text and "Sheet1" in row.text
    [stray] = found.all(data_unmatched="record-without-row")
    assert "A record nobody asked for" in stray.text
    link = stray.one("a", href=f"{fixtures.SERVER}/records/zz999-qq111")
    assert link["target"] == "_blank"


def test_coverage_with_nothing_unmatched_lists_nothing(tmp_path, signoffs_path):
    path = fixtures.build_data_file(
        tmp_path / "clean" / "testing.sqlite3",
        collections=fixtures.small_collections(),
        records=fixtures.small_records(),
    )

    response = make_client(path, signoffs_path).get("/coverage")

    assert response.status_code == 200
    assert page(response).all(data_unmatched=True) == []
