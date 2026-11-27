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

首阶段只支持 FH 8277-01 单零件、毫米单位、AutoCAD 2025 提取和 FreeCAD 1.0 后端。二维标记先于三维设计标记存在；后端不猜测设计意图，只执行标记中声明的参数与特征。

## 角色分离

| 层 | 责任 | 不负责 |
| --- | --- | --- |
| 提取器 | 读 DWG，保留句柄、组码、图层、布局、文字与测量值 | 解释设计意图、猜视图归属 |
| 二维标记 | 把图面文字归一化为数量、几何种类、公差、参考语义；记录视图和出处 | 决定三维参数或特征顺序 |
| 三维设计标记 | 命名参数、基准、特征、参考校核与验收条件，每个驱动尺寸引用二维标记 id | 直接调用 CAD API |
| 校验器 | 检查单位、哈希、尺寸绑定、表达式、DAG、验收项和未知项 | 建几何 |
| 编译器 | 读取已校验标记，生成几何、导出文件并测实际结果 | 修改标记或补全缺失参数 |
| 验证报告 | 记录出处、实测、改参、回读、哈希和工具版本 | 作为设计意图来源 |

## 文件契约

四类 JSON 都有 `format` 与 `version`，模式在 [src/markcad/schemas](../src/markcad/schemas)。

### 原始证据 `cad-drawing-evidence` v1

由 `markcad extract` 生成，包含源文件哈希、DWG 头、控制台读取单位、实体计数、全部实体原始组码和诊断。实体组码保留重复项，因为 MTEXT 文字段会重复出现。归档中的旧证据没有 `format` 字段，读取器按旧格式兼容并给出 `legacy_evidence` 信息级诊断；归档文本中文完整，只有实际出现 U+FFFD 时才升级为 `encoding_loss` 警告。

### 二维标记 `cad-drawing-markup` v1

每个尺寸以 `dwg:<layout>:<handle>` 标识；`measured_value` 是 CAD 读出值，`drawing_callout` 是可读图面值，`normalized` 是解释结果：

- `quantity`：`2×Ø26.5` 中的 2。
- `kind`：`linear`、`diameter`、`radius`、`angle`、`thread`。
- `reference`：括号参考尺寸。
- `tolerance`：对称、单向和角度公差的上/下偏差。
- `thread`：螺纹代号与螺距。

视图记录包含标签句柄、比例、归属尺寸、依据和可信状态。视图归属由 `designs/<part>.views.json` 配置，未自动识别详图边界。

### 三维设计标记 `cad-part-design` v1

- `dimensions`：驱动参数，每个引用一个二维标记 id，并保存 nominal 与单位。
- `reference_checks`：不驱动几何但有出处的校核，例如 28.5 mm。
- `features`：按顺序执行的 `cylinder`、`fuse`、`cut`；表达式只能引用 `dimensions` 中的参数。
- `checks`：验收测量、共享参数和改参断言。
- `omissions`：明确未建特征，防止把简化模型误当完整交付。

### 验证报告 `markcad-validation` v1

记录输入哈希、FreeCAD 版本、尺寸绑定、实测、改参前后值、原生文件重开、STEP 独立回读和输出文件哈希。错误在编译阶段抛出，不生成绿色报告。

## 提取编码

`accoreconsole` 的 stdout 会把非 ANSI 字符替换成 U+FFFD，因此不能从 stdout 取文字。当前提取器让 AutoLISP 将记录 `write-line` 到临时文件；文件按图纸 `DWGCODEPAGE`（本案例 ANSI_936）编码。读取端先解析纯 ASCII 的设置行，选择 `gb18030` 等代码页，再解码全文。控制台 stdout 只用于判断进程是否完成。归档证据是此前用同样的文件方式取得的，中文完整，不含 U+FFFD。

## 编译与验证

- `markcad build` 在普通 Python 进程中完成标记与报告模式校验，再以 FreeCAD 自带解释器运行 `python -m markcad.backends.freecad` 子进程；两者只通过输入文件、输出文件和退出码交互。
- 尺寸参数是 `App::FeaturePython` 上按名字创建的 `App::PropertyLength` / `App::PropertyAngle`；特征表达式通过 `Parameters.<Name>` 引用，改参后由 FreeCAD 重算。
- 原生 FCStd 必须含 `GuiDocument.xml` 才能从磁盘重开时默认可见，因此构建默认使用 GUI 模式；`--headless` 不写界面状态，而且本机无 OpenGL 时重算会以 `device or resource busy` 失败，只用于无图形依赖的排查。
- 验证报告记录单实体、壁数、包围盒、孔径/夹角/轴线交点、体积、改参前后值、原生重开、STEP 独立回读和文件哈希。
- `archive-check` 按路径、文件名和 SHA-256 匹配清单条目；归档目录只增不改。
- 测试分两层：`pytest -m "not integration"` 覆盖契约、解析、校验、CLI 与归档完整性；`pytest -m integration` 额外调用本机 AutoCAD 和 FreeCAD。

## 扩展点

- 新后端：在 `src/markcad/backends/` 增加编译模块，复用 `design` 校验报告；在验证报告中记录后端版本和实际保留的语义。
- 新特征：先在 `part-design` 模式中定义操作及参数，再在 FreeCAD 后端注册编译函数和测量函数；一次迁移一个特征并补测试。
- 新视图：扩展 views 配置，不从标注文字猜测比例。标签句柄缺失时视图状态必须降级为 `needs_review`。
- MCP/服务化：CLI 函数已是薄封装；后续包装时保持校验与编译分离，避免服务端绕过来源检查。

## 验收口径

- 形状有效不等于交付合格：分别测实体有效性、实际尺寸、改参可编辑、原生 GUI 可见、STEP 可回读和局部特征。
- 公差是制造要求，回读阈值是数值误差，两者在配置和报告中分开记录。
- 任何缺失或冲突必须落到具体特征或尺寸的诊断上；不能以空值静默通过。