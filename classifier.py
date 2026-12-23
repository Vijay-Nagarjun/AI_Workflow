"""
Step 3: Account classifier (Prompt 1).
Takes company name + search results, returns structured JSON:
account type, platforms, pain point, decision-maker title, recent signal.
Validated against ClassificationResult (schemas.py); retries on malformed
output via call_llm_json instead of crashing on the first bad response.
"""
import os

from model_config import OPENROUTER_MODEL

from dotenv import load_dotenv

from llm_json import call_llm_json
from schemas import ClassificationResult

load_dotenv()

OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY")
MODEL = OPENROUTER_MODEL

SYSTEM_PROMPT = """You are a GTM researcher for Lab0, a company that builds AI agents
to accelerate enterprise software implementations (SAP, Salesforce,
NetSuite, D365, ServiceNow, Workday).

Classify the company as EXACTLY one of these three strings:
- "Systems Integrator (SI)" -- implements enterprise software for clients
- "ISV" -- builds software that integrates with enterprise platforms
- "Enterprise End-User" -- runs enterprise software internally

Then judge fit_strength -- how well this company fits Lab0's six platforms
(SAP, Salesforce, NetSuite, D365, ServiceNow, Workday). Lab0 is the SENDER:
you are NOT looking for companies that already use Lab0, only for prospects
that run or implement those six platforms. Judge using ONLY evidence in the
search results, never assumptions about what a company of this kind
"probably" does. Use EXACTLY one of these three lowercase strings:
- "strong" -- the sources directly show the company implementing, building
  on/integrating with, or running at least one of those six platforms.
- "weak" -- the DEFAULT whenever strong evidence is missing. Use it for
  indirect or partial evidence (adjacent technology, a general enterprise-IT
  or ERP mention with no named platform, a company whose own product
  competes with those platforms) AND when the sources simply say nothing
  about the company's enterprise software. Silence in the sources means
  "weak" (unverified), NOT "none": search snippets often cover financials,
  brands and news, and rarely mention a company's internal ERP.
- "none" -- RARE. Use it only when the sources positively show the company
  is not a prospect for these platforms (for example, the entity is not an
  operating business, or it is clearly too small to run enterprise software).
  A large enterprise whose sources just do not mention SAP, Salesforce etc.
  is "weak", never "none".

Then identify:
1. Which platforms they implement or use (list ONLY platforms the sources
   actually show; an empty list is fine for weak/none fits)
2. Their biggest implementation pain (speed, testing, documentation, manual config)
3. The right decision-maker title to contact
4. One specific recent signal (news, hiring, expansion) that makes this a good time to reach out

If fit_strength is "weak", start pain_point with "Weak fit (unverified):"
and state plainly what the sources do and do not show; if "none", start it
with "No fit:". Never invent a plausible-sounding fit, and do not claim the
company runs a platform the sources do not name.

Return ONLY valid JSON, no other text, in this exact shape:
{
  "account_type": "...",
  "fit_strength": "strong",
  "platforms": ["...", "..."],
  "pain_point": "...",
  "decision_maker_title": "...",
  "recent_signal": "..."
}
"""


def classify_company(company_name: str, search_results: list[dict], run_id: str = None) -> dict:
    """
    Returns a dict matching ClassificationResult's shape (same external
    interface as before -- callers that did classification.get(...)
    don't need to change).
    """
    if not OPENROUTER_API_KEY:
        raise RuntimeError(
            "OPENROUTER_API_KEY not found. Check your .env file has a line like: "
            "OPENROUTER_API_KEY=sk-or-xxxx"
        )

    snippets_text = "\n\n".join(
        f"Source: {r['url']}\nTitle: {r['title']}\nContent: {r['content']}"
        for r in search_results
    )
    user_prompt = f"Company: {company_name}\n\nHere is what we found:\n{snippets_text}"

    result = call_llm_json(
        api_key=OPENROUTER_API_KEY,
        model=MODEL,
        system_prompt=SYSTEM_PROMPT,
        user_prompt=user_prompt,
        schema=ClassificationResult,
        run_id=run_id,
        operation="classification",
    )
    return result.model_dump()


if __name__ == "__main__":
    import json

    from search import search_company as _search

    company = "Persistent Systems"
    print(f"Searching for: {company}...")
    results = _search(company)

    if not results:
        print("No search results -- fix Step 2 first before testing this.")
    else:
        print("Classifying...")
        classification = classify_company(company, results)
        print(json.dumps(classification, indent=2))