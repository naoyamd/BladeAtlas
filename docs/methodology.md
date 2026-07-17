# Methodology and paper-facing assumptions

## Geometry representation

基準断面の2面を同じ子午面座標 `u` 上で表し、周方向距離を `s=r theta` とします。断面平均線と半厚みは

```text
m(u) = (p1(u) + p2(u)) / 2
h(u) = (p1(u) - p2(u)) / 2
```

です。leading/trailing edgeを結ぶchord lineからの残差をcamberとし、stacking point `u=0.5` 周りにchord、camber、twistを適用します。厚みはchord倍率と独立のt/c倍率を持ちます。sweepは軸方向、leanは周方向の局所chord比です。

span方向はroot (`eta=0`)、mid (`eta=0.5`)、tip (`eta=1`) の物理因子を区分線形補間します。高次splineのovershootによる無効形状を避け、因子値から変形を一意に再現するためです。

## DOE

各物理因子を設定boundsで `[0,1]` に写像し、randomized shiftを持つHalton列を固定seedで生成します。neutral baselineをanchorにしたgreedy farthest-point順序を取り、候補を幾何品質ゲートへ通します。prefixがnested designとなるため、同じキャンペーン内で3、8、16…ケースの学習曲線を比較できます。

coverage reportは最低点間距離、平均／最大nearest-neighbour距離、各因子のmarginal bin occupancyを保存します。連続空間を有限個で完全に「埋める」とは表現せず、これらの指標で空間充填性を定量化します。

## Mesh

対応するsurface 2からsurface 1までを線形にthickness layerへ分割し、各論理hexahedronを共通対角線周りの6 tetraへ分割します。全tetraを正向きにし、境界面はtetra face incidenceから抽出します。このため、生成時トポロジとpatch tagが保存されます。

hard gate:

- finite coordinates
- minimum paired thickness
- projected section self-intersection 0
- tetra signed volume positive
- tetra normalized volume/longest-edge quality floor
- degenerate boundary triangle 0
- every undirected boundary edge has exactly2 faces
- one connected component、Euler characteristic 2
- boundary signed volume positive
- boundary volumeとtetra volumeの一致
- 全必須patchが非空
- 断面角度幅が1 blade pitch未満

## Rotor 67 data statement

論文には例えば次のように記載できます。

> The baseline aerodynamic surface was reconstructed from the 14 design-speed surfaces of revolution tabulated in NASA TP-2879, Table I (35 paired points per surface). Numeric entries were transcribed independently from rendered table images and retained at the printed precision. The tabulated casing-reference surface 14 was offset inward by the reported 1.016 mm clearance along the local meridional normal to form the physical blade tip. This is a hot aerodynamic surface; the cold manufacturing geometry and detailed root attachment were unavailable.

NASAの原formatted ASCIIはNTRSで公開されていないため、原PDF SHA-256、ページ、表、転記方法、既知点検算をprovenanceへ残します。

## Reproducibility

形状決定情報をcanonical JSONへ変換し、SHA-256先頭16桁をcase_idとします。shape recipeにはDOE順序や保存時刻を含めないため、同じ形状は実験分割が違っても同じIDです。一方、解像度は座標・接続を変えるためcase_idに含めます。

各case recipeは基準座標をinlineで保持するため、元のリポジトリや外部URLが失われても再構成できます。生成物manifestは各ファイルのSHA-256を別に保持します。
