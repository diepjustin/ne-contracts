"""The description parsers, against the document shapes that actually occur.

Every fixture here is trimmed from a real document. That matters: both bugs
this file exists to prevent came from assuming one layout when the state uses
two, and neither would have been caught by a fixture invented from the code.

What these parsers emit is published verbatim as the state's own words, so a
wrong extraction is not a formatting problem -- it is putting one contract's
description next to another contract's money.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import extract_scope  # noqa: E402


# --- University cover sheet -------------------------------------------------

# The Procure-to-Pay page. The label wraps across lines in the extracted text,
# which is why the pattern matches on its tail rather than the whole phrase.
COVER_SHEET = """
University of Nebraska Contract Summary

CONTRACTOR/COMPANY INFORMATION
Supplier DVSPORT INC Contact Kenneth Brown

CONTRACT DESCRIPTION/INFORMATION
Contract Summary
(brief description
and/  or event  name)
Coaches Replay system to be used by MBB.
Contract Document Document Amt Total Amt Start Date  End Date Notes
Master Agreement $4,500.00 $4,500.00 10/01/2025 9/30/2026
"""

# The second layout. It closes the field with different labels entirely, and
# matching only the first set ran the capture past the end of the field and on
# through the dates and dollar amounts -- one description came back 19,405
# characters long.
COVER_SHEET_SECOND_LAYOUT = """
University of Nebraska Contract Summary
Contract Summary
(brief description
and/  or event  name)
Amendment to renew January titles for another 2-years.
Purchase Category Office, Shipping & Other Total Amount of Spend $145,141 USD
Start Date 1/1/2025 12:00 AM End Date 12/31/2026 11:59 PM BID INFORMATION
"""


def test_cover_sheet_description():
    assert extract_scope.from_cover_sheet(COVER_SHEET) == \
        "Coaches Replay system to be used by MBB."


def test_second_cover_sheet_layout_stops_at_its_own_labels():
    got = extract_scope.from_cover_sheet(COVER_SHEET_SECOND_LAYOUT)
    assert got == "Amendment to renew January titles for another 2-years."
    # The regression: the capture must not swallow the fields below it.
    assert "Purchase Category" not in got
    assert "145,141" not in got


def test_no_cover_sheet_returns_none():
    assert extract_scope.from_cover_sheet("just some contract text") is None


def test_cover_sheet_present_but_empty_returns_none():
    empty = COVER_SHEET.replace("Coaches Replay system to be used by MBB.", "")
    assert extract_scope.from_cover_sheet(empty) is None


# --- University purchase orders ---------------------------------------------

# Zero-padded line number, whole quantity, alphabetic unit, two-decimal money.
# This fixture is flattened onto one line, which is the collapsed-text-layer
# case; "Keyboar" is where the 40-character column wrapped, and on a document
# that kept its line breaks the rest of the word is on the next line. See
# test_a_wrapped_description_is_read_to_its_end.
UNIVERSITY_PO = (
    "Your ref.:ARIBA_P2P "
    "001 6 EA 1/4 in. Square Head and Solid Domestic B 3.53 21.18 "
    "002 3 PKG Logitech MK540 Advanced Wireless Keyboar 14.97 44.91 "
)


def test_university_line_items():
    assert extract_scope.from_line_items(UNIVERSITY_PO) == [
        "1/4 in. Square Head and Solid Domestic B",
        "Logitech MK540 Advanced Wireless Keyboar",
    ]


def test_repeated_identical_items_appear_once():
    doubled = UNIVERSITY_PO + "003 6 EA 1/4 in. Square Head and Solid Domestic B 3.53 21.18 "
    assert extract_scope.from_line_items(doubled).count(
        "1/4 in. Square Head and Solid Domestic B") == 1


# --- State agency purchase orders -------------------------------------------

# A different form entirely: plain line number, four-decimal quantity and unit
# price, a unit that is often "$", and no width limit -- so a long description
# resumes *after* the money columns and the text between one row and the next
# belongs to the row before it.
STATE_PO = """State of Nebraska Purchase Order
Line Description Quantity
Unit of
Measure
Unit
Price
Extended
Price
1 LABOR FOR BUILDING 14'X20' 5,000.0000 $ 1.0000 5,000.00
STORAGE GARAGE

