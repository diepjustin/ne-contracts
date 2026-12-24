# Things that bit us

Expensive to rediscover: what went wrong, how it was found, and what guards it now. Moved out of the [README](../README.md) in Dec 2026 (audit T2).


**`find` where it wanted `find_all`, for about a year.** `get_view_url` took the first
`ViewDocument` link on a record's detail page and stopped. Every record with amendments,
renewals or a signed copy alongside the award kept one document and dropped the rest —
~67,000 documents, ~9% of contracts and ~19% of state agency rows. Nothing failed: every
row had a working link to a real PDF, the round-trip URL verification passed, and the page
looked complete. It was found by a reader clicking through to the state's own page for a
UNL Axon contract and counting nine documents where the site offered one.

The general shape is worth more than the fix: **a scraper that takes the first match will
never tell you there was a second.** When a page can hold a list, count it and record the
count, even when today's answer is always one.

**Ranged HTTP requests are unusable on GitHub Pages.** A range request advertising gzip —
which browsers always do, and `fetch()` cannot override — is served against the
*compressed* representation. Ask for bytes 100–115 and you get 16 bytes of a gzip stream
plus a `Content-Range` denominator that is the compressed length. This is why deferred
data is block files, never byte ranges. Pages *does* gzip `application/octet-stream`, so
raw binary compresses in transit with no client-side work.

**The site's search results live in server-side state that expires.** After ~2,000 pages
of continuous paging every further page returns "No results found", indistinguishable
from the end of the data. Reading it as the end once marked UNL purchase orders complete
at 144,425 of 178,573 records, with no error anywhere. The scraper re-runs the query and
returns to its position; that fired twice during the Medical Center's 9,186 pages and
saved ~170,000 records. **Any long paginated scrape of this site needs that recovery.**

**A `<tr>` cannot be 24 million pixels tall.** The virtual scroller sizes spacer rows to
the full list height, which browsers cap at 2^24 px. At 739,605 rows × 33 px that is
24.4 M and the bottom third of the table silently becomes unreachable — the scrollbar
just stops. The page caps the track at 15 M px and scales scroll position past that.

**The sticky filter bar was taller than the phone it was pinned to.** `.controls` had been
`position: sticky` since the first commit, at every width. On a phone it wraps to 668px
(375 wide) or 732px (320 wide), and `fitScroller` holds the table at `MIN_TABLE_H`
(220px) and expects the reader to scroll the page to reach it — so the pinned bar
followed that scroll down and sat on the table. Swept with `document.elementFromPoint` at
every page-scroll offset, the most of the table ever visible was 0px at 375x667,
390x664, 320x640 and 320x568, 164px at 390x844 and 60px at 844x390, and a focused row
sat underneath the bar at every one of them (`focus()` at each, and a real Tab press from
Reset at 375x667). Desktop and tablet were
fine, because the page barely scrolls there and the bar never gets the chance to stick.

The bar is now static at `(max-width: 720px), (max-height: 700px)`. Sticky needs the
viewport to hold its 12px offset, the bar and the 220px table: 900px for an upright phone
375 wide, which almost none has once the browser's own bars are counted, and ~623px
above 720 wide, where the tallest bar (391px, just past the breakpoint) sits. 700
leaves a row of wrap for fonts wider than the macOS ones it was measured with. After: the
full 220px of table reachable and the focused row uncovered at all six; still sticky at
768x1024, 1024x768 and 1280x800. `tests/test_page_layout.py` cascades the stylesheet for a
given viewport and fails if the bar is sticky anywhere it cannot fit. **A sticky element
has to be shorter than the viewport, less whatever it must leave room for, at every
width the page supports** — check it at a phone size, not just the one it was drawn at.

In Dec 2026 the bar went: the filters are a rail beside the list, or a sheet opened over it
on a phone, and the list's height is the stylesheet's rather than a script's measurement
of everything around it. `scripts/check_page.cjs` now asks the same question in a browser
at fourteen window sizes, and the test refuses anything pinned above the list.

