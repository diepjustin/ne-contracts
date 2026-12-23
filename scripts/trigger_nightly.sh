#!/bin/bash
# Start tonight's GitHub nightly from this Mac, at once, instead of waiting for
# GitHub's scheduler.
#
# daily.yml's cron is set for 9:17 pm CST, but from mid-Nov 2026 GitHub started
# it 8-12 hours late, and on 1 and 2 Dec 17.6 and 22.8 hours late. The 1 Dec run
# began after noon and counted as the 1 Dec night, so the 30 Nov night got no
# scrape at all, with every run green. A workflow_dispatch starts within a
# minute, so the night's first run now comes from here. It sends gated=true, so
# it behaves exactly like a scheduled run: it skips a night already scraped, and
# the two cron entries stay as backups for a night this Mac is asleep or off.
#
# It also says so, with a notification, when the newest hub-data release is
# more than 36 hours old: the one check of the nightly that runs outside GitHub,
# for the case where no run starts at all and so nothing inside GitHub can
# complain.
#
# Run by launchd at 22:20 every evening (scripts/launchd/, see the README):
#
#     scripts/trigger_nightly.sh             # what launchd runs
#     scripts/trigger_nightly.sh --dry-run   # print what it would do
#
# Outside 6 pm-3 am Central (a run launchd held while the Mac slept) it only does
# the staleness check. Exits 0 when the dispatch was accepted or not due, 1 when
# it was refused, 2 when the newest release is stale. gh must be signed in with
# the workflow scope
# (`gh auth status` lists it; `gh auth refresh -s workflow` adds it).
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
# launchd's PATH lacks Homebrew, where gh lives.
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"

REPO="diepjustin/ne-contracts"
STALE_HOURS="${NE_NIGHTLY_STALE_HOURS:-36}"
DRY_RUN=0
for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
        -h|--help) sed -n '2,27p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown argument: $arg (try --help)" >&2; exit 64 ;;
    esac
done

notify() {
    echo "$1"
    if [ "$DRY_RUN" != "1" ] && command -v osascript >/dev/null 2>&1; then
        osascript -e "display notification \"$1\" with title \"ne-contracts nightly\"" || true
    fi
}

mkdir -p logs
echo "=== $(date) : starting tonight's nightly ==="

# launchd runs a job missed while the Mac slept at the next wake, which can be
# the next afternoon. A dispatch then would scrape early and count as that
# evening's night, which would then skip the evening's real scrape. So only
# between 6 pm and 3 am; outside that the cron entries cover the night.
hour=$(TZ=America/Chicago date +%H)
hour=${NE_NIGHTLY_HOUR:-$hour}
code=0
if [ "$((10#$hour))" -ge 3 ] && [ "$((10#$hour))" -lt 18 ]; then
    echo "it is ${hour}:00 Central, outside 18:00-03:00; leaving tonight to the cron entries"
elif [ "$DRY_RUN" = "1" ]; then
    echo "would run: gh workflow run daily.yml --repo $REPO --ref main -f gated=true"
elif gh workflow run daily.yml --repo "$REPO" --ref main -f gated=true; then
    echo "dispatched daily.yml (gated)"
else
    notify "Could not start tonight's scrape from this Mac. The cron backup may still run late."
    code=1
fi

# The newest hub-data release, and how old it is. By publishedAt, never createdAt:
# a release's createdAt is the date of the commit its tag points at, so with main
# unchanged since 6 Dec every release read as made that day, and on 23 Dec this
# said "396 hours old" the morning after the 21 Dec night was published.
newest=$(gh release list --repo "$REPO" --limit 100 --json tagName,publishedAt \
    --jq '[.[] | select(.tagName | startswith("ne-contracts-hub-data-"))] | sort_by(.publishedAt) | last | .publishedAt // empty' 2>/dev/null)
if [ -z "$newest" ]; then
    echo "could not read the release list; not judging staleness"
else
    age=$(python3 -c '
import datetime, sys
made = datetime.datetime.fromisoformat(sys.argv[1].replace("Z", "+00:00"))
print(int((datetime.datetime.now(datetime.timezone.utc) - made).total_seconds() // 3600))
' "$newest" 2>/dev/null)
    if [ -n "$age" ] && [ "$age" -ge "$STALE_HOURS" ]; then
        notify "The newest ne-contracts data release is ${age} hours old: no nightly has published since ${newest}."
        [ "$code" -eq 0 ] && code=2
    else
        echo "newest hub-data release: ${newest} (${age:-?} h old)"
    fi
fi
exit "$code"
