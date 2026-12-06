"""index.html's Content-Security-Policy allows its own inline script and nothing else."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import page_csp  # noqa: E402


def test_the_policy_carries_the_current_script_hash():
    assert page_csp.main([]) == 0, "run python3 scripts/page_csp.py --write"


def test_the_policy_allows_no_other_script_or_origin():
    with open(page_csp.PAGE, encoding="utf-8") as f:
        html = f.read()
    policy = page_csp.META_RE.search(html).group(1)
    assert "script-src 'sha256-" in policy
    assert "unsafe-eval" not in policy and "http" not in policy
    assert "connect-src 'self'" in policy and "object-src 'none'" in policy
