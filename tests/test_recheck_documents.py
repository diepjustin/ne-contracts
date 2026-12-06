"""--recheck-documents: asking again for documents the state attached after the first night (audit D1)."""

import csv
import datetime
import json
import os
import sys
import types

import pytest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)

import scrape  # noqa: E402

CSV = os.path.join("data", "state_agencies.csv")
RECENT = (datetime.date.today() - datetime.timedelta(days=10)).strftime("%m/%d/%Y")
OLD = (datetime.date.today() - datetime.timedelta(days=400)).strftime("%m/%d/%Y")


def url(n):
    return f"https://example.test/Search/SearchDocuments?DN={n}"


def row(n, begin=RECENT, status="Active", view=""):
    return [str(n), "OP", "027", "Roads, Department of", "ACME", "$1.00", begin, "01/01/2099",
            status, url(n), view]


@pytest.fixture
def recheck(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(scrape, "ROOT", str(tmp_path))
    monkeypatch.setattr(scrape, "document_service_healthy", lambda: True)
    asked = []

    def run(rows, answers, documents=(), limit=None):
        with open(CSV, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([scrape.CSV_HEADER] + rows)
        with open(os.path.join("data", "documents.jsonl"), "w", encoding="utf-8") as f:
            for entry in documents:
                f.write(json.dumps(entry) + "\n")
        if limit:
            monkeypatch.setattr(scrape, "RECHECK_LIMIT", limit)

        def fetch(records):
            asked.append([r["detail_url"] for r in records])
            return [answers.get(r["detail_url"], []) for r in records]

        monkeypatch.setattr(scrape, "fetch_documents_parallel", fetch)
        scrape.run_recheck(types.SimpleNamespace(dataset="state", recheck_documents="60"))
        with open(CSV, newline="", encoding="utf-8") as f:
            return list(csv.reader(f))[1:]

    run.asked = asked
    return run


DOC = [{"name": "PO.pdf", "size": "1Mb", "token": "late"}]


def test_a_document_attached_late_reaches_the_row(recheck):
    rows = recheck([row(1), row(2), row(3, begin=OLD), row(4, status="Expired"), row(5, view="has")],
                   {url(1): DOC})
    assert recheck.asked == [[url(1), url(2)]], "only recent Active rows with no View URL are asked"
    assert rows[0][10] == scrape.view_url_for(DOC)
    assert rows[1][10] == "" and rows[2][10] == "" and rows[4][10] == "has"
    with open(os.path.join("data", "documents.jsonl"), encoding="utf-8") as f:
        entries = [json.loads(line) for line in f]
    assert {e["k"]: e["n"] for e in entries} == {scrape.document_key(url(1)): 1, scrape.document_key(url(2)): 0}


def test_the_ones_asked_longest_ago_go_first_within_the_nightly_cap(recheck):
    seen = [{"k": scrape.document_key(url(1)), "n": 0, "seen": "2026-12-01"},
            {"k": scrape.document_key(url(2)), "n": 0, "seen": "2026-11-20"}]
    recheck([row(1), row(2), row(3)], {}, documents=seen, limit=2)
    assert recheck.asked == [[url(3), url(2)]], "never asked again first, then the oldest"


def test_an_unreadable_page_changes_nothing(recheck):
    rows = recheck([row(1)], {url(1): None})
    assert rows[0][10] == ""
    assert os.path.getsize(os.path.join("data", "documents.jsonl")) == 0