Total Order 5,000.00
"""

STATE_PO_MULTI = """State of Nebraska Purchase Order
Line Description Quantity
1 20X30 MOUNTED ARCHIVAL PRINTS 31.0000 EA 215.0000 6,665.00

2 MOUNTING HANGING HARDWARE 31.0000 EA 10.0000 310.00

Total Order 6,975.00
"""


def test_state_wrapped_description_is_reattached():
    assert extract_scope.from_line_items(STATE_PO) == [
        "LABOR FOR BUILDING 14'X20' STORAGE GARAGE"
    ]


def test_state_multiple_items():
    assert extract_scope.from_line_items(STATE_PO_MULTI) == [
        "20X30 MOUNTED ARCHIVAL PRINTS",
        "MOUNTING HANGING HARDWARE",
    ]


def test_state_descriptions_are_not_capped_at_forty():
    """Unlike the University form, the state's column has no width limit."""
    long_item = "A VERY LONG DESCRIPTION THAT KEEPS GOING WELL PAST FORTY CHARACTERS"
    text = ("State of Nebraska Purchase Order Line Description Quantity "
            f"1 {long_item} 1.0000 EA 5.0000 5.00 Total Order 5.00")
    assert extract_scope.from_line_items(text) == [long_item]


def test_the_state_header_decides_the_form_when_both_patterns_could_fire():
    """A document carrying both must not be parsed twice or by the wrong rule.

    This test previously asserted the opposite -- that the University pattern
    wins -- which was only ever a description of the order the two parsers
    happened to run in. It became wrong the moment the University unit-price
    column was widened to four decimals, because its row pattern then started
    matching lines inside state grocery orders and swallowing them.

    Measured over 1,025 real state documents, the state's table header never
    co-occurs with a University row, so no real document is ambiguous. Where a
    pattern fires spuriously, the header is the authority.
    """
    assert extract_scope.from_line_items(UNIVERSITY_PO + STATE_PO) == \
        extract_scope.from_line_items(STATE_PO)


# --- collapsed layouts ------------------------------------------------------

def test_collapsed_columns_do_not_produce_one_giant_item():
    """Some documents have a text layer whose column structure has fallen apart:
    every description runs together and every number lands at the end. An
    unbounded capture spanned hundreds of characters of that and called it one
    line item."""
    wreckage = ("State of Nebraska Purchase Order Line Description "
                + "ESU 7 FULLERTON HS NON RECURRING COST 40 TO 200 " * 12
                + "1.0000 EA 1.0000 1.00 Total Order 1.00")
    for item in extract_scope.from_line_items(wreckage):
        assert len(item) <= 120, f"unbounded capture: {len(item)} chars"


# --- precedence and the whole-document entry point --------------------------

def test_cover_sheet_beats_line_items():
    """A contract with a purchase order attached carries both. The sentence a
    person wrote beats a list of part numbers."""
    source, description, items = extract_scope.describe(COVER_SHEET + UNIVERSITY_PO)
    assert source == "cover_sheet"
    assert description == "Coaches Replay system to be used by MBB."
    assert items == []


def test_describe_returns_none_when_nothing_matches():
    assert extract_scope.describe("UNIVERSITY OF NEBRASKA-LINCOLN STANDARD AGREEMENT") is None


# --- the append-only log ----------------------------------------------------

