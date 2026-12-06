"""compact_changes.py: one line per real change, agencies named as the CSVs name them (audit D4, S4)."""

import csv
import json
import os
import sys

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)

import compact_changes  # noqa: E402
import scrape  # noqa: E402


def change(key, before, after, seen, entity="DEPT OF TRANSPORTATION", url="u1"):
    return {"key": key, "from": before, "to": after, "seen": seen, "entity": entity, "detail_url": url}


def test_nightly_repeats_go_and_every_real_change_stays():
    entries = [change("u1|amount", "$1", "$2", "2026-09-01"),
               change("u1|amount", "$1", "$2", "2026-09-02"),      # logged again: a repeat
               change("u1|amount", "$2", "$3", "2026-10-01"),      # a second real change
               change("u1|amount", "$2", "$3", "2026-10-02"),
               change("u1|end date", "a", "b", "2026-10-01")]
    kept = compact_changes.compact(entries)
    assert [(e["key"], e["to"], e["seen"]) for e in kept] == [
        ("u1|amount", "$2", "2026-09-01"), ("u1|amount", "$3", "2026-10-01"), ("u1|end date", "b", "2026-10-01")]


def test_the_file_is_rewritten_once_and_then_left_alone(tmp_path):
    with open(tmp_path / "state_agencies.csv", "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([scrape.CSV_HEADER,
                                 ["1", "OP", "027", "Roads, Department of", "A", "$2", "", "", "Active", "u1", ""]])
    path = tmp_path / "changes.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in [
        change("u1|amount", "$1", "$2", "2026-09-01"), change("u1|amount", "$1", "$2", "2026-09-02"),
        change("u9|amount", "$1", "$2", "2026-09-01", url="u9")]) + '{"key": "u1|am', encoding="utf-8")

    assert compact_changes.main(["x", str(path)]) == 0
    first = path.read_text(encoding="utf-8")
    lines = [json.loads(line) for line in first.splitlines()]
    assert [(e["key"], e["entity"]) for e in lines] == [
        ("u1|amount", "Roads, Department of"), ("u9|amount", "DEPT OF TRANSPORTATION")]
    assert compact_changes.main(["x", str(path)]) == 0
    assert path.read_text(encoding="utf-8") == first


def test_a_broken_line_in_the_middle_leaves_the_file_alone(tmp_path):
    path = tmp_path / "changes.jsonl"
    text = json.dumps(change("u1|amount", "$1", "$2", "d")) + "\nnot json\n" + json.dumps(change("k", "a", "b", "d")) + "\n"
    path.write_text(text, encoding="utf-8")
    assert compact_changes.main(["x", str(path)]) == 1
    assert path.read_text(encoding="utf-8") == text
