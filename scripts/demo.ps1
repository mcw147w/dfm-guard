# dfm-guard 演示脚本（录屏用）
# 用法：在 PowerShell 里运行 .\scripts\demo.ps1
# 建议先把终端最大化、字号调大，再开始录屏。

$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"
chcp 65001 | Out-Null
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Set-Location (Split-Path $PSScriptRoot -Parent)

function Run-Dfm {
    param([string[]]$DfmArgs)
    if (Get-Command dfm-guard -ErrorAction SilentlyContinue) {
        & dfm-guard @DfmArgs
    } else {
        & py -3.12 -m dfm_agent @DfmArgs
    }
}

function Beat {
    param([string]$Text, [int]$Seconds = 3)
    Write-Host ""
    Write-Host "── $Text " -ForegroundColor Cyan
    Start-Sleep -Seconds $Seconds
}

Clear-Host
Write-Host "dfm-guard · 嘉立创产线 DFM 预检" -ForegroundColor Green
Write-Host "官方 JLC DFM 扩展负责查；dfm-guard 负责修 + 复验。" -ForegroundColor Gray
Start-Sleep -Seconds 3

Beat "1/6 扫描 case1：4 条违例（3 致命 + 1 加价）" 2
Run-Dfm @("run", "case1_clearance")
Start-Sleep -Seconds 5

Beat "2/6 自动修复 + 复验：4 条 -> 0 条，0 回归" 2
Run-Dfm @("run", "case1_clearance", "--apply")
Start-Sleep -Seconds 6

Beat "3/6 case2：3 条 -> 自动修 2 + 转人工 1" 2
Run-Dfm @("run", "case2_mask", "--apply")
Start-Sleep -Seconds 5

Beat "4/6 case3：合规板 0 条，证明不误报" 2
Run-Dfm @("run", "case3_baseline")
Start-Sleep -Seconds 4

Beat "5/6 CI 门禁：有 fatal 退出码 1" 2
Run-Dfm @("ci", "--geometry", "cases/case1_clearance/extracted.json")
Write-Host "exit code: $LASTEXITCODE" -ForegroundColor Yellow
Start-Sleep -Seconds 5

Beat "6/6 规则清单：11 条" 2
Run-Dfm @("rules")
Start-Sleep -Seconds 8

Write-Host ""
Write-Host "打开修复前后报告..." -ForegroundColor Cyan
Start-Process (Join-Path $PWD "out/case1_clearance/report.html")
Write-Host "演示结束。" -ForegroundColor Green
