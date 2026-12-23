"""
Streamlit UI for the Lab0 Account Intel + Outreach Generator.

Flow: type a name -> resolve/disambiguate -> if more than one real
organization matches, pick which one -> research -> classify -> draft +
self-correct the email.

Phase 2 fix (Issue 8): now routes through pipeline.py, the same shared
stage functions main.py uses, so `streamlit run app.py` writes rows to
outputs/metrics_log.csv too -- previously this file called
search_company/classify_company/write_email directly and produced zero
analytics rows.

Note on Streamlit's execution model: the whole script reruns on every
widget interaction (toggling the expander below, clicking the download
button, etc.), not just on the buttons that are meant to advance the
flow. Calling pipeline.research_classify_and_draft_stage() directly in
the "result" stage block would re-run real API calls -- and re-log a
metrics row -- on every one of those incidental reruns. The result is
cached in st.session_state and the pipeline only actually runs once per
company selection; everything below that is just redrawing the cached
result.
"""
import json
import time
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent
load_dotenv(PROJECT_DIR / ".env", override=True)

import pipeline

BATCH_TAG = "streamlit_ui"  # distinguishes interactive single-company runs from main.py's batch runs
# Issue 14: no predetermined sampling design for ad hoc interactive use.
SAMPLING_BUCKET = ""

st.set_page_config(
    page_title="Lab0 Account Intel + Outreach Generator",
    page_icon="◆",
    layout="centered",
)

# ---------- Styling ----------
st.markdown("""
<style>
    .block-container { padding-top: 2.5rem; max-width: 760px; }
    .lab0-header { font-size: 2.1rem; font-weight: 700; margin-bottom: 0.2rem; }
    .lab0-sub { color: #666; font-size: 0.95rem; margin-bottom: 1.6rem; }
    .pill-row { display: flex; gap: 0.4rem; flex-wrap: wrap; margin-bottom: 1rem; }
    .section-label {
        font-size: 0.78rem; font-weight: 700; text-transform: uppercase;
        letter-spacing: 0.06em; color: #888; margin-top: 1.6rem; margin-bottom: 0.5rem;
    }
    .brief-card {
        background: #fafafa; border: 1px solid #ececec; border-radius: 10px;
        padding: 1rem 1.2rem; margin-bottom: 0.6rem;
    }
    .brief-row { display: flex; justify-content: space-between; padding: 0.35rem 0; border-bottom: 1px solid #eee; }
    .brief-row:last-child { border-bottom: none; }
    .brief-key { color: #777; font-size: 0.85rem; }
    .brief-val { font-weight: 500; font-size: 0.9rem; text-align: right; max-width: 65%; }
    .email-card {
        background: #ffffff; border: 1px solid #e5e5e5; border-radius: 10px;
        padding: 1.1rem 1.3rem; font-size: 0.95rem; line-height: 1.55;
        white-space: pre-wrap;
    }
    .flag-chip {
        display: inline-block; background: #fff4f0; color: #c0442a;
        border: 1px solid #f3d4c8; border-radius: 6px; padding: 0.15rem 0.55rem;
        font-size: 0.8rem; margin: 0.15rem 0.3rem 0.15rem 0;
    }
    .improve-box {
        background: #f3f8ff; border: 1px solid #d8e8fb; border-radius: 10px;
        padding: 0.9rem 1.1rem; font-size: 0.88rem; margin-top: 0.4rem;
    }
    .validation-warning {
        background: #fff8e1; border: 1px solid #f0d98c; border-radius: 10px;
        padding: 0.9rem 1.1rem; font-size: 0.88rem; margin-top: 0.4rem; margin-bottom: 0.8rem;
    }
</style>
""", unsafe_allow_html=True)

st.markdown('<div class="lab0-header">Lab0 Account Intel + Outreach Generator</div>', unsafe_allow_html=True)
st.markdown(
    '<div class="lab0-sub">Enter a company. Get research, account classification, '
    'a drafted outreach email, and a self-critique — in one pass.</div>',
    unsafe_allow_html=True,
)

EXAMPLES = ["Persistent Systems", "Mphasis", "Hexaware", "Wipro"]

for key, default in [
    ("stage", "input"),
    ("company_input", ""),
    ("candidates", []),
    ("chosen", None),
    ("banned_closers", set()),
    ("metrics_row", None),
    ("start_perf", None),
    ("result", None),
    ("result_failed", None),
    ("candidates_shown_perf", None),
]:
    if key not in st.session_state:
        st.session_state[key] = default


