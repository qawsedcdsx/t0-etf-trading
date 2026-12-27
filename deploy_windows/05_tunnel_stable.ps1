# =============================================================================
# 稳定隧道：获得固定不变的公网地址
# 前提：你有一个 Cloudflare 账号，且有一个域名已接入 Cloudflare（免费域名也行）。
# 本脚本只生成配置模板，登录/创建隧道需要你手动执行（涉及 Cloudflare 账号授权）。
# =============================================================================
$ErrorActionPreference = "Stop"
$ScriptDir   = Split-Path -Parent $MyInvocation.MyCommand.Path
$Cloudflared = Join-Path $ScriptDir "cloudflared.exe"

if (-not (Test-Path $Cloudflared)) {
    Write-Host "[错误] 请先运行 04_tunnel_quick.ps1 下载 cloudflared.exe" -ForegroundColor Red
    Read-Host "按回车退出"; exit 1
}

$msg = @"
====== 获得固定公网地址的步骤 ======

1) 登录 Cloudflare（会打开浏览器，选择你的域名授权）：
   & "$Cloudflared" tunnel login

2) 创建隧道（执行后记下输出的隧道 ID，一串字符）：
   & "$Cloudflared" tunnel create stock

3) 编辑本文件夹刚生成的 config.yml：
   - 把 <隧道ID>  替换成第 2 步得到的 ID
   - 把 <你的域名> 替换成你要用的地址，比如 stock.example.com

4) 给域名配 DNS 路由（自动在 Cloudflare 加一条 CNAME）：
   & "$Cloudflared" tunnel route dns stock <你的域名>

5) 启动稳定隧道：
   & "$Cloudflared" tunnel --config "$ScriptDir\config.yml" run stock

完成后访问 https://<你的域名> 即可，地址永久不变。
要让它开机自启，可再建一个任务计划，运行第 5 步那条命令。
"@
Write-Host $msg -ForegroundColor Cyan

# 生成 config.yml 模板
$config = @"
tunnel: <隧道ID>
credentials-file: $ScriptDir\<隧道ID>.json
ingress:
  - hostname: <你的域名>
    service: http://localhost:8000
  - service: http_status:404
"@
Set-Content -Path (Join-Path $ScriptDir "config.yml") -Value $config -Encoding UTF8
Write-Host "[OK] 已生成配置模板：$(Join-Path $ScriptDir 'config.yml')" -ForegroundColor Green
Read-Host "按回车退出"
