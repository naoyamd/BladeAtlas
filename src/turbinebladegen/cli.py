"""Command-line interface for reproducible blade studies."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Sequence

from .analysis import (
    collect_analysis_status,
    load_analysis_spec,
    prepare_analysis_plan,
    run_analysis_job,
)
from .audit import audit_campaign
from .baselines import available_baselines, load_baseline
from .config import load_study_config
from .results import assemble_surrogate_dataset, collect_results
from .splits import create_campaign_split
from .study import generate_campaign, generate_single_case, reconstruct_case


def _assignments(values: Sequence[str]) -> dict[str, float]:
    result: dict[str, float] = {}
    for value in values:
        if "=" not in value:
            raise ValueError(f"expected NAME=VALUE, got {value!r}")
        name, raw = value.split("=", 1)
        result[name.strip()] = float(raw)
    return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bladeatlas",
        description="Generate traceable, space-filling turbomachinery blade datasets with BladeAtlas.",
    )
    subcommands = parser.add_subparsers(dest="command", required=True)

    subcommands.add_parser("baselines", help="list packaged baselines")

    export = subcommands.add_parser("export-baseline", help="export a baseline snapshot as JSON")
    export.add_argument("baseline")
    export.add_argument("output", type=Path)

    generate = subcommands.add_parser("generate", help="generate a DOE campaign from TOML")
    generate.add_argument("config", type=Path)
    generate.add_argument("--output", "-o", type=Path, required=True)

    single = subcommands.add_parser("single", help="generate one explicitly parameterized blade")
    single.add_argument("--baseline", default="rotor67")
    single.add_argument("--output", "-o", type=Path, required=True)
    single.add_argument("--parameters", type=Path, help="JSON object of physical parameter values")
    single.add_argument("--set", action="append", default=[], metavar="NAME=VALUE")
    single.add_argument("--n-span", type=int, default=17)
    single.add_argument("--n-chord", type=int, default=49)
    single.add_argument("--n-thickness", type=int, default=4)
    single.add_argument(
        "--formats", default="npz,stl,vtu,msh,inp,bdf,csv", help="comma-separated output formats"
    )

    reproduce = subcommands.add_parser(
        "reconstruct", help="reconstruct an identical case from a self-contained recipe.json"
    )
    reproduce.add_argument("recipe", type=Path)
    reproduce.add_argument("--output", "-o", type=Path, required=True)
    reproduce.add_argument("--formats", default="npz,stl,vtu,msh,inp,bdf,csv")

    inspect = subcommands.add_parser("inspect-recipe", help="print shape factors and identity")
    inspect.add_argument("recipe", type=Path)

    audit = subcommands.add_parser(
        "audit", help="verify campaign hashes, recipes, quality records, and optional meshes"
    )
    audit.add_argument("study", type=Path)
    audit.add_argument("--deep", action="store_true", help="rebuild and revalidate NPZ meshes")
    audit.add_argument("--output", "-o", type=Path, help="directory for audit.json/report.md")

    split = subcommands.add_parser(
        "split", help="create a deterministic train/validation/test assignment"
    )
    split.add_argument("study", type=Path)
    split.add_argument("--output", "-o", type=Path, required=True)
    split.add_argument("--method", choices=("maximin", "hash"), default="maximin")
    split.add_argument("--seed", type=int, default=6701)
    split.add_argument("--train", type=float, default=0.70)
    split.add_argument("--validation", type=float, default=0.15)
    split.add_argument("--test", type=float, default=0.15)
    split.add_argument(
        "--baseline-to-train",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="force the neutral baseline into the training split",
    )

    validate_analysis = subcommands.add_parser(
        "validate-analysis",
        help="validate an analysis TOML and print its immutable configuration IDs",
    )
    validate_analysis.add_argument("config", type=Path)
    validate_analysis.add_argument("--json", action="store_true")

    plan = subcommands.add_parser(
        "plan-analysis", help="prepare solver-neutral per-case run manifests"
    )
    plan.add_argument("study", type=Path)
    plan.add_argument("config", type=Path)
    plan.add_argument("--output", "-o", type=Path, required=True)
    plan.add_argument("--split-file", type=Path)
    plan.add_argument(
        "--include-split",
        action="append",
        choices=("train", "validation", "test"),
        help="limit the plan to one or more split names",
    )

    run = subcommands.add_parser(
        "run-job", help="execute one planned solver adapter command with durable logs"
    )
    run.add_argument("plan", type=Path)
    selection = run.add_mutually_exclusive_group()
    selection.add_argument("--index", type=int)
    selection.add_argument("--case-id")
    run.add_argument("--dry-run", action="store_true")
    run.add_argument("--timeout", type=int)

    status = subcommands.add_parser(
        "analysis-status", help="summarize planned/running/completed/failed jobs"
    )
    status.add_argument("plan", type=Path)
    status.add_argument("--output", "-o", type=Path)
    status.add_argument("--json", action="store_true")

    collect = subcommands.add_parser(
        "collect-results", help="validate results.json files and write a long results table"
    )
    collect.add_argument("plan", type=Path)
    collect.add_argument("--output", "-o", type=Path, required=True)
    collect.add_argument("--strict", action="store_true")

    dataset = subcommands.add_parser(
        "assemble-dataset", help="join design factors and scalar responses for surrogate learning"
    )
    dataset.add_argument("study", type=Path)
    dataset.add_argument("results", type=Path)
    dataset.add_argument("--output", "-o", type=Path, required=True)
    dataset.add_argument("--target", action="append", help="quantity to use as a target")
    dataset.add_argument("--split-file", type=Path)
    dataset.add_argument("--include-incomplete", action="store_true")
    dataset.add_argument(
        "--descriptors",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="include derived geometry descriptors as features",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "baselines":
            for name in available_baselines():
                baseline = load_baseline(name)
                print(f"{name}\t{len(baseline.sections)} sections\t{baseline.description}")
            return 0
        if args.command == "export-baseline":
            baseline = load_baseline(args.baseline)
            baseline.write_json(args.output)
            print(f"wrote {args.output.resolve()} ({baseline.digest()})")
            return 0
        if args.command == "generate":
            config = load_study_config(args.config)
            manifest = generate_campaign(config, args.output)
            print(
                f"generated {manifest['accepted']} accepted cases "
                f"({manifest['rejected']} rejected) in {args.output.resolve()}"
            )
            return 0
        if args.command == "single":
            parameters: dict[str, float] = {}
            if args.parameters:
                raw = json.loads(args.parameters.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("--parameters must contain a JSON object")
                parameters.update({str(name): float(value) for name, value in raw.items()})
            parameters.update(_assignments(args.set))
            recipe = generate_single_case(
                args.baseline,
                parameters,
                args.output,
                n_span=args.n_span,
                n_chord=args.n_chord,
                n_thickness=args.n_thickness,
                formats=tuple(v.strip().lower() for v in args.formats.split(",") if v.strip()),
            )
            print(f"generated case {recipe['case_id']} in {args.output.resolve()}")
            return 0
        if args.command == "reconstruct":
            recipe = reconstruct_case(
                args.recipe,
                args.output,
                formats=tuple(v.strip().lower() for v in args.formats.split(",") if v.strip()),
            )
            print(f"reconstructed and verified case {recipe['case_id']} in {args.output.resolve()}")
            return 0
        if args.command == "inspect-recipe":
            recipe = json.loads(args.recipe.read_text(encoding="utf-8"))
            shape = recipe["shape"]
            print(f"case_id: {recipe['case_id']}")
            print(f"baseline: {shape['baseline']['name']} ({shape['baseline']['sha256']})")
            print(f"parameterization: {shape['parameterization']['id']}")
            print("physical_parameters:")
            for name, value in shape["physical_parameters"].items():
                print(f"  {name}: {value:.17g}")
            print(f"resolution: {shape['resolution']}")
            return 0
        if args.command == "audit":
            report = audit_campaign(args.study, deep=args.deep)
            if args.output:
                args.output.mkdir(parents=True, exist_ok=True)
                report.write_json(args.output / "audit.json")
                report.write_markdown(args.output / "report.md")
            print(
                f"campaign audit {'passed' if report.passed else 'failed'}: "
                f"{report.metrics.get('case_count', 0)} cases, "
                f"{len(report.errors)} errors, {len(report.warnings)} warnings"
            )
            return 0 if report.passed else 1
        if args.command == "split":
            manifest = create_campaign_split(
                args.study,
                args.output,
                method=args.method,
                seed=args.seed,
                train_fraction=args.train,
                validation_fraction=args.validation,
                test_fraction=args.test,
                baseline_to_train=args.baseline_to_train,
            )
            print(
                f"wrote split {manifest['split_id']} to {args.output.resolve()} "
                f"with counts {manifest['counts']}"
            )
            return 0
        if args.command == "validate-analysis":
            spec = load_analysis_spec(args.config)
            if args.json:
                print(json.dumps(spec.to_dict(), ensure_ascii=False, indent=2))
            else:
                enabled = sum(
                    1 for condition in spec.boundary_conditions if condition.enabled
                )
                print(f"analysis: {spec.name}")
                print(f"solver_config_id: {spec.solver_config_id}")
                print(f"execution_profile_id: {spec.execution_profile_id}")
                print(f"required_boundaries: {', '.join(spec.required_boundaries) or '(none)'}")
                print(f"enabled_boundary_conditions: {enabled}")
            return 0
        if args.command == "plan-analysis":
            include_splits = tuple(args.include_split) if args.include_split else (
                "train",
                "validation",
                "test",
            )
            plan = prepare_analysis_plan(
                args.study,
                args.config,
                args.output,
                split_file=args.split_file,
                include_splits=include_splits,
            )
            print(
                f"prepared plan {plan['plan_id']} with {len(plan['jobs'])} jobs "
                f"in {args.output.resolve()}"
            )
            return 0
        if args.command == "run-job":
            state = run_analysis_job(
                args.plan,
                index=args.index,
                case_id=args.case_id,
                dry_run=args.dry_run,
                timeout_seconds=args.timeout,
            )
            if args.dry_run:
                print(json.dumps(state, ensure_ascii=False, indent=2))
                return 0
            print(
                f"case {state['case_id']}: {state['status']} "
                f"(return_code={state.get('return_code')})"
            )
            return 0 if state["status"] == "completed" else 1
        if args.command == "analysis-status":
            summary = collect_analysis_status(args.plan, args.output)
            if args.json:
                print(json.dumps(summary, ensure_ascii=False, indent=2))
            else:
                print(f"plan {summary['plan_id']}: {summary['counts']}")
            return 0
        if args.command == "collect-results":
            manifest = collect_results(args.plan, args.output, strict=args.strict)
            print(
                f"collected {manifest['case_count']} cases / {manifest['row_count']} rows; "
                f"statuses={manifest['case_status_counts']}"
            )
            return 0 if manifest["complete"] else 1
        if args.command == "assemble-dataset":
            manifest = assemble_surrogate_dataset(
                args.study,
                args.results,
                args.output,
                targets=args.target,
                split_file=args.split_file,
                include_incomplete=args.include_incomplete,
                include_descriptors=args.descriptors,
            )
            print(
                f"assembled dataset {manifest['dataset_id']} with "
                f"{manifest['case_count']} rows ({manifest['excluded_case_count']} excluded)"
            )
            return 0
    except (FileNotFoundError, KeyError, TypeError, ValueError, RuntimeError) as error:
        print(f"bladeatlas: error: {error}", file=sys.stderr)
        return 2
    parser.error("unhandled command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
