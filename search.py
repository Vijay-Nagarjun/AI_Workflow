"""
Step 2: Company web search.
Returns the top Tavily result snippets and records each HTTP attempt.
"""
import os
from typing import Optional

from dotenv import load_dotenv

from http_utils import post_json_with_retry

load_dotenv()

TAVILY_API_KEY = os.environ.get("TAVILY_API_KEY")
TAVILY_URL = "https://api.tavily.com/search"

# Tavily rejects queries over 400 characters; stay safely under it.
MAX_QUERY_CHARS = 380

# The six enterprise platforms Lab0's AI agents support.
PLATFORM_TERMS = "SAP Salesforce NetSuite Dynamics 365 ServiceNow Workday"


def search_company(
    company_name: str,
    descriptor: Optional[str] = None,
    max_results: int = 5,
    run_id: Optional[str] = None,
    operation: str = "search",
    focus_platforms: bool = False,
) -> list[dict]:
    """Return items with title, url and content keys.

    focus_platforms=True (research step only) puts the six platform names
    in the query, so a large enterprise's SAP/ERP footprint surfaces instead
    of only financials and brand pages. Disambiguation keeps the generic
    query: it only needs to tell organizations apart.
    """
    if not TAVILY_API_KEY:
        raise RuntimeError(
            "TAVILY_API_KEY not found. Check that your .env file is in the same "
            "folder as this script and has a line like: TAVILY_API_KEY=tvly-xxxx"
        )

    if focus_platforms:
        suffix = f" {PLATFORM_TERMS} ERP implementation"
    else:
        suffix = " software enterprise implementation technology"

    if descriptor:
        # Trim a long descriptor so the whole query fits Tavily's limit.
        room = MAX_QUERY_CHARS - len(company_name) - len(suffix) - 4  # " ()"
        descriptor = descriptor[: max(room, 0)].rstrip()
        query = f"{company_name} ({descriptor}){suffix}" if descriptor else f"{company_name}{suffix}"
    else:
        query = f"{company_name}{suffix}"
    query = query[:MAX_QUERY_CHARS]

    payload = {
        "api_key": TAVILY_API_KEY,
        "query": query,
        "search_depth": "basic",
        "max_results": max_results,
        "include_answer": False,
    }

    data = post_json_with_retry(
        TAVILY_URL,
        json=payload,
        headers=None,
        timeout=30,
        run_id=run_id,
        operation=operation,
    )

    return [
        {
            "title": item.get("title", ""),
            "url": item.get("url", ""),
            "content": item.get("content", ""),
        }
        for item in data.get("results", [])
    ]


if __name__ == "__main__":
    company = "Persistent Systems"
    print(f"Searching for: {company}\n")
    results = search_company(company)

    if not results:
        print("No results returned. Check your API key and network connection.")
    else:
        for index, result in enumerate(results, 1):
            print(f"--- Result {index} ---")
            print(f"Title: {result['title']}")
            print(f"URL: {result['url']}")
            print(f"Snippet: {result['content'][:200]}...")
            print()