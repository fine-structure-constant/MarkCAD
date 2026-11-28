# MarkCAD

可追溯的二维工程图到三维 CAD 重建项目。给定一张有尺寸的 DWG，提取可回查的二维标记；用有出处的三维设计标记描述部件；再由确定性后端生成可审阅的原生 CAD 文件、STEP 和机器可查的验证报告。

仓库包含 FH 8277-01 外壳和 FH 7128-06 装饰套的三维设计标记。外壳的案例基线、历史输出和复盘见 [CAD 重建与设计语言](CAD重建与设计语言/README.md)，装饰套的复现步骤和验收结果见 [实测记录](docs/fh-7128-06.md)。

## 当前状态

| 能力 | 状态 | 证据 |
| --- | --- | --- |
| DWG → 原始证据 | 已实现。AutoLISP 把记录写入临时文件，再按图纸代码页（本例 ANSI_936 → gb18030）解码，避免控制台 stdout 把中文替换为 U+FFFD。归档证据本身中文完整。 | `markcad extract`；本机 AutoCAD 2025 实测；归档 754 条记录、49 个尺寸作为回归基线。 |
| 原始证据 → 二维标记 | 支持从 DWG 图元自动分组视图、推断比例、匹配尺寸定义点，也支持人工视图配置。 | `markcad extract --auto-views` 或 `markcad views`。隔圈实测自动识别两个 2:1 视图、7 个尺寸和 7 条轮廓关联。 |
| 三维设计标记 → 校验 | 已实现契约 v2。驱动、参考、派生与假设四类尺寸，数量/螺纹/文字来源，回转、齿形和螺纹刀体特征，参考校核与探针逐项检查。 | `markcad check`；名义与详细两套设计标记、故障注入测试。 |
| 三维设计标记 → CAD | 外壳详细模型含 180 齿、M38×1 与 M4×0.7 两处螺纹、底口倒角。装饰套含阶梯内孔、锥面、倒圆和入口倒角。输出 FCStd、STEP 和独立回读报告。 | `markcad build`。本机 FreeCAD 1.0 实测。 |
| 细节特征迁移 | 已完成。细齿、两处螺纹、倒圆与倒角均由三维标记驱动，不再依赖归档脚本。 | 详细设计标记、后端探针与验证报告。 |
| 全链路盲测 | 未开始。 | 见 [实施计划](CAD重建与设计语言/02_项目计划与复用资料/实施计划.md)。 |

本机已验证环境：Windows 10.0.26300、Python 3.12、AutoCAD 2025、FreeCAD 1.0。其他环境需要按 [配置示例](examples/config.example.json) 提供本机路径。

详细模型实测：齿顶包络 Ø42.700 mm、高 83.000 mm、2×Ø26.50 mm 斜孔成 90.000°，齿根 Ø42.1933 mm，体积 18427.3728 mm³，原生与 STEP 回读均为 1,099 面；STEP 体积差 0.93565 mm³，包络差 3.6×10⁻¹⁵ mm，九项局部探针在两种格式上全部通过。孔径由 26.5 改 26.6 mm、夹角由 90° 改 92° 均能同步重算。

## 快速开始

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest -m "not integration"
```

复制配置并改成自己的安装路径（`config.json` 已被忽略）：

```bash
cp examples/config.example.json config.json
markcad doctor --config config.json
```

从归档证据生成二维标记并校验名义设计：

```bash
markcad markup "CAD重建与设计语言/01_FH8277-01重建案例/输出/FH 8277-01.evidence.json" \
  --views designs/fh-8277-01.views.json \
  --output build/fh-8277-01/fh-8277-01.drawing.json

markcad check designs/fh-8277-01.nominal.json \
  --markup build/fh-8277-01/fh-8277-01.drawing.json \
  --report build/fh-8277-01/check.json

markcad build designs/fh-8277-01.nominal.json \
  --markup build/fh-8277-01/fh-8277-01.drawing.json \
  --config config.json \
  --output build/fh-8277-01/nominal

markcad build designs/fh-8277-01.detailed.json \
  --markup build/fh-8277-01/fh-8277-01.drawing.json \
  --config config.json \
  --output build/fh-8277-01/detailed \
  --timeout 2400
