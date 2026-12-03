"""Command line: clt-sizer <command> ...  (run `clt-sizer -h`)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .cases import RFEM_FIELDS, SIZING_FIELDS, generate_cases, read_cases, write_cases_csv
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
    spans = []
    for text in args.span:
        a, b = text.lower().split("x")
        spans.append((float(a), float(b)))
    cases = generate_cases(spans, args.sdl, args.live, args.fire)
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
    from .pipeline import run_batch

    config = load_config(args.config)
    if args.template:
        config.template.model_path = args.template
    cases = _select(read_cases(args.cases), args.ids)
    print(f"{len(cases)} cases from {args.cases}")
    batch = run_batch(cases, config, size=args.size, rfem=not args.no_rfem,
                      progress=_progress)
    out = write_results_workbook(args.output, batch.cases, batch.checks, batch.errors)
    print(batch.summary())
    for case_id, err in batch.errors.items():
        print(f"  ERROR {case_id}: {err}")
    print(f"Results: {out}")

    if args.write_back:
        fields = (SIZING_FIELDS if args.size else ()) + (() if args.no_rfem else RFEM_FIELDS)
        n = write_back_to_cleaned(args.cases, cases, fields)
        print(f"Wrote {n} rows back to {args.cases}")
    return 1 if batch.errors else 0


def cmd_ui(args):
    import subprocess

    app = Path(__file__).with_name("app.py")
    return subprocess.call([sys.executable, "-m", "streamlit", "run", str(app)])


def build_parser():
    p = argparse.ArgumentParser(prog="clt-sizer", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("init-config", help="write an example config.toml")
    s.add_argument("-o", "--output", default="config.toml")
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_init_config)

    s = sub.add_parser("generate", help="build a case matrix (CSV)")
    s.add_argument("--span", nargs="+", required=True, metavar="SHORTxLONG",
                   help="bay sizes in m, e.g. 3x4.5 3.5x4.5")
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
                     help="run baseplate/ply sizing in the CSA O86 workbook first (Excel)")
    run.add_argument("--no-rfem", action="store_true", help="skip RFEM")
    run.add_argument("--template", help="RFEM template .rf6 (overrides config)")
    run.add_argument("--write-back", action="store_true",
                     help="write results into the 'Cleaned' sheet of the cases workbook (Excel)")
    run.add_argument("-o", "--output", default="clt_results.xlsx")

    s = sub.add_parser("ui", help="open the browser app")
    s.set_defaults(func=cmd_ui)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
