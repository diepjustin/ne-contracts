"""build_site.load_ai_summaries: what an AI-summary asset may contain, and what stops the build.

The asset is cut from ai_summaries.jsonl, which a launchd job appends to, so it
can be taken mid-write: a torn last line is expected, as it is for every other
log in the pipeline. Until now the loader did json.loads on every line, so a
blank line or a torn tail raised a bare JSONDecodeError and stopped the nightly
site build. A summary from a model this build does not list failed even later,
in verify_ai_summaries, with "text and source disagree" - a message that names
neither the model nor AI_MODELS. None of it was tested; there was no test of
this loader at all.

These pin the tolerance and its limit: a torn final line is ignored, corruption
with more lines after it is not, and a model nobody listed stops the build with
a message that says which model and what to do.
"""

import json
import os
import sys

import pytest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)

import build_site  # noqa: E402
import ne_format  # noqa: E402

MODEL = build_site.AI_MODELS[1]
TOKENS = ["tokA", "tokB", "tokC"]


@pytest.fixture(autouse=True)
def no_document_lists(monkeypatch):
    """Every row publishes one document, unless a test says otherwise.

    load_ai_summaries asks document_positions, which reads ROOT/data/documents.jsonl --
    whatever a local checkout happens to hold, possibly 100+ MB. These tests are
    about the file format, not that join.
    """
    monkeypatch.setattr(build_site, "document_positions",
                        lambda tokens: {t: (i, 0, True) for i, t in enumerate(tokens) if t})


def rec(tok, model=MODEL, summary="A purchase order for supplies.", **extra):
    out = {"tok": tok, "doc": "D", "model": model, "seconds": 1.0, "unclear": False, "summary": summary}
    out.update(extra)
    return out


def load(monkeypatch, tmp_path, lines):
    """Run load_ai_summaries over `lines` (written as given, newline-joined)."""
    path = tmp_path / "ai_summaries.jsonl"
    path.write_text("\n".join(lines), encoding="utf-8")
    monkeypatch.setattr(build_site, "AI_SUMMARIES_JSONL", str(path))
    return build_site.load_ai_summaries(TOKENS)


def j(record):
    return json.dumps(record)


def test_known_model_rows_are_joined_by_token(monkeypatch, tmp_path):
    summaries, sources, documents = load(monkeypatch, tmp_path, [j(rec("tokA")), j(rec("tokC", summary="Second."))])
    assert summaries == {0: b"A purchase order for supplies.", 2: b"Second."}
    assert sources == {0: 1, 2: 1}


def test_blank_lines_are_ignored_wherever_they_fall(monkeypatch, tmp_path):
    summaries, _, _ = load(monkeypatch, tmp_path, ["", j(rec("tokA")), "   ", j(rec("tokB")), "", ""])
    assert set(summaries) == {0, 1}


def test_a_torn_final_line_is_ignored_and_the_rest_load(monkeypatch, tmp_path, capsys):
    torn = j(rec("tokB"))[:30]
    summaries, _, _ = load(monkeypatch, tmp_path, [j(rec("tokA")), torn])
    assert set(summaries) == {0}
    assert "ends mid-write; ignoring its last line (line 2)" in capsys.readouterr().out


def test_a_torn_line_followed_by_a_blank_one_is_still_the_last_line(monkeypatch, tmp_path):
    summaries, _, _ = load(monkeypatch, tmp_path, [j(rec("tokA")), j(rec("tokB"))[:30], "", ""])
    assert set(summaries) == {0}


def jx(record):
    """As generate_ai_summaries writes a line: json.dumps with non-ASCII left raw."""
    return json.dumps(record, ensure_ascii=False)


def load_bytes(monkeypatch, tmp_path, data):
    path = tmp_path / "ai_summaries.jsonl"
    path.write_bytes(data)
    monkeypatch.setattr(build_site, "AI_SUMMARIES_JSONL", str(path))
    return build_site.load_ai_summaries(TOKENS)


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\u0085"], ids=["U+2028", "U+2029", "U+0085"])
def test_a_summary_holding_a_unicode_line_break_is_one_record_not_two(monkeypatch, tmp_path, separator):
    """json.dumps(ensure_ascii=False) leaves these raw inside a string, and str.splitlines() treats
    each as the end of a line: it cut a valid record in two and stopped the build for a good file."""
    text = f"A roofing{separator}contract."
    line = jx(rec("tokA", summary=text))
    assert separator in line
    summaries, _, _ = load(monkeypatch, tmp_path, [line, jx(rec("tokB"))])
    assert summaries[0] == text.encode("utf-8") and set(summaries) == {0, 1}


def test_a_file_cut_inside_a_multibyte_character_ends_in_a_torn_line_like_any_other(monkeypatch, tmp_path, capsys):
    full = jx(rec("tokB", summary="Caf\u00e9 contract")).encode("utf-8")
    torn = full[:full.index("\u00e9".encode("utf-8")) + 1]           # the first byte of the e-acute, no more
    summaries, _, _ = load_bytes(monkeypatch, tmp_path, (jx(rec("tokA")) + "\n").encode("utf-8") + torn)
    assert set(summaries) == {0}
    assert "ends mid-write; ignoring its last line (line 2)" in capsys.readouterr().out


