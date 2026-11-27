# MarkCAD

可追溯的二维工程图到三维 CAD 重建项目。给定一张有尺寸的 DWG，提取可回查的二维标记；用有出处的三维设计标记描述部件；再由确定性后端生成可审阅的原生 CAD 文件、STEP 和机器可查的验证报告。

仓库同时保存 FH 8277-01 外壳的已知案例基线与首阶段实现。领域说明、历史输出和复盘在 [CAD 重建与设计语言](CAD重建与设计语言/README.md)，实现入口以本文件为准。

## 当前状态

| 能力 | 状态 | 证据 |
| --- | --- | --- |
| DWG → 原始证据 | 已实现。AutoLISP 把记录写入临时文件，再按图纸代码页（本例 ANSI_936 → gb18030）解码，避免控制台 stdout 把中文替换为 U+FFFD。归档证据本身中文完整。 | `markcad extract`；本机 AutoCAD 2025 实测；归档 754 条记录、49 个尺寸作为回归基线。 |
| 原始证据 → 二维标记 | 已实现。49 个尺寸、句柄、视图归属、数量/直径/公差/参考尺寸/螺纹归一化。 | `markcad markup`；归档案例与样例测试。 |
| 三维设计标记 → 校验 | 已实现。单位、出处哈希、尺寸绑定、表达式、特征顺序、参考校核和验收项逐项检查。 | `markcad check`；故障注入测试。 |
| 三维设计标记 → CAD | 首阶段名义原型已实现。FreeCAD 原生 FCStd、STEP、改参检查和独立回读报告。 | `markcad build`；本机 FreeCAD 1.0 实测。 |
| 细节特征迁移 | 未完成。细齿、两处实体螺纹、倒圆与倒角仍在归档脚本中，尚未迁入三维标记。 | 见 [实施计划](CAD重建与设计语言/02_项目计划与复用资料/实施计划.md)。 |
| 全链路盲测 | 未开始。 | 同上。 |

本机已验证环境：Windows 10.0.26300、Python 3.12、AutoCAD 2025、FreeCAD 1.0。其他环境需要按 [配置示例](examples/config.example.json) 提供本机路径。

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
```

从原 DWG 重新提取（调用本机 AutoCAD 控制台，需要有效用户配置）：

```bash
markcad extract "CAD重建与设计语言/01_FH8277-01重建案例/输入/FH 8277-01.dwg" \
  --config config.json \
  --views designs/fh-8277-01.views.json \
  --output-dir build/fh-8277-01/extracted
```

`build` 产物包括同名 `.FCStd`、`.step` 和 `.validation.json`。构建默认启动 FreeCAD 图形界面子进程，以便写入 `GuiDocument.xml`，让原生文件从磁盘重开时外壳默认可见；`--headless` 不写界面状态，而且本机无 OpenGL 时改参重算会失败。加 `--screenshot <png>` 可在 GUI 构建后保存视图截图。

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
| [designs](designs) | FH 8277-01 的三维设计标记和视图归属配置。 |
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

## 相关文档

- [首阶段实施计划](CAD重建与设计语言/02_项目计划与复用资料/实施计划.md)
- [两级标记与接口草案](CAD重建与设计语言/02_项目计划与复用资料/标记与接口草案.md)
- [FH 8277-01 重建案例](CAD重建与设计语言/01_FH8277-01重建案例/README.md)
- [历程与复盘](CAD重建与设计语言/01_FH8277-01重建案例/历程与复盘.md)
- [工程文件读取方法](CAD重建与设计语言/01_FH8277-01重建案例/工程文件读取方法.md)