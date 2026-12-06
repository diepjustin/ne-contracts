"""Rewrite the dataset CSVs to one row per record, by the rules the site already uses.

build_site.py publishes one row per record: the last of byte-for-byte copies, never an
Expired copy of a record that has an Active row (same Detail URL, or the same record under
an older vendor name), and the newest of two Expired copies. The CSVs keep every copy
(n14), so anyone summing the raw hub-data release -- ne-connect does -- counts the
superseded ones too: about $503M on 6 Nov 2026 (audit S2). This drops from the CSVs
exactly the rows the build drops, and nothing else, so the CSVs and the site agree.

What a dropped row said is not lost: the hub-data releases of the nights before keep it,
and since Oct 2026 --daily logs every amendment to changes.jsonl.

Dry run by default: prints what it would drop. --write rewrites the files.

Usage:
    python3 scripts/collapse_copies.py [--write] [CSV ...]
"""

import argparse
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import build_site  # noqa: E402


def collapse(path, write=False):
    """(rows kept, rows dropped, dollars dropped) for one CSV; rewrites it when `write`."""
    kept_at, twin_keys, active_urls, active_renamed = build_site.copies([path])
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        names = header
        out, dropped, amount = [], 0, 0.0
        for ordinal, row in enumerate(reader):
            r = dict(zip(names, row))
            keep, _values = kept_at[build_site.fingerprint_key(r)]
            drop = (keep != ordinal
                    or (r["Status"] == "Expired" and build_site.twin_key(r) in twin_keys)
                    or (r["Status"] == "Expired" and r["Detail URL"] in active_urls)
                    or (r["Status"] == "Expired" and r["Detail URL"]
                        and build_site.rename_identity(r) in active_renamed))
            if drop:
                dropped += 1
                amount += build_site.to_amount(r["Amount"])
            else:
                out.append(row)
    if write and dropped:
        tmp = path + ".tmp"
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(header)
            w.writerows(out)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    return len(out), dropped, amount


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--write", action="store_true", help="rewrite the CSVs (default: dry run)")
    parser.add_argument("csvs", nargs="*", help="default: the three dataset CSVs in data/")
    args = parser.parse_args(argv)
    paths = args.csvs or [p for p in build_site.DATA.values() if os.path.exists(p)]
    total = 0
    for path in paths:
        kept, dropped, amount = collapse(path, args.write)
        total += dropped
        verb = "dropped" if args.write else "would drop"
        print(f"{os.path.basename(path)}: {kept:,} rows kept, {dropped:,} superseded {verb} "
              f"(${amount:,.2f})")
    if not args.write and total:
        print("Dry run: nothing changed. Run again with --write to rewrite the CSVs.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
