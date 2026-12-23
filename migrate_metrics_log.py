"""
One-off migration: upgrade outputs/metrics_log.csv to the current schema.

The fit gate added four columns (fit_strength, ready_to_send, needs_review,
email_skipped). metrics_logger.log_row() deliberately refuses to append to a
file with an older header, so run this once:

    python migrate_metrics_log.py

What it does:
  1. Copies the existing file to outputs/metrics_log.backup_<timestamp>.csv
  2. Rewrites outputs/metrics_log.csv with the new header; every old row keeps
     its values, and the new columns are left BLANK for old rows (they were
     produced before the fit gate existed, so there is no real value to fill in).

It refuses to run if the old file has columns it does not recognise, rather
than silently dropping data.
"""
import csv
import os
import shutil
from datetime import datetime

from metrics_logger import FIELDNAMES, METRICS_LOG_PATH


def main() -> None:
    if not os.path.isfile(METRICS_LOG_PATH):
        print(f"{METRICS_LOG_PATH} not found -- nothing to migrate.")
        return

    with open(METRICS_LOG_PATH, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        old_header = reader.fieldnames or []
        rows = list(reader)

    if old_header == FIELDNAMES:
        print("Already on the current schema -- nothing to do.")
        return

    unknown = [c for c in old_header if c not in FIELDNAMES]
    if unknown:
        raise SystemExit(
            f"Refusing to migrate: old file has columns this version doesn't know: {unknown}. "
            "Migrating would drop that data. Move the file aside manually instead."
        )

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = METRICS_LOG_PATH.replace(".csv", f".backup_{stamp}.csv")
    shutil.copy2(METRICS_LOG_PATH, backup)

    with open(METRICS_LOG_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES, extrasaction="ignore", restval="")
        writer.writeheader()
        writer.writerows(rows)

    added = [c for c in FIELDNAMES if c not in old_header]
    print(f"Migrated {len(rows)} rows. Backup: {backup}")
    print(f"New columns (blank for old rows): {added}")


if __name__ == "__main__":
    main()
