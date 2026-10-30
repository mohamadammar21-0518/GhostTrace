from __future__ import annotations

import argparse
import csv
import json
import sys
import zipfile
from pathlib import Path

from audit.pipeline import AuditPipeline
from calibration import run_calibration
from config import REPO_ROOT, get_settings
from evaluation.main import main as evaluation_main
from observability import configure_logging
from operators import write_operator_plan
from simulations import run_control_simulations
from validation import validate_output
from audit.engine import DeletionAuditEngine, read_csv
from audit.tracing import write_ghosttraces
from llm.doctor import check_gemini
from chaos import write_privacy_chaos_campaign


COMMANDS = {
    "audit", "validate", "eval", "calibrate", "operators", "simulate", "trace",
    "finalize", "package", "gemini-check", "chaos",
}


def _path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else REPO_ROOT / path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Audit personal-data deletion requests.")
    subparsers = parser.add_subparsers(dest="command")

    audit = subparsers.add_parser("audit", help="Run the audit and validate output.")
    audit.add_argument("--requests", default="dataset/deletion_requests.csv")
    audit.add_argument("--output", default="output.csv")
    audit.add_argument(
        "--trace-output",
        default="",
        help="Optional GhostTrace JSONL sidecar; does not alter output.csv.",
    )

    validate = subparsers.add_parser("validate", help="Validate an existing output CSV.")
    validate.add_argument("--requests", default="dataset/deletion_requests.csv")
    validate.add_argument("--output", default="output.csv")

    operators = subparsers.add_parser(
        "operators", help="Generate the separate GhostOps operator execution plan."
    )
    operators.add_argument("--input", default="output.csv")
    operators.add_argument("--output", default="operator_plan.json")

    trace = subparsers.add_parser(
        "trace", help="Build privacy-safe GhostTrace proof passports from an existing output."
    )
    trace.add_argument("--requests", default="dataset/deletion_requests.csv")
    trace.add_argument("--input", default="output.csv")
    trace.add_argument("--output", default="ghosttrace.jsonl")

    calibrate = subparsers.add_parser(
        "calibrate", help="Run leakage-safe public-sample calibration and write its report."
    )
    calibrate.add_argument("--report", default="code/evaluation/calibration_report.md")

    finalize = subparsers.add_parser(
        "finalize", help="Validate output, calibrate, generate GhostOps, and rebuild code.zip."
    )
    finalize.add_argument("--requests", default="dataset/deletion_requests.csv")
    finalize.add_argument("--output", default="output.csv")
    finalize.add_argument("--operator-plan", default="operator_plan.json")
    finalize.add_argument("--calibration-report", default="code/evaluation/calibration_report.md")
    finalize.add_argument("--trace-output", default="ghosttrace.jsonl")

    simulate = subparsers.add_parser(
        "simulate", help="Run restore and re-identification control dry-runs."
    )
    simulate.add_argument("--output", default="output.csv")
    simulate.add_argument("--operator-plan", default="operator_plan.json")
    simulate.add_argument("--report", default="code/evaluation/control_simulation_report.md")

    evaluate = subparsers.add_parser("eval", help="Evaluate public sample cases.")
    evaluate.add_argument("--write-report", action="store_true")
    evaluate.add_argument("--assert-baseline", action="store_true")

    subparsers.add_parser("package", help="Build root code.zip with a flat archive layout.")
    subparsers.add_parser(
        "gemini-check", help="Test Gemini with a synthetic prompt; no dataset content is sent."
    )
    chaos = subparsers.add_parser(
        "chaos", help="Build a deterministic privacy-chaos resilience campaign."
    )
    chaos.add_argument("--operator-plan", default="operator_plan.json")
    chaos.add_argument("--output", default="privacy_chaos.json")
    chaos.add_argument("--report", default="code/evaluation/privacy_chaos_report.md")

    return parser


def _normalized_argv(argv: list[str]) -> list[str]:
    if not argv:
        return ["audit"]
    if argv[0] in {"-h", "--help"}:
        return argv
    if argv[0] not in COMMANDS:
        return ["audit", *argv]
    return argv


def run_audit(args: argparse.Namespace) -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    request_path = _path(args.requests)
    output_path = _path(args.output)
    trace_path = _path(args.trace_output) if args.trace_output else None
    AuditPipeline(settings).run(request_path, output_path, trace_path=trace_path)
    problems = validate_output(output_path, request_path, settings.dataset_dir)
    if problems:
        raise SystemExit("Output validation failed:\n- " + "\n- ".join(problems))
    print(f"Wrote and validated {output_path}")


def run_trace(args: argparse.Namespace) -> None:
    settings = get_settings()
    request_path = _path(args.requests)
    result_path = _path(args.input)
    output_path = _path(args.output)
    with result_path.open("r", encoding="utf-8-sig", newline="") as handle:
        results = list(csv.DictReader(handle))
    write_ghosttraces(
        DeletionAuditEngine(settings.dataset_dir), read_csv(request_path), results, output_path
    )
    print(f"Wrote {len(results)} privacy-safe proof passports to {output_path}")


def run_validation(args: argparse.Namespace) -> None:
    settings = get_settings()
    problems = validate_output(_path(args.output), _path(args.requests), settings.dataset_dir)
    if problems:
        raise SystemExit("Output validation failed:\n- " + "\n- ".join(problems))
    print(f"Validated {_path(args.output)}")


