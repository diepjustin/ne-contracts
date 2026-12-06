"""scripts/run_ocr_catchup.sh, run for real against stand-ins.

The wrapper runs on the Mac under /bin/bash 3.2, so these run it with /bin/bash
too. Everything it calls is replaced: venv/bin/python3 is a script that records
its arguments and plays each step (handing anything else to the real Python),
and gh, curl and ollama are stand-ins on a PATH that holds nothing else but
/usr/bin and /bin -- the wrapper appends Homebrew after them, so the real gh and
ollama are never reached. Nothing here touches the network.
"""

import datetime
import gzip
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

import ocr_io  # noqa: E402

BASH = "/bin/bash"
pytestmark = pytest.mark.skipif(not os.path.exists(BASH), reason="needs /bin/bash")

HUB_FILES = ("nu_contracts.csv", "nu_purchase_orders.csv", "state_agencies.csv", "scrape_meta.json")

FAKE_PYTHON = r"""#!/bin/bash
echo "python $*" >> "$FAKE_LOG"
case "$1" in
  scripts/build_site.py)
    mkdir -p d/20261001-000000 d/20261023-043000
    echo '{"buildId": "20261023-043000", "dir": "d/20261023-043000"}' > manifest.json
    exit "${FAKE_BUILD_EXIT:-0}" ;;
  scripts/ocr_pilot.py)
    "$FAKE_REAL_PYTHON" "$FAKE_LOCK_PROBE" || exit 99
    echo '{"tok": "new"}' >> data/ocr_pilot.jsonl
    exit "${FAKE_OCR_EXIT:-0}" ;;
  scripts/generate_ai_summaries.py)
    "$FAKE_REAL_PYTHON" "$FAKE_LOCK_PROBE" || exit 99
    echo '{"tok": "new"}' >> data/ai_summaries.jsonl
    echo '{"tok": "new2"}' >> data/ai_summaries.jsonl
    exit "${FAKE_SUMMARY_EXIT:-0}" ;;
  scripts/extract_text.py) exit "${FAKE_TEXT_EXIT:-0}" ;;
  scripts/extract_scope.py) exit "${FAKE_SCOPE_EXIT:-0}" ;;
  scripts/scrape.py) exit "${FAKE_SCRAPE_EXIT:-0}" ;;
esac
exec "$FAKE_REAL_PYTHON" "$@"
"""

FAKE_GH = r"""#!/bin/bash
echo "gh $*" >> "$FAKE_LOG"
# The Pages dispatch after a publish: logged, and nothing else.
if [ "$1" = "workflow" ]; then exit "${FAKE_GH_WORKFLOW_EXIT:-0}"; fi
mode="${FAKE_GH_MODE:-ok}"
# FAKE_GH_LATE=N: the first N calls answer as FAKE_GH_LATE_MODE (default: not
# published yet), the way the nightly's release appears partway through a wait.
if [ -n "${FAKE_GH_LATE:-}" ]; then
  calls=$(grep -c '^gh ' "$FAKE_LOG")
  if [ "$calls" -le "$FAKE_GH_LATE" ]; then mode="${FAKE_GH_LATE_MODE:-missing}"; fi
fi
# FAKE_GH_SEQ=a,b,...: call N answers as the Nth mode listed, when there is one.
if [ -n "${FAKE_GH_SEQ:-}" ]; then
  calls=$(grep -c '^gh ' "$FAKE_LOG")
  step=$(printf '%s\n' "$FAKE_GH_SEQ" | tr ',' '\n' | sed -n "${calls}p")
  if [ -n "$step" ]; then mode="$step"; fi
fi
# only-older: the first tag asked for is not published, and any other answers as
# FAKE_GH_OLDER_MODE (default: it is) -- the way an on-time nightly dates its
# release the day before.
first=$(grep -m1 '^gh ' "$FAKE_LOG" | cut -d' ' -f4)
if [ "$mode" = "only-older" ]; then
  if [ "$3" = "$first" ]; then mode=missing; else mode="${FAKE_GH_OLDER_MODE:-ok}"; fi
fi
case "$mode" in
  missing) echo "release not found" >&2; exit 1 ;;
  network) echo "error connecting to api.github.com" >&2; exit 1 ;;
  auth) printf 'To get started with GitHub CLI, please run:  gh auth login\n' >&2; exit 4 ;;
esac
dir=""
while [ $# -gt 0 ]; do
  if [ "$1" = "--dir" ]; then dir="$2"; fi
  shift
done
cp "$FAKE_RELEASE_DIR"/*.gz "$dir"/
# FAKE_GH_EVENING_STAMPS: the release's stamps are 22:40 CST the day before the
# first tag asked for -- an on-time nightly's, whatever the clock says now.
if [ -n "${FAKE_GH_EVENING_STAMPS:-}" ]; then
  "$FAKE_REAL_PYTHON" -c '
import datetime, gzip, json, sys
day = datetime.date.fromisoformat(sys.argv[1][-10:]) - datetime.timedelta(days=1)
stamp = day.isoformat() + "T22:40:00-06:00"
with gzip.open(sys.argv[2], "wt") as f:
    json.dump({d: stamp for d in ("contract", "purchase-order", "state")}, f)
' "$first" "$dir/scrape_meta.json.gz"
fi
"""

