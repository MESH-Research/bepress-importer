# Bucknell profile remapping report

Applied to `profiles/bucknell.toml` from the mapping document assembled,
with my thanks, by Bonnie Russell and Ian Scott. Every change to the
mapping is listed below, followed by the points that need clarification.
Where the document confirmed what the profile already did, that is noted
too, so this report is a complete account of how the instructions were
handled.

## General conventions adopted

- **Nested custom fields keep both namespace words**: `thesis:thesis`,
  `journal:journal`, `imprint:imprint`. This corrected a latent error: the
  profile previously wrote `custom_fields.thesis:university`, which is not a
  valid field — it is now `custom_fields.thesis:thesis.university`.
- **`kcr:publication_url` is reserved for the larger publication** (the
  journal, series or podcast as a whole). All work-level URLs now go to
  `metadata.identifiers` (scheme `url`). After this remapping, **no sheet
  maps `kcr:publication_url` at all** — none of the source columns identified
  so far holds a series-level URL.

## Changes by sheet

### Fac Journal Articles

| Column | Before | After |
|---|---|---|
| `pub_link` | `custom_fields.kcr:publication_url` | `metadata.identifiers` (scheme `url`; non-URL values are dropped and logged) |
| `comments` | not imported | `metadata.additional_descriptions` (type `other`, **HTML stripped**) |
| `custom_citation` | not imported | `metadata.additional_descriptions` (type `other`) — per instruction, "just to not lose the data" |
| `pub_statement` | not imported | `metadata.copyright` (**HTML stripped**) |

Unchanged, as confirmed by the mapping document: journal columns →
`journal:journal.{title, volume, issue}` (plus `pages`, which the profile
already built from `fpage`/`lpage`); `embargo_date` → `access.embargo`.

### Masters Theses and Honors Theses (identical changes to both)

| Column | Before | After |
|---|---|---|
| `department` | `custom_fields.kcr:institution_department` | `custom_fields.thesis:thesis.department` |
| `department2` | Masters: `kcr:sponsoring_institution`; Honors: not imported | `custom_fields.kcr:institution_department` |
| `degree_name` | `custom_fields.kcr:degree` | `custom_fields.thesis:thesis.type` |
| `authorN_institution` | creator affiliations only | **also** `custom_fields.thesis:thesis.university`, taken from the first author slot (1–5) with a non-empty institution, defaulting to "Bucknell University" when none is present (the previous hard-coded constant is removed) |
| `concentration` | not imported | merged into the `disciplines` value → `custom_fields.kcr:discipline` |
| `disciplines` | already comma-demarcated to `kcr:discipline` | unchanged (instruction confirmed), now with `concentration` appended (superseded on 2026-12-07: see "Disciplines kept as a note" below) |
| `multimedia_format` | not imported | `custom_fields.kcr:media` (taken out again on 2026-12-11: see "After the sign-off review" below) |
| `comments` (Honors) | not imported (Masters already mapped) | `metadata.additional_descriptions` (type `other`) on both sheets |

### BU Authored Books

| Column | Before | After |
|---|---|---|
| `buy_link` | `custom_fields.kcr:publication_url` | `metadata.related_identifiers` (scheme `url`, relation `isdescribedby` — see question 5) |
| `comments` | not imported | `metadata.additional_descriptions` (type `other`) |

Unchanged: `city` → `imprint:imprint.place` (instruction confirmed);
`identifier` → ISBN identifier; `publisher` → `metadata.publisher`;
`department` → `kcr:institution_department` (see question 8).

### Bu Press

