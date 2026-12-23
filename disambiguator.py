"""
Step 1.5: Company-name disambiguation.

Searches a raw company name, asks the model to identify plausible real-world
organizations, and returns one or more candidates for the user to confirm.
"""
import os

from model_config import OPENROUTER_MODEL

from dotenv import load_dotenv

from llm_json import call_llm_json
from schemas import DisambiguationResult
from search import search_company

load_dotenv()

OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY")
MODEL = OPENROUTER_MODEL

SYSTEM_PROMPT = """You are helping disambiguate a company name before researching it.

Given a company name as typed by a user, and raw web search snippets for
that name, decide whether the snippets plausibly refer to more than one
distinct real-world organization.

List every distinct organization the snippets could plausibly refer to,
each with its full/canonical name and a short one-line descriptor (what
it does, where it's based) so a human can tell them apart at a glance.
If the snippets clearly point to just one organization, return exactly
one candidate with confidence close to 1.0.

Return ONLY valid JSON, no other text, in this exact shape:
{
  "ambiguous": true,
  "candidates": [
    {"full_name": "...", "descriptor": "...", "confidence": 0.0}
  ]
}
"""


def resolve_company(raw_name: str, run_id: str = None) -> DisambiguationResult:
    """Return a validated candidate list for a raw company name."""
    if not OPENROUTER_API_KEY:
        raise RuntimeError(
            "OPENROUTER_API_KEY not found. Check your .env file has a line like: "
            "OPENROUTER_API_KEY=sk-or-xxxx"
        )

    search_results = search_company(
        raw_name,
        run_id=run_id,
        operation="disambiguation_search",
    )
    if not search_results:
        raise RuntimeError(
            f"No search results for '{raw_name}' -- can't disambiguate or research it."
        )

    snippets_text = "\n\n".join(
        f"Source: {r['url']}\nTitle: {r['title']}\nContent: {r['content']}"
        for r in search_results
    )
    user_prompt = f"Company name as typed: {raw_name}\n\nSearch snippets:\n{snippets_text}"

    return call_llm_json(
        api_key=OPENROUTER_API_KEY,
        model=MODEL,
        system_prompt=SYSTEM_PROMPT,
        user_prompt=user_prompt,
        schema=DisambiguationResult,
        run_id=run_id,
        operation="disambiguation_llm",
    )


if __name__ == "__main__":
    import sys

    name = sys.argv[1] if len(sys.argv) > 1 else "CRED"
    result = resolve_company(name)
    print(f"ambiguous={result.ambiguous}")
    for candidate in result.candidates:
        print(
            f"  - {candidate.full_name} ({candidate.descriptor}) "
            f"confidence={candidate.confidence:.2f}"
        )
