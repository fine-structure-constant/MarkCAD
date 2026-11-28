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
- `kind`：`linear`、`diameter`、`radius`、`angle`、`thread`。
- `reference`：括号参考尺寸。
- `tolerance`：对称、单向和角度公差的上/下偏差。
- `thread`：螺纹代号与螺距。
- `residue`：归一化字段没有表示的剩余片段。管螺纹代号（`G1/2`）、深度文字（`深10`）、非整数倍率（`1.5×Ø14.8`）、破折号数量（`4-Ø6.6`）和未解析内容会生成带句柄的 `callout_residue` 诊断，并把尺寸状态置为 `needs_review`。自由文字只在整体像标注且不含标题或说明文字时才扫描。

视图配置可用 `markcad views` 从原始证据生成，并由 `markcad markup --views` 消费。`markcad extract --auto-views` 一次写出三层文件。自动配置的 `drawing_sha256` 绑定原图版本，人工配置也可以指定此字段。尺寸的 `raw_entity.definition_points` 按组码保留 10 至 16 的原始三维坐标。组码含义和坐标系由尺寸子类型决定，这些点保留 AutoCAD 读出值。

视图配置可包含 `geometry`，提供 `origin`、`entity_handles` 和可选的 `layout`（默认 `Model`）。目前支持位于 XY 平面、法向为 +Z 的直线、圆弧和圆。输出用 `dwg:<layout>:<handle>` 标识图元，`drawing` 保留图面坐标，`actual` 为按 `(图面点 − origin) × 实物比例 / 图面比例` 换算的视图局部坐标。自动视图取包围框左下角为局部原点，三维设计另声明零件基准。半径同样换算，圆弧角度沿用原始起止弧度，可跨 0 弧度。实物坐标保留图面几何精度，名义尺寸仍从尺寸标注取值。

配置的 `links` 由 `annotation_handle`、`target_handles` 和 `basis` 组成。标注可以是已归入本视图的尺寸或同布局文字。输出把标注 ID 连到一个或多个轮廓 ID。自动配置还可保存单独的 `auxiliary_handles`，例如中心线和细线，归一化到 `geometry.auxiliary`。图元保留原始画法，由读图者判断哪些线段需要截取来组成轮廓。

自动分组按布局聚合相交或邻近的图元范围，用剖面填充辅助识别剖视。视图名和比例来自近邻文字、标题栏比例属性和尺寸定义点的距离比。角度、半径及线性尺寸分别匹配各自的定义点。绑定允许一个定义点命中重合的边。局部引线支持可判断箭头位置的 `MULTILEADER`。

自动配置的 `diagnostics` 随二维标记输出。`needs_review` 表示存在比例冲突、不支持的轮廓或无法可靠匹配的尺寸。`confirmed` 表示当前规则下引用可解析。比例无法确定时 `scale` 和几何的 `actual` 为 `null`，`drawing` 仍可供读图。样条、椭圆和多段线可以辅助分组，曲线本身仍需通过原始证据查看。图块内部几何、普通引线的独立标注文字和跨视图关系仍可能需要人工确认。

### 三维设计标记 `cad-part-design` v2

- `dimensions`：命名参数，单位为 `mm`、`deg` 或 `count`。`role` 区分四类来源：
  - `driving`：引用一个二维尺寸或文字，nominal 必须与图面值一致；
  - `reference`：有出处但不驱动机床参数，可参与校核；
  - `assumption`：图上未直接给出，必须在 `note` 说明依据，可附参考出处；
  - `derived`：由其他尺寸按表达式求出，不接受图面来源。
