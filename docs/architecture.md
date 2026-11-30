# 架构与数据流

## 目标与边界

一次重建是一条可复验的链路：

```
DWG ──提取──> 原始证据 ──归一化──> 二维标记
                                      │
                                      ├──> 三维设计标记 ──校验──> FreeCAD ──> FCStd / STEP
                                      │                              └──> 验证报告
                                      └──> 视图、句柄、尺寸出处
```

当前案例包括 FH 8277-01 外壳的名义原型和详细设计，以及 FH 7128-06 装饰套。两件样品均使用毫米单位、AutoCAD 2025 提取和 FreeCAD 1.0 后端。三维设计以二维标记为证据，由后端执行声明的参数与特征。

## 角色分离

复杂零件可在二维标记和三维设计之间加入[建模工作单](work-orders.md)。工作单保存结构必做项、依赖、可重用基准和预登记验收。阶段通过后只发布已经验收的片段和基准，后续任务按依赖继续。整件仍由原有三维标记契约构建和复验。

| 层 | 责任 | 不负责 |
| --- | --- | --- |
| 提取器 | 读 DWG，保留句柄、组码、图层、布局、文字与测量值 | 解释设计意图、猜视图归属 |
| 二维标记 | 归一化文字和尺寸，按图元位置推断视图、比例及部分标注关联，保留出处和诊断 | 决定三维参数或特征顺序 |
| 三维设计标记 | 命名参数、基准、特征、参考校核与验收条件，每个驱动尺寸引用二维标记 id | 直接调用 CAD API |
| 校验器 | 检查单位、哈希、尺寸绑定、表达式、DAG、验收项和未知项 | 建几何 |
| 编译器 | 读取已校验标记，生成几何、导出文件并测实际结果 | 修改标记或补全缺失参数 |
| 验证报告 | 记录出处、实测、改参、回读、哈希和工具版本 | 作为设计意图来源 |

## 文件契约

五类 JSON 都有 `format` 与 `version`，模式在 [src/markcad/schemas](../src/markcad/schemas)。

### 原始证据 `cad-drawing-evidence` v1

由 `markcad extract` 生成，包含源文件哈希、DWG 头、控制台读取单位、实体计数、全部实体原始组码和诊断。实体组码保留重复项，因为 MTEXT 文字段会重复出现。归档中的旧证据没有 `format` 字段，读取器按旧格式兼容并给出 `legacy_evidence` 信息级诊断；归档文本中文完整，只有实际出现 U+FFFD 时才升级为 `encoding_loss` 警告。

### 二维标记 `cad-drawing-markup` v1

每个尺寸以 `dwg:<layout>:<handle>` 标识；`measured_value` 是 CAD 读出值，`drawing_callout` 是可读图面值，`normalized` 是解释结果：

- `quantity`：`2×Ø26.5` 中的 2。
- `kind`：`linear`、`diameter`、`radius`、`angle`、`thread`、`across_flats`。毫米制尺寸中的独立 `S7` 或 `S<>` 归入 `across_flats`，孔或外六角的归属由视图证据判定。
- `reference`：括号参考尺寸。
- `tolerance`：对称、单向和角度公差的上/下偏差。
- `thread`：螺纹代号与螺距。
- `depth_mm`：在 `3×Ø12深5` 这类毫米制直径尺寸中单列显式深度。加工起点、方向和连通关系由读图和阶段验收确定。

尺寸级 `residue` 保存未归一化的内容，如管螺纹代号（`G1/2`）、复杂深度（`Ø12深5或贯通`）、非整数倍率（`1.5×Ø14.8`）和破折号数量（`4-Ø6.6`）。出现剩余片段时生成带句柄的 `callout_residue`，并把尺寸状态置为 `needs_review`。自由文字只在整体像标注且不含标题或说明文字时扫描。

视图配置可用 `markcad views` 从原始证据生成，并由 `markcad markup --views` 消费。`markcad extract --auto-views` 一次写出三层文件。自动配置的 `drawing_sha256` 绑定原图版本，人工配置也可以指定此字段。尺寸的 `raw_entity.definition_points` 按组码保留 10 至 16 的原始三维坐标。组码含义和坐标系由尺寸子类型决定，这些点保留 AutoCAD 读出值。

视图配置可包含 `geometry`，提供 `origin`、`entity_handles` 和可选的 `layout`（默认 `Model`）。目前支持位于 XY 平面、法向为 +Z 的直线、圆弧和圆。输出用 `dwg:<layout>:<handle>` 标识图元，`drawing` 保留图面坐标，`actual` 为按 `(图面点 − origin) × 实物比例 / 图面比例` 换算的视图局部坐标。自动视图取包围框左下角为局部原点，三维设计另声明零件基准。半径同样换算，圆弧角度沿用原始起止弧度，可跨 0 弧度。实物坐标保留图面几何精度，名义尺寸仍从尺寸标注取值。