def test_bytes_that_are_not_utf8_before_more_lines_stop_the_build_not_become_replacement_characters(monkeypatch, tmp_path):
    data = (jx(rec("tokA")) + "\n").encode("utf-8") + b'{"tok": "tokB", "summary": "caf\xe9"}\n' \
        + (jx(rec("tokC")) + "\n").encode("utf-8")
    with pytest.raises(SystemExit) as stopped:
        load_bytes(monkeypatch, tmp_path, data)
    assert "line 2" in str(stopped.value) and "not UTF-8" in str(stopped.value)


def test_crlf_line_endings_and_a_bare_final_record_load(monkeypatch, tmp_path):
    data = (jx(rec("tokA")) + "\r\n" + jx(rec("tokB"))).encode("utf-8")
    assert set(load_bytes(monkeypatch, tmp_path, data)[0]) == {0, 1}


def test_an_empty_file_loads_nothing(monkeypatch, tmp_path):
    assert load_bytes(monkeypatch, tmp_path, b"") == ({}, {}, {})
    assert load_bytes(monkeypatch, tmp_path, b"\n\n  \n") == ({}, {}, {})


def test_corruption_with_more_lines_after_it_stops_the_build(monkeypatch, tmp_path):
    """Skipping it would publish whatever follows a line nobody can vouch for."""
    with pytest.raises(SystemExit) as stopped:
        load(monkeypatch, tmp_path, [j(rec("tokA")), "{not json}", j(rec("tokB"))])
    message = str(stopped.value)
    assert "line 2" in message and "cannot be trusted" in message


def test_a_model_the_build_does_not_list_stops_it_naming_the_cause(monkeypatch, tmp_path):
    with pytest.raises(SystemExit) as stopped:
        load(monkeypatch, tmp_path, [j(rec("tokA")), j(rec("tokB", model="llama3.3:70b")),
                                     j(rec("tokC", model="llama3.3:70b"))])
    message = str(stopped.value)
    assert "'llama3.3:70b' (2 rows)" in message
    assert "AI_MODELS" in message and "append only" in message


def test_a_summary_with_no_model_stops_the_build_too(monkeypatch, tmp_path):
    with pytest.raises(SystemExit) as stopped:
        load(monkeypatch, tmp_path, [j(rec("tokA", model=None))])
    assert "(missing)" in str(stopped.value)


def test_an_unlisted_model_on_a_token_this_build_does_not_carry_is_harmless(monkeypatch, tmp_path):
    """Only rows that would be published can disagree with aisrc.bin."""
    summaries, _, _ = load(monkeypatch, tmp_path, [j(rec("tokA")), j(rec("tokZ", model="llama3.3:70b"))])
    assert set(summaries) == {0}


def test_unclear_and_empty_summaries_are_skipped_not_judged(monkeypatch, tmp_path, capsys):
    summaries, _, _ = load(monkeypatch, tmp_path, [
        j(rec("tokA")),
        j(rec("tokB", model="llama3.3:70b", summary=None, unclear=True)),
        j({"tok": "tokC", "doc": "D", "error": "timed out"}),
        j({"error": "worker crashed: boom"}),            # no token at all
    ])
    assert set(summaries) == {0}
    assert "3 skipped (unclear or empty)" in capsys.readouterr().out


def test_a_missing_file_builds_without_summaries(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(build_site, "AI_SUMMARIES_JSONL", str(tmp_path / "none.jsonl"))
    assert build_site.load_ai_summaries(TOKENS) == ({}, {}, {})
    assert "building without AI summaries" in capsys.readouterr().out


def test_what_it_loads_survives_the_writer_and_the_verifier(monkeypatch, tmp_path):
    """The path the nightly takes after loading: write the blocks, read them back,
    check the text and the source byte agree on every row."""
    summaries, sources, documents = load(monkeypatch, tmp_path, [j(rec("tokA")), "", j(rec("tokC", summary="Second."))])
    out = tmp_path / "out"
    out.mkdir()
    meta = {}
    build_site.write_ai_files(str(out), summaries, sources, documents, len(TOKENS), meta)
    build_site.verify_ai_summaries(str(out), summaries, len(TOKENS), documents)
    assert meta["aiFormatVersion"] == ne_format.AI_FORMAT_VERSION
    assert set(meta["digests"]) == {ne_format.AI_SRC, ne_format.AI_DOC}


# --- the Dec 2026 redo: the newest answer for a token is the one published ------------

def test_a_newer_summary_of_the_same_document_replaces_the_older(monkeypatch, tmp_path):
    summaries, sources, _ = load(monkeypatch, tmp_path, [
        j(rec("tokA", summary="Llama's.")), j(rec("tokA", model="gemma3:12b", summary="Gemma's."))])
    assert summaries == {0: b"Gemma's."}
    assert sources == {0: build_site.AI_MODELS.index("gemma3:12b")}


def test_a_newer_unclear_answer_withdraws_the_older_summary(monkeypatch, tmp_path):
    """The notice rule and Gemma both append over Llama. Before, an unclear line was
    skipped and the older summary of a cancelled notice stayed on the page."""
    summaries, _, _ = load(monkeypatch, tmp_path, [
        j(rec("tokA", summary="A cancelled purchase order for supplies.")),
        j(rec("tokA", model="rule:notice", summary=None, unclear=True))])
    assert summaries == {}


def test_a_newer_error_never_hides_a_summary(monkeypatch, tmp_path):
    summaries, _, _ = load(monkeypatch, tmp_path, [
        j(rec("tokA", summary="Kept.")), j({"tok": "tokA", "doc": "D", "error": "timed out"})])
    assert summaries == {0: b"Kept."}
