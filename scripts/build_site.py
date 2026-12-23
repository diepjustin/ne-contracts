"""Normalize the scraped CSVs into a compact JSON payload for the static search site.

The raw CSVs are ~76% URLs, most of it repeated on every row. The Nebraska detail
URL has six query params, and only two actually vary per record:

    A, D, N   vary together, but not by anything we can name
    DT        determined by document type
    DN        unique per row
    V         1:1 with vendor, so derivable from the vendor index

A, D and N looked entity-determined at two-entity scale and again across five,
but at full scale twelve agencies carry more than one N and three N values span
agencies -- so any rule stated in terms of entity is wrong somewhere. Rather
than guess a better key, the three are stored as one deduplicated table of the
combinations that actually occur (98 of them across 295,895 rows) with a small
index per row. That is correct whatever the state keys them on.

So we ship the varying parts and rebuild the rest in the browser. Every URL is
round-trip verified against the original before the payload is written.

Document types are discovered from the data rather than declared. Higher
Education uses two readable ones ("Contract", "Purchase Order"); State agencies
use the source system's internal codes ("O4", "ZO", "OP", ...), and how many
exist isn't knowable up front. DT stays keyed by type alone -- verified against
live data that a given code maps to the same DT in every agency.
"""

import argparse
import array
import base64
import collections
import csv
import datetime
import json
import gzip
import hashlib
import math
import os
import random
import re
import sys
import zlib
from urllib.parse import urlparse, parse_qs, quote, unquote

import ne_format
from record_identity import record_key

# Paths resolve against the project folder (the parent of scripts/), so the
# scripts work no matter which directory they are invoked from. index.html and
# data.json sit at the folder root because that root is the published URL.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Keyed by dataset name, matching the stamps scrape.py writes to scrape_meta.json.
DATA = {
    "contract": os.path.join(ROOT, "data", "nu_contracts.csv"),
    "purchase-order": os.path.join(ROOT, "data", "nu_purchase_orders.csv"),
    "state": os.path.join(ROOT, "data", "state_agencies.csv"),
}
SCRAPE_META = os.path.join(ROOT, "data", "scrape_meta.json")
SCOPE_JSONL = os.path.join(ROOT, "data", "scope.jsonl")
AI_SUMMARIES_JSONL = os.path.join(ROOT, "data", "ai_summaries.jsonl")
OUT_DIR = ROOT

DETAIL_BASE = "https://statecontracts.nebraska.gov/Search/SearchDocuments"
VIEW_BASE = "https://statecontracts.nebraska.gov/Search/ViewDocument?D="

DOCUMENTS_JSONL = None   # data/documents.jsonl under ROOT, read when called


def withdrawn_documents(path=None):
    """document_key of every record whose latest documents.jsonl entry lists no document.

    The CSV's View URL is what the record offered when it was scraped. When the backfill
    or a later nightly read the record's page again and found nothing, the link points at
    a document the state no longer publishes: 2,283 rows on 5 Dec 2026 (audit D5). The
    build publishes those rows as having no document, so the page links to the state's
    record page and says it publishes none, which is what the state shows now. The CSV is
    left as it was scraped.
    """
    path = path or DOCUMENTS_JSONL or os.path.join(ROOT, "data", "documents.jsonl")
    if not os.path.exists(path):
        return set()
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    from scrape import load_documents  # noqa: E402
    return {k for k, e in load_documents(path).items() if e.get("n") == 0}


def load_document_counts(detail_urls, view_tokens):
    """(docCount column, row -> packed document list, drift report).

    Joins data/documents.jsonl onto the payload's rows by the hash of each
    row's detail URL. Rows the backfill has not reached get DOC_COUNT_UNKNOWN
    rather than 1: the backfill runs in sittings over ~33 hours, so a build
    between them has hundreds of thousands of unasked rows, and calling those
    "one document" would be a claim about rows nobody has looked at. See
    ne_format.DOC_COUNT_UNKNOWN.

    The row's primary document stays whatever the CSV already says. The state
    does not list documents in date order, so a newly filed one can appear
    first and shift the row's first token -- and descriptions are keyed by that
    token, so adopting the new one would orphan them. Two different things can
    happen and only the second is a problem:

      moved    the CSV's document is still published, just no longer first
      gone     the CSV's document is no longer published at all, so that
               row's description now describes a document the state has
               withdrawn

    Both are counted and reported; neither changes what is written.
    """
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    from scrape import document_key, load_documents  # noqa: E402

    store = load_documents(os.path.join(ROOT, "data", "documents.jsonl"))
    counts = array.array("B", bytes([ne_format.DOC_COUNT_UNKNOWN]) * len(detail_urls))
    packed = {}
    moved = gone = clamped = 0

    for row, detail in enumerate(detail_urls):
        entry = store.get(document_key(detail))
        if entry is None:
            continue

        count = entry["n"]
        if count > 254:
            # 255 is the unknown sentinel, so a genuinely enormous list has to
            # stop at 254 rather than wrap into "nobody asked".
            clamped += 1
            count = 254
        counts[row] = count

        documents = entry.get("documents")
        if not documents:
            continue

        tokens = [d["token"] for d in documents]
        if view_tokens[row]:
            if view_tokens[row] not in tokens:
                gone += 1
            elif tokens[0] != view_tokens[row]:
                moved += 1
        packed[row] = ne_format.pack_documents(
            [{"token": base64.b64decode(unquote(d["token"])),
              "name": d["name"], "size": d["size"]} for d in documents])

    checked = sum(1 for c in counts if c != ne_format.DOC_COUNT_UNKNOWN)
    return counts, packed, {"checked": checked, "moved": moved, "gone": gone,
                            "clamped": clamped}


# A u8 column holds the values 0..255, so a dictionary it indexes can have 256 entries.
U8_ENTRIES = 256


def check_u8_dictionary(name, size):
    """Stop the build, by name, when a dictionary has outgrown the u8 column that indexes it."""
    if size > U8_ENTRIES:
        sys.exit(f"{name} dictionary has {size} entries — the column is a u8 "
                 f"(at most {U8_ENTRIES}); widen it")


def load_entities():
    """Every entity the scraper knows about, alphabetized.

    Sorted here rather than in the page: index.html renders the dropdown in
    whatever order this list arrives in, so sorting once at build time is all
    the ordering the UI needs.
    """
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    from scrape import HIGHER_ED_ENTITIES, STATE_ENTITIES  # noqa: E402

    return sorted(set(HIGHER_ED_ENTITIES) | set(STATE_ENTITIES))


ENTITIES = load_entities()
STATUSES = ["Active", "Expired"]


def type_groups(codes):
    """Each code's category ("Contract" / "Purchase Order"), parallel to `codes`.

    The raw code stays the canonical value -- it keys the DT lookup and shows in
    the table -- but nobody can filter on "Z8", so the page offers these instead.
    A code missing from the map groups as itself rather than being guessed at.
    """
    with open(os.path.join(ROOT, "scripts", "type_groups.json"), encoding="utf-8") as f:
        mapping = {k: v for k, v in json.load(f).items() if not k.startswith("_")}

    unknown = [c for c in codes if c not in mapping]
    if unknown:
        # An annotation, not a plain line: P4 sat unmapped for about seven weeks in
        # 2026 with the warning buried in the Pages log (audit G3).
        print(f"::warning title=Unmapped document type::no group for document type(s) {unknown} — "
              f"add them to scripts/type_groups.json; they will filter under their raw code")
    return [mapping.get(c, c) for c in codes]


def incomplete_coverage():
    """Datasets still missing entities, as ["<entity> (<label>)", ...].

    Read from the scrapers' own checkpoints rather than declared by hand, so
    the page stops warning about a gap the moment that gap is actually filled.
    Without this, an entity whose scrape never finished looks identical to one
    the state simply has no records for -- which would quietly invite the wrong
    conclusion about an agency's spending.
    """
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    from scrape import (HIGHER_ED_ENTITIES, STATE_ENTITIES, STATUSES,  # noqa: E402
                        load_progress, progress_file)

    labels = {"contract": "contracts", "purchase-order": "purchase orders", "state": "records"}
    gaps = []
    for dataset in DATA:
        entities = STATE_ENTITIES if dataset == "state" else HIGHER_ED_ENTITIES
        path = os.path.join(ROOT, progress_file(dataset))

        # No checkpoint file means we do not know this dataset's coverage -- not
        # that none of it was collected. The distinction matters because the
        # three possible answers are not equally wrong: staying silent risks a
        # reader misreading a real gap, while announcing 101 false gaps tells
        # every reader that the whole state is half-collected when it is
        # finished. The second is louder and worse, and it shipped: moving the
        # build into CI left the checkpoints behind on the laptop, and the live
        # site spent 17 Aug 2026 declaring every agency "still being collected".
        if not os.path.exists(path):
            print(f"warning: {progress_file(dataset)} is missing — cannot report {dataset} "
                  "coverage, so claiming no gaps rather than claiming all of them")
            continue

        # load_progress returns (finished combos, partial positions). Binding the
        # pair to one name makes every membership test false and reports the whole
        # state as uncollected -- which is exactly the wrong direction for a note
        # whose job is to stop readers misreading a gap.
        done, _partial = load_progress(path)
        missing = sorted({e for e in entities for s in STATUSES if (e, s) not in done})
        gaps += [f"{e} ({labels[dataset]})" for e in missing]
    return gaps


def to_ymd(mdy):
    """MM/DD/YYYY -> integer YYYYMMDD, or 0 if unparseable."""
    parts = mdy.split("/")
    if len(parts) != 3:
        return 0
    m, d, y = parts
    try:
        return int(y) * 10000 + int(m) * 100 + int(d)
    except ValueError:
        return 0


def to_amount(raw):
    try:
        value = round(float(raw.replace("$", "").replace(",", "").strip()), 2)
    except ValueError:
        return 0.0
    # float() accepts "NaN" and "inf". NaN != NaN, so a single one makes the
    # round-trip comparison report a whole 100,000-row chunk as differing, and
    # an infinite amount is not a figure anyone should be shown: both read as
    # unparseable, like any other text that is not a number.
    return value if math.isfinite(value) else 0.0


def scraped_at():
    """When the source data was last pulled, as an ISO-8601 string, or None.

    Each document type is scraped by its own run, so the dataset is only as
    current as its stalest half — report the oldest of the completion times.
    Returns None when any type is unstamped (data predating scrape_meta.json),
    so the page can fall back rather than overstate freshness.
    """
    try:
        with open(SCRAPE_META, encoding="utf-8") as f:
            stamps = json.load(f)
    except (OSError, ValueError):
        return None

    if not set(DATA) <= set(stamps):
        return None

    try:
        # min() raises TypeError if the stamps mix offset-aware and naive times.
        oldest = min(datetime.datetime.fromisoformat(stamps[k]) for k in DATA)
    except (TypeError, ValueError):
        return None

    return oldest.isoformat(timespec="seconds")


