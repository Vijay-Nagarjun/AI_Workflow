# **Lab0 Workflow — Debug Log** 

Nov 15, 2026 · @Vijay Nagarjun Savvasere 

## **Overview** 

The Lab0 Account Intel + Outreach Generator (search → classify → draft email → quality-check) worked structurally from the first version, but reading the actual outputs by eye surfaced ten distinct problems, ranging from code-quality gaps to a genuine factual fabrication. Each was found by running real companies through the pipeline and inspecting the JSON output, not by guessing — the fixes below were each verified against the specific failure before being sent back. 

## **1. No retry/backoff on HTTP calls** 

**Found:** code review, not a live failure. Every HTTP call (Tavily search, OpenRouter chat completions) was a bare <mark>requests.post</mark> — a dropped connection or a transient 429/5xx would kill the whole batch run. 

**Fix:** added <mark>http_utils.py</mark> with <mark>post_json_with_retry()</mark> — retries on timeouts, connection errors, and 429/500/502/503/504, with exponential backoff + jitter (3 attempts by default). Every module <mark>(search.py</mark> , <mark>classifer.py</mark> i , <mark>quality_checker.py</mark> , <mark>email_writer.py</mark> ) routes through it instead of calling <mark>requests</mark> directly. 

**Verified:** mocked a sequence of 503s followed by a success — confirmed it retries and recovers. Mocked a permanent failure — confirmed it raises <mark>HttpCallFailed</mark> after exhausting retries instead of hanging. 

## **2. No schema validation on LLM JSON output** 

**Found:** code review. <mark>classifer.py</mark> i and <mark>quality_checker.py</mark> only caught <mark>JSONDecodeError</mark> , printed the raw text, and crashed — a response that parsed as JSON but had the wrong shape (a bad enum value, a missing field) would flow straight into the output file. 

**Fix:** added <mark>schemas.py</mark> (pydantic models: <mark>Classif</mark> i <mark>cationResult</mark> , <mark>QualityResult</mark> , <mark>GroundingResult</mark> , <mark>DisambiguationResult</mark> ) and <mark>llm_json.py</mark> , which parses, validates, and — on failure — feeds the exact validation error back to the model and asks again, up to 3 attempts. 

**Verified live, not just in tests:** this one actually fired during real use. A terminal log showed: <mark>[schema retry 1/3] invalid output: account_type 'Systems Integrator (SI) -- implements enterprise software for clients' must be one of [...]</mark> The model had appended its own definition text to the enum value; validation caught it, retried, and the final saved output came back with the clean <mark>"Systems Integrator (SI)"</mark> string. 

## **3. Loose** **<mark>__pycache__</mark> shipped in the project** 

