# 前台启动服务（用于测试；关闭此窗口服务即停止）
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
& (Join-Path $ScriptDir "run_service.ps1")
