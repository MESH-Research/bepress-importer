# Keeping the link to a work whose file cannot be brought in

Date: 2026-12-15

## Intent

Some records reach KC Works with no trace of where the work is. Three in
the Bucknell sample show it:

- `bucknell_digital_scholarship` 30956703: `download_url` is the project's
  web site; Digital Commons holds no file.
- `books` 12630610: `download_url` is the publisher's page for the book;
  no file.
- `art-faculty-exhibitions` 11658075: `multimedia_url` is an album that
  now answers 404.

Wherever the file or media behind such a link cannot be brought in, the
link itself is to be kept, as an identifier of the record with scheme
`url`.

## What is wrong today

- `download_url` on a row with no file in Digital Commons (`has_fulltext`
  FALSE) is kept as an identifier in two groups of the Bucknell profile
  (`fac_pubs` and the group for the other series) and in none of the
  other eleven. Across the four workbooks 202 records lose their link:
  185 plain links and 17 links to a DOI on records with no DOI recorded.
- A `multimedia_url` that answers 404 or 410 is left out: 9 records.

## Goals

- Every group of the Bucknell profile keeps `download_url` as an
  identifier when the row has no file in Digital Commons, read as the two
  groups read it now: a link to a DOI resolver is the record's DOI
  (`pids.doi`, the profile's rule for every link column), a link through
  the library proxy is made public, `&amp;` is read as `&`.
- A media link that answers 404 or 410 is kept as an identifier, like a
  link that could not be reached. It is listed in the conversion issues,
  and the log says how it answered.

## Non-goals

- A cell of the media column that holds no link (a date, a name) is still
  left out: it is not a URL.
- A row with a file in Digital Commons whose `download_url` points
  somewhere else (29 records). The file is brought in, so this is outside
  what was asked; reported for a decision.
- Digital Commons' own download address is never an identifier.

## Approaches

1. **The profile's own field mapping, in each group** (chosen). The two
   groups that keep the link do it with one `[[sheet.field]]`; the same
   field is given to the other eleven. No new code, and the conversion
   log and the checking app explain it as they explain any field.
2. A setting of `[files]` that records the download link for every
   group. One place instead of thirteen, but a second code path that
   would have to repeat what the identifier transform does (DOIs, the
   proxy, escaped ampersands).

The media link is decided in the conversion (`_apply_media`), so that is
where a dead link becomes one that is kept.

## Left to the builder

Wording of the log lines, the issue and the README.
