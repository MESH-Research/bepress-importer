## 1.15.0 (2026-12-15)

### Feat

- **testing-app**: mark another tester's problem as resolved, or remove their check
- **testing-app**: a sign-off can be set aside by another tester

### Fix

- **media**: a dead media link is kept as a link to the work
- **bucknell**: every group keeps the link to a work with no file
- **testing-app**: the list of records shows a sign-off that was set aside as such

## 1.14.0 (2026-12-13)

### Feat

- **vocab**: update vocab from Works staging
- **bucknell**: an exhibition's venue is spread over the event's dates, title and place
- **transforms**: event_venue reads an event's dates, venue, place and curators out of one cell
- **profiles**: a sheet's journal can leave some kinds of row alone
- **bucknell**: a publisher named in words is the publisher of a work in fac_pubs
- **publishers**: the list knows four record labels and eleven small publishers
- **bucknell**: the cutoff-wall items name the National Science Foundation as funder
- **bucknell**: the Sylvan Dell report names the course it was written for
- **bucknell**: a comment in prose is the description of a record that has none
- **bucknell**: an "Editorial Staff" keyed as a person is an organization
- **bucknell**: the student journals' articles carry their volume and issue
- **bucknell**: a press book's page count is its pagination, not a tag
- **bucknell**: a record's notes say where Digital Commons listed the work
- **bucknell**: each discipline of a work is one of its tags
- **convert**: a repeated tag is kept once
- **transforms**: split keeps whole the names a vocabulary list holds
- **vocab**: the Digital Commons discipline names
- **bucknell**: the link to a work kept elsewhere is an identifier of its record
- **transforms**: a link exported with escaped ampersands can be read as written
- **bucknell**: Bucknell is the publisher of the series it brought out itself
- **transforms**: an embargo is carried as lifted or with its files held back
- **bucknell**: two departments are joined by a pipe
- **bucknell**: FAST subject headings for exhibitions, installations and podcast episodes
- **bucknell**: Bucknell's records carry the bisonworks prefix
- **create-testing**: pair rows with prefixed records and keep sign-offs' keys
- **show**: find a row by its import id, with or without the prefix
- **convert**: records carry their profile's prefix in the import id
- **profiles**: a profile names the prefix of its records' import ids

### Fix

- **log**: a journal that leaves some rows alone can be written to the conversion log
- **bucknell**: a contribution to a book filed in fac_journ has its book in the imprint fields
- **bucknell**: an article filed in fac_books has its journal in the journal fields
- **bucknell**: a press book's purchase link opens though its title was typed into it
- **bucknell**: the podcast's name is not one of an episode's tags
- **bucknell**: a comment on a contribution to a book stays a note
- **bucknell**: a thesis comment that is only the word "PUBLIC" is not a note
- **convert**: a recording the record already has is not attached a second time
- **convert**: the summary tells an embargo's restriction from a missing download link
- **bucknell**: a recorded colloquium talk is a video recording
- **convert**: an advisor's name is read as a name, and once
- **names**: a particle is a particle whatever its case
- **bucknell**: the player Digital Commons showed a link in is not a medium of the work
- **convert**: a running embargo holds back any file the record is given
- **bucknell**: a running embargo holds back the files, and a lifted one is kept
- **profiles**: a record id prefix is letters, digits, dots, dashes and underscores
- **convert**: keep the profile's prefix out of the names of files

## 1.13.0 (2026-12-11)

### Feat

