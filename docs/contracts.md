# 二维和三维标记与接口草案

> 状态：本文保留首阶段的字段选择和理由，不是当前字段的权威定义。当前契约以 `src/markcad/schemas/` 中的模式和 [架构与数据流](architecture.md) 为准；文中的 v1 示例（例如字符串形式的 `source_provenance`、`kind` 式特征）已被 `cad-part-design` v2 取代。新字段先改 schema 和校验器，再更新本文。

首阶段建议先用有版本的 JSON 表达两种标记。这样可以做模式校验、结构化差异比较以及字段级诊断。等编辑需求稳定，再用 JSON 或短文本生成便于人审阅的视图。下面是以真实图元说明职责的片段，正式字段和模式随第一阶段实现确定。

## 二维标记承载可核对的读图证据

二维提取器输出文件身份、图层和布局、单位、实体、标注、视图记录和文字。最好同时提供轻量标注摘要和可回查的原始实体。图面坐标、缩放比例和实物名义尺寸分别保存。

```json
{
  "format": "cad-drawing-evidence",
  "version": 1,
  "source": {
    "file": "FH 8277-01.dwg",
    "sha256": "0dbd215515b1a608a9a8938ad040cec7ef7900035b44018f3c9dd455c4c7796e"
  },
  "length_unit": "mm",
  "dimensions": [
    {
      "id": "dwg:Model:24FB2",
      "raw_entity": {"layout": "Model", "handle": "24FB2"},
      "measured_value": {"value": 26.5, "unit": "mm"},
      "drawing_callout": "2×Ø26.5 +0.10/0 mm",
      "normalized": {"quantity": 2, "kind": "diameter", "lower_mm": 0, "upper_mm": 0.10}
    },
    {
      "id": "dwg:Model:21C3B",
      "raw_entity": {"layout": "Model", "handle": "21C3B"},
      "measured_value": {"value": 28.5, "unit": "mm"},
      "drawing_callout": "(28.5)",
      "role_hint": "reference"
    }
  ],
  "views": [
    {"id": "detail-A", "label_handles": ["27229", "237D8"], "drawn_to_part_scale": [5, 1]},
    {"id": "detail-I", "label_handles": ["260D4", "260D5"], "drawn_to_part_scale": [5, 1]}
  ]
}
```

图元编号对同一源文件有意义。实际归档时，保留文件哈希、布局、必要的块路径或定义路径。视图记录要说明定位依据和可信状态。由提取器读出的数值、由显示文字归一的语义和需要跨视图解释的关系分别记录。若自动识别不了详图边界或尺寸关联，保留原始对象及候选范围。

## 三维标记承载可编译的设计意图

三维标记描述部件、坐标约定、命名基准、参数、具备依赖顺序的特征及验收条件。引用读图证据并写明每项设计判断。相同参数供多处特征使用时，用一个明确的参数标识。

```json
{
  "format": "cad-part-design",
  "version": 1,
  "part": "FH 8277-01",
  "source_provenance": "FH 8277-01.dwg",
  "coordinates": {"origin": "main_axis_at_bottom", "axial_direction": "+Z"},
  "features": [
    {
      "id": "side_holes",
      "kind": "paired_oblique_holes",
      "quantity": 2,
      "diameter": {"value_mm": 26.5, "source": "dwg:Model:24FB2"},
      "included_angle": {"value_deg": 90, "source": "dwg:Model:21CF4"},
      "axis_intersection": {
        "datum": "B",
        "offset_toward_bottom_mm": 36,
        "source": "dwg:Model:21BAD"
      },
      "axis_relation": "coplanar_symmetric_about_main_axis",
      "reference_checks": [
        {"from": "bottom", "distance_mm": 28.5, "source": "dwg:Model:21C3B"}
      ]
    },
    {
      "id": "lower_thread",
      "kind": "internal_thread",
      "on": "lower_axial_bore",
      "callout": "M38×1",
      "pitch_mm": 1,
      "hand": {"value": "right", "status": "assumed"},
      "axial_span": {
        "from_bottom_mm": [16, 21],
        "status": "inferred",
        "source": ["dwg:Model:26415", "dwg:Model:27F2D", "dwg:Model:2148F"]
      },
      "fit_class": {"status": "unresolved"}
    }
  ]
}
```

完整首阶段至少要能表示回转截面、圆角与倒角、斜孔组、轴向细齿、轴向螺纹及径向螺纹孔。高层特征可由后端展开为基准定位、扫掠、相交或布尔切除。用基准和特征名标识选择对象。拓扑查询应核对命中数，出现多义对象时给出诊断。

螺纹特征的尺寸、出处、制造要求和几何表达方式可以独立记录。对本案例的实体牙形目标，输出报告要明确槽实际已生成。典型可表达状态包括 `native_feature`、`compiled_geometry`、`annotation_only` 和 `unresolved`，让人能看到各软件保留了哪部分。需要未知条件才能生成的几何应指出缺项和受影响的特征。

## 可执行接口

| 操作 | 输入 | 输出 |
| --- | --- | --- |
| 提取二维 | DWG、工具配置及目标路径 | 原始图元、二维标记、警告和源哈希。 |
| 检查三维标记 | 三维标记与二维标记 | 结构、单位、引用、参数、特征顺序和待确认项报告。 |
| 编译 | 已检查的三维标记、目标 CAD 和输出配置 | 原生模型或 STEP，各特征实现状态和文件哈希。 |
| 独立检验 | 产物与有来源的验收要求 | 几何测量、局部采样、参数变更结果及 GUI 重开记录。 |

复用现有本机工具脚本作为适配器起点。领域规程负责如何解释剖视、基准和允差。CLI 或 MCP 负责执行有结构的操作。验收报告中的实际值由 CAD 文件回读后测得，预期值可追溯到二维证据及其解释。