- `source_dimension` 配合 `source_field` 选择二维归一化字段：`value`、`quantity`、`thread_pitch`、`tolerance_upper`、`tolerance_lower`。倒角之类的裸数字通过 `source_text` 取文字值。
- `reference_checks`：不驱动几何但有出处的校核，例如 28.5 mm 和齿根参考直径；`relation` 表达式必须与图面 nominal 一致。
- `features`：按顺序执行的 `cylinder`、`fuse`、`cut`、`revolve`、`serrate`、`thread_cut`；表达式只能引用 `dimensions` 中的参数。
  - `revolve`：Z 轴回转的封闭径向轮廓，每项为 `[半径, 高度]` 或 `[圆心半径, 圆心高度, 圆角半径, 起始角, 终止角]`。
  - `serrate`：以基体与齿形包络求交，参数为整数齿数、齿距、齿顶直径、齿根圆角、齿侧半角和包络高度；齿距必须闭合一周。
  - `thread_cut`：右旋 60° 名义牙型的螺旋刀体，可选导向孔和入口倒角，可平移与绕轴旋转。
- `checks`：验收测量、公差覆盖、改参断言、STEP 体积容差，以及可执行探针：
  - `side_hole_diameter` 与 `side_hole_tools` 配对声明时，才执行双斜孔的壁面、孔径和轴线检查。无此特征的零件可直接用包络、体积和探针验收。没有原生可改参特征的设计可将 `recompute` 声明为空数组。
  - `probes`：点位置的材料/空腔期望，用于齿顶倒角、入口倒角等局部形状；
  - `tooth_probe`：在指定半径与高度上逐角度验证“齿-谷”交替；
  - `helix_probes`：沿螺纹轴向采样，要求非全实、非全空且前后半程一致。
- `omissions`：明确未建特征，防止把简化模型误当完整交付。
- `waivers`：显式声明不进入设计的二维来源，每项包含 `source`（`dwg:<layout>:<handle>`）和 `reason`。来源缺失或理由为空是错误；已使用的来源再写豁免会得到 `waiver_not_needed` 警告。
- 后端能力清单：`check` 报告和 `src/markcad/capabilities.py` 按操作声明字段是 executed、metadata、ignored 还是 unsupported。`revolve` 的部分回转字段（`start_angle_deg`、`sweep_angle_deg`、`angle_deg`、`angle`）在后端执行整周回转，必须在启动 FreeCAD 前报 `unsupported_feature_field`，错误路径包含特征名和字段名。只作为说明的字段产生 `unused_feature_field` 警告。

### 覆盖账本

`markcad check` 报告的 `coverage` 以 `dwg:<layout>:<handle>` 为键，逐条记录二维尺寸和带标注文字的状态：

- `used`：被三维尺寸、参考校核或特征证据引用；
- `redundant`：未被引用且没有未解释片段，可作为人工校核；
- `waived`：设计用 `waivers` 明确排除；
- `unresolved`：仍有 `residue`，即使该尺寸已被部分引用，也算没有完全覆盖。

`coverage.summary` 给出四类计数；`unresolved` 同时生成 `unresolved_markup_content` 警告。覆盖只证明“有来源或已声明豁免”，不证明解释一定正确；没有句柄的文字仍需人工核对。

### Trial 清单 `markcad-trial` v1

一份清单绑定样本、证据、视图和设计，并预登记验收项。每项声明 `stage`（extraction / reading / design / compilation）和 `kind`：

- `evidence`：按点分路径读取原始证据字段；
- `markup`：按二维尺寸 id 读 `value`、`quantity`、`thread_pitch`、`residue_count` 等；
- `coverage`：断言某句柄的覆盖状态；
- `design` / `feature`：断言三维参数值或特征存在/不存在；
- `measurement` / `probe` / `step`：从验证报告读取实测、局部探针或 STEP 回读值，只在 `--build` 时评估。

runner 不启动 AutoCAD：证据和图纸哈希用于 extraction 校验，二维标记由归档证据和视图配置重建。读取阶段会自动把任何 `unresolved` 当作失败；通过后依次运行 `check_design` 和可选构建。报告给出各阶段状态和 `first_failure_stage`，失败检查保留期望值、实测值和消息。

### 验证报告 `markcad-validation` v1

