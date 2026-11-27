# 复现脚本与运行方式

本目录是此次交付时的脚本快照。执行以下命令时，当前目录应为上一级 **01_FH8277-01重建案例**。需要 Python 3、本机 AutoCAD 2025 控制台，以及可导入 FreeCAD 的 FreeCAD 1.0 自带 Python。根据安装位置复制并修改 `config.example.json`。

## 提取原生证据并重建

```powershell
$cadConfig = '.\复现\config.example.json'
$freecadPython = (Get-Content -Raw -LiteralPath $cadConfig | ConvertFrom-Json).freecad_python
$replayOut = Join-Path $PWD.Path ('复验输出-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
$evidenceOut = Join-Path $replayOut 'FH 8277-01.evidence.json'
$annotationsOut = Join-Path $replayOut 'FH 8277-01.annotations.json'

python -X utf8 '.\复现\read_dwg.py' '.\输入\FH 8277-01.dwg' --config $cadConfig --output $evidenceOut --annotations $annotationsOut
if ($LASTEXITCODE) { throw 'DWG 图元提取失败' }

$priorQtPlatform = $env:QT_QPA_PLATFORM
try {
    $env:QT_QPA_PLATFORM = 'windows'

    & $freecadPython -B -X utf8 '.\复现\build_model.py' '.\复现\fh-8277-01.plan.json' $evidenceOut --output $replayOut
    if ($LASTEXITCODE) { throw '名义原型重建失败' }

    & $freecadPython -B -X utf8 '.\复现\fh8277_details.py' --output $replayOut --evidence $evidenceOut
    if ($LASTEXITCODE) { throw '细节版重建失败' }
} finally {
    $env:QT_QPA_PLATFORM = $priorQtPlatform
}
```

- AutoCAD 控制台读取临时副本，需要能够访问有效的当前 Windows 用户配置。此前受限环境会在启动时失败。如果只复验 FreeCAD 建模和导出，可以把 `$evidenceOut` 指向归档的 [DWG 图元证据](<../输出/FH 8277-01.evidence.json>)，并使用独立复验目录。
- 细节版会做 180 齿、斜孔及两处螺旋的布尔计算，预留数分钟。需要无界面几何复验时可加 `--headless`，把原生可见性验收放到随后实际打开文件时做。
- `fh-8277-01.plan.json` 是原型的人工复核计划。详模还通过 `fh8277_details.py` 中的本例实现补入剖面、齿形和牙形，是下一阶段三维标记可迁移的来源。

## 单独复验可见性

```powershell
$priorQtPlatform = $env:QT_QPA_PLATFORM
try {
    $env:QT_QPA_PLATFORM = 'windows'
    $nativeReplay = Join-Path $replayOut 'FH 8277-01 - detailed.FCStd'
    $screenReplay = Join-Path $replayOut 'FH 8277-01 - detailed.png'
    & $freecadPython -B -X utf8 '.\复现\visible_fcstd.py' $nativeReplay --screenshot $screenReplay
    if ($LASTEXITCODE) { throw '原生文件显示验收失败' }
} finally {
    $env:QT_QPA_PLATFORM = $priorQtPlatform
}
```

这个命令会重存所指的复验 FCStd，然后从磁盘重开并截图。重存后，旧验证报告里的原生文件哈希可能变化。记录新的 SHA-256 和截图后再发布结果。
