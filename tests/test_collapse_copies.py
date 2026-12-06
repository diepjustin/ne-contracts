"""collapse_copies.py drops from a CSV exactly the rows the build leaves out (audit S2)."""

import csv
import os
import sys

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)

import collapse_copies  # noqa: E402
import scrape  # noqa: E402

DETAIL = "https://statecontracts.nebraska.gov/Search/SearchDocuments?A=a&D=d&DN={dn}&N=n&DT=t&V={v}"


def row(doc, status, amount, dn, v="v1", vendor="ACME", begin="08/13/2026"):
    return [doc, "OP", "027", "Roads, Department of", vendor, amount, begin, "01/01/2099", status,
            DETAIL.format(dn=dn, v=v), ""]


def write(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([scrape.CSV_HEADER] + rows)


def read(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.reader(f))[1:]


def test_superseded_copies_go_and_everything_else_stays(tmp_path):
    path = str(tmp_path / "state_agencies.csv")
    rows = [
        row("1", "Expired", "$10.00", "a"), row("1", "Active", "$12.00", "a"),     # stale twin
        row("2", "Expired", "$5.00", "b"), row("2", "Expired", "$6.00", "b"),      # two Expired copies
        row("3", "Expired", "$7.00", "c", v="old", vendor="ST MARYS"),
        row("3", "Active", "$7.00", "c", v="new", vendor="CHI HEALTH"),            # renamed
        row("4", "Expired", "$9.00", "d", v="x", begin="01/01/2025"),
        row("4", "Active", "$8.00", "d", v="y"),                                    # reused key, kept
        row("5", "Active", "$1.00", "e"),
    ]
    write(path, rows)

    assert collapse_copies.collapse(path) == (6, 3, 22.0)
    assert read(path) == rows, "a dry run changes nothing"
    collapse_copies.collapse(path, write=True)
    assert read(path) == [rows[1], rows[3], rows[5], rows[6], rows[7], rows[8]]
    assert collapse_copies.collapse(path) == (6, 0, 0.0), "and a second run finds nothing"