FAKE_CURL = r"""#!/bin/bash
[ -e "$FAKE_OLLAMA_UP" ]
"""

# Records whether the lock's fd 9 reached the server: it must not, or the lock
# outlives the run.
FAKE_OLLAMA = r"""#!/bin/bash
echo "ollama $*" >> "$FAKE_LOG"
if { true >&9; } 2>/dev/null; then echo leaked > "$FAKE_OLLAMA_UP.fd9"; fi
touch "$FAKE_OLLAMA_UP"
echo "serving"
"""


# The two publish scripts: each records that it ran, checks that the wrapper let
# go of the lock first (the real ones exit 75 otherwise), and exits as told.
FAKE_PUBLISH = r"""#!/bin/bash
echo "publish NAME" >> "$FAKE_LOG"
"$FAKE_REAL_PYTHON" -c '
import sys
sys.path.insert(0, "scripts")
import ocr_io
with ocr_io.run_lock():
    pass
' || exit 75
exit "${FAKE_PUBLISH_NAME_EXIT:-0}"
"""


# Run by the stand-in for the two steps that take the lock themselves, the way
# they really run it (through caffeinate, where there is one): the step must get
# the lock from the wrapper's inherited fd, and the wrapper must really hold it.
LOCK_PROBE = """
import os, sys
sys.path.insert(0, "scripts")
import ocr_io
with ocr_io.run_lock():
    fresh = os.open(ocr_io.LOCK_PATH, os.O_RDWR)
    try:
        ocr_io.lock_fd(fresh)
    except ocr_io.LockBusy:
        pass
    else:
        sys.exit("a fresh descriptor got the lock: the wrapper was not holding it")
"""


def executable(path, text):
    path.write_text(text)
    path.chmod(0o755)


