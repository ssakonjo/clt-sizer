"""Command line: clt-sizer <command> ...  (run `clt-sizer -h`)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .cases import (RFEM_FIELDS, SIZING_FIELDS, generate_cases, parse_span, read_cases,
                    write_cases_csv)
from .config import load_config

EXAMPLE_CONFIG = Path(__file__).with_name("config.example.toml")


def _select(cases, ids):
    if not ids:
        return cases
    wanted = set(ids)
    chosen = [c for c in cases if c.id in wanted]
    missing = wanted - {c.id for c in chosen}
    if missing:
        raise SystemExit(f"Unknown case id(s): {', '.join(sorted(missing))}")
    return chosen


def _progress(i, n, msg):
    print(f"[{i}/{n}] {msg}", flush=True)


def cmd_init_config(args):
    target = Path(args.output)
    if target.exists() and not args.force:
        raise SystemExit(f"{target} exists (use --force to overwrite)")
    target.write_text(EXAMPLE_CONFIG.read_text(encoding="utf-8"), encoding="utf-8")
    print(f"Wrote {target}. Edit the paths in it before running.")


def cmd_generate(args):
    spans = [parse_span(text) for text in args.span]
    cases = generate_cases(spans, args.sdl, args.live, args.fire, args.layout,
                           args.grade or [None])
    write_cases_csv(cases, args.output)
    print(f"Wrote {len(cases)} cases to {args.output}")


def cmd_preview(args):
    from .preview import plot_case

    config = load_config(args.config)
    cases = _select(read_cases(args.cases), args.ids)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    for case in cases:
        if not case.is_sized:
            print(f"Case {case.id}: not sized, skipped")
            continue
        try:
            fig = plot_case(case, config, show_numbers=args.numbers)
        except ValueError as exc:
            print(f"Case {case.id}: {exc}")
            continue
        path = out / f"case_{case.id}.png"
        fig.savefig(path, dpi=150)
        print(f"Wrote {path}")


def cmd_run(args):
    from .excel_io import write_back_to_cleaned, write_results_workbook
    from .pipeline import NOT_RUN, run_batch

    config = load_config(args.config)
    if args.template:
        config.template.model_path = args.template
    cases = _select(read_cases(args.cases), args.ids)
    print(f"{len(cases)} cases from {args.cases}")
    checkpoint = Path(args.output).with_name(Path(args.output).stem + "_cases.csv")
    if Path(args.cases).resolve() == checkpoint.resolve():
        checkpoint = Path(args.cases)      # carrying on from a checkpoint: keep using it
    batch = run_batch(cases, config, size=args.size, rfem=not args.no_rfem,
                      progress=_progress, skip_done=args.skip_done,
                      checkpoint=checkpoint)
    out = write_results_workbook(args.output, batch.cases, batch.checks,
                                 batch.errors, batch.warnings)
    print(batch.summary())
    not_run = [i for i, e in batch.errors.items() if e == NOT_RUN]
    for case_id, err in batch.errors.items():
        if err != NOT_RUN and case_id != "batch":
            print(f"  ERROR {case_id}: {err}")
    if not_run:
        print(f"  NOT RUN: {len(not_run)} cases ({', '.join(not_run[:10])}"
              + (", ..." if len(not_run) > 10 else "") + ")")
    if "batch" in batch.errors:
        print(f"\n  STOPPED: {batch.errors['batch']}\n")
    for case_id, text in batch.warnings.items():
        lines = str(text).splitlines()
        print(f"  WARNINGS {case_id} (results were still read):")
        for line in lines[:12]:
            print(f"    {line}")
        if len(lines) > 12:
            print(f"    ... {len(lines) - 12} more lines in the 'RFEM messages' sheet")
    print(f"Results: {out}")
    print(f"Progress saved after every case: {checkpoint}")
    if batch.errors:
        print(f"To carry on later (cases with results are skipped):\n"
              f'  clt-sizer run "{checkpoint}" --skip-done'
              + (f' -c "{args.config}"' if args.config else "")
              + f' -o "{args.output}"')

    if args.write_back:
        fields = (SIZING_FIELDS if args.size else ()) + (() if args.no_rfem else RFEM_FIELDS)
        n = write_back_to_cleaned(args.cases, cases, fields)
        print(f"Wrote {n} rows back to {args.cases}")
    return 1 if batch.errors else 0


def cmd_check(args):
    """Check settings, files and the RFEM connection, step by step."""
    import importlib.util

    ok = True

    def report(passed, text, hint=""):
        nonlocal ok
        ok &= passed
        print(f"  [{'OK' if passed else '!!'}] {text}")
        if hint and not passed:
            print(f"       -> {hint}")

    print("Settings")
    try:
        config = load_config(args.config)
        report(True, f"config loaded ({args.config or 'defaults'})")
    except Exception as exc:
        report(False, f"config: {exc}", "run: clt-sizer init-config, then edit config.toml")
        return 1
    template = Path(config.template.model_path)
    report(template.is_file(), f"RFEM template: {template}",
           "set template.model_path in config.toml to the engineers' .rf6 template")
    print(f"  [OK] sizing: {config.sizing.backend}"
          + (" (CSA O86 calculation built in, no Excel needed)"
             if config.sizing.backend == "builtin" else " (TIM workbook in Excel)"))
    tim = config.sizing.workbook_path
    if tim and config.sizing.backend == "excel":
        print(f"  [{'OK' if Path(tim).is_file() else '--'}] sizing workbook: {tim}"
              + ("" if Path(tim).is_file() else "  (needed for --size)"))

    if args.cases:
        print("Cases")
        try:
            cases = read_cases(args.cases)
            sized = sum(c.is_sized for c in cases)
            report(bool(cases), f"{len(cases)} cases read, {sized} already sized")
        except Exception as exc:
            report(False, f"cases: {exc}", "point at the .xlsm with the 'Cleaned' sheet, or a .csv")

    print("RFEM")
    if importlib.util.find_spec("dlubal") is None:
        report(False, "dlubal.api not installed", 'pip install -e ".[all]"')
        return 1
    from importlib.metadata import version

    from dlubal.api import rfem
    from dlubal.api.common.connection import _config

    print(f"  [OK] dlubal.api {version('dlubal.api')} installed")
    # Where the key file lives depends on the dlubal.api version: 2.16+ uses
    # %LOCALAPPDATA%\\Dlubal\\api, older versions a file inside the package.
    key_file = Path(_config().config_loc)
    report(key_file.is_file(), f"API key file: {key_file}",
           "create it with your API key (see README, 'API key')")
    try:
        kwargs = dict(url=config.rfem.url, port=config.rfem.port)
        if config.rfem.api_key_name:
            kwargs["api_key_name"] = config.rfem.api_key_name
        app = rfem.Application(**kwargs)
    except Exception as exc:
        report(False, f"cannot connect to RFEM at {config.rfem.url}:{config.rfem.port}: {exc}",
               "open RFEM 6 first; check the API key and that your licence includes the API")
        return 1
    try:
        info = app.get_application_info()
        report(True, f"connected to {info.name} {info.full_version or info.version}")
        try:
            sub = app.get_subscription_info()
            print(f"  [OK] API plan '{sub.subscription_plan}': "
                  f"{sub.api_requests_count} of {sub.api_requests_limit} requests used")
        except Exception as exc:
            print(f"  [--] subscription info not available: {exc}")
    except Exception as exc:
        report(False, f"RFEM refused the request: {exc}",
               "check the API key and that your Dlubal licence includes the API service")
    finally:
        try:
            app.close_connection()
        except Exception:
            pass

    print("All checks passed." if ok else "Fix the items marked !! and run again.")
    return 0 if ok else 1


def cmd_ui(args):
    import subprocess

    app = Path(__file__).with_name("app.py")
    # Only this computer can open the app (it drives this PC's RFEM).
    return subprocess.call([sys.executable, "-m", "streamlit", "run", str(app),
                            "--server.address", "localhost",
                            "--browser.gatherUsageStats", "false"])


def build_parser():
    p = argparse.ArgumentParser(prog="clt-sizer", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("init-config", help="write an example config.toml")
    s.add_argument("-o", "--output", default="config.toml")
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_init_config)

    s = sub.add_parser("generate", help="build a case matrix (CSV)")
    s.add_argument("--span", nargs="+", required=True, metavar="SHORTxLONG[+LONG2]",
                   help="bay sizes in m, e.g. 3x4.5 3.5x4.5; 3x4.5+3.5 = double span "
                        "with a 4.5 m and a 3.5 m bay (middle columns off centre)")
    s.add_argument("--layout", nargs="+", choices=["double", "single"], default=["double"],
                   help="double = 6 columns (default), single = 4 corner columns")
    s.add_argument("--grade", nargs="+", metavar="GRADE",
                   help="CLT grades, e.g. E1 V2 (default: sizing.rating in config)")
    s.add_argument("--sdl", nargs="+", type=float, required=True, help="kPa")
    s.add_argument("--live", nargs="+", type=float, required=True, help="kPa")
    s.add_argument("--fire", nargs="+", type=int, default=[0], help="minutes of char")
    s.add_argument("-o", "--output", default="cases.csv")
    s.set_defaults(func=cmd_generate)

    for name, func, help_text in (
            ("preview", cmd_preview, "plot RFEM geometry per case (no RFEM needed)"),
            ("run", cmd_run, "size baseplates and/or model + solve in RFEM")):
        s = sub.add_parser(name, help=help_text)
        s.add_argument("cases", help="cases .xlsm/.xlsx ('Cleaned' sheet) or .csv")
        s.add_argument("-c", "--config", help="config.toml")
        s.add_argument("--ids", nargs="+", help="only these case ids, e.g. 1.1 2.3")
        s.set_defaults(func=func)
    preview, run = sub.choices["preview"], sub.choices["run"]
    preview.add_argument("-o", "--output-dir", default="preview")
    preview.add_argument("--numbers", action="store_true", help="label nodes and surfaces")
    run.add_argument("--size", action="store_true",
                     help="size baseplates and plies first (CSA O86 punching shear; "
                          "built in, or the workbook in Excel if sizing.backend = 'excel')")
    run.add_argument("--no-rfem", action="store_true", help="skip RFEM")
    run.add_argument("--skip-done", action="store_true",
                     help="leave cases that already have RFEM results alone "
                          "(carry on after a stop, e.g. when the licence was needed elsewhere)")
    run.add_argument("--template", help="RFEM template .rf6 (overrides config)")
    run.add_argument("--write-back", action="store_true",
                     help="write results into the 'Cleaned' sheet of the cases workbook (Excel)")
    run.add_argument("-o", "--output", default="clt_results.xlsx")

    s = sub.add_parser("check", help="check settings, files and the RFEM connection")
    s.add_argument("cases", nargs="?", help="optional cases workbook/CSV to test reading")
    s.add_argument("-c", "--config", help="config.toml")
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("ui", help="open the browser app")
    s.set_defaults(func=cmd_ui)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
