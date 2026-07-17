# Downstream analysis workflows

## Structural and modal analysis

`structure.inp` はC3D4 tetra、patch node set、element-face surfaceを持ちます。ANSYS Workbench External Modelでは面／節点Named Selectionとして、Abaqus/CalculiX系では通常の集合として利用できます。ANSYS固有の手順は [ANSYS workflow](ansys_workflow.md) を参照してください。ただし次を独立した実験仮定として記録してください。

- material model、density、elastic constants
- root boundary condition
- centrifugal speed and prestress
- platform/fillet/disk idealization
- cold-to-hot correction
- mesh refinement level

固有値は固定条件と遠心prestressに敏感です。最低3段階で固有振動数のmesh convergenceを確認し、free-freeなら6剛体モード、fixed-rootなら正の固有値を確認します。

## CFD

翼solidではなく、annulusの1-pitch sectorから翼を差し引いた流体体積を作ります。必要patchは少なくとも `inlet`, `outlet`, `periodic_minus`, `periodic_plus`, `hub`, `shroud`, `blade_wall` です。Rotor 67は22枚なのでpitchは `2*pi/22` radです。

本システムの `blade.stl`／patch STLを外部メッシャへ渡し、次を別manifestに保存してください。

- tip clearance model
- inlet/outlet extensions
- periodic transform
- boundary-layer prism count、first height、growth rate
- target y+
- cell count and quality
- turbulence model and wall treatment
- operating point and rotating-frame convention

高Reynolds数RANSでtetraのみのメッシュを「CFD-ready」と扱わないでください。`checkMesh`等のsolver固有QA、質量収支、3格子収束を実施します。

## Surrogate dataset joins

`design_matrix.csv` の `case_id` を唯一のjoin keyにします。推奨する教師データ表は次の形です。

```text
case_id,solver_config_id,mesh_level,quantity,value,unit,status
```

解析失敗も削除せずstatusと理由を保存します。同じshapeに複数mesh/solver設定を持たせる場合、`case_id`に混ぜず `solver_config_id` と `mesh_level` を別軸にします。

train/testは同じDOEのランダム行分割だけで済ませず、別seedの独立space-filling setを推奨します。適応サンプリングを行う場合も初期DOEと追加点の由来を保持します。
