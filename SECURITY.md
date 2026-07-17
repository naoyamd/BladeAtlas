# Security policy

## Supported versions

The current `main` branch is the supported research version. No long-term support branch is maintained yet.

## Reporting a vulnerability

Please use GitHub's private vulnerability reporting feature for this repository. Do not include credentials, proprietary solver models, restricted geometry, or sensitive result data in a public issue.

For ordinary numerical defects, invalid geometries, or reproducibility problems that do not expose sensitive information, open a normal GitHub issue with the smallest reproducible configuration and the relevant `case_id`.

BladeAtlas is research software and is not qualified for safety-critical design decisions. Independently validate generated geometry, meshes, materials, loads, boundary conditions, and solver convergence before engineering use.
