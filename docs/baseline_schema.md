# Baseline JSON schema

内部座標は必ずSI単位です。軸は `x`、半径は `r`、周方向角は `theta` とし、Cartesian変換は `(x, r cos(theta), r sin(theta))` です。

```json
{
  "schema_version": "1.0",
  "coordinate_system": "cylindrical-axial-radial-angular",
  "units": {"linear": "m", "angular": "rad"},
  "name": "my_blade",
  "description": "...",
  "blade_count": 22,
  "provenance": {
    "source": "...",
    "license": "..."
  },
  "sections": [
    {
      "eta": 0.0,
      "x_m": [0.0, 0.01, 0.02],
      "radius_m": [0.10, 0.101, 0.102],
      "theta_1_rad": [0.01, 0.02, 0.03],
      "theta_2_rad": [0.00, 0.01, 0.02]
    }
  ],
  "hub_x_radius_m": [[-0.1, 0.09], [0.2, 0.13]],
  "shroud_x_radius_m": [[-0.1, 0.26], [0.2, 0.24]]
}
```

要件:

- 断面は2個以上、`eta` は0から1まで厳密単調増加
- 各断面は3点以上
- 1断面内の4配列は同じ長さ
- 連続する `(x,r)` は異なる点
- `r > 0`、全値finite
- point 0がleading edge側、最終点がtrailing edge側
- surface 1/2は同じ `(x,r)` サンプルを共有

読み込み時に各断面は子午面arclengthへ正規化され、cosine-spaced chord座標へ補間されます。その後、断面間を `eta` で補間します。

`provenance` には少なくとも原典、利用条件、形状状態（cold/hot）、単位変換、座標変換、既知の欠落部を記録してください。`hub` と `shroud` は将来の流路生成用で、現版のblade solid生成では必須ではありません。
