# Bucknell Content Inventory: import-readiness change log

What changed in the Content Inventory importer (`profiles/inventory-bucknell.toml`
and the code behind it) to make its output acceptable to the KC Works
streamlined Import API, and how the output differs as a result.

- **Source:** the four workbooks in `Data/Bucknell Final/`
- **Before:** the output as uploaded to staging on 2026-11-26
  (`converted/bucknell-staff-and-faculty.json/fac_journ.json`, 1 of 2,110
  records accepted)
- **After:** `converted/bucknell-final/<workbook>/`, converted with
  `--as-of 2026-11-26`

Every individual value change is recorded, with its reason, in the
`conversion-log.txt` / `conversion-log.json` written next to each output
directory. This document is the summary.

## Why the staging import failed

From `fac_journ.receipts.json`:

| Records | Server message | Cause |
|---:|---|---|
| 2,092 | Missing publisher field required for DOI registration. | KC Works registers a new DOI for every record that does not bring one, and needs `metadata.publisher` to do so. No record had a `pids` block or a publisher. |
| 10 | Invalid DOI identifier. | Cells such as `Unknown` or `10.3390` were exported with `scheme: doi`. |
| 7 | Invalid resource type | The cleaned export uses KC Works type names (`poeticWork`, `review`, `essay`…) that the profile's map did not list. |
| 1 | Missing data for required field (title) | Record 3071353. The title is present; at 263 characters it is the longest in the file. See open items. |

## What changed

### 1. Existing DOIs go to `pids.doi`

A record's own DOI is now written as

```json
"pids": {"doi": {"identifier": "10.1016/j.jmps.2018.02.012", "provider": "external"}}
```

and removed from `metadata.identifiers`. Enabled per profile with
`[defaults.doi_pid]`; `keep_identifiers = true` there keeps the identifier
entries as well.

A DOI is recognised in:

- the `doi` column, in any form (`10.…`, `doi:10.…`, `https://doi.org/…`,
  `http://dx.doi.org/…`, with or without scheme, with trailing punctuation,
  landing-page suffixes such as `/abstract` or `/full`, or leftover markup);
- the `pub_link` column, when the link is a DOI resolver address;
- the `volnum` / `issnum` columns, where a few rows have
  `Online First: doi:10…` typed in place of a number.

The identifier is reduced to the bare DOI. Where the `doi` column and a link
give the same DOI, the `doi` column's spelling is used.

Deliberately **not** promoted:

- a DOI that appears only inside a publisher landing-page URL
  (`https://onlinelibrary.wiley.com/doi/10.…/full`). The link is kept as a
  `url` identifier. 108 `fac_journ` rows are in this position; the DOI is
  still used to identify the publisher.
- a DOI given for more than one record. One DOI cannot identify two records,
  so neither gets it; each keeps it as an `https://doi.org/…` link and an
  issue is raised. Three pairs: 3257770/13564096, 28345075/33304211,
  12633636/12633637.
- anything that cannot be read as a DOI. It is omitted and raised as an issue
  rather than exported under `scheme: doi`.

Other identifier fixes: about 300 scheme-less `dx.doi.org/…` links that were
previously dropped as "not a URL" are now read; a PubMed id typed into the
`doi` cell becomes a PubMed link; the first link is recovered from cells with
stray text or a broken scheme; `ezproxy.bucknell.edu` is removed from link
hosts so the link works outside Bucknell; repeated identifiers are collapsed.

### 2. Publisher

`metadata.publisher` is the `publisher` column when filled. Otherwise it is
inferred, in this order of trust:

