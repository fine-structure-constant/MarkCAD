# 已有项目与可复用经验

截至 2026-11-27 的调研记录。公开项目的能力来自作者论文或项目说明。本工作区已经实际使用的是 AutoCAD 2025、FreeCAD 1.0、归档脚本和对应输出。

## 优先了解的项目

| 项目 | 可以复用的设计经验 | 范围与本机状态 |
| --- | --- | --- |
| **CADIR / SimpleCADAPI** | 用构建图明确记录操作、参数、约束、依赖和语义化拓扑选择。给 AI 提供可执行操作、结构化诊断和局部特征反馈。 | 论文在 100 个构建图和 294 项后续编辑任务上报告了 FreeCAD、Fusion 360、SOLIDWORKS 的重建与编辑结果。公开 SDK 文档提供 FreeCAD、STEP 等交付方式。应分别核对论文和公开版实际提供的后端。本次未安装或实测该 SDK。[论文](https://arxiv.org/html/2608.00891v1) · [仓库](https://github.com/PhySpace/SimpleCADAPI) |
| **featuretree** | 命名特征和参数，在编辑或回写时按名称匹配。通过语义查询选择面和边，用 STEP 几何和目标特征树共同检查。 | 仓库描述 FreeCAD、Onshape 和部分参数回写。README 自述 Fusion 和 SolidWorks 的生成脚本尚未在对应程序里实跑。本次未本地复现。[仓库](https://github.com/punkfab/featuretree) |
| **Zoo KCL** | 把可读文本作为模型源码，显式表达单位、维度、参数、子模块和草图约束。适合比较人如何审阅同一设计。 | KCL 是 Zoo 的原生源码，CLI 能导出 STEP、STL 等。STEP 输出的目标 CAD 编辑能力需单独核实。本次仅查阅。[KCL 文档](https://zoo.dev/docs/kcl) · [导出接口](https://zoo.dev/docs/developer-tools/cli/manual/zoo_kcl_export) |
| **Drawing2CAD 和 Ortho2CAD** | 比较原生矢量证据和图像输入。把程序能否执行、几何准确性和编辑性分项记录。 | 论文评测有各自的数据集与操作范围。Ortho2CAD 的测试来源主要是草图与拉伸，当前案例中的螺纹、细齿和复杂剖面应另测。本次仅查阅。[Drawing2CAD](https://arxiv.org/html/2508.18733v2) · [Ortho2CAD](https://arxiv.org/html/2607.08891v1) |
| **SOLIDWORKS 2D to 3D** | 区分图纸视图，先调整草图和视图的相对位置，再由草图建立特征。适合作为这类人工流程的参考。 | 官方功能支持从 DWG/DXF 导入并把各视图转成草图。本次机器采用 AutoCAD 读图和 FreeCAD 建模。[SOLIDWORKS 帮助](https://help.solidworks.com/2025/english/SolidWorks/acadhelp/c_Using_Imported_2D_CAD_Data_AcadHelp.htm) |
| **FreeCAD MCP** | 复用已存在的 CAD 操作入口。把领域判断写成规程，用工具执行提取、编译和检查。 | 此前 headless 工具报告找不到 `freecadcmd`。本次直接使用 FreeCAD 自带 Python 和 GUI 验收。后续复用 MCP 先确认路径和真实工具调用。[项目执行文档](https://github.com/neka-nat/freecad-mcp/blob/main/docs/execution.md) |

STEP 的参数化研究以及 Proficiency 的特征迁移，也提供区分几何交换、原生编辑和跨软件特征重建的背景。首阶段用 STEP 交付几何，以 FCStd 和三维标记保存建模结构。接入下一种原生 CAD 时再逐项制定实现和核验方式。[NIST 参数化交换研究](https://tsapps.nist.gov/publication/get_pdf.cfm?pub_id=822750) · [ITI Proficiency](https://www.iti-global.com/interoperability-products/proficiency/)

## 已在本例验证、可以直接继承的经验

- **读图证据可回查。** DWG 原生图元和渲染视图结合能恢复尺寸、图层、判断依据和局部详图。句柄、源文件哈希和显示文字可以追到同一源对象。
- **设计意图用专用特征表达。** 共享参数、参考尺寸、基准和公差分别表达。M4 螺纹、入口倒角、孔轴位置可以在标记里对应同一孔特征，后端仍可使用组合刀体。
- **验收测实际结果。** 区分形状有效、可编辑、实际可见、局部细节存在和交换文件可回读。对本例逐项已有数据，复用时保留失败样例。
- **以这个零件做可解释的最小样本。** 先从本地脚本迁移已理解的特征和检查，再用另一个完全隔离的会话验证读图。仓库或论文的结果作为设计参考。

## 复用顺序

首阶段首先沿用归档中的 DWG 证据提取、FreeCAD 生成与验证。设计三维标记时，再用 CADIR 和 featuretree 的构建图、引用和实际编辑回写思路做对照。KCL 适合审阅语法和可复用参数设计。待本例第二次跑完整条链路，再按实际需求选择 SDK、额外 CAD 后端或 MCP 接入。
