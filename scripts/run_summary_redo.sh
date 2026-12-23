#!/bin/bash
# Re-summarize every OCR'd document with the current model, in half-hour slices,
# around the nightly job. Started by hand on the Mac, left running until it is done:
#
#     caffeinate -is nohup scripts/run_summary_redo.sh >> logs/summary_redo.log 2>&1 &
#     scripts/run_summary_redo.sh --status     # how many are left, then exit
#
# Why slices: generate_ai_summaries.py holds data/.ocr.lock while it runs, and the
# 04:30 job (run_ocr_catchup.sh) exits 75 and skips the night if it finds the lock
# taken. So no slice starts from 03:45 to 05:00 Central, and a slice that finds the
# lock busy (the nightly, a publish run by hand) waits ten minutes and asks again.
#
# Why at all: on 23 Dec 2026 Justin chose to move the summaries from
# llama3.1:8b to gemma3:12b and redo the 84,660 that are not cancelled or
# deleted notices (the notice rule answers those without the model). At 10.1 s a
# document that is about ten days of the Mac doing nothing else; see
# generate_ai_summaries.py for the comparison. Each slice appends, the newest
# record for a token is what the build publishes, and the nightly publishes the
# file as usual, so the site moves over a slice at a time.
#
# Exits 0 when nothing is left to redo.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
# launchd's and nohup's PATH may lack Homebrew, where ollama lives.
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"

PY="${NE_PYTHON:-venv/bin/python3}"
SLICE_HOURS="${NE_REDO_SLICE_HOURS:-0.5}"
BUSY_SLEEP="${NE_REDO_BUSY_SLEEP:-600}"
LOCK_BUSY=75

remaining() {
    "$PY" scripts/generate_ai_summaries.py --redo --status | sed -n 's/.*REDO=\([0-9,]*\).*/\1/p' | tr -d ,
}

if [ "${1:-}" = "--status" ]; then
    "$PY" scripts/generate_ai_summaries.py --redo --status
    exit $?
fi

quiet_hours() {
    # 03:45-05:00 in Chicago, whatever zone the Mac is set to.
    local hm
    hm=${NE_REDO_NOW_HM:-$(TZ=America/Chicago date +%H%M)}
    hm=$((10#$hm))
    [ "$hm" -ge 345 ] && [ "$hm" -lt 500 ]
}

ollama_up() {
    curl -s --max-time 5 http://localhost:11434/api/version > /dev/null 2>&1
}

start_ollama() {
    ollama_up && return 0
    echo "starting ollama serve (OLLAMA_NUM_PARALLEL=1)..."
    OLLAMA_NUM_PARALLEL=1 nohup ollama serve >> logs/ollama_serve.log 2>&1 &
    disown
    local i
    for i in $(seq 1 60); do
        ollama_up && return 0
        sleep 1
    done
    echo "ollama did not answer within 60s"
    return 1
}

mkdir -p logs
while true; do
    if quiet_hours; then
        echo "$(date): the nightly's window; waiting"
        sleep 300
        continue
    fi
    left=$(remaining)
    code=$?
    if [ "$code" -eq "$LOCK_BUSY" ] || [ -z "$left" ]; then
        echo "$(date): lock busy or status unreadable (exit $code); waiting"
        sleep "$BUSY_SLEEP"
        continue
    fi
    if [ "$left" -eq 0 ]; then
        echo "$(date): nothing left to redo"
        exit 0
    fi
    if ! start_ollama; then
        sleep "$BUSY_SLEEP"
        continue
    fi
    echo "=== $(date): slice of ${SLICE_HOURS}h, $left left ==="
    "$PY" scripts/generate_ai_summaries.py --redo --workers 1 --hours "$SLICE_HOURS"
    code=$?
    if [ "$code" -eq "$LOCK_BUSY" ]; then
        sleep "$BUSY_SLEEP"
    elif [ "$code" -ne 0 ]; then
        # Exit 2 is a slice where most requests failed (Ollama down, out of memory);
        # 1 is a refusal to start. Neither fixes itself in seconds.
        echo "$(date): slice exited $code; waiting before the next"
        sleep "$BUSY_SLEEP"
    fi
done
