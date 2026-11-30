# 贡献与维护规范

## 开工顺序

1. 读 [AGENTS.md](AGENTS.md)、[README.md](README.md) 和 [项目架构](docs/architecture.md)。
2. 涉及图纸证据、视图或验收时，读 [读图规程](docs/reading-rules.md)、[标记与接口草案](docs/contracts.md) 和案例的 [历程与复盘](docs/lessons-fh8277-01.md)。
3. 代码改动先用 `pytest -m "not integration"` 验证；涉及 FreeCAD 的改动按下方验收表在本机实际跑一遍。

## Git 工作流

- 主干 `main` 保持可测试。短期改动用 `<type>/<scope>-<summary>` 分支，例如 `feat/drawing-views`。
- 提交信息使用 Conventional Commits；常用 scope：`repo`、`drawing`、`design`、`freecad`、`cli`、`tests`、`docs`、`archive`。
- 一个提交只表达一个可验证变化。功能、测试和必要文档应在同一提交内；无关重构另开提交。
- 提交前：
  ```bash
  pytest -m "not integration"
  markcad archive-check
  markcad trial trials/fh-8277-01.trial.json --output-dir build/trial
  ```
- 发布使用 annotated tag：`git tag -a v0.1.0 -m "..."`，并更新 [CHANGELOG.md](CHANGELOG.md)。
- 不对归档目录做批量格式化、重命名或换行转换；`.gitattributes` 已将其标记为 `-text`，应保持字节一致。

## 文档布局

- 根目录 [AGENTS.md](AGENTS.md) 是唯一总入口；经验、规程、计划、复盘和实测记录放在 `docs/`；`archive/` 只放字节证据，不放工作文档。
- 不要再创建 `CAD重建与设计语言/` 或其他并行的说明目录；新增经验先写入 `docs/field-tests.md` 或 `docs/lessons-*.md`，再决定是否改契约或规程。
- README、CONTRIBUTING、docs 和 CLI 帮助中的路径必须指向当前布局；移动归档或文档时同步更新 CI 和测试中的路径。

## 文件与二进制

- 源码和文档统一 UTF-8、LF；`main` 上的 `.gitattributes` 负责仓库内规范化。
- 归档中的 DWG、SLDPRT、FCStd、STEP、PDF、PNG 是带哈希的证据快照，保持原样。
- 新生成物写入 `build/`、`replay-*` 或带版本/变更后缀的独立目录，不提交。
- 本地 `config.json` 含机器路径，不提交；只提交 `examples/config.example.json`。
- 目前不启用 Git LFS。若单个二进制需要频繁更新或仓库超过约 100 MB，提交一次显式迁移并记录在 CHANGELOG。

## 新增图纸或零件

1. 把输入证据放到新案例目录，保留源哈希、原始图元和打印/截图依据；工作文档放 `docs/`，字节证据放 `archive/<case>/`。
2. 在 `designs/` 增加视图归属配置和三维设计标记；每个驱动尺寸必须有 `source_dimension`。无法解释的标注写入 `waivers` 并说明理由。
3. 在 `trials/` 增加单样本清单，预登记提取、读图、设计和编译阶段的验收值，至少包含一条负向特征或空腔断言。
4. 在 `tests/` 增加该案例的最小样例，至少覆盖一条驱动尺寸、一条参考校核和一处局部特征。
5. 运行 `markcad check`，确认错误为空且 `coverage` 中没有未处理的 `unresolved`；运行 `markcad trial`，再运行 `markcad build` 并归档验证报告。
6. 若是范围扩展（新格式、新后端、装配件），先在 [实施计划](docs/plan.md) 记录依据、边界和验收用例。

## 修改后的验收

| 修改位置 | 必须复核 |
| --- | --- |
| DWG 提取或二维标记 | 用 FH 8277-01 重跑，核对源哈希、754 条记录、49 个尺寸、关键句柄、视图比例和中文文字。 |
| 标注解析 | 覆盖数量、直径、参考尺寸、单向/对称/角度公差、螺纹、管螺纹、深度和复合标注剩余片段。 |
| 覆盖账本或 `waivers` | `coverage` 的 `used`/`redundant`/`waived`/`unresolved` 计数正确；未知或空理由的 `waivers` 报错；`unresolved` 不被静默忽略。 |
| 后端能力清单 | 让 `revolve` 执行合法的 `start_angle_deg` 和 `sweep_angle_deg`，用实体探针核对开口方向。注入未实现的 `angle_deg` 别名和越界扫掠角，检查能力与范围错误。 |
| 三维校验 | 故障注入：改 nominal、删出处、未知参数、特征环、哈希不符，均应报出可读错误。 |
| trial runner | 修改预登记值应让对应阶段失败；负向特征和非法设计应给出具体错误；用注入的 CAD 运行器测试 `--extract` 和 `--build` 的阶段归因。 |
| FreeCAD 编译 | 重建名义原型，实测 83 mm、Ø42 mm 包络、两处 Ø26.5 mm 斜孔和 90° 夹角；改孔径和夹角后同步重算。 |
| STEP 或新后端 | 独立回读，检查有效实体数、关键尺寸和局部样点；记录实际保留的语义。 |
| 归档更新 | 仅新增版本化目录；如替换基准，记录原因、替换对象、新哈希和实测结果。 |

## 代码风格

- Python 3.10+，标准库优先；第三方依赖保持最小，当前运行时只依赖 `jsonschema`。
- 领域逻辑写成可测试的纯函数；调用 AutoCAD/FreeCAD 的代码隔离在适配器中。
- 错误信息要指出对象、句柄或参数名；不要用静默回退掩盖缺失证据。
- 默认不写注释；仅在非显然的约束、来源或工作区行为处写一行说明。
