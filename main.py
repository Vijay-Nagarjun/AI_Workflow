"""
Full pipeline, end to end (CLI entry point):
company name -> resolve/disambiguate -> pick candidate -> search ->
classify -> write+self-correct email -> save to outputs/results/<batch>/

Phase 2: the actual stage logic lives in pipeline.py, shared with app.py
(Streamlit) -- see Issue 8. This file is the CLI-shaped wrapper: it does
the blocking terminal input() for disambiguation (something app.py
can't do, since Streamlit reruns the whole script instead of pausing),
then calls the same shared stage functions app.py uses.

Run with a --batch tag so you can separate cohorts, e.g.:
    python main.py --batch post_fix_v2

IMPORTANT (Issue 3): this script, as it stands in this repo, already
includes the grounding checker and the self-correction loops. Running
it under a "pre_fix" label does NOT reproduce your original, pre-fix
pipeline -- it only reproduces this code with a different label. Every
row is stamped with code_version (a git short hash, or "unversioned")
so a batch label can never be mistaken for proof of which
implementation produced it.

Issue 15 -- two separate experiments, not one blended comparison:
    python main.py --companies regression --batch pre_fix_regression   (run your OLD code on these)
    python main.py --companies regression --batch post_fix_regression  (then this code, same companies)
    python main.py --companies full --batch post_fix_benchmark          (broader 28-company benchmark, this code only)
--companies regression uses the SAME named companies (including the
documented Titan International / CRED failure cases) on both
implementations, so quality/grounding differences can't be explained
away by one batch happening to have easier companies. --companies full
(the default) is the broader operational benchmark -- don't use it to
draw before/after conclusions, only to characterize current performance
across a wider sample.
"""
import argparse
import json
import time

from pathlib import Path
from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent
load_dotenv(PROJECT_DIR / ".env", override=True)

import pipeline

# Issue 14: sampling_bucket is YOUR intended group for each company --
# kept separate from account_type (the classifier's own prediction) so
# the two can be compared. Infosys BPM and Accenture India were
# originally placed under Enterprise End-User; both are services firms,
# so they're grouped under SI here instead, per that review.
COMPANIES_FULL = [
    # Systems Integrators (SI) -- includes Infosys BPM / Accenture India (moved from Enterprise, Issue 14)
    ("Persistent Systems", "SI"), ("Mphasis", "SI"), ("Hexaware", "SI"),
    ("LTIMindtree", "SI"), ("Coforge", "SI"), ("Birlasoft", "SI"),
    ("Mastek", "SI"), ("Cyient", "SI"), ("Zensar Technologies", "SI"),
    ("Sonata Software", "SI"), ("Infosys BPM", "SI"), ("Accenture India", "SI"),
    # ISVs (independent software vendors)
    ("Freshworks", "ISV"), ("Zoho", "ISV"), ("Darwinbox", "ISV"),
    ("Chargebee", "ISV"), ("Postman", "ISV"), ("BrowserStack", "ISV"),
    ("Innovaccer", "ISV"), ("Icertis", "ISV"), ("Druva", "ISV"), ("Whatfix", "ISV"),
    # Enterprise end-users
    ("Titan Company", "Enterprise"), ("Godrej Industries", "Enterprise"),
    ("Asian Paints", "Enterprise"), ("Tata Steel", "Enterprise"),
    ("Mahindra & Mahindra", "Enterprise"), ("Bajaj Auto", "Enterprise"),
]

# Issue 15, Experiment A: the SAME small set, including the documented
# failure cases, so a before/after run is a controlled comparison, not
# a comparison across two different samples.
COMPANIES_REGRESSION = [
    ("Titan International", "Enterprise"),
    ("CRED", "ISV"),
]

COMPANY_SETS = {"full": COMPANIES_FULL, "regression": COMPANIES_REGRESSION}


