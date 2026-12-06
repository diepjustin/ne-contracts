"""The README's references to things outside its own text must resolve.

Both of these rotted without a test noticing. The page footer deep-links to the
"Caveats worth knowing before you quote it" heading as its provenance statement,
so renaming that heading breaks a link on the published page. And the README sent
a person recovering from an outage to workflow files that had not existed since
the repository was split (`ne-contracts-rescue-cache.yml` is a 404), at the one
moment the runbook matters. Nothing here touches the network.
"""

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


README = read("README.md")
INDEX = read("index.html")
# The README's reader caveats and its history moved to docs/ in Dec 2026 (audit T2).
DOCS = {name: read(*name.split("/")) for name in ("README.md", "docs/DATA.md", "docs/HISTORY.md")}
ALL_DOCS = "\n".join(DOCS.values())

# Workflows the README names that belong to other repositories, on purpose: it
# cites them to rule out a suspect for the scheduler's lateness.
OTHER_REPOSITORIES = {"unl-events-nightly.yml", "husker-markets-collect.yml"}


def slug(heading):
    """GitHub's anchor for a heading: lower-cased, punctuation dropped, spaces to hyphens."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def anchors(markdown):
    """Every anchor the headings of `markdown` produce, repeats numbered the way GitHub does."""
    seen, found, fenced = {}, set(), False
    for line in markdown.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        heading = None if fenced else re.match(r"#{1,6}\s+(.*?)\s*#*\s*$", line)
        if heading:
            base = slug(heading.group(1))
            count = seen.get(base, 0)
            seen[base] = count + 1
            found.add(base if count == 0 else "%s-%d" % (base, count))
    return found


# --- the slug rules, against headings whose anchors are known -----------------------------

def test_slugs_match_the_anchors_github_makes():
    assert slug("Caveats worth knowing before you quote it") == "caveats-worth-knowing-before-you-quote-it"
    assert slug("Generated and OCR'd content") == "generated-and-ocrd-content"
    assert slug("What `--daily` does (and doesn't)") == "what---daily-does-and-doesnt"
    assert slug("A & B: the \"C\" case") == "a--b-the-c-case"


def test_headings_inside_code_fences_are_not_headings():
    text = "# Real\n\n```bash\n# a comment, not a heading\n```\n\n## Second\n"
    assert anchors(text) == {"real", "second"}


def test_repeated_headings_are_numbered():
    assert anchors("## Notes\n\n## Notes\n\n## Notes\n") == {"notes", "notes-1", "notes-2"}


# --- anchors ------------------------------------------------------------------------------

def test_every_docs_anchor_the_page_links_to_exists():
    linked = re.findall(r"blob/main/((?:docs/)?[\w]+\.md)#([\w\-]+)", INDEX)
    assert linked, "index.html no longer links into the docs; if that is intended, drop this test"
    missing = sorted((name, anchor) for name, anchor in linked
                     if name not in DOCS or anchor not in anchors(DOCS[name]))
    assert not missing, "index.html links to headings that do not exist: %s" % missing


def test_the_page_links_its_caveats_to_where_they_live_now():
    assert "blob/main/docs/DATA.md#caveats-worth-knowing-before-you-quote-it" in INDEX


def test_every_link_between_the_docs_resolves():
    """Own headings (#x) and each other's (docs/DATA.md#x, ../README.md#x)."""
    checked = 0
    for name, text in DOCS.items():
        here = os.path.dirname(name)
        for target, anchor in re.findall(r"\]\(((?:[\w./]+\.md)?)#([\w\-]+)\)", text):
            path = os.path.normpath(os.path.join(here, target)) if target else name
            assert path in DOCS, "%s links to %s, which is not one of the docs" % (name, target)
            assert anchor in anchors(DOCS[path]), "%s links to %s#%s, which has no such heading" % (
                name, path, anchor)
            checked += 1
    assert checked, "no links between the docs left; if that is intended, drop this test"


def test_every_doc_the_readme_points_at_exists():
    for target in re.findall(r"\]\((docs/[\w]+\.md)\)", README):
        assert os.path.exists(os.path.join(ROOT, target)), target


# --- workflows -----------------------------------------------------------------------------

def test_every_workflow_the_readme_names_exists():
    workflows = set(os.listdir(os.path.join(ROOT, ".github", "workflows")))
    named = set(re.findall(r"[\w\-]+\.yml", ALL_DOCS)) - OTHER_REPOSITORIES
    assert named, "the README no longer names a workflow; if that is intended, drop this test"
    missing = sorted(named - workflows)
    assert not missing, "README names workflow file(s) that are not in .github/workflows: %s" % missing


def test_the_other_repository_allowlist_stays_honest():
    """An entry that is now a real workflow here, or no longer mentioned, should go."""
    workflows = set(os.listdir(os.path.join(ROOT, ".github", "workflows")))
    for name in OTHER_REPOSITORIES:
        assert name not in workflows, "%s exists here now; remove it from OTHER_REPOSITORIES" % name
        assert name in ALL_DOCS, "README no longer mentions %s; remove it from OTHER_REPOSITORIES" % name
