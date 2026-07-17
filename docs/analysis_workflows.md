# Downstream analysis workflows

BladeAtlas は形状生成だけでなく、キャンペーン監査、データ分割、解析計画、実行台帳、結果検証、学習表への結合までを `case_id` とSHA-256でつなぎます。solverの物理モデルそのものは外部adapterが担当します。

## 1. キャンペーンを監査する

```powershell
bladeatlas audit output\rotor67_study --deep --output output\audit
```

shallow監査はmanifest、ファイルhash、recipe由来の `case_id`、baseline digest、quality record、境界mapを照合します。`--deep` は `geometry.npz` を読み直し、tetra、watertight/manifold、体積、patchを再検査します。解析計画の作成前にもshallow監査が自動実行されます。

## 2. train / validation / testを固定する

```powershell
bladeatlas split output\rotor67_study `
  --output output\split.csv `
  --method maximin --seed 6701 `
  --train 0.70 --validation 0.15 --test 0.15
```

`maximin` は正規化DOE空間で各subsetを広げ、`hash` はcase identityに基づく単純で安定な割当です。どちらも再実行可能なCSVとmanifestを出力します。neutral baselineは既定でtrainへ固定されます。

補間性能だけでなく外挿性能も議論する場合は、このrandom splitとは別に、特定因子範囲や別DOE seedをholdoutする実験を作成してください。

## 3. 解析設定を検証する

```powershell
bladeatlas validate-analysis examples\ansys_static_analysis.toml
bladeatlas validate-analysis examples\ansys_static_analysis.toml --json
```

`solver_config_id` はanalysis、mesh level、input、conditions、境界条件、期待出力から作られます。`execution_profile_id` はcommand、working directory、環境変数、timeout、schedulerから別に作られます。物理設定と計算機実行条件を混ぜないためです。

境界条件の詳細は [boundary conditions](boundary_conditions.md) を参照してください。

## 4. ケース別解析計画を作る

```powershell
bladeatlas plan-analysis output\rotor67_study `
  examples\ansys_static_analysis.toml `
  --split-file output\split.csv `
  --include-split train `
  --output output\ansys_plan
```

出力には次が含まれます。

- `plan.json`: study/config/split hash、科学設定ID、実行profile ID、job一覧
- `jobs.csv`: array job用index、case、input hash、case manifest hash、境界manifest hash
- `slurm_array.sh`: scheduler設定から作るSLURM array template
- `cases/<case_id>/analysis_case.json`: adapter入力契約
- `cases/<case_id>/result_template.json`: adapter出力契約
- `cases/<case_id>/state.json`: planned/running/completed/failed台帳
- 境界条件が有効な場合のsolver別bundleとreview checklist

既存plan directoryへ異なる設定IDを上書きすることはできません。新しい科学設定には新しいdirectoryを使います。

## 5. adapterを実行する

解析設定の `execution.command` はshell文字列ではなくtoken配列です。`shell=False` で実行されます。利用できる主なplaceholderは次です。

- `{python}`, `{plan_dir}`, `{run_dir}`, `{case_file}`, `{case_id}`
- `{input_file}`, `{study_dir}`, `{case_dir}`, `{config_dir}`
- `{solver_config_id}`, `{execution_profile_id}`
- 境界bundleがある場合: `{boundary_manifest}`, `{ansys_boundary_script}`, `{abaqus_boundary_include}`, `{calculix_boundary_include}`

```powershell
bladeatlas run-job output\plan --index 0 --dry-run
bladeatlas run-job output\plan --index 0
bladeatlas analysis-status output\plan --output output\status.csv
```

stdout/stderr、return code、開始終了時刻、attempt、result file hashがケース別に保存されます。SLURMでは `sbatch output/plan/slurm_array.sh` を使えます。商用solverのlicense queueやHPC policyはadapter側で管理してください。

## 6. result contract

adapterはケースdirectoryへ `results.json` を書きます。最低限の形は次です。

```json
{
  "schema_version": "1.0",
  "case_id": "...",
  "solver_config_id": "...",
  "execution_profile_id": "...",
  "status": "succeeded",
  "solver": {"name": "ansys-mechanical", "version": "2026 R1"},
  "input_sha256": "...",
  "boundary_conditions_sha256": null,
  "quantities": [
    {"name": "mass", "value": 0.123, "unit": "kg"}
  ],
  "messages": []
}
```

case、設定ID、input hash、境界条件hash、solver名、quantity名、unit、有限数を検証します。失敗・欠損・invalid結果は削除せずstatusと理由を保持します。

## 7. 結果を集約し学習表を作る

```powershell
bladeatlas collect-results output\plan `
  --output output\results_long.csv --strict

bladeatlas assemble-dataset output\rotor67_study output\results_long.csv `
  --split-file output\split.csv `
  --target maximum_von_mises_stress `
  --target mass `
  --output output\surrogate_dataset.csv
```

long tableは解析監査用です。wide tableは `design_matrix.csv` のnormalized/physical factors、geometry descriptors、split、選択したscalar targetsをcase IDで結合します。schemaとsource hashを別manifestへ保存します。

場データを教師値にする場合は、全ケースで同じtopology/resolutionを使うか、別途registration／共通basisを導入してください。scalar tableだけで場の整合性は保証されません。

## ライセンス不要のend-to-end確認

`examples/synthetic_analysis.toml` はsolver契約を確認するだけの非物理adapterです。

```powershell
bladeatlas plan-analysis output\rotor67_study `
  examples\synthetic_analysis.toml --output output\synthetic_plan

bladeatlas run-job output\synthetic_plan --index 0
bladeatlas collect-results output\synthetic_plan `
  --output output\synthetic_results.csv
```

出力はCAE予測ではなく、pipeline regression test専用です。

## Structural / modalの研究上の注意

`structure.inp` はC3D4 tetra、patch node set、element-face surfaceを持ちます。材料、density、root model、rotation speed、prestress、platform/fillet/disk、cold-to-hot correction、mesh levelを独立した実験仮定として記録してください。

固有値は拘束と遠心prestressに敏感です。最低3段階のmesh convergence、free-freeなら剛体mode、fixed-rootなら正の固有値を確認します。ANSYS固有手順は [ANSYS workflow](ansys_workflow.md) を参照してください。

## CFDの研究上の注意

翼solidではなく、annulusの1-pitch sectorから翼を差し引いた流体体積を作ります。Rotor 67は22枚なのでpitchは `2*pi/22` radです。少なくとも `inlet`, `outlet`, `periodic_minus`, `periodic_plus`, `hub`, `shroud`, `blade_wall` が必要です。

tip clearance、extension、periodic transform、prism layer、first height、growth rate、target y+、mesh quality、turbulence model、wall treatment、operating point、rotation origin/axisを別manifestへ保存します。高Reynolds数RANSでtetraのみを「CFD-ready」と扱わず、solver QA、質量収支、3格子収束を実施してください。
