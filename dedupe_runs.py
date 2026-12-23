"""
Keep ONE run per company in the project logs and delete the rest.

Run from the project folder (next to app.py):

    python dedupe_runs.py            # DRY RUN: only lists what it would delete
    python dedupe_runs.py --apply    # actually deletes (asks you to type yes)

Rule, per company (name variants such as "Infosys" / "Infosys Limited" and
"Freshworks" / "Freshworks Inc." are treated as the same company):
  1. keep the most recent run that saved a final output (final_output_saved = True)
  2. if the company never produced one, keep its most recent run
Everything else is a duplicate.

For each deleted run it removes:
  - its row in outputs/metrics_log.csv
  - its rows in outputs/api_call_events.csv (pass --keep-events to leave these)
  - its saved JSON in outputs/results/*/ (file name ends with __<run_id first 8>.json)
Backups of both CSVs are made first (*.bak_<timestamp>.csv).
"""
import argparse
import csv
import glob
import os
import re
import shutil
from datetime import datetime

OUT = "outputs"
METRICS = os.path.join(OUT, "metrics_log.csv")
EVENTS = os.path.join(OUT, "api_call_events.csv")
SUFFIXES = r"\b(limited|ltd|inc|plc|corporation|pvt|private|llc|se)\b"


def norm(name):
    s = re.sub(r"\(.*?\)", "", name.lower()).replace("&", "and")
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(SUFFIXES, " ", s)
    return " ".join(s.split())


def read(path):
    with open(path, newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        return r.fieldnames, list(r)


def write(path, fields, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, restval="")
        w.writeheader()
        w.writerows(rows)


def saved(r):
    return str(r.get("final_output_saved", "")).strip().lower() == "true"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="really delete (default is a dry run)")
    ap.add_argument("--keep-events", action="store_true", help="do not delete api_call_events rows")
    args = ap.parse_args()

    fields, rows = read(METRICS)
    groups = {}
    for r in rows:
        groups.setdefault(norm(r["company"]), []).append(r)

    keep, drop = [], []
    for key, rs in groups.items():
        rs = sorted(rs, key=lambda r: r["start_time"], reverse=True)
        pool = [r for r in rs if saved(r)] or rs
        keep.append(pool[0])
        drop += [r for r in rs if r is not pool[0]]

    print(f"{len(rows)} rows, {len(groups)} companies -> keep {len(keep)}, delete {len(drop)}\n")
    print("DELETE:")
    for r in sorted(drop, key=lambda r: (norm(r["company"]), r["start_time"])):
        print(f"  {r['company'][:42]:42} {r['run_id'][:8]}  {r['start_time'][:16]}  "
              f"saved={'Y' if saved(r) else 'N'}  fit={r.get('fit_strength') or '-'}  "
              f"failed_stage={r.get('failed_stage') or '-'}")
    never = [r for r in keep if not saved(r)]
    if never:
        print("\nNever produced an output (their single kept row is a failed run):")
        for r in never:
            print(f"  {r['company']}  ({r.get('failed_stage') or 'failed'})")

    if not args.apply:
        print("\nDRY RUN - nothing deleted. Re-run with --apply to delete.")
        return
    if input(f"\nDelete these {len(drop)} runs? Type yes: ").strip().lower() != "yes":
        print("Cancelled. Nothing deleted.")
        return

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    for p in (METRICS, EVENTS):
        if os.path.isfile(p):
            shutil.copy2(p, p.replace(".csv", f".bak_{stamp}.csv"))

    ids = {r["run_id"] for r in drop}
    write(METRICS, fields, [r for r in rows if r["run_id"] not in ids])

    if os.path.isfile(EVENTS) and not args.keep_events:
        ef, erows = read(EVENTS)
        kept = [r for r in erows if r["run_id"] not in ids]
        write(EVENTS, ef, kept)
        print(f"Removed {len(erows) - len(kept)} API event row(s).")

    n_json = 0
    for r in drop:
        for path in glob.glob(os.path.join(OUT, "results", "*", f"*__{r['run_id'][:8]}.json")):
            os.remove(path)
            n_json += 1
    print(f"Removed {len(drop)} metrics row(s) and {n_json} result JSON file(s). "
          f"Backups: *.bak_{stamp}.csv")


if __name__ == "__main__":
    main()
