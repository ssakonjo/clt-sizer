"""Browser app: `clt-sizer ui` (or `streamlit run src/clt_sizer/app.py`)."""

from __future__ import annotations

import io
from dataclasses import asdict, fields
from pathlib import Path

import pandas as pd
import streamlit as st

from clt_sizer.cases import (RFEM_FIELDS, SIZING_FIELDS, Case, case_from_mapping,
                             generate_cases, parse_span, read_cases)
from clt_sizer.config import load_config
from clt_sizer.excel_io import results_rows, write_back_to_cleaned, write_results_workbook
from clt_sizer.pipeline import run_rfem, run_sizing
from clt_sizer.results import check_case

st.set_page_config(page_title="CLT point-support sizer", layout="wide")
st.title("CLT point-supported panel sizer")
st.caption("Baseplate/ply sizing (CSA O86 punching shear) → RFEM 6 model, analysis and checks")

# --- settings ---------------------------------------------------------------
with st.sidebar:
    st.header("Settings")
    config_path = st.text_input("Config file (config.toml)", value="config.toml")
    try:
        config = load_config(config_path if Path(config_path).is_file() else None)
        if not Path(config_path).is_file():
            st.info("No config file found: using defaults. Run `clt-sizer init-config`.")
    except Exception as exc:
        st.error(f"Config error: {exc}")
        st.stop()
    config.template.model_path = st.text_input("RFEM template (.rf6)", config.template.model_path)
    config.sizing.backend = st.radio(
        "Sizing", ["builtin", "excel"], index=0 if config.sizing.backend == "builtin" else 1,
        format_func=lambda b: {"builtin": "Built-in CSA O86 calculation",
                               "excel": "TIM workbook in Excel"}[b])
    if config.sizing.backend == "excel":
        config.sizing.workbook_path = st.text_input("CSA O86 sizing workbook",
                                                    config.sizing.workbook_path)
    config.rfem.save_models_dir = st.text_input("Save solved models to (optional)",
                                                config.rfem.save_models_dir)

# --- cases ------------------------------------------------------------------
st.subheader("1. Cases")
source = st.radio("Load cases from", ["Workbook on disk ('Cleaned' sheet)", "Generate a matrix"],
                  horizontal=True)
if source.startswith("Workbook"):
    cases_path = st.text_input("Cases workbook (.xlsm / .xlsx / .csv)",
                               st.session_state.get("cases_path", ""))
    if st.button("Load cases") and cases_path:
        try:
            st.session_state.cases = read_cases(cases_path)
            st.session_state.cases_path = cases_path
            st.session_state.pop("checks", None)
        except Exception as exc:
            st.error(f"Could not read cases: {exc}")
else:
    c0, c1, c2, c3, c4 = st.columns(5)
    layouts = c0.multiselect("Layout", ["double", "single"], ["double"],
                             help="double = 6 columns, single = 4 corner columns")
    spans = c1.text_input("Bays SHORTxLONG (m)", "3x4.5, 3.5x4.5, 3x3",
                          help="3x4.5+3.5 = double span with a 4.5 m and a 3.5 m bay")
    sdl = c2.text_input("SDL (kPa)", "2.5, 2.75")
    live = c3.text_input("Live (kPa)", "1.9, 4.8")
    fire = c4.text_input("Minutes of char", "120, 60, 40, 0")
    if st.button("Generate"):
        nums = lambda s, t=float: [t(x) for x in s.replace(";", ",").split(",") if x.strip()]
        try:
            span_list = [parse_span(s) for s in spans.split(",") if s.strip()]
            st.session_state.cases = generate_cases(span_list, nums(sdl), nums(live),
                                                    nums(fire, int), layouts or ["double"])
        except ValueError as exc:
            st.error(f"Could not generate cases: {exc}")
        st.session_state.cases_path = ""
        st.session_state.pop("checks", None)

cases: list[Case] = st.session_state.get("cases", [])
if not cases:
    st.stop()

