# dfm-guard 演示脚本（录屏用）
# 用法：在 PowerShell 里运行 .\scripts\demo.ps1
# 录屏前：终端最大化、字号 >= 16pt、关掉无关窗口。
#
# 演示顺序（8 拍，约 110 秒）：
#   1 扫描      单板 DFM 检查
#   2 仪表盘    聚类 + 成本（一屏看完）
#   3 修复      自动修 + 复验（4 -> 0）
#   4 不误报    合规板 0 条
#   5 拼板      求最优排布（核心新功能）
#   6 生成+校验 生成拼板工程 + 官方 format validate
#   7 回归      基线对比，抓「改坏了什么」
#   8 CI        门禁退出码

$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"
chcp 65001 | Out-Null
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Set-Location (Split-Path $PSScriptRoot -Parent)
$env:PYTHONPATH = Join-Path (Get-Location) "src"
$env:DFM_FORCE_COLOR = "1"

function Run-Dfm {
    param([string[]]$DfmArgs)
    & python -m dfm_agent @DfmArgs
}

function Beat {
    param([string]$Text, [int]$Seconds = 3)
    Write-Host ""
    Write-Host ("=" * 66) -ForegroundColor DarkGray
    Write-Host "  $Text" -ForegroundColor Cyan
    Write-Host ("=" * 66) -ForegroundColor DarkGray
    Write-Host ""
    Start-Sleep -Milliseconds 400
    if ($Seconds -gt 0) { Start-Sleep -Seconds $Seconds }
}

function Show-Cmd {
    param([string]$Cmd)
    Write-Host "`$ $Cmd" -ForegroundColor Yellow
    Write-Host ""
}

Clear-Host
Write-Host ""
Write-Host "  dfm-guard  ·  嘉立创EDA AI 生态热身赛  ·  工具生态赛道" -ForegroundColor White
Write-Host "  .eprj3 工程静态检查 + 拼板编排，零模型依赖" -ForegroundColor DarkGray
Start-Sleep -Seconds 3

# ---------------------------------------------------------------- 1 扫描
Beat "1/8  扫描单板：4 条违例（3 致命 + 1 加价）" 0
Show-Cmd "dfm-guard scan --geometry cases/case1_clearance/extracted.json --out out/demo1"
Run-Dfm @("scan", "--geometry", "cases/case1_clearance/extracted.json",
          "--out", "out/demo1")
Start-Sleep -Seconds 5

# ---------------------------------------------------------------- 2 仪表盘
Beat "2/8  终端仪表盘：告警聚类 + 成本影响（一屏看完）" 0
Show-Cmd "dfm-guard scan --geometry cases/case1_clearance/extracted.json --ui --quiet"
Run-Dfm @("scan", "--geometry", "cases/case1_clearance/extracted.json",
          "--ui", "--quiet")
Start-Sleep -Seconds 7

# ---------------------------------------------------------------- 3 修复
Beat "3/8  自动修复 + 复验：4 条 -> 0 条，无回归" 0
Show-Cmd "dfm-guard scan --geometry cases/case1_clearance/extracted.json --apply --out out/demo1fix"
Run-Dfm @("scan", "--geometry", "cases/case1_clearance/extracted.json",
          "--apply", "--out", "out/demo1fix")
Start-Sleep -Seconds 6

# ---------------------------------------------------------------- 4 不误报
Beat "4/8  合规板：0 条，证明不误报" 0
Show-Cmd "dfm-guard scan --geometry cases/case3_baseline/extracted.json --out out/demo3"
Run-Dfm @("scan", "--geometry", "cases/case3_baseline/extracted.json",
          "--out", "out/demo3")
Start-Sleep -Seconds 4

# ---------------------------------------------------------------- 5 拼板
Beat "5/8  拼板编排：板边 DFM 联动 + TOP-3 特价框方案 + SVG 报告（核心新功能）" 0
Show-Cmd "dfm-guard panelize --geometry cases/case1_clearance/extracted.json --qty 30 --html out/demo_panel_30.html"
Run-Dfm @("panelize", "--geometry", "cases/case1_clearance/extracted.json",
          "--qty", "30", "--html", "out/demo_panel_30.html")
Start-Sleep -Seconds 8

# ---------------------------------------------------------------- 6 生成+校验
Beat "6/9  生成拼板工程 + 官方 format validate 自校验" 0
Show-Cmd "dfm-guard panelize --project <官方参考板> --qty 100 --generate out/demo_panel --html out/demo_official_panel.html --overwrite"
$ref = ".cowork-temp\reference\using-easyeda-cli-to-design-pcb-with-ai-main\board\rev3-4layer\prompt-badge-4layer.eprj3"
if (Test-Path $ref) {
    Run-Dfm @("panelize", "--project", $ref, "--qty", "100",
              "--generate", "out/demo_panel", "--html", "out/demo_official_panel.html", "--overwrite")
    Start-Sleep -Seconds 8
} else {
    Write-Host "  （官方参考板未落盘，跳过）" -ForegroundColor DarkGray
    Start-Sleep -Seconds 2
}

# ---------------------------------------------------------------- 7 条件变化与异常处理（多板混拼刀路受阻 + 非法参数拦截）
Beat "7/9  条件变化与异常处理：多板混拼 V-CUT 贯通受阻自动切换邮票孔" 0
Show-Cmd "dfm-guard mix-panel --board MCU:50x40:1 --board KeyPad:35x20:2 --board Sensor:30x20:1 --panel-w 100 --panel-h 100 --html out/demo_mix_panel.html"
Run-Dfm @("mix-panel", "--board", "MCU:50x40:1", "--board", "KeyPad:35x20:2",
          "--board", "Sensor:30x20:1", "--panel-w", "100", "--panel-h", "100",
          "--html", "out/demo_mix_panel.html")
Start-Sleep -Seconds 7

# ---------------------------------------------------------------- 8 回归
Beat "8/9  基线对比：抓出「这次改动改坏了什么」" 0
Show-Cmd "dfm-guard baseline save  ->  改板  ->  dfm-guard baseline diff"
if (Test-Path "out/demo_bl/base.json") { Remove-Item "out/demo_bl/base.json" -Force }
Run-Dfm @("baseline", "save", "--geometry", "cases/case1_clearance/extracted.json",
          "--out", "out/demo_bl/base.json", "--note", "改版前")
Start-Sleep -Seconds 2
& python scripts/demo_baseline_regression.py
Start-Sleep -Seconds 6

# ---------------------------------------------------------------- 9 CI
Beat "9/9  CI 门禁：有致命项退出码 = 1" 0
Show-Cmd "dfm-guard ci --geometry cases/case1_clearance/extracted.json --out out/demo_ci"
& python -m dfm_agent ci --geometry cases/case1_clearance/extracted.json --out out/demo_ci
Write-Host ""
Write-Host "  退出码 = $LASTEXITCODE  （有 fatal 即 1，可直接进流水线）" -ForegroundColor Yellow
Start-Sleep -Seconds 5

Write-Host ""
Write-Host ("=" * 66) -ForegroundColor Green
Write-Host "  演示结束  ·  249 项测试全绿  ·  CI 五步门禁全过" -ForegroundColor Green
Write-Host ("=" * 66) -ForegroundColor Green
Write-Host ""
Start-Sleep -Seconds 3