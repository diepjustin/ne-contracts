"""What is new and what changed: first-seen dates, the change log, and the RSS feed.

The nightly has always kept the evidence -- data/changes.jsonl names every amount, vendor
and date the state moved, and data/documents.jsonl says when each record's document list
was first read -- but the page showed neither. On 8 Nov 2026 the state cut 95601 (HHS,
Creighton) from $38,025,000,000 to $195,000 and a reader had no way to see it; the
README could only say the log existed (audit 9 Nov, findings 2 and 3). This module turns
the two logs into three things the build publishes:

  * firstseen.bin, one u16 per row: the day this site's nightly scrape first listed the
    record, as days since 1970-01-01, 0 where that is not known. FIRST_ENDED is set on a
    record whose first listing already had it Expired: the expired sweep (Nov 2026) finds
    records that ended while the Active-only nightly was not looking, and those are not
    new contracts, however recently this site met them.
  * changes.json, every logged change joined to the row it is about, values verbatim.
  * feed.xml, an RSS feed with one item per night: new records and amount changes.

Why documents.jsonl and not the CSV: the CSVs are append-only but carry no date, and the
scrape writes a record's documents entry the night it appends the row, with that night's
date. The earliest `seen` per record is therefore the night it was first listed -- with
two exceptions that this module refuses to date (see FIRST_NIGHT).

What a first-seen date does not say: when the state posted the record. It is the night
this site's scrape first found it, so the record appeared at some point after the
previous night's run, and after a missed night (the page's gap notice lists them) that
window is longer. docs/DATA.md says so where a reader looks it up.
"""

import collections
import datetime
import glob
import html
import json
import os
import re
from urllib.parse import quote

# The first night the nightly ran in this repository (workflows added 10 Sep 2026).
# Everything it listed that night, and everything the 28-30 Aug document backfill read,
# was already in the data before the nightly existed: those dates say when this site got
# round to the record, not when it appeared. Measured on hub-data-2026-12-22: 741,440
# records first read 28-30 Aug and 1,840 on 11 Sep. They get no date rather than a wrong
# one -- a reporter sorting by "first seen" must not read 11 Sep as the day 1,840 records
# were posted.
FIRST_NIGHT = "2026-09-11"

FIRST_ENDED = 0x8000
DAY_MASK = 0x7FFF
EPOCH = datetime.date(1970, 1, 1)

# Field codes in changes.json, in scrape.WATCHED_FIELDS's labels.
FIELDS = ("amount", "vendor", "begin date", "end date")

# How many nights the feed carries, and how many records each item names. Thirty nights
# is a month of a reader's backlog; ten of each is what fits in a feed reader's preview.
FEED_NIGHTS = 30
FEED_TOP = 10

SITE_URL = os.environ.get("NE_SITE_URL", "https://diepjustin.github.io/ne-contracts/")

FIRST_SEEN_BIN = "firstseen.bin"
CHANGES_JSON = "changes.json"
FEED_XML = "feed.xml"


def day_number(iso):
    return (datetime.date.fromisoformat(iso) - EPOCH).days


def iso_day(number):
    return (EPOCH + datetime.timedelta(days=number)).isoformat()


def document_key(detail_url):
    # scrape.document_key, imported late so this module loads without requests installed.
    from scrape import document_key as key
    return key(detail_url)


