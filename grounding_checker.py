"""
Step 6b: Grounding checker.

This catches the failure mode seen on Titan International: the classifier
correctly said "weak fit, no evidence," and the email writer still stated
a specific, checkable "fact" ($42M ERP modernization, 16 plants, a Des
Moines POC) that doesn't appear anywhere in the account intel. The
quality checker only judges phrasing (generic vs. specific-SOUNDING); it
has no way to tell a real specific from an invented one. This does.
"""
import os

from model_config import OPENROUTER_MODEL

from dotenv import load_dotenv

from lab0_facts import LAB0_FACTS
from llm_json import call_llm_json
from schemas import GroundingResult

load_dotenv()

OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY")
MODEL = OPENROUTER_MODEL

SYSTEM_PROMPT = """You are a fact-checker for a cold outreach email.

You will be given:
1. "Facts about Lab0 (the sender)" -- Lab0's own fixed product description.
   Any sentence in the email that restates or paraphrases THESE facts is
   always grounded -- never flag it, because it's a claim about the sender,
   not the prospect.
2. "Account intel" -- the research brief (which includes a fit_strength
   verdict) and the raw search snippets actually known about the PROSPECT
3. An "Email" that was written using that intel

List every claim in the Email ABOUT THE PROSPECT COMPANY that is NOT
directly supported by the account intel. Two kinds of claim count:

A. Specific, checkable details: a dollar figure, date, percentage,
   headcount, or a named plant, location, project, deal, product, partner
   or case-study statistic.

B. Assertions or assumptions about the prospect's situation: which
   enterprise platforms or technology it runs or implements, who its
   clients are or which industries it serves, which projects or
   engagements it has underway, what it is struggling with, what it is
   building or buying, or how its teams work internally.

A HEDGE DOES NOT MAKE A CLAIM GROUNDED. "Likely", "probably", "presumably",
"often", "tends to", "I imagine", "I'd guess" and similar words do not
excuse a claim the intel doesn't support. Examples that MUST be flagged
when the intel does not show them:
- "Your clients likely run complex SAP or D365 estates"
- "Building that tooling in-house pulls your best engineers off client work"
- "Your Databricks engagements are probably bumping into ERP bottlenecks"
A question that presupposes an unsupported fact about the prospect must be
flagged for the presupposition.

If the research brief says fit_strength is "weak" or "none", any statement
that the company implements, runs or struggles with SAP, Salesforce,
NetSuite, D365, ServiceNow or Workday is unsupported unless a raw snippet
directly shows it.

Do NOT flag:
- Anything that restates or paraphrases Lab0's own facts.
- General statements about enterprise software implementations as an
  industry ("these projects often take months") that are not about this
  specific company.
- Statements that restate the research brief (platforms, pain_point,
  recent_signal, decision-maker title) or the raw snippets.
- A plain question or offer that assumes nothing about the prospect
  ("would a 15-minute walkthrough be useful?").
- Greetings, placeholders and sign-offs.

For each flagged claim, quote the shortest recognisable phrase from the email.
If every claim about the prospect traces back to the intel, return an
empty list.

Return ONLY valid JSON, no other text, in this exact shape:
{
  "ungrounded_claims": ["..."]
}
"""


def check_grounding(
    email_text: str, search_results: list[dict], classification: dict, run_id: str = None
) -> dict:
    """
    Returns {"ungrounded_claims": [...]}. Empty list means every specific
    claim about the PROSPECT in the email traces back to the search
    results or the classifier's brief. Claims about Lab0 itself are never
    flagged -- see LAB0_FACTS.
    """
    if not OPENROUTER_API_KEY:
        raise RuntimeError(
            "OPENROUTER_API_KEY not found. Check your .env file has a line like: "
            "OPENROUTER_API_KEY=sk-or-xxxx"
        )

    snippets_text = "\n\n".join(
        f"Source: {r.get('url', '')}\nContent: {r.get('content', '')}" for r in search_results
    )
    intel_text = f"Research brief: {classification}\n\nRaw search snippets:\n{snippets_text}"
    user_prompt = (
        f"Facts about Lab0 (the sender):\n{LAB0_FACTS}\n\n"
        f"Account intel (about the prospect):\n{intel_text}\n\nEmail:\n{email_text}"
    )

    result = call_llm_json(
        api_key=OPENROUTER_API_KEY,
        model=MODEL,
        system_prompt=SYSTEM_PROMPT,
        user_prompt=user_prompt,
        schema=GroundingResult,
        run_id=run_id,
        operation="grounding_check",
    )
    return result.model_dump()