1. **the copyright statement** names a known publisher ("…directly from
   Taylor & Francis…", "© 2019 IEEE", "…published by Wiley…");
2. **the DOI prefix** belongs to a known publisher (`10.1016` → Elsevier);
3. **the link** points at a known publisher's platform (`tandfonline.com`).

The list is data, in `src/bepress_importer/vocab/publishers.toml`: about 150
academic publishers, each with the phrases and acronyms that name it, its DOI
prefixes and its hosts. Aggregators (JSTOR, Project MUSE, PubMed, PsycNET,
ResearchGate, EBSCO, ProQuest) are deliberately absent, since they identify
no publisher.

Steps 2 and 3 go beyond the copyright-string rule that was asked for. They
are there because only 56 `fac_journ` rows have a copyright statement at all,
and are switched per profile field (`doi_columns`, `link_columns`). In
`fac_journ` the 1,385 publishers came from: DOI prefix 1,236, link host 110,
copyright statement 39.

Bucknell's own work has no outside publisher, so the profile sets
`"Bucknell University"` as a constant for master's and honors theses, DSSRF
projects, the digital-scholarship project and the Bucknell: Occupied podcast.
BU Press records already carried "Bucknell University Press".

### 3. Copyright holds only rights statements

`pub_statement` is imported as `metadata.copyright` only when it reads as a
copyright, licence, permission, access or version statement. Four
`fac_journ` values failed that test:

| Record | Value | Now |
|---|---|---|
| 9579056 | the article's abstract | moved to `metadata.description` (the abstract column was empty) |
| 11695990 | a journal-issue blurb | moved to `metadata.description` |
| 8179766 | `Unsure` | omitted |
| 15075310 | `Teaching Children Mathematics` | omitted |

The remaining 56 values were read through in full and are all rights or
version statements. Two are long (Emerald's deposit-licence text on 38010585,
and BU Press 38404910) but are what they claim to be.

### 4. Document types

The resource-type maps now accept the KC Works type names used in the cleaned
export (`journalArticle`, `poeticWork`, `review`, `essay`, `book`,
`bookSection`, `interactiveResource`, `videoRecording`, `conferencePoster`…)
alongside the Digital Commons names.

### 5. Sanity fixes found by reading the output

| Problem in the output | Fix |
|---|---|
| Titles containing `<em>`, `<sub>`, doubled spaces | titles reduced to plain text without breaking words (`H<sub>2</sub>S` → `H2S`) |
| Keywords typed with `;` imported as one long tag | keywords split on `,` and `;` |
| Page cells holding paragraphs of article text, a URL, "not applicable", "Advance Article" | left out of `journal:journal.pages`, raised as issues |
| Volume/issue cells holding "Online; print edition forthcoming", a journal name, a DOI | left out, raised as issues (a DOI found there is used, see 1) |
| Newsletters and one report with no creators | corporate authors exist only in the `authors` JSON column; now read from there as organizational creators |
| `Bugniazet, Megan, '20` | a class year in the suffix column is not part of the name |
| An email address as an author's affiliation | not an affiliation |
| 18 student journal items with no publication date | the date posted to Digital Commons is used, and logged as such |

### 6. ROR ids for creator affiliations

A creator's affiliation is now `{"id": "<ror id>"}` instead of
`{"name": "…"}` wherever the institution is certain. Each replacement is a
line in the conversion log against its `authorN_institution` column, with the
original text and the organisation matched.

- **Bucknell is fixed in the profile** as `00fc1qt65` and never looked up:
  "Bucknell University", "Bucknell", "Bucknell U", "Bucknell Univ", alone or
  after a department ("Biology Department, Bucknell University"). The
  Geisinger-Bucknell Autism and Developmental Medicine Institute is a
  different body and is not treated as Bucknell.
- **Every other affiliation is put to the ROR API.** Of the organisations
  it returns, one is taken when every word of the text is in its name, or
  when the text is its whole name followed by words from its place.
  Otherwise the text stays. Aliases and acronyms do not count, and ROR's own
  "chosen" flag is not used.
- **"the", "at", "main" and "campus" are passed over**, in the text and in
  the name, so "The Pennsylvania State University", "University of Illinois
  at Urbana-Champaign" and "University of Pittsburgh - Main Campus" reach
  their organisations.
- **A single word is taken only when it is the organisation's whole name**
  ("TRIUMF"). "Exeter" had been matched to Phillips Exeter Academy, the only
  result ROR returned, and now stays as text.

ROR's chosen flag was tried first and dropped. At full score it returned
North Central State College for "NC State", the University of California
System for "University of California - Berkeley" and the Twin Cities
university for "University of Minnesota - Duluth". The word rule takes
Berkeley and Duluth from further down ROR's list and leaves "NC State" alone.

| | Affiliations | Distinct texts |
|---|---:|---:|
| Bucknell, fixed id | 4,969 | 8 |
| ROR id: every word of the text is in the name | 1,421 | 443 |
| ROR id: the name followed by its place | 107 | 33 |
| Left as text: no result answers to the text | 387 | 200 |
| Left as text: ROR returned nothing | 53 | 26 |

Matches to look at, because the text is shorter than the name it was
matched to: "Université Paris" → Université Paris 8; "University of
Tennessee" → University of Tennessee at Knoxville; "Moscow International
University" → International University in Moscow.

The most frequent texts left as text, which could be confirmed and added to
`ror_ids` in the profile: "Penn State University" (29, an alias),
"Massachusetts General Hospital and Harvard Medical School" (16, two
organisations), "SUNY University at Buffalo" (10), "SUNY Oswego" (8),
"Rutgers University - Newark" (8). Texts left because two results match
equally include "York University", "University of Georgia", "Northeastern
University" and "National Institutes of Health".

Lookups are cached in `ror-cache.sqlite3` (git-ignored), so a re-run makes no
requests and is byte-identical. The before/after tables below were taken
before this change and do not count it; it touches every record with an
affiliation.

### 7. Publisher "Unspecified"

No record is left without a publisher. Where the export names none and
nothing in the row identifies one, `metadata.publisher` is the word
"Unspecified" (the `fallback` of the `publisher` transform, set in the
profile for `fac_journ`, `books` and the catch-all group). A publisher that
is given or inferred is unaffected. Each filled-in publisher is a line in the
conversion log.

| Collection | Records given "Unspecified" |
|---|---:|
| `fac_journ` | 733 |
| Faculty `inventory` | 600 |
| Student `inventory` | 141 |
| `books` | 1 |
| **Total** | **1,475** |

The 733 in `fac_journ` are the 642 with neither DOI nor publisher and 91
that keep an outside DOI whose publisher could not be identified. The
before/after tables below were taken before this change.

### 8. Files from the S3 archive

Each record now names its files. They are found in the Bepress Archive
export at `s3://bucknell-digital-commons-archive/archive/digitalcommons.bucknell.edu/`
(the profile's `[files]` section) and written into the record's `files`
field. Conversion downloads nothing; `upload-client` fetches the files, with
a cache, when it sends the records. The README's "Files from the S3 archive"
has the rules and the options.

The inventory and the archive are joined on the record's URL: the archive
folder of `https://digitalcommons.bucknell.edu/fac_journ/1293` is
`fac_journ/1293/`. Every one of the 4,381 records with a `front_end_url` has
its folder. The output was made from the listing in `Data/recursive.txt`
(11,659 objects) with the author's originals, no size limit.

| Workbook | Records | With files | Files attached | Held back | Size |
|---|---:|---:|---:|---:|---:|
| BU Press | 136 | 135 | 136 | 0 | 2.8 GB |
| Faculty and Staff Scholarship | 3,055 | 1,076 | 1,129 | 29 | 9.0 GB |
| Student Scholarship | 167 | 128 | 149 | 35 | 0.8 GB |
| Thesis Collection | 1,030 | 1,029 | 1,052 | 0 | 14.1 GB |
| **Total** | **4,388** | **2,368** | **2,466** | **64** | **26.7 GB** |

- **Attached:** 2,387 main files and 79 public supplemental files. 23
  records have two main files (a recording and its transcript, slides and
  their PDF); both are attached and the record is listed in the issues.
- **Restricted, no download link:** 53 records have a file of their own
  but an empty `download_url` (34 Faculty: 25 journal articles, 7 book
  contributions, 2 books; 18 theses; 1 BU Press book). Digital Commons does
  not offer these to the public: of the 53 live pages, 49 say "This document
  is currently not available here", 3 are book pages that could not be
  classified, and one (`fac_journ/48`) does have a download button. Their
  files are attached and the record carries
  `"access": {"record": "public", "files": "restricted"}`, so the metadata
  is public and the files are not. The column is a strong signal, not a
  perfect one: of 25 sampled records that do have a `download_url`, 2
  (`fac_conf/2`, `fac_conf/4`) were also "not available".
- **Held back:** 58 supplemental files the inventory marks as hidden (names
  in `[brackets]`: mostly signed permission forms) and 6 more that could not
  be told apart from a hidden file of the same name (records 12188938,
  15419951, 20955007; two files each). They are not sent to KC Works. At
  upload they are saved under `held-back-files/<collection>/<record id>/`
  with an `index.csv` matching each to its record. One student record has
  only held-back files and stays metadata-only.
- **Renamed:** 191 files share their name with another record's file in the
  same collection (`Notes.pdf`, `VIEW.pdf`) and carry their folder in front
  (`chr_vol1_iss1_14_Notes.pdf`), since KC Works matches files to records by
  name.
- **Not attached:** `metadata.xml`, Bepress's `auto_convert.pdf` renditions
  (49 folders) and, unless `--cover-page-pdfs` is given, the cover-page
  `stamped.pdf`. With that option 2,183 of the 2,466 files are the
  cover-page versions.
- **Large files:** 24 files are over 100 MB and two are over 1 GB: a 7.2 GB
  film (35576970) and a 1.4 GB film (14456903), both honors theses.
  `--size-limit` leaves such files out and lists them at the top of the
  conversion log; none is left out in this output.
- **Could not be located:** six Student Scholarship records (`enst411`:
  38765061, 38766489, 38768026, 40311727, 40314103, 40314811) say they have a
  full text but have no `front_end_url`, so there is no folder to look in.
  They are metadata-only and listed in the issues.

Metadata is unchanged by this: apart from `files`, every record is identical
to the output before it. The new conversion issues are all about files
(Faculty 43 → 65, Student 0 → 11, BU Press 0 → 1, Thesis 0 → 1); `check`
findings are unchanged (3, 9, 0, 0).

### 9. One file per Bepress collection

The collections with no mapping group of their own used to be written
together as `inventory.json`. They still share the generic mapping, but each
is now a file of its own, named by the row's `publication`
(`collection_column` on the profile's last block), so that each can be sent
to its own KC Works collection. No record changed apart from two file names
that no longer need their folder in front.

| Workbook | Files in place of `inventory.json` |
|---|---|
| Faculty and Staff Scholarship (751 records) | `fac_books` 317, `fac_pubs` 176, `fac_conf` 97, `fac_coll` 56, `art-faculty-exhibitions` 30, `bipp-faculty-scholarship` 13, `bipp-working-papers` 11, `lit_pubs` 11, `cinematic` 10, `technical-reports` 6, `newsletters` 4, `griot-books` 3, `nSF-SB-Cutoff-Wall-dataset` 3, `nSF-SB-Cutoff-Wall-documents` 3, `scholarly-publications` 3, `staff-scholarship` 3, `election_data` 2, `coal-region-professional` 1, `griot-projects` 1, `presentations` 1 |
| Student Scholarship (141 records) | `chr` 45, `coal-region-student` 33, `humanities-review` 18, `enst411` 15, `student-project-reports` 14, `bipp-student-scholarship` 6, `student-posters` 6, `bucknell-farm` 2, `griot-projects` 1, `sylvan-dell-student` 1 |

`books.json` (157 records, Bepress collection `books`) and `fac_books.json`
(317, Bepress collection `fac_books`) are two different collections. Where
this document says Faculty or Student `inventory.json` below, read the files
listed here.

### 10. Faculty contributions to books (`fac_books`)

`fac_books` (317 records) now has a mapping group of its own. Under the
generic mapping a chapter said nothing of the book it appeared in: the
Content Inventory keeps that in `source_publication`, `ed_name`, `pub_name`,
`city_name`, `isbn_num`, `ed_number` and `series_num`, none of which the
generic group reads, so the publisher came out "Unspecified" and the pages
were filed as a journal's.

| Inventory column | KC Works field | Records |
|---|---|---|
| `source_publication` | `imprint:imprint.title` (the book) | 291 |
| `fpage`, `lpage` | `imprint:imprint.pages`, as "69-76" | 249 |
| `city_name` | `imprint:imprint.place` | 252 |
| `isbn_num` | `imprint:imprint.isbn` | 220 |
| `ed_name` | `metadata.contributors`, role `editor` | 247 (517 editors) |
| `pub_name` | `metadata.publisher` | 303 as given, 4 inferred from the link; 10 remain "Unspecified" |
| `series_num` (+ `volnum`) | `kcr:book_series` | 61, 25 with a number |
| `volnum`, no series | `kcr:volumes.volume` | 53 |
| `ed_number` | `kcr:edition` | 28 |
| `comments`, `custom_citation`, `acknowledgements` | `metadata.additional_descriptions` | 121 |

Decisions taken, to confirm:

- **`volnum` with a series is the number in the series.** "Papers from the
  Cooper Seminar" 17, "Norm und Struktur" 21. With no series it is the volume
  of a work in several volumes ("Encyclopedia of the Bible and Its
  Reception" 24). A few rows fit neither reading well: the three volumes of
  the Synoptic Edition of Pesiqta Rabbati sit in "Studies in Judaism Series"
  and carry their own volume number.
- **Editor names are read out of free text.** 229 different cells, in every
  style ("A and B", "A, B, and C", "Family, Initials", "A, editor ; B,
  editor"). Role words and "et al." are dropped. Four worth a look:
  "Goldstein, Hazy, and Silberstang" (family names alone),
  "Marie-Emmanuelle and Dominique Quéro" (the first has no family name),
  "Sara Morais dos Santos Bruss" (family name taken as "Bruss"), and
  "Kulturwissenschaftliches Institut Essen" (kept as a body).
- **The ISBN is the book's, in the imprint.** KC Works refuses an ISBN whose
  check digit fails, so three are left out and reported: 16562410
  (`9780367231801`), 38355761 (`970310495734`), 28417683 (`1263812017`).
  Where a cell lists several, the first 13-digit one is used.
- **Every record keeps the type the export gives it.** 284 book sections,
  22 whole books, 10 "article" and 1 "conference_paper". The 11 are still
  described by the book fields; about five read as chapters in edited books,
  three as proceedings papers and two or three as journal articles
  (38107514, in the Journal of Educational Research in Mathematics, has its
  issue number in `series_num`).
- **Also reported:** `series_num` is a bare number in 38107514, 3112738 and
  16564544; `volnum` holds "Online Publication Date: Jul 2020" in 21115382.
- **Not imported:** `department2` (18 rows), as in every other group.

### 11. Conference papers (`fac_conf`) and other faculty publications (`fac_pubs`)

Both now have mapping groups of their own. Under the generic mapping their
`source_publication` (237 rows), `custom_citation`, `comments`,
`acknowledgements` and `multimedia_url` were not read. No value that was
imported before has changed or gone; the groups only add.

**`fac_conf`** (97 records: 70 conference papers, 18 presentations, 8
"article", 1 proceedings paper). The source publication names the
conference, or its proceedings:

| Inventory column | KC Works field | Records |
|---|---|---|
| `source_publication` | `meeting:meeting.title` | 93 |
| `source_publication`, a bare link | `meeting:meeting.url` | 2 |
| `comments`, `custom_citation`, `acknowledgements` | `metadata.additional_descriptions` | 34 |
| `multimedia_url` | `metadata.identifiers` (url) | 2 |

**`fac_pubs`** (176 records) is not a collection of working papers: it holds
23 kinds of item (36 exhibitions, 27 book reviews, 24 articles, 12
contributions to books, 10 interactive resources, 9 popular-press pieces, 8
reports, 7 films, 5 patents, 5 recordings, 5 unpublished papers...). What
`source_publication` names depends on the kind, so it is routed by
`document_type`:

| Kind of item | `source_publication` goes to | Records |
|---|---|---|
| article, book review, popular press, editorial, online publication, poem, response, letter | `journal:journal.title` | 71 |
| contribution to a book | `imprint:imprint.title` | 13 |
| exhibition, presentation | `meeting:meeting.place` (the venue) | 20 |
| conference paper, performance | `meeting:meeting.title` | 5 |
| any kind, when the cell is only a link | `metadata.identifiers` (url) | 13 |
| film, recording, patent, report, book, interactive resource, unpublished paper | a note, "Source: ..." | 20 |

Also read in `fac_pubs`: `multimedia_url` (39 rows) as a link to the work,
and `comments` / `custom_citation` as notes (a note that is only a link is
recorded as a link). One publisher is now inferred from its link (36500403,
Oxford University Press); the rest stay "Unspecified", since the export
names no publisher for these collections.

Decisions taken, to confirm:

- **The periodical title is kept as written.** About fifteen carry the
  volume and pages inside it ("Monumenta Nipponica 70, 2: 326–328", "Math.
  Intelligencer 36 (2014), no. 1, 78–79"); these are not split into
  `journal:journal` volume, issue and pages.
- **An exhibition's source is its venue**, often with the dates in the same
  cell ("Lycoming College Art Gallery, Williamsport, PA January 19-February
  19, 2012"); it is kept whole in `meeting:meeting.place`.
- **Kinds with no obvious home keep the source as a note**: a record label
  ("Albany Records"), a patent number ("Patent Number: US9279188B2"), a film
  festival, a report's grant reference.
- **Every record keeps the type the export gives it**, but for the 8
  "article" rows of `fac_conf`. They are papers given at conferences, with
  the conference in the meeting details and no journal, and since
  2026-12-11 they are imported as conference papers.

Still on the generic mapping: 17 small Faculty collections (161 records) and
the 10 Student ones. Columns with data it does not read there: `rights`
(78 rows), `description` (44), `venue` (27) and the other exhibition columns
of `art-faculty-exhibitions` (`exhibition_type`, `visual_work_type`,
`technique`, `medium`), `multimedia_url` (92, of which `fac_coll` 56).

## How the output differs

### `fac_journ.json` (2,118 records, 1,538 changed)

| | Before | After |
|---|---:|---:|
| Records with `pids.doi` | 0 | 1,253 |
| `doi`-scheme entries in `identifiers` | 947 | 0 |
| `url` identifiers | 1,209 | 911 |
| …of which `doi.org` links | 318 | 4 (the shared DOIs) |
| Records with `publisher` | 0 | 1,385 |
| **Records with neither DOI nor publisher** | **2,118** | **642** |
| Records with `copyright` | 60 | 56 |
| Records with `description` | 1,761 | 1,763 |
| Titles with markup or doubled spaces | 62 | 0 |
| Tags containing `;` | 26 | 0 |
| User tags | 6,886 | 6,997 |
| Proxied links | 5 | 0 |
| Organizational creators | 0 | 3 |

### Other files

| File | Records | Changed | Neither DOI nor publisher | Other |
|---|---:|---:|---|---|
| Faculty `inventory.json` | 751 | 272 | 748 → 600 | `pids.doi` 0 → 27; publisher 3 → 151; no creators 4 → 0 |
| Faculty `books.json` | 157 | 10 | 1 → 1 | titles and tags tidied |
| `bucknell-occupied.json` | 28 | 28 | 28 → 0 | publisher constant |
| `bucknell_digital_scholarship.json` | 1 | 1 | 1 → 0 | publisher constant |
| `bucknell-press.json` | 136 | 1 | 0 → 0 | one title tidied |
| `dssrf.json` | 26 | 26 | 26 → 0 | publisher constant |
| Student `inventory.json` | 141 | 110 | 141 → 141 | no date 18 → 0; no creators 10 → 9 |
| `honors_theses.json` | 718 | 718 | 718 → 0 | publisher constant; titles tidied |
| `masters_theses.json` | 312 | 312 | 312 → 0 | publisher constant; titles tidied |

No record was added or removed in any file.

### Reported problems

| Workbook | Conversion issues | `check` findings |
|---|---|---|
| Faculty and Staff Scholarship | 104 → 43 | 124 → 3 |
| Student Scholarship | 149 → 0 | 159 → 9 |
| BU Press | 0 → 0 | 0 → 0 |
| Thesis Collection | 0 → 0 | 0 → 0 |

The 43 remaining Faculty issues are all values deliberately left out and
listed for a person to look at: 23 volume/issue/page cells, 10 unreadable
DOIs, 6 shared DOIs, 4 non-rights statements.

## Open items

### Will still be rejected by KC Works

1. ~~1,384 records have neither a DOI nor a publisher.~~ Settled: see
   "Publisher \"Unspecified\"" below.
2. **9 student records have no creators**: front matter of the Comparative
   Humanities Review with an empty author list (5522171, 5522790, 5522793,
   5523005, 5523010, 5523020, 5523024, 5523044, 5523046).
3. **Record 3071353** failed on staging with "missing title" although it has
   one. It is the only title over 255 characters, which suggests a length
   limit; not confirmed, and the title has not been shortened.

### Not verified against the server

- The `pids` block follows the shape given for this work; the Import API
  reference does not document it.
- That every ROR id used is in the affiliations vocabulary of the KC Works
  instance. An id the instance does not know would fail validation.

### Source data worth correcting in the spreadsheet

- Unreadable DOIs, omitted: 14167445 (`10.3390`), 38462101
  (`10.193/pnasnexus/pgae195`), 38455108 and 38350916 (no prefix), 13564122
  and 11807791 (`.` where `/` belongs), 9578961 (`0.1016/…`), 22316567 (a
  space inside the DOI), 11690040, 11805300 (`Unknown`).
- Names: 28893249 (`[1823-1908]` as a family name), 39482337 (`Kim (Education
  Department)`), 34038163 and 16535464 (trailing comma).
- The three shared-DOI pairs listed above.

### Files

- **Access is not restricted, and now there are files to restrict.** The
  client readme asks for Bucknell: Occupied, all BU Press items and the
  `honors_thesis_b` / `masters_thesis_b` items to be restricted to Bucknell:
  610 records with files (135, 27, 293 and 155). To be decided before a
  production run. A further 26 records with files are under an active
  embargo (23 theses, 3 faculty). Since 11 December 2026 the inventory
  profile sends these with `files: "restricted"` beside the embargo (see
  "After the sign-off review" in `bucknell_remapping.MD`); before that the
  embargo restricted nothing.
- **The Import API states no request-size limit.** Whether the server takes
  a multi-gigabyte request is not known; `upload-client` sends at most 1 GB
  of files per request unless told otherwise, but the 7.2 GB and 1.4 GB
  films each need a request of that size. Try one large file on staging
  first, or leave them out with `--size-limit`.
- The six `enst411` records whose files cannot be located, and the six
  held-back supplementals that may in fact be public (above).
- **Files Digital Commons links out to.** 41 Faculty records have a full
  text and a `download_url` on another site; the 15 sampled all link out
  from their page instead of serving the file, yet the archive's copy is
  attached (89 MB in all). Not restricted: the rule covers an empty
  `download_url` only.
- **`access.files` is not verified against the server.** The Import API
  reference does not document the `access` block; that it takes
  `files: "restricted"` and hides the files is to be confirmed on staging.
- **Where the held-back files should live.** The 64 hidden supplementals
  are saved on local disk at upload. A lasting home, such as a private
  bucket, is to be decided.

### Outside this work

- 151 journal articles in the two `inventory.json` files have no journal
  block, because their rows have no `src_journal` (for the student journals
  the journal is the collection itself).