def test_only_the_newest_entry_per_document_is_used(tmp_path):
    """doc_text.jsonl is append-only, so a document re-fetched after a fix
    appears twice and only the last entry counts -- the rule its own loader
    already applies. Reading straight through described 24 documents twice,
    from two different versions of their text."""
    path = tmp_path / "doc_text.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        for text in ("old text", "new text"):
            f.write(json.dumps({"tok": "SAME", "data": {"status": "text", "text": text}}) + "\n")
        f.write(json.dumps({"tok": "OTHER", "data": {"status": "text", "text": "x"}}) + "\n")

    current = extract_scope.current_lines(str(path))
    assert current == {1, 2}, "line 0 is superseded by line 1"


def write_doc_text(path, entries, torn_tail=None):
    with open(path, "w", encoding="utf-8") as f:
        for tok, text in entries:
            f.write(json.dumps({"tok": tok, "data": {"status": "text", "doc": "D-" + tok,
                                                      "text": text}}) + "\n")
        if torn_tail is not None:
            f.write(torn_tail)


def run_main(monkeypatch, doc_text, out):
    monkeypatch.setattr(extract_scope, "IN_JSONL", str(doc_text))
    monkeypatch.setattr(sys, "argv", ["extract_scope.py", "--out", str(out)])
    extract_scope.main()


def test_a_torn_last_line_of_the_text_log_is_ignored(tmp_path, monkeypatch):
    """extract_text.py killed mid-write leaves one; it used to stop this script."""
    doc_text, out = tmp_path / "doc_text.jsonl", tmp_path / "scope.jsonl"
    write_doc_text(doc_text, [("A", COVER_SHEET)], torn_tail='{"tok": "B", "data": {"sta')
    run_main(monkeypatch, doc_text, out)
    records = [json.loads(line) for line in out.read_text().splitlines()]
    assert [r["tok"] for r in records] == ["A"]


def test_output_is_swapped_in_whole_and_leaves_no_temporary(tmp_path, monkeypatch):
    doc_text, out = tmp_path / "doc_text.jsonl", tmp_path / "scope.jsonl"
    out.write_text("previous run\n")
    write_doc_text(doc_text, [("A", COVER_SHEET)])
    run_main(monkeypatch, doc_text, out)
    assert json.loads(out.read_text())["tok"] == "A"
    assert sorted(os.listdir(tmp_path)) == ["doc_text.jsonl", "scope.jsonl"]


def test_a_failed_run_leaves_the_previous_output_untouched(tmp_path, monkeypatch):
    doc_text, out = tmp_path / "doc_text.jsonl", tmp_path / "scope.jsonl"
    out.write_text("previous run\n")
    write_doc_text(doc_text, [("A", COVER_SHEET)])

    def boom(*args, **kwargs):
        raise RuntimeError("killed")
    monkeypatch.setattr(extract_scope.json, "dumps", boom)
    with pytest.raises(RuntimeError):
        run_main(monkeypatch, doc_text, out)
    assert out.read_text() == "previous run\n"
    assert sorted(os.listdir(tmp_path)) == ["doc_text.jsonl", "scope.jsonl"]


# --- the University's wrapped description column ----------------------------

# Trimmed from document 4740007268, a $15,027,565.88 Hausmann Construction PO.
# Reported by a reader who checked it against the source: the site showed
# "GENERAL CONSTRUCTION SERVICES FOR" and stopped.
DEVANEY = """FAX TO 402-438-3235, ATTN: JOEY HAUSMANN
001          1 PU  GENERAL CONSTRUCTION SERVICES FOR 15,027,565.88 15,027,565.88
REMODEL OF BOB DEVANTEY SPORTS CENTER
PER UNL INVITATION TO BID
909353-12.
"""

# Trimmed from a Schemmer Associates PO. Nothing here continues the
# description: pdf extraction emits page blocks in its own order, so the
# vendor address block and then the table header land directly under the row.
FURNITURE_FOLLOWS = """Your ref.:ARIBA_P2P
001          1 PU  Per NTP dated  SOW: UNL Eastern Nebraska  83,150.00 83,150.00
Your material number: NA
Vendor: 108180
SCHEMMER ASSOC INC
1044 N 115 ST STE 300
OMAHA NE  68154
"""


