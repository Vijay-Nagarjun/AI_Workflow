"""
Shared pipeline logic between main.py (CLI) and app.py (Streamlit).

Phase 2 fix (Issue 8): previously only main.py called metrics_logger --
running `streamlit run app.py` produced zero rows in metrics_log.csv,
because app.py called search_company/classify_company/write_email
directly. Both entry points now route through the functions here, so
the same instrumentation, save path, and metrics row shape are produced
regardless of which UI triggered the run.

Split into two stages rather than one function that blocks for human
input, because Streamlit can't pause mid-script waiting for a button
click the way a CLI's input() can:
  - disambiguate_stage(): raw name -> candidate list
  - research_classify_and_draft_stage(): chosen candidate -> full result
main.py calls both back-to-back in one Python call (its own
pick_candidate() does the blocking input()). app.py calls the first in
its "input" stage and the second in its "result" stage, carrying
metrics_row across Streamlit reruns via st.session_state.

Phase 2 fix (Issue 9): each stage wraps its own calls and records
failed_stage / error_type / error_message onto metrics_row before
re-raising as PipelineStageFailed, so a caller can show (and a
dashboard can group) WHERE and WHY a run stopped, not just which
boolean columns stayed False. error_message is truncated and never
includes request bodies or API keys.

"Smaller improvements" applied here:
  - Durations are measured with time.perf_counter() (monotonic), not
    time.time() (wall clock, affected by NTP/DST adjustments);
    start_time/end_time stay as human-readable UTC timestamps for
    reading, separate from the perf_counter delta used for duration.
  - All timestamps are UTC, not naive local time.
  - save_result() names files by company + a run_id suffix inside a
    per-batch folder, so repeat runs of the same company (Section 6B's
    repeat-run stability experiment explicitly needs this) don't
    overwrite each other's output.
"""
import json
import os
import re
import time
from datetime import datetime, timezone

from call_event_logger import count_calls_for_run
from classifier import classify_company
from disambiguator import resolve_company
from email_writer import write_email
from metrics_logger import log_row
from search import search_company

# Fit gate: which classifier fit verdicts skip email drafting entirely.
# "weak" still drafts an (honest, low-confidence) email but is flagged
# needs_review; add "weak" here to skip those as well.
SKIP_EMAIL_FOR_FIT = {"none"}

OUTPUT_DIR = "outputs"
RESULTS_DIR = os.path.join(OUTPUT_DIR, "results")
ERROR_MESSAGE_MAX_LEN = 300


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_filename(name: str) -> str:
    safe = re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_")
    return safe or "unknown"


class PipelineStageFailed(RuntimeError):
    """Raised by a stage function after it has already recorded
    failed_stage/error_type/error_message onto metrics_row. Callers
    should catch this one type, call finalize(metrics_row, ...), and show
    `e.stage` / `str(e)` to the user -- no need to re-derive what failed."""

    def __init__(self, stage: str, original: Exception):
        self.stage = stage
        self.original = original
        super().__init__(f"[{stage}] {original}")


def _record_failure(metrics_row: dict, stage: str, error: Exception, error_type: str = None) -> None:
    metrics_row["failed_stage"] = stage
    metrics_row["error_type"] = error_type or type(error).__name__
    metrics_row["error_message"] = str(error)[:ERROR_MESSAGE_MAX_LEN]


def new_metrics_row(raw_name: str, batch: str, sampling_bucket: str = "") -> dict:
    """Call once per company, before any stage runs. The returned dict is
    mutated in place by the stage functions and must be passed to
    finalize() exactly once, however the run ends.

    sampling_bucket (Issue 14) is the company list's INTENDED group
    (e.g. "SI", "ISV", "Enterprise"), kept separate from account_type
    (the classifier's actual prediction) -- a blank default is fine for
    ad hoc/interactive runs (e.g. the Streamlit UI) that have no
    predetermined sampling design.
    """
    import uuid

    return {
        "run_id": uuid.uuid4().hex,
        "batch": batch,
        "company": raw_name,
        "sampling_bucket": sampling_bucket,
        "account_type": "",
        "fit_strength": "",
        "disambiguation_passed": False,
        "search_success": False,
        "classification_valid": False,
        "email_generated": False,
        "quality_checked": False,
        "grounding_checked": False,
        "quality_pass_first_try": "",
        "grounding_pass_first_try": "",
        "quality_score_first_try": "",
        "quality_score_final": "",
        "regeneration_count": "",
        "quality_regeneration_count": "",
        "grounding_regeneration_count": "",
        "grounding_flags_count": "",
        "grounding_flags_count_final": "",
        "grounding_rewrites_count": "",
        "final_quality_passed": "",
        "final_grounding_passed": "",
        "final_validation_passed": "",
        "ready_to_send": "",
        "needs_review": "",
        "email_skipped": False,
        "final_output_saved": False,
        "failed_stage": "",
        "error_type": "",
        "error_message": "",
        "logical_api_operations": 0,
        "http_attempts_total": 0,
        "estimated_cost_usd": 0.0,
        "start_time": _utc_now_iso(),
        "end_time": "",
        "duration_seconds": "",
        "human_wait_seconds": 0,
        "agent_duration_seconds": "",
    }