def pick_candidate(raw_name: str, metrics_row: dict):
    """Terminal picker: resolves candidates, prints them, returns the chosen one.
    Times its own blocking input() separately (human_wait_seconds) so
    duration_seconds doesn't silently credit/blame the agent for how long
    a human took to pick."""
    candidates = pipeline.disambiguate_stage(raw_name, metrics_row)

    if len(candidates) == 1:
        return candidates[0]

    print(f"\n'{raw_name}' could refer to more than one organization:")
    for i, c in enumerate(candidates, 1):
        print(f"  {i}. {c.full_name} -- {c.descriptor} (confidence {c.confidence:.2f})")

    wait_start = time.perf_counter()
    try:
        while True:
            choice = input(f"Pick 1-{len(candidates)}: ").strip()
            if choice.isdigit() and 1 <= int(choice) <= len(candidates):
                return candidates[int(choice) - 1]
            print("Not a valid choice, try again.")
    finally:
        metrics_row["human_wait_seconds"] = round(time.perf_counter() - wait_start, 2)


def run_pipeline_for_company(raw_name: str, sampling_bucket: str, banned_closers: set, batch: str) -> dict:
    print(f"\n{'=' * 50}\nProcessing: {raw_name}\n{'=' * 50}")
    start_perf = time.perf_counter()
    metrics_row = pipeline.new_metrics_row(raw_name, batch, sampling_bucket=sampling_bucket)
    result = None

    try:
        print("0. Resolving company identity...")
        candidate = pick_candidate(raw_name, metrics_row)
        print(f"   Using: {candidate.full_name} ({candidate.descriptor})")

        print("1-3. Searching, classifying, drafting (self-correcting on generic phrasing and invented facts)...")
        result = pipeline.research_classify_and_draft_stage(candidate, metrics_row, banned_closers)
        if result is None:
            print("   No search results found. Skipping.")
            return None

        if result.get("email_skipped"):
            print(f"   SKIPPED: {result['skip_reason']} Saving the research for inspection.")
        elif result["fit_strength"] == "weak":
            print(
                "   NOTE: weak fit -- an exploratory email was drafted, but it is "
                "marked needs_review and is not counted as ready to send."
            )

        if not result.get("email_skipped") and not result["final_validation_passed"]:
            print(
                "   NOTE: email generated but did not pass final quality/grounding "
                "checks within MAX_ROUNDS -- saving for inspection, not counting as "
                "a validated output (Issue 10)."
            )

        pipeline.save_result(result["company"], result, metrics_row)
        return result

    except pipeline.PipelineStageFailed as e:
        print(f"   FAILED at stage '{e.stage}': {e.original}")
        return None

    finally:
        pipeline.finalize(metrics_row, start_perf)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--batch",
        default="unlabeled_batch",
        help=(
            "Cohort tag for this run, e.g. post_fix_v2. Do NOT use a 'pre_fix' "
            "label with this script -- it already contains the grounding-checker "
            "fix. See the module docstring."
        ),
    )
    parser.add_argument(
        "--companies",
        choices=list(COMPANY_SETS.keys()),
        default="full",
        help=(
            "'regression' = the small, same-companies-both-ways set (Titan "
            "International, CRED) for a controlled before/after comparison "
            "(Issue 15, Experiment A). 'full' (default) = the broader 28-company "
            "operational benchmark (Experiment B) -- don't use this one to draw "
            "before/after conclusions."
        ),
    )
    args = parser.parse_args()

    if "pre_fix" in args.batch.lower() or "prefix" in args.batch.lower():
        print(
            "\n*** WARNING: this codebase already includes the grounding-checker "
            "fix and self-correction loops. Labeling this run '"
            f"{args.batch}' does NOT make it a pre-fix run -- it is the current "
            "implementation under a misleading label. Use historical outputs for "
            "the real pre-fix dataset. See main.py's module docstring. ***\n"
        )

    companies = COMPANY_SETS[args.companies]
    banned_closers: set = set()
    for company, sampling_bucket in companies:
        try:
            result = run_pipeline_for_company(company, sampling_bucket, banned_closers, args.batch)
            if result and result.get("email_skipped"):
                print(f"\n--- {result['company']}: no email drafted ({result['skip_reason']}) ---")
            elif result:
                print(f"\n--- EMAIL for {result['company']} (fit: {result['fit_strength']}) ---\n{result['email']}")
                print(f"\n--- QUALITY ---\n{json.dumps(result['quality'], indent=2)}")
        except Exception as e:
            print(f"ERROR processing {company}: {e}")
            continue

    print(f"\n\nDone. Check '{pipeline.OUTPUT_DIR}/metrics_log.csv' and '{pipeline.OUTPUT_DIR}/api_call_events.csv'.")