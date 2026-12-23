"""
Step 6: Quality checker (Prompt 3).
Reviews the generated email and scores it on specificity, relevance, tone.
Validated against QualityResult (schemas.py); retries on malformed output.
"""
import os

from model_config import OPENROUTER_MODEL

from dotenv import load_dotenv

from llm_json import call_llm_json
from schemas import QualityResult

load_dotenv()

OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY")
MODEL = OPENROUTER_MODEL

# For weak/none-fit accounts the relevance score is capped here, in code, so
# the cap never depends on the model choosing to obey it. email_writer.py
# imports this value and lowers its own relevance pass-mark to match, so a
# weak-fit email isn't regenerated forever for a score it can never reach.
WEAK_FIT_RELEVANCE_CAP = 6

SYSTEM_PROMPT = """You are a strict but fair reviewer of B2B cold outreach emails.

Evaluate the email on:
1. Specificity (1-10): Does it use real company-specific information?
2. Relevance (1-10): Is it relevant to the company's business and implementation needs?
3. Tone (1-10): Does it sound natural, credible and human?

IMPORTANT: You must distinguish between ADVISORY wording problems
and BLOCKING quality problems.

A. generic_phrases_flagged (ADVISORY ONLY):
List up to 4 phrases that could be improved stylistically.
Examples:
- Common business expressions.
- Ordinary email transitions.
- Mildly generic wording.

These phrases MUST NOT automatically be considered reasons
to regenerate the email.

Do not flag accurate descriptions of Lab0's established
product capabilities merely because they are reusable across emails.

B. blocking_issues (MUST FIX):
Only include a genuine problem that makes the email unsuitable
to send.

Examples:
- The email could be sent to almost any company by changing
  only the company name.
- There is no meaningful connection to the company's actual
  business, platform, research or implementation challenge.
- The closing CTA is entirely generic and is not connected
  to any specific detail from the account intelligence.
- The email contains a substantive contradiction about the
  prospect or its technology.
- The account fit verdict is "weak" or "none" and the email states
  or presumes that the company runs, implements or is struggling with
  enterprise platforms (SAP, Salesforce, D365, etc.) when the account
  intel does not show that. Hedging words such as "likely" or
  "probably" do not fix this. A pitch that pretends a weak-fit
  account is a strong prospect is a blocking issue.

A phrase being common or reusable does NOT by itself make
the entire email a blocking failure.

Evaluate the complete email in context, not isolated phrases.

You are also given the account fit verdict ("strong", "weak" or "none")
from the research stage. Judge relevance honestly in light of it: an
email cannot be highly relevant to implementation needs the research
did not find. For a weak or none fit, an honest, modest, exploratory
email is acceptable and should not be marked down for being modest.

Do not flag unsupported factual claims here; those are checked
separately by the grounding checker.

If the email is relevant, meaningfully personalised and has
a company-connected CTA, blocking_issues should be an empty list,
even if minor stylistic improvements are possible.

Return ONLY valid JSON in this exact shape:

{
  "specificity_score": 0,
  "relevance_score": 0,
  "tone_score": 0,
  "generic_phrases_flagged": [],
  "blocking_issues": [],
  "suggested_improvement": ""
}
"""



def check_email_quality(email_text: str, run_id: str = None, fit_strength: str = "strong") -> dict:
    if not OPENROUTER_API_KEY:
        raise RuntimeError(
            "OPENROUTER_API_KEY not found. Check your .env file has a line like: "
            "OPENROUTER_API_KEY=sk-or-xxxx"
        )

    result = call_llm_json(
        api_key=OPENROUTER_API_KEY,
        model=MODEL,
        system_prompt=SYSTEM_PROMPT,
        user_prompt=(
            f"Account fit verdict: {fit_strength}\n\n"
            f"Email to review:\n\n{email_text}"
        ),
        schema=QualityResult,
        run_id=run_id,
        operation="quality_check",
    )
    out = result.model_dump()

    # Deterministic cap: a weak/none fit can never score above the cap on
    # relevance, whatever the model returned.
    if fit_strength in ("weak", "none") and out["relevance_score"] > WEAK_FIT_RELEVANCE_CAP:
        out["relevance_score_raw"] = out["relevance_score"]
        out["relevance_score"] = WEAK_FIT_RELEVANCE_CAP
        out["relevance_capped"] = True
    return out


if __name__ == "__main__":
    import json

    from classifier import classify_company
    from email_writer import write_email
    from search import search_company

    company = "Persistent Systems"
    print(f"Searching for: {company}...")
    results = search_company(company)

    if not results:
        print("No search results -- fix Step 2 first before testing this.")
    else:
        print("Classifying...")
        classification = classify_company(company, results)

        print("Drafting email...")
        draft = write_email(company, classification)
        print("\n--- EMAIL ---\n")
        print(draft["email"])

        print("\n--- QUALITY REPORT ---\n")
        print(json.dumps(draft["quality"], indent=2))