"""scripts/trigger_nightly.sh, run against a stand-in gh, and nightly_gate.py --missed.

The trigger is what starts the nightly since Dec 2026, when GitHub's scheduler began
starting it up to a day late (see the script's header). Nothing here touches the network.
"""

import datetime
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

import nightly_gate  # noqa: E402

BASH = "/bin/bash"

FAKE_GH = r"""#!/bin/bash
echo "gh $*" >> "$FAKE_LOG"
case "$1 $2" in
  "workflow run") exit "${FAKE_DISPATCH_EXIT:-0}" ;;
  "release list") echo "${FAKE_NEWEST:-}"; exit 0 ;;
esac
exit 1
"""


@pytest.fixture
def trigger(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(0o755)
    log = tmp_path / "calls.log"

    def run(*args, **env):
        base = {"PATH": f"{bindir}:/usr/bin:/bin", "HOME": str(tmp_path), "FAKE_LOG": str(log),
                "NE_NIGHTLY_HOUR": "22"}
        out = subprocess.run([BASH, os.path.join(SCRIPTS, "trigger_nightly.sh"), *args],
                             env=dict(base, **env), capture_output=True, text=True, timeout=60)
        out.calls = log.read_text().splitlines() if log.exists() else []
        return out

    return run


def hours_ago(h):
    t = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=h)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.mark.skipif(not os.path.exists(BASH), reason="needs /bin/bash")
def test_the_evening_run_dispatches_a_gated_nightly(trigger):
    out = trigger(FAKE_NEWEST=hours_ago(23))
    assert out.returncode == 0, out.stdout + out.stderr
    assert "gh workflow run daily.yml --repo diepjustin/ne-contracts --ref main -f gated=true" in out.calls


@pytest.mark.skipif(not os.path.exists(BASH), reason="needs /bin/bash")
def test_a_refused_dispatch_exits_1(trigger):
    assert trigger(FAKE_NEWEST=hours_ago(23), FAKE_DISPATCH_EXIT="1").returncode == 1


@pytest.mark.skipif(not os.path.exists(BASH), reason="needs /bin/bash")
def test_a_stale_release_exits_2(trigger):
    out = trigger(FAKE_NEWEST=hours_ago(40))
    assert out.returncode == 2
    assert "40 hours old" in out.stdout


@pytest.mark.skipif(not os.path.exists(BASH), reason="needs /bin/bash")
def test_a_run_held_until_the_afternoon_does_not_dispatch(trigger):
    out = trigger(FAKE_NEWEST=hours_ago(30), NE_NIGHTLY_HOUR="14")
    assert out.returncode == 0
    assert not any(c.startswith("gh workflow") for c in out.calls)


@pytest.mark.skipif(not os.path.exists(BASH), reason="needs /bin/bash")
def test_after_midnight_still_dispatches(trigger):
    out = trigger(FAKE_NEWEST=hours_ago(26), NE_NIGHTLY_HOUR="01")
    assert any(c.startswith("gh workflow run") for c in out.calls)


@pytest.mark.skipif(not os.path.exists(BASH), reason="needs /bin/bash")
def test_dry_run_dispatches_nothing(trigger):
    out = trigger("--dry-run", FAKE_NEWEST=hours_ago(23))
    assert out.returncode == 0
    assert not any(c.startswith("gh workflow") for c in out.calls)


def at(text):
    return datetime.datetime.fromisoformat(text)


STAMPS_30_NOV = {"contract": "2026-11-30T13:30:49+00:00",
                 "purchase-order": "2026-11-30T13:34:19+00:00",
                 "state": "2026-11-30T13:41:17+00:00"}


def test_the_30_nov_night_is_reported_missed_by_the_next_evenings_run():
    # The newest stamp is from 07:30 CST on 30 Nov, inside the 29 Nov night (nights start
    # at 6 pm). A run at 9 pm CST on 1 Dec, with nothing finished in between, finds the
    # 30 Nov night empty.
    gone = nightly_gate.missed_nights(STAMPS_30_NOV, at("2026-12-02T03:00:00+00:00"))
    assert [n.date().isoformat() for n in gone] == ["2026-11-30"]


def test_the_late_1_dec_run_is_the_30_nov_night_not_a_missed_one():
    # 2:55 pm CST on 1 Dec, before 6 pm: still the 30 Nov night, which it scrapes.
    assert nightly_gate.missed_nights(STAMPS_30_NOV, at("2026-12-01T20:55:43+00:00")) == []


def test_an_ordinary_night_misses_nothing():
    assert nightly_gate.missed_nights(STAMPS_30_NOV, at("2026-12-01T04:00:00+00:00")) == []


def test_one_dataset_stuck_is_not_a_missed_night():
    # The state stamp froze from 1 Dec while the others kept finishing; that is the
    # last step's per-dataset check, not a night without any scrape.
    stamps = {"contract": "2026-12-05T11:53:27+00:00",
              "purchase-order": "2026-12-05T11:57:53+00:00",
              "state": "2026-12-01T21:11:23+00:00"}
    assert nightly_gate.missed_nights(stamps, at("2026-12-06T04:00:00+00:00")) == []


def test_several_missed_nights_are_all_named():
    gone = nightly_gate.missed_nights(STAMPS_30_NOV, at("2026-12-03T04:00:00+00:00"))
    assert [n.date().isoformat() for n in gone] == ["2026-11-30", "2026-12-01"]


def test_missed_cli_exits_1_and_names_the_night(tmp_path, capsys):
    import json
    meta = tmp_path / "scrape_meta.json"
    meta.write_text(json.dumps(STAMPS_30_NOV))
    code = nightly_gate.main(["--missed", "--meta", str(meta), "--now", "2026-12-02T03:00:00+00:00"])
    assert code == 1
    assert "2026-11-30" in capsys.readouterr().out


def test_missed_cli_is_silent_on_stdout_when_it_cannot_tell(tmp_path, capsys):
    code = nightly_gate.main(["--missed", "--meta", str(tmp_path / "absent.json"),
                              "--now", "2026-12-01T20:55:43+00:00"])
    assert code == 0
    assert capsys.readouterr().out == ""


def test_staleness_is_judged_by_when_a_release_was_published():
    # createdAt is the date of the commit a tag points at. With main unchanged
    # since 6 Dec 2026, every release carried that date and on 23 Dec the check
    # reported "396 hours old" the morning after a release was published.
    with open(os.path.join(SCRIPTS, "trigger_nightly.sh")) as f:
        script = f.read()
    listing = next(line for line in script.splitlines() if "gh release list" in line)
    assert "publishedAt" in listing and "createdAt" not in listing
    assert "sort_by(.createdAt)" not in script