@pytest.fixture
def job(tmp_path):
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    (root / "venv" / "bin").mkdir(parents=True)
    (root / "data").mkdir()
    (root / "logs").mkdir()
    for name in ("run_ocr_catchup.sh", "ocr_io.py", "nightly_gate.py", "check_scrape_stamps.py"):
        shutil.copy(os.path.join(SCRIPTS, name), root / "scripts" / name)
    executable(root / "venv" / "bin" / "python3", FAKE_PYTHON)

    bindir = tmp_path / "bin"
    bindir.mkdir()
    executable(bindir / "gh", FAKE_GH)
    executable(bindir / "curl", FAKE_CURL)
    executable(bindir / "ollama", FAKE_OLLAMA)

    (tmp_path / "probe.py").write_text(LOCK_PROBE)
    executable(tmp_path / "publish_scope", FAKE_PUBLISH.replace("NAME", "scope"))
    executable(tmp_path / "publish_summaries", FAKE_PUBLISH.replace("NAME", "summaries"))

    release = tmp_path / "release"
    release.mkdir()
    for name in HUB_FILES:
        with gzip.open(release / (name + ".gz"), "wt") as f:
            f.write("fresh " + name + "\n")
    for name in HUB_FILES:
        (root / "data" / name).write_text("old " + name + "\n")

    class Job:
        pass

    j = Job()
    j.root, j.release, j.tmp = root, release, tmp_path
    j.log = tmp_path / "calls.log"
    j.env = {
        "PATH": f"{bindir}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "FAKE_LOG": str(j.log),
        "FAKE_REAL_PYTHON": sys.executable,
        "FAKE_RELEASE_DIR": str(release),
        "FAKE_OLLAMA_UP": str(tmp_path / "ollama-up"),
        "FAKE_LOCK_PROBE": str(tmp_path / "probe.py"),
        # One try, no waiting, unless a test asks for the wait.
        "NE_OCR_HUB_WAIT": "0",
        # No publish unless a test asks for it; those use the stand-ins below.
        "NE_OCR_AUTO_PUBLISH": "0",
        "NE_OCR_PUBLISH_SCOPE": str(tmp_path / "publish_scope"),
        "NE_OCR_PUBLISH_SUMMARIES": str(tmp_path / "publish_summaries"),
    }

    def run(*args, **env):
        out = subprocess.run([BASH, str(root / "scripts" / "run_ocr_catchup.sh"), *args],
                             env=dict(j.env, **env), capture_output=True, text=True, timeout=120)
        j.calls = j.log.read_text().splitlines() if j.log.exists() else []
        return out

    def status():
        return json.loads((root / "logs" / "ocr_status.json").read_text())

    j.run, j.status = run, status
    return j


def steps(status):
    return {s["name"]: s["exit_code"] for s in status["steps"]}


def test_a_good_night_runs_every_step_and_exits_0(job):
    out = job.run()
    assert out.returncode == 0, out.stdout + out.stderr

    status = job.status()
    assert steps(status) == {"fetch": 0, "build": 0, "prune": 0, "extract_text": 0,
                             "extract_scope": 0, "ocr": 0, "ollama": 0, "summaries": 0}
    assert status["exit_code"] == 0 and status["finished"]
    assert status["source"] == "hub-release"
    assert status["new_ocr_records"] == 1 and status["new_summary_records"] == 2
    assert all(isinstance(s["seconds"], int) for s in status["steps"])

    for name in HUB_FILES:
        assert (job.root / "data" / name).read_text() == "fresh " + name + "\n"
    assert not (job.root / "data" / ".hub-download").exists()
    assert os.listdir(job.root / "d") == ["20261023-043000"]

    today = datetime.datetime.now(datetime.timezone.utc)
    gh = [c for c in job.calls if c.startswith("gh ")]
    assert len(gh) == 1 and "ne-contracts-hub-data-" in gh[0]
    # The Central date: equal to UTC's or one day behind it.
    tag_day = gh[0].split("ne-contracts-hub-data-")[1].split()[0]
    assert tag_day in {today.strftime("%Y-%m-%d"),
                       (today - datetime.timedelta(days=1)).strftime("%Y-%m-%d")}

    assert any(c.startswith("ollama serve") for c in job.calls)
    assert not os.path.exists(job.env["FAKE_OLLAMA_UP"] + ".fd9"), "the lock fd leaked into ollama"
    assert "serving" in (job.root / "logs" / "ollama_serve.log").read_text()
    # ...and the lock is free again once the run is over.
    with ocr_io.run_lock(str(job.root / "data" / ".ocr.lock")):
        pass


def test_the_ollama_log_is_appended_to_not_truncated(job):
    (job.root / "logs" / "ollama_serve.log").write_text("weeks of history\n")
    job.run()
    assert (job.root / "logs" / "ollama_serve.log").read_text().startswith("weeks of history\n")


