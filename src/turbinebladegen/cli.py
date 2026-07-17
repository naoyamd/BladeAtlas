"""Command-line interface for reproducible blade studies."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Sequence

from .baselines import available_baselines, load_baseline
from .config import load_study_config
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
    except (FileNotFoundError, KeyError, TypeError, ValueError, RuntimeError) as error:
        print(f"tbg: error: {error}", file=sys.stderr)
        return 2
    parser.error("unhandled command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
