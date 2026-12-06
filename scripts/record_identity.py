"""Which rows are the same state record, whatever vendor name the state shows today.

The state's Detail URL carries the vendor in its V= token, so when the state renames a
vendor -- CHI HEALTH ST MARYS for ST. MARY'S COMMUNITY HOSPITAL, or a spelling fixed --
the same record comes back under a new URL. Keyed on the full URL, --daily expired the old
row and appended the new one: 104 records held twice on 5 Dec 2026, 83 of them with the
old copy Expired beside the live Active one, so a search for the old name showed a live
contract as ended and the rename never reached changes.jsonl (audit S1).

record_key() is the URL without V. It is not enough on its own to call two rows one
record: the state reuses some keys for different contracts (PRO-SERVICE-000 at the
University with two vendors and two date ranges; 16384 at Roads with $2,051 and
$3,084,300). So a rename also needs the same document number and Begin Date -- see
same_record().
"""

import re

_V_PARAM = re.compile(r"(?:(?<=\?)|&)V=[^&]*")


def record_key(detail_url):
    """The Detail URL with its vendor token taken out. '' for a row with no URL."""
    if not detail_url:
        return ""
    return _V_PARAM.sub("", detail_url).replace("?&", "?")


def same_record(a_url, a_doc, a_begin, b_url, b_doc, b_begin):
    """True when two rows are one state record shown under two vendor names (or one)."""
    return (bool(a_url) and record_key(a_url) == record_key(b_url)
            and a_doc == b_doc and a_begin == b_begin)