def test_a_release_not_published_yet_exits_3_and_the_rest_still_runs(job):
    out = job.run(FAKE_GH_MODE="missing")
    assert out.returncode == 3
    assert "not published yet" in out.stdout
    assert steps(job.status())["fetch"] == 3
    assert steps(job.status())["summaries"] == 0
    for name in HUB_FILES:
        assert (job.root / "data" / name).read_text() == "old " + name + "\n"


def test_a_release_that_appears_during_the_wait_is_installed(job):
    """6, 8 and 9 Nov 2026: the nightly's release landed at about 05:10, 04:37 and 05:45
    Central, after this started at 04:30, and the whole run used the night
    before's data. Now it waits, and every try asks for the same night."""
    # Calls 1-3 find nothing: today's, the day before's, today's again. Then the day
    # before's is asked about again -- not published is not a final answer for it -- and
    # is found not to be tonight's (its stamps fail the gate), so today's is installed.
    out = job.run(FAKE_GH_LATE="3", NE_OCR_HUB_WAIT="60", NE_OCR_HUB_POLL="0")
    assert out.returncode == 0, out.stdout + out.stderr
    gh = [c for c in job.calls if c.startswith("gh ")]
    assert len(gh) == 5
    today = gh[0]
    assert gh[2] == today and gh[4] == today
    assert gh[1] == gh[3] != today and "--pattern scrape_meta.json.gz" in gh[1]
    assert out.stdout.count("not published yet") == 2
    assert steps(job.status())["fetch"] == 0
    for name in HUB_FILES:
        assert (job.root / "data" / name).read_text() == "fresh " + name + "\n"


def test_a_download_that_fails_then_works_during_the_wait_is_installed(job):
    out = job.run(FAKE_GH_LATE="1", FAKE_GH_LATE_MODE="network",
                  NE_OCR_HUB_WAIT="60", NE_OCR_HUB_POLL="0")
    assert out.returncode == 0, out.stdout + out.stderr
    assert (job.root / "data" / "nu_contracts.csv").read_text() == "fresh nu_contracts.csv\n"


def test_when_the_wait_runs_out_it_carries_on_with_the_old_data_and_exits_3(job):
    # Two seconds, not one: the deadline is in whole seconds, and a first try that
    # straddled a tick would otherwise use up a one-second wait on its own.
    out = job.run(FAKE_GH_MODE="missing", NE_OCR_HUB_WAIT="2", NE_OCR_HUB_POLL="1")
    assert out.returncode == 3
    gh = [c for c in job.calls if c.startswith("gh ")]
    assert gh.count(gh[0]) >= 2, "today's release is asked for again after a wait"
    assert "still not published after waiting 2s" in out.stdout
    assert steps(job.status())["summaries"] == 0, "the steps after it still run"
    for name in HUB_FILES:
        assert (job.root / "data" / name).read_text() == "old " + name + "\n"


def test_a_download_failure_is_not_mistaken_for_a_missing_release(job):
    assert job.run(FAKE_GH_MODE="network").returncode == 4


def test_gh_signed_out_gives_up_at_once_instead_of_waiting(job):
    """Signing in again is the only fix, so three hours of retries would only
    hold the OCR back."""
    out = job.run(FAKE_GH_MODE="auth", NE_OCR_HUB_WAIT="60", NE_OCR_HUB_POLL="0")
    assert out.returncode == 4
    assert len([c for c in job.calls if c.startswith("gh ")]) == 1
    assert "waiting will not fix it" in out.stdout
    assert steps(job.status())["summaries"] == 0, "the steps after it still run"
    for name in HUB_FILES:
        assert (job.root / "data" / name).read_text() == "old " + name + "\n"


def stamps_release(job, when):
    """Makes the release's scrape_meta.json real stamps, every dataset at `when`."""
    stamp = when.isoformat(timespec="seconds")
    meta = json.dumps({d: stamp for d in ("contract", "purchase-order", "state")})
    with gzip.open(job.release / "scrape_meta.json.gz", "wt") as f:
        f.write(meta)
    return meta


def tag_day(call):
    return datetime.date.fromisoformat(call.split("ne-contracts-hub-data-")[1].split()[0])