def test_a_wrapped_description_is_read_to_its_end():
    """The column is 40 characters wide and the text wraps inside it rather
    than being cut, so reading only the line carrying the money columns
    truncated 93% of University items. The state's spelling of Devaney is
    theirs and is kept."""
    items = extract_scope.from_line_items(DEVANEY)
    assert items == ["GENERAL CONSTRUCTION SERVICES FOR REMODEL OF BOB DEVANTEY "
                     "SPORTS CENTER PER UNL INVITATION TO BID 909353-12."]


def test_page_furniture_does_not_become_part_of_the_description():
    """The line after the row is not automatically a continuation. Appending
    blindly here would put a vendor's postal address inside the description of
    what the university bought."""
    items = extract_scope.from_line_items(FURNITURE_FOLLOWS)
    assert items == ["Per NTP dated SOW: UNL Eastern Nebraska"]
    assert "OMAHA" not in items[0] and "SCHEMMER" not in items[0]


def test_the_next_row_ends_the_previous_description():
    text = ("001          1 PU  FIRST ITEM DESCRIPTION 1,000.00 1,000.00\n"
            "CONTINUES HERE\n"
            "002          2 EA  SECOND ITEM 2,000.00 4,000.00\n")
    assert extract_scope.from_line_items(text) == [
        "FIRST ITEM DESCRIPTION CONTINUES HERE", "SECOND ITEM"]


def test_a_collapsed_text_layer_still_falls_back_to_the_flat_pattern():
    """A few documents extract with their line breaks gone, so nothing anchors
    to a line end. Those must not silently yield nothing."""
    collapsed = ("Line Description 001 1 PU  SOME COLLAPSED ITEM 500.00 500.00 "
                 "002 1 PU  ANOTHER ITEM 600.00 600.00")
    items = extract_scope.from_line_items(collapsed)
    assert "SOME COLLAPSED ITEM" in items


def test_the_continuation_cap_is_insurance_and_should_not_be_doing_the_cutting():
    """At 12 lines the cap decided where a quarter of descriptions ended, which
    is the parser choosing the boundary rather than the document. Measured at
    25 it never binds. This asserts the property, not the number."""
    assert extract_scope.MAX_CONTINUATION_LINES >= 25


# --- the state agency form's wrapped tail -----------------------------------

def _state(rows):
    return "Line Description " + rows


def test_a_numeric_continuation_is_no_longer_thrown_away():
    """The old rule dropped any tail containing a digit, which lost 892 of
    1,367 tails. Half of what people type into a description has a number in
    it: sizes, percentages, container counts."""
    text = _state("1 MILK, CHOCOLATE 1.0000 EA 0.4200 0.42 1/2 PINT/CONTAINER, 1%")
    assert extract_scope.state_items(extract_scope.flatten(text)) == [
        "MILK, CHOCOLATE 1/2 PINT/CONTAINER, 1%"]


def test_a_tail_that_is_really_the_next_row_is_still_rejected():
    """The case the digit rule existed for, and the reason the replacement
    keys on four-decimal columns rather than on digits. This row has a negative
    unit price, so STATE_ITEM does not match it and it arrives as a tail."""
    text = _state("1 FREIGHT 1.0000 EA 0.1900 0.19 "
                  "4 OFFICE SUPPLIES EXPENSE 1.0000 EA -0.1900 -0.19")
    items = extract_scope.state_items(extract_scope.flatten(text))
    assert items == ["FREIGHT"]
    assert "OFFICE SUPPLIES" not in items[0]


def test_a_tail_running_into_page_furniture_is_cut_at_it():
    """Trimmed from a real document: the description is the word before the
    DocuSign stamp, and everything after it belongs to the next page."""
    text = _state("1 MONTHLY PER PORT 1.0000 EA 5.0000 5.00 Estimated "
                  "DocuSign Envelope ID: 6522138C STATE OF NEBRASKA")
    assert extract_scope.state_items(extract_scope.flatten(text)) == [
        "MONTHLY PER PORT Estimated"]


