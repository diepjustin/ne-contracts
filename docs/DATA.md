# What's in the data

Reader caveats, coverage and how descriptions are made, moved out of the [README](../README.md) in Dec 2026 (audit T2). Figures are from when each part was written, and say so where it matters.


**About 774,000 records across 92 entities** (773,901 on 5 Dec 2026) — every state agency, board and commission the
database lists (83), plus all nine University of Nebraska and Nebraska State College
campuses. Both Active and Expired, contracts and purchase orders. **The initial
collection finished on 9–11 Aug 2026; since then each night re-reads the Active
records**, plus, since 5 Nov 2026, the University and state college purchase orders that
first appear already ended. A contract or state-agency record the state publishes already
ended can still be missing (see the caveats below).

| | Records |
| --- | ---: |
| University of Nebraska Medical Center | 238,763 |
| 70 state agencies with records (13 have none) | 235,169 |
| University of Nebraska Lincoln | 209,526 |
| University of Nebraska Omaha | 28,167 |
| University of Nebraska Kearney | 18,696 |
| Wayne State College | 5,562 |
| Chadron State College | 871 |
| University of Nebraska Central Administration | 821 |
| Peru State College | 489 |
| Nebraska State College System | 131 |

Two campuses hold 61% of everything, almost all purchase orders. On the agency side
three dominate: Correctional Services (61,783), Health & Human Services (60,682) and
Roads (39,253) are about 70% of state agency records.

The page names any outstanding entity itself, reading the scrapers' checkpoints, so a
partly-collected entity is never silently indistinguishable from an empty one.

## Caveats worth knowing before you quote it

The scraper reproduces the state's records faithfully, including their errors.

- **This is not a complete record of state spending, and the gaps are not random.** The
  state's own [FAQ](https://das.nebraska.gov/materiel/contract-database/faq.html) says
  the database excludes contracts from Health & Human Services, the University, the
  State Colleges, Veterans' Affairs, Education, the Commission for the Blind and
  Visually Impaired, and the Nebraska Investment Finance Authority "that provide
  specific aid, assistance, or services to a specific individual." Those are among the
  largest agencies here, so their totals understate what they actually spend. **Do not
  read an agency's total as its budget.**
- **A handful of records carry billion-dollar values and will dominate any total.** The
  largest are three Medicaid managed-care contracts at $6,650,000,000 each, then
  `58-1-1451` (EBSCO, UNL) at $4,000,000,000. Some are plausibly real not-to-exceed
  ceilings on multi-year statewide programs rather than errors — the state's FAQ says
  service contracts are valued at the estimated cost of the whole contract including
  renewals. Treat the top of the amount column as ceilings, not money spent. The status
  bar's total is the sum of the recorded amounts for the rows shown, and inherits every
  caveat in this list.
- **The Show menu's totals** (by vendor, by hand-reviewed company, by agency, by the
  year a record begins; added Dec 2026) add up the same rows as the status bar, with the
  same caveats, and correct nothing. A university contract and the purchase order for
  the same deal both count (156 likely pairs, $1.33 B, in the 9 Nov 2026 search audit), and
  the three $6.65 B Medicaid contracts may be one program total recorded three times
  (inferred, not checked against the documents). Each line names its largest record, and
  says so when that record is a quarter or more of the line, which is how such a figure
  shows itself: on the 22 Dec 2026 data, one $6.65 B record is 94% of UnitedHealthcare of
  the Midlands' $7.04 B. A by-year line counts a record's whole amount in the year it
  begins. "By vendor" is the state's spelling; "by company" combines only the spellings in
  `scripts/vendor_groups.json`. The download (`nebraska-contracts-totals_...csv`) carries
  every line, the vendor as the state spelled it, and the address of the rows added up.
