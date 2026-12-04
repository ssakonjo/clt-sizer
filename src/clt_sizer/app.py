"""Browser app: `clt-sizer ui` (or `streamlit run src/clt_sizer/app.py`)."""

from __future__ import annotations

import io
from dataclasses import asdict, fields
from pathlib import Path

import pandas as pd
import streamlit as st

from clt_sizer.cases import (RFEM_FIELDS, SIZING_FIELDS, Case, case_from_mapping,
                             clear_results, generate_cases, parse_span, read_cases,
                             refresh_changed)
from clt_sizer.o86_materials import RATINGS
from clt_sizer.config import load_config
from clt_sizer.excel_io import results_rows, write_back_to_cleaned, write_results_workbook
from clt_sizer.pipeline import checkpoint_saver, has_rfem_results, run_rfem, run_sizing
from clt_sizer.cases import write_cases_csv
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
    progress_path = Path(st.text_input(
        "Save progress to", "clt_runs/latest_cases.csv",
        help="All cases are saved here after every RFEM case, so a stopped "
             "batch can be carried on later."))

# --- cases ------------------------------------------------------------------
st.subheader("1. Cases")
source = st.radio("Load cases from", ["Workbook on disk ('Cleaned' sheet)", "Generate a matrix"],
                  horizontal=True)
if source.startswith("Workbook"):
    cases_path = st.text_input("Cases workbook (.xlsm / .xlsx / .csv)",
                               st.session_state.get("cases_path", ""))
    load_saved = progress_path.is_file() and st.button(
        f"Carry on from saved progress ({progress_path})")
    if load_saved:
        cases_path = str(progress_path)
    if (st.button("Load cases") or load_saved) and cases_path:
        try:
            st.session_state.cases = read_cases(cases_path)
            st.session_state.cases_path = cases_path
            st.session_state.pop("checks", None)
        except Exception as exc:
            st.error(f"Could not read cases: {exc}")
else:
    grades = st.multiselect("Grades", sorted({*RATINGS, *config.sizing.ratings}),
                            [config.sizing.rating],
                            help="E1 = 1950Fb MSR SPF / No.3 SPF (double-span sheet), "
                                 "V2 = No.1/No.2 SPF / No.3 SPF (single-span sheet)")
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
                                                    nums(fire, int), layouts or ["double"],
                                                    grades or [None])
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
    changed = refresh_changed(st.session_state.get("cases", []), cases)
    st.session_state.cases = cases
    if changed:
        st.session_state.pop("case_table", None)   # show the cleared results
        st.toast(f"Inputs changed for {', '.join(changed)}: their results were "
                 "cleared, run them again.")
        st.rerun()
except Exception as exc:
    st.error(f"Table error: {exc}")
    st.stop()

ids = [c.id for c in cases]
selected_ids = st.multiselect("Cases to run (empty = all)", ids)
selected = [c for c in cases if not selected_ids or c.id in selected_ids]

g1, g2 = st.columns([1, 3])
new_grade = g1.selectbox("Grade", sorted({*RATINGS, *config.sizing.ratings}),
                         label_visibility="collapsed")
if g2.button(f"Set grade {new_grade} for {'the selected' if selected_ids else 'all'} "
             f"{len(selected)} cases (clears their results)"):
    for case in selected:
        if (case.rating or config.sizing.rating) != new_grade:
            case.rating = new_grade
            clear_results(case)
    st.session_state.cases = cases
    st.session_state.pop("case_table", None)
    st.rerun()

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
skip_done = st.checkbox("Skip cases that already have RFEM results", value=True,
                        help="Carry on where the last run stopped, e.g. after handing "
                             "the CLT licence to someone else.")
to_solve = [c for c in selected if not (skip_done and has_rfem_results(c))]
if to_solve:
    minutes = 2 * len(to_solve)
    st.caption(f"RFEM: {len(to_solve)} cases to solve, about "
               f"{minutes // 60} h {minutes % 60} min at ~2 min per case and about "
               f"{9 * len(to_solve)} API requests. RFEM needs the CLT licence on this "
               "PC for the whole run; progress is saved after every case.")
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

    rerun_ids = {c.id for c in to_solve} | ({c.id for c in selected} if do_size or do_both else set())
    errors = {k: v for k, v in st.session_state.get("errors", {}).items()
              if k not in rerun_ids and k != "batch"}
    st.session_state.errors = errors
    progress_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if do_size or do_both:
            errors.update(run_sizing(to_solve if skip_done else selected, config, progress))
            write_cases_csv(cases, progress_path)
        if do_rfem or do_both:
            errors.update(run_rfem(selected, config, progress, skip_done=skip_done,
                                   warnings=st.session_state.setdefault("warnings", {}),
                                   on_case_done=checkpoint_saver(cases, progress_path)))
    except Exception as exc:
        errors["batch"] = f"Run stopped: {exc}"
    st.session_state.cases = cases
    st.session_state.ran_size = st.session_state.get("ran_size") or do_size or do_both
    st.session_state.ran_rfem = st.session_state.get("ran_rfem") or do_rfem or do_both
    st.rerun()

# --- results ----------------------------------------------------------------
st.subheader("4. Results")
errors = st.session_state.get("errors", {})
warnings = st.session_state.get("warnings", {})
if "batch" in errors:
    st.error(errors["batch"])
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
for case_id, text in {**warnings, **{k: v for k, v in errors.items()
                                     if k != "batch" and not v.startswith("not run")}}.items():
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
