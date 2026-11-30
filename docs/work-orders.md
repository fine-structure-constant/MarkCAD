# 阶段建模工作单

复杂零件可在二维标记和三维标记之间增加一份工作单。先列主体、关键接口、隔壁和流道等必做项，指定几何依赖和验收依据。MarkCAD 从工作单中找出已经具备前置条件的任务，只给出关联的视图、局部几何、尺寸、技术要求、基准说明和上游已验收的参数。各阶段的三维片段仍由现有编译器执行。详见 [提案](hierarchical-markup-proposal.md) 中的读图经验。

## 文件与推进方式

| 文件或命令 | 用途 |
| --- | --- |
| `*.work.json` | 引用源 DWG 的哈希，声明稳定的使用坐标、阶段的依赖、必做项与出处、可供后续使用的基准参数，以及在建模前登记的验收值。`final_stage` 必须依赖全部其他阶段。 |
| `work next` | 按依赖返回下一步可做的任务。可用阶段由工作单顺序决定优先级。无可做任务时给出每个阶段的阻塞原因。`--stage` 可查看某个指定阶段的任务，包括已通过的阶段。 |
| `*.fragment.json` | 提交本阶段的参数、特征、结果及必做项对应的操作。`task_revision` 取自 `next`，保证片段对应当前证据、验收值与前置成果。 |
| `work lint` | 校验片段、来源、阶段必做项、特征图和后端能力。按需使用 `--report` 持久化全量诊断。 |
| `work accept` | 编译当前阶段和它的依赖，验收通过才发布新检查点。失败有独立的尝试目录，仍可从已通过的结果继续。 |
| `work finish` | 等所有阶段通过后再用完整构造重编译并回读。最终仍检查二维标记残留。 |

工作单与片段分别受 [工作单 schema](../src/markcad/schemas/work-order.schema.json) 和 [片段 schema](../src/markcad/schemas/work-fragment.schema.json) 约束。阶段可以要求指定视图，比例未定则给出阻塞。显式的 `blocked_by` 记录需要补充的结构证据。`publishes` 指明这一阶段传递给后续阶段的命名参数。`implements` 将每一条必做项关联到本阶段的操作，结果必须依赖这些操作与上游结果。几何用途仍要靠可测断言约束。

工作单的验收点使用已从图纸推导并登记的固定坐标。上游探针默认随之后的构建重验。若后续阶段会有意改变某探针位置的材料状态，可以为上游声明 `retain_probes: false`，并在后续阶段设置新检查。对尺寸包络这类需要沿途保持的全局量，设置 `retain_expected: true`。无法用当前探针判断的连通关系应留在明确的待核实项。

每次尝试写入独立目录，保存片段、完整设计、lint 报告、阶段报告和生成文件。更换会话时从同一个 `--state-dir` 读取即可。上游新结果通过后，依赖它的旧检查点按依赖标成 `stale`。如果只是失败的修订，原通过点继续有效。当前版本会在归一化二维标记整体变化时保守地要求重验。当前阶段编译使用现有 FreeCAD 入口，会从接受的片段重建它的依赖链。

## FH 8496-01A 试跑

使用 [工作单](../trials/fh-8496-01a.work.json) 和 [四份示例片段](../designs/fh-8496-01a-work)。验收范围包括主体与 F 面、四级主孔、三个分级侧口和三处 Ø12 隔壁孔。最后一阶段只验证 A-A 明确的 Y17.5–20 区段及相邻余料。`remaining` 记录 Ø12 名义深度起点及腔体归属、Ø10 成品流道和局部外形等整件交付条件。

在仓库根目录运行下面的 PowerShell，可以把已读的同号 DWG 二维标记交给工作单，再逐段装载示例片段。实际使用时，由执行 Agent 按 `next` 所给的证据填写当前片段。

```powershell
$env:PYTHONPATH = 'src'
$plan = 'trials/fh-8496-01a.work.json'
$state = 'build/work-replay'
$evidence = 'build/实测-2026-11-28/fh-8496-01a/FH 8496-01A.evidence.json'
$views = "$state/part.views.json"
$markup = "$state/part.drawing.json"
$inputs = @($plan, '--markup', $markup, '--state-dir', $state)

New-Item -ItemType Directory -Path $state -Force | Out-Null
python -m markcad views $evidence --output $views
if ($LASTEXITCODE -ne 0) { throw 'View inference failed' }
python -m markcad markup $evidence --views $views --output $markup
if ($LASTEXITCODE -ne 0) { throw 'Markup generation failed' }
foreach ($stage in 'body', 'main-bore', 'side-ports', 'port-throats') {
    $task = python -m markcad work next @inputs | ConvertFrom-Json
    if ($task.task.stage -ne $stage) { throw "MarkCAD did not schedule $stage" }
    $fragment = Get-Content -LiteralPath "designs/fh-8496-01a-work/$stage.fragment.json" -Raw |
        ConvertFrom-Json
    $fragment | Add-Member -NotePropertyName task_revision -NotePropertyValue $task.task.task_revision
    $candidate = "$state/$stage.json"
    $fragment | ConvertTo-Json -Depth 30 | Set-Content -LiteralPath $candidate -Encoding utf8
    python -m markcad work lint @inputs --fragment $candidate
    if ($LASTEXITCODE -ne 0) { throw "Lint failed in $stage" }
    python -m markcad work accept @inputs --fragment $candidate --freecad-python 'D:/FreeCAD 1.0/bin/python.exe' --gui
    if ($LASTEXITCODE -ne 0) { throw "Acceptance failed in $stage" }
}
python -m markcad work next @inputs
```

有原始 DWG 时，也可以用 `markcad extract --auto-views` 生成新版二维标记。编辑已经通过的阶段可用 `work next --stage <id>` 获取当前修订号。提交后查看 `stale_stages`，再让 `work next` 决定从哪个依赖处继续。
