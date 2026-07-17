# 境界条件の半自動化

BladeAtlas は、形状生成時に付けた物理タグを解析条件へ決定論的に結び付けます。完全自動 solve は行いません。入力値、単位、方向、Named Selection、材料、解析種別を研究者がレビューしてから適用する「review-gated」方式です。

## 対応する条件

| `kind` | 必須指定 | 現在の出力 |
|---|---|---|
| `fixed_support` | `target` | ANSYS Fixed Support、Abaqus/CalculiX `*BOUNDARY` |
| `displacement` | `target`, `components`, `unit`, `coordinate_system="global"` | ANSYS Displacement、Abaqus/CalculiX `*BOUNDARY` |
| `pressure` | `target`, 非負の`value`, `unit`, `normal_direction` | ANSYS Pressure、Abaqus `*DSLOAD`、CalculiX `*DLOAD` |

値は生成メッシュの m-kg-s 系へ変換されます。変位は `m`, `cm`, `mm`, `um`、圧力は `Pa`, `kPa`, `MPa`, `GPa` を受け付けます。局所座標系、時刻歴、空間分布、遠心荷重、温度、CFD入口・出口条件は、誤った暗黙変換を避けるため現版では自動化しません。

## TOML例

```toml
[[boundary_conditions]]
name = "clamped_root"
kind = "fixed_support"
target = "root_clamp"

[[boundary_conditions]]
name = "axial_stop"
kind = "displacement"
target = "tip"
components = { x = 0.0 }
unit = "mm"
coordinate_system = "global"

[[boundary_conditions]]
name = "uniform_pressure"
kind = "pressure"
target = "surface_1"
value = 25.0
unit = "kPa"
normal_direction = "inward"
```

`pressure` の値は大きさとして非負にし、`normal_direction` を `inward` または `outward` で必ず明示します。Abaqus/CalculiX と Mechanical へ渡す際は、inward を正、outward を負のsolver値として記録します。適用後は必ず圧力矢印を確認してください。

NASA原表は `surface_1` と `surface_2` をpressure/suction面へ明示対応させていません。空力条件との対応が別資料や流れ方向で確立するまでは、中立名のまま扱います。

## タグ解決

各ケースの `geometry/solver_transfer.json` が正本です。

| 物理タグ | ANSYS Mechanical | Abaqus | CalculiX | その他 |
|---|---|---|---|---|
| `root_clamp` など | `FACE_ROOT_CLAMP` などのface Named Selection | `ROOT_CLAMP` node set / `FACE_ROOT_CLAMP` surface | node set / C3D4 face element set | Gmsh Physical ID、Nastran SET1 ID、STL patch |

境界条件が有効な解析計画では、`analysis.input_file` は生成済み `geometry/structure.inp` でなければなりません。別のINPやBDFを暗黙に同一視しません。入力INP、境界map、条件、生成物はSHA-256で解析ケースへ固定されます。

## 生成物

`plan-analysis` は各 `plan/cases/<case_id>/` に次を作ります。

- `boundary_conditions.resolved.json`: 条件、SI変換値、全solver mapping、hash、review gate
- `apply_boundary_conditions_mechanical.py`: Mechanical Scriptingペインで実行する候補生成スクリプト
- `boundary_conditions_abaqus.inp`: analysis step内でincludeする条件
- `boundary_conditions_calculix.inp`: analysis step内でincludeする条件
- `boundary_review.md`: ケース別の必須確認表

Mechanicalスクリプトは、Named Selectionが欠落・重複している場合、同名の生成済み条件がある場合、解析が複数ある場合、またはMechanical解析でない場合に停止します。スクリプト自身はsolveを呼びません。

## ANSYS Mechanicalでの使用

1. Workbench External Modelへ、解析計画がhash固定した `structure.inp` を読み込みます。
2. `Process Nodal Components` と `Process Face Components` を有効にして更新します。
3. Mechanicalモデルに解析が一つだけある状態で、ケースの `apply_boundary_conditions_mechanical.py` をScriptingペインから実行します。
4. `boundary_review.md` と照合し、Named Selection、単位、座標系、圧力矢印を確認します。
5. 材料、section、接触、遠心荷重、prestress、解析設定、result requestを別途設定します。
6. 代表ケースで手動設定との一致を確認してから、同じ科学設定IDのキャンペーンへ展開します。

生成コードは、ANSYS公式Mechanical APIの [`DataModel.GetObjectsByName`](https://ansyshelp.ansys.com/public/Views/Secured/corp/v242/en/act_script/mech_apis_ObjectAccess.html)、[Named SelectionへのFixed Support scoping](https://ansyshelp.ansys.com/public/views/secured/corp/v251/en/act_script/act_script_examples_scope_BC.html)、[Analysis objectのload/support追加API](https://ansyshelp.ansys.com/public/Views/Secured/corp/v252/en/act_script/mech_apis_AnalysisObject.html) に沿う最小限の操作だけを出力します。利用するANSYS版でAPI互換性を確認してください。

## Abaqus / CalculiX

生成includeはmesh、material、section、stepを定義しません。Abaqus版はexport済みelement surfaceへ `*DSLOAD` を適用し、CalculiX版はC3D4の各face element setへ `*DLOAD` の `P1`〜`P4` を適用します。制約は対応するnode setへ `*BOUNDARY` を適用します。解析stepの意図した位置でincludeし、solverのinput checkを必ず実行してください。

## 意図的に自動化しないもの

- Rotor 67の実回転軸・回転中心・回転速度からの遠心body load
- prestressed modalのstep連成
- CFD圧力場のmesh-to-mesh mapping
- local cylindrical coordinate systemとcyclic symmetry
- platform、fillet、disk、接触を含む実機root condition
- CFD流体領域のinlet/outlet/periodic/hub/shroud条件

これらは形状タグだけから安全に推測できません。将来adapterを追加する場合も、原点、軸、単位、符号、補間法を科学設定として明示し、hashへ含めます。