记录输入哈希、FreeCAD 版本、尺寸来源与绑定、实测、改参前后值、原生文件重开、STEP 独立回读和输出文件哈希。详细模型另记录齿形、螺纹参数和逐项探针结果。错误在编译阶段抛出，不生成绿色报告。

## 提取编码

`accoreconsole` 的 stdout 会把非 ANSI 字符替换成 U+FFFD，因此不能从 stdout 取文字。当前提取器让 AutoLISP 将记录 `write-line` 到临时文件；文件按图纸 `DWGCODEPAGE`（本案例 ANSI_936）编码。读取端先解析纯 ASCII 的设置行，选择 `gb18030` 等代码页，再解码全文。控制台 stdout 只用于判断进程是否完成。归档证据是此前用同样的文件方式取得的，中文完整，不含 U+FFFD。

## 编译与验证

- `markcad build` 在普通 Python 进程中完成标记与报告模式校验，再以 FreeCAD 自带解释器运行 `python -m markcad.backends.freecad` 子进程；两者只通过输入文件、输出文件和退出码交互。
- 尺寸参数是 `App::FeaturePython` 上按名字创建的属性：毫米用 `App::PropertyLength`，角度用 `App::PropertyAngle`，数量用 `App::PropertyInteger`；特征表达式通过 `Parameters.<Name>` 引用，改参后由 FreeCAD 重算。非驱动尺寸设为只读。
- 原生参数化只用于圆柱、布尔和侧孔刀体；回转轮廓、齿形包络和螺纹刀体按已校验标记生成静态 `Part::Feature`，并在节点上保存只读的齿数、齿距、齿根直径、螺纹直径等复查属性。静态特征在标记重编译后更新，不能像圆柱参数那样在 FreeCAD 中直接改参重建；改参证明因此选在侧孔刀体上进行。
- 原生 FCStd 必须含 `GuiDocument.xml` 才能从磁盘重开时默认可见，因此构建默认使用 GUI 模式；`--headless` 不写界面状态，而且本机无 OpenGL 时重算会以 `device or resource busy` 失败，只用于无图形依赖的排查。
- 验证报告记录单实体、壁数、最优包围盒、孔径/夹角/轴线交点、齿根直径、体积、改参前后值、原生重开、STEP 独立回读和文件哈希。STEP 回读以体积差（默认或设计指定容差）、包络最大偏差（≤0.001 mm）和同一组局部探针验收；不对此类多面实体做布尔对称差，避免把分钟级布尔运算当作几何正确性的前提。
- 探针在原生几何和 STEP 回读几何上各跑一遍；报告逐项记录通过状态，任一失败即中止构建。
- `archive-check` 按路径、文件名和 SHA-256 匹配清单条目；归档目录只增不改，默认清单是 `archive/fh8277-01/档案清单.json`。
- 测试分两层：`pytest -m "not integration"` 覆盖契约、解析、校验、覆盖、trial、CLI 与归档完整性；`pytest -m integration` 额外调用本机 AutoCAD 和 FreeCAD。

## 扩展点

- 新后端：在 `src/markcad/backends/` 增加编译模块，复用 `design` 校验报告；同时提供该后端的能力清单，并在验证报告中记录后端版本和实际保留的语义。
- 新特征：先在 `part-design` 模式中定义操作及参数，再在 FreeCAD 后端注册编译函数和测量函数，并在 `capabilities.py` 中声明实际执行的字段；一次迁移一个特征并补测试。
- 新视图：增强自动分组与比例、尺寸匹配规则，或通过 views 配置补充有出处的关联。标签句柄缺失时视图状态降级为 `needs_review`。
- MCP/服务化：CLI 函数已是薄封装；后续包装时保持校验与编译分离，避免服务端绕过来源检查。

## 验收口径

- 形状有效不等于交付合格：分别测实体有效性、实际尺寸、改参可编辑、原生 GUI 可见、STEP 可回读和局部特征。
- 公差是制造要求，回读阈值是数值误差，两者在配置和报告中分开记录。
- 任何缺失或冲突必须落到具体特征或尺寸的诊断上；不能以空值静默通过。