**Both purchase-order forms wrap their description column, and both parsers stopped at
the first line.** The single worst bug here, and it survived because the documentation
asserted the opposite: that the University's 40-character column *cut* the text and we
were faithfully reproducing the state's truncation. It does not cut, it wraps. A reader
checked document `4740007268` and found the site showing "GENERAL CONSTRUCTION SERVICES
FOR" where the state wrote "GENERAL CONSTRUCTION SERVICES FOR REMODEL OF BOB DEVANTEY
SPORTS CENTER PER UNL INVITATION TO BID 909353-12." on a $15,027,565.88 purchase order.

| | scale of the loss | cause |
|---|---|---|
| University | 54,280 of 58,060 items wrapped; **93% truncated** | read only the line carrying the money columns |
| State agency | **892 of 1,367 tails discarded** | rejected any tail containing a digit |

Neither continuation can simply be appended, for different reasons. On the University
form, PDF extraction does not emit the page in reading order, so the lines under a row
are often the vendor address block and then the table header — `FURNITURE` is the stop
list, built by counting the most common line following an item across 40,000 documents.
On the state form the tail may be the *next row*; the marker is its four-decimal quantity
and unit-price columns, because nobody types "1.0000" into a description and the digit
test that preceded it took `1/2 PINT/CONTAINER, 1%` with it.

Both caps were also doing the cutting themselves — 12 lines bound 26% of University
items, and the state's 80 characters sat below the 99th percentile of genuine tails. They
are now 25 and 400, chosen so they never bind. If either starts binding, the form has
changed and the fix belongs in the stop lists, not the cap.

Three further row-skipping bugs came out of diffing a full re-extract rather than
sampling: four-decimal unit prices (a capacitor order described itself as "SHIPPING", the
one line priced in whole cents), no-charge rows printing one money column instead of two
(an antibody order kept only what it was billed for), and the form being chosen by
whichever pattern fired first — which made University rows start matching inside state
grocery orders once the money pattern widened.

**`A`, `D` and `N` in detail URLs are not entity-determined.** True at two entities and
at five, false at 92. Stored as the 98 combinations that actually occur.

**`load_progress()` returns a pair.** Binding it to one name made every entity test as
uncollected. See the `meta.incomplete` guard rail above — this is half of why it is
there.

**The site renders entity names in caps on state result grids** (`DRY BEAN COMMISSION`)
but the dropdown uses title case. Rows record the canonical dropdown name.

**A two-day outage marked every active contract in the database Expired.** On the night
of 17 Aug 2026 the state's search answered "No results found" for every entity. That is
not a shape `--daily` was built to doubt: `scrape_entity` re-runs the query and resumes
when a page *after* the first comes back empty — the guard that saved 170,000 records
from expiring session state — but an empty *first* page is treated as a clean finish.
So `seen` came back empty, `known - seen` was everything, and one run wrote:

```
Patched 10,358 row(s) Active -> Expired.
Patched 12,233 row(s) Active -> Expired.
Patched 21,472 row(s) Active -> Expired.
```

44,063, which is every active record there was. The run was green and every step
succeeded. Nothing in the data could show it had happened, and nothing could undo it:
`--daily` only ever flips Active to Expired, so there was no path back to the truth.

**A guard rail for exactly this existed and did not fire.** `check_daily_diff.py` fails
when an entity loses more than half its active records in a day. It runs
`if: publish == 'true'`, which in Aug 2026 meant the Sunday-only publish leg; 17 Aug was a
Monday, so it did not run for six days. And even on a Sunday it would have been too
late: it gates *publishing*, while the damage is done by the scrape, which has already
rewritten the CSV and saved it to the Actions cache. A
check that runs before publishing cannot protect data that is already written.

So the refusal now lives in the scrape, where the write happens. An entity that returns
nothing while it had five or more active records is refused, as is one where more than
half of 20+ active records vanish at once; both re-check next run. Ordinary expiries
still flip, and a small body genuinely clearing out its four contracts still flips — a
guard that freezes the database would be its own bug, so both cases have tests.