- **bucknell**: a podcast episode carries the title of its podcast
- **bucknell**: a DOI written in a conference paper's citation is the paper's own
- **bucknell**: keep student authors' class years in the notes
- **bucknell**: an article from a student journal names its journal
- **bucknell**: an ENST 411 report names the course it was written for
- **bucknell**: an editor named outside the book collections is a contributor
- **bucknell**: keep disciplines and manuscript_id in the record's notes
- **convert**: a record's notes are a JSON object, one key for each column mapped to them
- **convert**: a cover image with no download link is not a withheld file
- **bucknell**: import the metadata columns the profile was leaving behind
- **testing-app**: show a record's created date as a field
- **convert**: import authors' email addresses as identifiers when a profile asks
- **convert**: timestamp, joined and places transforms; affiliations and unnamed people in name lists
- **testing-app**: Dockerfile, compose file and README for the generated folder
- **testing**: read the file lists of restricted records one by one
- **testing-app**: design the pages
- **cli**: add create-testing
- **testing-app**: tie each cell to the fields it fed
- **testing**: write the data file of sampled records
- **testing-app**: pages, password and sign-off
- **testing**: draw a repeatable sample of every kind
- **testing**: describe an imported record in readable fields
- **testing**: say which columns feed which field
- **testing-app**: read the data file and keep sign-offs
- **testing**: copy the base app into a folder of its own
- **testing**: find the rows a profile imports
- **testing**: read every record of a collection from the server
- **readers**: keep each row's spreadsheet row number
- **testing**: outline the generator and the data file it writes

### Fix

- **bucknell**: a conference paper typed as an article is a conference paper
- **bucknell**: a copyright notice typed as a comment on a conference paper is the copyright
- **bucknell**: work out a missing publisher from the row's download link too
- **bucknell**: the kind of work an exhibition shows is a tag, not one of its media
- **bucknell**: keep the cover images of two books public
- **create-testing**: show each sampled record as the server holds it, not as its listing does
- **testing-app**: keep a changed record's note on its own row of the list
- **testing-app**: a changed record keeps its problems and is to be checked again
- **convert**: keep mapped contributors beside those of the contributor columns
- **testing-app**: keep sign-offs and problem reports standing when a record changes
- **bucknell**: import the description column as the abstract
- **testing-app**: tolerate sparse records in the data file
- **testing-app**: clear answers for a broken data file, a huge id and a refused sign-off
- **testing-app**: say which sign-offs count in the CSV, and make it open cleanly in Excel
- **testing-app**: pressing Enter never signs a record
- **testing-app**: sign only the record the tester was shown
- **testing**: give the data file the permissions the umask asks for
- **testing**: refuse odd targets and never remove what the copy did not write
- **testing**: credit the record id column to the import id only
- **testing**: list each group's records in spreadsheet order
- **testing**: steadier, clearer reads of a collection
- **testing**: say when listed files are restricted, and keep the DOI field to the DOI
- **cli**: refuse create-testing --only for a collection with no workbook
- **testing**: keep the rest of a titled table when describing a record
- **testing**: do not credit a column to a mapping that passes it over
- **testing**: keep the sample steady when records are added or removed
- **testing-app**: refuse cross-site posts and keep notes inert in the CSV
- **testing**: refuse a data file that is a symlink
- **testing**: never write through a symlink in the target folder

## 1.12.2 (2026-12-03)

### Fix

- **hard-delete**: remove soft-deleted records along with published ones

## 1.12.1 (2026-12-02)

### Fix

- **convert**: read the ISBNs out of a cell mapped to the isbn scheme

## 1.12.0 (2026-12-02)

### Feat

- **upload**: search the server for records whose fate was not learnt
- **import**: leave a report of the run for reading

### Fix

- **bucknell**: tweak manifest file
- **upload**: search only the collection the records were sent to
- **upload**: read the imported records from where the server lists them

## 1.11.0 (2026-12-02)

### Feat