def find_permalink_collision(docs, entity_column, type_column, view_tokens):
    """Rows that share a permalink while pointing at *different* documents.

    Returns a list of row lists, one per ambiguous group, empty when there is
    nothing to disambiguate.

    The shareable link is ?doc=&agency=&type=, and it identifies a record only
    while that triple is unique. Row ids would be shorter, but they move on
    every rebuild -- a row-id permalink silently points at a different contract
    after the next scrape. Document number alone is not enough either: 14,633
    of them are reused across agencies, covering 29,321 rows.

    The triple stopped being unique on 17 Aug 2026 and this check stopped the
    nightly publish, which is what it was for. But it was testing a proxy. Of
    176 repeated triples, 171 are the state carrying one contract under two
    vendor spellings -- same amount, same dates, same document -- so a link
    resolving to either row lands on the same PDF and nothing is wrong. Only 5
    are genuinely two documents, and those are the ones that matter: `45500` at
    UNMC is $2,558,983 expired and $21,204,743 active, and a reporter sent to
    the wrong one is quoting a superseded figure.

    So compare destinations, not triples. A repeat whose rows share a view
    token is not a collision; a repeat whose rows do not is, and the page needs
    a disambiguator for it.
    """
    groups = collections.defaultdict(list)
    for row in range(len(docs)):
        groups[(docs[row], entity_column[row], type_column[row])].append(row)
    return [rows for rows in groups.values()
            if len(rows) > 1 and len({view_tokens[r] for r in rows}) > 1]


def row_fingerprint(r):
    """What the build's duplicate check compares, for one CSV row as a dict.

    Rows that agree on all five are copies of one record in one status. A
    resumed scrape re-fetching a page makes byte-identical ones; a record the
    nightly flipped to Expired beside an older Expired copy of itself makes
    ones that differ, and the later copy is the current one. See copies().
    """
    return (r["Document Number"], r["Entity Name"], r["Status"],
            r["Document Type"], r["Detail URL"])


def fingerprint_key(r):
    """row_fingerprint(r) as 16 bytes, which is what copies() holds for every row.

    The tuple itself would keep each row's Detail URL alive a second time beside
    the copy the main loop keeps, about 300 MB at 766k rows. repr() keeps the
    five fields apart, so no two fingerprints can hash the same input.
    """
    return hashlib.blake2b(repr(row_fingerprint(r)).encode("utf-8"), digest_size=16).digest()


# Every CSV column but Status. An Expired row that matches an Active row on all
# of these is one record listed twice, not two versions of it.
TWIN_COLUMNS = ("Document Number", "Document Type", "Entity Code", "Entity Name", "Vendor",
                "Amount", "Begin Date", "End Date", "Detail URL", "View URL")


def twin_key(r):
    return tuple(r[c] for c in TWIN_COLUMNS)


def copy_values(r):
    """A hash of every column of a row, to tell identical copies from ones that differ.

    Built from the named columns, not r.values(): a row with more fields than the
    header has its extras as a list under None, which cannot be hashed.
    """
    return hash(twin_key(r) + (r["Status"],))


def copies(paths):
    """(for each fingerprint_key, the ordinal of the row the build keeps and a hash
    of its values; twin_key of every Active row the build keeps; the Detail URLs of
    those rows), read in a pass of its own.

    The build keeps the *last* row of each fingerprint, and a pass of its own is
    how it knows which that is: --daily appends, so file order is age order, and
    the main loop meets a record's older copy first. Until Nov 2026 it kept the
    first, on the reasoning that repeats were a resumed scrape's byte-identical
    page. By then none were. The CSVs still hold Expired copies of records that
    --daily appended again when they came back (n14), and once --daily flips the
    current copy to Expired too, the pair share a fingerprint. Keeping the first
    published the older amount and end date: on 5 Nov, 73 records and $2.8M low,
    Correctional Services 112349 at $10,868,900.25 ending 08/31/2026 instead of
    $12,818,898.27 ending 10/31/2026.

    The ordinal counts rows across `paths` in order, from 0, which is how main()
    walks them. Only Active rows are held for the twin rules. An Active row
    main() drops as an older copy is skipped here too, so an Expired row is only
    ever dropped in favour of a row that is published. A row with no Detail URL
    names no record, so it is never anyone's twin.
    """
    kept = {}
    active = {}
    renamed = set()
    ordinal = 0
    for path in paths:
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                fingerprint = fingerprint_key(r)
                kept[fingerprint] = (ordinal, copy_values(r))
                ordinal += 1
                if r["Status"] == "Active":
                    active[fingerprint] = (twin_key(r), r["Detail URL"])
                    if r["Detail URL"]:
                        renamed.add(rename_identity(r))
    keys = {key for key, _url in active.values()}
    urls = {url for _key, url in active.values() if url}
    return kept, keys, urls, renamed


def rename_identity(r):
    """What an Active row and an Expired copy of it under an older vendor name share.

    The state's Detail URL carries the vendor (record_identity.py), so a renamed record
    left --daily's CSVs with the old copy Expired beside the new Active row: 83 records on
    5 Dec 2026, each counted twice in every total and shown as ended under the old name
    (audit S1). --daily now amends the row instead; these are the pairs from before. The
    document number and Begin Date are part of it because the state reuses a few keys.
    """
    return (record_key(r["Detail URL"]), r["Document Number"], r["Begin Date"])


def active_twin_keys(paths):
    """(twin_key of every Active row the build keeps, the Detail URLs of those rows)."""
    _kept, keys, urls, _renamed = copies(paths)
    return keys, urls


def build_rows(columns, docs, dn_tokens, view_tokens):
    """The legacy 11-field row list, rebuilt from the columns.

    Two jobs. It backs --emit-json for the older payload, and it is the
    strongest correctness check available: if the columns cannot reproduce a
    row exactly, one of them is missing or wrong, and comparing rebuilt rows
    from the decoder against rebuilt rows from the reference says so in one
    equality.
    """
    vi = columns["vendorIdx"]; amt = columns["amount"]
    beg = columns["begin"]; end = columns["end"]
    st = columns["status"]; ent = columns["entity"]
    ty = columns["type"]; ui = columns["adnIdx"]
    return [
        [docs[i].decode("utf-8"), vi[i], amt[i], beg[i], end[i],
         st[i], ent[i], ty[i], dn_tokens[i], view_tokens[i], ui[i]]
        for i in range(len(docs))
    ]


