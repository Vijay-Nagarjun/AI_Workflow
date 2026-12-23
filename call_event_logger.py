"""
Phase 2 fix (Issue 1): ground-truth log of every actual outbound HTTP
request, written by http_utils.post_json_with_retry itself -- the one
place every Tavily and OpenRouter call actually passes through.

One row per attempt (including retries), so api_calls_total in
metrics_log.csv can be a real count derived from this log, instead of a
hand-maintained multiplier in main.py that silently drifts from the
code whenever a new call site is added upstream.
"""
import csv
import os
from datetime import datetime, timezone

OUTPUT_DIR = "outputs"
API_EVENTS_LOG_PATH = os.path.join(OUTPUT_DIR, "api_call_events.csv")

# "What I'd add" Section A -- per-stage cost breakdown. Single source of
# truth for both metrics_logger's estimated_cost_usd and
# build_dashboard.py's "Cost by Stage" sheet, which groups
# api_call_events.csv by `operation` (disambiguation_search,
# disambiguation_llm, research_search, classification, email_draft,
# quality_check, grounding_check) and multiplies by the PROVIDER each
# operation actually used. Both providers are genuinely $0/call right
# now (Tavily free tier, OpenRouter :free model tag) -- update these if
# that changes, rather than treating $0 as a permanent assumption.
PROVIDER_COST_PER_CALL = {
    "tavily": 0.0,
    "openrouter": 0.0,
    "unknown": 0.0,
}

FIELDNAMES = [
    "run_id", "provider", "operation", "endpoint",
    "attempt_number", "success", "status_code", "error", "timestamp",
]


def log_event(row: dict) -> None:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    file_exists = os.path.isfile(API_EVENTS_LOG_PATH)
    with open(API_EVENTS_LOG_PATH, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES, extrasaction="ignore")
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def count_calls_for_run(run_id: str) -> dict:
    """
    Real counts for one run_id, read back from api_call_events.csv:
      - logical_api_operations: distinct calls made (each logical call
        has exactly one row with attempt_number == 1, however many
        retry rows follow it)
      - http_attempts_total: every attempt, retries included

    Keeping these two separate (per Issue 1's note) matters: a spike in
    http_attempts_total with logical_api_operations flat means the
    *providers* got flaky, not that the pipeline is doing more work.
    """
    logical_ops = 0
    attempts_total = 0
    if not os.path.isfile(API_EVENTS_LOG_PATH):
        return {"logical_api_operations": 0, "http_attempts_total": 0}
    with open(API_EVENTS_LOG_PATH, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("run_id") != run_id:
                continue
            attempts_total += 1
            if row.get("attempt_number") == "1":
                logical_ops += 1
    return {"logical_api_operations": logical_ops, "http_attempts_total": attempts_total}