配置的 `links` 由 `annotation_handle`、`target_handles` 和 `basis` 组成。标注可以是已归入本视图的尺寸或同布局文字。输出把标注 ID 连到一个或多个图元 ID。中心线、细线和图层“双”上的线进入 `geometry.auxiliary`，可被尺寸和 `MULTILEADER` 链接，由读图者核实其用途。

自动分组按布局聚合相交或邻近的图元范围，用剖面填充辅助识别剖视。视图名和比例来自近邻文字、标题栏比例属性和尺寸定义点的距离比。只有唯一近邻存在尺寸共识时，才可把与最近视图矛盾的轮廓外比例文字归给该近邻。角度、半径及线性尺寸分别匹配各自的定义点。线性尺寸的两个定义点若都落在一条直轮廓上，程序进一步检查是否各有垂直于测量方向的边可解释该标注。局部引线支持可判断箭头位置的 `MULTILEADER`。

自动配置的 `diagnostics` 随二维标记输出。`needs_review` 表示存在比例冲突、不支持的轮廓或无法可靠匹配的尺寸。`confirmed` 表示当前规则下引用可解析。比例无法确定时 `scale` 和几何的 `actual` 为 `null`，`drawing` 仍可供读图。闭合且无弧段、线宽和高程的 `LWPOLYLINE` 在 `drawing` 和 `actual` 中按图元顺序提供 `vertices` 与 `closed: true`，参与尺寸定义点匹配。其他多段线、样条和椭圆可辅助分组，曲线本身仍需查阅原始证据。图块内部几何、普通引线的独立标注文字和跨视图关系仍可能需要人工确认。

### 三维设计标记 `cad-part-design` v2

- `dimensions`：命名参数，单位为 `mm`、`deg` 或 `count`。`role` 区分四类来源：
  - `driving`：引用一个二维尺寸或文字，nominal 必须与图面值一致；
  - `reference`：有出处但不驱动机床参数，可参与校核；
  - `assumption`：图上未直接给出，必须在 `note` 说明依据，可附参考出处；
  - `derived`：由其他尺寸按表达式求出，不接受图面来源。
- `source_dimension` 配合 `source_field` 选择二维来源：`value`、`quantity`、`depth`、`thread_pitch`、`tolerance_upper`、`tolerance_lower`。`value` 读内部尺寸值，`depth` 读图注中解析出的 `normalized.depth_mm`。倒角之类的裸数字通过 `source_text` 取文字值。
- `reference_checks`：不驱动几何但有出处的校核，例如 28.5 mm 和齿根参考直径；`relation` 表达式必须与图面 nominal 一致。
- `features`：按顺序执行的 `cylinder`、`fuse`、`cut`、`common`、`extrude`、`revolve`、`serrate`、`thread_cut`、`hex_socket`。表达式只能引用 `dimensions` 中的参数。
  - `cylinder`：`z` 和 `rotation_y` 是旧的轴向放置快捷字段；也可改用统一的 `origin` 与 `rotation`。两类写法不能混用，同时出现报 `conflicting_placement`。`origin` 是底面圆心，`rotation` 是绕该点的空间旋转；基准点与角度可引用表达式，并在原生文件中保留参数化。
  - `revolve`：Z 轴回转的封闭径向轮廓，每项为 `[半径, 高度]` 或 `[圆心半径, 圆心高度, 圆角半径, 起始角, 终止角]`。可选 `start_angle_deg` 从 +X 量起，默认 0°。`sweep_angle_deg` 沿 +Z 右手规则方向，范围 `(0, 360]`，默认 360°。两字段均可引用尺寸表达式。可选的 `origin` 与 `rotation` 在回转完成后再放置整个形状，默认单位变换。现有 `body_diameter_mm` 测的是 X 向包络宽度，部分扇形或旋转后的圆柱直径可另以圆柱面或局部探针验收。
  - `extrude`：局部 XY 平面上的封闭轮廓沿局部 +Z 拉伸。轮廓项与回转相同，两字段为 `[x, y]`，五字段为 `[圆心x, 圆心y, 半径, 起始角, 终止角]`；第一项必须两字段。`length` 为正的拉伸长度，`start` 为局部 Z 起点偏移（默认 0），`origin` 必填，`rotation` 可选。轮廓、长度与放置都会在校验和编译阶段检查，闭合轮廓无法成面时报编译错误。
  - `common`：`base` 与 `tool` 求交，与 `fuse`、`cut` 使用相同的先后引用规则。求交结果为空或不是单一有效实体时构建失败。
  - `serrate`：以基体与齿形包络求交，参数为整数齿数、齿距、齿顶直径、齿根圆角、齿侧半角和包络高度；齿距必须闭合一周。
  - `thread_cut`：右旋 60° 名义牙型的螺旋刀体，可选导向孔和入口倒角，可平移与绕轴旋转。
  - `hex_socket`：在 `base` 上切出正六边形孔。`across_flats` 与 `depth` 均为正长度；`origin` 是孔口平面中心，深度沿局部 +Z。有一对平面的法向沿局部 ±X，可用 `rotation` 指定轴向和六角相位。入口倒角通过单独的几何表达。实例和读图依据见 [建模宏](modeling-macros.md)。