- **media**: give yt-dlp the deno it needs for YouTube
- **tools**: fetch deno, and keep every tool at its release's current build
- **profile**: download the media behind Bucknell's multimedia_url
- **import**: media settings in the manifest
- **upload-client**: send media from the media cache
- **convert**: fetch media through a cache while converting
- **convert**: attach downloaded media and keep its link
- **media**: tell files, recordings, pages and dead links apart
- **media**: remember what each media link turned out to be
- **ytdlp**: describe and download a link with yt-dlp
- **tools**: fetch yt-dlp and ffmpeg for the machine running the import
- **profiles**: read the [media] settings
- **profile**: map the faculty colloquium collection as presentations
- **convert**: return the rows no section of the profile takes
- **import**: add the import command
- **collections**: confirm on the server that a sub-collection is under its parent
- **import**: run a whole import from a manifest
- **collections**: find, create and link collections on the server
- **manifest**: read an institution's import manifest
- **layout**: keep logs, payloads and receipts out of the conversion directory's root

### Fix

- **media**: remember only what was learnt about a link
- **import**: fetch no media in a dry run
- **media**: say plainly why a link could not be reached
- **media**: let yt-dlp contact only the sites it knows
- **media**: connect only to the addresses that were checked
- **media**: read an answer only when it is seen to come from a public address
- **media**: ask only plain public addresses, and check where an answer came from
- **ytdlp**: never let a link be read as an option
- **import**: report unconverted rows and stopped runs, and keep the key out of every report
- **upload-client**: judge each record by its own batch and name the ones not imported
- **collections**: create and link nothing below a sub-collection whose link failed
- **convert**: say which records the import restricted, and group repeated notes
- **import**: write formula-like cells of the failures list as text

### Refactor

- **upload-client**: make the upload a stage that reports every record
- **convert**: make conversion a stage the manifest run can call

## 1.10.0 (2026-11-30)

### Feat

- **hard-delete**: add --dry-run to list the records without deleting them

## 1.9.0 (2026-11-30)

### Feat

- **profile**: map faculty conference papers and other faculty publications by their source publication
- **profiles**: limit a field mapping to some rows with when and otherwise
- **profile**: map faculty contributions to books with the book they appeared in
- **transforms**: read editors, ISBN, page range, series and volume for works inside a book
- **convert**: write one file per Bepress collection for rows sharing the generic mapping
- **files**: restrict the files of a record that has no download link, instead of holding them back
- **files**: hold back the file of a record that has no download link

### Fix

- **check**: leave out the replay payloads a debug upload saves beside a collection

## 1.8.0 (2026-11-30)

### Feat

- **profile**: attach Bucknell's archive files
- **cli**: file cache, held-back directory and size batching for upload-client
- **upload-client**: send each record's files, batched by size and streamed from disk
- **upload**: cache archive files and keep held-back files beside an index
- **convert**: take the archive listing from S3 or a file, with cover-page and size-limit options
- **s3**: list an archive prefix and download an object
- **log**: open the conversion log with the files skipped for size
- **convert**: write each record's archive files into its files field
- **files**: decide a record's files from its archive folder
- **archive**: read a bucket listing and sort a record folder's objects
- **profile**: read the archive location and file columns from [files]
- **profile**: name the publisher "Unspecified" where none is given or inferable

### Fix

- **deps**: add the AWS CRT extra so credentials from `aws login` can be used
- **upload-client**: a batch whose files cannot be made ready is held, and the run goes on
- **upload**: a failed re-run keeps the KC Works record already in index.csv
- **files**: two records in one folder never end up with the same file name
- **files**: the cover-page PDF stands in for one file, not for all of a record's files
- **check**: compare file names within a collection, not across the directory
- **upload**: keep index.csv cells from being read as spreadsheet formulas
- **archive**: a long public name that also begins a hidden name is ambiguous
- **archive**: tell hidden from public supplementals by whole names only

## 1.7.0 (2026-11-27)

### Feat