def test_the_state_continuation_cap_sits_above_the_measured_p99():
    """At 80 the cap was below the 99th percentile of genuine tails (293), so
    it was cutting real descriptions. Asserts the property, not the number."""
    assert extract_scope.MAX_CONTINUATION >= 300


def test_a_four_decimal_unit_price_row_is_not_skipped():
    """Trimmed from Mouser order E001035135. The unit-price column carries
    four decimals when the price is fractions of a cent. Allowing only two
    skipped the row outright, so a capacitor order described itself as
    "SHIPPING" -- the one row cheap enough to have a two-decimal price."""
    text = ("001        100 EA  Multilayer Ceramic Capacitors MLCC - SMD 0.1580 15.80\n"
            "Your material number: 810-CGA4J3X7R1H684MB\n"
            "002          1 EA  SHIPPING  7.99 7.99\n")
    items = extract_scope.from_line_items(text)
    assert items == ["Multilayer Ceramic Capacitors MLCC - SMD", "SHIPPING"]


def test_a_state_form_is_not_parsed_by_the_university_pattern():
    """The form is chosen by its own header, not by whichever pattern happens
    to match first. Widening the University unit price to four decimals made
    its row pattern start matching inside state grocery orders, which then
    never reached the state parser: a 1,000-character order came back as one
    fragment carrying its own row columns."""
    text = ("Line Description\n"
            "26 CHICKEN BREAST BONELESS 48/4OZ 1.0000 CS 45.6700 1,187.42\n"
            "27 POTATO HSHBRN SHD 2.0000 CS 12.5000 25.00\n")
    items = extract_scope.from_line_items(text)
    assert items == ["CHICKEN BREAST BONELESS 48/4OZ", "POTATO HSHBRN SHD"]
    assert not any("1.0000" in i for i in items), "row columns leaked into a description"


def test_a_no_charge_row_prints_one_money_column_and_still_counts():
    """Trimmed from antibody order E001130822. Free items show a single
    figure, so requiring both columns dropped them -- the order kept only the
    lines it was billed for and silently lost the rest."""
    text = ("001          1 EA  ABHD5 Rabbit pAb - 100 L 0.00\n"
            "Your material number: A6801\n"
            "002          1 EA  ACC1 Rabbit mAb - 100 L  358.00 358.00\n")
    assert extract_scope.from_line_items(text) == [
        "ABHD5 Rabbit pAb - 100 L", "ACC1 Rabbit mAb - 100 L"]


# --- contract templates with no cover sheet and no line items ---------------

# Trimmed from document 45837, a University Press work-made-for-hire agreement.
# Documents like this have no cover sheet and no line-item table, so they were
# among the 32,378 readable documents nothing described.
SERVICES_AGREEMENT = """P2P Contract Revised 3-24-2022 Page 1 of 3
UNIVERSITY OF NEBRASKA-LINCOLN UNIVERSITY PRESS
COPYEDITOR WORK-MADE-FOR-HIRE AGREEMENT
1. SERVICES University hereby engages Copyeditor, and Copyeditor agrees to be
engaged, subject to the terms and conditions of this Agreement, to copyedit the
journal Studies in American Indian Literatures 36, numbers 1-2, edited by Kiara
Vigil (hereinafter referred to as the "Work").
2. DELIVERY Copyeditor shall deliver to University on or before March 28, 2025,
the Work in content and form satisfactory to University.
3. COMPENSATION In full consideration for all services rendered.
"""


def test_a_services_clause_describes_a_contract_with_no_other_field():
    source, description, items = extract_scope.describe(SERVICES_AGREEMENT)
    assert source == "services_clause"
    assert "copyedit the journal Studies in American Indian Literatures" in description
    assert items == []


