# Patch notes — OpenRouter 400 and pipeline module consistency

This package is based on the uploaded `AI workflow.zip` and includes these corrections:

1. `llm_json.py`: removed the unsupported `response_format: {"type": "json_object"}` request field for `z-ai/glm-5.3:free`. The existing prompt, JSON parser, Pydantic validation, and correction retry loop remain in place.
2. `disambiguator.py`: restored `resolve_company()` and the disambiguation prompt/schema integration. Added `run_id` and the `disambiguation_search` / `disambiguation_llm` operation labels for API event logging.
3. `search.py`: added the `run_id` and `operation` parameters that `pipeline.py` passes, and forwards them to the shared HTTP helper.
4. `http_utils.py`: improved non-retryable HTTP error messages so the provider's returned error detail is visible in the Streamlit/CLI error, while still not retrying 4xx responses.

Validation performed locally:
- Python compilation (`compileall`) completed successfully.
- Fresh imports of `pipeline`, `disambiguator`, `search`, and `llm_json` succeeded.
- A mocked `call_llm_json` test confirmed that the request payload omits `response_format` and the returned JSON still passes Pydantic validation.

Not performed: a live OpenRouter/Tavily request. Add your own API keys in `.env` and test one company before running a full batch.
# Patch notes

## Dec 2026: fit-gate fix, logging and dashboard tooling

Commit: `<new commit hash>`

Changes by file:

1. `classifier.py`: `weak` is now the default fit verdict when the sources do not show strong evidence; `none` is reserved for cases where the sources positively show the company is not a prospect. Weak-fit pain points start with "Weak fit (unverified):".
2. `search.py`: new `focus_platforms` option puts SAP, Salesforce, NetSuite, Dynamics 365, ServiceNow and Workday in the research query, and trims long descriptors to stay under Tavily's query limit. Disambiguation keeps the generic query.
3. `pipeline.py`: the research step passes `focus_platforms=True`; the skip reason names the six platforms.
4. `app.py`: banners and the brief row name the six platforms instead of "Lab0's platforms".
5. `build_dashboard.py`: ready-to-send rate is measured against fit-gated runs; new Fit Cohort and Before vs After Gate sheets; Cost by Stage splits runs in the log from all calls and adds an editable paid-rate estimate; values are stored in the workbook when LibreOffice is available; pandas 4 warning fixed.
6. `dedupe_runs.py` (new): keeps one run per company, dry run by default, backs up the CSVs. `delete_old_run.py` (new): removes a single run.
7. `requirements.txt`: added `pandas` and `openpyxl`. `.env.example`: fixed the merged key line and added `OPENROUTER_MODEL_PRIMARY`.

Validation performed:

* Re-ran Marico Limited: now classified `weak`, email drafted and flagged for review.
* Ran 41 companies (one run each after deduplication); rebuilt the dashboard and checked its totals against the raw log.
* Repeat-run stability test on Asian Paints and Marico (3 runs each).

Not performed:

* A seeded grounding test (an email with a known invented claim that must be flagged).
* Fixes for the open issues listed in `DEBUG_LOG.md` (JSON fence stripping, error-body handling, `code_version` dirty flag, HTML escaping).

---

## Earlier patch: OpenRouter 400 and pipeline module consistency

(your existing notes, unchanged)
