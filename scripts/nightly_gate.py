"""Has tonight's scrape already finished? The idempotent gate at the top of daily.yml.

daily.yml has two cron entries, both off the hour, and both fire every night. The first one
to get through scrapes; the second is a backup. This decides which: it reads a
scrape_meta.json -- in the workflow, the one in the newest ne-contracts-hub-data-* release,
which every run that had a usable data/ publishes -- and exits 0 ("already done, skip")
only when all three datasets have a stamp at or after the start of tonight's night:

    python3 scripts/nightly_gate.py --meta /tmp/gate/scrape_meta.json

Any other outcome exits non-zero, and the workflow then scrapes: a dataset unfinished, the
file missing or unreadable, or this check failing in any way. Running twice is harmless
(--daily resumes and the release is replaced); skipping a night is the failure this
project keeps having, so every doubt resolves to "run".

A night starts at **6 pm America/Chicago**, and lasts until 6 pm the next day. It started
at noon until Dec 2026, when the scheduler began starting the nightly 8-23 hours late: the
1 Dec run began at 2:55 pm, counted as the 1 Dec night, and the 30 Nov night got no scrape
at all. Under a 6 pm line that run is the 30 Nov night's, as it was meant to be, and a
manual run in the afternoon no longer uses up the coming evening's night either (audit N1).
The night's first run now comes from the Mac at 10:20 pm (scripts/trigger_nightly.sh), well
inside the window; the cron entries are backups. Two things that look simpler both lose
real nights:

- "Which cron entry fired" (what this replaced, ci-07/sc-03): at today's delays the
  14 Mar 2027 spring-forward makes both entries skip, and the night is lost with two
  green runs.
- "Is there a release dated today (Chicago)": the release is dated when it is made, so a
  scrape that ran at 3 am on the 23rd makes a release dated the 23rd, and an on-time
  10:17 pm run on the 23rd would then find "today's" release and skip the whole night.

The same test, one dataset at a time, is what lets each scrape step of a run the gate let
through skip a dataset that an earlier run already finished tonight -- a backup retrying an
unfinished state dataset used to re-read contract and purchase-order from scratch:

    python3 scripts/nightly_gate.py --meta data/scrape_meta.json --dataset contract --now "$RUN_STARTED"

`--missed --meta <release's scrape_meta.json>` exits 1, naming them, when a whole night
before tonight went by with no dataset finishing -- the scheduler starting the nightly so late
that it counted as the next night. daily.yml turns that into an error at the end of the run.

And `--night-start --now "$RUN_STARTED"` prints when tonight began, for the last step's
check_scrape_stamps.py --since: a dataset skipped that way finished before this run
started, but not before tonight did.

Standard library only (zoneinfo needs the system tz database, which ubuntu-latest and
macOS have), because it runs before setup-python.
"""
import argparse
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import check_scrape_stamps  # noqa: E402

CHICAGO = "America/Chicago"


NIGHT_HOUR = 18


def night_start(now):
    """The most recent 6 pm in Chicago at or before `now` (an aware datetime), as an aware datetime."""
    from zoneinfo import ZoneInfo

    local = now.astimezone(ZoneInfo(CHICAGO))
    start = local.replace(hour=NIGHT_HOUR, minute=0, second=0, microsecond=0)
    if local < start:
        # Aware arithmetic is wall-clock arithmetic, and zoneinfo works out the offset for the
        # new date; no DST change happens anywhere near 6 pm (they fall at 2 am).
        start -= datetime.timedelta(days=1)
    return start


def missed_nights(stamps, now):
    """The night starts, oldest first, that passed with no dataset finishing at all.

    Judged from the newest stamp of the three, before this run scrapes anything: if
    even that one is older than the start of last night, last night (and any before it
    back to that stamp's) went by without a finished scrape. In Dec 2026 GitHub started
    the cron 17.6 h late on 1 Dec, after the noon line nights then began at, so that run
    counted as the 1 Dec night and the 30 Nov night got no scrape at all, while every run
    stayed green.
    """
    tonight = night_start(now)
    moments = [check_scrape_stamps.parse_time(v) for v in stamps.values()]
    if not moments:
        return []
    newest = max(moments)
    missed = []
    night = tonight - datetime.timedelta(days=1)
    while newest < night:
        missed.append(night)
        night -= datetime.timedelta(days=1)
    return sorted(missed)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Exit 0 only if every dataset already finished tonight.")
    parser.add_argument("--meta", help="a scrape_meta.json, e.g. from the newest hub-data release")
    parser.add_argument("--dataset", action="append", choices=check_scrape_stamps.DATASETS,
                        help="judge only this dataset (repeatable; default: all three)")
    parser.add_argument("--night-start", action="store_true",
                        help="print when tonight began, as ISO-8601, and exit 0")
    parser.add_argument("--missed", action="store_true",
                        help="exit 1, naming them, if any night before tonight passed with no "
                             "dataset finishing (judged from --meta's newest stamp); 0 otherwise")
    parser.add_argument("--now", default=None,
                        help="ISO-8601 with an offset, e.g. when the run started (default: the clock)")
    args = parser.parse_args(argv)
    if not args.meta and not args.night_start:
        parser.error("--meta is required unless --night-start is given")
    datasets = args.dataset or list(check_scrape_stamps.DATASETS)

    try:
        now = (check_scrape_stamps.parse_time(args.now) if args.now
               else datetime.datetime.now(datetime.timezone.utc))
        since = night_start(now)
        if args.night_start:
            print(since.isoformat())
            return 0
        if args.missed:
            stamps, unreadable = check_scrape_stamps.read_stamps(args.meta)
            if unreadable:
                print(f"cannot tell whether a night was missed: {unreadable}", file=sys.stderr)
                return 0
            gone = missed_nights(stamps, now)
            if not gone:
                return 0
            print("no scrape finished in the night(s) beginning "
                  + ", ".join(n.date().isoformat() for n in gone)
                  + f" (newest stamp {max(stamps.values())})")
            return 1
        stamps, unreadable = check_scrape_stamps.read_stamps(args.meta)
        found = [(d, why) for d, why in check_scrape_stamps.problems(stamps, since, unreadable)
                 if d in datasets]
    except Exception as e:  # noqa: BLE001 -- any doubt means "run"
        print(f"gate check failed ({type(e).__name__}: {e}); running to be safe")
        return 2

    if found:
        # Plain lines, not ::error -- a night that still needs its scrape is the normal case.
        print(f"tonight's night began {since.isoformat()}; not finished yet, so this run scrapes:")
        for dataset, why in found:
            print(f"  {dataset}: {why}")
        return 1
    print(f"tonight's night began {since.isoformat()}, and "
          f"{'every dataset has' if len(datasets) > 1 else 'it has'} finished since:")
    for dataset in datasets:
        print(f"  {dataset}: {stamps[dataset]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
