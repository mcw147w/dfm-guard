# 用 ffmpeg 录屏 + 自动跑演示
# 用法：.\scripts\record_demo.ps1 -Seconds 90 -Out demo.mp4
# 录之前：终端最大化、字号 >= 16pt、关闭无关窗口。

param(
    [int]$Seconds = 90,
    [string]$Out = "demo.mp4"
)

$ErrorActionPreference = "Stop"
$ffmpeg = (Get-Command ffmpeg -ErrorAction SilentlyContinue).Source
if (-not $ffmpeg) {
    throw "未找到 ffmpeg。请先安装：winget install Gyan.FFmpeg"
}

$demo = Join-Path $PSScriptRoot "demo.ps1"
$outPath = Join-Path (Split-Path $PSScriptRoot -Parent) $Out

Write-Host "开始录屏：$Seconds 秒 -> $outPath" -ForegroundColor Yellow
$ffArgs = @(
    "-y", "-f", "gdigrab", "-framerate", "30", "-i", "desktop",
    "-t", "$Seconds", "-c:v", "libx264", "-pix_fmt", "yuv420p", $outPath
)
$proc = Start-Process -FilePath $ffmpeg -ArgumentList $ffArgs -PassThru -WindowStyle Minimized
Start-Sleep -Seconds 2

& $demo

Write-Host "等待录屏结束（最多 $Seconds 秒）..." -ForegroundColor Gray
Wait-Process -Id $proc.Id -Timeout ($Seconds + 15) -ErrorAction SilentlyContinue
if (-not $proc.HasExited) {
    Stop-Process -Id $proc.Id -Force
}
Write-Host "录屏完成：$outPath" -ForegroundColor Green