def test_the_services_clause_stops_at_the_next_numbered_heading():
    """Unbounded, this runs through DELIVERY, COMPENSATION and the whole
    contract -- the same failure the cover-sheet pattern had when it only knew
    one layout and produced a 19,405-character description."""
    description = extract_scope.from_services_clause(SERVICES_AGREEMENT)
    assert "DELIVERY" not in description
    assert "COMPENSATION" not in description


def test_a_decimal_numbered_scope_heading_also_matches():
    """The professional-services template numbers its clauses 1.1, 1.2."""
    text = ("SCOPE OF SERVICES 1.1 The Architect/Engineer's Basic Services with "
            "respect to the Project consist of the architectural, mechanical and "
            "electrical services described by the deliverables identified herein. "
            "2. COMPENSATION The Owner shall pay.")
    got = extract_scope.from_services_clause(text)
    assert got and "Architect/Engineer's Basic Services" in got
    assert "COMPENSATION" not in got


def test_a_cover_sheet_still_outranks_a_services_clause():
    """A summary somebody wrote on purpose beats a contract clause."""
    source, description, _ = extract_scope.describe(COVER_SHEET + SERVICES_AGREEMENT)
    assert source == "cover_sheet"
    assert description == "Coaches Replay system to be used by MBB."


def test_a_document_with_no_services_clause_is_left_undescribed():
    """Most of the 32,378 are email threads and signature pages. Inventing a
    description for those would be worse than leaving the cell empty, which the
    page already explains."""
    assert extract_scope.from_services_clause(
        "From: Dori Smidt Sent: Wednesday, March 22, 2023 Subject: RE: When can we meet") is None


# --- the University's flattened cover-sheet form -----------------------------
#
# Labels are emitted as one run and values as another, so the description sits
# dozens of lines from its own label and only its position identifies it. Each
# test below is a failure mode found by checking 100 real documents against
# their PDF's own geometry -- see docs/DATA.md, "Descriptions".

FORM_LABELS_BLOCK = """UNIVERSITY OF NEBRASKA
CONTRACT COVER SHEET
CONTRACT TYPE
EXPENDITURE
FEE-FOR-SERVICE
IT
OTHER
SUPPLIER NAME
DESCRIPTION OF
PURCHASE
COMMODITY TYPE
TERM START AND END DATE
DOLLAR AMOUNT
BUYER NAME/OWNER
NOTES:
"""


def a_form(*values):
    return FORM_LABELS_BLOCK + "✔\n" + "\n".join(values) + "\n"


def test_reads_the_description_after_the_supplier():
    text = a_form("Leica Microsystems Inc.",
                  "3-Year Service Agreement for the Peloris II# Dual Tissue Processor",
                  "9/28/2020 - 9/27/2023", "$49,995")
    assert extract_scope.from_cover_sheet_form(text) == \
        "3-Year Service Agreement for the Peloris II# Dual Tissue Processor"


def test_tolerates_a_filled_commodity_type_between_description_and_term():
    """A real layout: COMMODITY TYPE sits between them and is often filled."""
    text = a_form("Whelan Event Services", "Event Security Services",
                  "Professional Services",
                  "August 15, 2020 through August 14, 2022", "Estimated $69,837.60")
    assert extract_scope.from_cover_sheet_form(text) == "Event Security Services"


def test_blank_description_does_not_promote_the_term_dates():
    """The commonest real misread: with the description empty, the term slides
    into its slot and would be published as the contract's scope."""
    text = a_form("Some Vendor Inc.", "2/1/2020 - 1/31/2023", "$12,000")
    assert extract_scope.from_cover_sheet_form(text) is None


def test_mojibake_is_never_published():
    """One document extracted as control characters where the page reads
    'travel'. Nothing downstream would have caught it."""
    text = a_form("Some Vendor Inc.", "/\x04EZ\x03\x11h^/E\x1c^^\x03\x12\x1cEd\x1cZ",
                  "1/1/2020 - 1/1/2021", "$500")
    assert extract_scope.from_cover_sheet_form(text) is None


