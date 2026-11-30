# MarkCAD 后续工作入口

本文件是后续 AI 和开发者的唯一总入口。项目把二维工程图转换为可追溯的三维 CAD 重建：

```
DWG → 原始证据 → 二维标记 → 三维设计标记 → FreeCAD → FCStd / STEP / 验证报告
```

- 代码和当前实现：`src/markcad/`、`designs/`、`tests/`。
- 经验、规程、计划和历史：`docs/`。
- 已知案例的字节级快照：`archive/`，只作为证据，不作为工作目录。

## 开工顺序

1. 读 [README.md](README.md) 了解能力和快速命令，读 [架构与数据流](docs/architecture.md) 了解契约边界。
2. 读 [实施计划](docs/plan.md) 确认当前阶段、已完成基线和下一步。
3. 涉及读图、标注解释或验收时，先读 [读图规程](docs/reading-rules.md)；遇到相似失败查 [FH 8277-01 复盘](docs/lessons-fh8277-01.md) 和 [实测记录](docs/field-tests.md)。
4. 改动代码、提交或归档前，读 [CONTRIBUTING.md](CONTRIBUTING.md)。
5. 多视图、多孔系零件可以用[阶段建模工作单](docs/work-orders.md)。用 `work next` 取得当前任务、必要图纸证据和已发布的基准。通过验收后再继续依赖它的阶段。

## 证据的权威顺序

同一标注可能同时存在三种值，不能混用：

1. **图面文字**说明设计意图和制造要求，例如 `(28.5)`、`M38×1`、`2×Ø26.5 +0.10/0`。
2. **DWG 内部测量值**（尺寸组码 42）用于计算和互证。FH 7128-05 显示 `(48°)`，组码 42 换算为约 `47.882198°`，按 14 mm 弦长和 Ø34.5 得到建模值 `47.882175°`。
3. **标准或工具默认值**只能作为假设，必须写进 `assumption` 的 `note`，并说明依据。

缺失或冲突必须落到具体句柄、尺寸或特征上。不要为了解释轮廓缺口而发明特征；缺口可能只是引线断开或中心线截断。没有句柄的对象不能被静默当作已覆盖。

## 目录分工

| 路径 | 角色 |
| --- | --- |
| `src/markcad/` | 提取、二维标记、三维校验、FreeCAD 后端、trial runner 和 CLI。 |
| `src/markcad/schemas/` | 四类 JSON 契约与 trial 清单的权威模式。 |
| `designs/` | 已校验的视图配置和三维设计标记。 |
| `tests/` | 契约、解析、校验、runner、归档和本机 CAD 集成测试。 |
| `docs/` | 架构、计划、契约草案、读图规程、案例复盘和实测记录。 |
| `archive/fh8277-01/` | FH 8277-01 的输入、历史输出、复现脚本和 SHA-256 清单。 |
| `build/` | 本机生成物，不提交。 |

## 不变量

- **归档只读。** `archive/**` 在 `.gitattributes` 中标记为 `-text`，文件由 `档案清单.json` 的字节数和 SHA-256 保护。不要改写、格式化或替换归档内文件；新结果写到 `build/` 或其他独立目录。清单路径相对于归档根，移动整个归档目录后仍应能通过 `markcad archive-check`。
- **来源可查。** 每个 `driving` 尺寸必须引用 `dwg:<layout>:<handle>`；`reference` 用于校核，`derived` 由表达式求出，`assumption` 必须写明依据。二维标记按句柄报告覆盖状态：used、redundant、waived、unresolved。
- **先校验，后建模。** `markcad check` 必须在启动 FreeCAD 前拒绝后端不会执行的几何字段，并指出特征名、字段和后端能力。后端能力清单是判断依据，不能靠“构建成功”推断语义被执行。
- **不静默回退。** 缺失单位、比例、句柄或后端支持时给出具体诊断；不要猜测补全。
- **交付按实际入口验收。** 形状有效不等于交付合格：分别检查尺寸、局部特征、原生重开可见、改参行为和 STEP 独立回读。

## 常用命令

```bash
pytest -m "not integration"          # 离线契约、解析、校验、runner 与归档
pytest -m integration                # 需要本机 AutoCAD 和 FreeCAD
markcad archive-check                # 默认校验 archive/fh8277-01/档案清单.json
markcad extract "part.dwg" --config config.json --auto-views --output-dir build/part
markcad markup <evidence> --views <views> --output <drawing>
markcad check <design> --markup <drawing> --report build/check.json
markcad build <design> --markup <drawing> --config config.json --output build/part
markcad trial <manifest> --output-dir build/trial [--config config.json] [--extract] [--build] [--gui]
markcad work next <plan> --markup <drawing> --state-dir build/work
```

`config.json` 只保存本机路径，不提交。`build/`、`replay-*` 和 `复验输出-*` 不提交。

## 当前限制（2026-11-28）

- `revolve` 支持绕 +Z 轴整周和部分回转，起始角从 +X 量起。`sweep_angle_deg` 必须大于 0 且不超过 360。圆柱与回转都可用 `origin`/`rotation` 指定空间位置和方向，`cylinder` 不能把 `origin` 与 `z`、`rotation` 与 `rotation_y` 混用。以开口和台阶的局部探针检验新设计。
- `extrude` 拉伸局部 XY 上的封闭折线或圆弧轮廓，支持 `start`、`length`、`origin` 和 `rotation`；`common` 对两个已有特征求交。求交为空、切除不减料或轮廓无法成面时构建失败。
- 自动视图的轮廓覆盖 XY 平面上的 LINE、ARC、CIRCLE 和无弧段及线宽的闭合 LWPOLYLINE。其他多段线、样条、椭圆和块内几何仍需查看原始证据。
- 回转轮廓、拉伸轮廓、齿形、螺纹刀体和内六角宏在编译时生成，改参需重新编译标记。圆柱、布尔和侧孔刀体是原生可改参特征。建模宏的调用证据见 [建模宏](docs/modeling-macros.md)。
- STEP 保留几何，不保留原生特征和表达式；必须回读验证。
- 单样本 trial 清单已支持预登记验收和阶段归因；完整盲测仍需要独立会话只凭 DWG 和二维标记生成三维标记。

## 维护规则

- 一次提交只表达一个可验证变化，使用 Conventional Commits；功能、测试和必要文档在同一提交。
- 契约字段或语义变更必须同步更新 schema、校验器、`docs/architecture.md` 或 `docs/contracts.md`、样例和 CHANGELOG。
- 新案例的发现先写入 `docs/field-tests.md`，再决定改契约、改规程还是只记录边界；不要只留在对话里。
- 实测记录填写执行 Agent、MarkCAD 版本、Git 基线与本地修改状态。感想记录实际卡点、检验依据和可复用改进。身份或基线缺少出处时写明核实状态。
- 阶段状态更新在 `docs/plan.md`，发布记录更新在 `CHANGELOG.md`。
