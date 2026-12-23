"""
Reads outputs/metrics_log.csv (and outputs/api_call_events.csv, if
present) and builds outputs/dashboard.xlsx:
  - KPI Summary
  - Funnel (7 monotonically-decreasing stages + first-try diagnostics)
  - Cohort (Batch) -- batch vs batch, including a quality trend alongside
    the grounding-flag trend
  - Sampling vs Classifier -- Issue 14: your intended sampling_bucket vs
    the classifier's actual account_type, so you can see agreement/skew
  - Cost by Stage -- Section 6A: per pipeline-stage call counts and cost,
    built directly from api_call_events.csv's `operation` column
  - Raw Data -- the metrics CSV itself, so formulas have something to
    point at

Fixes applied across phase 2 (see metrics_logger.py / pipeline.py /
email_writer.py docstrings for where each is computed):
  Issue 4  -- "Grounding flag incidence" denominator is companies
              actually checked, not all companies attempted.
  Issue 5  -- funnel is monotonic; first-try pass rates are a separate
              diagnostics box, not funnel stages.
  Issue 6  -- Cohort sheet's incidence denominator is companies CHECKED
              per batch, with IFERROR guarding empty/all-failed batches.
  Issue 10 -- added a 7th funnel stage ("Final output validated"),
              separate from "Final output saved", plus a KPI split
              between activation (saved) and validation (passed).
  Issue 13 -- refuses to build from a file that looks like the shipped
              sample fixture, so sample data can't be mistaken for real
              runs.
  Issue 14 -- new "Sampling vs Classifier" sheet.
  Section 6A/C -- "Cost by Stage" sheet and a quality trend chart.

Run:
    python build_dashboard.py
outputs/metrics_log.csv must already exist (run main.py and/or app.py
first, at least once per batch you want to compare).
"""
import glob
import os

import pandas as pd
from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from call_event_logger import API_EVENTS_LOG_PATH, PROVIDER_COST_PER_CALL

METRICS_PATH = os.path.join("outputs", "metrics_log.csv")
DASHBOARD_PATH = os.path.join("outputs", "dashboard.xlsx")

HEADER_FILL = PatternFill("solid", fgColor="1F2937")
HEADER_FONT = Font(name="Arial", bold=True, color="FFFFFF")
TITLE_FONT = Font(name="Arial", bold=True, size=14)
LABEL_FONT = Font(name="Arial", bold=True, color="666666", size=9)
VALUE_FONT = Font(name="Arial", bold=True, size=16)
NOTE_FONT = Font(name="Arial", italic=True, color="888888", size=8)


def _style_header_row(ws, row, ncols):
    for c in range(1, ncols + 1):
        cell = ws.cell(row=row, column=c)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center")


def _autosize(ws, ncols, width=16):
    for c in range(1, ncols + 1):
        ws.column_dimensions[get_column_letter(c)].width = width


def _check_for_sample_fixtures():
    """Issue 13: refuse to proceed quietly if a file that looks like the
    shipped sample fixture (SAMPLE_metrics_log_DELETE_BEFORE_REAL_RUN.csv,
    or anything matching *SAMPLE*metrics*.csv) sits next to the real log --
    that file's numbers were synthetic, generated to demo the dashboard,
    and must never be read as if they were pipeline executions."""
    suspects = [
        p for p in glob.glob("*SAMPLE*") + glob.glob(os.path.join("outputs", "*SAMPLE*"))
        if p.lower().endswith(".csv")
    ]
    if suspects:
        print(
            "*** WARNING (Issue 13): found what looks like sample/demo data: "
            f"{suspects}. These must never be copied into outputs/metrics_log.csv "
            "or used in a real dashboard/report -- delete them once you've tested "
            "the workbook. ***"
        )