def _mean(scores: list):
    scores = [s for s in scores if s is not None]
    return round(sum(scores) / len(scores), 2) if scores else None


def disambiguate_stage(raw_name: str, metrics_row: dict):
    """raw name -> list of candidates. Raises PipelineStageFailed on failure."""
    try:
        result = resolve_company(raw_name, run_id=metrics_row["run_id"])
    except Exception as e:
        _record_failure(metrics_row, "disambiguation", e)
        raise PipelineStageFailed("disambiguation", e) from e
    metrics_row["disambiguation_passed"] = True
    return result.candidates


def research_classify_and_draft_stage(candidate, metrics_row: dict, banned_closers: set):
    """
    chosen candidate -> full result dict (search + classify + draft, NOT
    saved yet -- see save_result). Returns None (not an exception) for
    the "no search results at all" case, since that's a real funnel
    drop-off rather than an error worth a stack trace; everything else
    that goes wrong raises PipelineStageFailed.
    """
    run_id = metrics_row["run_id"]
    metrics_row["company"] = candidate.full_name

    try:
        search_results = search_company(
            candidate.full_name, descriptor=candidate.descriptor,
            run_id=run_id, operation="research_search",
            focus_platforms=True,
        )
    except Exception as e:
        _record_failure(metrics_row, "search", e)
        raise PipelineStageFailed("search", e) from e
    if not search_results:
        _record_failure(
            metrics_row, "search",
            RuntimeError(f"No search results for '{candidate.full_name}'"),
            error_type="no_results",
        )
        return None
    metrics_row["search_success"] = True

    try:
        classification = classify_company(candidate.full_name, search_results, run_id=run_id)
    except Exception as e:
        _record_failure(metrics_row, "classification", e)
        raise PipelineStageFailed("classification", e) from e
    metrics_row["classification_valid"] = True
    metrics_row["account_type"] = classification.get("account_type", "")
    fit_strength = classification.get("fit_strength", "strong")
    metrics_row["fit_strength"] = fit_strength

    # ---- Fit gate: no evidence of fit -> don't draft an email at all ----
    if fit_strength in SKIP_EMAIL_FOR_FIT:
        metrics_row["email_skipped"] = True
        metrics_row["needs_review"] = True
        metrics_row["ready_to_send"] = False
        return {
            "company": candidate.full_name,
            "descriptor": candidate.descriptor,
            "timestamp": _utc_now_iso(),
            "search_results": search_results,
            "classification": classification,
            "fit_strength": fit_strength,
            "email": "",
            "quality": {},
            "grounding": {},
            "regeneration_rounds": 0,
            "final_validation_passed": False,
            "ready_to_send": False,
            "needs_review": True,
            "email_skipped": True,
            "skip_reason": (
                f"Fit gate: classifier judged fit_strength='{fit_strength}' "
                "(the sources positively show no link to SAP, Salesforce, NetSuite, "
                "Microsoft D365, ServiceNow or Workday), so no email was drafted."
            ),
        }

    try:
        draft = write_email(
            candidate.full_name, classification, search_results, banned_closers, run_id=run_id
        )
    except Exception as e:
        _record_failure(metrics_row, "email_generation", e)
        raise PipelineStageFailed("email_generation", e) from e

    metrics_row["email_generated"] = True
    metrics_row["quality_checked"] = True
    metrics_row["grounding_checked"] = True
    metrics_row["quality_pass_first_try"] = draft.get("quality_pass_first_try", "")
    metrics_row["grounding_pass_first_try"] = draft.get("grounding_pass_first_try", "")
    metrics_row["final_quality_passed"] = draft.get("final_quality_passed", "")
    metrics_row["final_grounding_passed"] = draft.get("final_grounding_passed", "")
    metrics_row["final_validation_passed"] = draft.get("final_validation_passed", "")
    validated = bool(draft.get("final_validation_passed", False))
    metrics_row["ready_to_send"] = validated and fit_strength == "strong"
    metrics_row["needs_review"] = (not validated) or fit_strength != "strong"
    metrics_row["quality_score_final"] = draft.get("quality_score_final", "")
    metrics_row["quality_regeneration_count"] = draft.get("quality_regeneration_count", "")
    metrics_row["grounding_regeneration_count"] = draft.get("grounding_regeneration_count", "")
    metrics_row["grounding_flags_count_final"] = draft.get("grounding_flags_count_final", "")
    metrics_row["grounding_rewrites_count"] = draft.get("grounding_rewrites_count", "")

    first_quality = draft.get("first_round_quality", {})
    metrics_row["quality_score_first_try"] = _mean([
        first_quality.get("specificity_score"),
        first_quality.get("relevance_score"),
        first_quality.get("tone_score"),
    ])
    metrics_row["regeneration_count"] = draft["rounds"] - 1
    metrics_row["grounding_flags_count"] = len(
        draft.get("first_round_grounding", {}).get("ungrounded_claims", [])
    )

    return {
        "company": candidate.full_name,
        "descriptor": candidate.descriptor,
        "timestamp": _utc_now_iso(),
        "search_results": search_results,
        "classification": classification,
        "email": draft["email"],
        "quality": draft["quality"],
        "grounding": draft["grounding"],
        "regeneration_rounds": draft["rounds"],
        "final_validation_passed": draft.get("final_validation_passed", False),
        "fit_strength": fit_strength,
        "ready_to_send": metrics_row["ready_to_send"],
        "needs_review": metrics_row["needs_review"],
        "email_skipped": False,
    }