| Column | Before | After |
|---|---|---|
| `buy_link` | `custom_fields.kcr:publication_url` | `metadata.related_identifiers` (scheme `url`, relation `isdescribedby`) |
| `rights` | not imported | **two** mappings: the free text → `metadata.copyright` (HTML/whitespace cleaned), and its presence → `metadata.rights` = the "All rights reserved" licence (`arr`) |
| `bu_type` | not imported | `custom_fields.kcr:user_defined_tags` as a namespaced tag, e.g. `"bu_type: text; 226 pages"` (since 12 December 2026 the page count is the book's pagination and the cell a note: see "After the sign-off list of 12 December" below) |
| `multimedia_format` | not imported | `custom_fields.kcr:media` (taken out again on 2026-12-11: see "After the sign-off review" below) |
| `create_openurl` | not imported | still not imported — following the instruction's suggestion to rely on `access.files` permissions rather than a tag |

### BU Digital Scholarship

| Column | Before | After |
|---|---|---|
| `fulltext_url` | `custom_fields.kcr:publication_url` | `metadata.identifiers` (scheme `url`) — note the instruction's caveat that these should be URLs that persist after migration; the column is empty in the current export, so nothing is affected yet |
| `custom_citation` | not imported | `metadata.additional_descriptions` (type `other`) |
| `copyright_note` | not imported | `metadata.copyright` (empty in the current export, mapped per the "might map if there is anything" instruction) |
| `multimedia_format` | not imported | `custom_fields.kcr:media` (taken out again on 2026-12-11: see "After the sign-off review" below) |

### Student Digital Projects (DSSRF)

| Column | Before | After |
|---|---|---|
| `multimedia_url` | `custom_fields.kcr:publication_url` | `metadata.identifiers` (scheme `url`) — these URLs are the projects themselves (ArcGIS/Scalar sites), so they are work-level identifiers |
| `custom_citation` | not imported | `metadata.additional_descriptions` (type `other`) |
| `rights` | not imported | `metadata.copyright` (see question 4 about the `arr` licence) |
| `multimedia_format` | not imported | `custom_fields.kcr:media` (taken out again on 2026-12-11: see "After the sign-off review" below) |

### BU Podcasts

| Column | Before | After |
|---|---|---|
| `multimedia_url` | `custom_fields.kcr:publication_url` | `metadata.identifiers` (scheme `url`) — the Kaltura links are the episodes themselves |
| `duration` | not imported | `metadata.sizes` (free-text list, e.g. `["00:25:14"]`) |
| `rights` | not imported | `metadata.copyright` (see question 4) |
| `multimedia_format` | not imported | `custom_fields.kcr:media` (taken out again on 2026-12-11: see "After the sign-off review" below) |
| `contributor` | not imported | still not imported — see question 6 |

## Still deliberately not imported

`ctmtime` (see question 1), `open_access` (workflow flag),
Fac Journal `department2` (see question 8), theses and Bu Press
`multimedia_url` (see questions 2–3), `create_openurl`, `update_reason`,
`cover_image_url` (empty), Podcasts `contributor` (question 6).

## Clarifying questions

1. **`ctmtime`**: the instruction says to map it to the record's top-level
   `created` timestamp *"if this is record creation time"*. It does not
   appear to be: the values are Unix epochs clustered around May 2023 on
   records published in 2011, so this could be Bepress's **last-modified**
   time, not creation? I have left it unmapped. Should I (a) leave it out,
   (b) import it as `created` anyway, or (c) put it somewhere else (e.g. a
   dates entry typed "updated")? I also have just noticed, in the bepress
   docs, that it says "ctmtime –Unique time stamp for each record". It then
   says, above it "the following fields will appear at the right end of the 
   Batch Revise spreadsheet in gray and are for system use only". So perhaps
   this is a field to ignore?

2. **Theses `multimedia_url`**: values are a mix of bad data (the literal 
   string "Author"), Kaltura short links and YouTube links — apparently 
   recordings *about* the thesis (defence/presentation?) rather than the 
   thesis itself. Under the "work itself vs. overall series" rule neither 
   case clearly applies. Should these become work-level `url` identifiers 
   (bad data would be dropped automatically), or stay unimported?

3. **Bu Press `multimedia_url`**: four values, mixing bare dates
   ("07/14/2023") with publisher catalogue URLs. Same question as 2; the
   catalogue URLs might belong with `buy_link` as related identifiers.

4. **`rights` vs. `distribution_license` conflict (DSSRF and Podcasts)**:
   the instruction says to use the "All rights reserved" licence for all
   `rights` entries. But DSSRF and Podcasts rows *also* carry a Creative
   Commons licence in `distribution_license` (mapped to `metadata.rights`),
   and CC-licensed and all-rights-reserved are contradictory. We applied
   `arr` only on **Bu Press** (which has no distribution licence data) and
   mapped the free text to `metadata.copyright` everywhere. Should rows
   with a CC licence really get `arr` as well?

5. **`buy_link` relation type**: the instruction offers `related_identifiers`
   with relation "Describes"? "Is version of"?, or plain `identifiers`. We
   chose `related_identifiers` with relation `isdescribedby` (the publisher
   page describes the work; from the work's perspective the work *is
   described by* that URL). Happy to switch to `isversionof` — arguably the
   publisher's edition *is a version of* the deposited work — or to plain
   `url` identifiers if preferred.

6. **Podcasts `contributor`**: values mix bare personal names
   ("David Roediger"), name-plus-affiliation ("Adam Goodman, University of
   Illinois -- Chicago") and multi-person lists ("Elaine Lac, Amanda Wooden,
   Steve Buonopane, Dina El-Mogazi"). Because commas serve as both name
   separators and affiliation separators, automatic parsing would guess
   wrong. Options: (a) leave unimported, (b) import each whole string as a
   single contributor name, (c) hand-curate via the wrangler after import.
   Currently (a).

7. **`metadata.copyright`**: this field is not in the KC Works v12 metadata
   documentation I built against (I understand it arrives with the Invenio 13
   upgrade mentioned in the instructions). The mappings are in place as 
   instructed; I need to confirm the import API on staging will accept the 
   field, or whether it should be held back until after the upgrade.

8. **`department` for non-thesis types**: the instruction allows
   `kcr:institution_department` **or** `kcr:sponsoring_institution`. I kept
   `kcr:institution_department` everywhere outside theses (and Fac Journal
   `department2` remains unimported, since the department2 instruction was
   scoped to theses). Is that right? If not, please help me decide which 
   sheets should use `sponsoring_institution` — and whether Fac Journal 
   `department2` should now also go to `kcr:institution_department` in the 
   way thesis `department2` does.

## Inventory profile: columns added on 2026-12-04

An audit of the four final workbooks (4,388 published rows) against
`inventory-bucknell.toml` found filled metadata columns that no mapping read,
most of them in the collections that fall to the catch-all group. They are
now imported as below. Headings in quotation marks are the ones Digital
Commons showed on the work's own page.

Every group:

| Column | Target | Notes |
| --- | --- | --- |
| `submission_date` | `created` (top level of the import object) | as `YYYY-MM-DDTHH:MM:SSZ`; the export does not give a time zone, so the time is sent as written |
| `authorN_email` | `metadata.creators[].person_or_org.identifiers` (scheme `email`) | 3,742 records have at least one |

Named groups:

| Group | Column | Target |
| --- | --- | --- |
| Fac Journal, Fac Books, Fac Pubs | `open_access` | tag `open_access: …` in `kcr:user_defined_tags` (this replaces the earlier decision to leave it out) |
| Fac Journal, Books, Fac Books, Fac Conf, Fac Coll, Fac Pubs, catch-all | `department2` | written after `department` in `kcr:institution_department`, with a pipe between them ("English|German Studies"; a semicolon and a space until 11 December 2026); answers question 8 |
| Fac Conf, Fac Coll, Fac Pubs | `multimedia_format` | `kcr:media` until 11 December 2026; no longer imported |
| Fac Journal, Fac Pubs, catch-all | `download_url` | read, beside the DOI and link columns, to work out a publisher the row does not name |
| Fac Conf | `document_type` `article`, `journalArticle` | record type `presentation-conferencePaper` |
| Fac Coll, Fac Conf | `rights` | `metadata.copyright` |
| Fac Coll, Fac Conf | a DOI written in `custom_citation` | the record's own DOI (`pids.doi`); the citation is still kept as a note |
| Fac Coll, Fac Conf | `comments` that reads as a rights statement ("© 2022 IEEE") | `metadata.copyright`; any other comment stays a note in `metadata.additional_descriptions` |
| Podcasts | (every row) | `kcr:project_title` "Bucknell: Occupied", the podcast series title |
| Podcasts | (every row) | `metadata.subjects`: the FAST headings "Podcasts" and "Interviews (Sound recordings)" (every episode is typed `interview`) |
| Fac Pubs | `document_type` `exhibition` | `metadata.subjects`: the FAST heading "Art--Exhibitions"; KC Works has no exhibition type, and the record type stays `other-event` |
| Podcasts | `contributor` | `metadata.contributors`, role `speaker`; an institution after a name is that person's affiliation, and an anonymous guest is kept as described (answers question 6) |

Catch-all group (art exhibitions, Cinematic Objects, Coal Region, ENST 411,
posters, reports, Griot, election data and the rest):

| Column | Target |
| --- | --- |
| `rights`, `copyright` | `metadata.copyright` |
| `comments` | `metadata.copyright` on `coal-region-student`, where the page showed it as "Rights"; a note in `metadata.additional_descriptions` elsewhere |
| `custom_citation` | `metadata.additional_descriptions` |
| `venue` ("Venue") | `meeting:meeting.place` |
| `technique`, `medium` | `kcr:media` (`multimedia_format` went there too until 11 December 2026) |
| `visual_work_type` | `kcr:user_defined_tags`, one tag for each kind of work |
| `measurements` | `metadata.sizes` |
| `exhibition_type` | tag `exhibition_type: …`; "Solo" is also the FAST heading "Solo exhibitions (Art)" in `metadata.subjects` |
| `document_type` `exhibition`, `installation` | `metadata.subjects`: the FAST heading "Art--Exhibitions" for an exhibition, "Installation works (Art)" and "Installations (Art)" for an installation; KC Works has no type for either, and the record types stay `other-event` and `image-visualArt` |
| `statement` | `metadata.additional_descriptions`, "Statement: …" |
| `fieldstation` ("Field Station") | tag `fieldstation: …` |
| `location` ("Location"), `geo_coverage` ("Geographic Coverage") | `metadata.locations.features[].place` |
| `project_coursename` ("Project or Course Name") | `kcr:course_title` |
| (every `enst411` row) | `kcr:course_title` "Environmental Studies 411 (ENST 411): Environmental Community Projects", unless the row names a course itself |
| `course_instructor` ("Course Instructor") | `metadata.contributors`, role `supervisor` |
| `ed_name` | `metadata.contributors`, role `editor` (no row of the group fills it yet) |
| `project_types` | `kcr:project_title` |
| `peer_reviewed` | tag `Peer reviewed` |
| (every `humanities-review` and `chr` row) | `journal:journal.title` "The Humanities Review" or "Comparative Humanities Review", unless the row names a journal in `src_journal` |
| `custom_dates` | `metadata.additional_descriptions`, "Dates: …" |
| `author1_suffix`, `author2_suffix`, `author3_suffix` on `coal-region-student` (the authors' class years) | `kcr:notes`, one key for each |
| `calameo_url` | `metadata.identifiers` (scheme `url`) |
| `identifier`, `buy_link` | as in Books: ISBN identifier, and `related_identifiers` (`isdescribedby`) |
| Cinematic Objects: `film_date` ("Date of Creation"), `inventors` ("Inventor"), `source` ("Known Origins"), `notes` ("Object Narrative"), `predecessors`, `audience` ("Contemporaries"), `successors` | `metadata.additional_descriptions`, each under its heading |
| Cinematic Objects: `indexed_by` ("Metadata Author") | `metadata.contributors`, role `researcher` |

Still not imported, deliberately: the file columns (`has_native`, `has_pdf`,
sizes and types, `upload_cover_image`), the deposit's own bookkeeping
(`submitted_by`, `date_posted`, `abstract_format`,
`wf_areyouuploadingaf1`, `create_openurl`; `manuscript_id` has since been
kept in the notes, see below), `multimedia_format`, `document_type` in the
groups whose record type is fixed, and `relation` (two rows, both "Other
rich media"). Where Digital Commons listed the work (`group`,
`publications_collected_into`) was on this list until 11 December 2026 and
is now kept in the notes.

## Cover images with no download link (2026-12-07)

A record with a file of its own and no `download_url` has its files
restricted. Two books in `books` have no text on Digital Commons, only the
cover image, which the export gives as the record's own file ("Created in
the Image? Holocaust Perpetrators in Israeli Fiction" and "We're still here:
pain and politics in the heart of America"). They have no download link
because there was nothing to download, so the restriction does not apply to
them: the profile names `upload_cover_image` as its `cover_column`, and a
row that column marks whose own files are all images keeps its cover public.
The other 51 rows without a download link hold a text and stay restricted.

## Disciplines kept as a note (2026-12-07)

Since 11 December 2026 the inventory profile also writes each discipline as
a tag: see "After the sign-off review" below. The note is still kept.

The `disciplines` column is no longer written to `kcr:discipline`. On every
sheet of both profiles it goes to `custom_fields.kcr:notes`.

`kcr:notes` is a text field, and the importer keeps a JSON object in it:
every column a profile maps to the notes is one key of that object, named
for the column. The inventory profile also maps `manuscript_id` there, on
every group, so a record's notes read:

```json
{"disciplines": "Jewish Studies, Near Eastern Languages and Societies", "manuscript_id": "1321"}
```

(The older collection export that `bucknell.toml` reads has no
`manuscript_id` column.)

Why: the cells list Digital Commons disciplines separated by commas, but
many discipline names hold commas themselves ("Literature in English,
British Isles", "Feminist, Gender, and Sexuality Studies", "Oil, Gas, and
Energy"). Of the 3,391 filled cells in the final workbooks, a split on
commas gives a wrong list for at least 473; a right one needs the Digital
Commons taxonomy. And `kcr:discipline` is a single string meant for a
thesis's discipline, not a list. The data are parked in the notes, whole, to
be worked on later.

A thesis's `concentration`, which used to be appended to the disciplines,
is now `kcr:discipline` by itself (169 theses have one; the 8 that have a
concentration and no disciplines used to lose it).

## After the sign-off review (2026-12-11)

Changes to `inventory-bucknell.toml` made from the reviewers' sign-off notes
(`Data/REMEDIATE.md` gives each in full, with the rows it reaches). Counts
are of the 4,388 published rows of the four final workbooks.

| Group | Column | What happens now |
| --- | --- | --- |
| Every group | `disciplines` | each discipline is a tag in `kcr:user_defined_tags`, after the keywords; the cell is still kept whole in `kcr:notes`. 3,336 records gain tags |
| Every group | `publication`, `group`, `publications_collected_into` | `kcr:notes`, one key for each. Every record names its series |
| Every group that has it | `multimedia_format` | not imported (818 records lose "flash_audio", "embedly" or a site's name from `kcr:media`) |
| Every group that has it | `embargo_date` | a running embargo restricts the record's files (26 records); one that has run out is carried as lifted (153); the day of deposit is not an embargo (2,775 rows) |
| Theses | `advisor1`–`advisor3` | read as names: titles left out, "Del Testa" kept together, "Jr." and "Ph.D." not taken for names, a repeated advisor given once (132 cells read differently) |
| Fac Coll | `document_type` `videoRecording` | record type `audiovisual-videoRecording` (all 56); any other type stays `presentation-other` |
| Fac Pubs, catch-all | `download_url` on a row with no full text | `metadata.identifiers` (scheme `url`, or the record's own DOI when the link leads to one): 53 records gain a link |
| catch-all | `publisher` | "Bucknell University" in place of "Unspecified" for eighteen series Bucknell brought out itself (182 records) |

**Disciplines.** A cell lists Digital Commons disciplines separated by a
comma and a space, and 77 names of the Digital Commons list hold commas of
their own. The `split` transform now takes `keep = "dc-disciplines"`, which
keeps whole any name on that list
(`src/bepress_importer/vocab/dc_disciplines.txt`, the June 2026 edition). Every
one of the 7,950 values in the workbooks is a name on the list, 50 of them
with a comma; a split at every comma would have broken a name on 500 rows. A
discipline that repeats one of the row's keywords, whatever its case, is one
tag (311 rows), and the conversion now removes a repeated tag from any
record. This reverses the decision of 7 December above.

**Where Digital Commons listed a work.** The KC Works collections are one to
a workbook, so `publication` (37 series), `group` (4,249 rows) and
`publications_collected_into` (3,669 rows, 361 of them on a list recorded
nowhere else) are kept so that collections for the series can be built
later. The notes are not shown on a record's page.

**`multimedia_format`.** The column names the player Digital Commons put a
linked item in, not a medium of the work: 606 rows hold "flash_audio", which
the deposit form left on theses that are PDFs. The mapping document asked for
it in `kcr:media`; the reviewers, Bucknell's among them, asked for it to be
taken out, and it has been, in `bucknell.toml` as well. `kcr:media` is left
on 14 exhibition records, with the technique and medium of the work.

**Embargoes.** KC Works answered (11 December 2026) that a past `until` with
`active: false` should be accepted, that `access.files: "restricted"` is
accepted through the import API, and that an embargo sent with neither
`record` nor `files` is not applied, so `record` at least should be sent. As
far as they know an embargo is lifted by itself when its date passes; they
are to check. The `embargo` transform therefore takes three
arguments, used in every group that reads the date: `fulltext_column`
(a running embargo comes with `record: "public"` and `files: "restricted"`),
`expired = "inactive"` (one that has run out is carried as lifted) and
`deposit_column` (a date on or before the day of deposit is no embargo). A
running embargo on a row flagged as having no full text is left out (5
articles), as KC Works agreed; if such a record is given a file all the
same, from the archive or from its media link, the embargo is put back and
holds the file back. One thesis (39672864) is embargoed until 17 December
2026: the production import must be converted with the date of the day, not
with a fixed `--as-of`. One embargo (13929846) runs until 2118, which is
surely a slip for Bucknell to correct.

**Publisher.** The eighteen series are listed on the catch-all's `publisher`
field: nine of student work (`chr`, `humanities-review`,
`coal-region-student`, `enst411`, …) and nine of centres and projects
(`bipp-working-papers`, `cinematic`, `technical-reports`, …). A publisher the
row names, or shows in a DOI or link, still comes first. The list is ours,
and Bucknell has yet to confirm it; the collections of work published
elsewhere and the exhibitions stay "Unspecified".

**The outside link.** `download_url` on a row with a file holds Digital
Commons' own download address and is not kept. The column is the only one
the export writes with `&amp;` for `&`, which is read back as `&`. The other
groups with such links (`fac_journ`, `fac_books`, `fac_conf`, `books`,
`dssrf`, `bucknell_digital_scholarship`) wait on Bucknell: row 830 of
`fac_journ` holds another article's DOI in the column, and both records
would lose it.

**Colloquium talks.** This reverses the decision of 2 December that every
`fac_coll` record is a presentation: the export types all 56 as video
recordings, and a recording is all each record holds.

## After the sign-off list of 12 December (2026-12-12)

The reviewers' list of 12 December added 24 problem reports on 23 records.
Four were already answered by the changes of 11 December (the two Coal
Region student records and the two Griot projects). These changes to
`inventory-bucknell.toml` answer the rest that are ours to answer, with
four entries of the earlier list that were still open. Counts are of the
4,388 published rows of the four final workbooks.

| Group | Column | What happens now |
|---|---|---|
| catch-all | `front_end_url` | the volume and issue of an article in the two student journals, read from the address Digital Commons gave the item, go to `journal:journal.volume` and `.issue` (63 records: `chr` 45, `humanities-review` 18) |
| Every group | `authorN_fname`, `authorN_lname` | an author keyed as "Editorial" "Staff" is the organization "Editorial Staff", not a person (6 records of `humanities-review`) |
| BU Press | `bu_type` | the page count goes to `imprint:imprint.pages` and the cell, whole, to `kcr:notes`; it is no longer a tag (91 records) |
| Every group that has it, but for `fac_books` | `comments` | on a row with no abstract, a comment in prose is the record's description and is no longer also a note (8 records) |
| Theses | `comments` | a cell that holds only the word "PUBLIC" is left out (52 honors theses) |
| Every group | `multimedia_url` | a recording downloaded from the link is not attached when the record already has that file from the archive (21 records) |

**Volume and issue.** No column holds them for the two journals. The address
of each item does (`.../humanities-review/vol2/iss1/5`), and a new
`path_number` transform reads the number after "vol" and after "iss". The
last number of the address is the item's place in the issue, not a page. A
volume or issue typed into `volnum` or `issnum` is still the one kept. Four
front-matter rows of `chr` (12, 13, 32, 107) have a `publication_date` that
disagrees with the volume in their address; the record shows both, and one of
the two is for Bucknell to correct.

**Editorial Staff.** `[defaults.author_columns]` takes `organizations`, a
list of names keyed as a person's given and family name that are a body. The
reviewer also asked for the role "editor"; a creator's role stays "author",
as for every creator.

**Whole issues.** The reviewers asked for the record type
`textDocument-journal` for a whole issue of a journal or newsletter (7
records typed "Other text document" today, and the 4 newsletters). The type
map is unchanged: on 12 December 2026 the staging server did not know that
type, nor `textDocument-proceedingsPaper`, though production knows both, and
a record sent with a type the server does not know is refused. The four
lines of the catch-all's map (`fullissue`, `full_issue`, `newsletters`,
`journal`) are to be changed, and the vocabulary snapshot refreshed, once
the import target has the type.

**Page counts.** Every one of the 91 filled cells gives a count: "N pages"
on 89, "N p" on one, a bare number on one. The new `page_count` transform
takes the number before "pages", "p" or "pp", or else the number that ends
the cell, so the count of illustrations that 13 cells give first is passed
over; those 13 statements are why the cell is also kept in the notes.
`bucknell.toml` maps the column the same way. The pagination field holds a
chapter's page range in `fac_books` and a book's page count here; the two
groups do not overlap.

**A comment as the description.** The rule is the reviewer's: the first
description a row offers is the record's. A comment counts as one when it is
prose of 200 characters or more, opens with no label ("Editors: …") and is
not a short note on rights; the new `fallback_description` transform decides.
Of the 85 rows with a comment and no abstract, 54 qualify, and 8 of them are
given the comment as their description (`fac_journ` 3, `fac_pubs` 3, `books`
1, `student-project-reports` 1). The other 46 are in `fac_books`, where the
rule was taken out again later the same day: read through, about 34 of those 46
comments are the publisher's account of the whole book ("This volume brings
together…", many ending "-- publisher"), and only about 12 describe the
contribution itself. No rule tells the two apart reliably, so in that group
a comment stays a note, as it was. The 31 that do not qualify stay notes
too: remarks such as "We do not have access to the full text online",
alternate titles, one list of editors and one rights note. In the conference
and colloquium groups a comment that reads as a rights statement is still
the copyright first.

**"PUBLIC".** The word is a flag the batch load of 26 March 2012 left in the
`comments` cell. `additional_description` takes `ignore`, a list of such
words: a cell that is nothing but one of them is left out. The other 15
thesis comments are real text and are kept.

**Recordings held twice.** For 19 podcast episodes and two theses' films the
archive holds the very recording the media link leads to, and the download
was attached beside it under another name: 3.06 GB sent twice. A download
that is as many bytes as a file the record already has, with the same
extension, is now left out. The link itself is kept on every record, the
Kaltura links included, so that the record still says where the work was
shown. Six podcast records and three others hold two archive files of one
size and kind; those are the archive's own and are left as they are.

## A second pass over the sign-off list of 12 December (2026-12-12)

Of the 88 problem reports that still counted, 31 were open on our side.
These changes answer those that needed no answer from Bucknell or from KC
Works. Counts are of the 4,388 published rows of the four final workbooks;
the conversion gives 52 issues, one fewer than before.

| Group | Column | What happens now |
|---|---|---|
| catch-all | `venue` | an exhibition's cell is told apart: its dates go to `meeting:meeting.dates`, the gallery to `.title` and the rest to `.place`; the people it says curated the show are contributors (16 of the 27 cells told apart, 6 records gain curators) |
| BU Podcasts | `keywords` | the podcast's own name is not one of an episode's tags (14 episodes) |
| catch-all | `comments` | the six items of the cutoff-wall project name the National Science Foundation in `metadata.funding` |
| catch-all | `publication` | the one Sylvan Dell report carries the title of the course it was written for |
| Fac Pubs | `source_publication`, `custom_citation` | read for a publisher the row does not name: a record label, or the publisher a citation gives (8 records) |
| Fac Journal | `doi`, `pub_link`, `download_url` | fifteen more publishers are known to the list of publishers (31 records no longer "Unspecified") |
| BU Press | `buy_link` | a link with the book's title typed into it is kept, without the title (29 records gain their purchase link) |
| Fac Books | `source_publication`, `fpage`, `volnum`, `series_num` | on a row typed `article` these are the journal's title, pages, volume and issue (9 records) |
| Fac Journal | `src_journal`, `fpage`, `volnum` | on a row typed `book_contribution` these are the book's title and pages and the volume of the book (6 records) |

**The venue.** The cell reads "dates, gallery, town, state", sometimes with
"curated by …" between the dates and the gallery. The new `event_venue`
transform gives one part of it at a time. Dates with a year become an EDTF
date or interval; one cell has a bare year and one a range with no year,
which is kept as written. Eleven cells do not read that way as a whole (two
showings in one cell, captions of links run on after the place, a name
glossed in brackets) and are kept whole as the place, exactly as before.
KC Works has no "curator" among its contributor roles, so the nine people
are given the role "organizer". Three splits are worth a reviewer's eye:
row 533, a name with no comma, is all title and has no place; row 2231
opens with "group exhibition," which is taken as words about the show; and
row 1438 opens with a bare year and no comma before the name. Rows 1604 and
2764 spell one venue two ways in the source.

**The podcast's name.** `split` takes `drop`, a list of items to leave out.
Every episode already carries the name as its series title.

**The funder.** The six rows say in `comments` that the National Science
Foundation supported the work and give the grant number. The funder goes to
`metadata.funding` by the id it has in the KC Works list of funders. The
grant is not given as an award: KC Works wants a title for one, and no cell
holds it. The sentence, with the number, stays a note.

**Publishers.** The list of publishers
(`src/bepress_importer/vocab/publishers.toml`) gained four record labels,
ROAR Magazine and ten societies and libraries that each publish a journal
or two; each DOI prefix is the registrant's at Crossref and each host is
the publisher's own site. In `fac_pubs` a label is typed where the work is
said to have come out, so the publisher field now reads that column and the
citation, and takes a name only if the list knows it: most of what those
cells hold is a festival, a series or an event. A project published by its
author on a platform, and a conference a reviewer asked to see as the
publisher, stay "Unspecified".

**Purchase links.** 29 links of the press have the title typed into the
address, spaces and all, where the distributor's site has a slug. Writing
the spaces as `%20` gives a link the site answers with "not found". The
address without the title opens the book's page, because the ISBN that ends
it says which book is meant: all 29 did so on 12 December 2026.
`related_identifier` takes `drop_spaced_parts` for this. Two cells are not
links at all (row 102 has no `https://`, row 128 is a search link with a
rights statement pasted onto it) and are dropped as before.

**Articles among the books, and the reverse.** Ten rows of `fac_books` are
typed `article`. Two are journal articles and now come out right. Five are
chapters (rows 96, 1170, 1808, 1864, 2946) and two are proceedings papers
(177, 1986) typed as articles: each record is now consistent with its type,
and takes the book's fields again once Bucknell retypes the row. Row 38 is
an article with no journal named. In `fac_journ` six rows are typed
`book_contribution`; `[sheet.journal]` takes `unless`, so that the journal
leaves those rows alone and the book's fields are filled instead. Row 114
names a series as its book, and its number is given as the volume.

**Still waiting.** The record types `textDocument-journal` (whole issues,
5 reports) and `textDocument-proceedingsPaper` (4 reports) are not on the
staging server. The slide decks of `lit_pubs` typed as articles, and the
supervisors, sponsors and events that are named only in an abstract or in
the PDF, are for Bucknell to key.

## Links kept where the file cannot be brought in (2026-12-15)

Three records of the test sample had no trace of where the work is
(`bucknell_digital_scholarship` 30956703, `books` 12630610,
`art-faculty-exhibitions` 11658075). Counts are of the 4,388 published
rows of the four final workbooks.

| Group | Column | What happens now |
|---|---|---|
| Every group | `download_url` on a row with no full text | `metadata.identifiers` (scheme `url`, or the record's own DOI when the link leads to one), as Fac Pubs and the catch-all already did: 186 more records gain a link, 16 of them a DOI as well |
| Every group that has it | `multimedia_url` that answers 404 or 410 | kept in `metadata.identifiers` (scheme `url`) and listed in the conversion issues, where it used to be left out (9 records: 7 exhibitions, 2 honors theses) |

**The outside link.** This takes back the wait of 11 December for
`fac_journ`, `fac_books`, `fac_conf`, `books`, `dssrf` and
`bucknell_digital_scholarship`. The reason for it still stands: row 830 of
the Faculty and Staff workbook (`fac_journ` 3070948, an article on mass
spectra) holds in `download_url` the DOI of another article, row 1662
(6251670, 10.2105/AJPH.2014.302185). A DOI two records claim is registered
for neither, so until the cell of row 830 is emptied or corrected both
records carry that DOI as a link, 6251670 is without its DOI in `pids`, and
the conversion lists the two. It is the only such row.

Row 1407 (`fac_books` 16616135) has no file and gives, in `pub_link` and
`download_url` alike, the Digital Commons page of the Bucknell University
Press record of the book: that address is kept, and will not answer once
Digital Commons is gone.

Not changed: 29 rows have a file in Digital Commons and a `download_url`
that points somewhere else (a publisher's page, a DOI). The file is brought
in and the link is not kept.

**The dead media link.** A cell of the column that holds no link (a date, a
name: 5 rows) is still left out.
