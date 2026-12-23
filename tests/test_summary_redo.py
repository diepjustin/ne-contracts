"""scripts/run_summary_redo.sh: the loop that redoes the AI summaries around the nightly.

What matters is that it never holds data/.ocr.lock when the 04:30 job wants it, that
a busy lock makes it wait rather than fail, and that it stops once nothing is left.
The Python step is a stand-in that logs its arguments; nothing calls Ollama.
"""

import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "run_summary_redo.sh")

FAKE_PY = """#!/bin/bash
echo "$*" >> "$FAKE_LOG"
case "$*" in
  *--status*)
    n=$(cat "$FAKE_LEFT")
    echo "TOTAL_OCR_TEXT=10 documents"
    echo "DONE=10  REMAINING=0  RETRY=0  REDO=$n"
    ;;
  *--hours*)
    echo 0 > "$FAKE_LEFT"
    ;;
esac
"""


def run(tmp_path, left, hm, timeout=20):
    fake = tmp_path / "py"
    fake.write_text(FAKE_PY)
    fake.chmod(0o755)
    (tmp_path / "left").write_text(str(left))
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name in ("curl", "ollama"):   # Ollama "answers"; nothing is served
        (bindir / name).write_text("#!/bin/bash\nexit 0\n")
        (bindir / name).chmod(0o755)
    env = dict(os.environ, NE_PYTHON=str(fake), FAKE_LOG=str(tmp_path / "log"),
               FAKE_LEFT=str(tmp_path / "left"), NE_REDO_NOW_HM=hm, NE_REDO_BUSY_SLEEP="0",
               PATH=f"{bindir}:{os.environ['PATH']}")
    proc = subprocess.run([SCRIPT], env=env, capture_output=True, text=True, timeout=timeout)
    log = (tmp_path / "log").read_text().splitlines() if (tmp_path / "log").exists() else []
    return proc, log


def test_it_runs_slices_until_nothing_is_left_then_exits_0(tmp_path):
    proc, log = run(tmp_path, left=5, hm="1300")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "nothing left to redo" in proc.stdout
    assert any("--redo --workers 1 --hours" in line for line in log)


def test_with_nothing_left_it_never_asks_the_model(tmp_path):
    proc, log = run(tmp_path, left=0, hm="1300")
    assert proc.returncode == 0
    assert not any("--hours" in line for line in log)


def test_it_starts_no_slice_in_the_nightlys_window(tmp_path):
    """03:45-05:00 Central: a slice holding the lock at 04:30 makes the nightly exit 75."""
    try:
        run(tmp_path, left=5, hm="0415", timeout=3)
    except subprocess.TimeoutExpired:
        pass
    log = (tmp_path / "log").read_text().splitlines() if (tmp_path / "log").exists() else []
    assert log == []
