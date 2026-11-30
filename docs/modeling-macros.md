# 建模宏与成对案例

MarkCAD 的宏把一组有明确工程意义的参数转为 FreeCAD 几何。读图时先确定特征、基准和尺寸出处，再由编译器执行并验收。程序提供二维坐标、视图比例和标注关联，宏的选择需要检验跨视图的证据。遇到多个候选几何时，记录它们在哪个视图或量测位置有区别。

## 内六角孔

FH 7128-04 端视图中 `22EF0` 是 `S7`，自动链接到 `22EEB` 的六条边，实物坐标中上下边相距 7 mm。剖视图中 `21A2F` 给孔口端面至孔底 5 mm。六角轮廓位于工件端面内部，剖面确认是从该端面切入的孔。以端视水平边确定法向沿 ±Y 的一对孔壁，孔轴和六角相位可写进标记。

```json
{
  "name": "S7Socket",
  "label": "S7 × 5 内六角孔",
  "operation": "hex_socket",
  "base": "CutThread",
  "across_flats": "HexAcrossFlats",
  "depth": "SocketDepth",
  "origin": [0, 0, 0],
  "rotation": {"axis": [0, 0, 1], "angle_deg": 30},
  "evidence": ["22EF0", "22EEB", "21A2F"]
}
```

`base` 引用前序实体。`HexAcrossFlats` 与 `SocketDepth` 分别由图面尺寸驱动。正六边形在局部 XY 平面内，有一对平面法向沿 ±X。孔从 `origin` 沿局部 +Z 切入。`rotation` 可省略，此时直接使用全局方向。改参写回设计标记后重新编译。FreeCAD 用闭合多边形挤出后与基体求差，入口倒角可与孔腔组合。 [FreeCAD Part Extrude](https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/Part_Extrude.md) · [FreeCAD PartDesign Pocket](https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/PartDesign_Pocket.md)

六个孔壁应为平面，三个平面对的距离各为 7 mm，沿孔轴检查切深。在一个对边方向和一个顶点方向同取半径 3.85 mm，前者应为材料、后者应为空腔。这组检查可区分对角圆近似和真实六角。若 S7 标注指的是外部扳手面，或剖视缺少孔口与切终位置，保留相应的特征归属或深度待定。

## 闭合轮廓拉伸与求交

`extrude` 把局部 XY 平面上的封闭轮廓沿 +Z 拉伸，轮廓项与回转相同：两字段是 `[x, y]`，五字段是 `[圆心x, 圆心y, 半径, 起始角, 终止角]`，第一项必须为点。`length` 为正的拉伸长度，`start` 是局部 Z 起点偏移，`origin` 必填，`rotation` 可选。轮廓可来自端视图、剖视图或自动视图的闭合直边多段线；无法成面或未闭合时编译直接失败。

```json
{
  "name": "FlangeBlank",
  "label": "法兰毛坯",
  "operation": "extrude",
  "profile": [
    [0, 0], ["FlangeWidth", 0],
    ["FlangeWidth", "FlangeDepth"], [0, "FlangeDepth"]
  ],
  "start": "PlateTop",
  "length": "FlangeThickness",
  "origin": ["AxisX", "AxisY", 0],
  "rotation": {"axis": [0, 0, 1], "angle_deg": "FlangePhase"},
  "profile_note": "端视图外轮廓；局部 +Z 指向装配方向。"
}
```

`common` 用两个已有特征求交，可与 `extrude` 组合出限高体、剖切窗口或只保留毛坯实体内某段轮廓的结果。求交为空或不是单一有效实体时构建失败；`cut` 若没有减少基体体积也会失败。这样读图时可以把“外形”和“截断”分开表达，而不必为每个截面另写一个专用宏。

## 用已有的二维和三维对照积累读图经验

每条案例记录图号、修订号和三维文件来源，按实际对应关系保存以下内容。

1. **二维证据**。保留视图和句柄、比例、尺寸引用、材料侧与基准。如果图上没有决定哪一侧或还有其他合理解释，写出可能产生分歧的位置。
2. **三维对照**。从同修订的原始 3D 成品量取截面、关键面、轴向和位置。若保留原生特征树，可额外记录构造依赖。仅有转出的 STEP 时，按可测几何记录，操作顺序单独标为可能的构造方法。
3. **调用规则**。给出触发该宏的证据、可从尺寸绑定的参数、需要对齐的经验项和一个容易混淆的反例。用另一张图验证规则迁移，并对照独立三维件的关键位置。

仓库中 FH 8277-01 保存原始 DWG 和同图号 SLDPRT，可用于建立首条成对案例。FH 7128-04 S7 复验使用二维证据和新生成的模型，能验证宏及标注对应，尚无同图号原始三维件用于检验设计习惯。模糊螺纹代号及配合要求记录为待技术人员对齐项。 [FH 8277-01 案例](case-fh8277-01.md)

下一批宏以多个案例共同需要的结构为单位。例如带轴向与孔肩的斜孔以定位面、轴线和分级孔径为输入，跨多个截面定义的外形以截面和基准为输入，有明确路径的等截面结构以截面和路径为输入。对应的 FreeCAD 操作可以参考放样、扫掠和孔特征。 [FreeCAD Part Loft](https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/Part_Loft.md) · [FreeCAD Part Sweep](https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/Part_Sweep.md) · [FreeCAD PartDesign Hole](https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/PartDesign_Hole.md)
