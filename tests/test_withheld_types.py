"""A document type the state stops listing is withheld, not ended.

From 2 Dec 2026 the state's search stopped returning Health & Human Services' Y3
documents (3,809 open-ended subawards) under any Status, while it went on listing the
agency's other types. refuse_flips refused the 68% disappearance, as it should, but the
refusal held the state dataset's night open, so every nightly run went red and the
dataset went unstamped for days. These pin that a wholly withheld type is held Active and
set aside (also when a few of it are listed again, 6 Dec), that the rest of the entity is still judged, and that the guards it sits
beside -- an empty answer, a partial disappearance -- are unchanged.
"""

import os
import sys

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TESTS)
sys.path.insert(0, os.path.join(os.path.dirname(TESTS), "scripts"))

import scrape  # noqa: E402
from test_status_flips import (CAMPUS, OTHER, listed, night, report, row,  # noqa: E402
                               stamped, status_of)


def typed_row(n, doc_type, entity=CAMPUS):
    r = row(n, entity)
    r[1] = doc_type
    return r


def typed_listed(n, doc_type, entity=CAMPUS):
    return {**listed(n, entity), "doc_type": doc_type}


def _u(n):
    return f"https://example.test/detail?D={n}"


# --- withheld_types itself -----------------------------------------------------

def test_a_type_gone_entirely_is_withheld():
    known = {_u(n) for n in range(30)} | {_u(n) for n in range(100, 120)}
    types = {**{_u(n): "Y3" for n in range(30)}, **{_u(n): "O4" for n in range(100, 120)}}
    seen = {_u(n) for n in range(100, 120)}
    assert scrape.withheld_types(known, seen, types) == {"Y3": {_u(n) for n in range(30)}}


def test_a_type_all_but_gone_is_withheld_and_its_listed_records_judged():
    """6 Dec 2026: the search listed 8 of HHS's 3,812 Y3 records and hid the rest."""
    known = {_u(n) for n in range(40)} | {_u(n) for n in range(100, 120)}
    types = {**{_u(n): "Y3" for n in range(40)}, **{_u(n): "O4" for n in range(100, 120)}}
    seen = {_u(0)} | {_u(n) for n in range(100, 120)}
    assert scrape.withheld_types(known, seen, types) == {"Y3": {_u(n) for n in range(1, 40)}}


def test_a_type_mostly_but_not_nearly_all_gone_is_not_withheld():
    known = {_u(n) for n in range(20)} | {_u(100)}
    types = {**{_u(n): "Y3" for n in range(20)}, _u(100): "O4"}
    seen = {_u(0), _u(1), _u(100)}       # 18 of 20 gone: 90%
    assert scrape.withheld_types(known, seen, types) == {}


def test_a_listing_cut_short_withholds_nothing():
    """Every type loses records alike: the rest is not intact, so it is an outage."""
    known = {_u(n) for n in range(40)} | {_u(n) for n in range(100, 120)}
    types = {**{_u(n): "Y3" for n in range(40)}, **{_u(n): "O4" for n in range(100, 120)}}
    seen = {_u(n) for n in range(100, 115)}       # 5 of 20 O4 gone too: 25%
    assert scrape.withheld_types(known, seen, types) == {}


def test_a_small_type_gone_is_left_to_the_usual_judgment():
    known = {_u(n) for n in range(19)} | {_u(100)}
    types = {**{_u(n): "Y3" for n in range(19)}, _u(100): "O4"}
    assert scrape.withheld_types(known, {_u(100)}, types) == {}


def test_an_entity_listing_only_a_remnant_of_its_one_type_is_not_withheld():
    """Nothing of another type listed: that is the state answering all but empty."""
    known = {_u(n) for n in range(30)}
    types = {_u(n): "Y3" for n in range(30)}
    assert scrape.withheld_types(known, {_u(0)}, types) == {}


def test_an_empty_answer_withholds_nothing():
    """That is the state answering empty, which refuse_flips refuses."""
    known = {_u(n) for n in range(30)}
    types = {_u(n): "Y3" for n in range(30)}
    assert scrape.withheld_types(known, set(), types) == {}


# --- whole nights ----------------------------------------------------------------

def test_a_withheld_type_is_held_active_and_the_night_finishes(monkeypatch, tmp_path, capsys):
    """The Dec 2026 shape: most of the entity is one type, and all of it stops being listed."""
    rows = ([typed_row(n, "Y3") for n in range(30)] + [typed_row(n, "O4") for n in range(100, 120)]
            + [typed_row(200, "O4", OTHER)])
    search = {CAMPUS: [typed_listed(n, "O4") for n in range(100, 119)],      # one O4 really ended
              OTHER: [typed_listed(200, "O4", OTHER)]}
    out = night(monkeypatch, tmp_path, rows, search)

    assert all(status_of(out, n) == ["Active"] for n in range(30))
    assert status_of(out, 119) == ["Expired"]
    assert stamped(tmp_path)
    [entry] = report(tmp_path)
    assert entry["complete"] is True
    counts = entry["entities"][CAMPUS]
    assert counts["withheld"] == 30
    assert counts["previously_active"] == 20 and counts["flipped_to_expired"] == 1
    assert "stopped listing a document type" in capsys.readouterr().out


def test_a_partly_withheld_type_lets_the_night_finish(monkeypatch, tmp_path):
    """The 6 Dec 2026 shape: a few of the type are listed again, the rest still hidden."""
    rows = ([typed_row(n, "Y3") for n in range(40)] + [typed_row(n, "O4") for n in range(100, 120)]
            + [typed_row(200, "O4", OTHER)])
    search = {CAMPUS: [typed_listed(0, "Y3")] + [typed_listed(n, "O4") for n in range(100, 120)],
              OTHER: [typed_listed(200, "O4", OTHER)]}
    out = night(monkeypatch, tmp_path, rows, search)

    assert all(status_of(out, n) == ["Active"] for n in range(40))
    assert stamped(tmp_path)
    [entry] = report(tmp_path)
    assert entry["entities"][CAMPUS]["withheld"] == 39


def test_the_rest_of_a_withholding_entity_is_still_guarded(monkeypatch, tmp_path):
    """Setting the type aside must not let the others' wholesale disappearance through."""
    rows = ([typed_row(n, "Y3") for n in range(30)] + [typed_row(n, "O4") for n in range(100, 130)]
            + [typed_row(200, "O4", OTHER)])
    search = {CAMPUS: [typed_listed(n, "O4") for n in range(100, 105)],      # 25 of 30 O4 gone
              OTHER: [typed_listed(200, "O4", OTHER)]}
    out = night(monkeypatch, tmp_path, rows, search)

    assert all(status_of(out, n) == ["Active"] for n in range(100, 130))
    assert not stamped(tmp_path)


def test_an_entity_answering_empty_is_still_refused(monkeypatch, tmp_path):
    rows = [typed_row(n, "Y3") for n in range(30)] + [typed_row(200, "O4", OTHER)]
    out = night(monkeypatch, tmp_path, rows, {OTHER: [typed_listed(200, "O4", OTHER)]})

    assert all(status_of(out, n) == ["Active"] for n in range(30))
    assert not stamped(tmp_path)
