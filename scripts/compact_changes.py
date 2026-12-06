"""Drop repeated entries from data/changes.jsonl and name each change's agency as the CSVs do.

Two problems with the log as --daily wrote it until Dec 2026 (audit D4 and S4):

  * Until late Oct 2026 an amended row was never rewritten, so the same move was logged
    again every night: on 5 Dec 2026, 28,424 of 32,262 entries were repeats. The README
    said to fold on `key` and keep the last, which also threw away every earlier real
    change to the same field -- 3,838 changes on 1,747 keys.
  * `entity` was the search grid's spelling (DEPT OF HEALTH & HUMAN SVCS, STATE WIDE),
    which matches the CSVs' Entity Name for about 15% of changes.

After this every line is one change, in the order seen: an entry is dropped only when its
key's previous entry already went from the same value to the same value. Its entity
becomes the Entity Name of the CSV row holding its Detail URL, where one does. Safe to run
every night: a log already compact is left byte for byte as it was.

Usage:
    python3 scripts/compact_changes.py [data/changes.jsonl]
"""

import csv
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSVS = ("nu_contracts.csv", "nu_purchase_orders.csv", "state_agencies.csv")


def compact(entries):
    """The entries with each key's consecutive repeats dropped, first kept."""
    last = {}
    kept = []
    for entry in entries:
        move = (entry.get("from"), entry.get("to"))
        if last.get(entry.get("key")) == move:
            continue
        last[entry.get("key")] = move
        kept.append(entry)
    return kept


def entity_names(urls, data_dir):
    """{Detail URL: Entity Name} for the URLs asked about, from the dataset CSVs."""
    names = {}
    for name in CSVS:
        path = os.path.join(data_dir, name)
        if not os.path.exists(path):
            continue
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            next(reader, None)
            for r in reader:
                if len(r) > 9 and r[9] in urls:
                    names[r[9]] = r[3]
    return names


def main(argv):
    path = argv[1] if len(argv) > 1 else os.path.join(ROOT, "data", "changes.jsonl")
    if not os.path.exists(path):
        print(f"{path} does not exist: nothing to compact.")
        return 0
    with open(path, encoding="utf-8") as f:
        raw = f.read()
    lines = [line for line in raw.splitlines() if line.strip()]
    entries = []
    for i, line in enumerate(lines):
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            if i == len(lines) - 1:
                print(f"{path}: dropping a partial last line, what a killed run leaves behind.")
                continue
            print(f"::error::{path} line {i + 1} is not JSON; leaving the file alone.")
            return 1

    kept = compact(entries)
    names = entity_names({e.get("detail_url") for e in kept if e.get("detail_url")},
                         os.path.dirname(path))
    renamed = 0
    for entry in kept:
        name = names.get(entry.get("detail_url"))
        if name and entry.get("entity") != name:
            entry["entity"] = name
            renamed += 1

    out = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in kept)
    if out == raw:
        print(f"{path}: {len(kept):,} changes, already compact.")
        return 0
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(out)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    print(f"{path}: {len(entries):,} entries -> {len(kept):,} changes "
          f"({len(entries) - len(kept):,} repeats dropped); {renamed:,} agency names set to the CSVs'.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