def test_a_bare_amount_is_not_a_description():
    text = a_form("Some Vendor Inc.", "$65,420", "9/1/2020 - 8/31/2021")
    assert extract_scope.from_cover_sheet_form(text) is None


def test_requires_a_term_or_amount_after_the_description():
    """The alignment proof. Without it we cannot claim to know where we are."""
    text = a_form("Some Vendor Inc.", "Widgets", "Jane Doe", "Purchasing")
    assert extract_scope.from_cover_sheet_form(text) is None


def test_a_different_document_is_left_alone():
    assert extract_scope.from_cover_sheet_form(
        "STATE OF NEBRASKA CONTRACT AWARD\nLine Description\n001 5 EA WIDGETS 1.0000\n") is None


# --- the direct-purchase notice ---------------------------------------------

# Roads files this instead of a document when it bought something outright.
# 7,577 documents, one wording, and the notice is the whole file.
DIRECT_PURCHASE = """
This item involved a direct purchase which did not result in a contract.
Therefore, there is no contract available for this item. Questions regarding
these transactions should be directed to the NDOR Communication Division at
402-479-4512.
"""


def test_direct_purchase_notice_is_kept_whole():
    """Including the phone number. Which of the state's words are worth
    keeping is the same call this file declines to make everywhere else."""
    assert extract_scope.from_direct_purchase(DIRECT_PURCHASE) == (
        "This item involved a direct purchase which did not result in a contract. "
        "Therefore, there is no contract available for this item. Questions "
        "regarding these transactions should be directed to the NDOR "
        "Communication Division at 402-479-4512.")


def test_the_notice_quoted_inside_a_larger_document_is_not_this_row():
    """It turns up quoted in correspondence about such a purchase, where it
    describes some other item -- which is how one row's words end up under
    another row's money."""
    letter = ("Nebraska Department of Transportation\nDear Ms Chapman,\n"
              "You asked about invoice 4417. This item involved a direct purchase "
              "which did not result in a contract. Therefore, there is no contract "
              "available for this item.\n")
    assert extract_scope.from_direct_purchase(letter) is None


def test_the_notice_is_reported_as_its_own_source():
    source, description, items = extract_scope.describe(DIRECT_PURCHASE)
    assert source == "direct_purchase"
    assert description.startswith("This item involved a direct purchase")
    assert items == []


# --- the State Purchasing Bureau's opening sentence -------------------------

# The award form. The sentence wraps, and the lines under it are the vendor's
# contact block rather than more of the description.
BUREAU_AWARD = """STATE OF NEBRASKA CONTRACT AWARD State Purchasing Bureau
R43500|NISC0001|NISC0001 20210628
Original/Bid Document 5931 OF
Contract to supply and deliver Capitol Watermark Bond Roll Stock Paper to the
State of Nebraska as per the attached specifications for the contract period
December 12, 2020 through December 11, 2021.
Vendor Contact: Bruce Juelfs Phone: 970-541-8834
"""


def test_the_bureau_sentence_is_read_across_its_wrap():
    assert extract_scope.from_purchasing_bureau(BUREAU_AWARD) == (
        "Contract to supply and deliver Capitol Watermark Bond Roll Stock Paper "
        "to the State of Nebraska as per the attached specifications for the "
        "contract period December 12, 2020 through December 11, 2021.")


def test_the_vendor_contact_block_is_not_part_of_the_purchase():
    assert "Bruce Juelfs" not in extract_scope.from_purchasing_bureau(BUREAU_AWARD)


def test_a_renewal_sentence_is_the_state_describing_this_contract():
    """Not administrative furniture. It stays."""
    text = ("Contract to supply and deliver Sign Sheeting to the State of Nebraska.\n"
            "This is the initial term of the contract as amended.\n")
    assert extract_scope.from_purchasing_bureau(text).endswith(
        "This is the initial term of the contract as amended.")