columns = [f.name for f in fields(Case)]
edited = st.data_editor(pd.DataFrame([asdict(c) for c in cases], columns=columns),
                        num_rows="dynamic", width="stretch", key="case_table")
try:
    cases = [case_from_mapping(r) for r in edited.to_dict("records") if r.get("id")]
    st.session_state.cases = cases
except Exception as exc:
    st.error(f"Table error: {exc}")
    st.stop()

ids = [c.id for c in cases]
selected_ids = st.multiselect("Cases to run (empty = all)", ids)
selected = [c for c in cases if not selected_ids or c.id in selected_ids]

# --- preview ----------------------------------------------------------------
st.subheader("2. Check the geometry (free, no RFEM)")
sized = [c.id for c in selected if c.is_sized]
if sized:
    pick = st.selectbox("Case", sized)
    try:
        from clt_sizer.preview import plot_case

        fig = plot_case(next(c for c in selected if c.id == pick), config,
                        show_numbers=st.checkbox("Label nodes and surfaces"))
        st.pyplot(fig)
    except Exception as exc:
        st.warning(str(exc))
else:
    st.info("No sized cases yet: run step 3 first, or load a workbook where the macro already ran.")

# --- run --------------------------------------------------------------------
st.subheader("3. Run")
b1, b2, b3 = st.columns(3)
do_size = b1.button("Size baseplates")
do_rfem = b2.button("Model + solve in RFEM")
do_both = b3.button("Both")

if do_size or do_rfem or do_both:
    bar = st.progress(0.0)
    status = st.empty()

    def progress(i, n, msg):
        bar.progress(min(i / n, 1.0) if n else 1.0)
        status.write(msg)

    errors = st.session_state.setdefault("errors", {})
    try:
        if do_size or do_both:
            errors.update(run_sizing(selected, config, progress))
        if do_rfem or do_both:
            errors.update(run_rfem(selected, config, progress,
                                   warnings=st.session_state.setdefault("warnings", {})))
    except Exception as exc:
        st.error(f"Run stopped: {exc}")
    st.session_state.cases = cases
    st.session_state.ran_size = st.session_state.get("ran_size") or do_size or do_both
    st.session_state.ran_rfem = st.session_state.get("ran_rfem") or do_rfem or do_both
    st.rerun()

# --- results ----------------------------------------------------------------
st.subheader("4. Results")
errors = st.session_state.get("errors", {})
warnings = st.session_state.get("warnings", {})
checks = [check_case(c, config) for c in cases]
header, rows = results_rows(cases, checks, errors, warnings)
table = pd.DataFrame(rows, columns=header)


def colour(value):
    return {"PASS": "background-color: #c6efce", "FAIL": "background-color: #ffc7ce",
            "ERROR": "background-color: #ffc7ce",
            "INCOMPLETE": "background-color: #ffeb9c"}.get(value, "")


st.dataframe(table.style.map(colour, subset=["Status"]), width="stretch")
buffer = io.BytesIO()
write_results_workbook(buffer, cases, checks, errors, warnings)
for case_id, text in {**warnings, **errors}.items():
    with st.expander(f"RFEM messages for case {case_id}"):
        st.code(str(text))
st.download_button("Download results (.xlsx)", buffer.getvalue(), "clt_results.xlsx")

cases_path = st.session_state.get("cases_path", "")
if cases_path and Path(cases_path).suffix.lower() in (".xlsm", ".xlsx"):
    if st.button(f"Write results back into 'Cleaned' of {Path(cases_path).name}"):
        fields_out = ((SIZING_FIELDS if st.session_state.get("ran_size") else ())
                      + (RFEM_FIELDS if st.session_state.get("ran_rfem") else ()))
        try:
            n = write_back_to_cleaned(cases_path, cases, fields_out or RFEM_FIELDS)
            st.success(f"Wrote {n} rows")
        except Exception as exc:
            st.error(f"Write-back failed: {exc}")
