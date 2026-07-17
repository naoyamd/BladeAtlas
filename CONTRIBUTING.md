# Contributing to BladeAtlas

Issue reports, validation results, additional public-domain blade baselines, and solver-export improvements are welcome.

## Development setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q
```

Linux and macOS users can replace the executable paths with `.venv/bin/python`.

## Pull requests

1. Keep geometry generation deterministic. A shape-changing modification must either preserve existing `case_id` results or introduce a new parameterization/schema version.
2. Add tests for geometry, mesh connectivity, boundary tags, recipes, or exporters affected by the change.
3. Do not commit generated campaigns, solver results, proprietary meshes, commercial solver files, credentials, or third-party data without clear redistribution rights.
4. Record the source, license or public-use status, units, coordinate convention, and transcription method for every new baseline.
5. Run `python -m pytest -q` before opening a pull request.

## Scientific changes

Changes to parameter bounds, DOE algorithms, geometry screening, or mesh-quality thresholds can affect published datasets. Describe the motivation, expected numerical impact, and a reproducible validation case in the pull request.

By contributing code, you agree that it may be distributed under the repository's MIT license. Data contributions retain their documented rights status and must be separable from the MIT-licensed source code.
