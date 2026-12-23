"""
Step 4: Outreach email generator.

Two independent validation checks run on each draft:

1. Quality check:
   - Measures specificity, relevance and tone.
   - Separates genuine blocking issues from advisory wording suggestions.
   - Advisory generic phrases do NOT automatically trigger regeneration.

2. Grounding check:
   - Checks factual claims against the account intel and research.
   - Unsupported factual claims remain a hard failure.

Regeneration happens only when:
   - A genuine blocking quality issue exists, OR
   - A quality score is below MIN_ACCEPTABLE_SCORE, OR
   - The grounding checker finds ungrounded claims.

The email is accepted when all quality requirements and grounding
requirements pass.

Closing lines already used earlier in a batch are banned to reduce
repetitive CTAs across companies.
"""

import os

from model_config import OPENROUTER_MODEL
import math
from typing import Optional

from dotenv import load_dotenv

from grounding_checker import check_grounding
from lab0_facts import LAB0_FACTS
from llm_json_text import call_llm_text
from quality_checker import WEAK_FIT_RELEVANCE_CAP, check_email_quality


load_dotenv()

OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY")
MODEL = OPENROUTER_MODEL

MAX_ROUNDS = 3
MIN_ACCEPTABLE_SCORE = 7  # Minimum required on each quality axis.


BASE_SYSTEM_PROMPT = f"""You are writing a cold outreach email on behalf of Lab0.

{LAB0_FACTS}

Write a cold email (under 120 words) that:

- Opens with something specific to the company's work.
- Names a relevant pain the company is likely to experience.
- Connects that pain to what Lab0 does in one sentence.
- Ends with a low-friction ask connected to a SPECIFIC detail from
  the account intel, such as a named platform, recent signal or pain point.
- Sounds natural, credible and genuinely personalised.

Avoid generic phrases and unnecessary sales language.

Do not invent company-specific details just to make the email sound
personalised.

GROUNDING RULE:

Only state a specific, checkable detail (a dollar figure, date,
percentage, named plant, location, project, deal or case-study statistic)
if it is explicitly provided in the account intel or raw search snippets.

If you do not have a concrete detail, make the point in general terms.

An invented fact that the recipient can disprove is worse than
a less specific sentence.

If the account intel says this is a weak fit or that no implementation
signal was found, do not invent specifics to make the company seem
like a strong prospect. Write an honest, lower-confidence email.

Do NOT use:
- "I hope this finds you well"
- "reaching out"
- "synergy"
- "leverage"

Do not force unusual wording simply to avoid common business expressions.

Return ONLY the email text, with no subject line or extra commentary.
"""


# ---------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------

def _as_string_list(value) -> list[str]:
    """
    Convert checker output into a consistent list of non-empty strings.
    Handles None, strings and lists safely.
    """

    if value is None:
        return []

    if isinstance(value, str):
        value = [value]

    if not isinstance(value, (list, tuple, set)):
        value = [value]

    return [
        str(item).strip()
        for item in value
        if item is not None and str(item).strip()
    ]


def _parse_score(value) -> Optional[float]:
    """
    Parse and validate an individual quality score.

    Missing or invalid scores are treated as failures.
    This avoids accidentally passing an email because a score was absent.
    """

    try:
        score = float(value)
    except (TypeError, ValueError):
        return None

    if not math.isfinite(score) or not 0 <= score <= 10:
        return None

    return score


def _get_quality_scores(quality: dict) -> dict:
    """Read and validate all three quality scores."""

    return {
        "specificity": _parse_score(
            quality.get("specificity_score")
        ),
        "relevance": _parse_score(
            quality.get("relevance_score")
        ),
        "tone": _parse_score(
            quality.get("tone_score")
        ),
    }


def _score_thresholds(fit_strength: str) -> dict:
    """Per-axis pass marks. For weak/none fits the quality checker caps
    relevance at WEAK_FIT_RELEVANCE_CAP, so the relevance pass-mark drops to
    match -- otherwise such an email could never pass and would burn every
    round. It is still flagged for review, and blocking issues + grounding
    still apply in full."""
    relevance_min = (
        MIN_ACCEPTABLE_SCORE
        if fit_strength == "strong"
        else min(MIN_ACCEPTABLE_SCORE, WEAK_FIT_RELEVANCE_CAP)
    )
    return {
        "specificity": MIN_ACCEPTABLE_SCORE,
        "relevance": relevance_min,
        "tone": MIN_ACCEPTABLE_SCORE,
    }


def _scores_meet_thresholds(score_data: dict, thresholds: dict) -> bool:
    """True only if every axis is present and meets its own pass-mark."""
    return all(
        score_data.get(axis) is not None and score_data[axis] >= minimum
        for axis, minimum in thresholds.items()
    )