- **One edit by the state can move every total.** Until 8 Nov 2026 the largest record
  was `95601`, HHS / "CREIGHTON UNIVERSITY - ALL PAYMENTS", at $38,025,000,000. That
  night the state changed it to $195,000, and the sum of every record here fell from
  about $109 B to $71.0 B. A total quoted from this page is the total on the day it was
  read; `data/changes.jsonl` records each such change, and since Dec 2026 the page shows
  them: the row's panel lists every change logged to it, the *When* box finds amounts
  changed in the last 7 or 30 days, and `feed.xml` carries one entry a night (see
  [New and changed records](#new-and-changed-records)).
- **Vendor names are fragmented, and the site only partly repairs it.** The state
  records one firm many ways: 26 spellings of Hausmann Construction total $1.40 B where
  the largest single spelling shows $903 M. About 9,000 vendor strings sit in a cluster
  with at least one other, holding **$11.02 B** between them. Four companies have been
  reviewed by hand and grouped; the rest have not. See [Open work](../README.md#open-work).
- **Purchase orders are not a Higher Education thing, even though the site makes them
  look like one.** The search form only offers a Contract/Purchase Order filter for
  Higher Education, so on the agency side the distinction is invisible — but it is in
  the records. Ten of the 33 agency document-type codes (`O9`, `OM`, `OP`, `X7`, `Y6`,
  `Y7`, `Z8`, `Z9`, `ZO`, `ZP`) are filed under "Purchase Orders", covering 152,210
  records, about 65% of agency data. Overall the dataset is 619,601 purchase orders to
  118,594 contracts — the reverse of what the interface implies.
- **Document types are the source system's internal codes**, not labels. The state
  publishes no key. `scripts/type_groups.json` maps each to the category its detail page
  files it under, which is what the page filters on; the raw code stays in the table
  (hover the Type cell) and in the CSV export. That mapping is a sampled observation,
  and one code contradicts it: `PO`, which the site's own Purchase Order search returns,
  has a detail page headed "Contracts". The map overrides it, since the search filter is
  the better authority.
- **Only documents active on or after 1 January 2014 are in the database at all.**
  Anything that expired before then was never loaded, so early years are sparse in a way
  that reflects the database's construction rather than state spending.
- **The same document number can appear twice under one agency.** Usually a vendor
  rename, sometimes a genuine amendment: `45500` at the Medical Center is $2,558,983
  expired and $21,204,743 active. 176 triples repeat; 5 are two different documents.
- **Document `41780` begins 09/28/2223** and ends 09/28/2023. Filter on begin > end to
  find that class of error — the page has a checkbox for it.
- Open-ended records commonly carry an end date of `12/31/2099` or `01/01/2099` (and 19
  carry `12/31/9999`). The page shows those three exact dates as *open-ended*, with the
  date as recorded on hover; sorting and the CSV export use the recorded date.
- **Some published values cannot be right as they stand**, and the page keeps them:
  56 negative amounts (−$75.8M in all), 317 records that end before they begin, and 158
  with a year before 1900 or after 2100 other than the placeholders above — 511 rows on
  the 22 Oct 2026 data. Each carries a small ⚠ mark naming the problem, and every total
  includes them as published; the record count says how many are in the current view.
- Vendor names are displayed with runs of whitespace and control characters collapsed
  (1,532 rows have a double space). The CSV export, the vendor groups and every join use
  the state's exact string.
- **CSV exports say when and what they are.** The file is named
  `nebraska-contracts_<data date>_build-<build id>_<n>-records_page-links.csv` (Export CSV)
  or `..._state-source-links.csv` (Export + source links); the link column is "Record
  Link (this site)" or "State Source URL" accordingly, and every line ends with a "Data As
  Of" column holding the scrape time. A text cell starting with `=`, `+`, `-`, `@`, a tab
  or a CR is prefixed with an apostrophe so a spreadsheet shows it instead of evaluating
  it; numbers, including negative amounts, are left as numbers.
- Amounts are as recorded by the state. An Active record whose amount, vendor or dates
  move is rewritten by `--daily` with the new values, and the move is recorded in
  `data/changes.jsonl`; an Expired record keeps the values it had when it was last
  collected. Until late Oct 2026 `--daily` only recorded the move, so Active rows held the
  values of the 9–11 Aug 2026 full scrape.
- The state's own entity list contains a typo — "Deaf & Hard of Dearing" — preserved
  verbatim, because matching the source exactly is what makes the links work.
- **The state updates daily** (per its FAQ).
- **A record can publish several documents, and until Aug 2026 only the first was
  captured.** `get_view_url` used `soup.find` where it wanted `find_all`. UNL's Axon
  contract `CW33053` publishes nine; this held one. Measured on a 900-row random sample:

  | | rows sampled | rows with a document | rows with more than one | documents published | held |
  |---|---:|---:|---:|---:|---:|
  | Purchase orders | 400 | 396 | 0 | 396 | 396 (100%) |
  | University contracts | 200 | 194 | 19 (9.8%) | 221 | 194 (88%) |
  | State agencies | 300 | 249 | 48 (19.3%) | 328 | 249 (76%) |

  About **67,000 documents corpus-wide**, ~93% of them state agency. A purchase order is
  one document and sampled 0-for-400; contracts accumulate amendments and renewals.
  `scripts/backfill_documents.py` re-asks every already-scraped record and writes
  `data/documents.jsonl`; the page lists them when you click a row. **Rows the backfill
  has not reached yet are `docCount` 255 — unknown — and the page says nothing about
  them.** Coverage so far is `meta.docCheckedRows`.
- **Records the state publishes already ended were mostly missing from 11 Aug to 5 Nov
  2026, and outside purchase orders they still can be.** The nightly run searches only
  `Status=Active`, so a record that first appears `Expired` — typically a short University
  purchase order that starts and ends within a day or two — never entered the dataset.
  University purchase-order numbers form one counter shared by UNL, UNMC, UNO, UNK and
  Wayne, and in the weeks measured (mid-Sep to early Oct) about a quarter of them were
  absent: roughly 430–590 records a week, typically small (median $222, about $2 M a week
  in all). A separate stretch of about 2,570 purchase orders with begin dates 21 Aug–4 Sep
  was missing too; a stale restore of the data on 11 Sep is the likely cause, but that is
  unverified. Measured in the 13 Oct 2026 audit; on 5 Nov the state listed about 3,460
  Expired UNL purchase orders beginning since 1 Aug that the data lacked, and about 340 at
  UNK. Since 5 Nov 2026 the nightly also sweeps the Expired purchase orders of every
  higher-education entity and appends the ones it has never held, and a one-time catch-up
  read them back to 1 Aug 2026 (see "Daily updates"). Contracts and state-agency records
  are not swept; the 13 Oct audit put about 90% of the loss in University purchase orders,
  so a contract or state record first published already ended can still be missing.
- **A stretch of the state's own data is nearly empty, and some old Expired rows here may
  no longer exist there.** Very few records end between May 2020 and early August 2021 —
  about 50 purchase orders in those fifteen months, against about 2,300 a month normally —
  and an earlier, independent scrape (6 Aug 2026) shows the same hole, so it is in the
  state's data, not a gap in this collection. Counts and totals for records that begin in
  2020 or 2021 are low because of it. The hole's upper edge sat at five years before the
  9–11 Aug 2026 collection, and six rows present on 6 Aug and gone by 9 Aug all ended on
  the two days that crossed it, which suggests the state drops some records five years
  after they end. That is an inference: the state was not asked and no document link was
  tested. Expired rows are never re-read here, so as of 13 Oct 2026 about 9,700 rows
  ending 9 Aug–12 Oct 2021 (about 150 more each day) may be gone from the state while
  still listed here.
- **Some rows show an AI-generated summary, and it is not the state's words.** For
  scanned documents the site can show a one-sentence summary that a local language model
  wrote from OCR text. It sits in its own box under the label "AI-GENERATED SUMMARY",
  says it is not verified and is not in the CSV export. It is searched only when you
  tick *AI summaries*, and a row found that way alone is marked **AI**. It names the
  document it summarizes, which is not always the one the row links to. It can be
  wrong, or say nothing about the document. See
  [Generated and OCR'd content](#generated-and-ocrd-content) before quoting one.

## New and changed records

**First seen** is the date this site's nightly scrape first found a record. It is an
observation of this site's, not a date the state publishes, and it says the record
appeared on the state's site at some point after the previous night's scrape. After a
missed night the window is longer: nothing distinguishes a record posted that day from
one posted during the gap. The date is the UTC day the scrape ran, about 4 a.m. Central,
so it is the morning after the evening the state's data is from.

It comes from `data/documents.jsonl`: the nightly writes a record's entry the night it
appends the row, so the earliest `seen` per record is the night it was first listed
(`scripts/change_log.py`). Two things get **no date**, and the column is blank:

- Everything read on or before 11 Sep 2026, the nightly's first night in this
  repository. The 9–11 Aug full scrape, the 28–30 Aug document backfill and that first
  night all read records that were already there; their dates say when this site got
  round to a record, not when it appeared.
- A record never read for its documents.

Together those are 743,234 of the 779,285 rows a build of the `hub-data-2026-12-22`
release publishes.

A record the expired sweep found is dated but marked **first found already ended**
(hover the date; the panel says so), and the *New* presets and the feed leave it out:
it is a record the Active-only nightly missed while it was running, not a new contract.
5 Nov 2026, the sweep's first night, holds 8,530 of them (measured on the same release). The sweep marks its own
`documents.jsonl` entries (`"via": "sweep"`) since Dec 2026; for earlier ones the build
infers the same from the flip ledger, which records every row the sweep appended on the
night it did. On that build: 24,419 rows dated as new, 11,632 first found already ended.

A record the state renamed (a new vendor spelling, so a new Detail URL) keeps the date
of its first URL, followed through the vendor changes `changes.jsonl` logs.

**Changes** are `data/changes.jsonl` joined to the published rows, values exactly as the
state wrote them. The *When* box's "Amount changed" presets count a record whose amount
the log shows moving in the window. The windows end on the newest night either log
holds, not on the reader's clock. 5,793 logged changes reach a published row on that
build; the log begins on 11 Sep 2026, so a record's panel shows nothing
from before then.

The build writes three files for this, beside the payload: `firstseen.bin` (2 bytes a
row: days since 1970, the top bit for "first found already ended", 0 for no date),
`changes.json` (the joined log, in columns) and `feed.xml`, an RSS 2.0 feed with one item
per night for the last 30 nights: the counts, the ten largest new records and the ten
largest amount changes, each linking to the record, and the item linking to the page
filtered to that night (`?when=seen-YYYY-MM-DD`). Pages publishes the feed at the site's
root. The CSV export carries First Seen as its last column.

## Descriptions

The state publishes no "scope of work" field, so there is nothing to scrape for it. But
most documents contain one, written by whoever filed them, and `scripts/extract_scope.py`
lifts it out of the PDF **verbatim**. Nothing in a description is generated, summarised
or rewritten — every description on the site is the state's own words, which is what
makes it quotable. Typos, inconsistent capitalisation and abbreviations are theirs and
are kept. (Some scanned documents also carry a separate, labelled, unverified AI summary
beside the description; it is never mixed into one. See
[Generated and OCR'd content](#generated-and-ocrd-content).)

**574,933 of 773,901 rows have one** on 5 Dec 2026 (540,074 of 739,605 in Oct).
They come from three places, in this order of preference:

| source | rows | what it is |
|---|---:|---|
| line items | 533,497 | what was bought, off the purchase-order table |
| cover sheet | 3,836 | a summary someone wrote by hand on a University contract |
| SERVICES clause | 2,737 | the contract stating its own scope, where there is no cover sheet |

Three more are in `extract_scope.py` and **none of them is in the published data yet** —
all three land at the next extraction run, and the two written on 22 Aug 2026 are still
short of the check this file demands of them (see below).

| source | rows | what it is |
|---|---:|---|
| direct_purchase | 7,577 | Roads' one-sentence notice that a purchase produced no contract |
| purchasing_bureau | 879 | the State Purchasing Bureau's "Contract to supply and deliver…" |
| cover_sheet_form | 548 | the University's flattened DocuSign cover sheet |

`purchasing_bureau` is ranked below line items, not above. It was tried above them, on
the strength of a purchase order that reads "GSA MODEL; FRIEGHT; HULL QUOTE ITEM F" off
its table and "One Time Purchase to supply and deliver AirBoats to the State of Nebraska"
here. Across the corpus that ordering rewrote 671 existing descriptions and the trade
went both ways: a boat whose line items gave its length, beam and transom became "to
supply and deliver boat", and "SNOW GROOMER FOUR CYLINDER" became "SNOW GROOMER". The
state writing a headline is not the state writing a better description, and choosing
between two of its own phrasings is not this file's call. So it fills blanks and touches
nothing already described.

**Both parsers are unverified against source documents.** All 8,456 extractions are
ordered subsequences of their own document's text, and the tests pass, and that is
exactly the evidence that was sufficient for the truncation bug too. The state's document
service has been down since 22 Aug 2026, so the ten-real-documents check under "Guard
rails" has not been run. Do not publish an extraction release built from these until it
has.

`cover_sheet_form` is the oldest of the three. The University has a second
cover sheet that is a filled PDF form rather than prose, and DocuSign flattens it on
export: every field label is written out in one run, then every filled value in another,
so "DESCRIPTION OF PURCHASE" ends up dozens of lines from its own answer. It recovers
**548 descriptions** out of the 22,086 readable documents nothing else describes — 2.5%,
which is worth having and is nowhere near a solution.

**How a positional parser was checked.** Nothing in that form identifies the description
except its position in the value run, which is how one contract's words get attributed to
another. `scripts/verify_form_geometry.py` answers an independent question: it downloads
the real PDF and reads where the ink is, taking whatever sits level with and to the right
of the "DESCRIPTION OF PURCHASE" label, then compares that against what the parser
claimed from flat text. The first sample of 40 agreed 37 times; the three failures were
real and none of them would have been caught by a test:

- two documents whose description field was simply blank, so the term dates slid into its
  place and would have been published as the contract's scope
- one that extracted as `/\x04EZ\x03\x11h^` where the page plainly reads "travel" — a font
  encoding pypdf cannot map

With guards for both, a fresh sample of 60 agreed 60 times. This is the same lesson as
the truncation bug, in a new form: the tests all passed both times, and only the source
document settled it. Geometry cannot be used in the parser itself — doc_text.jsonl holds
no coordinates and re-reading 739,605 PDFs is a 20+ hour download — so it stays a
sampling check.

Things worth knowing before quoting one:

- **A description is one document's text, not the contract's official scope.** It is
  whatever the filer typed. Read the source document before quoting; every row links to
  it.
- **Descriptions carry administrative text alongside the substance** — invoicing
  instructions, project numbers, contact names, change-order logs. These are kept
  deliberately rather than filtered, because on some documents the actual scope appears
  *after* the boilerplate, so a filter aimed at the noise removes the substance.
- **A blank is not a statement about the contract.** It means we could not read a
  description out of the document, not that the contract has no scope. The page says so
  where it happens rather than leaving an empty cell to be misread. It deliberately does
  not say *why*, because the reason varies and we were getting it wrong. Measured over
  the 118,843 blanks where the state does publish a document:

  | why it is blank | documents | share |
  |---|---:|---:|
  | the PDF is a scan with no text layer | 89,180 | 75.0% |
  | readable text, but our parsers found no description in it | 22,086 | 18.6% |
  | the state says the item was a direct purchase with no contract | 7,577 | 6.4% |

  That last group is not a failure of any kind: those documents consist of a single
  sentence from the state — *"This item involved a direct purchase which did not result
  in a contract. Therefore, there is no contract available for this item."* — and are
  every one of them Department of Roads spending. From the next extraction run they stop
  being blank: the sentence is the state's own answer, published verbatim as the
  `direct_purchase` source, and it beats our "No description could be read from this
  document" because it is true and ours is merely not false.
- **Searching descriptions is opt-in.** The index is a separate 9.92 MB download, fetched
  only when you tick the box, so it costs nothing for readers who do not use it.
- **Filtering by whether a row has one is not.** The page's Description control —
  all records / has one / has none — reads `descsrc.bin`, which is resident, and each
  description is captioned with where it came from. Both exist because the same text
  reads completely differently depending on which parser produced it, and because a
  reader clicking University contracts hits a blank five times in six and reasonably
  concludes the database has no descriptions at all.

**94.8% is a coverage figure for readable documents, and it hides where the gap is.**
Purchase orders carry the vast majority of the descriptions, and a purchase order's
description is a list of what was bought. Contracts — the records worth reading — are
where there is almost nothing:

| | rows | has a description | blank, document exists | no document |
| --- | ---: | ---: | ---: | ---: |
| University contracts | 35,681 | **12.8%** | 82.9% | 4.3% |
| State agency records | 235,410 | **42.0%** | 40.3% | 17.7% |
| Purchase orders | 468,642 | **93.2%** | 5.9% | 0.8% |

**On a large share of University contracts the scope is not in the document at all.**
1,161 of the blank ones carry the identical sentence *"...to render the services and
provide the deliverables identified in Section 1 of Exhibit A"*, and the state publishes
the agreement without the exhibit. That is a limit of what is disclosed, not of the
parsers: no pattern and no OCR run reaches a scope that was never filed. A heading-based
parser was measured against those 7,165 documents and rejected — 56% of what it returned
was template boilerplate repeated across hundreds of contracts and 32% began mid-sentence,
which would have published a tax clause as a contract's scope. Guarded hard enough to be
safe it reached 154 documents, 2.1%, and still got Oracle's warranty clause. This agrees
with the 5.4% ceiling under "Open work"; do not spend a week here either.

## Generated and OCR'd content

Everything above is the state's own text. Two things on the site are not, and both are
kept apart from it.

**OCR.** Scanned documents have no text layer, which no parser can read (see "Open
work"). `scripts/ocr_pilot.py --engines vision` runs them through Apple's Vision framework
(via `ocrmac`), so it needs macOS and never runs in CI. It renders up to 200 pages and
keeps up to 100,000 characters per document, and appends one record per document to
`data/ocr_pilot.jsonl` (about 1.2 GB; the last record for a token wins). In mid-Oct 2026
it held 109,173 documents, 105,460 of them with text. **OCR text never enters
`scope.jsonl` or the descriptions**: it would sit beside the state's own words, which
this page promises are verbatim, so it stays local until someone decides otherwise.

**AI summaries.** `scripts/generate_ai_summaries.py` asks a local model (Ollama,
`gemma3:12b` since 23 Dec 2026, `llama3.1:8b-instruct-q4_K_M` before; temperature 0.2,
one request at a time) for one sentence of at most 40 words about each OCR'd document, or
the literal `UNCLEAR` when the text is too garbled. Only the first 4,000 characters of the
OCR text are sent. A text that is nothing but a cancelled or deleted notice is recorded
unclear without asking the model (`"model": "rule:notice"`). Records append to
`data/ai_summaries.jsonl`, and the newest non-error record for a token is the one the build
publishes, an unclear one included; `scripts/run_summary_redo.sh` re-summarizes the Llama
records with Gemma in half-hour slices that keep out of the nightly's way. The `model`
field says which model wrote each summary.
`--shard I/N` splits the backlog across machines. Nothing checks a sentence afterwards.
Neither job's dependencies are in `requirements.txt`: OCR's are pinned in
`requirements-ocr.txt` (`ocrmac`, PyMuPDF, Pillow and PyObjC, at the versions the Mac
runs), and the summaries need Ollama with `ollama pull gemma3:12b`.
Summary records written since 23 Oct 2026 carry `generated_at`; older ones have no date.

Where a summary goes:

- `pages.yml` downloads `ai_summaries.jsonl.gz` from the `ai-summaries-data` release
  whenever it rebuilds (falling back to the newest `extraction-data-*` release while that
  one is missing), and warns when the asset is more than 14 days old; with neither, it
  builds without summaries.
- `scripts/publish_ai_summaries.sh`, run on the Mac at the end of each night that installed
  a fresh hub-data release (and by hand when needed), publishes the file to one
  stable release, `ai-summaries-data` (asset `ai_summaries.jsonl.gz`), and
  `scripts/publish_scope.sh` does the same for `scope.jsonl` (`scope-data`,
  `scope.jsonl.gz`). Each refuses a file that does not parse, names a model
  `build_site.AI_MODELS` does not list, or holds less than the copy already published,
  and records the count and sha256 in the release notes. `pages.yml` reads
  those two releases first.
- `build_site.py` joins a summary to a row by the row's own view token first. Where the
  row's own document has no summary (or only `UNCLEAR`), the first summarized of the
  record's other documents, in the state's order, stands in — the same rule descriptions
  follow — and a summary keyed on a view token several rows share reaches all of them.
  Until Oct 2026 only the row's own document counted, and every summary of an amendment
  or attachment (19,639 on 22 Oct) was dropped as "unmatched". On the 22 Oct data that
  rule change took the rows showing a summary from 84,721 to 87,245, 2,504 of them from
  another document.
- The payload carries them as the `ai/` blocks, `aisrc.bin` (which model wrote each row's
  summary), `aidoc.bin` (which of the record's documents was summarized, as a position in
  the state's list; 255 = not known) and `meta.aiModels` / `meta.aiCount` /
  `meta.aiFormatVersion` (2 since `aidoc.bin`; versioned apart from `formatVersion`
  because `--ai-summaries-only` never touches a resident file). The panel says "Summary
  of <file name> (document k of n)" above every summary and marks that document in the
  list; a page meeting a newer `aiFormatVersion` than it knows shows no summaries. A
  summary is not in the description search index and not in the CSV export. Since Dec
  2026 the summaries have an index of their own, `aiwords.bin` / `aipostings.bin` (same
  format as `words.bin` / `postings.bin`, `meta.aiWordCount` words), written by
  `write_ai_files` so `--ai-summaries-only` refreshes it; the page searches it only when
  the *AI summaries* box is ticked and marks rows found through it alone.
- The row panel shows it in its own box, labelled "AI-GENERATED SUMMARY", with the note
  *Generated from OCR text and not verified. Meant to help you decide whether to open the
  source document, not to be relied on as fact — read the original before citing anything
  here.*

What to know before trusting one (measured 13 Oct 2026):

- About one in five summarises a one-line state placeholder page — "Document Cancelled"
  or "PO has been deleted." — so it says nothing about the contract, and some call the
  document blank or incomplete: 19.1% of the generated summaries that have text (19,878
  of 104,174), and about 22% of the boxes the site shows (18,933 of 84,527 match a
  placeholder summary exactly). Nothing filters them out.
- About 0.7% of the other summaries state a dollar amount, date or number that is not in
  the OCR text. Of 26 such cases checked by hand, 15 were wrong or unsupported — some
  amounts off by 10× to 1,000×, some years invented — 6 were true but not literal, and 5
  were false alarms.
- About three quarters of all OCR'd characters (74.6%) are never sent: the model sees the
  first 4,000 characters of each document, and 48.7% of documents are longer.

How it runs. Both jobs run on one Mac under launchd, not in CI; their LaunchAgent plists
(`com.justindiep.ne-contracts.ocr-catchup` and `…ocr-recapture`) are not in the repo.
`scripts/run_ocr_catchup.sh` runs nightly at 04:30, from `~/Developer/ne-contracts`
rather than the iCloud copy, under `caffeinate`. launchd does not wake a sleeping Mac: a
run missed while it slept fires at the next wake, which can be mid-morning. The job does
more than OCR. It first downloads that day's `ne-contracts-hub-data-<date>` release (the
CSVs and `scrape_meta.json` the GitHub nightly publishes) instead of scraping its own
copy, which had drifted from what the site shows; `--local-scrape` still scrapes instead.
It waits up to three hours for that release, trying every ten minutes: in Nov 2026 GitHub
was starting the nightly 6-8 hours late, so the release landed between about 04:20 and
05:45 Central, and on 6, 8 and 9 Nov the job, which then tried once, ran every step on
the night before's data. It takes only those four files, not the release's `documents.jsonl.gz`,
so the Mac's own build calls the document count of newer records unknown, which nothing
it feeds depends on. Then come
`build_site.py`, a prune of every `d/` build but the current one, `extract_text.py`,
`extract_scope.py`, `ocr_pilot.py` and `generate_ai_summaries.py`. Since Dec 2026 the night
ends by publishing: after a night that installed a fresh release, it runs
`publish_scope.sh` and `publish_ai_summaries.sh` (each only if the step that makes its file
succeeded) and dispatches `pages.yml`, so the site has them the same morning. Until then
publishing was done by hand with no reminder, and descriptions sat unpublished from 9 Nov
to 5 Dec 2026 while the page called about 6,000 new records' documents unreadable.
`NE_OCR_AUTO_PUBLISH=0` turns it off. Since the nightly is now dispatched from the Mac at
22:20 (see [Nightly automation](../README.md#nightly-automation)), its release is normally out long
before 04:30.

It publishes only when `data/scrape_meta.json` itself says every dataset was scraped
tonight (`nightly_gate.py`, the test daily.yml's gate makes), not merely that a release
installed. A document whose fetch, OCR or summary failed is tried again on later nights,
up to three attempts and 500 a step a night (`ocr_io.retry_tokens`), so one bad night is
not permanent; `ocr_pilot.py` stops before fetching anything if PyMuPDF or Pillow do not
load, and `generate_ai_summaries.py` if Ollama does not have its model. `extract_text.py`
takes `data/.ocr.lock` when run by hand too. Text cut at 4,000 characters loses its
partial last line, and a description that runs to the cut ends with "…" and carries
`"partial": true` in `scope.jsonl`.

A step that fails does not stop the ones after it, but the script now exits with the
first non-zero step code: 3 when the day's release is not out yet, 4 when it is unusable
(nothing in `data/` is replaced), 2 when OCR or summaries ran but more than half of the
night's items failed, 75 when another run holds `data/.ocr.lock`. Each step's exit code
and duration go to `logs/ocr_catchup.log` and to `logs/ocr_status.json`, which also
records the start and finish times, the commit and how many OCR and summary records the
night added. Nothing outside the Mac reads it yet. `scripts/update_live_checkout.sh`
brings that checkout up to `origin/main`: fast-forward only, requirements reinstalled
when they change, tests run, and a rollback if they fail.
`scripts/oneoff/run_ocr_recapture.sh` was a one-time backlog job. The first OCR pass kept 6 pages
and 4,000 characters per document; on 17 Sep 2026 the caps went to 200 and 100,000 after a
corpus-wide check found 24,344 documents (22.4%) had run past the page cap, and a
recapture run redid 23,504 documents (the file as it stood before is
`data/ocr_pilot.jsonl.bak-before-full-page-recapture`). Which documents to redo was chosen
by hand and is not scripted, so running `run_ocr_recapture.sh` on a fresh `data/` would
OCR everything.
