"""What the OCR and summary steps tell the wrapper when a night goes wrong.

Both used to exit 0 whatever happened, so a night where every Ollama request or
every document fetch failed looked exactly like a good one. They now exit 2 when
more than half of this run's items failed, 75 when another run holds the lock,
and the summary step reads the OCR file without tripping on a torn last line.
No network and no Ollama: the model call, the fetch and the pools are replaced.
"""

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)

import extract_text  # noqa: E402
import generate_ai_summaries as gas  # noqa: E402
import ocr_io  # noqa: E402
import ocr_pilot  # noqa: E402


def ocr_line(tok, text="Some OCR text"):
    return json.dumps({"tok": tok, "doc": "D-" + tok, "pages": 1,
                       "engines": {"vision": {"text": text}}}) + "\n"


@pytest.fixture
def lock(tmp_path, monkeypatch):
    path = str(tmp_path / ".ocr.lock")
    monkeypatch.setattr(ocr_io, "LOCK_PATH", path)
    monkeypatch.delenv(ocr_io.LOCK_FD_ENV, raising=False)
    return path


@pytest.fixture
def summaries(tmp_path, monkeypatch, lock):
    src, out = tmp_path / "ocr_pilot.jsonl", tmp_path / "ai_summaries.jsonl"
    monkeypatch.setattr(gas, "IN_JSONL", str(src))
    monkeypatch.setattr(gas, "OUT_JSONL", str(out))
    monkeypatch.setattr(gas, "ollama_available", lambda: True)
    monkeypatch.setattr(gas, "model_pulled", lambda: True)
    monkeypatch.setattr(sys, "argv", ["generate_ai_summaries.py", "--workers", "2"])
    return src, out


def run_main(module):
    with pytest.raises(SystemExit) as exc:
        module.main()
    return exc.value.code


def fake_model(monkeypatch, failing=(), unclear=()):
    def summarize(text):
        if text in failing:
            raise OSError("connection refused")
        return gas.UNCLEAR_TOKEN if text in unclear else "A contract for road salt."
    monkeypatch.setattr(gas, "summarize", summarize)


# --- generate_ai_summaries -----------------------------------------------------------------

def test_summaries_exit_2_when_most_of_the_run_failed(summaries, monkeypatch):
    src, out = summaries
    src.write_text("".join(ocr_line(t, text=t) for t in ("a", "b", "c")))
    fake_model(monkeypatch, failing={"a", "b"})
    assert run_main(gas) == 2
    assert len(out.read_text().splitlines()) == 3  # everything still checkpointed


def test_summaries_exit_0_when_half_or_fewer_failed_and_unclear_is_not_a_failure(summaries, monkeypatch):
    src, out = summaries
    src.write_text("".join(ocr_line(t, text=t) for t in ("a", "b", "c", "d")))
    fake_model(monkeypatch, failing={"a"}, unclear={"b", "c"})
    assert run_main(gas) == 0


def test_summaries_with_nothing_to_do_exit_0(summaries, monkeypatch):
    src, out = summaries
    src.write_text("")
    fake_model(monkeypatch)
    assert run_main(gas) == 0


def test_new_summary_records_carry_generated_at(summaries, monkeypatch):
    src, out = summaries
    src.write_text(ocr_line("a"))
    fake_model(monkeypatch)
    assert run_main(gas) == 0
    record = json.loads(out.read_text())
    assert record["summary"] == "A contract for road salt."
    assert record["generated_at"].endswith("Z") and len(record["generated_at"]) == 20


def test_a_torn_last_ocr_line_is_skipped_and_left_alone(summaries, monkeypatch, capsys):
    src, out = summaries
    data = ocr_line("a") + ocr_line("b")[:25]
    src.write_text(data)
    assert set(gas.load_source_texts()) == {"a"}
    assert "ends mid-write" in capsys.readouterr().out
    assert src.read_text() == data  # someone else's file: never truncated


def test_an_ocr_tail_that_parses_but_has_no_newline_is_still_torn(summaries):
    src, _ = summaries
    src.write_text(ocr_line("a") + ocr_line("b").rstrip("\n"))
    assert set(gas.load_source_texts()) == {"a"}


def test_summaries_exit_75_while_another_run_holds_the_lock(summaries, monkeypatch, lock):
    src, out = summaries
    src.write_text(ocr_line("a"))
    fake_model(monkeypatch)
    with ocr_io.run_lock(lock):
        assert run_main(gas) == ocr_io.LOCK_BUSY_EXIT
    assert not out.exists()


# --- ocr_pilot -----------------------------------------------------------------------------

@pytest.fixture
def pilot(tmp_path, monkeypatch, lock):
    out = tmp_path / "ocr_pilot.jsonl"
    monkeypatch.setattr(ocr_pilot, "OUT_JSONL", str(out))
    sample = [("D-" + t, t, 1) for t in ("a", "b", "c", "d")]
    monkeypatch.setattr(ocr_pilot, "load_scanned_sample", lambda n, seed: (sample, sample))
    monkeypatch.setattr(ocr_pilot, "check_engine_available", lambda engine: None)
    monkeypatch.setattr(extract_text, "document_service_healthy", lambda: True)
    # Threads, so the replaced process_one below is the one that runs.
    monkeypatch.setattr(ocr_pilot, "ProcessPoolExecutor", ThreadPoolExecutor)
    monkeypatch.setattr(sys, "argv", ["ocr_pilot.py", "--engines", "vision", "--sample", "10"])
    return out