def reset_to_input():
    st.session_state.stage = "input"
    st.session_state.candidates = []
    st.session_state.chosen = None
    st.session_state.metrics_row = None
    st.session_state.start_perf = None
    st.session_state.result = None
    st.session_state.result_failed = None
    st.session_state.candidates_shown_perf = None


# ---------- Stage: input ----------
if st.session_state.stage == "input":
    st.markdown('<div class="pill-row">', unsafe_allow_html=True)
    cols = st.columns(len(EXAMPLES))
    for col, ex in zip(cols, EXAMPLES):
        if col.button(ex, use_container_width=True):
            st.session_state.company_input = ex
    st.markdown('</div>', unsafe_allow_html=True)

    company_name = st.text_input(
        "Company name",
        value=st.session_state.company_input,
        placeholder="Type a company name, or pick a quick example above",
        label_visibility="collapsed",
    )

    if st.button("Resolve →", type="primary", use_container_width=True):
        if not company_name.strip():
            st.warning("Enter a company name first.")
        else:
            with st.spinner("Checking which organization that name refers to..."):
                metrics_row = pipeline.new_metrics_row(company_name, BATCH_TAG, sampling_bucket=SAMPLING_BUCKET)
                start_perf = time.perf_counter()
                try:
                    candidates = pipeline.disambiguate_stage(company_name, metrics_row)
                    st.session_state.metrics_row = metrics_row
                    st.session_state.start_perf = start_perf
                    st.session_state.candidates = candidates
                    # "Smaller improvements" -- time spent waiting on a human pick
                    # shouldn't be silently folded into agent duration; marked the
                    # instant candidates are shown, measured against when stage 2
                    # actually starts, below.
                    st.session_state.candidates_shown_perf = time.perf_counter()
                    st.session_state.stage = "choose"
                    st.rerun()
                except pipeline.PipelineStageFailed as e:
                    pipeline.finalize(metrics_row, start_perf)
                    st.error(f"Couldn't resolve that name: {e.original}")

# ---------- Stage: choose ----------
elif st.session_state.stage == "choose":
    candidates = st.session_state.candidates

    if len(candidates) == 1:
        st.session_state.chosen = candidates[0]
        st.session_state.stage = "result"
        st.rerun()
    else:
        st.markdown('<div class="section-label">Which one did you mean?</div>', unsafe_allow_html=True)
        labels = [f"{c.full_name} — {c.descriptor}" for c in candidates]
        picked_label = st.radio("Candidates", labels, label_visibility="collapsed")

        col1, col2 = st.columns(2)
        if col1.button("Use this one →", type="primary", use_container_width=True):
            st.session_state.chosen = candidates[labels.index(picked_label)]
            st.session_state.stage = "result"
            st.rerun()
        if col2.button("← Start over", use_container_width=True):
            reset_to_input()
            st.rerun()