def main():
    parser = argparse.ArgumentParser(description="Build the published payload from the scraped CSVs.")
    parser.add_argument("--emit-json", metavar="PATH", default=None,
                        help="write the legacy single-file JSON payload here instead of data.json")
    parser.add_argument("--descriptions-only", action="store_true",
                        help="attach description blocks to the build manifest.json points at, "
                             "without rebuilding it (needs data/scope.jsonl, not the CSVs)")
    parser.add_argument("--ai-summaries-only", action="store_true",
                        help="attach AI-summary blocks to the build manifest.json points at, "
                             "without rebuilding it (needs data/ai_summaries.jsonl)")
    args = parser.parse_args()

    if args.descriptions_only:
        add_descriptions_to_build()
        return

    if args.ai_summaries_only:
        attach_ai_summaries_to_build()
        return

    for path in DATA.values():
        if not os.path.exists(path):
            sys.exit(f"missing {path} — run the scraper first")

    vendors = {}       # name -> index
    vendor_tokens = {} # index -> V param
    const_DT = {}      # type index -> DT

    adn = []           # the (A, D, N) combinations that actually occur
    adn_index = {}

    def adn_idx(triple):
        if triple not in adn_index:
            check_u8_dictionary("adnIdx", len(adn) + 1)
            adn_index[triple] = len(adn)
            adn.append(list(triple))
        return adn_index[triple]

    types = []         # discovered from the data, in first-seen order
    type_index = {}

    def type_idx(code):
        if code not in type_index:
            check_u8_dictionary("type", len(types) + 1)
            type_index[code] = len(types)
            types.append(code)
        return type_index[code]

    # Columns rather than a list of row lists: at 738,195 rows the row-list
    # shape costs ~1.4 GB of Python objects, and the payload is written
    # column-wise anyway.
    columns = {name: array.array("i") for name in ne_format.I32_COLUMNS}
    columns.update({name: array.array("d") for name in ne_format.F64_COLUMNS})
    columns.update({name: array.array("B") for name in ne_format.U8_COLUMNS})
    docs = []          # document numbers, as bytes
    dn_tokens = []     # DN, still base64 text at this point
    view_tokens = []   # view-URL suffix, still percent-encoded text
    detail_urls = []   # what documents.jsonl is keyed on, row by row

    sources = []       # parallel to the columns: original URLs, for round-trip verification

    # Rows sharing a fingerprint are copies of one record, and only the last is
    # published (see copies()). A resumed scrape makes byte-identical ones, but
    # an older Expired copy beside a record the nightly has since flipped to
    # Expired differs from it, and was published in its place until Nov 2026.
    # `changed` counts dropped copies that differ from the one published, so
    # the log says when that is what is being dropped.
    duplicates = 0
    changed = 0

    # An Expired row with the same Detail URL as an Active row is the same
    # record listed twice. Until Oct 2026 --daily made these: a record missed
    # from one night's Active search was flipped to Expired, then appended as
    # new when it reappeared, so the page listed it twice -- once falsely
    # Expired -- and added its amount into every total twice. The pairs stay in
    # the CSV, which is a record of what was scraped, and the Expired row is
    # dropped here. Until 26 Oct 2026 only a pair identical in every other
    # column was; one that differed was kept as a possible amendment, like
    # 45500 at the Medical Center, $2,558,983 expired and $21,204,743 active.
    # That kept 209 stale rows and $488M counted twice (88941 at $312M beside
    # its own $313M), and the Active row is the current one: --daily now
    # rewrites an amended row and logs what moved to changes.jsonl, which is
    # where the history belongs, not in a second row the totals add up.
    kept, twin_keys, active_urls, active_renamed = copies(DATA.values())
    withdrawn = withdrawn_documents()
    withdrawn_rows = 0
    if withdrawn:
        from scrape import document_key  # noqa: E402  (withdrawn_documents put scripts/ on the path)
    ordinal = -1
    twins = 0
    twin_amount = 0.0
    stale = 0
    stale_amount = 0.0
    renames = 0
    renames_amount = 0.0

    for path in DATA.values():
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                ordinal += 1
                keep, values = kept[fingerprint_key(r)]
                if keep != ordinal:
                    duplicates += 1
                    if copy_values(r) != values:
                        changed += 1
                    continue

                if r["Status"] == "Expired" and twin_key(r) in twin_keys:
                    twins += 1
                    twin_amount += to_amount(r["Amount"])
                    continue
                if r["Status"] == "Expired" and r["Detail URL"] in active_urls:
                    stale += 1
                    stale_amount += to_amount(r["Amount"])
                    continue
                if (r["Status"] == "Expired" and r["Detail URL"]
                        and rename_identity(r) in active_renamed):
                    renames += 1
                    renames_amount += to_amount(r["Amount"])
                    continue

                ent = r["Entity Name"]
                if ent not in ENTITIES:
                    sys.exit(f"unexpected entity {ent!r} in {path}")
                ei = ENTITIES.index(ent)
                si = STATUSES.index(r["Status"])
                # Per row, not per file: one State CSV mixes many type codes.
                ti = type_idx(r["Document Type"])

                name = r["Vendor"]
                if name not in vendors:
                    vendors[name] = len(vendors)
                vi = vendors[name]

                # Every row is addressed by its Detail URL: scrape.py keys records on it,
                # and the page builds each row's document-list link from the payload's
                # A/D/N/DT/V and the row's DN token, with no notion of a row that has none.
                # So a row without one cannot be published, and neither can one whose URL
                # has no DN -- an empty token would be indistinguishable from "not an
                # exception" in verify_payload and the page. Both used to die much later,
                # in verification, with 'DN token round trip failed' and no hint why.
                detail = r["Detail URL"]
                if not detail:
                    sys.exit(f"{path}: document {r['Document Number']!r} at {ent!r} has no Detail URL. "
                             "Every row is addressed by it, so a row without one cannot be "
                             "published; find the record in the CSV and decide what it should be.")
                q = parse_qs(urlparse(detail).query)
                dn = q.get("DN", [""])[0]
                if not dn:
                    sys.exit(f"{path}: document {r['Document Number']!r} at {ent!r} has a Detail URL "
                             f"with no DN token, so its link cannot be rebuilt: {detail[:120]}")
                ui = adn_idx((q.get("A", [""])[0], q.get("D", [""])[0], q.get("N", [""])[0]))
                const_DT.setdefault(ti, q.get("DT", [""])[0])
                v = q.get("V", [""])[0]
                if vi in vendor_tokens and vendor_tokens[vi] != v:
                    sys.exit(f"vendor {name!r} maps to two V tokens — assumption broken")
                vendor_tokens[vi] = v

                view = r["View URL"]
                if view and not view.startswith(VIEW_BASE):
                    sys.exit(f"unexpected view URL shape: {view[:80]}")
                if view and withdrawn and document_key(detail) in withdrawn:
                    view = ""
                    withdrawn_rows += 1

                doc = r["Document Number"].encode("utf-8")
                if len(doc) > 255:
                    sys.exit(f"document number {r['Document Number']!r} exceeds 255 bytes — "
                             "docLen is a u8; widen the column")
                if any(c.islower() for c in r["Document Number"]):
                    sys.exit(f"document number {r['Document Number']!r} contains lowercase — "
                             "the page case-folds against meta.docAlphabet; add a folded blob")

                view_suffix = view[len(VIEW_BASE):] if view else ""
                columns["vendorIdx"].append(vi)
                columns["amount"].append(to_amount(r["Amount"]))
                columns["begin"].append(to_ymd(r["Begin Date"]))
                columns["end"].append(to_ymd(r["End Date"]))
                columns["status"].append(si)
                columns["entity"].append(ei)
                columns["type"].append(ti)
                columns["adnIdx"].append(ui)
                columns["viewPresent"].append(1 if view_suffix else 0)
                columns["docLen"].append(len(doc))
                docs.append(doc)
                dn_tokens.append(dn)
                view_tokens.append(view_suffix)
                detail_urls.append(detail)

                sources.append((detail, view))

    del kept  # 766k entries the rest of the build has no use for
    n = len(docs)

    # The u8 columns index dictionaries that are small today but not bounded by
    # anything except the state's own data. adn_idx and type_idx check as each
    # entry is added, so the message below is reachable before array('B') raises
    # OverflowError on the first row past the limit; this pass is for the entity
    # dictionary, which is fixed by scrape.py rather than discovered from the data.
    for name, size in (("entity", len(ENTITIES)), ("type", len(types)), ("adnIdx", len(adn))):
        check_u8_dictionary(name, size)

    # Which documents each row publishes, joined on from the backfill's log.
    # Unasked rows stay DOC_COUNT_UNKNOWN, so a half-finished backfill claims
    # nothing about the rows it has not reached.
    doc_counts, xdoc_packed, doc_drift = load_document_counts(detail_urls, view_tokens)
    columns["docCount"] = doc_counts
    if doc_drift["checked"]:
        print(f"documents     : {doc_drift['checked']:,} of {n:,} rows checked, "
              f"{sum(1 for c in doc_counts if 1 < c < 255):,} publish more than one")
        if doc_drift["moved"]:
            print(f"                {doc_drift['moved']:,} row(s) have gained a document "
                  "that now sorts ahead of the one the CSV points at (harmless: the "
                  "description still has its document)")
        if doc_drift["gone"]:
            print(f"                {doc_drift['gone']:,} row(s) no longer publish the "
                  "document their description was read from — the state withdrew it")
        if doc_drift["clamped"]:
            print(f"                {doc_drift['clamped']:,} row(s) publish more than 254 "
                  "documents; the column is a u8 and stops there")
    else:
        print(f"documents     : none of {n:,} rows checked yet — "
              "run scripts/backfill_documents.py; the page will claim nothing")

    # Rows the triple cannot tell apart. The page appends &d=<view token> to
    # their permalinks, so they stay individually addressable; every other row
    # keeps the short, readable URL. Sorted so the payload is reproducible.
    collisions = find_permalink_collision(docs, columns["entity"], columns["type"], view_tokens)
    ambiguous = sorted(row for group in collisions for row in group)
    if ambiguous:
        print(f"note: {len(ambiguous)} rows share a permalink with a different document "
              f"and will carry &d= to stay distinct")
        for row in ambiguous[:10]:
            print(f"        row {row}: {docs[row].decode()} / {ENTITIES[columns['entity'][row]]}"
                  f" / {types[columns['type'][row]]}")

        # The disambiguator is the document's own address on the state's site,
        # so a row the state publishes no document for has nothing to be named
        # by. It does not need naming: within its group, *not* carrying &d= is
        # what identifies it, and the page resolves the bare permalink to the
        # member with no document. That holds for exactly one such row. Two in
        # the same group would be genuinely indistinguishable, and shipping
        # them would mean a permalink that silently opens its twin.
        #
        # Peru State College's 80-3-3305 is the first of these: Tutor.com at
        # $5,600 twice, 2025-26 expired with no document and 2026-27 active
        # with one. It is a renewal, not a duplicate, so both rows need to stay
        # addressable. Measured across all 741,653 rows: 302 ambiguous groups,
        # one of which has a member with no document, and none has two.
        for group in collisions:
            missing = [row for row in group if not view_tokens[row]]
            if len(missing) > 1:
                sys.exit(
                    f"rows {missing[:5]} share a permalink and none of them has a view token "
                    "to be told apart by — the bare permalink can only stand for one of them, "
                    "so they need a different disambiguator")
        bare = [row for group in collisions for row in group if not view_tokens[row]]
        if bare:
            print(f"        {len(bare)} of those have no document and are addressed by the "
                  f"permalink without &d=")

    scraped = scraped_at()
    if not scraped:
        print(f"warning: no complete scrape times in {SCRAPE_META} — page will fall back to the build date")

    payload = {
        "meta": {
            "entities": ENTITIES,
            "statuses": STATUSES,
            "types": types,
            "typeGroups": type_groups(types),
            "count": n,
            "built": datetime.date.today().isoformat(),
            "scraped": scraped,
            "incomplete": incomplete_coverage(),
        },
        "url": {
            "detailBase": DETAIL_BASE,
            "viewBase": VIEW_BASE,
            # Each entry is one [A, D, N] combination; rows carry its index.
            "adn": adn,
            # A type with no detail URL anywhere contributes nothing; the empty
            # string keeps this aligned with the type indices rows refer to.
            "DT": [const_DT.get(i, "") for i in range(len(types))],
        },
        "vendors": [name for name, _ in sorted(vendors.items(), key=lambda kv: kv[1])],
        "vtok": [vendor_tokens.get(i, "") for i in range(len(vendors))],
    }
    # The legacy row list is ~250 MB and 15 s at 766k rows, and only --emit-json uses it
    # (audit B4); the binary payload is written from the columns.
    if args.emit_json:
        payload["rows"] = build_rows(columns, docs, dn_tokens, view_tokens)

    orig = sum(os.path.getsize(p) for p in DATA.values())
    if duplicates:
        print(f"duplicate rows: {duplicates:,} dropped, the newest copy of each record kept"
              + (f" ({changed:,} differ from it: older amounts or dates of a record listed twice)"
                 if changed else " (all identical to it: a resumed scrape redid a page)"))
    if twins:
        print(f"expired twins : {twins:,} dropped, ${twin_amount:,.2f} no longer counted twice "
              "(identical to an Active row with the same Detail URL)")
    if stale:
        print(f"stale twins   : {stale:,} dropped, ${stale_amount:,.2f} no longer counted twice "
              "(an older Expired copy of an Active row with the same Detail URL)")
    if withdrawn_rows:
        print(f"withdrawn docs: {withdrawn_rows:,} row(s) published with no document: the state's "
              "page for the record lists none any more, so their old link would fail")
    if renames:
        print(f"renamed copies: {renames:,} dropped, ${renames_amount:,.2f} no longer counted twice "
              "(an Expired copy of an Active record the state now shows under another vendor name)")

    if args.emit_json:
        verify_urls(payload["url"], payload["vtok"], payload["rows"], sources)
        blob = json.dumps(payload, separators=(",", ":")).encode()
        os.makedirs(os.path.dirname(args.emit_json) or ".", exist_ok=True)
        with open(args.emit_json, "wb") as f:
            f.write(blob)
        gz = len(gzip.compress(blob, 9))
        print(f"rows          : {n:,}")
        print(f"vendors       : {len(vendors):,}")
        print(f"{args.emit_json:<14}: {len(blob) / 1e6:6.2f} MB")
        print(f"gzipped       : {gz / 1e6:6.2f} MB")
        return

    # --- binary payload ---
    build_id = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    outdir = os.path.join(OUT_DIR, "d", build_id)

    dn_bytes = [base64.b64decode(t) if t else b"" for t in dn_tokens]
    view_bytes = [base64.b64decode(unquote(t)) if t else b"" for t in view_tokens]
    vtok_bytes = [base64.b64decode(vendor_tokens.get(i, "")) for i in range(len(vendors))]

    # All but a handful of DN tokens decode to exactly TOKEN_BYTES. The rest
    # would otherwise force every record wider, so they travel in meta instead.
    dn_exceptions = {str(i): dn_tokens[i] for i, b in enumerate(dn_bytes)
                     if len(b) != ne_format.TOKEN_BYTES}
    if len(dn_exceptions) > n * 0.001:
        sys.exit(f"{len(dn_exceptions):,} DN tokens are not {ne_format.TOKEN_BYTES} bytes — "
                 "too many for meta.dnExceptions; the block format needs a length array")
    for b in view_bytes:
        if b and len(b) != ne_format.TOKEN_BYTES:
            sys.exit(f"a view token decodes to {len(b)} bytes, expected {ne_format.TOKEN_BYTES}")

    meta = dict(payload["meta"])
    meta.update({
        "formatVersion": ne_format.FORMAT_VERSION,
        "buildId": build_id,
        "endian": "little",
        "vendorCount": len(vendors),
        "blockSize": ne_format.BLOCK_ROWS,
        "blockCount": ne_format.block_count(n),
        "tokenBytes": ne_format.TOKEN_BYTES,
        "docAlphabet": "".join(sorted({c for d in docs for c in d.decode()})),
        "dnExceptions": dn_exceptions,
        "detailBase": DETAIL_BASE,
        "viewBase": VIEW_BASE,
        # Rows whose ?doc=&agency=&type= triple also names a different
        # document, mapped to the view token that tells them apart. Ten rows
        # today, so carrying the tokens outright costs nothing and keeps the
        # short URL for the other 738,185. The page cannot look these up
        # itself: view tokens live in deferred blocks it has not fetched yet.
        "ambiguous": {str(row): view_tokens[row] for row in ambiguous},
        "adn": adn,
        "DT": payload["url"]["DT"],
        "digests": {name: zlib.crc32(col.tobytes()) for name, col in columns.items()},
    })

    vendor_names = [v.encode("utf-8") for v in payload["vendors"]]
    for v in vendor_names:
        if len(v) > 255:
            sys.exit("vendor name exceeds 255 bytes — the length column is a u8; widen it")

    # Document numbers and vendor names are not columns, so the per-column
    # digests above leave the two largest resident files unchecked in the
    # browser. Digest them whole, by file, so ?selftest=1 covers everything it
    # loads. Keyed by filename to stay distinguishable from column names.
    meta["digests"][ne_format.DOCS] = zlib.crc32(b"".join(docs))
    meta["digests"][ne_format.VENDORS] = zlib.crc32(
        bytes(len(v) for v in vendor_names) + b"".join(vendor_names))

    descriptions, desc_sources, desc_documents = load_descriptions(view_tokens)
    meta["descCount"] = len(descriptions)
    meta["descBytes"] = sum(len(d) for d in descriptions.values())
    add_desc_as_of(meta)
    add_source_meta(meta, desc_sources)

    ai_summaries, ai_sources, ai_documents = load_ai_summaries(
        view_tokens, row_document_tokens(xdoc_packed))
    meta["aiCount"] = len(ai_summaries)
    meta["aiBytes"] = sum(len(s) for s in ai_summaries.values())
    add_ai_meta(meta, ai_sources)

    # How much of the corpus has actually been asked what it publishes. The
    # page needs this to describe its own coverage honestly while the backfill
    # is only part-way through, and the README quotes it.
    meta["docCheckedRows"] = doc_drift["checked"]
    meta["docMultiRows"] = sum(1 for c in doc_counts if 1 < c < ne_format.DOC_COUNT_UNKNOWN)
    meta["docCountUnknown"] = ne_format.DOC_COUNT_UNKNOWN

    # Keep what write_payload returns: it adds each resident file's size, and
    # the two writers below add keys of their own. meta.json is rewritten after
    # them, because write_payload works on a copy and cannot see them.
    meta = ne_format.write_payload(outdir, columns, docs, vendor_names, vtok_bytes, meta)
    ne_format.write_token_blocks(outdir, dn_bytes, view_bytes, n)
    ne_format.write_desc_blocks(outdir, descriptions, n)
    ne_format.write_desc_sources(outdir, desc_sources, n)
    ne_format.write_desc_documents(outdir, desc_documents, n)
    ne_format.write_xdoc_blocks(outdir, xdoc_packed, n)
    meta["bytes"][ne_format.DESC_SRC] = os.path.getsize(
        os.path.join(outdir, ne_format.DESC_SRC))
    # ?selftest=1 is meant to cover everything the page loads, and this is now
    # one of those files.
    meta["digests"][ne_format.DESC_SRC] = zlib.crc32(
        open(os.path.join(outdir, ne_format.DESC_SRC), "rb").read())
    meta["bytes"][ne_format.DESC_DOC] = os.path.getsize(
        os.path.join(outdir, ne_format.DESC_DOC))
    meta["digests"][ne_format.DESC_DOC] = zlib.crc32(
        open(os.path.join(outdir, ne_format.DESC_DOC), "rb").read())
    write_ai_files(outdir, ai_summaries, ai_sources, ai_documents, n, meta)
    write_change_files(outdir, columns, docs, vendor_names, detail_urls, types,
                       {row: view_tokens[row] for row in ambiguous}, meta)
    write_search_index(outdir, descriptions, meta)
    write_vendor_groups(outdir, vendor_names, columns, meta)
    write_selftest(outdir, sources, columns["viewPresent"], n)
    ne_format.write_meta(outdir, meta)

    # A key added after write_payload and lost before the file was written is
    # invisible: the page just behaves as though the feature is not there.
    on_disk = json.load(open(os.path.join(outdir, ne_format.META), encoding="utf-8"))
    for key in ("wordCount", "vendorGroups", "descCount", "descSources",
                "aiCount", "aiModels", "aiFormatVersion", "aiWordCount", "bytes", "digests"):
        if key not in on_disk:
            sys.exit(f"meta.json is missing {key!r} — it was added after the file was written")

    verify_payload(outdir, columns, docs, vendor_names, vtok_bytes,
                   dn_tokens, view_tokens, sources, descriptions)
    verify_ai_summaries(outdir, ai_summaries, n, ai_documents, doc_counts)

    # manifest.json is what publishes a build: the page, extract_text.py and
    # the --descriptions-only / --ai-summaries-only paths all follow it. So it moves
    # only once the build has been read back and verified. A verify failure
    # then leaves it naming the last build that passed, not this one.
    write_manifest(build_id)

    resident = sum(os.path.getsize(os.path.join(outdir, p)) for p in
                   (ne_format.META, ne_format.COLS_I32, ne_format.COLS_F64,
                    ne_format.COLS_U8, ne_format.DOCS, ne_format.VENDORS))
    tok = sum(os.path.getsize(ne_format.block_path(outdir, b))
              for b in range(ne_format.block_count(n))) + os.path.getsize(
                  os.path.join(outdir, ne_format.VTOK))
    desc = sum(os.path.getsize(ne_format.desc_path(outdir, b))
               for b in range(ne_format.block_count(n)))
    print(f"rows          : {n:,}")
    print(f"vendors       : {len(vendors):,}")
    print(f"source CSVs   : {orig / 1e6:6.2f} MB")
    print(f"resident      : {resident / 1e6:6.2f} MB raw  (loaded up front)")
    print(f"deferred      : {tok / 1e6:6.2f} MB raw in {ne_format.block_count(n):,} blocks "
          f"(fetched on click)")
    print(f"descriptions  : {desc / 1e6:6.2f} MB raw in {ne_format.block_count(n):,} blocks "
          f"({meta['descCount']:,} rows have one)")
    ai = sum(os.path.getsize(ne_format.ai_path(outdir, b))
             for b in range(ne_format.block_count(n)))
    print(f"AI summaries  : {ai / 1e6:6.2f} MB raw in {ne_format.block_count(n):,} blocks "
          f"({meta['aiCount']:,} rows have one)")
    xdoc = sum(os.path.getsize(ne_format.xdoc_path(outdir, b))
               for b in range(ne_format.block_count(n)))
    print(f"document lists: {xdoc / 1e6:6.2f} MB raw in {ne_format.block_count(n):,} blocks "
          f"({meta['docMultiRows']:,} rows publish more than one)")
    print(f"written to    : {outdir}")


