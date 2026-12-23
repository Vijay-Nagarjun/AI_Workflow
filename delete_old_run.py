"""
Delete one old run (e.g. the pre-fix Marico row) from the project's logs.

Run from the project folder:
    python delete_old_run.py "Marico Limited" --fit none

It looks in outputs/metrics_log.csv for rows whose company matches (and,
optionally, whose fit_strength matches), shows them, and asks you to confirm.
For each confirmed row it removes:
  1. the row in outputs/metrics_log.csv
  2. that run's rows in outputs/api_call_events.csv (so no orphan run_ids)
  3. that run's saved JSON in outputs/results/<batch>/ (file name ends with
     __<first 8 chars of run_id>.json)
Backups of both CSVs are made first (*.bak_<timestamp>.csv).
"""
import argparse
import csv
import glob
import os
import shutil
from datetime import datetime

OUT = "outputs"
METRICS = os.path.join(OUT, "metrics_log.csv")
EVENTS = os.path.join(OUT, "api_call_events.csv")


def read(path):
    with open(path, newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        return r.fieldnames, list(r)


def write(path, fields, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, restval="")
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("company", help='company name as logged, e.g. "Marico Limited"')
    ap.add_argument("--fit", default=None, help="only rows with this fit_strength (none/weak/strong)")
    args = ap.parse_args()

    fields, rows = read(METRICS)
    hits = [
        r for r in rows
        if r["company"].strip().lower() == args.company.strip().lower()
        and (args.fit is None or r.get("fit_strength", "").lower() == args.fit.lower())
    ]
    if not hits:
        print("No matching rows. Nothing deleted.")
        return

    print(f"Found {len(hits)} matching row(s):\n")
    for r in hits:
        print(f"  run_id={r['run_id'][:8]}  company={r['company']}  fit={r.get('fit_strength') or '-'}  "
              f"skipped={r.get('email_skipped') or '-'}  started={r['start_time']}")
    if input("\nDelete these runs (metrics row, API events, result JSON)? Type yes: ").strip().lower() != "yes":
        print("Cancelled. Nothing deleted.")
        return

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    for p in (METRICS, EVENTS):
        if os.path.isfile(p):
            shutil.copy2(p, p.replace(".csv", f".bak_{stamp}.csv"))

    ids = {r["run_id"] for r in hits}
    write(METRICS, fields, [r for r in rows if r["run_id"] not in ids])

    if os.path.isfile(EVENTS):
        ef, erows = read(EVENTS)
        kept = [r for r in erows if r["run_id"] not in ids]
        write(EVENTS, ef, kept)
        print(f"Removed {len(erows) - len(kept)} API event row(s).")

    for r in hits:
        for path in glob.glob(os.path.join(OUT, "results", "*", f"*__{r['run_id'][:8]}.json")):
            os.remove(path)
            print(f"Deleted {path}")

    print(f"Removed {len(hits)} metrics row(s). Backups saved with .bak_{stamp}.csv suffix.")


if __name__ == "__main__":
    main()