**It compounded quietly.** Once every record read Expired, the next night's scrape had no
memory of them: `known_active` was empty, so all 44,063 active contracts looked new and
were written again as fresh rows. The only reason that never reached readers is that
publishing was gated to Sundays at the time, so no build shipped in between. **That
margin is gone** — publishing is nightly as of Sep 2026, and the same outage today would
be on the site the same evening. It is the refusals inside `scrape.py`, added after this,
that stop it now; the weekly gate was luck, not a defence. Repaired by deleting the
two poisoned Actions caches and rebuilding from the pre-outage one; the restored counts
came back at exactly 44,063 active and 695,542 expired, which is the local count less the
128 duplicate rows the build drops — that reconciliation is what proved the older cache
was undamaged.

**Then the refusal froze the database it was guarding.** The first version had no floor:
any entity answering empty was refused, however few records it had. On 25 Sep 2026 the
state stopped listing the one active record of the Coordinating Commission for
Postsecondary Education, and that one real ending was refused every night after. The
scrape time and the diff report were written only on a night every entity finished, so the
state dataset's stamp stuck at 24 Sep — and the page shows the oldest stamp — while the
300 flips patched on those four nights (42, 118, 120 and 20 rows) reached no report:
`check_daily_diff.py` went on printing "Guard rail passed: 2 dataset-run(s)" with the
state never among them. The test claiming a four-contract body could clear out had only
ever emptied three of the four. The floor is now five, the guard rail's own
`MIN_BASELINE`, and a night that does not finish still reports what it patched. What the
floor costs on a night the state answers empty is under "Daily updates".

**The End column was blank for every row, from the first build.** A local `var end` for
the virtual scroller's row window shadowed the module-level `end` column, so
`fmtDate(end[id])` read a property off a Number. Three things hid it: the payload was
always correct, the crc32 selftest on `end` passed the entire time because it checks the
payload rather than the page, and the CSV export sits outside that function — so exported
files carried end dates while the table never did. Renamed to `stop`. Both of these were
found by Justin reading the live site, not by any check in this repo.

Two things now stand where nothing did. `no-shadow`, via `scripts/lint_page.py`, refuses
the declaration itself, and found six more of that shape still live — including a
parameter named `end` in `unpackDocuments`. And `?selftest=1` now reads the rendered
table back out of the DOM and compares it against what the CSV export builds for the same
rows, so a correct payload rendered wrongly fails a check instead of shipping. See
"Linting the page" and "What `?selftest=1` checks".

**The page explained a blank description by guessing, and was wrong a quarter of the
time.** It told readers a missing description was "most likely a scanned image rather
than text". True of 89,180 documents; false for the 29,663 that have a perfectly good
text layer and simply defeated our parsers — 16,736 of those carry over 2,000 characters
of extractable text. As a population statistic the sentence was defensible; standing
under one specific contract it was a false claim about that document, and it also
quietly blamed the state for our own parser's limits.

Spotted by reading the site, not the code: the documents looked like native PDFs. The
page now says only "No description could be read from this document." The cause is
knowable per document — `doc_text.jsonl` records `text` or `scanned` for every one — so
this could be reported precisely rather than dropped, but a plain sentence beats a
confident wrong one, and the breakdown lives here instead (see "Descriptions" above).

**"No document" and "we could not find out" were the same value.** For about two days
from 17 Aug 2026 the state stopped serving documents: `ViewDocument` returned an ASP.NET
error page, and detail pages kept returning HTTP 200 while quietly rendering no link at
all. That is byte-for-byte what a contract with no document attached looks like, and
`get_view_url()` returned `""` for both — so a scrape during the outage would have
recorded "no document" as a fact for every new contract and published a site with
silently missing links. No step would have failed.

Nothing was actually damaged, but only by luck: the state's *search* was down at the same
time, so the nightly found no records to write, and publishing was weekly then, so no
build shipped either. A partial outage — search up, documents down — would have poisoned
the data on any publish day, and every night is a publish night now.