- **ror**: pass over filler words and leave a single word that is not a whole name
- **ror**: take the ROR result that has every word of the affiliation text
- **profiles**: ROR ids for affiliations in the Bucknell inventory
- **cli**: look affiliations up in the ROR API during convert
- **convert**: give creators' affiliations ROR ids when the profile asks
- **ror**: match affiliation text to ROR ids with a cached API lookup
- **transforms,builders,profiles**: recover stranded DOIs, drop class years from names
- **profiles**: second pass on Bucknell inventory output after review
- **convert**: report omitted journal cells and dates taken from a fallback
- **transforms,builders**: tidy titles, tags, links, creators and journal cells
- **profiles**: make Bucknell inventory output import-ready for KC Works
- **convert**: report statements kept out of the copyright field
- **transforms**: keep only genuine rights statements in copyright
- **publishers**: infer a missing publisher from the row's own traces
- **convert**: register existing DOIs in pids.doi when the profile asks
- **transforms**: never emit a doi identifier that is not a DOI
- **pids**: move a record's existing DOI into an external pids.doi block
- **doi**: read bare DOIs out of messy spreadsheet cells

### Fix

- **ror**: a place may only follow the organisation's whole name
- **ror**: a rival only unsettles a match when it bears the same name
- **ror**: require the affiliation text to be the organisation's official name

## 1.6.0 (2026-11-26)

### Feat

- **upload**: back up an existing receipts file before overwriting it
- **upload-client**: carry on through every batch after a failure
- **upload-client**: add --batch option to send records in batches
- **hard-delete**: add command to hard-delete a collection's records
- **upload**: add --all-or-none/--no-all-or-none flag to upload commands

## 1.5.0 (2026-11-21)

### Feat

- **upload-client**: make printout of curl to issue byte-identical import file
- **uploadclient**: add new upload optui to use kc works upload client

## 1.4.0 (2026-11-20)

### Feat

- **upload**: exhaustive --debug transcript for Import API uploads

### Fix

- **gitignore**: add new entries to gitignore

## 1.3.0 (2026-09-21)

### Feat

- **cli**: show command dumps one record straight from an export
- **profiles**: Bucknell-specific Content Inventory profile with row-routed collection mappings
- **convert**: auto-detect and import Content Inventory exports

### Fix

- **profiles**: route inventory pub_link to work-level url identifiers

## 1.2.1 (2026-08-06)

### Fix

- **bucknell_remapped**: update documentation on bucknell remapping exercise

## 1.2.0 (2026-08-06)

### Feat

- **profiles**: apply bucknell client remapping instructions
- **transforms**: validate url-scheme identifiers
- **transforms**: row-scanning transforms run on empty source cells
- **transforms**: rights constants, related identifiers, namespaced tags, thesis university and merged splits
- **profiles**: inventory export profile with published-only row filter
- **profiles**: append flag for shared list targets
- **profiles**: row filter to exclude non-published records
- **readers**: fall back to cp1252 for non-utf8 csv exports

### Fix

- **cli**: skip non-record json files when loading collections

## 1.1.0 (2026-07-29)

### Feat

- **convert**: conversion provenance log in json and plaintext
- **profiles**: bucknell profile covering all eight export sheets
- **transforms**: identifier segment splitting and additional description wrapper
- **upload**: KC Works import API upload with per-record receipts
- **cli**: interactive wrangling workflow with audited change log
- **vocab**: vocabulary sync from live InvenioRDM endpoints
- **rules**: rule registry, built-in validation rules and vocab snapshots
- **changelog**: human-readable wrangling.log summary derived from the change log
- **changelog**: revert events for change-level and record-level undo
- **changelog**: append-only change log with per-field chains and replay
- **cli**: inspect and convert commands with coverage report and profile scaffold
- **convert**: deterministic conversion to KC Works import JSON
- **transforms**: author, contributor and journal/imprint builders
- **transforms**: scalar transforms for dates, identifiers, licenses and text
- **edtf**: EDTF subset emitter and validator
- **profiles**: TOML sheet-mapping profiles
- **readers**: normalized table reading for xls, xlsx and csv

### Fix

- **cli**: ignore directories when loading collection json files
- **cli**: shorten command summaries so help lines are not truncated
- **rules**: stop flagging legitimate trailing periods in names

### Refactor

- **cli**: rename command entry point to bepress-importer
