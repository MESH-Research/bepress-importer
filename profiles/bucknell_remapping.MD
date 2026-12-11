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
| `multimedia_format` | not imported | `custom_fields.kcr:media` (list) |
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
| `bu_type` | not imported | `custom_fields.kcr:user_defined_tags` as a namespaced tag, e.g. `"bu_type: text; 226 pages"` |
| `multimedia_format` | not imported | `custom_fields.kcr:media` |
| `create_openurl` | not imported | still not imported — following the instruction's suggestion to rely on `access.files` permissions rather than a tag |

### BU Digital Scholarship

| Column | Before | After |
|---|---|---|
| `fulltext_url` | `custom_fields.kcr:publication_url` | `metadata.identifiers` (scheme `url`) — note the instruction's caveat that these should be URLs that persist after migration; the column is empty in the current export, so nothing is affected yet |
| `custom_citation` | not imported | `metadata.additional_descriptions` (type `other`) |
| `copyright_note` | not imported | `metadata.copyright` (empty in the current export, mapped per the "might map if there is anything" instruction) |
| `multimedia_format` | not imported | `custom_fields.kcr:media` |

### Student Digital Projects (DSSRF)

| Column | Before | After |
|---|---|---|
| `multimedia_url` | `custom_fields.kcr:publication_url` | `metadata.identifiers` (scheme `url`) — these URLs are the projects themselves (ArcGIS/Scalar sites), so they are work-level identifiers |
| `custom_citation` | not imported | `metadata.additional_descriptions` (type `other`) |
| `rights` | not imported | `metadata.copyright` (see question 4 about the `arr` licence) |
| `multimedia_format` | not imported | `custom_fields.kcr:media` |

### BU Podcasts

| Column | Before | After |
|---|---|---|
| `multimedia_url` | `custom_fields.kcr:publication_url` | `metadata.identifiers` (scheme `url`) — the Kaltura links are the episodes themselves |
| `duration` | not imported | `metadata.sizes` (free-text list, e.g. `["00:25:14"]`) |
| `rights` | not imported | `metadata.copyright` (see question 4) |
| `multimedia_format` | not imported | `custom_fields.kcr:media` |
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
| Fac Conf, Fac Coll, Fac Pubs | `multimedia_format` | `kcr:media` |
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
| `technique`, `medium`, `multimedia_format` | `kcr:media` |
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
kept in the notes, see below), where Digital Commons listed the
work (`group`, `publications_collected_into`), `document_type` in the groups
whose record type is fixed, and `relation` (two rows, both "Other rich
media").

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