def write_change_files(outdir, columns, docs, vendor_names, detail_urls, types, ambiguous, meta):
    """firstseen.bin, changes.json and feed.xml: what is new and what changed (change_log.py).

    Their own files rather than columns, like descsrc.bin: the page treats a build without
    them as one that knows nothing about first-seen dates, and a failure here never stops
    a build, because the rest of the page is right without them. meta.changes says what
    the page can claim: the first night a date can mean "new", and the newest night.
    """
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import change_log  # noqa: E402

    data_dir = os.path.join(ROOT, "data")
    documents = DOCUMENTS_JSONL or os.path.join(data_dir, "documents.jsonl")
    entries = change_log.load_change_entries(os.path.join(data_dir, "changes.jsonl"))
    expired = [s == STATUSES.index("Expired") for s in columns["status"]]
    firstseen, counts = change_log.first_seen(detail_urls, expired, documents, data_dir, entries)
    changes, missed = change_log.join_changes(
        entries, {url: row for row, url in enumerate(detail_urls)})
    change_log.write_files(outdir, firstseen, changes)
    nights = change_log.nights(firstseen, changes)

    def row(i):
        return (docs[i].decode(), vendor_names[columns["vendorIdx"][i]].decode("utf-8"),
                ENTITIES[columns["entity"][i]], types[columns["type"][i]],
                columns["amount"][i], ambiguous.get(i))
    items = change_log.write_feed(os.path.join(outdir, change_log.FEED_XML),
                                  firstseen, changes, row)
    meta["changes"] = {
        "firstNight": change_log.FIRST_NIGHT,
        "latest": nights[0] if nights else "",
        "dated": counts["dated"],
        "alreadyEnded": counts["already ended"],
        "logged": len(changes["row"]),
    }
    meta.setdefault("bytes", {})[change_log.CHANGES_JSON] = os.path.getsize(
        os.path.join(outdir, change_log.CHANGES_JSON))
    print(f"first seen    : {counts['dated']:,} rows dated after {change_log.FIRST_NIGHT}, "
          f"{counts['already ended']:,} first found already ended, "
          f"{counts['before the nightly']:,} already listed when the nightly began, "
          f"{counts['never read']:,} never read")
    print(f"changes       : {len(changes['row']):,} logged changes joined to rows"
          + (f", {missed:,} about records this build does not publish" if missed else "")
          + f"; feed.xml has {items} night(s)")