def gate_calls(job):
    return [c for c in job.calls if c.startswith("python scripts/nightly_gate.py ")]


def test_tonights_release_dated_the_day_before_is_used(job):
    """A nightly that runs on time publishes before midnight Central, so its
    release carries the day before's date and today's never appears. Its
    stamps are from 22:40 the day before, and it is used at any hour this
    starts: launchd runs a missed 04:30 job at the next wake, which can be
    after noon, and the gate judges by the night the step began in, not by
    the clock."""
    out = job.run(FAKE_GH_MODE="only-older", FAKE_GH_EVENING_STAMPS="1",
                  NE_OCR_HUB_WAIT="60", NE_OCR_HUB_POLL="0")
    assert out.returncode == 0, out.stdout + out.stderr
    gh = [c for c in job.calls if c.startswith("gh ")]
    # Today's, the day before's stamps alone, then the day before's in full.
    assert len(gh) == 3
    today = tag_day(gh[0])
    assert tag_day(gh[1]) == today - datetime.timedelta(days=1)
    assert "--pattern scrape_meta.json.gz" in gh[1]
    assert tag_day(gh[2]) == tag_day(gh[1]) and "--pattern *.gz" in gh[2]
    gate = gate_calls(job)
    assert len(gate) == 1 and gate[0].endswith(f"--now {today.isoformat()}T12:00:00+00:00")
    assert "published before midnight Central" in out.stdout
    assert steps(job.status())["fetch"] == 0
    meta = json.loads((job.root / "data" / "scrape_meta.json").read_text())
    assert meta["state"].startswith((today - datetime.timedelta(days=1)).isoformat() + "T22:40")
    assert (job.root / "data" / "nu_contracts.csv").read_text() == "fresh nu_contracts.csv\n"
    assert not (job.root / "data" / ".hub-probe").exists()


def test_a_failed_check_of_the_day_before_is_asked_again(job):
    """A dropped connection is not an answer: if the day before's release is
    tonight's, today's will never come, and giving up on it would wait three
    hours and then run on the night before's data."""
    out = job.run(FAKE_GH_MODE="only-older", FAKE_GH_SEQ="missing,network",
                  FAKE_GH_EVENING_STAMPS="1", NE_OCR_HUB_WAIT="60", NE_OCR_HUB_POLL="0")
    assert out.returncode == 0, out.stdout + out.stderr
    gh = [c for c in job.calls if c.startswith("gh ")]
    # Today's, the probe that fails, today's, the probe again, the full download.
    assert len(gh) == 5
    assert [("--pattern scrape_meta.json.gz" in c) for c in gh] == [False, True, False, True, False]
    assert "asking again at the next try" in out.stdout
    assert (job.root / "data" / "nu_contracts.csv").read_text() == "fresh nu_contracts.csv\n"


def test_a_failed_download_of_the_day_before_is_asked_again(job):
    out = job.run(FAKE_GH_MODE="only-older", FAKE_GH_SEQ="missing,ok,network",
                  FAKE_GH_EVENING_STAMPS="1", NE_OCR_HUB_WAIT="60", NE_OCR_HUB_POLL="0")
    assert out.returncode == 0, out.stdout + out.stderr
    gh = [c for c in job.calls if c.startswith("gh ")]
    # Today's, probe, download that fails; today's, probe, download.
    assert len(gh) == 6
    assert (job.root / "data" / "nu_contracts.csv").read_text() == "fresh nu_contracts.csv\n"


def test_a_day_before_release_it_never_reaches_is_a_download_failure(job):
    """Exit 4, not 3: a release was published, it just could not be fetched."""
    out = job.run(FAKE_GH_MODE="only-older", FAKE_GH_OLDER_MODE="network",
                  NE_OCR_HUB_WAIT="2", NE_OCR_HUB_POLL="1")
    assert out.returncode == 4
    probes = [c for c in job.calls if c.startswith("gh ") and "scrape_meta.json.gz" in c]
    assert len(probes) >= 2
    assert "still no release it could download after waiting 2s" in out.stdout
    assert steps(job.status())["summaries"] == 0, "the steps after it still run"
    for name in HUB_FILES:
        assert (job.root / "data" / name).read_text() == "old " + name + "\n"


