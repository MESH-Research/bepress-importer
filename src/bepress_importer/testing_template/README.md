# The __NAME__ import check

A small web app for checking the __NAME__ import. It shows a sample of the
imported records, each beside the spreadsheet row it was made from, and lets
people sign off what they have checked.

This folder was written by `bepress-importer create-testing`. Do not edit the
app here: the next run of that command replaces it. Changes belong in the
importer.

**This folder holds client data.** `data/testing.sqlite3` contains rows of
the client's spreadsheets and the records made from them. Keep the folder in
a private Git repository only, and never commit `.env`, which holds the
password.

## What is in it

- `recordcheck/`: the app (Flask; no build step).
- `data/testing.sqlite3`: the sampled records and their rows. The app only
  reads it.
- `Dockerfile`, `docker-compose.yml`: the container.
- `pyproject.toml`, `uv.lock`: the app's two dependencies, Flask and gunicorn.
- `.env.example`: the settings, to copy to `.env`.
- `.testing-framework`: marks the folder as one `create-testing` made.

## Settings

All by environment variable.

- `TESTING_PASSWORD` (required): the one password that lets testers in.
  Until it is set, every page answers 503 and says so.
- `TESTING_USERNAME` (optional): any user name is accepted with the password
  unless this is set.
- `TESTING_DATA` (default `data/testing.sqlite3`) and `TESTING_SIGNOFFS`
  (default `/data/signoffs.sqlite3`): where the two files are. The container
  sets both; leave them alone there.

There are no accounts. The browser asks for a user name and a password: the
password is the one above. A tester then types their initials once, and they
are kept in a cookie on that device.

## Running it on your own machine

With Docker:

```sh
cp .env.example .env        # then set TESTING_PASSWORD in .env
docker compose build
docker compose run --rm -p 8000:8000 recordcheck
```

Then open <http://localhost:8000>. The compose file publishes no port of its
own (see "Deploying on Coolify"), which is why the port is given here.
Sign-offs go to the `signoffs` volume and are still there the next time.

Without Docker, with [uv](https://docs.astral.sh/uv/):

```sh
TESTING_PASSWORD=choose-one TESTING_SIGNOFFS=signoffs.sqlite3 \
    uv run flask --app 'recordcheck.app:create_app()' run --port 8000
```

`signoffs.sqlite3` is then a file in this folder. Git ignores it and it is
left out of the image.

## Deploying on Coolify

1. Push this folder to a **private** Git repository.
2. In Coolify, add a resource from that repository (as a private repository,
   with a deploy key or the GitHub app) and choose the **Docker Compose**
   build pack. The compose file is `docker-compose.yml`, at the root.
3. Under **Environment Variables**, set `TESTING_PASSWORD`. Coolify reads it
   from the compose file, marks it as required, and will not deploy until it
   has a value. `TESTING_USERNAME` is there too and may stay empty.
4. Under **Domains**, give the `recordcheck` service its address with the
   app's port on the end: `https://check.example.org:8000`. The port tells
   Coolify's proxy where the app listens inside the container; testers still
   use `https://check.example.org`.
5. Deploy.

The compose file publishes no port on the server, as Coolify asks of a
compose deployment: the app is reached through Coolify's proxy only. The
container reports itself healthy once `/healthz` answers, which it does
without a password.

The sign-offs are on the named volume `signoffs`, mounted at `/data`. Coolify
lists it under **Persistent Storage** and keeps it when the app is deployed
again. Deleting the resource together with its volumes deletes the sign-offs.

## Sign-offs: where they are and how to get them out

Every action a tester takes (checked, problem found, withdrawn) is a new row
in `/data/signoffs.sqlite3` on the volume. Nothing is ever changed or
removed.

A tester ends their own sign-off by signing again or withdrawing it. Anyone
else can set it aside, with the button beside it on the record's page:
**Mark as resolved** on a problem that has been put right, **Remove this
check** on a check that should not stand. What is in the note box goes with
it. That is a new row too, in a table of its own (`set_aside`): the sign-off
stays in the file and on the record's page, with who set it aside and when,
and decides nothing from then on. So a record whose problem has been
resolved is "checked" once somebody has checked it as it now is, and "to do"
until then. The tester whose sign-off was set aside can sign the record
again, and that counts as any other sign-off. A file from before this was
possible gains the table the first time the app opens it.

- **Problems** in the app lists every record signed as having a problem that
  nobody has marked as resolved.
- `/export.csv` (linked from the overview) gives every action as a
  spreadsheet, one row each, oldest first: the record, its collection,
  series, type, title and row number, the address of the live record, who
  signed, the status, the note and when. Two last columns say what the row
  is worth now:
  - `in_date` is `yes` when the row was made on the record as it is in the
    sample now, and `no` when the record has changed or left the sample
    since. It says nothing about later rows.
  - `counts` is `yes` only for the rows that decide the statuses and the
    progress shown in the app: a tester's latest row for a record that is
    still in the sample, and not a withdrawal. A problem counts whether or
    not the record has changed since; a check counts only while it is in
    date. A row that the same tester later replaced or withdrew has `no`,
    and so has one that somebody else set aside. Filter on this column to
    count what has been checked.

  Three more columns are filled for a row that somebody else set aside:
  `set_aside_by` (their initials), `set_aside_at` and `set_aside_note`.

  The file is UTF-8 with a byte-order mark, so Excel opens it with accented
  letters intact.
- For a copy of the file itself:

  ```sh
  docker compose cp recordcheck:/data/signoffs.sqlite3 signoffs-backup.sqlite3
  ```

  On Coolify, run the same from the server with `docker cp` and the
  container's name, or use the terminal Coolify gives the container.

## Making the sample again

After a fix and a re-import, run the command again from the importer, with
this folder as its target and the manifest it was made from:

```sh
uv run --env-file=.env bepress-importer create-testing \
    --app-directory=path/to/this/folder path/to/the/manifest.toml
```

The app and the data file are replaced; `.git`, `.env` and anything else you
have added are left alone. Commit, push, and deploy again.

The sign-offs stay on the volume. A sign-off remembers the version of the
record it was made on:

- a record whose row and imported form have not changed keeps its sign-offs;
- a problem reported on a record that has since changed still stands. It
  stays in the list of problems, marked as reported on an earlier version,
  until the tester who reported it signs the record again (as checked, once
  the fix has been looked at, or with what is still wrong), or somebody
  else marks it as resolved;
- a sign-off that somebody else set aside stays set aside. A problem that
  was resolved does not come back because the record changed: the checks
  made before the change are cancelled, so the record is "check again";
- a check made on a record that has since changed is cancelled. It is still
  shown on the record's page, struck through, and counts for nothing: the
  record is "check again" (yellow), is counted apart from the records still
  to do, can be listed by itself, and is offered as the next record to do;
- a sign-off for a record that is no longer in the sample is kept in the
  file and in `/export.csv`, and shown nowhere else.

A tester who had a record open while the sample was made again, and signs it
from that page, is told that the record has changed. Nothing is recorded:
they open the record as it now is and sign it there.

The same manifest, data and seed give the same sample, and a larger
`--per-kind` or `--percent` only adds records to it.