# ---------- Stage: result ----------
elif st.session_state.stage == "result":
    chosen = st.session_state.chosen
    st.caption(f"Researching: **{chosen.full_name}** — {chosen.descriptor}")

    # Run the pipeline exactly once per selection -- NOT on every Streamlit
    # rerun this stage's own widgets (expander, download button) trigger.
    if st.session_state.result is None and not st.session_state.result_failed:
        progress = st.empty()
        metrics_row = st.session_state.metrics_row
        start_perf = st.session_state.start_perf

        if st.session_state.candidates_shown_perf is not None:
            metrics_row["human_wait_seconds"] = round(
                time.perf_counter() - st.session_state.candidates_shown_perf, 2
            )

        try:
            progress.info("Researching, classifying, and drafting (self-correcting on generic phrasing and invented facts)...")
            result = pipeline.research_classify_and_draft_stage(chosen, metrics_row, st.session_state.banned_closers)
            progress.empty()

            if result is None:
                st.error("No search results found for this company.")
                pipeline.finalize(metrics_row, start_perf)
                st.session_state.result_failed = True
                st.stop()

            pipeline.save_result(result["company"], result, metrics_row)
            pipeline.finalize(metrics_row, start_perf)
            st.session_state.result = result

        except pipeline.PipelineStageFailed as e:
            progress.empty()
            st.error(f"Something went wrong at the '{e.stage}' step: {e.original}")
            pipeline.finalize(metrics_row, start_perf)
            st.session_state.result_failed = True
            st.stop()

    if st.session_state.result_failed:
        if st.button("← Start over"):
            reset_to_input()
            st.rerun()
        st.stop()

    result = st.session_state.result
    classification = result["classification"]
    email = result["email"]
    quality = result["quality"]
    grounding = result["grounding"]
    search_results = result["search_results"]

    fit = result.get("fit_strength", "strong")
    if fit == "weak":
        st.markdown(
            '<div class="validation-warning">⚠ <b>Weak fit.</b> The research found only indirect '
            "evidence that this company runs or implements SAP, Salesforce, NetSuite, "
            "Microsoft D365, ServiceNow or Workday. Any draft below is "
            "exploratory and needs human review before sending.</div>",
            unsafe_allow_html=True,
        )

    if not result.get("email_skipped") and not result["final_validation_passed"]:
        st.markdown(
            '<div class="validation-warning">⚠ This draft did not pass final quality/grounding '
            "checks within the retry limit. It's saved for inspection, but treat it as a draft "
            "to review by hand, not a ready-to-send output.</div>",
            unsafe_allow_html=True,
        )

    # ---- Account Brief ----
    st.markdown('<div class="section-label">Account Brief</div>', unsafe_allow_html=True)
    platforms = ", ".join(classification.get("platforms", []))
    brief_rows = [
        ("Account type", classification.get("account_type", "—")),
        ("Fit with the six platforms", classification.get("fit_strength", "—")),
        ("Platforms", platforms or "—"),
        ("Decision-maker", classification.get("decision_maker_title", "—")),
        ("Pain point", classification.get("pain_point", "—")),
        ("Recent signal", classification.get("recent_signal", "—")),
    ]
    rows_html = "".join(
        f'<div class="brief-row"><span class="brief-key">{k}</span>'
        f'<span class="brief-val">{v}</span></div>'
        for k, v in brief_rows
    )
    st.markdown(f'<div class="brief-card">{rows_html}</div>', unsafe_allow_html=True)

    with st.expander("Raw search results used"):
        for r in search_results:
            st.markdown(f"**{r['title']}**  \n{r['url']}  \n{r['content'][:300]}...")
            st.divider()

    if result.get("email_skipped"):
        st.markdown(
            '<div class="validation-warning"><b>No email drafted.</b> '
            "The research did not positively show any link between this company and "
            "SAP, Salesforce, NetSuite, Microsoft D365, ServiceNow or Workday, so the "
            "fit gate skipped drafting rather than inventing a pitch. "
            "The research above is saved for inspection.</div>",
            unsafe_allow_html=True,
        )
        if st.button("← Research another company"):
            reset_to_input()
            st.rerun()
        st.stop()

    # ---- Email ----
    st.markdown('<div class="section-label">Outreach Email</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="email-card">{email}</div>', unsafe_allow_html=True)
    if result["regeneration_rounds"] > 1:
        st.caption(f"(regenerated {result['regeneration_rounds']} times to remove generic phrasing)")

    # ---- Quality ----
    st.markdown('<div class="section-label">Quality Check</div>', unsafe_allow_html=True)
    c1, c2, c3 = st.columns(3)
    c1.metric("Specificity", f"{quality.get('specificity_score', '—')}/10")
    c2.metric("Relevance", f"{quality.get('relevance_score', '—')}/10")
    c3.metric("Tone", f"{quality.get('tone_score', '—')}/10")

    flagged = quality.get("generic_phrases_flagged", [])
    if flagged:
        chips = "".join(f'<span class="flag-chip">{p}</span>' for p in flagged)
        st.markdown(f"**Generic phrases flagged:**<br>{chips}", unsafe_allow_html=True)

    improvement = quality.get("suggested_improvement", "")
    if improvement:
        st.markdown(f'<div class="improve-box"><b>Suggested improvement:</b> {improvement}</div>', unsafe_allow_html=True)

    ungrounded = grounding.get("ungrounded_claims", [])
    if ungrounded:
        chips = "".join(f'<span class="flag-chip">{p}</span>' for p in ungrounded)
        st.markdown(f"**⚠ Claims not supported by the research (still in this draft):**<br>{chips}", unsafe_allow_html=True)
    else:
        st.caption("✓ No invented facts flagged — every specific claim traces back to the research.")

    # ---- Download ----
    full_result = {
        "company": result["company"],
        "descriptor": result["descriptor"],
        "classification": classification,
        "email": email,
        "quality": quality,
        "grounding": grounding,
        "final_validation_passed": result["final_validation_passed"],
    }
    st.download_button(
        "Download full result as JSON",
        data=json.dumps(full_result, indent=2),
        file_name=f"{result['company'].lower().replace(' ', '_')}.json",
        mime="application/json",
        use_container_width=True,
    )

    if st.button("← Research another company"):
        reset_to_input()
        st.rerun()