def write_manifest(build_id):
    """Point manifest.json at a build, atomically.

    Written beside the payload and moved into place with os.replace, so a
    reader -- the page, or the next step of the workflow -- sees the old
    manifest or the new one, never a truncated file. Writing it in place left
    a window in which a kill or a full disk published an empty manifest.json,
    which the page cannot load at all. The temporary sits in d/, which is
    gitignored and on the same filesystem, and is a dotfile so pages.yml's
    "keep only the build just made" loop never mistakes it for a build.
    """
    path = os.path.join(OUT_DIR, "manifest.json")
    tmp = os.path.join(OUT_DIR, "d", f".manifest.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"buildId": build_id, "dir": f"d/{build_id}"}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def add_descriptions_to_build():
    """Write description blocks into the build manifest.json already points at.

    Descriptions are purely additive -- new files, two new meta keys, and not
    one byte of any resident file -- so they can be attached to a payload that
    is already built, verified and live, instead of rebuilding it. That is not
    just a shortcut: it keeps the resident data byte-identical to what the
    browser selftest already passed on the CDN, and it means adding them costs
    no re-parse of 362 MB of CSV and no re-scrape.

    Everything needed is in the payload itself. Rows are keyed to
    scope.jsonl by view token, which is reconstructed from the token blocks
    exactly as extract_text.py addressed it when fetching the document.
    """
    with open(os.path.join(OUT_DIR, "manifest.json"), encoding="utf-8") as f:
        outdir = os.path.join(OUT_DIR, json.load(f)["dir"])
    print(f"attaching descriptions to {outdir}")

    columns, docs, vendors, _vtok, meta = ne_format.read_payload(outdir)
    n = meta["count"]
    _dn, view = ne_format.read_token_blocks(outdir, n)

    view_tokens = ["" for _ in range(n)]
    for i in range(n):
        if columns["viewPresent"][i]:
            view_tokens[i] = quote(base64.b64encode(view[i]).decode(), safe="")

    descriptions, desc_sources, desc_documents = load_descriptions(view_tokens, carry=False)
    if not descriptions:
        sys.exit(f"nothing to attach — {SCOPE_JSONL} is missing or matched no rows")

    ne_format.write_desc_blocks(outdir, descriptions, n)
    # Written here as well as in the full build, and that is the reason it is
    # its own file rather than a seventh u8 column: this path must never touch
    # cols.u8.bin, and a source column stranded there would say every row has
    # no description while the blocks beside it hold 540,000.
    ne_format.write_desc_sources(outdir, desc_sources, n)
    ne_format.write_desc_documents(outdir, desc_documents, n)
    # Both files, as the full build records them. descdoc.bin's digest used to
    # be left as the full build wrote it, so the page's selftest -- which now
    # checks every file it fetches -- would fail on the next attach.
    for name in (ne_format.DESC_SRC, ne_format.DESC_DOC):
        path = os.path.join(outdir, name)
        meta.setdefault("bytes", {})[name] = os.path.getsize(path)
        meta.setdefault("digests", {})[name] = zlib.crc32(open(path, "rb").read())
    verify_descriptions(outdir, descriptions, n)

    meta["descCount"] = len(descriptions)
    meta["descBytes"] = sum(len(d) for d in descriptions.values())
    add_desc_as_of(meta)
    add_source_meta(meta, desc_sources)
    write_search_index(outdir, descriptions, meta)
    write_vendor_groups(outdir, vendors, columns, meta)
    with open(os.path.join(outdir, ne_format.META), "w", encoding="utf-8") as f:
        json.dump(meta, f, separators=(",", ":"), sort_keys=True)

    size = sum(os.path.getsize(ne_format.desc_path(outdir, b))
               for b in range(ne_format.block_count(n)))
    print(f"descriptions  : {size / 1e6:6.2f} MB raw in {ne_format.block_count(n):,} blocks "
          f"({meta['descCount']:,} of {n:,} rows)")
    print("resident files untouched — a page that has not been taught about "
          "descriptions reads this build exactly as before")


def attach_ai_summaries_to_build():
    """Write AI-summary blocks into the build manifest.json already points at.

    Mirrors add_descriptions_to_build exactly, including the reason it
    exists: AI summaries are purely additive -- new files, two new meta keys,
    not one byte of any resident file -- so they attach to a payload that is
    already built, verified and live. The join key is the same reconstructed
    view token, for the same reason: it is the only identifier
    data/ai_summaries.jsonl and this payload both agree on.
    """
    with open(os.path.join(OUT_DIR, "manifest.json"), encoding="utf-8") as f:
        outdir = os.path.join(OUT_DIR, json.load(f)["dir"])
    print(f"attaching AI summaries to {outdir}")

    columns, docs, vendors, _vtok, meta = ne_format.read_payload(outdir)
    n = meta["count"]
    _dn, view = ne_format.read_token_blocks(outdir, n)

    view_tokens = ["" for _ in range(n)]
    for i in range(n):
        if columns["viewPresent"][i]:
            view_tokens[i] = quote(base64.b64encode(view[i]).decode(), safe="")

    lists = (ne_format.read_xdoc_blocks(outdir, n)
             if os.path.isdir(os.path.join(outdir, ne_format.XDOC_DIR)) else [])
    summaries, ai_sources, ai_documents = load_ai_summaries(view_tokens, row_document_tokens(lists))
    if not summaries:
        sys.exit(f"nothing to attach — {AI_SUMMARIES_JSONL} is missing or matched no rows")

    write_ai_files(outdir, summaries, ai_sources, ai_documents, n, meta)
    verify_ai_summaries(outdir, summaries, n, ai_documents, columns.get("docCount"))

    meta["aiCount"] = len(summaries)
    meta["aiBytes"] = sum(len(s) for s in summaries.values())
    add_ai_meta(meta, ai_sources)
    with open(os.path.join(outdir, ne_format.META), "w", encoding="utf-8") as f:
        json.dump(meta, f, separators=(",", ":"), sort_keys=True)

    size = sum(os.path.getsize(ne_format.ai_path(outdir, b))
               for b in range(ne_format.block_count(n)))
    print(f"AI summaries  : {size / 1e6:6.2f} MB raw in {ne_format.block_count(n):,} blocks "
          f"({meta['aiCount']:,} of {n:,} rows)")
    print("resident files untouched — a page that has not been taught about "
          "AI summaries reads this build exactly as before")


# What counts as a word. Runs of letters and digits, lowercased -- so
# "1/4 in. Square Head" indexes as 1, 4, in, square, head. Punctuation is a
# separator rather than content, which is what lets "CP3306-665" be found by
# searching either half. Purely numeric tokens are kept on purpose: 15% of the
# vocabulary, and a part number is exactly the kind of thing worth looking up.
WORD = re.compile(r"[a-z0-9]+")

# Below this a word is not worth an entry: single characters match so much that
# they are noise, and the page's other filters are better tools for them.
MIN_WORD = 2


def build_index(descriptions):
    """word -> sorted rows, over every description in this build."""
    postings = collections.defaultdict(list)
    for row in sorted(descriptions):
        # set(), so a description repeating a word does not repeat the row.
        for word in set(WORD.findall(descriptions[row].decode("utf-8").lower())):
            if len(word) >= MIN_WORD:
                postings[word].append(row)
    return postings


VENDOR_GROUPS_JSON = os.path.join(ROOT, "scripts", "vendor_groups.json")


def write_vendor_groups(outdir, vendor_names, columns, meta):
    """Attach the reviewed vendor groupings, and fail if any has gone stale.

    The mapping is written by hand (scripts/vendor_groups.json) from the
    spend-ranked candidates that scripts/suggest_vendor_groups.py proposes.
    Nothing is merged automatically: a wrong merge invents spending that never
    happened, which is worse than the fragmentation it would be fixing.

    A spelling listed there but absent from the data means the state has
    renamed or dropped that vendor since the review. Silently ignoring it would
    quietly shrink a published company total, so it stops the build instead --
    the same reasoning as the entity guard.
    """
    if not os.path.exists(VENDOR_GROUPS_JSON):
        meta["vendorGroups"] = []
        return

    with open(VENDOR_GROUPS_JSON, encoding="utf-8") as f:
        reviewed = {k: v for k, v in json.load(f).items() if not k.startswith("_")}

    index_of = {name.decode("utf-8"): i for i, name in enumerate(vendor_names)}
    canonical = sorted(reviewed)
    group_of_vendor = [-1] * len(vendor_names)

    missing = []
    for group, name in enumerate(canonical):
        for spelling in reviewed[name]:
            row = index_of.get(spelling)
            if row is None:
                missing.append((name, spelling))
                continue
            group_of_vendor[row] = group

    if missing:
        listed = "\n".join(f"    {name}: {spelling!r}" for name, spelling in missing[:10])
        sys.exit(f"{len(missing)} vendor spelling(s) in vendor_groups.json are not in the "
                 f"data:\n{listed}\n"
                 "The state has renamed or dropped them. Re-run "
                 "scripts/suggest_vendor_groups.py and update the file — leaving them "
                 "would quietly shrink a published company total.")

    ne_format.write_vendor_groups(outdir, group_of_vendor)

    decoded = ne_format.read_vendor_groups(outdir, len(vendor_names))
    if list(decoded) != group_of_vendor:
        sys.exit("vendor groups do not survive the round trip")

    meta["vendorGroups"] = canonical
    grouped = sum(1 for g in group_of_vendor if g >= 0)
    spend = collections.Counter()
    for row in range(meta["count"]):
        group = group_of_vendor[columns["vendorIdx"][row]]
        if group >= 0:
            spend[group] += columns["amount"][row]
    print(f"vendor groups : {len(canonical)} companies covering {grouped} spellings, "
          f"${sum(spend.values()) / 1e9:.2f} B")


def write_search_index(outdir, descriptions, meta, ai=False):
    """Build the index, write it, and prove it decodes back to what went in.

    Verified the same way as everything else here -- read from disk rather than
    trusted -- because a subtly wrong index is worse than no index: it does not
    fail, it just quietly stops finding some contracts, and nobody can tell the
    difference between "no results" and "the index dropped them".

    ai=True indexes the AI summaries instead, into their own files and
    meta.aiWordCount. They were kept out of search until Dec 2026, when Justin
    chose to include them; the page labels every row found only through one,
    which it can do because the two indexes never share a file.
    """
    names = ((ne_format.AI_WORDS, ne_format.AI_POSTINGS) if ai
             else (ne_format.WORDS, ne_format.POSTINGS))
    key = "aiWordCount" if ai else "wordCount"
    if not descriptions:
        meta[key] = 0
        return

    postings = build_index(descriptions)
    words = ne_format.write_index(outdir, postings, *names)

    decoded = ne_format.read_index(outdir, *names)
    if decoded != dict(postings):
        differing = [w for w in postings if decoded.get(w) != postings[w]]
        sys.exit(f"{'AI summary' if ai else 'search'} index does not survive the round trip "
                 f"({len(differing):,} words differ, e.g. {differing[:3]})")

    meta[key] = len(words)
    size = sum(os.path.getsize(os.path.join(outdir, name)) for name in names)
    total = sum(len(v) for v in postings.values())
    print(f"{'AI index' if ai else 'search index'}  : {len(words):,} words, {total:,} postings, "
          f"{size / 1e6:.1f} MB raw — verified from disk")


def carry_descriptions_forward(view_tokens):
    """Row -> (description bytes, source code, source document's token or None).

    Recovered from the build being replaced. Descriptions come from a 20-hour
    document collection whose inputs (data/doc_text.jsonl, 1.3 GB) will never
    live in CI; CI fetches their distilled output, scope.jsonl, which overlays
    whatever is carried here. That does not make this a fallback. pages.yml
    restores the previous payload before every nightly dispatch builds, so
    every nightly build comes through here, and a carried row is published
    as-is wherever scope.jsonl has nothing better to say about it.

    They survive because they are keyed by view token, not by row: the token is
    the state's own identifier for a document and is stable across rebuilds,
    while row numbers are not -- a night of --daily scraping inserts records
    and shifts every row after them. So read the previous build's tokens and
    descriptions together, and re-key onto whatever rows this build has.

    Where each description came from travels with it, because the text alone
    is not what the page publishes. Until Sep 2026 only the text was carried:
    every carried row was relabelled source "unknown", placed on the record's
    first document and ranked as though read from it, so scope.jsonl's own
    record of a later document -- which ranks below the first -- was never
    allowed to correct it. The first nightly after a fresh build turned 1,050
    descriptions read from a later document into "description read from this
    one" beside the first, and every nightly after kept them that way.

    The source document is carried as its token, not its position. Positions
    are the state's ordering, and a newly filed document shifts them between
    builds; load_descriptions looks the token up in today's list, which gives
    the position and rank a fresh build would have given it. None means the
    previous build does not say: it predates descdoc.bin, or it labels the row
    "unknown" -- which is what the text-only carry wrote, beside a position 0
    that was assumed rather than recorded.

    Records added since the last extraction simply have none, which is honest:
    nobody has read their document yet.
    """
    manifest = os.path.join(OUT_DIR, "manifest.json")
    if not os.path.exists(manifest):
        return {}
    with open(manifest, encoding="utf-8") as f:
        previous = os.path.join(OUT_DIR, json.load(f)["dir"])
    if not os.path.isdir(previous):
        return {}

    columns, _docs, _vendors, _vtok, meta = ne_format.read_payload(previous)
    if not meta.get("descCount"):
        return {}

    count = meta["count"]
    _dn, view = ne_format.read_token_blocks(previous, count)
    previous_desc = ne_format.read_desc_blocks(previous, count)
    # Each None on a payload built before its file existed: descsrc.bin in
    # Aug 2026, xdoc/ on 29 Aug, descdoc.bin on 1 Sep.
    previous_src = ne_format.read_desc_sources(previous, count)
    previous_doc = ne_format.read_desc_documents(previous, count)
    previous_lists = (ne_format.read_xdoc_blocks(previous, count)
                      if os.path.isdir(os.path.join(previous, ne_format.XDOC_DIR)) else None)
    unknown = DESC_SOURCE_CODE["unknown"]

    def source_document(i, own_token, source):
        """The token of the document row i's description was read from, or None."""
        if previous_doc is None or source == unknown:
            return None
        position = previous_doc[i]
        if position == ne_format.DESC_DOC_UNKNOWN:
            return None
        listed = previous_lists[i] if previous_lists is not None else b""
        if not listed:
            # A row with one document ships no list; its only document is the
            # one its own View URL names, which is position 0 and nothing else.
            return own_token if position == 0 else None
        documents = ne_format.unpack_documents(listed)
        if position >= len(documents):
            return None
        return quote(base64.b64encode(documents[position]["token"]).decode(), safe="")

    by_token = {}
    for i in range(count):
        if columns["viewPresent"][i] and previous_desc[i]:
            token = quote(base64.b64encode(view[i]).decode(), safe="")
            source = previous_src[i] if previous_src is not None else 0
            # 0 beside text would say the row has no description, and a code
            # past the end is a newer build's parser; neither is a label.
            if not 0 < source < len(DESC_SOURCES):
                source = unknown
            by_token[token] = (previous_desc[i], source, source_document(i, token, source))

    carried = {}
    for row, token in enumerate(view_tokens):
        found = by_token.get(token) if token else None
        if found:
            carried[row] = found

    print(f"descriptions  : {len(carried):,} carried forward from {os.path.basename(previous)}"
          + (f", {len(by_token) - len(carried):,} dropped (rows gone)"
             if len(by_token) > len(carried) else ""))
    return carried


# Which parser produced a description, as stored in descsrc.bin. This order is
# the on-disk encoding: append only, never renumber, or an old payload read by
# a newer page relabels every row.
#
# UNKNOWN exists for text whose parser was not kept: carried forward from a
# build made before descsrc.bin existed, or named by a parser this build has
# never heard of. That is not "no source" -- it is "we did not keep it", and the
# page says nothing rather than guessing. Carried rows keep their own source
# since Sep 2026; before that every one of them was relabelled this.
DESC_SOURCES = ("", "line_items", "cover_sheet", "services_clause",
                "cover_sheet_form", "purchasing_bureau", "direct_purchase",
                "unknown", "contract_description")
DESC_SOURCE_CODE = {name: i for i, name in enumerate(DESC_SOURCES) if name}

# What the page prints above a description. Kept here rather than in index.html
# so that adding a parser needs no page change: the page reads the label from
# meta. A description reads very differently once you know it is a list of what
# was bought rather than a statement of what the contract is for.
DESC_SOURCE_LABELS = {
    # Not "on the purchase order": the same line-item table sits on state agency
    # contracts, and the label was contradicting the Type column beside it.
    "line_items": "Itemised in the document's line-item table",
    "cover_sheet": "Summary written on the University's contract cover sheet",
    "services_clause": "The contract's own scope-of-services clause",
    "cover_sheet_form": "The University cover sheet's description-of-purchase field",
    "purchasing_bureau": "The State Purchasing Bureau's description of the award",
    "direct_purchase": "The state's note that this purchase produced no contract",
    "contract_description": "The Department of Transportation's contract description and project location",
    "unknown": "",
}


def add_desc_as_of(meta, path=None):
    """meta["descAsOf"]: the day scope.jsonl was published, when the build knows it.

    pages.yml fetches scope.jsonl with fetch_release_asset.py, which leaves the asset's
    updated_at beside it as scope.jsonl.updated. The page uses it to tell a document
    nobody has tried to read yet from one that could not be read: until Dec 2026 it
    called about 6,000 new records' documents unreadable while the descriptions were
    simply 26 days old (audit F2). Absent on a local build: the page then says what it
    always said.
    """
    path = path or SCOPE_JSONL + ".updated"
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read().strip()
        day = datetime.date.fromisoformat(raw[:10])
    except (OSError, ValueError):
        meta.pop("descAsOf", None)
        return
    meta["descAsOf"] = day.isoformat()


def add_source_meta(meta, desc_sources):
    """The source dictionary and per-source counts the page renders from.

    The labels travel in the payload rather than living in index.html, so a
    build carrying a parser the page has never heard of still labels its rows,
    and an older payload read by a newer page labels its own the old way.
    """
    meta["descSources"] = [DESC_SOURCE_LABELS.get(name, "") for name in DESC_SOURCES]
    counts = collections.Counter(desc_sources.values())
    # Code 0 is every row the map says nothing about, which is most of the
    # point: 199,527 rows have no description, and a zero here would report the
    # opposite of the number a reader most wants.
    counts[0] = meta["count"] - sum(n for code, n in counts.items() if code)
    meta["descSourceCounts"] = [counts.get(code, 0) for code in range(len(DESC_SOURCES))]


# Which local model produced a row's AI summary, as stored in aisrc.bin. Same
# append-only, position-is-meaning rule as DESC_SOURCES -- this is the on-disk
# encoding, not a label to be renumbered for tidiness.
#
# Unlike DESC_SOURCES this is not "which parser found the state's own words":
# every row here is the model's guess, never verified against the source
# document, which is the whole reason it ships under a disclosure rather than
# folded into descriptions. See scripts/generate_ai_summaries.py.
# Append only: the position is the code aisrc.bin stores. gemma3:12b from 23 Dec 2026
# (see generate_ai_summaries.py); Llama's summaries stay published until redone.
AI_MODELS = ("", "llama3.1:8b-instruct-q4_K_M", "gemma3:12b")
AI_MODEL_CODE = {name: i for i, name in enumerate(AI_MODELS) if name}


def add_ai_meta(meta, ai_sources):
    """The model dictionary and per-model counts the page renders from.

    Mirrors add_source_meta exactly, for the same reason: the page indexes
    into meta rather than switching on a name, so a new model needs no page
    change, and an older payload read by a newer page still labels correctly.
    """
    meta["aiModels"] = list(AI_MODELS)
    counts = collections.Counter(ai_sources.values())
    counts[0] = meta["count"] - sum(n for code, n in counts.items() if code)
    meta["aiModelCounts"] = [counts.get(code, 0) for code in range(len(AI_MODELS))]


def write_ai_files(outdir, summaries, sources, documents, n, meta):
    """The AI-summary blocks and both per-row files, recorded in meta.

    One function for both callers -- the full build and --ai-summaries-only --
    so the two cannot drift: a build whose aidoc.bin was skipped on one path
    would label every summary as being of the row's own document.
    """
    ne_format.write_ai_blocks(outdir, summaries, n)
    ne_format.write_ai_sources(outdir, sources, n)
    ne_format.write_ai_documents(outdir, documents, n)
    meta["aiFormatVersion"] = ne_format.AI_FORMAT_VERSION
    # Here rather than beside the description index, so --ai-summaries-only
    # rebuilds it too: an index left from the last full build would find rows
    # by summaries that have since been redone, and miss the new ones.
    write_search_index(outdir, summaries, meta, ai=True)
    for name in (ne_format.AI_SRC, ne_format.AI_DOC):
        path = os.path.join(outdir, name)
        meta.setdefault("bytes", {})[name] = os.path.getsize(path)
        # ?selftest=1 checks every file the page fetches against these.
        meta.setdefault("digests", {})[name] = zlib.crc32(open(path, "rb").read())


def document_positions(view_tokens):
    """token -> (row, position in the state's list, is this the row's primary).

    Rows are identified by whichever of their documents the CSV's View URL
    points at, not by assuming that is the state's first: documents are not
    listed in date order, and a newly filed one can sort ahead of the one a
    row already carries. 197 rows had already moved by Aug 2026.

    Position is the state's own ordering, because that is what the page ships
    in its xdoc blocks and therefore what "the description came from this one"
    has to index into.
    """
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    from scrape import load_documents  # noqa: E402

    row_of = {token: i for i, token in enumerate(view_tokens) if token}

    # Every row starts mapped by its own View URL, which is how descriptions
    # were keyed before records could have more than one document. This is not
    # a fallback for missing data -- documents.jsonl deliberately stores a
    # document list only for records publishing several, so the ~95% that
    # publish one appear nowhere below. Building the map from that file alone
    # dropped 532,720 rows' descriptions, and a local build hid it completely:
    # carry_descriptions_forward had them from the previous payload, so the
    # count looked right while the join underneath answered almost nothing. CI,
    # which had no previous build to carry from at the time, published 18,305
    # descriptions where the site had 543,000.
    where = {token: (row, 0, True) for token, row in row_of.items()}

    for entry in load_documents(os.path.join(ROOT, "data", "documents.jsonl")).values():
        documents = entry.get("documents")
        if not documents:
            continue
        primary = next((d["token"] for d in documents if d["token"] in row_of), None)
        if primary is None:
            continue          # a record whose row this build does not carry
        row = row_of[primary]
        for position, d in enumerate(documents):
            where[d["token"]] = (row, position, d["token"] == primary)
    return where


def load_descriptions(view_tokens, carry=True):
    """(row -> description bytes, row -> source code, row -> document), keyed off tokens.

    scripts/extract_scope.py records the token it was fetched under, which is
    the same string the scrape found in the View URL -- an exact key, unlike
    document numbers, which repeat across document types. Rows the state
    publishes no file for simply have no entry.

    Optional: the descriptions come from a 20-hour document collection that
    nobody should have to run to build a payload. Without the file the build
    is exactly what it was before.
    """
    # The previous build is the floor, so a rebuild never loses descriptions it
    # was already publishing. A local scope.jsonl then overlays it, which is
    # strictly newer: it covers every document extracted so far, including any
    # collected since that build was made. On CI's nightly build the floor is
    # the previous night's payload, restored from the Actions cache.
    carried = carry_descriptions_forward(view_tokens) if carry else {}
    descriptions = {row: text for row, (text, _source, _token) in carried.items()}
    # The parser each carried description came from, as the previous build
    # recorded it -- "unknown" only where that build did not.
    sources = {row: source for row, (_text, source, _token) in carried.items()}
    # Which of the record's documents a row's description was read from, as a
    # position in the state's list.
    documents = {}

    if not carried and not os.path.exists(SCOPE_JSONL):
        print(f"note: no {SCOPE_JSONL} and nothing to carry forward — "
              "building without descriptions")
        return descriptions, sources, documents

    # A row is described by its primary if the primary says anything at all.
    # Only where it says nothing do the record's other documents get a turn,
    # in the state's order. Nothing already published is ever displaced: an
    # amendment's words are about the amendment, and swapping them in over a
    # contract's own description would change what the page says a record is
    # for without anyone asking for it.
    def rank(is_primary, position):
        return 0 if is_primary else 1 + position

    where = document_positions(view_tokens)
    rows_of = collections.defaultdict(list)
    for i, token in enumerate(view_tokens):
        if token:
            rows_of[token].append(i)
    # A carried row is placed and ranked by looking its source document up in
    # today's list, exactly as the scope.jsonl record that first described it
    # was -- so the rules below treat it as that record: the same document read
    # again overlays it, a better-ranked one displaces it, a worse one does
    # not. Ranking every carried row as the primary, as this used to, let no
    # later document's record ever correct one.
    #
    # A row whose document cannot be placed -- the previous build did not keep
    # it, today's list no longer has it, or it is listed for another row that
    # shares this one's View URL (39 rows on 29 Sep 2026, which only the carry
    # reaches) -- claims no position and takes no rank. Anything scope.jsonl
    # reads for the row then replaces it, which is the fresh build's answer,
    # and the carried text stands only where scope.jsonl says nothing at all.
    best = {}
    for row, (_text, _source, token) in carried.items():
        found = where.get(token) if token else None
        if found is not None and found[0] == row:
            _row, position, is_primary = found
            documents[row] = position
            best[row] = rank(is_primary, position)
        else:
            documents[row] = ne_format.DESC_DOC_UNKNOWN

    if not os.path.exists(SCOPE_JSONL):
        return descriptions, sources, documents

    added = unmatched = 0
    unnamed = collections.Counter()
    with open(SCOPE_JSONL, encoding="utf-8") as f:
        for line in f:
            record = json.loads(line)
            found = where.get(record["tok"])
            if found is None:
                unmatched += 1
                continue
            row, position, is_primary = found
            here = rank(is_primary, position)
            source = record.get("source") or ""
            if source and source not in DESC_SOURCE_CODE:
                # A parser this build has never heard of. Publishing it as 0
                # would say the row has no description while its text sits in
                # the block beside it, so it is named "unknown" and counted.
                unnamed[source] += 1
            # A View URL several rows share -- one record under two vendor names, or
            # listed twice -- is described on all of them. document_positions keeps one
            # row per token, so the others had a description only when the previous
            # build carried one forward: 18 rows appeared or vanished with the cache
            # (audit B3). A document other than the rows' own reaches only the row its
            # record was filed under, as before.
            for target in (rows_of.get(record["tok"], [row]) if is_primary else [row]):
                # Strictly better wins; equal rank lets scope.jsonl overlay what was
                # carried forward, which is the same document read more recently.
                if target in best and best[target] < here:
                    continue
                if target not in descriptions:
                    added += 1
                descriptions[target] = record["description"].encode("utf-8")
                sources[target] = DESC_SOURCE_CODE.get(source, DESC_SOURCE_CODE["unknown"])
                # Only the row the document is filed under claims it: a sibling's own
                # record may list it elsewhere or not at all (see the carry above).
                documents[target] = position if target == row else ne_format.DESC_DOC_UNKNOWN
                best[target] = here

    # Counted over what is published, carried or not. It used to count only
    # rows new to this build, so a carried build printed nothing here -- and
    # the line vanishing between a fresh build (1,051) and the next night's
    # carried one was the only visible sign that those rows had lost their
    # source.
    filled = sum(1 for r in best.values() if r)
    unplaced = len(descriptions) - len(best)
    print(f"descriptions  : {len(descriptions):,} joined to rows"
          + (f", {added:,} new since the last build" if added else "")
          + (f", {unmatched:,} unmatched" if unmatched else ""))
    if filled:
        print(f"                {filled:,} of those read from a document other than "
              "the record's first, where the first said nothing")
    if unplaced:
        print(f"                {unplaced:,} carried forward without a document this "
              "build can place them on — the page marks none")
    for source, count in unnamed.most_common():
        print(f"    note: {count:,} rows carry source {source!r}, which this build "
              f"does not know — add it to DESC_SOURCES to label them")
    return descriptions, sources, documents


def row_document_tokens(packed):
    """row -> that row's own document tokens, in the state's order, from xdoc lists.

    `packed` is row -> pack_documents bytes (a dict, as load_document_counts
    returns it, or a list, as read_xdoc_blocks does). Tokens come back in the
    url-quoted base64 form view tokens and data/ai_summaries.jsonl use, the
    same re-encoding verify_payload proves round-trips.
    """
    items = packed.items() if isinstance(packed, dict) else enumerate(packed)
    return {row: [quote(base64.b64encode(d["token"]).decode(), safe="")
                  for d in ne_format.unpack_documents(blob)]
            for row, blob in items if blob}


def load_ai_summaries(view_tokens, row_documents=None):
    """(row -> summary bytes, row -> model code, row -> document position), keyed off tokens.

    scripts/generate_ai_summaries.py summarizes whatever scripts/ocr_pilot.py
    OCR'd, and that is not only a record's primary document: amendments and
    attachments get OCR'd and summarized too. On 22 Oct 2026 every one of the
    19,638 summaries this used to report as "unmatched" was of a record's other
    document, across 9,824 records, 2,516 of which then showed no summary at
    all. So the same rule as load_descriptions applies: a row's own document
    (its View URL) wins whenever it has a summary, and only where it has none
    does the first summarized other document, in the state's order, stand in.
    The position of the document actually summarized is returned with it, and
    the page names that document above the text -- a summary of an amendment
    shown as though it were of the contract would misstate what was read.

    A view token can be shared by several rows (the state lists one document
    under more than one record), so a summary keyed on it reaches every one of
    them, not only whichever row happened to be indexed last. Those rows' own
    records need not publish the same documents, though: document_positions
    keeps one record's list per token, so the position it gives -- and, for a
    summary of another document, whether that document is the row's at all --
    holds for that record's row alone. row_documents (row -> the row's own
    tokens in the state's order, as row_document_tokens builds it; rows
    publishing a single document have none) decides it for every row: a
    summary of another document reaches only the rows whose own list holds it,
    at the position it has there.

    No carry-forward: unlike descriptions, which every nightly build carries
    forward from the previous one as a floor (see carry_descriptions_forward),
    AI summaries are fetched fresh from a release asset on every build, the
    same way scope.jsonl already is. A local iterative build simply has fewer
    summaries until data/ai_summaries.jsonl is refreshed.

    Records where the model returned "unclear" (unclear=true, no summary
    text) are skipped entirely: publishing nothing is what whyBlank()-style
    honesty already means elsewhere in this codebase, and a row this build
    knows nothing useful about should read exactly like one nobody has
    attempted yet. An unclear primary therefore lets another document's
    summary stand in, like a primary with no summary at all.
    """
    rows_of = collections.defaultdict(list)
    for i, token in enumerate(view_tokens):
        if token:
            rows_of[token].append(i)
    summaries, sources, documents = {}, {}, {}
    if not os.path.exists(AI_SUMMARIES_JSONL):
        print(f"note: no {AI_SUMMARIES_JSONL} — building without AI summaries")
        return summaries, sources, documents

    # token -> (row, position, is the row's primary), from documents.jsonl.
    where = document_positions(view_tokens)

    # Each row's own document list, from the row's own record. Both builds
    # pass it. Without it (a caller with no xdoc lists) the only lists known
    # are the ones document_positions kept, one record per token; those are
    # attributed to the row it kept them for and to no sibling of it. Never
    # mix the two: a kept list can be a sibling's record, not this row's.
    if row_documents is not None:
        lists = {row: list(tokens) for row, tokens in row_documents.items() if tokens}
    else:
        by_row = collections.defaultdict(dict)
        for token, (row, position, _primary) in where.items():
            by_row[row][position] = token
        lists = {row: [by[p] for p in sorted(by)] for row, by in by_row.items()
                 if len(by) > 1 or 0 not in by}

    def candidates(token):
        """[(row, rank, position)] this token's summary could describe."""
        own = rows_of.get(token)
        if own:
            found = where.get(token)
            out = []
            for row in own:
                listed = lists.get(row)
                if listed:
                    # Where the row's own record lists it; a record that no
                    # longer lists the row's View URL at all marks no document.
                    position = (listed.index(token) if token in listed
                                else ne_format.AI_DOC_UNKNOWN)
                elif found is None or found[0] in own:
                    # No list: the row publishes this one document, which is
                    # right for the ~95% publishing a single document.
                    position = 0
                else:
                    # documents.jsonl files the token under a different record,
                    # so where it sits for this row is not known, and the page
                    # then marks no document rather than the wrong one.
                    position = ne_format.AI_DOC_UNKNOWN
                out.append((row, 0, position))
            return out
        found = where.get(token)
        if found is None:
            return []
        row = found[0]
        # Every row carrying that record's primary document -- but only those
        # whose own record lists this document, at its place in their list. A
        # sibling publishing fewer documents, or different ones, would show a
        # summary of something it does not publish, under another document's
        # name.
        out = []
        for r in rows_of.get(view_tokens[row], [row]):
            listed = lists.get(r) or []
            if token in listed:
                position = listed.index(token)
                out.append((r, 1 + position, position))
        return out

    best = {}
    unmatched = skipped = 0
    unknown_models = collections.Counter()
    # Bytes, split on b"\n" alone, each line decoded on its own -- the way
    # scrape.load_documents reads its log. str.splitlines() would also break at U+0085,
    # U+2028 and U+2029, which json.dumps(ensure_ascii=False), as generate_ai_summaries
    # writes, leaves raw inside a string: a perfectly valid record cut in two. And a
    # strict decode of the whole file raises for one cut inside a multi-byte character,
    # which is just how a copy taken mid-write ends; per line, that is one bad line.
    with open(AI_SUMMARIES_JSONL, "rb") as f:
        blobs = f.read().split(b"\n")
    last = max((n for n, blob in enumerate(blobs, 1) if blob.strip()), default=0)
    records = []
    for number, blob in enumerate(blobs, 1):
        if not blob.strip():
            continue
        try:
            records.append(json.loads(blob.decode("utf-8")))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            problem = e.msg if isinstance(e, json.JSONDecodeError) else f"not UTF-8: {e.reason}"
            # The asset is cut from a file a job appends to, so it can be taken
            # mid-write: a torn last line is expected, and scrape.load_documents
            # treats it the same way. Anything after a bad line cannot be trusted.
            if number != last:
                sys.exit(f"{AI_SUMMARIES_JSONL} line {number} is not valid JSON ({problem}), and "
                         "more lines follow it; the entries after it cannot be trusted.")
            print(f"note: {AI_SUMMARIES_JSONL} ends mid-write; ignoring its last line "
                  f"(line {number})")
            break
    # A token's newest answer is the one that counts, unclear included: the Dec 2026
    # redo with gemma3:12b, and the notice rule, append over Llama's records, and an
    # older summary must not stand in once a newer pass has said the text is a
    # cancelled notice or unreadable. An error is no answer, so it never hides one.
    newest = {}
    for index, record in enumerate(records):
        if "error" not in record and record.get("tok"):
            newest[record["tok"]] = index
    for index, record in enumerate(records):
        if record.get("tok") in newest and newest[record["tok"]] != index:
            continue
        if record.get("unclear") or not record.get("summary"):
            skipped += 1
            continue
        targets = candidates(record["tok"])
        if not targets:
            unmatched += 1
            continue
        model = record.get("model") or ""
        if model not in AI_MODEL_CODE:
            unknown_models[model or "(missing)"] += 1
            continue
        text = record["summary"].encode("utf-8")
        for row, rank, position in targets:
            # Strictly better wins. Equal rank is the same document summarized
            # again, and the later line is the newer run of it.
            if row in best and best[row] < rank:
                continue
            best[row] = rank
            summaries[row] = text
            sources[row] = AI_MODEL_CODE[model]
            documents[row] = position

    if unknown_models:
        # Fail here, naming the cause. A row published with source 0 beside its
        # text fails verify_ai_summaries later with "text and source disagree",
        # which says nothing about a model being absent from AI_MODELS.
        sys.exit("AI summaries from a model this build does not list: "
                 + ", ".join(f"{m!r} ({n:,} rows)" for m, n in unknown_models.most_common())
                 + ". Add it to AI_MODELS in scripts/build_site.py - append only, because "
                 "the position is the code stored in aisrc.bin.")

    other = sum(1 for rank in best.values() if rank)
    print(f"AI summaries  : {len(summaries):,} joined to rows"
          + (f", {unmatched:,} unmatched" if unmatched else "")
          + (f", {skipped:,} skipped (unclear or empty)" if skipped else ""))
    if other:
        print(f"                {other:,} of those summarize a document other than the "
              "row's own, which has none; the page names the document")
    return summaries, sources, documents


SELFTEST_ROWS = 1000


def write_selftest(outdir, sources, view_present, n):
    """A fixture of row -> URL pairs, taken from the CSVs, for `?selftest=1`.

    Python's verification proves the *files* carry the source data. It says
    nothing about the JavaScript that decodes them — a swapped section, a
    mis-sized block, a base64 slip would all pass on this side and produce
    wrong links in the browser. So ship a sample of the scraped truth and let
    the page check itself against it, on the real CDN where gzip-in-transit
    and range behavior actually apply.

    The seed is fixed so a rebuild of unchanged data samples the same rows,
    which makes two runs comparable.
    """
    rows = random.Random(20260811).sample(range(n), min(SELFTEST_ROWS, n))
    fixture = []
    for i in sorted(rows):
        detail, view = sources[i]
        # The page shows the view URL when there is one, so that is what it
        # must be held to; view_present is the column it decides on.
        fixture.append([i, view if view_present[i] else detail])

    with open(os.path.join(outdir, ne_format.SELFTEST), "w", encoding="utf-8") as f:
        json.dump({"rows": fixture}, f, separators=(",", ":"))


def verify_urls(url, vtok, rows, sources, sample_out=None):
    """Rebuild every URL from the payload and assert it matches the original exactly.

    The check that earns its keep: it caught A, D and N being assumed
    entity-determined, which held at two entities and again across five but is
    wrong at 92. It compares against the URLs as scraped, never against
    anything derived from the payload.
    """
    checked = 0
    for row, (detail, view) in zip(rows, sources):
        _, vi, _, _, _, _, _, ti, dn, view_suffix, ui = row

        if detail:
            a, d, nn = url["adn"][ui]
            rebuilt = (
                f"{url['detailBase']}?A={quote(a, safe='')}"
                f"&D={quote(d, safe='')}"
                f"&DN={quote(dn, safe='')}"
                f"&N={quote(nn, safe='')}"
                f"&DT={quote(url['DT'][ti], safe='')}"
                f"&V={quote(vtok[vi], safe='')}"
            )
            if rebuilt != detail:
                sys.exit(f"URL round-trip FAILED\n  original: {detail}\n  rebuilt : {rebuilt}")
            checked += 1
            if sample_out is not None and len(sample_out) < 5:
                sample_out.append(rebuilt)

        if view:
            if url["viewBase"] + view_suffix != view:
                sys.exit(f"view URL round-trip FAILED\n  original: {view}")
            checked += 1

    print(f"round-trip verified: {checked:,} URLs reconstruct exactly")
    return checked


def verify_descriptions(outdir, descriptions, n):
    """Decode the description blocks and prove they carry the same text.

    Same rule as everything else here: read it back from disk rather than
    trusting the writer, so a wrong length header or a block boundary
    off by one fails now instead of showing the wrong contract's words
    next to a $38 million row.
    """
    decoded = ne_format.read_desc_blocks(outdir, n)
    for row in range(n):
        want = descriptions.get(row, b"")
        if decoded[row] != want:
            sys.exit(f"row {row}: description round trip failed\n"
                     f"  wrote {want[:80]!r}\n  read  {decoded[row][:80]!r}")
    present = sum(1 for d in decoded if d)

    # The two files are only useful together, and the failure that matters is
    # them disagreeing: a row the filter offers as having a description, whose
    # block is empty, or the reverse. Neither would raise anything on its own.
    codes = ne_format.read_desc_sources(outdir, n)
    if codes is None:
        sys.exit(f"{ne_format.DESC_SRC} was not written — the filter would report "
                 "that no row has a description")
    for row in range(n):
        if bool(decoded[row]) != bool(codes[row]):
            sys.exit(f"row {row}: description text and source disagree\n"
                     f"  text   {decoded[row][:60]!r}\n"
                     f"  source {codes[row]}")

    print(f"descriptions round-trip verified: {present:,} rows across "
          f"{ne_format.block_count(n):,} blocks, sources agree on every row")


def verify_ai_summaries(outdir, summaries, n, documents=None, doc_counts=None):
    """Decode the AI-summary blocks and prove they carry the same text.

    Identical rule and identical shape to verify_descriptions: read every
    byte back from disk, and check text and source-byte never disagree. The
    stakes are different, not lower -- a mismatch here would show one row's
    AI-generated claim on another row's page, which is worse than the same
    bug in a verbatim description, not better.
    """
    decoded = ne_format.read_ai_blocks(outdir, n)
    for row in range(n):
        want = summaries.get(row, b"")
        if decoded[row] != want:
            sys.exit(f"row {row}: AI summary round trip failed\n"
                     f"  wrote {want[:80]!r}\n  read  {decoded[row][:80]!r}")
    present = sum(1 for d in decoded if d)

    codes = ne_format.read_ai_sources(outdir, n)
    if codes is None:
        sys.exit(f"{ne_format.AI_SRC} was not written — the page would report "
                 "that no row has an AI summary")
    for row in range(n):
        if bool(decoded[row]) != bool(codes[row]):
            sys.exit(f"row {row}: AI summary text and source disagree\n"
                     f"  text   {decoded[row][:60]!r}\n"
                     f"  source {codes[row]}")

    # Which document each summary is of. The page prints that document's name
    # above the text, so a position that is off by one puts an amendment's
    # name over the contract's summary -- wrong in exactly the way the label
    # exists to prevent.
    positions = ne_format.read_ai_documents(outdir, n)
    if documents is not None:
        if positions is None:
            sys.exit(f"{ne_format.AI_DOC} was not written — the page could not say "
                     "which document each summary is of")
        for row in range(n):
            if not decoded[row]:
                if positions[row]:
                    sys.exit(f"row {row}: {ne_format.AI_DOC} names document "
                             f"{positions[row]} for a row with no summary")
                continue
            want = min(documents.get(row, 0), ne_format.AI_DOC_UNKNOWN)
            if positions[row] != want:
                sys.exit(f"row {row}: AI summary document round trip failed "
                         f"(wrote {want}, read {positions[row]})")
            if want == ne_format.AI_DOC_UNKNOWN or doc_counts is None:
                continue
            count = doc_counts[row]
            if count == ne_format.DOC_COUNT_UNKNOWN:
                continue
            if want >= max(count, 1):
                sys.exit(f"row {row}: AI summary is of document {want + 1}, but the row "
                         f"publishes {count} — the page would name a document it does not list")

    print(f"AI summaries round-trip verified: {present:,} rows across "
          f"{ne_format.block_count(n):,} blocks, sources"
          + (" and documents" if documents is not None else "") + " agree on every row")


def verify_payload(outdir, columns, docs, vendor_names, vtok_bytes,
                   dn_tokens, view_tokens, sources, descriptions=None):
    """Decode the written files and prove they carry exactly the same data.

    Reads from disk rather than from the objects just built, so an encoder bug
    -- wrong section order, wrong stride, an off-by-one, the wrong endianness
    -- fails here instead of shipping.
    """
    dec_cols, dec_docs, dec_vendors, dec_vtok, dec_meta = ne_format.read_payload(outdir)
    n = dec_meta["count"]

    for name, col in columns.items():
        if name not in dec_cols:
            sys.exit(f"column {name!r} missing after decode")
        # Bytes, not values: float equality would quietly accept a changed
        # amount that happens to compare equal.
        if dec_cols[name].tobytes() != col.tobytes():
            sys.exit(f"column {name!r} does not survive the round trip")
    if dec_docs != docs:
        sys.exit("document numbers do not survive the round trip")
    if dec_vendors != vendor_names:
        sys.exit("vendor names do not survive the round trip")
    if dec_vtok != vtok_bytes:
        sys.exit("vendor tokens do not survive the round trip")

    if descriptions is not None:
        verify_descriptions(outdir, descriptions, n)

    dec_dn, dec_view = ne_format.read_token_blocks(outdir, n)
    exceptions = dec_meta["dnExceptions"]
    for i in range(n):
        want_dn = dn_tokens[i]
        got_dn = exceptions.get(str(i)) or base64.b64encode(dec_dn[i]).decode()
        if got_dn != want_dn:
            sys.exit(f"row {i}: DN token round trip failed ({got_dn!r} != {want_dn!r})")
        want_view = view_tokens[i]
        got_view = quote(base64.b64encode(dec_view[i]).decode(), safe="") if want_view else ""
        if got_view != want_view:
            sys.exit(f"row {i}: view token round trip failed ({got_view!r} != {want_view!r})")

    # The strongest single statement: the decoded files rebuild the same rows
    # the JSON path produced. Chunked so peak memory stays bounded.
    url = {"detailBase": dec_meta["detailBase"], "viewBase": dec_meta["viewBase"],
           "adn": [list(x) for x in dec_meta["adn"]], "DT": dec_meta["DT"]}
    vtok_text = [base64.b64encode(v).decode() for v in dec_vtok]
    samples = []
    total = 0
    for lo in range(0, n, 100_000):
        hi = min(lo + 100_000, n)
        sl = {k: v[lo:hi] for k, v in dec_cols.items()}
        rebuilt = build_rows(sl, dec_docs[lo:hi],
                             [exceptions.get(str(i)) or base64.b64encode(dec_dn[i]).decode()
                              for i in range(lo, hi)],
                             view_tokens[lo:hi])
        reference = build_rows({k: v[lo:hi] for k, v in columns.items()}, docs[lo:hi],
                               dn_tokens[lo:hi], view_tokens[lo:hi])
        if rebuilt != reference:
            sys.exit(f"rows {lo}..{hi} differ after decoding the binary payload")
        total += verify_urls(url, vtok_text, rebuilt, sources[lo:hi], samples)
    print(f"decoded payload matches the source for all {n:,} rows "
          f"({total:,} URLs re-verified from disk)")

    print("\nspot-check these by hand — a payload that round-trips against dead links is still broken:")
    for s in samples:
        print(f"  {s}")
    print()


if __name__ == "__main__":
    main()
