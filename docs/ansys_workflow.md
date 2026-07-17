# ANSYSを主経路にした解析受け渡し

本システムは形状・設計変数・品質記録をソルバー非依存の正本とし、ANSYS専用形式を正本にはしません。各ケースの `geometry/solver_transfer.json` が、単位、座標系、境界ID、ファイル名、推奨インポート経路を機械可読に対応付けます。

## Mechanical：推奨経路

推奨ファイルは `geometry/structure.inp` です。これは部品・アセンブリ構文を含まない単一のC3D4ソリッドメッシュで、次を保持します。

- `ROOT_CLAMP` などの `*NSET`：節点ベースのNamed Selection
- `FACE_ROOT_CLAMP`、`FACE_SURFACE_1` などの `*SURFACE`：面ベースのNamed Selection
- `BLADE_SOLID`：全C3D4要素集合
- 座標単位：m（材料、荷重、拘束、解析ステップは未定義）

ANSYS WorkbenchのExternal ModelはAbaqus INPとNastran BDFをサポートし、外部メッシュからソリッド形状を合成できます。また、読み込んだ節点・要素・面コンポーネントをNamed Selectionへ渡せます。詳細はANSYS公式の [External Model](https://ansyshelp.ansys.com/public/Views/Secured/corp/v261/en/wb2_help/wb2h_ModelLoadapp.html) と [mesh-based geometry import](https://ansyshelp.ansys.com/public/Views/Secured/corp/v251/en/wb_sim/ds_external_model_import.html) を参照してください。

Workbenchでは次の順序で扱います。

1. `External Model` を配置し、`structure.inp` をData Sourceに指定する。
2. Unit Systemをm-kg-sの整合単位系に設定する。
3. `Process Nodal Components` と `Process Face Components` を有効にしてUpdateする。
4. External ModelのSetupをStatic StructuralまたはModalのModelへ接続する。
5. 実材料を割り当て、`FACE_ROOT_CLAMP`（または用途に応じて `ROOT_CLAMP`）へ拘束を設定する。
6. 回転体解析では回転速度、遠心荷重、prestress、座標軸を別の解析条件として明示する。
7. メッシュ収束を確認する。本出力は一次tetraの受け渡しメッシュで、最終精度を保証する専用ANSYSメッシュではない。

## 境界条件bundleを使う

`examples/ansys_static_analysis.toml` のように `[[boundary_conditions]]` を定義して `plan-analysis` を実行すると、ケースごとに `apply_boundary_conditions_mechanical.py` と `boundary_review.md` が生成されます。

```powershell
bladeatlas validate-analysis examples\ansys_static_analysis.toml
bladeatlas plan-analysis output\rotor67_study `
  examples\ansys_static_analysis.toml `
  --output output\ansys_plan
```

MechanicalのScriptingペインでケースのスクリプトを実行する前に、External Modelがplanでhash固定された `structure.inp` を読み込んでいること、Nodal/Face Componentsが処理済みであること、解析が一つだけであることを確認します。スクリプトは欠落・重複Named Selection、同名条件、複数analysisを検出すると停止し、solveは呼びません。

圧力の正負、局所座標、遠心荷重、prestressは形状タグだけから安全に推測できません。詳細は [境界条件の半自動化](boundary_conditions.md) を参照してください。

`geometry/structure.bdf` もExternal Modelの代替入力です。CTETRA、PSOLID、SET1を持つ標準的なNastran Bulk Dataですが、`MAT1 1` はインポート成立確認用のゼロ密度ダミーです。解析前に必ず実材料へ置き換えてください。BDFでは文字列の境界名が標準化されていないため、SET1 IDと名称の対応は `solver_transfer.json` を正とします。

### CDBを直接生成しない理由

External Modelが受け付けるCDBは、MAPDLがblocked形式で保存したものに限定されます。公式にも `CDWRITE,DB` による作成が指定されています。そのため、見かけだけのASCII CDBを自作せず、正式サポートされるINP/BDFを直接渡します。必要な場合はANSYS側で読み込み後にMAPDLのblocked CDBへ変換してください。

## Fluent／CFX：流体領域は下流で作る

`blade.stl` と `patches/*.stl` は翼壁の表面入力です。`structure.inp`、`structure.bdf`、`structure.msh` のtetraは翼の**構造ソリッド**であり、CFDの流体メッシュではありません。

Rotor 67のCFDでは、ANSYS Discovery/SpaceClaim、Fluent Meshing、ICEM CFD、または任意の外部メッシャで次を作成します。

1. 22枚翼に対応する `2*pi/22` radの一翼間流路セクタを作る。
2. hub、shroud、inlet、outletを設け、翼を流体領域から差し引く。
3. 実験仮定に合わせてtip clearanceと入口・出口延長を設定する。
4. `blade_wall`、`hub`、`shroud`、`inlet`、`outlet`、`periodic_minus`、`periodic_plus` を命名する。
5. prism層、first height、growth rate、目標y+を決め、表面・体積品質と格子収束を確認する。
6. Fluent `.msh.h5` またはCFXで扱うメッシュへ変換して解析する。

ANSYS公式資料では、DiscoveryはSTLを読み込め、ICEM CFDはSTLなどの三角形表面を形状定義として扱えます。またFluentは表面／境界メッシュから3D体積メッシュを作成する経路を提供しています（[Discovery supported formats](https://ansyshelp.ansys.com/public/Views/Secured/corp/v261/en/pdf/Discovery_Documentation.pdf)、[ICEM CFD manual](https://ansyshelp.ansys.com/public/Views/Secured/corp/v261/en/pdf/Ansys_ICEM_CFD_Users_Manual.pdf)、[Fluent mesh sources](https://ansyshelp.ansys.com/public/Views/Secured/corp/v261/en/flu_ug/flu_ug_GridImport.html)）。ワークフローごとにfaceted geometryの制約が異なるため、利用バージョンで読込経路を確認してください。

## 他ソルバーとの対応

| 目的 | 主な出力 | 想定用途 |
|---|---|---|
| ANSYS Mechanical | `structure.inp` | External Model、面／節点Named Selection |
| Abaqus / CalculiX | `structure.inp` | C3D4メッシュ、node set、element surface |
| Nastran系 | `structure.bdf` | CTETRA/PSOLID/SET1交換 |
| Gmsh系 | `structure.msh` | Physical group付きsolid/surface mesh |
| VTK系 | `structure_volume.vtu`, `structure_boundary.vtu` | ParaView、独自後処理、品質確認 |
| CFDメッシャ／CAD | `blade.stl`, `patches/*.stl`, `blade.obj` | 翼壁表面、流体領域作成の入力 |
| Python／サロゲート前処理 | `geometry.npz`, `sections.csv` | 座標・接続・境界IDの損失なし読込 |

結果表は `case_id` を形状キー、`solver_config_id` と `mesh_level` を解析条件キーとして分離してください。こうすると、同じ形状へANSYSと他ソルバーを適用した検証結果を混同せずに比較できます。