def save_result(company_name: str, result: dict, metrics_row: dict):
    """
    Writes the JSON, and sets final_output_saved based on whether that
    write actually succeeded (Issue 2) -- independent of whether the
    output was validated (Issue 10; still saved for inspection either
    way). Filed under outputs/results/<batch>/<company>__<run_id>.json
    so repeat runs of the same company never overwrite each other --
    required for the repeat-run stability experiment (Section 6B) and
    generally safer for keeping execution history.
    """
    try:
        batch_dir = os.path.join(RESULTS_DIR, _safe_filename(metrics_row.get("batch", "")))
        os.makedirs(batch_dir, exist_ok=True)
        run_id_short = metrics_row["run_id"][:8]
        safe_name = _safe_filename(company_name)
        path = os.path.join(batch_dir, f"{safe_name}__{run_id_short}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2)
        metrics_row["final_output_saved"] = True
        return path
    except OSError as e:
        _record_failure(metrics_row, "save", e)
        metrics_row["final_output_saved"] = False
        return None


def finalize(metrics_row: dict, start_perf: float) -> None:
    """Call exactly once per company, however the run ends (success,
    early return, or exception). `start_perf` must be a
    time.perf_counter() reading taken when new_metrics_row() was called.
    If the caller measured a human disambiguation-pick wait and set
    metrics_row["human_wait_seconds"] before calling this, duration is
    split into that wait plus agent_duration_seconds."""
    call_counts = count_calls_for_run(metrics_row["run_id"])
    metrics_row["logical_api_operations"] = call_counts["logical_api_operations"]
    metrics_row["http_attempts_total"] = call_counts["http_attempts_total"]

    from call_event_logger import PROVIDER_COST_PER_CALL  # local import: dashboard-only dependency otherwise
    # Still a simple total here (per-provider breakdown is Section 6A's
    # "Cost by Stage" dashboard sheet, built from api_call_events.csv
    # directly rather than widening this row with a column per stage).
    metrics_row["estimated_cost_usd"] = round(
        call_counts["logical_api_operations"] * PROVIDER_COST_PER_CALL.get("openrouter", 0.0), 4
    )

    metrics_row["end_time"] = _utc_now_iso()
    duration = round(time.perf_counter() - start_perf, 2)
    metrics_row["duration_seconds"] = duration
    human_wait = metrics_row.get("human_wait_seconds") or 0
    metrics_row["agent_duration_seconds"] = round(duration - human_wait, 2)
    log_row(metrics_row)