def _format_scores(scores: dict) -> list:
    """Format scores for readable logs and return values."""

    return [
        scores.get("specificity"),
        scores.get("relevance"),
        scores.get("tone"),
    ]


def _build_user_prompt(
    company_name: str,
    classification: dict,
    search_results: list[dict],
    banned_closers: set[str],
    feedback: Optional[str],
) -> str:

    snippets_text = "\n\n".join(
        (
            f"Source: {r.get('url', '')}\n"
            f"Content: {r.get('content', '')}"
        )
        for r in search_results
    )

    prompt = f"""Company: {company_name}

Account intel (research brief):
- Account type: {classification.get('account_type')}
- Likely platforms: {', '.join(classification.get('platforms', []))}
- Likely pain: {classification.get('pain_point')}
- Decision-maker title to address:
  {classification.get('decision_maker_title')}
- Recent signal: {classification.get('recent_signal')}
- Fit with Lab0 (from research): {classification.get('fit_strength', 'strong')}

Raw search snippets (the only other source of specific facts):

{snippets_text}

Write the email to the
{classification.get('decision_maker_title')}
at {company_name}.

Use the company-specific research meaningfully.
Do not simply insert the company name into a reusable template.

Do not introduce unsupported facts or exaggerated outcomes.
"""

    if classification.get("fit_strength", "strong") != "strong":

        prompt += (
            "\nIMPORTANT: the research found this is a "
            f"{classification.get('fit_strength')} fit. Do NOT state or "
            "imply that this company runs, implements or struggles with "
            "SAP, Salesforce, NetSuite, D365, ServiceNow or Workday unless "
            "a raw snippet directly says so, and do not hedge such a "
            "claim with words like 'likely' or 'probably'. Write a short, "
            "honest, exploratory email built only on what the intel "
            "actually shows, and ask whether implementation work is on "
            "their radar rather than assuming it is.\n"
        )

    if banned_closers:

        bullets = "\n".join(
            f'- "{c}"'
            for c in sorted(banned_closers)
        )

        prompt += (
            "\nDo not reuse any of these closing lines, which have "
            "already been used for other companies in this batch:\n"
            f"{bullets}\n"
            "Write a different closing line that connects to a "
            "specific detail from THIS company's account intel.\n"
        )

    if feedback:

        prompt += (
            "\nReviewer feedback from the previous draft:\n"
            f"{feedback}\n\n"
            "Address the genuine blocking issues and unsupported "
            "claims directly. Do not simply replace words with "
            "synonyms.\n"
            "Advisory wording suggestions are optional. Do not "
            "sacrifice company-specific relevance just to avoid "
            "ordinary business expressions.\n"
        )

    return prompt


# ---------------------------------------------------------------------
# Main email generation function
# ---------------------------------------------------------------------