- `checks`：验收测量、公差覆盖、改参断言、STEP 体积容差，以及可执行探针：
  - `side_hole_diameter` 与 `side_hole_tools` 配对声明时，才执行双斜孔的壁面、孔径和轴线检查。无此特征的零件可直接用包络、体积和探针验收。没有原生可改参特征的设计可将 `recompute` 声明为空数组。
  - `probes`：点位置的材料/空腔期望，用于齿顶倒角、入口倒角等局部形状；
  - `tooth_probe`：在指定半径与高度上逐角度验证“齿-谷”交替；
  - `helix_probes`：沿螺纹轴向采样，要求非全实、非全空且前后半程一致。
- `omissions`：明确未建特征，防止把简化模型误当完整交付。
- `waivers`：显式声明不进入设计的二维来源，每项包含 `source`（`dwg:<layout>:<handle>`）和 `reason`。来源缺失或理由为空是错误；已使用且没有 `residue` 的来源再写豁免会得到 `waiver_not_needed` 警告。带 `residue` 的来源即使被尺寸引用，仍可用豁免逐条写明未进入设计的片段。
- 后端能力清单在 `check` 报告和 `src/markcad/capabilities.py` 中按操作声明。`revolve.angle` 和 `revolve.angle_deg` 会在启动 FreeCAD 前报 `unsupported_feature_field`，并提示使用 `sweep_angle_deg`。已知但未使用的字段产生 `unused_feature_field` 警告。`origin` 与 `rotation` 已列入圆柱和回转的可执行字段；`extrude` 只执行 `profile`、`length`、`start`、`origin` 和 `rotation`，其他几何字段同样会被拒绝。

### 覆盖账本

`markcad check` 报告的 `coverage` 以 `dwg:<layout>:<handle>` 为键，逐条记录二维尺寸和带标注文字的状态：

- `used`：被三维尺寸、参考校核或特征证据引用；
- `redundant`：未被引用且没有未解释片段，可作为人工校核；
- `waived`：设计用 `waivers` 明确排除，`used_by` 仍保留部分引用；
- `unresolved`：仍有 `residue` 且没有豁免；即使该尺寸已被部分引用，也算没有完全覆盖。

`coverage.summary` 给出四类计数。已解析的深度若未被单独绑定，账本生成 `unbound_depth` 残项，已有的直径绑定仍保留在 `used_by`。工作单的 `finish` 遇到未处理的 `unresolved` 拒绝交付。覆盖账本检查出处，几何检查由对应的尺寸、剖视和探针承担。

### Trial 清单 `markcad-trial` v1

清单绑定样本与设计，提供原始证据或 DWG，并预登记验收项。`agent` 可记录执行身份。每项声明 `stage`、`kind` 和 `expect`。

- `evidence`：按点分路径读取原始证据字段；
- `markup` 可按二维尺寸 id 读 `value`、`quantity`、`depth`、`thread_pitch`、`residue_count`，也可省略 `source` 并按点分路径读取二维标记，如 `views.0.scale.0`。
- `coverage`：断言某句柄的覆盖状态；
- `design` / `feature`：断言三维参数值或特征存在/不存在；
- `measurement`、`probe`、`native` 和 `step` 在 `--build` 时读取实测、局部探针、原生重开或 STEP 回读值。

离线模式读取清单中的 `evidence`。`--extract` 以 `drawing` 调用 AutoCAD 并保存提取结果。省略 `views` 时自动推断。读取阶段保存 `views.json`、`markup.json`，把未处理的 `unresolved` 判为失败。`check.json` 记录设计校验，`--build --gui` 可验收原生重开可见性。`trial.json` 记录 MarkCAD 版本、提取模式、各阶段状态和 `first_failure_stage`。

### 验证报告 `markcad-validation` v1

记录输入哈希、FreeCAD 版本、尺寸来源与绑定、实测、改参前后值、原生文件重开、STEP 独立回读和输出文件哈希。详细模型另记录齿形、螺纹参数和逐项探针结果。错误在编译阶段抛出，不生成绿色报告。

## 提取编码

