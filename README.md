# BladeAtlas

[![CI](https://github.com/naoyamd/BladeAtlas/actions/workflows/ci.yml/badge.svg)](https://github.com/naoyamd/BladeAtlas/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/code-MIT-green.svg)](LICENSE)
[![NASA data rights](https://img.shields.io/badge/Rotor%2067%20data-US%20Government%20Work-blue.svg)](THIRD_PARTY_NOTICES.md)

NASA Rotor 67 を基準に、サロゲートモデル学習用の多様なターボ機械翼を再現可能に生成する Python システムです。各形状はSTLだけで管理せず、設計因子、正規化DOE座標、基準形状、生成法、解像度を含む自己完結レシピで管理します。

> **English summary:** BladeAtlas generates traceable, space-filling parametric turbomachinery-blade datasets, starting from the public-use NASA Rotor 67 geometry. It exports solver-neutral meshes and ANSYS-friendly named boundaries while preserving a self-contained recipe for exact reconstruction.

本プロジェクトは研究用プロトタイプです。NASAまたはANSYSの公式製品・承認済みモデルではありません。

主な機能:

- NASA TP-2879 Table I から目視二重確認した Rotor 67 の14断面・各35点を内蔵
- chord、thickness、camber、twist、sweep、lean、前縁／後縁厚みの18因子
- random-shift Halton候補と greedy maximin によるnestedな空間充填DOE
- 断面交差、正厚み、tetra Jacobian、watertight/manifold、体積、境界タグの品質ゲート
- STL、OBJ、VTU、Gmsh MSH 2.2、Abaqus/CalculiX/ANSYS INP、Nastran BDF、CSV、NPZ出力
- root、tip、surface 1/2、leading/trailing edge の生成時トポロジに基づく境界タグ
- `recipe.json` だけから同一形状・同一メッシュを再構成するCLI
- 任意の同形式断面JSONを読み込めるため、他の圧縮機・タービン翼へ交換可能
- campaign監査、決定論的train/validation/test分割、solver-neutral解析台帳
- 物理タグからANSYS Named Selection／Abaqus・CalculiX setへ解決するreview-gated境界条件
- 結果JSON検証、失敗を保持したlong table、サロゲート学習用wide table生成

```mermaid
flowchart LR
    A["Traceable baseline"] --> B["Space-filling DOE"]
    B --> C["Parametric blade morphing"]
    C --> D{"Geometry and mesh QA"}
    D -->|accepted| E["ANSYS / Abaqus / Nastran structural mesh"]
    D -->|accepted| F["CFD wall surfaces"]
    D -->|accepted| G["NPZ / CSV surrogate inputs"]
    D -->|rejected| H["Reasoned rejection log"]
    C --> I["Self-contained recipe and case_id"]
    I --> C
```

## セットアップ

Python 3.11以上を使用します。Windows PowerShellの例です。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q
```

コア依存は NumPy（BSD-3-Clause）のみです。Gmsh、商用CAD、商用メッシャは必須でも同梱でもありません。

## まず16形状を生成する

```powershell
.\.venv\Scripts\tbg.exe generate examples\rotor67_campaign.toml --output output\rotor67_study
```

`bladeatlas` も同じCLIとして利用できます。既存スクリプトとの互換性のため、短縮名 `tbg` も維持しています。

小さな動作確認なら、`n_cases`、`n_span`、`n_chord`、`n_thickness` を下げてください。論文用解析では必ずメッシュ収束性を別途確認してください。

単一形状は物理因子を直接指定できます。

```powershell
.\.venv\Scripts\tbg.exe single `
  --baseline rotor67 `
  --set chord_scale_tip=1.04 `
  --set twist_delta_tip_deg=1.5 `
  --set lean_tip_chord=-0.02 `
  --output output\one_blade
```

## 形状因子と完全再構成

各ケースの `recipe.json` には次が保存されます。

- 全物理因子の確定値
- DOEの `[0,1]^d` 正規化座標と因子順
- `physical-span-modes-v1` というパラメータ化バージョン
- 基準翼の完全な座標スナップショットとSHA-256
- span/chord/thickness方向の離散化数
- SI単位と座標系
- 生成器バージョン

`case_id` は形状を完全に決める正規化レシピのSHA-256先頭16桁です。同じ基準翼・因子・解像度なら、DOE seedや保存場所が違っても同じIDになります。

```powershell
.\.venv\Scripts\tbg.exe inspect-recipe output\rotor67_study\cases\CASE_ID\recipe.json
.\.venv\Scripts\tbg.exe reconstruct `
  output\rotor67_study\cases\CASE_ID\recipe.json `
  --output output\reconstructed
```

テストでは元ケースと再構成ケースの全座標、tetra接続、境界面、境界IDが配列として完全一致することを検証します。

## 設計変数

| 因子 | 意味 | 中立値 |
|---|---|---:|
| `chord_scale_root/mid/tip` | 局所chord倍率 | 1 |
| `thickness_scale_root/mid/tip` | 局所t/c倍率 | 1 |
| `camber_scale_root/mid/tip` | chord lineからのcamber残差倍率 | 1 |
| `twist_delta_root/mid/tip_deg` | stacking point周りの加算restagger角 | 0 deg |
| `sweep_mid/tip_chord` | 軸方向移動量 / 局所chord | 0 |
| `lean_mid/tip_chord` | 周方向移動量 / 局所chord | 0 |
| `leading_edge_thickness_scale` | 前縁近傍の厚み倍率 | 1 |
| `trailing_edge_thickness_scale` | 後縁近傍の厚み倍率 | 1 |

root/mid/tip間は形状保持型の区分線形関数で補間します。正の倍率は設定範囲で正に保たれ、範囲外値のclipは行いません。無効形状は理由付きで `rejected.csv` に残ります。

## 出力構造

```text
study/
  study.resolved.json          # 解決済み設定
  baseline.snapshot.json       # キャンペーン共通の基準形状
  design_matrix.csv            # unit座標 + 物理因子
  rejected.csv                 # 棄却候補と理由
  coverage.json                # DOE距離・周辺被覆率
  manifest.json
  cases/<case_id>/
    recipe.json                # 自己完結の再構成原本
    parameters.json            # 因子・形状descriptor
    provenance.json
    quality.json
    manifest.json              # 全ファイルSHA-256
    geometry/
      geometry.npz             # 構造化表面 + solid meshの正本
      sections.csv
      blade.stl                # watertight互換殻
      patches/*.stl
      structure_volume.vtu     # tetra + region_id
      structure_boundary.vtu   # triangle + boundary_id
      structure.msh            # Gmsh MSH 2.2 Physical tags
      structure.inp            # C3D4 + node/face sets（ANSYS推奨）
      structure.bdf            # Nastran CTETRA + SET1
      solver_transfer.json     # 単位・境界・ソルバー経路
```

境界IDは `101 root_clamp`, `102 surface_1`, `103 surface_2`, `104 tip`, `105 leading_edge`, `106 trailing_edge`、体積IDは `1 blade_solid` です。NASA原表がsurface 1/2をpressure/suctionと明示対応していないため、誤った意味付けを避けて中立名を維持しています。

## 他の翼を使う

組込み基準をJSONとして書き出すと、入力スキーマの完全な例になります。

```powershell
.\.venv\Scripts\tbg.exe export-baseline analytic_demo my_blade.json
```

各断面はSI単位の `x_m`, `radius_m`, `theta_1_rad`, `theta_2_rad` とhub-to-tipの `eta` を持ちます。2面は同じ子午面サンプル点を共有し、`eta` は0から1へ単調増加させます。編集後はTOMLの `baseline` にJSONパスを指定してください。詳細は [baseline schema](docs/baseline_schema.md) を参照してください。

## 解析への使い分け

- 構造／固有値: ANSYS Mechanicalでは `structure.inp` をWorkbench External Modelへ読み込むのが推奨経路です。`ROOT_CLAMP`などのnode setと `FACE_ROOT_CLAMP`などのface surfaceをNamed Selectionとして利用できます。`structure.bdf`、`structure.msh`、`structure_volume.vtu` も保持するため、Nastran、Abaqus/CalculiX、Gmsh/VTK系へ交換できます。ただし翼根をhub cutで固定する理想化モデルです。材料、遠心荷重、prestress、実際のplatform/fillet/diskは利用者が追加します。
- CFD: `blade.stl` とpatch面は翼壁形状です。CFDに必要なのは流路sectorから翼を引いた流体体積であり、本リポジトリのsolid tetraを流体メッシュとして使ってはいけません。periodic面、hub、shroud、inlet/outlet、tip clearance、境界層prism、目標y+を下流メッシャで設定してください。
- サロゲート学習: `design_matrix.csv` を入力因子、解析結果を教師値としてcase_idでjoinします。メッシュ依存の場データには同じ解像度／トポロジの `geometry.npz` が使えます。

詳しい仮定と論文記載例は [methodology](docs/methodology.md)、[analysis workflows](docs/analysis_workflows.md)、[ANSYS workflow](docs/ansys_workflow.md) にあります。

## 研究キャンペーンを解析へつなぐ

```powershell
bladeatlas audit output\rotor67_study --deep --output output\audit
bladeatlas split output\rotor67_study --output output\split.csv --method maximin
bladeatlas validate-analysis examples\ansys_static_analysis.toml
bladeatlas plan-analysis output\rotor67_study `
  examples\ansys_static_analysis.toml `
  --split-file output\split.csv `
  --output output\ansys_plan
```

境界条件が有効なら、各解析ケースへ `boundary_conditions.resolved.json`、ANSYS Mechanicalスクリプト、Abaqus／CalculiX include、review checklistを生成します。スクリプトはNamed Selectionや重複を事前検査し、solveは開始しません。設定法と安全境界は [境界条件の半自動化](docs/boundary_conditions.md) を参照してください。

## Rotor 67の出典と権利

基準形状の一次資料は [NASA TP-2879 / NTRS Document ID 19900001929](https://ntrs.nasa.gov/citations/19900001929) です。NTRSはこの資料を `Public`、`Work of the US Gov. Public Use Permitted` と明記しています。本コードはMIT、NASA由来データは `LicenseRef-US-Government-Work-Public-Use-Permitted` として別管理します。NASAロゴ等は含みません。NASAによる審査・承認・推奨を示すものではありません。

Rotor 67表は設計回転数時のhot/aerodynamic shapeです。cold manufacturing shape、platform、attachment、disk、材料定数は公開表に含まれません。詳細は [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) を参照してください。

## 既知の限界

- 前後縁円は現版では有限厚みを保つ平面patchとしてsolid化し、真円B-repではありません。
- 断面交差は検査しますが、全3D面の厳密なtriangle-triangle自己交差は外部CAD/mesherでも再検査してください。
- 内蔵tetraは対応点間を構造化分割した粗解析用です。高精度FEAやRANSには専用メッシャと格子収束試験が必要です。
- Surface 14から実翼端への1.016 mm clearanceは局所子午面法線で適用しています。

## 開発確認

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\tbg.exe baselines
```

公開プロジェクトへの変更手順は [CONTRIBUTING.md](CONTRIBUTING.md)、脆弱性の連絡方法は [SECURITY.md](SECURITY.md) を参照してください。