def run_operators(args: argparse.Namespace) -> None:
    source = _path(args.input)
    destination = _path(args.output)
    plan = write_operator_plan(source, destination)
    summary = plan["summary"]
    print(
        f"Wrote and validated {destination}: {summary['case_count']} cases, "
        f"{summary['operational_step_count']} operational steps"
    )


def run_calibrate(args: argparse.Namespace) -> None:
    settings = get_settings()
    report = _path(args.report)
    result = run_calibration(settings.dataset_dir, report)
    metrics = result["metrics"]
    if not result["passed"]:
        raise SystemExit(f"Calibration gates failed; review {report}")
    print(
        f"Calibration passed: {metrics['status_correct']}/{metrics['case_count']} status, "
        f"{metrics['f1']:.1%} step F1; wrote {report}"
    )


def run_simulate(args: argparse.Namespace) -> None:
    report = _path(args.report)
    result = run_control_simulations(_path(args.output), _path(args.operator_plan), report)
    if not result["passed"]:
        raise SystemExit(f"Control simulations failed; review {report}")
    print(
        f"Control simulations passed: {result['restore_scenarios']} restore and "
        f"{result['reidentification_scenarios']} re-identification scenarios; wrote {report}"
    )


def run_finalize(args: argparse.Namespace) -> None:
    settings = get_settings()
    output_path = _path(args.output)
    request_path = _path(args.requests)
    problems = validate_output(output_path, request_path, settings.dataset_dir)
    if problems:
        raise SystemExit("Output validation failed:\n- " + "\n- ".join(problems))
    calibration = run_calibration(settings.dataset_dir, _path(args.calibration_report))
    if not calibration["passed"]:
        raise SystemExit("Calibration gates failed")
    plan = write_operator_plan(output_path, _path(args.operator_plan))
    with output_path.open("r", encoding="utf-8-sig", newline="") as handle:
        results = list(csv.DictReader(handle))
    write_ghosttraces(
        DeletionAuditEngine(settings.dataset_dir), read_csv(request_path), results, _path(args.trace_output)
    )
    simulations = run_control_simulations(
        output_path,
        _path(args.operator_plan),
        REPO_ROOT / "code" / "evaluation" / "control_simulation_report.md",
    )
    if not simulations["passed"]:
        raise SystemExit("Control simulation gates failed")
    chaos = write_privacy_chaos_campaign(
        _path(args.operator_plan),
        REPO_ROOT / "privacy_chaos.json",
        REPO_ROOT / "code" / "evaluation" / "privacy_chaos_report.md",
    )
    if chaos["summary"]["failed"]:
        raise SystemExit("Privacy chaos control-chain gates failed")
    build_package()
    print(
        f"Finalized {len(plan['cases'])} cases and "
        f"{plan['summary']['operational_step_count']} operational steps; "
        f"{chaos['summary']['scenario_count']} chaos scenarios passed"
    )


def build_package() -> None:
    code_dir = Path(__file__).resolve().parent
    destination = REPO_ROOT / "code.zip"
    excluded_dirs = {".venv", "venv", "__pycache__", ".llm_cache"}
    excluded_names = {
        ".env", "Dockerfile", ".gitignore", "dashboard.py", "workflow.py",
        "test_workflow.py",
    }
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(code_dir.rglob("*")):
            if path.is_dir():
                continue
            relative = path.relative_to(code_dir)
            if any(part in excluded_dirs for part in relative.parts):
                continue
            if relative.name in excluded_names or relative.suffix in {".pyc", ".zip"}:
                continue
            archive.write(path, relative.as_posix())
    required = {
        "main.py", "evaluation/evaluation_report.md", "evaluation/usage_report.md",
        "evaluation/calibration_report.md", "evaluation/control_simulation_report.md",
    }
    with zipfile.ZipFile(destination) as archive:
        missing = required - set(archive.namelist())
    if missing:
        raise SystemExit(f"Package missing required entries: {sorted(missing)}")
    print(f"Built {destination}")


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(_normalized_argv(list(sys.argv[1:] if argv is None else argv)))
    if args.command == "audit":
        run_audit(args)
    elif args.command == "validate":
        run_validation(args)
    elif args.command == "eval":
        evaluation_args = []
        if args.write_report:
            evaluation_args.append("--write-report")
        if args.assert_baseline:
            evaluation_args.append("--assert-baseline")
        evaluation_main(evaluation_args)
    elif args.command == "calibrate":
        run_calibrate(args)
    elif args.command == "operators":
        run_operators(args)
    elif args.command == "simulate":
        run_simulate(args)
    elif args.command == "trace":
        run_trace(args)
    elif args.command == "finalize":
        run_finalize(args)
    elif args.command == "package":
        build_package()
    elif args.command == "gemini-check":
        result = check_gemini(get_settings())
        print(json.dumps(result, indent=2))
        if result["status"] != "OK":
            raise SystemExit(1)
    elif args.command == "chaos":
        campaign = write_privacy_chaos_campaign(
            _path(args.operator_plan), _path(args.output), _path(args.report)
        )
        summary = campaign["summary"]
        print(
            f"Privacy chaos: {summary['passed']}/{summary['scenario_count']} passed "
            f"({summary['resilience_score']:.2f}% plan resilience)"
        )


if __name__ == "__main__":
    main()