`accoreconsole` 的 stdout 会把非 ANSI 字符替换成 U+FFFD，因此不能从 stdout 取文字。当前提取器让 AutoLISP 将记录 `write-line` 到临时文件；文件按图纸 `DWGCODEPAGE`（本案例 ANSI_936）编码。读取端先解析纯 ASCII 的设置行，选择 `gb18030` 等代码页，再解码全文。控制台 stdout 只用于判断进程是否完成。归档证据是此前用同样的文件方式取得的，中文完整，不含 U+FFFD。

## 编译与验证

- `markcad build` 在普通 Python 进程中完成标记与报告模式校验，再以 FreeCAD 自带解释器运行 `python -m markcad.backends.freecad` 子进程；两者只通过输入文件、输出文件和退出码交互。
- 尺寸参数是 `App::FeaturePython` 上按名字创建的属性：毫米用 `App::PropertyLength`，角度用 `App::PropertyAngle`，数量用 `App::PropertyInteger`；特征表达式通过 `Parameters.<Name>` 引用，改参后由 FreeCAD 重算。非驱动尺寸设为只读。
- 标记里的表达式按 Python 算术书写，绑定到 FreeCAD 时按目标属性单位补齐字面量：加减链中的纯数字变成 `0.5 mm` 或 `30 deg`，乘除因子和除数保持无量纲。FreeCAD 不接受“长度量 − 纯数字”，这一步转换让 `PadTopZ - 0.5` 这类自然写法可用，同时避免把 `AxesAngle / 2` 的 2 误标成角度。
- 原生参数化只用于圆柱、布尔和侧孔刀体；圆柱的 `origin`/`rotation` 以 `Placement.Base.x/y/z` 和 `Placement.Rotation.Angle` 表达式保存，`z`/`rotation_y` 的旧写法仍然成立。回转、拉伸轮廓、齿形包络和螺纹刀体按已校验标记生成静态 `Part::Feature`，并在节点上保存只读的拉伸长度、起点、齿数、齿距、齿根直径、螺纹直径等复查属性。静态特征在标记重编译后更新，不能像圆柱参数那样在 FreeCAD 中直接改参重建；改参证明因此选在侧孔刀体上进行。
- 原生 FCStd 必须含 `GuiDocument.xml` 才能从磁盘重开时默认可见，因此构建默认使用 GUI 模式；`--headless` 不写界面状态，而且本机无 OpenGL 时重算会以 `device or resource busy` 失败，只用于无图形依赖的排查。
- 验证报告记录单实体、壁数、最优包围盒、孔径/夹角/轴线交点、齿根直径、体积、改参前后值、原生重开、STEP 独立回读和文件哈希。构建时逐特征检查单一有效实体：`cut` 必须实际减小基体体积，`common` 必须非空，闭合轮廓必须能成面。STEP 回读以体积差（默认或设计指定容差）、包络最大偏差（≤0.001 mm）和同一组局部探针验收；不对此类多面实体做布尔对称差，避免把分钟级布尔运算当作几何正确性的前提。
- 探针在原生几何和 STEP 回读几何上各跑一遍；报告逐项记录通过状态，任一失败即中止构建。
- `archive-check` 按路径、文件名和 SHA-256 匹配清单条目；归档目录只增不改，默认清单是 `archive/fh8277-01/档案清单.json`。
- 测试分两层：`pytest -m "not integration"` 覆盖契约、解析、校验、覆盖、trial、CLI 与归档完整性；`pytest -m integration` 额外调用本机 AutoCAD 和 FreeCAD。合成回归件同时覆盖任意方向圆柱、闭合轮廓拉伸、求交裁剪、切除、探针、原生重开和 STEP 回读。

## 扩展点

- 新后端：在 `src/markcad/backends/` 增加编译模块，复用 `design` 校验报告；同时提供该后端的能力清单，并在验证报告中记录后端版本和实际保留的语义。
- 新特征：先在 `part-design` 模式中定义操作及参数，再在 FreeCAD 后端注册编译函数和测量函数，并在 `capabilities.py` 中声明实际执行的字段；一次迁移一个特征并补测试。
- 新视图：增强自动分组与比例、尺寸匹配规则，或通过 views 配置补充有出处的关联。标签句柄缺失时视图状态降级为 `needs_review`。
- MCP/服务化：CLI 函数已是薄封装；后续包装时保持校验与编译分离，避免服务端绕过来源检查。

## 验收口径

- 形状有效不等于交付合格：分别测实体有效性、实际尺寸、改参可编辑、原生 GUI 可见、STEP 可回读和局部特征。
- 公差是制造要求，回读阈值是数值误差，两者在配置和报告中分开记录。
- 任何缺失或冲突必须落到具体特征或尺寸的诊断上；不能以空值静默通过。