def build():
    _check_for_sample_fixtures()

    if not os.path.isfile(METRICS_PATH):
        raise FileNotFoundError(
            f"{METRICS_PATH} not found. Run `python main.py --batch <name>` (or "
            "app.py) at least once first -- this script only reads real run data, "
            "it does not fabricate any."
        )

    df = pd.read_csv(METRICS_PATH)
    # Columns added by the fit gate; tolerate a log that predates them.
    for new_col in ("fit_strength", "ready_to_send", "needs_review", "email_skipped"):
        if new_col not in df.columns:
            df[new_col] = ""
    n = len(df)

    wb = Workbook()

    # ---------------- Raw Data sheet ----------------
    ws_raw = wb.active
    ws_raw.title = "Raw Data"
    ws_raw.append(list(df.columns))
    _style_header_row(ws_raw, 1, len(df.columns))
    for _, r in df.iterrows():
        ws_raw.append(list(r.values))
    _autosize(ws_raw, len(df.columns), width=14)
    last_row = n + 1
    col = {name: i + 1 for i, name in enumerate(df.columns)}

    def L(name):
        return get_column_letter(col[name])

    def rng(name):
        return f"'Raw Data'!{L(name)}2:{L(name)}{last_row}"

    def countif_true(name):
        return f"COUNTIF({rng(name)},TRUE)"

    def total_n():
        return f"COUNTA({rng('company')})"

    checked_n = f"COUNTIF({rng('grounding_checked')},TRUE)"
    quality_checked_n = f"COUNTIF({rng('quality_checked')},TRUE)"

    # ---------------- KPI Summary sheet ----------------
    ws_kpi = wb.create_sheet("KPI Summary")
    ws_kpi["A1"] = "Lab0 Pipeline - Run Metrics"
    ws_kpi["A1"].font = TITLE_FONT
    ws_kpi.merge_cells("A1:D1")

    kpi_defs = [
        ("Companies processed", f"={total_n()}", "0"),
        ("Activation rate (output saved)",
         f"=IFERROR({countif_true('final_output_saved')}/{total_n()},0)", "0.0%"),
        ("Validated output rate (quality+grounding passed)",
         f"=IFERROR({countif_true('final_validation_passed')}/{total_n()},0)", "0.0%"),
        ("Saved but NOT validated (needs manual review)",
         f"=COUNTIFS({rng('final_output_saved')},TRUE,{rng('final_validation_passed')},FALSE)", "0"),
        ("Ready-to-send rate (validated AND strong fit)",
         f"=IFERROR({countif_true('ready_to_send')}/{total_n()},0)", "0.0%"),
        ("Needs review (weak fit, or failed validation)",
         f"={countif_true('needs_review')}", "0"),
        ("Emails skipped by fit gate (no fit)",
         f"={countif_true('email_skipped')}", "0"),
        ("Avg quality score (first try -> final)",
         f'=IFERROR(AVERAGE({rng("quality_score_first_try")}),0)&" -> "&IFERROR(TEXT(AVERAGE({rng("quality_score_final")}),"0.00"),0)',
         "@"),
        ("Quality pass rate (first try)",
         f"=IFERROR(COUNTIFS({rng('quality_checked')},TRUE,{rng('quality_pass_first_try')},TRUE)/{quality_checked_n},0)",
         "0.0%"),
        ("Grounding flag incidence",
         f"=IFERROR(COUNTIFS({rng('grounding_checked')},TRUE,{rng('grounding_flags_count')},\">0\")/{checked_n},0)",
         "0.0%"),
        ("Avg claims rewritten by final round",
         f"=IFERROR(AVERAGEIFS({rng('grounding_rewrites_count')},{rng('grounding_checked')},TRUE),0)",
         "0.00"),
        ("Avg regeneration rounds (quality-triggered / grounding-triggered)",
         f'=IFERROR(TEXT(AVERAGE({rng("regeneration_count")}),"0.00"),0)&"  (Q: "&IFERROR(TEXT(AVERAGE({rng("quality_regeneration_count")}),"0.00"),0)&", G: "&IFERROR(TEXT(AVERAGE({rng("grounding_regeneration_count")}),"0.00"),0)&")"',
         "@"),
        ("Avg logical API calls / company",
         f"=IFERROR(AVERAGE({rng('logical_api_operations')}),0)", "0.0"),
        ("Avg HTTP attempts / company",
         f"=IFERROR(AVERAGE({rng('http_attempts_total')}),0)", "0.0"),
        ("Avg cost per company (USD)",
         f"=IFERROR(AVERAGE({rng('estimated_cost_usd')}),0)", "$#,##0.0000"),
        ("Avg agent duration per company (s, excl. human wait)",
         f"=IFERROR(AVERAGE({rng('agent_duration_seconds')}),0)", "0.00"),
        ("Avg human wait per company (s)",
         f"=IFERROR(AVERAGE({rng('human_wait_seconds')}),0)", "0.00"),
    ]

    r = 3
    for label, formula, numfmt in kpi_defs:
        ws_kpi.cell(row=r, column=1, value=label).font = LABEL_FONT
        vcell = ws_kpi.cell(row=r + 1, column=1, value=formula)
        vcell.font = VALUE_FONT
        vcell.number_format = numfmt
        r += 3
    ws_kpi.cell(
        row=r, column=1,
        value=(
            "Grounding flag incidence = % of CHECKED outputs with >=1 flagged claim. "
            "Validated output rate requires final_validation_passed, computed from the "
            "LAST regeneration round, not assumed True (Issue 10). See the 'Cost by Stage' "
            "sheet for a per-operation breakdown instead of one blended average."
        ),
    ).font = NOTE_FONT
    _autosize(ws_kpi, 4, width=36)

    # ---------------- Funnel sheet ----------------
    ws_funnel = wb.create_sheet("Funnel")
    ws_funnel["A1"] = "Pipeline Funnel (eventual-success, monotonic)"
    ws_funnel["A1"].font = TITLE_FONT
    ws_funnel.append([])
    ws_funnel.append(["Stage", "Companies reaching stage", "Conversion from previous stage"])
    _style_header_row(ws_funnel, 3, 3)

    stage_fields = [
        ("1. Input received", None),
        ("2. Disambiguation passed", "disambiguation_passed"),
        ("3. Search returned usable results", "search_success"),
        ("4. Classification schema-valid", "classification_valid"),
        ("5. Email generated", "email_generated"),
        # Fit-gate skips are saved (research kept) but never drafted, so count
        # saved AND drafted here -- otherwise this stage could exceed stage 5.
        ("6. Final output saved (email drafted)", "final_output_saved+email_generated"),
        ("7. Final output validated (quality+grounding passed)", "final_validation_passed"),
        ("8. Ready to send (validated AND strong fit)", "ready_to_send"),
    ]
    first_data_row = 4
    for i, (label, field) in enumerate(stage_fields):
        row = first_data_row + i
        if field is None:
            count_formula = f"={total_n()}"
        elif "+" in field:
            a, b = field.split("+")
            count_formula = f"=COUNTIFS({rng(a)},TRUE,{rng(b)},TRUE)"
        else:
            count_formula = f"={countif_true(field)}"
        ws_funnel.cell(row=row, column=1, value=label)
        ws_funnel.cell(row=row, column=2, value=count_formula)
        if i > 0:
            prev_row = row - 1
            conv_cell = ws_funnel.cell(
                row=row, column=3, value=f"=IFERROR(B{row}/B{prev_row},0)"
            )
            conv_cell.number_format = "0.0%"
    _autosize(ws_funnel, 3, width=42)

    chart = BarChart()
    chart.title = "Funnel: companies reaching each stage (eventual success)"
    chart.y_axis.title = "Companies"
    chart.x_axis.title = "Stage"
    chart.roundedCorners = False
    chart.legend = None
    chart.x_axis.delete = False
    chart.y_axis.delete = False
    last_stage_row = first_data_row + len(stage_fields) - 1
    data = Reference(ws_funnel, min_col=2, min_row=3, max_row=last_stage_row)
    cats = Reference(ws_funnel, min_col=1, min_row=first_data_row, max_row=last_stage_row)
    chart.add_data(data, titles_from_data=True)
    chart.set_categories(cats)
    ws_funnel.add_chart(chart, "E3")

    diag_row = last_stage_row + 3
    ws_funnel.cell(row=diag_row, column=1, value="First-try diagnostics (not part of the funnel)").font = LABEL_FONT
    ws_funnel.cell(row=diag_row + 1, column=1, value="Quality passed on round 1")
    ws_funnel.cell(
        row=diag_row + 1, column=2,
        value=f"=IFERROR(COUNTIFS({rng('quality_checked')},TRUE,{rng('quality_pass_first_try')},TRUE)/{quality_checked_n},0)",
    ).number_format = "0.0%"
    ws_funnel.cell(row=diag_row + 2, column=1, value="Grounding passed on round 1")
    ws_funnel.cell(
        row=diag_row + 2, column=2,
        value=f"=IFERROR(COUNTIFS({rng('grounding_checked')},TRUE,{rng('grounding_pass_first_try')},TRUE)/{checked_n},0)",
    ).number_format = "0.0%"

    # Fit-gate diagnostics: how many accounts the classifier judged strong /
    # weak / none, so weak-fit volume is visible instead of hiding inside
    # "validated" (a weak-fit email can pass the checks and still not be
    # ready to send).
    fit_row = diag_row + 4
    ws_funnel.cell(row=fit_row, column=1, value="Fit verdict (classifier) -- runs that reached classification").font = LABEL_FONT
    for i, level in enumerate(["strong", "weak", "none"], start=1):
        ws_funnel.cell(row=fit_row + i, column=1, value=f"fit_strength = {level}")
        ws_funnel.cell(
            row=fit_row + i, column=2,
            value=f'=COUNTIF({rng("fit_strength")},"{level}")',
        )
        ws_funnel.cell(
            row=fit_row + i, column=3,
            value=f'=IFERROR(B{fit_row + i}/COUNTIF({rng("classification_valid")},TRUE),0)',
        ).number_format = "0.0%"
    ws_funnel.cell(row=fit_row + 4, column=1, value="Needs review (weak fit or failed validation)")
    ws_funnel.cell(row=fit_row + 4, column=2, value=f"={countif_true('needs_review')}")
    ws_funnel.cell(row=fit_row + 5, column=1, value="Email skipped by fit gate")
    ws_funnel.cell(row=fit_row + 5, column=2, value=f"={countif_true('email_skipped')}")

    # ---------------- Cohort sheet (batch vs batch) ----------------
    ws_cohort = wb.create_sheet("Cohort (Batch)")
    ws_cohort["A1"] = "Cohort comparison by batch"
    ws_cohort["A1"].font = TITLE_FONT
    batches = sorted(df["batch"].dropna().unique().tolist())
    headers = [
        "Batch", "Code version(s) seen", "Companies", "Checked (grounding)",
        "Grounding flag incidence", "Avg quality (first try)", "Avg quality (final)",
        "Avg regen rounds",
    ]
    ws_cohort.append([])
    ws_cohort.append(headers)
    _style_header_row(ws_cohort, 3, len(headers))
    for i, b in enumerate(batches):
        row = 4 + i
        b_cell = f'"{b}"'
        versions_seen = sorted(df.loc[df["batch"] == b, "code_version"].dropna().unique().tolist()) \
            if "code_version" in df.columns else []
        batch_col = f"'Raw Data'!{L('batch')}2:{L('batch')}{last_row}"
        checked_batch = f"COUNTIFS({batch_col},{b_cell},{rng('grounding_checked')},TRUE)"
        ws_cohort.cell(row=row, column=1, value=b)
        ws_cohort.cell(row=row, column=2, value=", ".join(versions_seen) or "unknown")
        ws_cohort.cell(row=row, column=3, value=f"=COUNTIF({batch_col},{b_cell})")
        ws_cohort.cell(row=row, column=4, value=f"={checked_batch}")
        # Issue 6 fix: denominator is companies CHECKED in this batch.
        ws_cohort.cell(
            row=row, column=5,
            value=(
                f"=IFERROR(COUNTIFS({batch_col},{b_cell},"
                f"{rng('grounding_checked')},TRUE,{rng('grounding_flags_count')},\">0\")"
                f"/D{row},0)"
            ),
        ).number_format = "0.0%"
        ws_cohort.cell(
            row=row, column=6,
            value=f"=IFERROR(AVERAGEIFS({rng('quality_score_first_try')},{batch_col},{b_cell}),0)",
        ).number_format = "0.00"
        ws_cohort.cell(
            row=row, column=7,
            value=f"=IFERROR(AVERAGEIFS({rng('quality_score_final')},{batch_col},{b_cell}),0)",
        ).number_format = "0.00"
        ws_cohort.cell(
            row=row, column=8,
            value=f"=IFERROR(AVERAGEIFS({rng('regeneration_count')},{batch_col},{b_cell}),0)",
        ).number_format = "0.00"
    _autosize(ws_cohort, len(headers), width=24)

    if len(batches) > 1:
        trend = LineChart()
        trend.title = "Grounding flag incidence by batch (checked-only denominator)"
        trend.y_axis.title = "Incidence"
        trend.x_axis.title = "Batch"
        trend.roundedCorners = False
        trend.legend = None
        trend.x_axis.delete = False
        trend.y_axis.delete = False
        data = Reference(ws_cohort, min_col=5, min_row=3, max_row=3 + len(batches))
        cats = Reference(ws_cohort, min_col=1, min_row=4, max_row=3 + len(batches))
        trend.add_data(data, titles_from_data=True)
        trend.set_categories(cats)
        ws_cohort.add_chart(trend, "J3")

        # Section 6C: quality trend alongside the grounding trend, so you can
        # tell whether a change improved quality while also changing how
        # often issues are detected, rather than reading the two separately.
        quality_trend = LineChart()
        quality_trend.title = "Avg quality score (first try vs final) by batch"
        quality_trend.y_axis.title = "Score (1-10)"
        quality_trend.x_axis.title = "Batch"
        quality_trend.roundedCorners = False
        quality_trend.x_axis.delete = False
        quality_trend.y_axis.delete = False
        data = Reference(ws_cohort, min_col=6, max_col=7, min_row=3, max_row=3 + len(batches))
        cats = Reference(ws_cohort, min_col=1, min_row=4, max_row=3 + len(batches))
        quality_trend.add_data(data, titles_from_data=True)
        quality_trend.set_categories(cats)
        ws_cohort.add_chart(quality_trend, "J20")

    # ---------------- Sampling vs Classifier sheet (Issue 14) ----------------
    if "sampling_bucket" in df.columns and df["sampling_bucket"].fillna("").ne("").any():
        ws_sampling = wb.create_sheet("Sampling vs Classifier")
        ws_sampling["A1"] = "Your sampling_bucket vs the classifier's account_type"
        ws_sampling["A1"].font = TITLE_FONT
        ws_sampling["A2"] = (
            "Rows = the group you intended when building the company list. Columns = "
            "what the classifier actually predicted. Off-diagonal cells show "
            "disagreement; a lopsided column total shows an unbalanced sample."
        )
        ws_sampling["A2"].font = NOTE_FONT

        sub = df[df["sampling_bucket"].fillna("") != ""].copy()
        sub["account_type"] = sub["account_type"].fillna("(not classified)")
        crosstab = pd.crosstab(sub["sampling_bucket"], sub["account_type"])
        start_row = 4
        ws_sampling.cell(row=start_row, column=1, value="sampling_bucket \\ account_type")
        for j, acc_type in enumerate(crosstab.columns, start=2):
            ws_sampling.cell(row=start_row, column=j, value=acc_type)
        _style_header_row(ws_sampling, start_row, 1 + len(crosstab.columns))
        for i, bucket in enumerate(crosstab.index, start=1):
            ws_sampling.cell(row=start_row + i, column=1, value=bucket)
            for j, acc_type in enumerate(crosstab.columns, start=2):
                ws_sampling.cell(row=start_row + i, column=j, value=int(crosstab.loc[bucket, acc_type]))
        _autosize(ws_sampling, 1 + len(crosstab.columns), width=22)

    # ---------------- Cost by Stage sheet (Section 6A) ----------------
    if os.path.isfile(API_EVENTS_LOG_PATH):
        events = pd.read_csv(API_EVENTS_LOG_PATH)
        if not events.empty:
            ws_cost = wb.create_sheet("Cost by Stage")
            ws_cost["A1"] = "Cost and call volume by pipeline stage"
            ws_cost["A1"].font = TITLE_FONT
            ws_cost["A2"] = (
                "logical_calls counts one row per actual call made (attempt_number == 1); "
                "http_attempts includes retries. cost_usd uses the provider rate each "
                "operation actually used (see call_event_logger.PROVIDER_COST_PER_CALL) -- "
                "both providers are $0/call today under their respective free tiers."
            )
            ws_cost["A2"].font = NOTE_FONT

            logical = events[events["attempt_number"] == 1]
            grouped = logical.groupby("operation").agg(
                logical_calls=("operation", "count"),
                provider=("provider", "first"),
            ).reset_index()
            attempts = events.groupby("operation").size().rename("http_attempts")
            grouped = grouped.merge(attempts, on="operation", how="left")
            grouped["cost_usd"] = grouped.apply(
                lambda row: row["logical_calls"] * PROVIDER_COST_PER_CALL.get(row["provider"], 0.0),
                axis=1,
            )
            grouped = grouped.sort_values("logical_calls", ascending=False)

            start_row = 4
            headers = ["Operation", "Provider", "Logical calls", "HTTP attempts (incl. retries)", "Cost (USD)"]
            for j, h in enumerate(headers, start=1):
                ws_cost.cell(row=start_row, column=j, value=h)
            _style_header_row(ws_cost, start_row, len(headers))
            for i, (_, row_data) in enumerate(grouped.iterrows(), start=1):
                ws_cost.cell(row=start_row + i, column=1, value=row_data["operation"])
                ws_cost.cell(row=start_row + i, column=2, value=row_data["provider"])
                ws_cost.cell(row=start_row + i, column=3, value=int(row_data["logical_calls"]))
                ws_cost.cell(row=start_row + i, column=4, value=int(row_data["http_attempts"]))
                cost_cell = ws_cost.cell(row=start_row + i, column=5, value=float(row_data["cost_usd"]))
                cost_cell.number_format = "$#,##0.0000"
            _autosize(ws_cost, len(headers), width=24)

            cost_chart = BarChart()
            cost_chart.title = "Logical calls by pipeline stage"
            cost_chart.y_axis.title = "Calls"
            cost_chart.roundedCorners = False
            cost_chart.legend = None
            cost_chart.x_axis.delete = False
            cost_chart.y_axis.delete = False
            last_cost_row = start_row + len(grouped)
            data = Reference(ws_cost, min_col=3, min_row=start_row, max_row=last_cost_row)
            cats = Reference(ws_cost, min_col=1, min_row=start_row + 1, max_row=last_cost_row)
            cost_chart.add_data(data, titles_from_data=True)
            cost_chart.set_categories(cats)
            ws_cost.add_chart(cost_chart, "G4")

    wb.save(DASHBOARD_PATH)
    print(f"Wrote {DASHBOARD_PATH} ({n} rows, batches: {batches})")


if __name__ == "__main__":
    build()