def earliest_reads(documents_path):
    """{document key: (earliest seen date, read by the expired sweep)} from documents.jsonl.

    The earliest date, not the first line: merge_document_logs.py writes the cached log
    and then the release's newer lines, so file order is not date order.
    """
    first = {}
    if not documents_path or not os.path.exists(documents_path):
        return first
    with open(documents_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue   # a torn last line; load_document_counts says so already
            seen = entry.get("seen") or ""
            k = entry.get("k")
            if not k or not seen:
                continue
            was = first.get(k)
            if was is None or seen < was[0]:
                first[k] = (seen, entry.get("via") == "sweep")
    return first


def load_ledgers(data_dir):
    """{document key: date} from every dataset's flip ledger (scrape.py's *_daily_flips.json)."""
    ledger = {}
    for path in sorted(glob.glob(os.path.join(data_dir, "*_daily_flips.json"))):
        try:
            with open(path, encoding="utf-8") as f:
                got = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(got, dict):
            ledger.update(got)
    return ledger


def load_change_entries(changes_path):
    entries = []
    if not changes_path or not os.path.exists(changes_path):
        return entries
    with open(changes_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue   # compact_changes.py drops a torn last line each night
    return entries


def renames(entries):
    """{old Detail URL: new Detail URL} from the vendor changes scrape.find_renames logged."""
    moved = {}
    for e in entries:
        if e.get("was_detail_url") and e.get("detail_url"):
            moved[e["was_detail_url"]] = e["detail_url"]
    return moved


def first_seen(detail_urls, expired, documents_path, data_dir, entries):
    """(array of u16 per row, counts) -- see the module docstring for what a value means.

    `expired[i]` is true for a row published Expired. A record is marked FIRST_ENDED when
    the sweep says it read it (`via`, written since Dec 2026), or, for reads before that,
    when it is Expired now and its flip ledger entry carries the very night it was first
    read: the sweep enters every row it appends in the ledger that night, while a record
    the nightly listed Active can only be flipped on a later night.
    """
    import array

    reads = earliest_reads(documents_path)
    ledger = load_ledgers(data_dir)
    # A record the state renamed is listed under a new URL whose documents entry is only
    # as old as the rename; the record is as old as its first URL.
    back = {new: old for old, new in renames(entries).items()}

    out = array.array("H", bytes(2 * len(detail_urls)))
    counts = collections.Counter()
    for i, url in enumerate(detail_urls):
        key = document_key(url)
        got = reads.get(key)
        hops = 0
        while url in back and hops < 10:
            url = back[url]
            hops += 1
            older = reads.get(document_key(url))
            if older and (got is None or older[0] < got[0]):
                got = older
        if got is None:
            counts["never read"] += 1
            continue
        seen, swept = got
        if seen <= FIRST_NIGHT:
            counts["before the nightly"] += 1
            continue
        if not swept and expired[i] and ledger.get(key) == seen:
            swept = True
        out[i] = day_number(seen) | (FIRST_ENDED if swept else 0)
        counts["already ended" if swept else "dated"] += 1
    return out, counts


def join_changes(entries, row_of):
    """The log's entries for rows in this build, oldest first, as changes.json columns.

    `row_of` is {Detail URL: row}. An entry about a URL the build does not publish is
    followed through the renames; one that still names no row (a copy the build drops)
    is counted, not guessed at.
    """
    moved = renames(entries)
    cols = {"row": [], "field": [], "from": [], "to": [], "seen": []}
    missed = 0
    for e in sorted(entries, key=lambda x: x.get("seen") or ""):
        url, hops = e.get("detail_url"), 0
        while url not in row_of and url in moved and hops < 10:
            url = moved[url]
            hops += 1
        row = row_of.get(url)
        field = e.get("field")
        if row is None or field not in FIELDS or not e.get("seen"):
            missed += 1
            continue
        cols["row"].append(row)
        cols["field"].append(FIELDS.index(field))
        # Verbatim: the state's own strings, "$63,925,000.00" and "12/31/2099".
        cols["from"].append(e.get("from", ""))
        cols["to"].append(e.get("to", ""))
        cols["seen"].append(e["seen"])
    return cols, missed


def parse_amount(text):
    try:
        return float(re.sub(r"[$,\s]", "", text or ""))
    except ValueError:
        return None


def write_files(outdir, firstseen, changes):
    with open(os.path.join(outdir, FIRST_SEEN_BIN), "wb") as f:
        f.write(firstseen.tobytes())
    with open(os.path.join(outdir, CHANGES_JSON), "w", encoding="utf-8") as f:
        json.dump(changes, f, ensure_ascii=False, separators=(",", ":"))


def nights(firstseen, changes):
    """Every night on which something was first seen or changed, newest first."""
    days = {iso_day(v & DAY_MASK) for v in firstseen if v}
    days.update(changes["seen"])
    return sorted(days, reverse=True)


def _fmt_money(x):
    return "${:,.2f}".format(x)


def _long_date(iso):
    d = datetime.date.fromisoformat(iso)
    return f"{d.day} {d:%b %Y}"


def page_link(params):
    return SITE_URL + "?" + "&".join(f"{k}={quote(str(v), safe='')}" for k, v in params)


def write_feed(path, firstseen, changes, row):
    """feed.xml: one item per night, newest first, for the last FEED_NIGHTS nights.

    `row(i)` gives (document number, vendor, agency, type code, amount, view token or
    None) for a row; the token is the &d= the page needs for the few rows whose
    permalink triple names two documents. Each item links to the page filtered to that
    night (when=seen-YYYY-MM-DD), so the feed is a pointer to the page rather than a
    second copy of the data, and every figure in it is the state's as published.
    """
    by_night_new = collections.defaultdict(list)
    for i, v in enumerate(firstseen):
        if v and not v & FIRST_ENDED:
            by_night_new[iso_day(v & DAY_MASK)].append(i)
    by_night_amt = collections.defaultdict(list)
    for k, field in enumerate(changes["field"]):
        if field == 0:
            by_night_amt[changes["seen"][k]].append(k)
    ended = collections.Counter(iso_day(v & DAY_MASK) for v in firstseen if v & FIRST_ENDED)

    def permalink(i):
        doc, _vendor, agency, code, _amt, token = row(i)
        params = [("doc", doc), ("agency", agency), ("type", code)]
        if token:
            params.append(("d", token))
        return page_link(params)

    items = []
    for night in nights(firstseen, changes)[:FEED_NIGHTS]:
        new = sorted(by_night_new.get(night, []), key=lambda i: -row(i)[4])
        amt = by_night_amt.get(night, [])

        def delta(k):
            a, b = parse_amount(changes["from"][k]), parse_amount(changes["to"][k])
            return abs(b - a) if a is not None and b is not None else 0.0
        amt = sorted(amt, key=lambda k: -delta(k))
        if not new and not amt:
            continue
        title = f"{_long_date(night)}: {len(new):,} new record{'s' * (len(new) != 1)}, " \
                f"{len(amt):,} amount change{'s' * (len(amt) != 1)}"
        body = [f"<p>What the nightly scrape of {_long_date(night)} found that it had not "
                "seen before, and the amounts the state changed. Amounts are as the state "
                "recorded them; many are not-to-exceed ceilings.</p>"]
        if new:
            body.append(f"<p><b>New records</b>, largest first ({min(len(new), FEED_TOP)} "
                        f"of {len(new):,}):</p><ul>")
            for i in new[:FEED_TOP]:
                doc, vendor, agency, _code, amount, _t = row(i)
                body.append(f'<li><a href="{html.escape(permalink(i))}">{html.escape(doc)}</a> '
                            f"{html.escape(vendor)}, {html.escape(agency)}: "
                            f"{_fmt_money(amount)}</li>")
            body.append("</ul>")
        if amt:
            body.append(f"<p><b>Amount changes</b>, largest first ({min(len(amt), FEED_TOP)} "
                        f"of {len(amt):,}):</p><ul>")
            for k in amt[:FEED_TOP]:
                i = changes["row"][k]
                doc, vendor, agency, _code, _amount, _t = row(i)
                body.append(f'<li><a href="{html.escape(permalink(i))}">{html.escape(doc)}</a> '
                            f"{html.escape(vendor)}, {html.escape(agency)}: "
                            f"{html.escape(changes['from'][k])} to "
                            f"{html.escape(changes['to'][k])}</li>")
            body.append("</ul>")
        if ended[night]:
            body.append(f"<p>Also first found that night: {ended[night]:,} record(s) the state "
                        "already lists as ended. They are not counted as new.</p>")
        link = page_link([("when", f"seen-{night}")])
        stamp = datetime.datetime.combine(datetime.date.fromisoformat(night),
                                          datetime.time(12, 0), datetime.timezone.utc)
        items.append(
            "<item>"
            f"<title>{html.escape(title)}</title>"
            f"<link>{html.escape(link)}</link>"
            f'<guid isPermaLink="false">ne-contracts-night-{night}</guid>'
            f"<pubDate>{stamp:%a, %d %b %Y %H:%M:%S} +0000</pubDate>"
            f"<description>{html.escape(''.join(body))}</description>"
            "</item>")

    built_at = datetime.datetime.now(datetime.timezone.utc)
    feed = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>'
        "<title>Nebraska state contracts: what changed</title>"
        f"<link>{html.escape(SITE_URL)}</link>"
        f'<atom:link href="{html.escape(SITE_URL + FEED_XML)}" rel="self" type="application/rss+xml"/>'
        "<description>New records and changed amounts in the Nebraska State Contracts "
        "Database, as the nightly scrape found them.</description>"
        "<language>en-us</language>"
        f"<lastBuildDate>{built_at:%a, %d %b %Y %H:%M:%S} +0000</lastBuildDate>"
        + "".join(items) +
        "</channel></rss>\n")
    with open(path, "w", encoding="utf-8") as f:
        f.write(feed)
    return len(items)