def test_the_wrapped_lead_is_not_printed_twice():
    """The text layer emits the wrapped half of the lead again on some awards.
    The stutter is an extraction artifact and is not in the PDF."""
    text = ("Contract to supply and deliver Contract to supply and deliver Armor "
            "Coat, Surfacing, Windrow and Deicing Gravel to the State of Nebraska.\n")
    assert extract_scope.from_purchasing_bureau(text) == (
        "Contract to supply and deliver Armor Coat, Surfacing, Windrow and "
        "Deicing Gravel to the State of Nebraska.")


def test_the_same_words_inside_running_prose_are_not_a_heading():
    """Unanchored, this pattern matches mid-clause and publishes a fragment of
    somebody's terms as the contract's scope."""
    prose = ("Presenter acknowledges that this is an agreement to provide a certain "
             "number of shows to a Theatre or contractor, and that Presenter shall "
             "not assign it without written consent.\n")
    assert extract_scope.from_purchasing_bureau(prose) is None


def test_line_items_beat_the_bureau_sentence():
    """Ranked last on purpose: the headline reads better and says less. Across
    the corpus, preferring it rewrote 671 descriptions and lost a boat's hull
    dimensions to the word "boat"."""
    both = STATE_PO + "\nOne Time Purchase to supply and deliver a garage to the State of Nebraska.\n"
    source, description, items = extract_scope.describe(both)
    assert source == "line_items"
    assert description == "LABOR FOR BUILDING 14'X20' STORAGE GARAGE"


def test_a_description_running_into_the_cut_drops_the_partial_line_and_says_so(tmp_path, monkeypatch):
    """M3: extract_text.py kept the first 4,000 characters, cut mid-word. The partial last
    line goes, and a description that runs to the cut ends with an ellipsis and says
    partial; one from a clipped text that ends well before the cut is left alone."""
    running = ("This item involved a direct purchase which did not result in a contract.\n"
               "Call 402-555-0100 for the full list of goods.\nAnd more of the li")
    doc_text, out = tmp_path / "doc_text.jsonl", tmp_path / "scope.jsonl"
    with open(doc_text, "w", encoding="utf-8") as f:
        for tok, text in (("A", running), ("B", COVER_SHEET + "\nlots of later text, cut mid-wo")):
            f.write(json.dumps({"tok": tok, "data": {"status": "text", "doc": tok, "text": text,
                                                      "clipped": True}}) + "\n")
    run_main(monkeypatch, doc_text, out)
    records = {r["tok"]: r for r in map(json.loads, out.read_text().splitlines())}
    assert records["A"]["description"].endswith("full list of goods. …")
    assert "And more" not in records["A"]["description"] and records["A"]["partial"] is True
    assert records["B"]["description"] == "Coaches Replay system to be used by MBB."
    assert "partial" not in records["B"]


def test_a_description_found_only_on_the_cut_line_is_kept_as_partial(tmp_path, monkeypatch):
    """The other half of M3. Where the partial last line holds the only description,
    dropping it lost 18 published descriptions on 23 Dec 2026 and the publish guard
    refused the file. The state's words up to the cut are kept, marked partial."""
    text = ("PROFESSIONAL SERVICES AGREEMENT\nbetween the parties below\n"
            "1. SERVICES. The Independent Contractor was the successful bidd")
    doc_text, out = tmp_path / "doc_text.jsonl", tmp_path / "scope.jsonl"
    with open(doc_text, "w", encoding="utf-8") as f:
        f.write(json.dumps({"tok": "A", "data": {"status": "text", "doc": "A", "text": text,
                                                  "clipped": True}}) + "\n")
    run_main(monkeypatch, doc_text, out)
    records = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(records) == 1 and records[0]["partial"] is True
    assert records[0]["description"] == "The Independent Contractor was the successful bidd \u2026"