def fake_ocr(monkeypatch, outcome):
    def process_one(dn, tok, pages, engines, *rest):
        kind = outcome[tok]
        record = {"tok": tok, "doc": dn, "pages": pages}
        if kind == "fetch":
            record["fetch_error"] = "404"
        elif kind == "engine":
            record["engines"] = {"vision": {"error": "Vision failed"}}
        else:
            record["engines"] = {"vision": {"text": "" if kind == "blank" else "words",
                                            "seconds": 1, "seconds_per_page": 1, "chars": 5,
                                            "described": False, "source": None,
                                            "description": None}}
        return record
    monkeypatch.setattr(ocr_pilot, "process_one", process_one)


def test_ocr_exits_2_when_most_documents_produced_nothing(pilot, monkeypatch):
    fake_ocr(monkeypatch, {"a": "fetch", "b": "engine", "c": "fetch", "d": "ok"})
    assert run_main(ocr_pilot) == 2
    assert len(pilot.read_text().splitlines()) == 4


def test_ocr_exits_0_when_half_or_fewer_failed_and_blank_text_is_not_a_failure(pilot, monkeypatch):
    fake_ocr(monkeypatch, {"a": "fetch", "b": "blank", "c": "ok", "d": "engine"})
    assert run_main(ocr_pilot) == 0


def test_ocr_counts_only_tonight_not_old_failures_on_disk(pilot, monkeypatch):
    pilot.write_text("".join(json.dumps({"tok": "old%d" % i, "fetch_error": "404"}) + "\n"
                             for i in range(50)))
    fake_ocr(monkeypatch, {"a": "ok", "b": "ok", "c": "ok", "d": "fetch"})
    assert run_main(ocr_pilot) == 0


def test_ocr_status_exits_75_while_another_run_holds_the_lock(pilot, monkeypatch, lock):
    monkeypatch.setattr(sys, "argv", ["ocr_pilot.py", "--status"])
    with ocr_io.run_lock(lock):
        assert run_main(ocr_pilot) == ocr_io.LOCK_BUSY_EXIT


@pytest.mark.parametrize("record,failed", [
    ({"tok": "t", "fetch_error": "x"}, True),
    ({"tok": "t", "render_error": "x"}, True),
    ({"crash": "x"}, True),
    ({"tok": "t", "engines": {}}, True),
    ({"tok": "t", "engines": {"vision": {"error": "x"}, "tesseract": {"text": "y"}}}, False),
    ({"tok": "t", "engines": {"vision": {"text": ""}}}, False),
])
def test_what_counts_as_a_failed_document(record, failed):
    assert ocr_pilot.record_failed(record) is failed


# --- retrying what failed (audit M4) -------------------------------------------------------

def test_a_failed_summary_is_tried_again_and_stops_after_three_attempts(summaries, monkeypatch):
    src, out = summaries
    src.write_text(ocr_line("a", text="a") + ocr_line("b", text="b"))
    fake_model(monkeypatch, failing={"a"})
    for _night in range(4):
        run_main(gas)
    records = [json.loads(line) for line in out.read_text().splitlines()]
    tried = [r for r in records if r["tok"] == "a"]
    assert [r.get("attempts") for r in tried] == [1, 2, 3], "three tries, then left alone"
    assert len([r for r in records if r["tok"] == "b"]) == 1, "a good summary is never redone"


def test_a_summary_that_failed_once_is_replaced_when_the_model_answers(summaries, monkeypatch):
    src, out = summaries
    src.write_text(ocr_line("a", text="a"))
    fake_model(monkeypatch, failing={"a"})
    run_main(gas)
    fake_model(monkeypatch)
    assert run_main(gas) == 0
    last = json.loads(out.read_text().splitlines()[-1])
    assert last["summary"] == "A contract for road salt." and "attempts" not in last


def test_retries_are_capped_a_run():
    checkpoint = {str(i): {"error": "x"} for i in range(10)}
    checkpoint["9"]["attempts"] = 3
    failed = lambda r: "error" in r  # noqa: E731
    assert ocr_io.retry_tokens(list(checkpoint), checkpoint, failed, limit=4) == ["0", "1", "2", "3"]
    assert "9" not in ocr_io.retry_tokens(list(checkpoint), checkpoint, failed)


def test_a_server_without_the_model_stops_the_run_before_anything_is_written(summaries, monkeypatch):
    src, out = summaries
    src.write_text(ocr_line("a"))
    monkeypatch.setattr(gas, "model_pulled", lambda: False)
    assert run_main(gas) == 1
    assert not out.exists() or out.read_text() == ""


