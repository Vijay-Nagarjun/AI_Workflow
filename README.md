# Lab0 Prospecting Agent

An AI research-and-outreach pipeline built around [Lab0](https://lab0.ai), a company whose AI agents speed up enterprise software implementations (SAP, Salesforce, NetSuite, Dynamics 365, ServiceNow, Workday).

Give it a company name. It researches the company on the web, decides whether the company is a real prospect for those six platforms, and, only if there is something to say, drafts a cold email. Two checkers then review the draft: one for quality, one for claims the research does not support. Every run and every API call is logged, and an Excel dashboard is built from the logs.

I built it as a product-analytics case: the pipeline is the product, and the logs are how I measure whether it works. The write-up is in the case study (linked below).

## How it works

```
Company name
   -> Disambiguation     (is the name ambiguous? ask which organisation)
   -> Research search    (Tavily; query names the six platforms)
   -> Classification     (account type, fit strength, platforms, pain point, decision-maker)
   -> Fit gate           (strong / weak / none; "none" skips the email)
   -> Email draft
   -> Quality check      (specificity, relevance, tone, blocking issues)
   -> Grounding check    (flags claims the search results do not support)
   -> Regenerate up to 2 times if a check fails
   -> Saved output + metrics row + API-call log
```

- **Fit strength** is judged only from the retrieved sources. If the sources are silent about a company's enterprise software, the verdict is `weak` (unverified), not `none`.
- **Weak-fit emails** are flagged for human review and are never counted as ready to send.
- **Ready to send** means the email passed both checks and the company is a strong fit.

## Results (41 companies)

| Metric | Result |
|---|---|
| Runs that saved an output | 41 of 41 |
| Passed quality and grounding | 31 of 41 (75.6%) |
| Went through the fit gate | 27 (18 strong, 9 weak, 0 none) |
| Ready to send, of fit-gated runs | 18 of 27 (66.7%) |
| Strong-fit emails validated | 18 of 18 |
| Weak-fit emails validated | 0 of 9 |
| Avg API calls per company | 9.3 (14.6 including failed and duplicate runs) |
| Avg agent time per company | about 5 minutes |

What the data showed:

- **The checkers separate good fits from bad ones.** Every strong-fit email passed. No weak-fit email did, even after two rewrites.
- **Grounding is the bottleneck.** Strong-fit drafts passed the quality check on the first try every time, but passed grounding only 44% of the time. Rewrites rescued all 10 strong-fit runs that needed one.
- **Rewriting weak-fit emails is wasted work.** Weak-fit runs used about 13 API calls and 535 seconds, against about 9 calls and 287 seconds for strong fits, and quality only moved from 5.6 to 6.2. The data suggests capping or skipping regeneration for weak fits.
- **Decisions are stable, wording is not.** Across 3 repeat runs each of Asian Paints (strong fit) and Marico (weak fit), the fit verdict and platforms matched every time and quality scores moved by about 0.2 points, while email text overlap was only 0.20 to 0.29. This stability test is a proxy for retention; it is not real user retention.
- **Failures cost real calls.** About 36% of all API calls went to runs that failed or were repeated.

### A comparison to read with care

Runs from before the fit gate existed look much better on paper (grounding pass rate 100% against 30%), but that gap is mostly company mix, not a regression. Every earlier run was a Systems Integrator, and the later runs also include ISVs and enterprise end-users, which have thinner public footprints. The checkers were also updated (made fit-aware) in the later version. The dashboard's "Before vs After Gate" sheet shows the like-for-like Systems Integrator comparison and says the same.

## A bug that shaped the design

Early on the fit gate labelled Marico "no fit" and skipped it, because the search results never mentioned SAP or Salesforce. Search snippets rarely cover a company's internal software, so silence should mean "unverified", not "no". I changed the classifier so `weak` is the default when evidence is missing and `none` is rare, and made the research search name the six platforms. Marico now gets a weak-fit verdict and an email flagged for review.

Earlier bugs, including a fabricated "$42M ERP modernisation" claim that the quality checker scored 9/10 (which led to the separate grounding checker) and a wrong-entity match on CRED (which led to the disambiguation step), are in [`DEBUG_LOG.md`](./DEBUG_LOG.md).

## Limitations

- The fit verdict was not checked against ground truth. "Strong" means the model said strong.
- The 41 companies were hand-picked and are mostly Indian enterprises. The sample is small.
- The fit gate never skipped a company in this dataset, so that path is untested at scale.
- Both providers ran on free tiers. Dollar costs in the dashboard are illustrative estimates based on assumed token counts and prices, not measured spend.
- Free-tier rate limits (about 50 OpenRouter requests a day) shaped how the runs were done.
- Some early runs predate the fit gate and some ran on uncommitted code.
- The stability test covers two companies. A third (TCS) produced only one successful run and is excluded.

## Setup

```bash
git clone <your-repo-url>
cd <repo-folder>
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env              # Windows: copy .env.example .env
```

Edit `.env`:

```
TAVILY_API_KEY=your_key            # tavily.com
OPENROUTER_API_KEY=your_key        # openrouter.ai
OPENROUTER_MODEL_PRIMARY=          # optional; defaults to a free model set in model_config.py
```

## Usage

**One company, with a UI**

```bash
streamlit run app.py
```

**A preset batch from the terminal**

```bash
python main.py --batch my_batch --companies full
```

`--companies regression` runs the small same-companies set used for before/after checks.

**Build the Excel dashboard** (reads `outputs/metrics_log.csv` and `outputs/api_call_events.csv`)

```bash
python build_dashboard.py
```

Sheets: Raw Data, KPI Summary, Funnel, Fit Cohort, Before vs After Gate, Cohort (Batch), Cost by Stage. Formulas are live, and values are stored if LibreOffice is installed (otherwise open the file in Excel and save once).

**Other tools**

```bash
python dedupe_runs.py                  # dry run: lists duplicate runs per company
python dedupe_runs.py --apply          # delete them (backs up the CSVs first)
python repeat_run_stability.py --companies "Marico Limited" --repeats 3
```

## Project structure

```
app.py                  Streamlit UI
main.py                 Terminal batch runner
pipeline.py             Shared pipeline stages used by both
search.py               Tavily search (generic and platform-focused queries)
disambiguator.py        Checks whether a company name is ambiguous
classifier.py           Account type, fit strength, platforms, pain point, decision-maker
email_writer.py         Email draft + quality and grounding loops
quality_checker.py      Scores specificity, relevance, tone
grounding_checker.py    Verifies claims against the search results
schemas.py              Pydantic models for every LLM output
llm_json.py             LLM call, parse, validate, retry
http_utils.py           Retry and backoff wrapper for all HTTP calls
call_event_logger.py    One row per API call attempt
metrics_logger.py       One row per company run
model_config.py         Single place that sets the model
build_dashboard.py      Builds outputs/dashboard.xlsx
dedupe_runs.py          Keeps one run per company
repeat_run_stability.py Repeat-run stability test
DEBUG_LOG.md            Bugs found and fixed
outputs/                Logs, per-company JSON, dashboard
```

## Documents

- Case study: *(add link)*
- Dashboard: `outputs/dashboard.xlsx`
- Bug log: [`DEBUG_LOG.md`](./DEBUG_LOG.md)
