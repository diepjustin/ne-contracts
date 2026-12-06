"""A document type the state stops listing is withheld, not ended.

From 2 Dec 2026 the state's search stopped returning nearly all of Health & Human
Services' Y3 documents (on 6 Dec it listed 22 of the 3,812 open-ended subawards the CSV
held), while it went on listing the agency's other types. refuse_flips refused the 68%
disappearance, as it should, but the refusal held the state dataset's night open, so every
nightly run went red and the dataset went unstamped for days. These pin that a withheld
type is held Active and set aside, that a few of it still listed do not stop that (the
first version required every one gone, and the 22 kept it from ever applying), that the
rest of the entity is still judged, and that the guards it sits beside -- an empty answer,
a listing cut short -- are unchanged."""

import os
import sys

import pytest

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

def _entity(y3, o4):
    """`y3` Y3 records (D=0..) and `o4` O4 records (D=100..): known URLs and their types."""
    known = {_u(n) for n in range(y3)} | {_u(n) for n in range(100, 100 + o4)}
    types = {**{_u(n): "Y3" for n in range(y3)}, **{_u(n): "O4" for n in range(100, 100 + o4)}}
    return known, types


def test_a_type_gone_entirely_is_withheld():
    known, types = _entity(30, 30)
    seen = {_u(n) for n in range(100, 130)}
    assert scrape.withheld_types(known, seen, types) == {"Y3": {_u(n) for n in range(30)}}


def test_a_type_mostly_gone_is_withheld_and_its_listed_records_are_not():
    """The 6 Dec 2026 shape: 22 of 3,812 Y3 still listed, which the first version missed."""
    known, types = _entity(40, 30)
    seen = {_u(0), _u(1)} | {_u(n) for n in range(100, 130)}
    assert scrape.withheld_types(known, seen, types) == {"Y3": {_u(n) for n in range(2, 40)}}


def test_half_or_less_of_a_type_gone_is_left_to_the_usual_judgment():
    known, types = _entity(40, 30)
    seen = {_u(n) for n in range(20)} | {_u(n) for n in range(100, 130)}
    assert scrape.withheld_types(known, seen, types) == {}


def test_a_small_type_gone_is_left_to_the_usual_judgment():
    known, types = _entity(19, 30)
    assert scrape.withheld_types(known, {_u(n) for n in range(100, 130)}, types) == {}


def test_nothing_is_withheld_unless_the_other_types_are_intact():
    """A listing cut short loses every type alike: that is an outage, refused as before."""
    known, types = _entity(40, 30)
    seen = {_u(n) for n in range(100, 126)}                    # 4 of 30 O4 gone too: over a tenth
    assert scrape.withheld_types(known, seen, types) == {}
    seen = {_u(n) for n in range(100, 127)}                    # 3 of 30: still intact
    assert set(scrape.withheld_types(known, seen, types)) == {"Y3"}


def test_nothing_is_withheld_without_enough_other_records_to_stand_on():
    known, types = _entity(40, 19)
    assert scrape.withheld_types(known, {_u(n) for n in range(100, 119)}, types) == {}


def test_an_empty_answer_withholds_nothing():
    """That is the state answering empty, which refuse_flips refuses."""
    known, types = _entity(30, 30)
    assert scrape.withheld_types(known, set(), types) == {}


# --- whole nights ----------------------------------------------------------------

@pytest.mark.parametrize("still_listed", [0, 2])
def test_a_withheld_type_is_held_active_and_the_night_finishes(monkeypatch, tmp_path, capsys,
                                                               still_listed):
    """The Dec 2026 shape: most of the entity is one type, and all or nearly all of it stops
    being listed."""
    rows = ([typed_row(n, "Y3") for n in range(30)] + [typed_row(n, "O4") for n in range(100, 125)]
            + [typed_row(200, "O4", OTHER)])
    search = {CAMPUS: [typed_listed(n, "Y3") for n in range(still_listed)]
              + [typed_listed(n, "O4") for n in range(100, 124)],      # one O4 really ended
              OTHER: [typed_listed(200, "O4", OTHER)]}
    out = night(monkeypatch, tmp_path, rows, search)

    assert all(status_of(out, n) == ["Active"] for n in range(30))
    assert status_of(out, 124) == ["Expired"]
    assert stamped(tmp_path)
    [entry] = report(tmp_path)
    assert entry["complete"] is True
    counts = entry["entities"][CAMPUS]
    assert counts["withheld"] == 30 - still_listed
    assert counts["previously_active"] == 25 + still_listed
    assert counts["flipped_to_expired"] == 1
    assert "stopped listing a document type" in capsys.readouterr().out


def test_the_rest_of_a_withholding_entity_is_still_guarded(monkeypatch, tmp_path):
    """Setting the type aside must not let the others' wholesale disappearance through."""
    rows = ([typed_row(n, "Y3") for n in range(30)] + [typed_row(n, "O4") for n in range(100, 130)]
            + [typed_row(200, "O4", OTHER)])
    search = {CAMPUS: [typed_listed(n, "O4") for n in range(100, 105)],      # 25 of 30 O4 gone too
              OTHER: [typed_listed(200, "O4", OTHER)]}
    out = night(monkeypatch, tmp_path, rows, search)

    assert all(status_of(out, n) == ["Active"] for n in range(100, 130))
    assert not stamped(tmp_path)


def test_an_entity_answering_empty_is_still_refused(monkeypatch, tmp_path):
    rows = [typed_row(n, "Y3") for n in range(30)] + [typed_row(200, "O4", OTHER)]
    out = night(monkeypatch, tmp_path, rows, {OTHER: [typed_listed(200, "O4", OTHER)]})

    assert all(status_of(out, n) == ["Active"] for n in range(30))
    assert not stamped(tmp_path)
