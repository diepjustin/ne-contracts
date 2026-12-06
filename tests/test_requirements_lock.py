"""requirements.lock: what CI, the nightly and pages.yml install, every package pinned by hash (audit X1).

requirements.txt stays the list a person edits and Dependabot bumps, and the Mac's venv
installs. The lock is compiled from it. When the two disagree, CI fails here with the
command that brings the lock back in step.
"""

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REGENERATE = ("pip-compile --allow-unsafe --generate-hashes --no-emit-index-url "
              "--output-file=requirements.lock --strip-extras requirements.txt  (Python 3.12)")


def pins(path):
    out = {}
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        for line in f:
            m = re.match(r"^([A-Za-z0-9_.\-]+)==([^\s;\\]+)", line)
            if m:
                out[re.sub(r"[-_.]+", "-", m.group(1).lower())] = m.group(2)
    return out


def test_every_requirement_is_locked_at_the_same_version():
    wanted, locked = pins("requirements.txt"), pins("requirements.lock")
    stale = {name: (v, locked.get(name)) for name, v in wanted.items() if locked.get(name) != v}
    assert not stale, f"requirements.lock is out of step with requirements.txt {stale}; run: {REGENERATE}"


def test_every_locked_package_carries_a_hash():
    text = open(os.path.join(ROOT, "requirements.lock"), encoding="utf-8").read()
    blocks = re.split(r"\n(?=[A-Za-z0-9_.\-]+==)", text)
    unhashed = [b.split()[0] for b in blocks if "==" in b.split("\n")[0] and "--hash=sha256:" not in b]
    assert not unhashed


def test_the_workflows_install_the_lock_with_hashes_required():
    for name in ("ci.yml", "pages.yml", "daily.yml"):
        text = open(os.path.join(ROOT, ".github", "workflows", name), encoding="utf-8").read()
        assert "pip install --require-hashes -r requirements.lock" in text, name
        assert "pip install -r requirements.txt" not in text, name


def test_the_node_tools_come_from_the_lockfile():
    for name in ("ci.yml", "pages.yml"):
        text = open(os.path.join(ROOT, ".github", "workflows", name), encoding="utf-8").read()
        assert "npm install" not in text, name
        assert "npm ci --prefix tools" in text, name
    assert os.path.exists(os.path.join(ROOT, "tools", "package-lock.json"))
