"""change_log.py: first-seen dates, the joined change log and the feed (what changed, Dec 2026).

The rules these hold: a date is never given to a record that was already listed when the
nightly began (FIRST_NIGHT), a record the expired sweep found is not new, a renamed record
keeps its first date, and the feed is valid RSS that counts only new records as new.
"""

import json
import os
import sys
import xml.etree.ElementTree as ET

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)

import change_log  # noqa: E402
from scrape import document_key  # noqa: E402


def write_jsonl(path, entries):
    path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")


def doc(url, seen, **extra):
    return dict({"k": document_key(url), "doc": "1", "entity": "X", "n": 1, "seen": seen}, **extra)


def day(iso):
    return change_log.day_number(iso)


def test_dates_only_what_the_nightly_saw_appear(tmp_path):
    write_jsonl(tmp_path / "documents.jsonl", [
        doc("backfill", "2026-08-29"),
        doc("first-night", change_log.FIRST_NIGHT),
        doc("new", "2026-12-22"),
        doc("new", "2026-12-23"),           # re-read later: the earliest read counts
        doc("reread-out-of-order", "2026-12-20"),
        doc("reread-out-of-order", "2026-10-01"),   # a release line merged after the cache's
    ])
    urls = ["backfill", "first-night", "new", "reread-out-of-order", "never"]
    out, counts = change_log.first_seen(urls, [False] * 5, str(tmp_path / "documents.jsonl"),
                                        str(tmp_path), [])
    assert list(out) == [0, 0, day("2026-12-22"), day("2026-10-01"), 0]
    assert counts["before the nightly"] == 2 and counts["never read"] == 1 and counts["dated"] == 2


def test_a_record_the_sweep_found_is_dated_but_not_new(tmp_path):
    write_jsonl(tmp_path / "documents.jsonl", [
        doc("marked", "2026-12-22", via="sweep"),
        doc("ledger-same-night", "2026-11-05"),
        doc("ended-later", "2026-11-05"),
        doc("active-now", "2026-11-05"),
    ])
    (tmp_path / "purchase-order_daily_flips.json").write_text(json.dumps({
        document_key("ledger-same-night"): "2026-11-05",   # the sweep's own entry
        document_key("ended-later"): "2026-11-20",          # flipped by --daily on a later night
        document_key("active-now"): "2026-11-05",
    }), encoding="utf-8")
    urls = ["marked", "ledger-same-night", "ended-later", "active-now"]
    out, counts = change_log.first_seen(urls, [True, True, True, False],
                                        str(tmp_path / "documents.jsonl"), str(tmp_path), [])
    ended = [bool(v & change_log.FIRST_ENDED) for v in out]
    assert ended == [True, True, False, False]
    assert [v & change_log.DAY_MASK for v in out] == [day("2026-12-22")] + [day("2026-11-05")] * 3
    assert counts["already ended"] == 2


def test_a_renamed_record_keeps_the_date_of_its_first_url(tmp_path):
    write_jsonl(tmp_path / "documents.jsonl", [doc("old", "2026-10-01"), doc("new", "2026-12-01"),
                                               doc("old-before", "2026-08-29"), doc("new2", "2026-12-01")])
    entries = [{"field": "vendor", "detail_url": "new", "was_detail_url": "old", "seen": "2026-12-01"},
               {"field": "vendor", "detail_url": "new2", "was_detail_url": "old-before", "seen": "2026-12-01"}]
    out, _ = change_log.first_seen(["new", "new2"], [False, False], str(tmp_path / "documents.jsonl"),
                                   str(tmp_path), entries)
    # The second was already listed before the nightly, under its old name: no date.
    assert list(out) == [day("2026-10-01"), 0]


def test_changes_join_their_rows_through_renames_and_keep_the_state_s_strings():
    entries = [
        {"field": "amount", "from": "$38,025,000,000.00", "to": "$195,000.00", "seen": "2026-11-08",
         "detail_url": "a"},
        {"field": "end date", "from": "12/31/2099", "to": "06/30/2027", "seen": "2026-10-01",
         "detail_url": "old"},
        {"field": "vendor", "from": "X", "to": "Y", "seen": "2026-12-01", "detail_url": "b",
         "was_detail_url": "old"},
        {"field": "amount", "from": "$1", "to": "$2", "seen": "2026-12-01", "detail_url": "dropped-copy"},
    ]
    cols, missed = change_log.join_changes(entries, {"a": 0, "b": 1})
    assert cols["row"] == [1, 0, 1]          # oldest first; "old" followed to "b"
    assert cols["field"] == [3, 0, 1]
    assert cols["from"][1] == "$38,025,000,000.00" and cols["to"][1] == "$195,000.00"
    assert missed == 1


def test_the_feed_is_rss_and_counts_only_new_records_as_new(tmp_path):
    n1, n2 = day("2026-12-22"), day("2026-12-23")
    firstseen = [0, n1, n1, n2 | change_log.FIRST_ENDED, n2]
    changes = {"row": [0, 0], "field": [0, 3], "from": ["$1.00", "a"], "to": ["$1,000.00", "b"],
               "seen": ["2026-12-23", "2026-12-23"]}
    rows = [("D0", "VENDOR & CO", "Roads, Department of", "OP", 1000.0, None),
            ("D1", "B", "Corn Board", "O4", 5.0, None),
            ("D2", "C", "Corn Board", "O4", 50.0, "tok=="),
            ("D3", "D", "Corn Board", "O4", 9e9, None),
            ("D4", "E", "Corn Board", "O4", 7.0, None)]
    path = tmp_path / "feed.xml"
    assert change_log.write_feed(str(path), firstseen, changes, lambda i: rows[i]) == 2
    channel = ET.parse(path).getroot().find("channel")
    items = channel.findall("item")
    assert [i.findtext("title") for i in items] == [
        "23 Dec 2026: 1 new record, 1 amount change", "22 Dec 2026: 2 new records, 0 amount changes"]
    assert items[0].findtext("link").endswith("?when=seen-2026-12-23")
    body = items[0].findtext("description")
    assert "D3" not in body.split("Also first found")[0]   # already ended: not listed as new
    assert "1 record(s) the state already lists as ended" in body
    assert "$1.00 to $1,000.00" in body and "VENDOR &amp; CO" in body
    second = items[1].findtext("description")
    assert second.index("D2") < second.index("D1")          # largest first
    assert "&amp;d=tok%3D%3D" in second                      # the &d= an ambiguous permalink needs
