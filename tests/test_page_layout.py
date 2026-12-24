"""Nothing on the page may be laid over the records, or leave them no room.

Until Dec 2026 the filters were a bar above the table, `position: sticky` at
every width. On a phone it wrapped to 596-732px -- taller than the screen --
and rode down over the table as the page scrolled: at 375x667, 390x664 and
320x568 not one pixel of the table could be brought into view, and a row
given focus sat underneath the bar. Nothing failed: the data was right, the
selftest passed, and at desktop widths the page looked exactly as designed.

The filters are a rail beside the records now, and on a phone a sheet opened
over the page. scripts/check_page.cjs measures the result in a browser, at
fourteen window sizes. There is no browser in this suite, but it runs in
seconds on every push: it evaluates the page's own stylesheet the way the
cascade does for a given viewport, and refuses a change that pins something
over the list again or takes away the room the list is given.
"""

import os
import re

import pytest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
PAGE = os.path.join(ROOT, "index.html")

def read_page():
    with open(PAGE, encoding="utf-8") as fh:
        return fh.read()


def stylesheet(html):
    m = re.search(r"<style[^>]*>(.*?)</style>", html, re.S | re.I)
    assert m, "index.html has no <style> block"
    return re.sub(r"/\*.*?\*/", "", m.group(1), flags=re.S)


def rules(css):
    """(media query or None, [selectors], declarations) in source order.

    Only the shapes this page uses: plain rules and @media one level deep.
    Anything else is refused rather than guessed at, so a new construct fails
    here loudly instead of being evaluated wrong.
    """
    out, i = [], 0
    while True:
        open_at = css.find("{", i)
        if open_at < 0:
            break
        prelude = css[i:open_at].strip()
        if prelude.startswith("@media"):
            depth, j = 1, open_at + 1
            while depth:
                depth += {"{": 1, "}": -1}.get(css[j], 0)
                j += 1
            query = prelude[len("@media"):].strip()
            for _, sels, decls in rules(css[open_at + 1:j - 1]):
                out.append((query, sels, decls))
            i = j
            continue
        assert not prelude.startswith("@"), "unhandled at-rule: " + prelude
        close_at = css.index("}", open_at)
        sels = [s.strip() for s in prelude.split(",")]
        out.append((None, sels, css[open_at + 1:close_at]))
        i = close_at + 1
    return out


def matches(query, width, height):
    """A media query list against a light-scheme viewport, in CSS px."""
    if query is None:
        return True
    for alternative in query.split(","):
        assert not re.search(r"\b(not|only|print)\b", alternative), (
            "unhandled media query: " + alternative)
        ok = True
        for cond in re.findall(r"\(([^)]*)\)", alternative):
            name, _, value = [p.strip() for p in cond.partition(":")]
            if name == "prefers-color-scheme":
                ok = ok and value == "light"
                continue
            m = re.fullmatch(r"(\d+(?:\.\d+)?)px", value)
            assert m, "unhandled media value: " + cond
            px = float(m.group(1))
            test = {"max-width": width <= px, "min-width": width >= px,
                    "max-height": height <= px, "min-height": height >= px}
            assert name in test, "unhandled media feature: " + cond
            ok = ok and test[name]
        if ok:
            return True
    return False


def page_rules(html=None):
    return rules(stylesheet(html if html is not None else read_page()))


def computed(prop, selector, width, height, parsed=None):
    """The last declaration of `prop` on `selector` that applies, as a browser
    would cascade it. The selector is matched as written, so every rule it finds
    has the same specificity and source order decides."""
    value = None
    for query, sels, decls in parsed if parsed is not None else page_rules():
        if selector not in sels or not matches(query, width, height):
            continue
        for decl in decls.split(";"):
            name, _, v = decl.partition(":")
            if name.strip() == prop:
                assert "!important" not in v, "the cascade here ignores !important"
                value = v.strip()
    return value


def px(value):
    m = re.fullmatch(r"(\d+)(?:px)?", value or "")
    assert m, "not a pixel length: %r" % value
    return int(m.group(1))


MIN_LIST_H = 220
PHONES = [(320, 568), (320, 640), (375, 667), (390, 664), (390, 844),
          (414, 896), (430, 932)]
PHONES_LANDSCAPE = [(568, 320), (667, 375), (844, 390), (932, 430)]
# Where the three-part frame leaves the list its room, and should keep doing so.
ROOMY = [(1024, 768), (1280, 720), (1366, 657), (1440, 900), (1920, 1080)]
EVERY_SIZE = [(w, h) for w in list(range(320, 1500, 20)) + [860, 861, 1279, 1280]
              for h in list(range(320, 1100, 20)) + [540, 541]]


