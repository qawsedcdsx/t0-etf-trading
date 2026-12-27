# =============================================================================
# 快速隧道：立即获得一个公网地址，任何设备都能访问
# 注意：快速隧道的地址每次重启会变（形如 https://xxx.trycloudflare.com）。
#       想要固定不变的地址，请运行 05_tunnel_stable.ps1（需要一个域名）。
# =============================================================================
$ErrorActionPreference = "Stop"
$ScriptDir   = Split-Path -Parent $MyInvocation.MyCommand.Path
$Cloudflared = Join-Path $ScriptDir "cloudflared.exe"

if (-not (Test-Path $Cloudflared)) {
    Write-Host "下载 cloudflared 客户端..." -ForegroundColor Cyan
    $url = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
    Invoke-WebRequest -Uri $url -OutFile $Cloudflared -UseBasicParsing
    Write-Host "下载完成：$Cloudflared" -ForegroundColor Green
}

Write-Host "启动 Cloudflare 快速隧道 -> 指向 http://localhost:8000" -ForegroundColor Cyan
Write-Host "请确保服务已先启动（运行 02_start.ps1 或 03_autostart.ps1）" -ForegroundColor Yellow
Write-Host "下方会打印一个 https://xxx.trycloudflare.com 地址，复制到任意设备浏览器打开即可" -ForegroundColor Yellow
Write-Host "按 Ctrl+C 停止隧道" -ForegroundColor Yellow
& $Cloudflared tunnel --url http://localhost:8000 --no-autoupdate