def test_the_night_befores_release_dated_the_day_before_is_not_used(job):
    """The usual case: the day before's release is from a late run in its small
    hours, the night before's data. It fails the gate, which is a final answer:
    it is not asked about again while the wait for today's goes on."""
    stamps_release(job, datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=2))
    out = job.run(FAKE_GH_MODE="only-older", NE_OCR_HUB_WAIT="2", NE_OCR_HUB_POLL="1")
    assert out.returncode == 3
    gh = [c for c in job.calls if c.startswith("gh ")]
    probes = [c for c in gh if "scrape_meta.json.gz" in c]
    assert len(probes) == 1 and len(gh) > 2, "only its stamps, and only once"
    assert len(gate_calls(job)) == 1
    assert "still not published after waiting 2s" in out.stdout
    for name in HUB_FILES:
        assert (job.root / "data" / name).read_text() == "old " + name + "\n"
    assert not (job.root / "data" / ".hub-probe").exists()


def test_a_named_tag_is_never_swapped_for_the_day_before(job):
    out = job.run(FAKE_GH_MODE="missing", NE_OCR_HUB_TAG="ne-contracts-hub-data-2026-11-01")
    assert out.returncode == 3
    gh = [c for c in job.calls if c.startswith("gh ")]
    assert len(gh) == 1 and "ne-contracts-hub-data-2026-11-01" in gh[0]


def test_an_incomplete_release_replaces_nothing(job):
    (job.release / "scrape_meta.json.gz").unlink()
    out = job.run()
    assert out.returncode == 4
    for name in HUB_FILES:
        assert (job.root / "data" / name).read_text() == "old " + name + "\n"


def test_a_corrupt_asset_replaces_nothing(job):
    (job.release / "state_agencies.csv.gz").write_bytes(b"\x1f\x8b not really gzip")
    assert job.run().returncode == 4
    assert (job.root / "data" / "nu_contracts.csv").read_text() == "old nu_contracts.csv\n"


def test_the_first_failing_code_is_the_exit_code_and_later_steps_still_run(job):
    out = job.run(FAKE_OCR_EXIT="2", FAKE_SUMMARY_EXIT="1")
    assert out.returncode == 2
    assert steps(job.status())["ocr"] == 2
    assert steps(job.status())["summaries"] == 1
    assert job.status()["exit_code"] == 2


def test_a_failed_build_is_never_pruned_after(job):
    out = job.run(FAKE_BUILD_EXIT="1")
    assert out.returncode == 1
    assert "prune" not in steps(job.status())
    assert sorted(os.listdir(job.root / "d")) == ["20261001-000000", "20261023-043000"]


def test_a_second_run_while_one_holds_the_lock_does_nothing(job):
    (job.root / "logs" / "ocr_status.json").write_text('{"the": "run in progress"}')
    with ocr_io.run_lock(str(job.root / "data" / ".ocr.lock")):
        out = job.run()
    assert out.returncode == 75
    assert [c for c in job.calls if not c.startswith("python scripts/ocr_io.py lock")] == []
    assert json.loads((job.root / "logs" / "ocr_status.json").read_text()) == {"the": "run in progress"}


def test_local_scrape_is_still_available_on_request(job):
    out = job.run("--local-scrape")
    assert out.returncode == 0, out.stdout + out.stderr
    assert not [c for c in job.calls if c.startswith("gh ")]
    assert [c for c in job.calls if "scrape.py" in c] == [
        "python scripts/scrape.py contract --daily",
        "python scripts/scrape.py purchase-order --daily",
        "python scripts/scrape.py state --daily"]
    assert job.status()["source"] == "local-scrape"


def test_dry_run_runs_nothing(job):
    out = job.run("--dry-run")
    assert out.returncode == 0
    assert job.calls == []
    assert "--- ocr:" in out.stdout
    assert not (job.root / "logs" / "ocr_status.json").exists()


