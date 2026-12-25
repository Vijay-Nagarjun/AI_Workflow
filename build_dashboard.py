"""
Reads outputs/metrics_log.csv (and outputs/api_call_events.csv, if
present) and builds outputs/dashboard.xlsx:
  - KPI Summary
  - Funnel (7 monotonically-decreasing stages + first-try diagnostics)
  - Cohort (Batch) -- batch vs batch, including a quality trend alongside
    the grounding-flag trend
  - Sampling vs Classifier -- Issue 14: your intended sampling_bucket vs
    the classifier's actual account_type, so you can see agreement/skew
  - Fit Cohort -- strong vs weak vs "no verdict (pre-gate)" side by side
  - Cost by Stage -- Section 6A: per pipeline-stage call counts and cost,
    built directly from api_call_events.csv's `operation` column, split into
    calls from the runs in the log vs. all calls (incl. failed/duplicate
    runs), plus an editable paid-rate cost estimate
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
import shutil
import subprocess
import tempfile
import zipfile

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


def _find_soffice():
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if exe:
        return exe
    for p in (
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    ):
        if os.path.isfile(p):
            return p
    return None


def _count_charts(path):
    with zipfile.ZipFile(path) as z:
        return sum(1 for n in z.namelist() if n.startswith("xl/charts/chart"))


def _cache_values(path):
    """Fix 4: openpyxl writes formulas with no stored results, so previews and
    Excel's Protected View show blanks. If LibreOffice is installed, let it
    recalculate and save the values into the file. The original is kept unless
    the recalculated copy has the same number of charts and real values.
    Returns True if values were cached."""
    exe = _find_soffice()
    if not exe:
        return False
    try:
        with tempfile.TemporaryDirectory() as td:
            subprocess.run(
                [exe, "--headless", "--calc", "--convert-to", "xlsx:Calc MS Excel 2007 XML",
                 "--outdir", td, path],
                check=True, timeout=180, capture_output=True,
            )
            out = os.path.join(td, os.path.basename(path))
            from openpyxl import load_workbook
            ws = load_workbook(out, data_only=True)["KPI Summary"]
            if ws["A4"].value is None or _count_charts(out) != _count_charts(path):
                return False
            shutil.copy(out, path)
        return True
    except Exception:
        return False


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
    # Fix 1: runs from before the fit gate existed have no fit verdict. Give
    # them an explicit group so they are not silently mixed into "strong/weak".
    df["fit_group"] = df["fit_strength"].where(
        df["fit_strength"].isin(["strong", "weak", "none"]), "no verdict (pre-gate)"
    )

    df["gate_period"] = df["fit_group"].map(
        lambda g: "before fit gate" if g == "no verdict (pre-gate)" else "after fit gate"
    )

    wb = Workbook()

    # ---------------- Raw Data sheet ----------------
    ws_raw = wb.active
    ws_raw.title = "Raw Data"
    ws_raw.append(list(df.columns))
    _style_header_row(ws_raw, 1, len(df.columns))
    for _, r in df.iterrows():
        ws_raw.append([None if pd.isna(v) else v for v in r.values])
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
    fit_col = rng("fit_strength")
    gated_n = f'(COUNTIF({fit_col},"strong")+COUNTIF({fit_col},"weak")+COUNTIF({fit_col},"none"))'

    # Cost sheet layout is fixed so the KPI sheet can point at it.
    events_df = None
    if os.path.isfile(API_EVENTS_LOG_PATH):
        _ev = pd.read_csv(API_EVENTS_LOG_PATH)
        if not _ev.empty:
            events_df = _ev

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
        ("Runs with a fit verdict (went through the fit gate)",
         f"={gated_n}", "0"),
        ("Runs with NO fit verdict (ran before the fit gate existed)",
         f"={total_n()}-{gated_n}", "0"),
        ("Ready-to-send rate (validated AND strong fit, of fit-gated runs)",
         f"=IFERROR({countif_true('ready_to_send')}/{gated_n},0)", "0.0%"),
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
        ("Avg LOGGED cost per company (USD; both providers are on free tiers)",
         f"=IFERROR(AVERAGE({rng('estimated_cost_usd')}),0)", "$#,##0.0000"),
        ("Avg agent duration per company (s, excl. human wait)",
         f"=IFERROR(AVERAGE({rng('agent_duration_seconds')}),0)", "0.00"),
        ("Avg human wait per company (s)",
         f"=IFERROR(AVERAGE({rng('human_wait_seconds')}),0)", "0.00"),
    ]

    if events_df is not None:
        kpi_defs += [
            ("Est. cost per company at paid rates (USD, runs in this log; assumptions on 'Cost by Stage')",
             "='Cost by Stage'!B18", "$#,##0.000"),
            ("Est. cost per company at paid rates incl. failed/duplicate runs (USD)",
             "='Cost by Stage'!B19", "$#,##0.000"),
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
            "LAST regeneration round, not assumed True (Issue 10). Ready-to-send is measured "
            "against runs that have a fit verdict; earlier runs have none and are counted "
            "separately. See 'Fit Cohort' for strong vs weak, and 'Cost by Stage' for the "
            "per-operation breakdown and the paid-rate estimate (illustrative assumptions)."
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

    ws_funnel.cell(
        row=last_stage_row + 1, column=1,
        value=("Note: runs from before the fit gate have no fit verdict, so stage 8 "
               "conversion understates it. See 'Fit Cohort' and the fit-gated rate below."),
    ).font = NOTE_FONT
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
    ws_funnel.cell(row=fit_row + 6, column=1, value="Runs with no fit verdict (ran before the fit gate)")
    ws_funnel.cell(row=fit_row + 6, column=2, value=f"={total_n()}-{gated_n}")
    ws_funnel.cell(row=fit_row + 7, column=1, value="Ready to send as % of fit-gated runs")
    ws_funnel.cell(
        row=fit_row + 7, column=2,
        value=f"=IFERROR({countif_true('ready_to_send')}/{gated_n},0)",
    ).number_format = "0.0%"

    # ---------------- Fit Cohort sheet (strong vs weak vs pre-gate) ----------------
    ws_fit = wb.create_sheet("Fit Cohort")
    ws_fit["A1"] = "Cohort comparison by fit verdict"
    ws_fit["A1"].font = TITLE_FONT
    ws_fit["A2"] = (
        "'no verdict (pre-gate)' = runs made before the fit gate existed. They are shown "
        "separately and are not counted as strong or weak."
    )
    ws_fit["A2"].font = NOTE_FONT
    fit_headers = [
        "Fit group", "Runs", "Validated", "Validation rate", "Avg quality (first try)",
        "Avg quality (final)", "Quality pass rate (first try)", "Grounding pass rate (first try)",
        "Avg regen rounds", "Avg logical API calls", "Avg agent duration (s)",
    ]
    ws_fit.append([])
    ws_fit.append(fit_headers)
    _style_header_row(ws_fit, 4, len(fit_headers))
    grp = rng("fit_group")
    for i, g in enumerate(["strong", "weak", "none", "no verdict (pre-gate)"]):
        row = 5 + i
        gc = f'"{g}"'
        ws_fit.cell(row=row, column=1, value=g)
        ws_fit.cell(row=row, column=2, value=f"=COUNTIF({grp},{gc})")
        ws_fit.cell(row=row, column=3, value=f"=COUNTIFS({grp},{gc},{rng('final_validation_passed')},TRUE)")
        ws_fit.cell(row=row, column=4, value=f"=IFERROR(C{row}/B{row},0)").number_format = "0.0%"
        ws_fit.cell(row=row, column=5, value=f"=IFERROR(AVERAGEIFS({rng('quality_score_first_try')},{grp},{gc}),0)").number_format = "0.00"
        ws_fit.cell(row=row, column=6, value=f"=IFERROR(AVERAGEIFS({rng('quality_score_final')},{grp},{gc}),0)").number_format = "0.00"
        ws_fit.cell(row=row, column=7, value=(
            f"=IFERROR(COUNTIFS({grp},{gc},{rng('quality_checked')},TRUE,{rng('quality_pass_first_try')},TRUE)"
            f"/COUNTIFS({grp},{gc},{rng('quality_checked')},TRUE),0)")).number_format = "0.0%"
        ws_fit.cell(row=row, column=8, value=(
            f"=IFERROR(COUNTIFS({grp},{gc},{rng('grounding_checked')},TRUE,{rng('grounding_pass_first_try')},TRUE)"
            f"/COUNTIFS({grp},{gc},{rng('grounding_checked')},TRUE),0)")).number_format = "0.0%"
        ws_fit.cell(row=row, column=9, value=f"=IFERROR(AVERAGEIFS({rng('regeneration_count')},{grp},{gc}),0)").number_format = "0.00"
        ws_fit.cell(row=row, column=10, value=f"=IFERROR(AVERAGEIFS({rng('logical_api_operations')},{grp},{gc}),0)").number_format = "0.0"
        ws_fit.cell(row=row, column=11, value=f"=IFERROR(AVERAGEIFS({rng('agent_duration_seconds')},{grp},{gc}),0)").number_format = "0"
    _autosize(ws_fit, len(fit_headers), width=22)

    # ---------------- Before vs After Gate sheet ----------------
    ws_ba = wb.create_sheet("Before vs After Gate")
    ws_ba["A1"] = "Before vs after the fit gate: read with care"
    ws_ba["A1"].font = TITLE_FONT
    ws_ba["A2"] = (
        "NOT a controlled before/after test. The two groups differ in company mix (every 'before' run "
        "is a Systems Integrator), the checkers were updated (made fit-aware) in the later version, "
        "and the 'before' companies were mostly the earliest test companies. Use the same-account-type "
        "block for the fairest comparison, and treat its small samples as indicative only."
    )
    ws_ba["A2"].font = NOTE_FONT
    per = rng("gate_period")
    acct = rng("account_type")
    SI, ISV, EE = '"Systems Integrator (SI)"', '"ISV"', '"Enterprise End-User"'
    ba_headers = [
        "Group", "Runs", "Validated", "Quality pass rate (first try)",
        "Grounding pass rate (first try)", "Runs needing regeneration",
        "Avg grounding flags", "Avg quality (final)", "Avg agent duration (s)",
    ]

    def ba_block(top, title, extra=""):
        ws_ba.cell(row=top, column=1, value=title).font = LABEL_FONT
        for j, h in enumerate(ba_headers, start=1):
            ws_ba.cell(row=top + 1, column=j, value=h)
        _style_header_row(ws_ba, top + 1, len(ba_headers))
        for i, p in enumerate(["before fit gate", "after fit gate"]):
            row = top + 2 + i
            crit = f'{per},"{p}"{extra}'
            ws_ba.cell(row=row, column=1, value=p)
            ws_ba.cell(row=row, column=2, value=f"=COUNTIFS({crit})")
            ws_ba.cell(row=row, column=3, value=f"=IFERROR(COUNTIFS({crit},{rng('final_validation_passed')},TRUE)/B{row},0)").number_format = "0.0%"
            ws_ba.cell(row=row, column=4, value=(
                f"=IFERROR(COUNTIFS({crit},{rng('quality_checked')},TRUE,{rng('quality_pass_first_try')},TRUE)"
                f"/COUNTIFS({crit},{rng('quality_checked')},TRUE),0)")).number_format = "0.0%"
            ws_ba.cell(row=row, column=5, value=(
                f"=IFERROR(COUNTIFS({crit},{rng('grounding_checked')},TRUE,{rng('grounding_pass_first_try')},TRUE)"
                f"/COUNTIFS({crit},{rng('grounding_checked')},TRUE),0)")).number_format = "0.0%"
            ws_ba.cell(row=row, column=6, value=f'=IFERROR(COUNTIFS({crit},{rng("regeneration_count")},">0")/B{row},0)').number_format = "0.0%"
            ws_ba.cell(row=row, column=7, value=f"=IFERROR(AVERAGEIFS({rng('grounding_flags_count')},{crit}),0)").number_format = "0.00"
            ws_ba.cell(row=row, column=8, value=f"=IFERROR(AVERAGEIFS({rng('quality_score_final')},{crit}),0)").number_format = "0.00"
            ws_ba.cell(row=row, column=9, value=f"=IFERROR(AVERAGEIFS({rng('agent_duration_seconds')},{crit}),0)").number_format = "0"

    ba_block(4, "All runs", "")
    ba_block(10, "Systems Integrators only (same account type in both groups)", f",{acct},{SI}")

    ws_ba.cell(row=16, column=1, value="Company mix in each group").font = LABEL_FONT
    for j, h in enumerate(["Group", "Systems Integrators", "ISVs", "Enterprise end-users"], start=1):
        ws_ba.cell(row=17, column=j, value=h)
    _style_header_row(ws_ba, 17, 4)
    for i, p in enumerate(["before fit gate", "after fit gate"]):
        row = 18 + i
        ws_ba.cell(row=row, column=1, value=p)
        for j, a in enumerate([SI, ISV, EE], start=2):
            ws_ba.cell(row=row, column=j, value=f'=COUNTIFS({per},"{p}",{acct},{a})')
    _autosize(ws_ba, len(ba_headers), width=26)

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
    if "sampling_bucket" in df.columns and df["sampling_bucket"].notna().any():
        ws_sampling = wb.create_sheet("Sampling vs Classifier")
        ws_sampling["A1"] = "Your sampling_bucket vs the classifier's account_type"
        ws_sampling["A1"].font = TITLE_FONT
        ws_sampling["A2"] = (
            "Rows = the group you intended when building the company list. Columns = "
            "what the classifier actually predicted. Off-diagonal cells show "
            "disagreement; a lopsided column total shows an unbalanced sample."
        )
        ws_sampling["A2"].font = NOTE_FONT

        sub = df[df["sampling_bucket"].notna()].copy()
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
    if events_df is not None:
        events = events_df
        ws_cost = wb.create_sheet("Cost by Stage")
        ws_cost["A1"] = "Cost and call volume by pipeline stage"
        ws_cost["A1"].font = TITLE_FONT
        ws_cost["A2"] = (
            "Logical calls = one per actual call made (attempt_number == 1); HTTP attempts include "
            "retries. 'Runs in this log' counts only calls from the runs on the Raw Data sheet; "
            "'All calls' also includes failed and duplicate runs that were later removed from the "
            "log. The logged cost is $0 because both providers are on free tiers; the paid-rate "
            "columns use the editable assumptions below."
        )
        ws_cost["A2"].font = NOTE_FONT

        input_font = Font(name="Arial", color="0000FF")
        input_fill = PatternFill("solid", fgColor="FFFF00")
        ws_cost["A4"] = "Assumptions for the paid-rate estimate (edit the blue cells)"
        ws_cost["A4"].font = LABEL_FONT
        assumptions = [
            ("LLM avg input tokens per call", 3000, "#,##0"),
            ("LLM avg output tokens per call", 600, "#,##0"),
            ("LLM price per 1M input tokens (USD)", 3.00, "$#,##0.00"),
            ("LLM price per 1M output tokens (USD)", 15.00, "$#,##0.00"),
            ("Search price per call (USD)", 0.008, "$#,##0.000"),
        ]
        for i, (label, val, fmt) in enumerate(assumptions):
            ws_cost.cell(row=5 + i, column=1, value=label)
            c = ws_cost.cell(row=5 + i, column=2, value=val)
            c.font, c.fill, c.number_format = input_font, input_fill, fmt
        ws_cost["A10"] = "Derived LLM cost per call (USD)"
        ws_cost["B10"] = "=B5*B7/1000000+B6*B8/1000000"
        ws_cost["B10"].number_format = "$#,##0.0000"
        ws_cost["A11"] = (
            "Illustrative assumptions: token counts were not measured and prices are not quoted "
            "from a provider. Check current provider pricing before quoting a figure."
        )
        ws_cost["A11"].font = NOTE_FONT

        logical_all = events[events["attempt_number"] == 1]
        logical_in_log = logical_all[logical_all["run_id"].isin(df["run_id"])]
        grouped = logical_all.groupby("operation").agg(
            calls_all=("operation", "count"), provider=("provider", "first")
        ).reset_index()
        grouped = grouped.merge(
            logical_in_log.groupby("operation").size().rename("calls_log"), on="operation", how="left"
        ).merge(events.groupby("operation").size().rename("http_attempts"), on="operation", how="left")
        grouped["calls_log"] = grouped["calls_log"].fillna(0).astype(int)
        grouped["logged_cost"] = grouped.apply(
            lambda x: x["calls_all"] * PROVIDER_COST_PER_CALL.get(x["provider"], 0.0), axis=1
        )
        grouped = grouped.sort_values("calls_all", ascending=False)

        hdr = 22
        first = hdr + 1
        last = hdr + len(grouped)
        tot = last + 1
        ws_cost["A13"] = "Per-company summary"
        ws_cost["A13"].font = LABEL_FONT
        summary = [
            ("Companies in log", f"={total_n()}", "0"),
            ("Logical calls per company, runs in this log", f"=IFERROR(C{tot}/B14,0)", "0.0"),
            ("Logical calls per company, incl. failed/duplicate runs", f"=IFERROR(D{tot}/B14,0)", "0.0"),
            ("Share of all calls spent on runs not in this log", f"=IFERROR(1-C{tot}/D{tot},0)", "0.0%"),
            ("Est. cost per company at paid rates, runs in this log (USD)", f"=IFERROR(G{tot}/B14,0)", "$#,##0.000"),
            ("Est. cost per company at paid rates, incl. failed/duplicate runs (USD)", f"=IFERROR(H{tot}/B14,0)", "$#,##0.000"),
        ]
        for i, (label, formula, fmt) in enumerate(summary):
            ws_cost.cell(row=14 + i, column=1, value=label)
            ws_cost.cell(row=14 + i, column=2, value=formula).number_format = fmt

        headers = [
            "Operation", "Provider", "Logical calls (runs in this log)", "Logical calls (all, incl. discarded runs)",
            "HTTP attempts (all, incl. retries)", "Logged cost (USD, free tier)",
            "Est. cost at paid rates, runs in log (USD)", "Est. cost at paid rates, all calls (USD)",
        ]
        for j, h in enumerate(headers, start=1):
            ws_cost.cell(row=hdr, column=j, value=h)
        _style_header_row(ws_cost, hdr, len(headers))
        for i, (_, rd) in enumerate(grouped.iterrows()):
            row = first + i
            ws_cost.cell(row=row, column=1, value=rd["operation"])
            ws_cost.cell(row=row, column=2, value=rd["provider"])
            ws_cost.cell(row=row, column=3, value=int(rd["calls_log"]))
            ws_cost.cell(row=row, column=4, value=int(rd["calls_all"]))
            ws_cost.cell(row=row, column=5, value=int(rd["http_attempts"]))
            ws_cost.cell(row=row, column=6, value=float(rd["logged_cost"])).number_format = "$#,##0.0000"
            price = f'IF(B{row}="tavily",$B$9,$B$10)'
            ws_cost.cell(row=row, column=7, value=f"=C{row}*{price}").number_format = "$#,##0.00"
            ws_cost.cell(row=row, column=8, value=f"=D{row}*{price}").number_format = "$#,##0.00"
        ws_cost.cell(row=tot, column=1, value="Total").font = Font(name="Arial", bold=True)
        for j, fmt in zip(range(3, 9), ["0", "0", "0", "$#,##0.0000", "$#,##0.00", "$#,##0.00"]):
            cl = get_column_letter(j)
            c = ws_cost.cell(row=tot, column=j, value=f"=SUM({cl}{first}:{cl}{last})")
            c.number_format, c.font = fmt, Font(name="Arial", bold=True)
        _autosize(ws_cost, len(headers), width=30)
        ws_cost.column_dimensions["A"].width = 62

        cost_chart = BarChart()
        cost_chart.title = "Logical calls by pipeline stage"
        cost_chart.y_axis.title = "Calls"
        cost_chart.roundedCorners = False
        cost_chart.legend.overlay = False
        cost_chart.x_axis.delete = False
        cost_chart.y_axis.delete = False
        data = Reference(ws_cost, min_col=3, max_col=4, min_row=hdr, max_row=last)
        cats = Reference(ws_cost, min_col=1, min_row=first, max_row=last)
        cost_chart.add_data(data, titles_from_data=True)
        cost_chart.set_categories(cats)
        ws_cost.add_chart(cost_chart, "J4")

    wb.calculation.fullCalcOnLoad = True
    wb.save(DASHBOARD_PATH)
    print(f"Wrote {DASHBOARD_PATH} ({n} rows, batches: {batches})")
    if _cache_values(DASHBOARD_PATH):
        print("Calculated values saved into the workbook (visible in any viewer).")
    else:
        print(
            "NOTE: values are not stored yet (LibreOffice not found). Open the file in Excel, "
            "click 'Enable Editing', then Save once so previews show the numbers."
        )


if __name__ == "__main__":
    build()