**Found:** the original zip included <mark>__pycache__/*.pyc</mark> files — build artifacts that shouldn't be handed over. 

**Fix:** added <mark>.gitignore (__pycache__/</mark> , <mark>*.pyc</mark> , <mark>.env</mark> ) and stripped the cache before packaging. Minor, but a 30-second fix. 

## **4. Company-name disambiguation (CRED)** 

**Found:** reading the actual output for <mark>cred.json</mark> . The pipeline classified "CRED" as a Systems Integrator implementing SAP/Salesforce/D365/ServiceNow, citing an "Action Marketplace" launch — none of that matches CRED, the Indian fintech rewards app. Search almost certainly pulled snippets for a different, unrelated organization sharing the name, and the classifier ran with it uncritically. No raw search results were saved alongside that output, so it couldn't even be audited after the fact. 

**Fix:** added <mark>disambiguator.py</mark> — before researching a name, it searches it and asks the model whether the snippets could plausibly refer to more than one real organization, returning full names + one-line descriptors. <mark>main.py</mark> shows these as a terminal picker; <mark>app.py</mark> shows them as a Streamlit radio-button step. Once picked, the descriptor narrows the real search query. <mark>main.py/app.py</mark> now also save the raw <mark>search_results</mark> alongside

## Update, Dec 2026: fit gate, metrics and dashboard

After the first ten problems, running the pipeline at scale (41 companies) and building the dashboard surfaced a second set. The first group below is fixed and verified. The second group is open, with the evidence for each.

### Fixed

**Fit gate treated missing evidence as "no fit" (Marico)**
Found: running Marico Limited. It was classified `none` and the email was skipped. The search results covered its financials and brands (Parachute, Saffola) and never mentioned SAP, Salesforce or the other platforms. The classifier read "the sources say nothing" as "this company has no fit", and the generic search query made it worse.
Fix: the classifier now treats `weak` as the default whenever strong evidence is missing, and reserves `none` for cases where the sources positively show the company is not a prospect. The research search now names the six platforms and trims long descriptors to stay under Tavily's query limit. Disambiguation keeps the generic query.
Verified: re-ran Marico. It now gets `weak`, an email is drafted, the quality and grounding checkers block it, and it lands in needs-review.

**UI text implied Lab0's customers**
Found: the skip banner said the research "found no evidence that this company works with Lab0's platforms". Lab0 is the sender, so this read as if I were searching for Lab0's customers.
Fix: all banners and the brief row now name the six platforms (SAP, Salesforce, NetSuite, D365, ServiceNow, Workday).

**Metrics counted runs, not companies, and provider failures were mixed in**
Found: the metrics log had 72 rows for 41 companies. L&T Technology Services alone had 14 rows from retries while the OpenRouter models were failing with 429s. Headline rates such as activation and validation were mostly provider errors, not pipeline quality.
Fix: `dedupe_runs.py` keeps one run per company (the most recent that saved an output, with name variants such as "Infosys" and "Infosys Limited" treated as one), runs as a dry run by default, backs up both CSVs, and removes the matching API-event rows and result JSON. `delete_old_run.py` removes a single run. Failed companies were re-run once the models worked.
Verified: the log has 41 rows, one per company. 41 saved an output and 31 passed validation (75.6%).

**Headline ready-to-send rate used the wrong denominator**
Found: 18 ready-to-send out of 41 runs gave 43.9%, but 14 of those runs were made before the fit gate existed and have no fit verdict.
Fix: the KPI and Funnel sheets report 18 of 27 fit-gated runs (66.7%) and count the 14 pre-gate runs separately. A Fit Cohort sheet compares strong, weak, none and no-verdict runs.

**Cost sheet contradicted the KPI sheet**
Found: the Cost by Stage sheet showed 599 logical API calls, while the 41 runs in the log account for 382. The difference was calls from failed and duplicate runs I had since removed.
Fix: the sheet now shows both counts (runs in the log, and all calls including discarded runs), the per-company figures for each, and the share spent on discarded runs (36%). It also has an editable paid-rate estimate. Both providers ran on free tiers, so those dollar figures are assumptions, labelled as illustrative.

**Dashboard showed blank numbers in previews**
Found: the workbook is written with formulas, which carry no stored results, so previews and Excel's Protected View showed blanks. Pandas 4 also warned about filling a numeric column with text.
Fix: `build_dashboard.py` recalculates through LibreOffice when available (otherwise: Enable Editing in Excel and save once), sets the file to recalculate on open, writes empty cells as blank instead of `NaN`, and uses `notna()` for the sampling-bucket check.

**`import pandas` crashed with a NumPy error**
Found: a user-level NumPy 2.2.1 install shadowed Anaconda's pandas and pyarrow, which were built for NumPy 1.x.
Fix: a project virtual environment, with `pandas` and `openpyxl` added to `requirements.txt`.

**Stability test interrupted, and the free-tier cap**
Found: `repeat_run_stability.py` stopped with a `KeyboardInterrupt` while waiting on a Tavily response. That was a Ctrl+C during a slow call, not a bug. A separate constraint: the OpenRouter free tier allows about 50 requests a day, and the full test (9 runs) needs roughly 65 or more.
Fix: ran one company per day and saved each report, because the script overwrites its report at the end of each invocation. TCS produced only one successful run, so it is excluded and the write-up says so.

**A raw before/after comparison looked like a regression**
Found: runs from before the fit gate passed grounding on the first try 100% of the time, against 29.6% afterwards. That is not a regression. Every earlier run was a Systems Integrator, the later runs also include ISVs and enterprise end-users, and the checkers were updated in the later version. Among Systems Integrators only, the rates are 100% (14 runs) and 60% (5 runs).
Fix: a Before vs After Gate sheet shows the like-for-like comparison, the company mix of each group, and a note that it is not a controlled test. I make no before/after claim from it.

**Grounding checker: it did fire, and a risk remains**
Found: an earlier review of 16 completed runs found a grounding flag rate of 0%, which raised the question of whether the checker was toothless. On the current 41-run dataset it fires regularly: first-try grounding pass is 29.6% for fit-gated runs. Examples: Marico's email claimed that expanding across markets "strains backend systems and implementation timelines", flagged as unsupported; an Asian Paints draft claimed "months of manual configuration across your plants", flagged and then rewritten in round 2.
Remaining risk: the checker uses the same model as the writer and treats the classifier's brief as trusted evidence, so a fact invented by the classifier could pass. There is no seeded test in the repo yet (for example, an email containing "$42M ERP across 16 plants" that must be flagged).

### Open

These were checked against the current code.

**Brittle JSON parsing.** `llm_json.py` calls `json.loads` directly on the model's text, so a reply wrapped in a code fence or preceded by a sentence fails to parse. Each failed parse spends another API call against the daily cap. Planned fix: strip code fences and extract the first JSON object before parsing.

**Some bad provider responses crash instead of retrying.** `llm_json.py` indexes `data["choices"][0]["message"]["content"]` directly. An HTTP 200 with an `{"error": ...}` body raises `KeyError`, and a null `content` fails downstream.

**Rate limiting is only partly handled.** The wrapper retries with backoff, but there is no client-side throttle, no fallback model, and no handling for a degraded-function response.

**`load_dotenv(override=True)` silently overrides shell environment variables**, including the model choice.

**`code_version` records the commit hash only.** It does not record whether the working tree had uncommitted changes, so 37 of the 41 rows carry a hash (`7ab5b53`) that does not prove which code ran. Planned fix: also record the output of `git status --porcelain`.

**Abandoned runs never get a metrics row.** In `app.py`, "Start over" at the disambiguation step calls `reset_to_input()` without `pipeline.finalize()`, so any API calls from that run are not attributed to a metrics row.

**Unescaped HTML in the UI.** `app.py` uses `unsafe_allow_html=True` in 17 places and renders model and web-derived text without `html.escape`, so a stray tag in a search snippet can break the layout.

**Misleading regeneration caption.** The caption reads "regenerated N times to remove generic phrasing", where N counts rounds rather than regenerations, and removing generic phrasing is no longer the only reason for a rewrite.

**`fit_strength` fails open.** `pipeline.py` defaults a missing value to `"strong"`. It should default to `weak` so a malformed classification is never treated as a strong fit.