`get_view_url()` now answers three ways: a URL, `""` for a page read cleanly that offers
nothing (a real fact), and `None` for could-not-tell. A `None` record is held back rather
than written, so it stays unknown to the CSV and the next run asks again. Because the
outage made detail pages look *legitimately* empty, no amount of page parsing can tell
the two apart — so `document_service_healthy()` checks three documents known to carry
files before a scrape starts, and both `--daily` and a full sweep refuse to run when all
three have stopped offering theirs. It is deliberately biased towards "up": a canary that
cannot be fetched proves nothing and is skipped, so rotted canary URLs cannot silently
halt every run. One request when the state is healthy.

**Not one of the 32,227 "unavailable" documents was ever a 404.** `extract_text.py`
filed a document as unavailable — the state has no file, never asked about again — on
either a 404 or a 200 whose body was not a PDF. Only the second ever happened. Every one
of those verdicts was reached from a 200, 17,991 of them `image/tiff`: real scans the
state does hold and we could not parse. The corpus reported "the state has no file to
serve" for 32,227 documents, and the run summary printed those words, without the state
having once said so.

Found while adding the health gate below. The classifier now separates a 404
(`unavailable`) from a file we cannot read (`unsupported`, not retried but not an
absence either) from anything that is not a file at all (`error`, retryable), and
`--retry-non-pdf` re-asks the ones already on disk. It also keeps a hash and the first
300 characters of any non-PDF body, because the 14,185 HTML answers already recorded
cannot be told apart from an outage page — nothing kept the body.

**The state's document service went down again on 22 Aug 2026, and `extract_text.py`
had no guard.** Every `ViewDocument` request returned HTTP 200 with an HTML error page:
*"An internal error occured: An error occurred within the Unity API: The type
initializer for 'Hyland.Core.CoreUtility' threw an exception."* `document_service_healthy()`
had guarded `scrape.py` since the August outage, but `extract_text.py` fetches documents
on its own and was never taught the lesson.

A run started that morning would have recorded a permanent absence for every document it
touched. Worse, `--retry-errors` — the pass most worth running, over 14,586 recoverable
documents — would have spent that verdict on exactly those. The gate is now in front of
the extraction loop, one request before the run and nothing written until it answers,
and `run_extraction_cycles.sh` stops rather than spinning because it runs under `set -e`.

Nothing was damaged, again by luck: the outage happened on a day nobody was extracting.
That is twice now that the thing standing between this project and poisoned data was the
calendar.

**A row with no document blocked every rebuild for two days.** The permalink triple
`?doc=&agency=&type=` is disambiguated by appending `&d=<view token>`, and `build_site.py`
refused outright when an ambiguous row had no token to be named by — correctly, because
shipping it would mean a link that silently opens its twin. On 22 Aug 2026 the state
added Peru State College's `80-3-3305` renewal beside the existing one: Tutor.com,
$5,600 both times, 2025-26 expired with no document and 2026-27 active with one. A
renewal, not a duplicate, so both rows need to stay addressable.

Nothing was wrong with the guard except that it had no answer. A row with no document
does not need naming: within its group, *not* carrying `&d=` is what identifies it, and
the page now resolves a bare permalink to the member with no document. That works for
exactly one such row, so the refusal stays for two — measured across all 741,653 rows
there are 302 ambiguous groups, one has a document-less member and none has two.

Worth noting how it surfaced. The build had been green since 20 Aug because CI restores
the previous payload and only rebuilds when the cache key misses; the row landed in the
nightly's CSVs and sat there. A push touching `scripts/**` missed the key, forced the
first real rebuild in two days, and found it. The cache key is doing the job it was added
for — but between rebuilds, a data condition that breaks the build is invisible.

**`write_payload()` copies the meta dict it is given.** The search index's `wordCount`
and the vendor groups are added afterwards, so on a full build they never reached
`meta.json` — only `--descriptions-only` rewrote the file at the end, which is the sole
reason the published build ever had them. Every full build was shipping with vendor
grouping silently absent. `meta.json` is now written last and re-read to confirm.
