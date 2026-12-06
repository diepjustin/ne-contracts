"""Keep index.html's Content-Security-Policy in step with its inline script.

The page has no server to send headers, so its policy is a <meta> tag. That tag
allows exactly one script: the inline one, by its sha256. Any edit to the script
changes the hash, so this checks it, and rewrites it with --write:

    python3 scripts/page_csp.py            # exit 1 if the hash is stale
    python3 scripts/page_csp.py --write    # put the current hash in the tag

tests/test_page_csp.py runs the check on every pull request, so a page whose
script the policy would block cannot merge. Why a policy at all (audit X5, n12):
every value the page shows is the state's text, escaped on the way into the
DOM; the policy is the second line if one escape is ever missed -- no other
script, no other origin to send data to, no plugins, no <base> rewrite.
"""

import base64
import hashlib
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = os.path.join(ROOT, "index.html")

SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.S)
META_RE = re.compile(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">')

# Styles stay 'unsafe-inline': the page sets style attributes in the rows it
# draws (spacer heights), and a style is not a way to run code.
POLICY = ("default-src 'self'; script-src '{hash}'; style-src 'self' 'unsafe-inline'; "
          "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
          "form-action 'none'")


def script_hash(html):
    scripts = SCRIPT_RE.findall(html)
    if len(scripts) != 1:
        raise SystemExit(f"index.html: expected one inline <script>, found {len(scripts)}")
    digest = hashlib.sha256(scripts[0].encode("utf-8")).digest()
    return "sha256-" + base64.b64encode(digest).decode("ascii")


def wanted(html):
    return POLICY.format(hash=script_hash(html))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    with open(PAGE, encoding="utf-8") as f:
        html = f.read()
    want = wanted(html)
    m = META_RE.search(html)
    if m and m.group(1) == want:
        print("index.html: Content-Security-Policy matches the script")
        return 0
    if "--write" not in argv:
        print("index.html: the Content-Security-Policy does not match the inline script; "
              "run python3 scripts/page_csp.py --write", file=sys.stderr)
        return 1
    tag = f'<meta http-equiv="Content-Security-Policy" content="{want}">'
    if m:
        html = html[:m.start()] + tag + html[m.end():]
    else:
        html = html.replace('<meta charset="utf-8">\n', '<meta charset="utf-8">\n' + tag + "\n", 1)
    with open(PAGE, "w", encoding="utf-8") as f:
        f.write(html)
    print("index.html: Content-Security-Policy updated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