def framed(width, height, parsed=None):
    """Is this window given the fixed frame, or the page that scrolls?"""
    return computed("height", ".app", width, height, parsed) == "100vh"


@pytest.mark.parametrize("width,height", PHONES + PHONES_LANDSCAPE)
def test_a_phone_gets_the_page_that_scrolls(width, height):
    assert computed("height", ".app", width, height) == "auto"
    assert computed("display", ".rail", width, height) == "none", "the filters start shut"


@pytest.mark.parametrize("width,height", ROOMY)
def test_a_desktop_gets_the_frame_with_the_filters_beside_the_list(width, height):
    assert framed(width, height)
    assert computed("display", ".rail", width, height) == "flex"
    assert computed("position", ".rail", width, height) is None


def test_nothing_above_the_list_is_ever_pinned():
    parsed = page_rules()
    for width, height in EVERY_SIZE:
        for part in ("header", ".find", ".status", ".list"):
            assert computed("position", part, width, height, parsed) in (None, "static"), (
                "%s is pinned at %dx%d" % (part, width, height))


def test_the_list_keeps_its_minimum_height_everywhere():
    parsed = page_rules()
    for width, height in EVERY_SIZE:
        for box in ("#scroller", "#totals"):
            assert px(computed("min-height", box, width, height, parsed)) >= MIN_LIST_H
        if framed(width, height, parsed):
            # Header and footer at their tallest, measured 24 Dec 2026 in Chromium on
            # Linux at 861px wide, are 52 and 89px. What is left has to hold the
            # list whole; where the controls above it do not also fit, the middle
            # column scrolls to it on its own.
            assert height - 52 - 89 >= MIN_LIST_H
            assert computed("overflow-y", ".list", width, height, parsed) == "auto"


def test_the_bottom_bar_never_covers_the_end_of_the_list():
    """The one thing pinned on a phone. The list is shorter than the window by
    more than the bar's height, so it can be scrolled wholly clear of it, and
    the page ends with room for the bar under the footer."""
    parsed = page_rules()
    for width, height in EVERY_SIZE:
        if framed(width, height, parsed):
            assert computed("position", ".tools", width, height, parsed) is None
            continue
        assert computed("position", ".tools", width, height, parsed) == "fixed"
        assert computed("bottom", ".tools", width, height, parsed) == "0"
        bar = px(computed("height", ".tools", width, height, parsed))
        tall = re.fullmatch(r"calc\(100svh - (\d+)px\)",
                            computed("height", "#scroller", width, height, parsed))
        assert tall and int(tall.group(1)) >= bar
        assert px(computed("padding-bottom", ".app", width, height, parsed)) >= bar
        assert height - bar >= MIN_LIST_H


def test_the_script_and_the_stylesheet_agree_on_what_a_phone_is():
    # The script picks the row height the list is virtualised on, and whether an
    # open record covers the list, by this query; the stylesheet draws both by
    # its own copy. Apart, every row past the first screen lands in the wrong place.
    html = read_page()
    m = re.search(r'window\.matchMedia\("([^"]+)"\)', html)
    assert m, "the narrow query was not found in index.html"
    queries = {q for q, sels, _ in page_rules(html) if ".app" in sels and q}
    assert queries == {m.group(1)}


def test_the_row_heights_in_the_script_are_the_stylesheets():
    html = read_page()
    parsed = page_rules(html)
    m = re.search(r"var TABLE_ROW_H = (\d+), CARD_H = (\d+)", html)
    assert m, "TABLE_ROW_H and CARD_H not found in index.html"
    row = "#scroller tr[data-row]"
    assert px(computed("height", row, 1366, 900, parsed)) == int(m.group(1))
    for width, height in PHONES + PHONES_LANDSCAPE:
        assert px(computed("height", row, width, height, parsed)) == int(m.group(2))


def test_the_evaluator_reads_media_queries_the_way_a_browser_does():
    # A guard is only worth what its own parser is. Pin the cases that decide
    # the answers above.
    assert matches("(max-width: 720px), (max-height: 700px)", 720, 2000)
    assert matches("(max-width: 720px), (max-height: 700px)", 2000, 700)
    assert not matches("(max-width: 720px), (max-height: 700px)", 721, 701)
    assert not matches("(prefers-color-scheme: dark)", 1280, 800)
    assert matches("(min-width: 600px) and (max-width: 900px)", 700, 500)
    assert not matches("(min-width: 600px) and (max-width: 900px)", 901, 500)
