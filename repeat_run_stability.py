"""
Section 6B -- repeat-run stability experiment.

Runs the SAME small set of companies multiple times each, under the
same config, and reports how much the pipeline's output varies run to
run for an identical input. This is a separate, deliberate experiment --
not something main.py's batch runs give you for free, since main.py
runs each company once.

Each repeat uses a FRESH banned_closers set (not shared across repeats
of the same company) so that the email-closer-banning mechanism doesn't
itself force variation between repeats; any variation you see here is
the model's own stochastic behavior, not an artifact of that mechanism.
Each repeat is saved under its own run_id-suffixed filename (see
pipeline.save_result), so nothing overwrites a prior repeat.

What this measures, and an honest limitation of each:
  - Classification consistency: % of repeats whose account_type matches
    the most common (mode) account_type for that company.
  - Platform identification consistency: average pairwise Jaccard
    similarity of the predicted platforms set across repeats.
  - Pain-point consistency: average pairwise text-overlap ratio
    (difflib.SequenceMatcher) between pain_point strings across repeats.
    This is lexical overlap, not semantic equivalence -- two pain points
    that say the same thing in different words will score low here.
  - Email semantic similarity: same difflib-based text-overlap ratio
    applied to the full email body. This environment has no embedding
    model available, so "semantic" here really means "textual" -- if
    you have access to an embedding API, swap _text_similarity() for
    cosine similarity on embeddings for a truer semantic measure.
  - Quality-score variation: standard deviation of quality_score_final
    across repeats (0 if only one repeat produced a score).

Usage:
    python repeat_run_stability.py --companies "Persistent Systems,Freshworks,Titan Company" --repeats 3
    python repeat_run_stability.py  # defaults to a 5-company sample, 3 repeats each
"""
import argparse
import difflib
import statistics
import time
from collections import Counter

import pandas as pd

import pipeline

DEFAULT_COMPANIES = [
    "Persistent Systems", "Freshworks", "Titan Company", "Zoho", "Hexaware",
]
BATCH_TAG = "stability_check"
OUTPUT_PATH = "outputs/stability_report.csv"


def _text_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _mean_pairwise(items: list, fn) -> float:
    pairs = [(items[i], items[j]) for i in range(len(items)) for j in range(i + 1, len(items))]
    if not pairs:
        return 1.0
    return round(sum(fn(a, b) for a, b in pairs) / len(pairs), 3)


def run_company_repeats(company_name: str, repeats: int) -> list:
    """Returns a list of result dicts, one per successful repeat (skips
    repeats that fail before reaching the email-draft stage)."""
    results = []
    for i in range(repeats):
        print(f"  repeat {i + 1}/{repeats}...")
        start_perf = time.perf_counter()
        metrics_row = pipeline.new_metrics_row(company_name, BATCH_TAG)
        try:
            candidates = pipeline.disambiguate_stage(company_name, metrics_row)
            candidate = candidates[0]  # unattended: always take the top candidate
            result = pipeline.research_classify_and_draft_stage(candidate, metrics_row, set())
            if result is not None and not result.get("email_skipped"):
                pipeline.save_result(result["company"], result, metrics_row)
                result["_quality_score_final"] = metrics_row.get("quality_score_final")
                results.append(result)
        except pipeline.PipelineStageFailed as e:
            print(f"    repeat {i + 1} failed at '{e.stage}': {e.original}")
        finally:
            pipeline.finalize(metrics_row, start_perf)
    return results


def analyze_company(company_name: str, results: list) -> dict:
    if len(results) < 2:
        return {
            "company": company_name,
            "successful_repeats": len(results),
            "classification_consistency": None,
            "platform_consistency": None,
            "pain_point_consistency": None,
            "email_text_similarity": None,
            "quality_score_stdev": None,
            "note": "fewer than 2 successful repeats -- can't measure consistency",
        }

    account_types = [r["classification"].get("account_type", "") for r in results]
    mode_type, mode_count = Counter(account_types).most_common(1)[0]
    classification_consistency = round(mode_count / len(account_types), 3)

    platform_sets = [set(r["classification"].get("platforms", []) or []) for r in results]
    platform_consistency = _mean_pairwise(platform_sets, _jaccard)

    pain_points = [r["classification"].get("pain_point", "") for r in results]
    pain_point_consistency = _mean_pairwise(pain_points, _text_similarity)

    emails = [r["email"] for r in results]
    email_similarity = _mean_pairwise(emails, _text_similarity)

    scores = [r["_quality_score_final"] for r in results if r.get("_quality_score_final") is not None]
    quality_stdev = round(statistics.stdev(scores), 3) if len(scores) >= 2 else 0.0

    return {
        "company": company_name,
        "successful_repeats": len(results),
        "classification_consistency": classification_consistency,
        "platform_consistency": platform_consistency,
        "pain_point_consistency": pain_point_consistency,
        "email_text_similarity": email_similarity,
        "quality_score_stdev": quality_stdev,
        "note": "",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--companies", default=None, help="Comma-separated company names.")
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()

    companies = (
        [c.strip() for c in args.companies.split(",") if c.strip()]
        if args.companies else DEFAULT_COMPANIES
    )

    rows = []
    for company in companies:
        print(f"\n=== {company} ({args.repeats} repeats) ===")
        results = run_company_repeats(company, args.repeats)
        rows.append(analyze_company(company, results))

    report = pd.DataFrame(rows)
    report.to_csv(OUTPUT_PATH, index=False)
    print(f"\nWrote {OUTPUT_PATH}")
    print(report.to_string(index=False))