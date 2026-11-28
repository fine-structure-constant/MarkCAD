# 工程文件读取方法

这份笔记记录本案例实际走通的读取路径，也给出所用格式和 API 的公开资料。文件头、预览、图元、实体和特征历史各自能回答不同问题。

## DWG 到原生图元

1. **先读文件头。** 此例前六字节为 `AC1027`，对应 AutoCAD 2013–2017 使用的 DWG 格式代号。格式代号本身无法确定具体出图工具、绘图时间或零件内容。[Autodesk DWG 版本代号](https://help.autodesk.com/view/ACD/2023/ENU/?caas=caas%2Fsfdcarticles%2Fsfdcarticles%2Fdrawing-version-codes-for-autocad.html)
2. **由本机 CAD 内核读取临时副本。** 当前提取器使用 AutoCAD 2025 的 `accoreconsole.exe /i … /s … /l zh-CN`。AutoLISP 用 `ssget "_X"` 获取实体，再用 `entget` 读定义数据。对含属性的 `INSERT`，沿 `entnext` 读取 `ATTRIB`。本机控制台输出需要识别 UTF-16 LE，提取用起止标记确认完整结果。[AutoLISP entget](https://help.autodesk.com/cloudhelp/2017/ENU/AutoCAD-AutoLISP-Reference/files/GUID-12540DAE-C84B-4BDB-AEEC-DDFE5BE3C42A.htm) · [AutoLISP 选择集](https://help.autodesk.com/view/ACDLT/2026/ENU/?caas=caas%2Fdocumentation%2FACDLT%2F2014%2FENU%2Ffiles%2FGUID-7BE77062-C359-4D01-915B-69CF672C653B-htm.html)
3. **保留原始字段和值。** 组码 5 是句柄，0 是图元类型，8 是层。对尺寸，保留 42 实测值、1 文本覆盖、70 标志和定义点。组码应以有序键值对保存，连续 MTEXT 或定义数据有重复项。用字典作为唯一存储会丢掉后续文字段。当前脚本选取了一组常用字段，原 DWG 可用于进一步查询。[Autodesk 组码总表](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-3F0380A5-1C15-464D-BC66-2C5F094BCFB9.htm) · [Autodesk 尺寸组码](https://help.autodesk.com/cloudhelp/2023/ENU/AutoCAD-DXF/files/GUID-EDD54EAC-A339-4EBA-AEA6-EC8066505E2B.htm)
4. **用视图定位解释标注。** 句柄 `24FB2` 的尺寸实测值为 26.5，文字覆盖同时带数量 2、直径符号及单向公差。图中括号尺寸要保留其参考语义。遇到角度要核实 AutoLISP 读取单位及标注文字，局部放大图的线段坐标和实物尺寸要以比例或正式标注校核。此例 A、I 详图的比例为 5:1。
5. **保留两种阅读入口。** 结构化证据用于查找数值与句柄，图纸或临时打印预览用于定位剖视、局部详图、尺寸指向和文字布局。此次打印预览有字体替换、边缘裁切及日期字段重算。主数据仍以原 DWG 为准。[AutoCAD 命令行打印](https://help.autodesk.com/view/ACD/2026/ENU/?caas=caas%2Fdocumentation%2FACDLT%2F2014%2FENU%2Ffiles%2FGUID-625E395D-143A-494F-A1EA-1BF119B927DC-htm.html)

运行命令与可用环境见 [复现说明](../archive/fh8277-01/复现/README.md)。现有提取器保留图元和文字，视图分组、标注归属以及语义尺寸解释由标记层完成；标注解释规则见 [读图规程](reading-rules.md)。

## SLDPRT 到预览和对照实体

- 此文件的开头与 Microsoft CFB 复合文件签名一致。用 Windows Structured Storage 或 Python 的 `pythoncom.StgOpenStorage` 以只读方式列举流，可看到 `PreviewPNG`、`Contents` 等条目。此例的 `PreviewPNG` 直接解得 640 × 480 图像。流名称和几何访问方式会随文档和版本变化。[Microsoft CFB 头结构](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-cfb/05060311-bfce-4b12-874d-71fd4ce63aea)
- 此例在 AutoCAD 的临时 DWG 上执行 `IMPORT`，读到一个含 `3DSOLID` 的零件块。取出实体后用 `MASSPROP` 测量。首次包络量级约为 0.083，结合图纸和导入单位换算到 83 mm，随后对临时对象按 1000 倍缩放复验。转读另外的文件时先核对自身单位和已知尺寸。[AutoCAD 三维模型导入](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-Core/files/GUID-2CF5CE0F-8049-459E-86C9-1826B41957F6.htm) · [AutoCAD MASSPROP](https://help.autodesk.com/cloudhelp/2026/ENU/AutoCAD-Core/files/GUID-CAA51229-293E-4A0C-BFF3-93226252CF13.htm)
- 预览适合识别外形，导入的实体适合几何量测。需要 SolidWorks 原始特征、参数及设计历史时，应读取源 CAD 的特征对象及原生 API。当前机器上的路径验证到了导入实体和预览。[SOLIDWORKS API 对象访问](https://help.solidworks.com/2024/English/api/sldworksapiprogguide/overview/accessing_objects.htm)

## FCStd 到特征、形状和视图

- FCStd 可以按 ZIP 容器只读检查。原生 `Document.xml` 记录对象类型、属性、连接及表达式，独立 `.brp` 保存形状，`GuiDocument.xml` 保存视图提供者和相机等界面状态。名义原型里可查到 `Parameters.SideHoleDiameter / 2` 与左右刀体的引用。[FreeCAD 文件格式](https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/File_Format_FCStd.md)
- 使用 FreeCAD 自带 Python，从 `App.openDocument` 读取对象和 `Part` 实体。用几何 API 验证实体、包络、圆柱面和依赖关系。GUI 重开另验 `ViewObject.Visibility`，并保存适合初次打开的视图。本机采用 Qt Windows 平台截图，曾遇到离屏模式缺少 OpenGL 上下文而无法渲染。[FreeCAD GUI 恢复问题](https://github.com/freecad/freecad/issues/28714) · [FreeCAD GUI 文档保存源码](https://github.com/FreeCAD/FreeCAD/blob/main/src/Gui/Document.cpp)

## STEP 到交换实体及局部验证

- STEP Part 21 是以 `ISO-10303-21` 开头、用 `#编号` 引用实体的交换文件。此次样例的头部声明 AP214，正文包含 B-rep 表示。其他协议和导出器可提供产品制造信息等数据。留存原生 FCStd 或设计标记可以维持实际建模依赖。[NIST STEP 文件分析器](https://www.nist.gov/services-resources/software/step-file-analyzer-and-viewer)
- 本例由 FreeCAD `Part.read` 独立回读导出文件，检查实体数、几何最优包络和六项局部样点。螺纹沿轴线按预期螺距采样，要求同一周期中同时出现实体和空槽，并在后一周期复现。点位应选在远离端头和其他切口的有效牙段。
- 名义牙型和图面标注也需要分开存证。M4 的粗牙螺距采用 0.7 mm，回读证据验证了实际周期。M38×1 的 1 mm 螺距由图面给出。这些检查覆盖几何实现，制造公差与退刀仍要按实际要求确认。[ISO 公制螺纹系列](https://www.iso.org/standard/4165.html) · [公制螺纹尺寸表](https://www.nbk1560.com/images/en-US/product/technical_data/meternezi_NBK/meternezi_NBK_1.pdf)