```

详细模型含 180 齿和两处螺旋螺纹，构建与 STEP 回读需要数分钟到十几分钟；默认超时为 1800 秒，慢机器可再调大。

给新 DWG 自动生成二维标记（调用本机 AutoCAD 控制台，需要有效用户配置）：

```bash
markcad extract "part.dwg" --config config.json --auto-views --output-dir build/part
```

输出 `part.evidence.json`、`part.views.json` 和 `part.drawing.json`。已有原始证据时，可以用 `markcad views part.evidence.json --output part.views.json` 单独生成配置，再用 `markcad markup` 重放。优先把 `drawing.json` 交给 AI。比例或关联存在疑问时，检查对应诊断和句柄。缺少比例的视图仍保留图面坐标。

使用人工确认的视图配置时，传入 `--views`：

```bash
markcad extract "CAD重建与设计语言/01_FH8277-01重建案例/输入/FH 8277-01.dwg" \
  --config config.json \
  --views designs/fh-8277-01.views.json \
  --output-dir build/fh-8277-01/extracted
```

`build` 产物包括同名 `.FCStd`、`.step` 和 `.validation.json`。构建默认启动 FreeCAD 图形界面子进程，以便写入 `GuiDocument.xml`，让原生文件从磁盘重开时外壳默认可见；`--headless` 不写界面状态，而且本机无 OpenGL 时改参重算会失败。加 `--screenshot <png>` 可在 GUI 构建后保存视图截图。验证报告中的 `detail` 和 `detail_probes` 记录齿形、螺纹参数与局部采样；回转轮廓、齿形和螺纹是静态特征，改其尺寸需重新编译标记，侧孔直径和夹角可在 FreeCAD 内直接改参重算。

归档完整性用清单单独核对：

```bash
markcad archive-check "CAD重建与设计语言/01_FH8277-01重建案例/档案清单.json"
```

默认输出目录 `build/` 不提交；归档案例中的历史产物保持原样并由 [档案清单](CAD重建与设计语言/01_FH8277-01重建案例/档案清单.json) 保护。

## 目录

| 路径 | 内容 |
| --- | --- |
| [src/markcad](src/markcad) | 提取、标记、校验、编译实现与 CLI。 |
| [src/markcad/schemas](src/markcad/schemas) | 四类 JSON 契约的模式定义。 |
| [designs](designs) | FH 8277-01 和 FH 7128-06 的三维设计标记、视图和轮廓配置。 |
| [examples](examples) | 本机工具路径配置示例。 |
| [tests](tests) | 契约、解析、校验、归档完整性和 FreeCAD 集成测试。 |
| [docs/architecture.md](docs/architecture.md) | 数据流、边界、扩展方式和验收口径。 |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Git 规范、提交前检查和归档维护规则。 |
| [CAD重建与设计语言](CAD重建与设计语言) | 已知案例归档、图纸读取方法、计划与复盘。 |

## Git 规范

- 提交信息使用 [Conventional Commits](https://www.conventionalcommits.org/)：`feat(drawing): ...`、`fix(cli): ...`、`test: ...`、`docs: ...`。
- 每个提交必须通过 `pytest -m "not integration"`；涉及 CAD 的提交另附本机实测命令与产物哈希。
- 归档目录是带 SHA-256 清单的快照，禁止改写；新增输出进入 `build/` 或独立命名目录。
- 主干为 `main`；短期分支命名为 `<type>/<scope>-<summary>`，合并前按 [CONTRIBUTING.md](CONTRIBUTING.md) 的清单自查。
- 二进制 CAD 文件暂以普通 Git 对象保存；当同一大文件需要频繁迭代时，再引入 Git LFS 并单独提交迁移。

## 许可证

项目原创代码和文档采用 [MarkCAD 非商业及署名许可协议 1.0](LICENSE)。允许非商业使用、修改和分发。商业用途须取得权利人事先书面同意。分发或公开引用时须保留署名和来源，公开修改版须注明修改日期和内容。第三方依赖、外部图纸和原始 CAD 文件按各自的权利和许可处理。

## 相关文档

- [首阶段实施计划](CAD重建与设计语言/02_项目计划与复用资料/实施计划.md)
- [两级标记与接口草案](CAD重建与设计语言/02_项目计划与复用资料/标记与接口草案.md)
- [FH 8277-01 重建案例](CAD重建与设计语言/01_FH8277-01重建案例/README.md)
- [历程与复盘](CAD重建与设计语言/01_FH8277-01重建案例/历程与复盘.md)
- [工程文件读取方法](CAD重建与设计语言/01_FH8277-01重建案例/工程文件读取方法.md)