def test_the_scanned_list_streams_doc_text_and_keeps_the_newest_entry(tmp_path):
    """M6: three fields per document, not its text; a re-read document counts as it was last read."""
    path = tmp_path / "doc_text.jsonl"
    lines = [{"tok": "a", "data": {"status": "scanned", "doc": "A", "pages": 2}},
             {"tok": "b", "data": {"status": "text", "doc": "B", "pages": 1, "text": "x" * 100}},
             {"tok": "c", "data": {"status": "scanned", "doc": "C", "pages": 5}},
             {"tok": "a", "data": {"status": "text", "doc": "A", "pages": 2, "text": "read now"}}]
    path.write_text("".join(json.dumps(line) + "\n" for line in lines) + '{"tok": "d", "da')
    found = ocr_pilot.scanned_documents(str(path))
    assert list(found) == ["a", "b", "c"]
    assert [v for v in found.values() if v] == [("C", "c", 5)]


def test_extract_text_requeues_a_failed_document_under_its_own_number(monkeypatch, capsys):
    """The retry path looked the document number up by token in a dict keyed by number,
    so the first failed document it found raised KeyError: the 23 Dec 2026 night ran the
    Dec 6 code for the first time and extract_text exited 1 having done nothing."""
    import argparse
    targets = [("80-2-1555", "tokA"), ("80-2-1468", "tokB")]
    monkeypatch.setattr(extract_text, "load_targets", lambda group=None, entities=None: ("base", targets))
    monkeypatch.setattr(extract_text, "entity_filter", lambda which: None)
    monkeypatch.setattr(extract_text, "load_checkpoint",
                        lambda: {"tokA": {"status": "text"}, "tokB": {"status": "error", "detail": "timeout"}})
    args = argparse.Namespace(extras=False, group=None, entities="all", retry_errors=False,
                              retry_non_pdf=False, status=True)
    extract_text.run(args)
    assert capsys.readouterr().out.splitlines() == ["TOTAL=2", "DONE=1", "REMAINING=1"]


# --- gemma3:12b, the notice rule and --redo (23 Dec 2026) ----------------------------------

@pytest.mark.parametrize("text", ["Document Cancelled", "PO has been deleted.",
                                  "Document Cancelled\n\nDocument Cancelled\n",
                                  "  This purchase order was cancelled.  ", "CANCELLED DOCUMENT"])
def test_a_whole_text_notice_is_one(text):
    assert gas.is_notice(text)


@pytest.mark.parametrize("text", ["", "Document Cancelled\nVendor: ACME SUPPLY 1,200.00",
                                  "The contract for road salt was cancelled on 3/1/2026 and rebid.",
                                  "Purchase order for printing services"])
def test_anything_more_than_a_notice_is_not(text):
    assert not gas.is_notice(text)


def test_a_notice_is_recorded_unclear_without_asking_the_model(monkeypatch):
    def model(text):
        raise AssertionError("the model was called for a notice")
    monkeypatch.setattr(gas, "summarize", model)
    record = gas.summarize_one("t", "D-t", "PO has been deleted.")
    assert record["unclear"] is True and record["model"] == gas.NOTICE_RULE
    assert record["summary"] is None


def test_redo_asks_again_only_where_the_newest_answer_is_another_models(summaries, monkeypatch, capsys):
    src, out = summaries
    src.write_text("".join(ocr_line(t, text="text " + t) for t in ("old", "new", "rule", "gave_up", "fresh")))
    out.write_text("".join(json.dumps(r) + "\n" for r in (
        {"tok": "old", "doc": "D", "model": "llama3.1:8b-instruct-q4_K_M", "summary": "Llama."},
        {"tok": "new", "doc": "D", "model": gas.MODEL, "summary": "Gemma."},
        {"tok": "rule", "doc": "D", "model": gas.NOTICE_RULE, "unclear": True, "summary": None},
        {"tok": "gave_up", "doc": "D", "model": "llama3.1:8b-instruct-q4_K_M", "summary": "Llama."},
        {"tok": "gave_up", "doc": "D", "error": "timed out", "attempts": 3})))
    asked = []

    def model(text):
        asked.append(text)
        return "Gemma's sentence."
    monkeypatch.setattr(gas, "summarize", model)
    monkeypatch.setattr(sys, "argv", ["generate_ai_summaries.py", "--redo"])
    assert run_main(gas) == 0
    assert sorted(asked) == ["text fresh", "text old"]


def test_redo_status_says_how_many_the_rule_answers(summaries, monkeypatch, capsys):
    src, out = summaries
    src.write_text(ocr_line("a", text="Document Cancelled") + ocr_line("b", text="A real contract."))
    out.write_text("".join(json.dumps({"tok": t, "doc": "D", "model": "llama3.1:8b-instruct-q4_K_M",
                                       "summary": "Llama."}) + "\n" for t in ("a", "b")))
    monkeypatch.setattr(sys, "argv", ["generate_ai_summaries.py", "--redo", "--status"])
    assert run_main(gas) == 0
    assert "REDO_BY_RULE=1  REDO_BY_MODEL=1" in capsys.readouterr().out
