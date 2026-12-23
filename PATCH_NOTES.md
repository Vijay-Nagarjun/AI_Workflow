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