def write_email(
    company_name: str,
    classification: dict,
    search_results: list[dict],
    banned_closers: Optional[set[str]] = None,
    run_id: str = None,
) -> dict:
    """
    Generates an outreach email and validates it using quality
    and grounding checks.

    Regeneration conditions:
        1. At least one genuine blocking quality issue exists.
        2. At least one quality score is below the minimum.
        3. At least one ungrounded claim exists.

    Advisory generic phrase flags are recorded but do not
    independently trigger regeneration.

    Returns the existing Phase 2 metrics fields, including:
        email
        quality
        grounding
        rounds
        first_round_quality
        first_round_grounding
        quality_pass_first_try
        grounding_pass_first_try
        final_quality_passed
        final_grounding_passed
        final_validation_passed
        quality_regeneration_count
        grounding_regeneration_count
        quality_score_final
        grounding_flags_count_final
        grounding_rewrites_count

    Additional diagnostic fields:
        blocking_issues_final
        generic_phrases_flagged_final
    """

    if not OPENROUTER_API_KEY:
        raise RuntimeError(
            "OPENROUTER_API_KEY not found. Check your .env file."
        )

    if MAX_ROUNDS < 1:
        raise ValueError("MAX_ROUNDS must be at least 1.")

    banned_closers = (
        banned_closers
        if banned_closers is not None
        else set()
    )

    fit_strength = classification.get("fit_strength", "strong")
    thresholds = _score_thresholds(fit_strength)

    feedback = None
    email_text = ""

    quality: dict = {}
    grounding: dict = {}

    first_round_quality: dict = {}
    first_round_grounding: dict = {}

    final_passed = False

    # Diagnostic counters:
    # Each counter records a failure type that actually caused
    # another draft to be generated.
    #
    # If one regeneration fixes both quality and grounding,
    # both counters can increase by one.
    # Do not add these two counters expecting the total number
    # of regenerations.

    quality_regeneration_count = 0
    grounding_regeneration_count = 0

    final_blocking_issues = []
    final_generic_flags = []
    final_ungrounded = []
    final_scores = {}

    round_num = 0

    for round_num in range(1, MAX_ROUNDS + 1):

        # ---------------------------------------------------------
        # 1. Generate email
        # ---------------------------------------------------------

        user_prompt = _build_user_prompt(
            company_name=company_name,
            classification=classification,
            search_results=search_results,
            banned_closers=banned_closers,
            feedback=feedback,
        )

        email_text = call_llm_text(
            api_key=OPENROUTER_API_KEY,
            model=MODEL,
            system_prompt=BASE_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            run_id=run_id,
            operation="email_draft",
        )

        # ---------------------------------------------------------
        # 2. Run quality and grounding checks
        # ---------------------------------------------------------

        quality = check_email_quality(
            email_text,
            run_id=run_id,
            fit_strength=fit_strength,
        ) or {}

        grounding = check_grounding(
            email_text,
            search_results,
            classification,
            run_id=run_id,
        ) or {}

        if not isinstance(quality, dict):
            quality = {}

        if not isinstance(grounding, dict):
            grounding = {}

        if round_num == 1:
            first_round_quality = dict(quality)
            first_round_grounding = dict(grounding)

        # ---------------------------------------------------------
        # 3. Extract checker results
        # ---------------------------------------------------------

        # Advisory flags:
        # These are recorded but do not independently block approval.

        flagged = _as_string_list(
            quality.get("generic_phrases_flagged")
        )

        # Blocking quality issues:
        # These are genuine personalisation or quality failures.

        blocking = _as_string_list(
            quality.get("blocking_issues")
        )

        # Grounding failures remain hard blockers.

        ungrounded = _as_string_list(
            grounding.get("ungrounded_claims")
        )

        score_data = _get_quality_scores(quality)
        scores = _format_scores(score_data)

        scores_valid = all(
            score is not None
            for score in scores
        )

        scores_pass = (
            scores_valid
            and _scores_meet_thresholds(score_data, thresholds)
        )

        # ---------------------------------------------------------
        # 4. Determine whether this draft passes
        # ---------------------------------------------------------

        quality_failed = (
            bool(blocking)
            or not scores_pass
        )

        grounding_failed = bool(ungrounded)

        final_passed = (
            not quality_failed
            and not grounding_failed
        )

        # Save the actual last-round results for the return value.

        final_blocking_issues = blocking
        final_generic_flags = flagged
        final_ungrounded = ungrounded
        final_scores = score_data

        # ---------------------------------------------------------
        # 5. Accept immediately if all requirements pass
        # ---------------------------------------------------------

        if final_passed:

            print(
                f"   [email round {round_num}] "
                f"advisory_flags={flagged} "
                f"blocking={blocking} "
                f"ungrounded={ungrounded} "
                f"scores={scores} "
                f"-- ACCEPTED"
            )

            break

        # ---------------------------------------------------------
        # 6. Prepare feedback for the next attempt
        # ---------------------------------------------------------

        feedback_parts = []

        if blocking:

            feedback_parts.append(
                "Genuine blocking quality issues to fix: "
                f"{blocking}"
            )

        if not scores_valid:

            feedback_parts.append(
                "The quality checker returned missing or invalid "
                "scores. Return valid numerical scores for "
                "specificity, relevance and tone."
            )

        elif not scores_pass:

            low_scores = {
                name: score
                for name, score in score_data.items()
                if score is None or score < thresholds[name]
            }

            feedback_parts.append(
                f"Quality scores below the required threshold "
                f"of {MIN_ACCEPTABLE_SCORE}: {low_scores}. "
                "Improve these specific quality dimensions."
            )

        if ungrounded:

            feedback_parts.append(
                "Unsupported or ungrounded claims to remove "
                f"or correct: {ungrounded}. "
                "Only use information supported by the supplied "
                "account intel or research snippets."
            )

        # Advisory flags may be shared as optional suggestions,
        # but they are NOT reasons to regenerate.

        if flagged:

            feedback_parts.append(
                "Optional wording suggestions (advisory only; "
                "these are NOT blocking issues): "
                f"{flagged}. Consider changing them only if the "
                "change genuinely improves the email."
            )

        feedback = " | ".join(feedback_parts)

        # ---------------------------------------------------------
        # 7. Count actual regeneration triggers
        # ---------------------------------------------------------

        # Only count a regeneration when another draft will
        # actually be generated. A failure on the final round
        # does not count as a regeneration.

        if round_num < MAX_ROUNDS:

            if quality_failed:
                quality_regeneration_count += 1

            if grounding_failed:
                grounding_regeneration_count += 1

            status = "-- regenerating"

        else:

            status = (
                "-- maximum rounds reached; "
                "retaining draft for manual review"
            )

        print(
            f"   [email round {round_num}] "
            f"advisory_flags={flagged} "
            f"blocking={blocking} "
            f"ungrounded={ungrounded} "
            f"scores={scores} "
            f"{status}"
        )

    # -----------------------------------------------------------------
    # 8. Record the closing line for batch-level variation
    # -----------------------------------------------------------------

    last_line = (
        email_text.strip().splitlines()[-1]
        if email_text.strip()
        else ""
    )

    if last_line:
        banned_closers.add(last_line)

    # -----------------------------------------------------------------
    # 9. Calculate first-round diagnostic KPIs
    # -----------------------------------------------------------------

    first_scores_dict = _get_quality_scores(
        first_round_quality
    )

    first_scores = _format_scores(
        first_scores_dict
    )

    first_blocking = _as_string_list(
        first_round_quality.get("blocking_issues")
    )

    first_ungrounded = _as_string_list(
        first_round_grounding.get("ungrounded_claims")
    )

    first_scores_valid = all(
        score is not None
        for score in first_scores
    )

    quality_pass_first_try = (
        bool(first_round_quality)
        and not first_blocking
        and first_scores_valid
        and _scores_meet_thresholds(first_scores_dict, thresholds)
    )

    grounding_pass_first_try = (
        bool(first_round_grounding)
        and not first_ungrounded
    )

    # -----------------------------------------------------------------
    # 10. Calculate final validation results
    # -----------------------------------------------------------------

    final_quality_passed = (
        not final_blocking_issues
        and _scores_meet_thresholds(final_scores, thresholds)
    )

    final_grounding_passed = not final_ungrounded

    final_validation_passed = (
        final_quality_passed
        and final_grounding_passed
    )

    # -----------------------------------------------------------------
    # 11. Phase 2 metrics
    # -----------------------------------------------------------------

    valid_final_scores = [
        score
        for score in final_scores.values()
        if score is not None
    ]

    quality_score_final = (
        round(
            sum(valid_final_scores) / len(valid_final_scores),
            2,
        )
        if len(valid_final_scores) == 3
        else None
    )

    grounding_flags_count_final = len(final_ungrounded)

    # This is a net reduction in the number of flagged claims,
    # not proof that each individual claim was successfully rewritten.

    grounding_rewrites_count = max(
        0,
        len(first_ungrounded) - len(final_ungrounded),
    )

    # -----------------------------------------------------------------
    # 12. Return results
    # -----------------------------------------------------------------

    return {
        "email": email_text,
        "fit_strength": fit_strength,
        "quality": quality,
        "grounding": grounding,
        "rounds": round_num,

        "first_round_quality": first_round_quality,
        "first_round_grounding": first_round_grounding,

        "quality_pass_first_try": quality_pass_first_try,
        "grounding_pass_first_try": grounding_pass_first_try,

        "final_quality_passed": final_quality_passed,
        "final_grounding_passed": final_grounding_passed,
        "final_validation_passed": final_validation_passed,

        "quality_regeneration_count": quality_regeneration_count,
        "grounding_regeneration_count": grounding_regeneration_count,

        "quality_score_final": quality_score_final,
        "grounding_flags_count_final": grounding_flags_count_final,
        "grounding_rewrites_count": grounding_rewrites_count,

        # Additional diagnostics.
        "blocking_issues_final": final_blocking_issues,
        "generic_phrases_flagged_final": final_generic_flags,
    }


# ---------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------

if __name__ == "__main__":

    from classifier import classify_company
    from search import search_company

    company = "Persistent Systems"

    print(f"Searching for: {company}...")

    results = search_company(company)

    if not results:

        print(
            "No search results. Fix Step 2 before testing Step 4."
        )

    else:

        print("Classifying...")

        classification = classify_company(
            company,
            results,
        )

        print("Classification:", classification)

        print("\nDrafting email...")

        draft = write_email(
            company,
            classification,
            results,
        )

        print(
            f"\n--- EMAIL (after {draft['rounds']} round(s)) ---\n"
        )

        print(draft["email"])

        print("\n--- QUALITY ---\n")
        print(draft["quality"])

        print("\n--- GROUNDING ---\n")
        print(draft["grounding"])

        print("\n--- FINAL VALIDATION ---\n")
        print(draft["final_validation_passed"])

        print("\n--- REGENERATION COUNTS ---")
        print(
            "Quality:",
            draft["quality_regeneration_count"],
        )
        print(
            "Grounding:",
            draft["grounding_regeneration_count"],
        )