def test_a_good_night_publishes_both_files_and_asks_pages_to_rebuild(job):
    stamps_release(job, datetime.datetime.now(datetime.timezone.utc))
    out = job.run(NE_OCR_AUTO_PUBLISH="1")
    assert out.returncode == 0, out.stdout + out.stderr
    assert steps(job.status())["publish"] == 0
    assert "publish scope" in job.calls and "publish summaries" in job.calls
    dispatch = [c for c in job.calls if c.startswith("gh workflow run")]
    assert dispatch == ["gh workflow run pages.yml --repo diepjustin/ne-contracts --ref main"]


def test_publishing_is_on_unless_turned_off(job):
    stamps_release(job, datetime.datetime.now(datetime.timezone.utc))
    env = dict(job.env)
    del env["NE_OCR_AUTO_PUBLISH"]
    job.env.clear()
    job.env.update(env)
    out = job.run()
    assert out.returncode == 0, out.stdout + out.stderr
    assert "publish scope" in job.calls


def test_no_publish_when_tonights_release_was_not_installed(job):
    out = job.run(NE_OCR_AUTO_PUBLISH="1", FAKE_GH_MODE="missing")
    assert out.returncode == 3
    assert "publish" not in steps(job.status())
    assert not any(c.startswith("publish") or c.startswith("gh workflow") for c in job.calls)


def test_a_failed_summaries_step_still_publishes_scope(job):
    stamps_release(job, datetime.datetime.now(datetime.timezone.utc))
    out = job.run(NE_OCR_AUTO_PUBLISH="1", FAKE_SUMMARY_EXIT="1")
    assert out.returncode == 1
    assert "publish scope" in job.calls and "publish summaries" not in job.calls
    assert any(c.startswith("gh workflow run pages.yml") for c in job.calls)


def test_a_refused_publish_fails_the_run_and_skips_the_dispatch(job):
    stamps_release(job, datetime.datetime.now(datetime.timezone.utc))
    out = job.run(NE_OCR_AUTO_PUBLISH="1", FAKE_PUBLISH_scope_EXIT="3",
                  FAKE_PUBLISH_summaries_EXIT="3")
    assert out.returncode == 3
    assert steps(job.status())["publish"] == 3
    assert not any(c.startswith("gh workflow") for c in job.calls)


def test_a_dry_run_publishes_nothing(job):
    out = job.run("--dry-run", NE_OCR_AUTO_PUBLISH="1")
    assert out.returncode == 0
    assert not any(c.startswith("publish") or c.startswith("gh workflow") for c in job.calls)


def test_the_day_befores_release_published_late_is_still_found(job):
    """Since Dec 2026 a release is named for the night it scraped, so a nightly running
    late publishes tonight's under the day before's date while this waits. Not published
    yet is not a final answer for it: it is asked about again until it appears."""
    # today's (missing), the day before's probe (missing), today's, then the day before's
    # probe and download answer as published.
    out = job.run(FAKE_GH_MODE="only-older", FAKE_GH_SEQ="missing,missing,missing",
                  FAKE_GH_EVENING_STAMPS="1", NE_OCR_HUB_WAIT="60", NE_OCR_HUB_POLL="0")
    assert out.returncode == 0, out.stdout + out.stderr
    gh = [c for c in job.calls if c.startswith("gh ")]
    assert [("--pattern scrape_meta.json.gz" in c) for c in gh] == [False, True, False, True, False]
    assert (job.root / "data" / "nu_contracts.csv").read_text() == "fresh nu_contracts.csv\n"


def test_no_publish_when_the_installed_data_is_not_tonights(job):
    """M5: the release installed, but its stamps are two days old. Nothing is published."""
    stamps_release(job, datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=2))
    out = job.run(NE_OCR_AUTO_PUBLISH="1")
    assert "publish" not in steps(job.status())
    assert "does not say tonight's scrape finished" in out.stdout
    assert not any(c.startswith("publish") or c.startswith("gh workflow") for c in job.calls)
