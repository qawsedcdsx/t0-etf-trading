# =============================================================================
# 注册开机自启：登录后自动在后台启动服务（任务计划程序）
# 这样 Windows 主机开机后不用手动操作，服务自己就起来了。
# =============================================================================
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RunScript = Join-Path $ScriptDir "run_service.ps1"
$TaskName  = "StockQuoteService"

$Action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-ExecutionPolicy Bypass -WindowStyle Hidden -File `"$RunScript`""
$Trigger  = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

# 清理旧任务（如果存在）
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger `
    -Settings $Settings -RunLevel Highest | Out-Null

Write-Host "[OK] 已注册自启任务：$TaskName（登录时自动启动，崩溃自动重启）" -ForegroundColor Green
Write-Host "立即启动一次..." -ForegroundColor Cyan
Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 4
Write-Host "服务已启动，浏览器打开 http://localhost:8000 验证（会弹框输密码）"
Read-Host "按回车退出"
