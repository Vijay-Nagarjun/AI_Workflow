"""
Phase 2 metrics logger.

Appends one row per company to outputs/metrics_log.csv. This is
additive observability only -- it does not change what the pipeline
does, only what gets recorded about each run.

Phase 2 fixes applied here (see pipeline.py / email_writer.py for where
most of these are actually computed):
  Issue 1  -- logical_api_operations / http_attempts_total, real counts
              read back from outputs/api_call_events.csv.
  Issue 2  -- final_output_saved, only True once save actually succeeds.
  Issue 3  -- code_version, so a batch label can't be mistaken for proof
              of which implementation ran.
  Issue 5  -- disambiguation_passed / email_generated / quality_checked /
              grounding_checked / quality_pass_first_try /
              grounding_pass_first_try for a monotonic funnel with
              first-try rates kept as separate diagnostics.
  Issue 9  -- failed_stage / error_type / error_message.
  Issue 10 -- final_quality_passed / final_grounding_passed /
              final_validation_passed, computed from the actual last
              regeneration round.
  Issue 11 -- quality_regeneration_count / grounding_regeneration_count
              (WHY a regeneration happened; these can both be True for
              the same round, so they are diagnostic signals, not
              addends of regeneration_count).
  Issue 12 -- quality_score_final, grounding_flags_count_final,
              grounding_rewrites_count.
  Issue 14 -- sampling_bucket (the company list's intended group),
              kept separate from account_type (the classifier's actual
              prediction), so the two can be compared instead of
              conflated.

Fit gate (this revision) -- fit_strength, ready_to_send, needs_review and
email_skipped were added. Existing metrics_log.csv files from the earlier
schema must be converted once with:  python migrate_metrics_log.py

"Smaller improvements" applied here:
  - human_wait_seconds / agent_duration_seconds: duration_seconds is
    wall-clock time including any human disambiguation pick in the CLI
    picker or the Streamlit UI; human_wait_seconds is that wait,
    measured separately, so agent_duration_seconds = duration_seconds -
    human_wait_seconds is a meaningful *agent* execution-time figure.
  - Logging schema validation: if outputs/metrics_log.csv already
    exists from an older schema version (this project's columns have
    changed across every phase-2 batch), log_row() now refuses to
    silently append misaligned columns -- see _validate_existing_header.

Cost assumptions are in call_event_logger.PROVIDER_COST_PER_CALL -- the
selected OpenRouter model is controlled by OPENROUTER_MODEL_PRIMARY, so
update the cost assumptions if you select a paid model/provider. Tavily's
free tier is $0/call up to its monthly cap. A full
per-stage cost breakdown lives in build_dashboard.py's "Cost by Stage"
sheet, built directly from outputs/api_call_events.csv, not from columns
here -- that keeps this row-per-company log from growing a column per
pipeline stage.
"""
import csv
import os
import subprocess

OUTPUT_DIR = "outputs"
METRICS_LOG_PATH = os.path.join(OUTPUT_DIR, "metrics_log.csv")

FIELDNAMES = [
    "run_id",
    "batch",                      # cohort tag you pass via --batch -- a label only, see code_version
    "code_version",               # git short hash if available, else "unversioned" -- what actually ran
    "company",
    "sampling_bucket",            # Issue 14: your intended sampling group (SI/ISV/Enterprise/""), not the classifier's output
    "account_type",                # the classifier's actual prediction -- compare against sampling_bucket
    "fit_strength",                # classifier's fit verdict for Lab0's six platforms: strong / weak / none
    "disambiguation_passed",
    "search_success",
    "classification_valid",
    "email_generated",            # a draft exists, regardless of whether it eventually passed checks
    "quality_checked",
    "grounding_checked",
    "quality_pass_first_try",     # diagnostic KPI, not a funnel stage -- see build_dashboard.py
    "grounding_pass_first_try",   # diagnostic KPI, not a funnel stage
    "quality_score_first_try",    # mean of the 3 round-1 axis scores, blank if email step never ran
    "quality_score_final",        # Issue 12: mean of the 3 LAST-round axis scores
    "regeneration_count",         # rounds - 1 (0 = accepted on first try)
    "quality_regeneration_count", # Issue 11: rounds triggered at least partly by a quality problem
    "grounding_regeneration_count",  # Issue 11: rounds triggered at least partly by a grounding problem
    "grounding_flags_count",       # ungrounded claims found on round 1 (the hallucination signal)
    "grounding_flags_count_final", # Issue 12: ungrounded claims remaining on the LAST round
    "grounding_rewrites_count",     # Issue 12: round-1 claims no longer flagged by the final round
    "final_quality_passed",       # Issue 10: real outcome of the LAST round, not assumed True
    "final_grounding_passed",     # Issue 10: real outcome of the LAST round, not assumed True
    "final_validation_passed",    # Issue 10: final_quality_passed AND final_grounding_passed
    "ready_to_send",              # final_validation_passed AND fit_strength == "strong"
    "needs_review",               # weak fit, OR failed validation (blank if the run never got that far)
    "email_skipped",              # True when the fit gate skipped drafting (fit_strength == "none")
    "final_output_saved",         # JSON actually written to disk -- independent of validation passing
    "failed_stage",               # Issue 9: disambiguation / search / classification / email_generation / save / "" if no failure
    "error_type",                 # Issue 9: exception class name, or a short code like "no_results"
    "error_message",              # Issue 9: truncated, no API keys or full request bodies
    "logical_api_operations",     # distinct calls made (Issue 1)
    "http_attempts_total",        # every HTTP attempt including retries (Issue 1)
    "estimated_cost_usd",
    "start_time",
    "end_time",
    "duration_seconds",
    "human_wait_seconds",         # wall-clock time spent waiting on a human disambiguation pick
    "agent_duration_seconds",     # duration_seconds - human_wait_seconds
]


def _get_code_version() -> str:
    try:
        return (
            subprocess.check_output(
                ["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL
            )
            .decode()
            .strip()
        )
    except Exception:
        return "unversioned"


CODE_VERSION = _get_code_version()


class MetricsSchemaMismatch(RuntimeError):
    pass


def _validate_existing_header() -> None:
    """
    "Smaller improvements" -- Logging schema validation. This project's
    metrics_log.csv columns have changed in every phase-2 batch so far;
    appending new-schema rows under an old-schema header would silently
    misalign every column a reader opens later. Refuse instead of
    guessing.
    """
    if not os.path.isfile(METRICS_LOG_PATH):
        return
    with open(METRICS_LOG_PATH, newline="", encoding="utf-8") as f:
        existing_header = next(csv.reader(f), [])
    if existing_header and existing_header != FIELDNAMES:
        raise MetricsSchemaMismatch(
            f"{METRICS_LOG_PATH} was written by an older/different schema "
            f"({len(existing_header)} columns vs {len(FIELDNAMES)} expected). "
            "Rename or delete that file before running again -- appending now "
            "would misalign columns rather than add rows."
        )


def log_row(row: dict) -> None:
    """row should contain the keys in FIELDNAMES; missing keys write blank.
    code_version is filled in automatically if the caller didn't set it."""
    row.setdefault("code_version", CODE_VERSION)
    row.setdefault("sampling_bucket", "")
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    _validate_existing_header()
    file_exists = os.path.isfile(METRICS_LOG_PATH)
    with open(METRICS_LOG_PATH, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES, extrasaction="ignore")
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)