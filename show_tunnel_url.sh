#!/bin/bash
# 查看当前 T+0 ETF 公网访问地址（Cloudflare 隧道）
# 运行: bash /Users/mima4ge1/Documents/trae_projects/python/show_tunnel_url.sh
LOG="/Users/mima4ge1/Documents/trae_projects/python/.tunnel/tunnel.err.log"
PID=$(pgrep -f 'cloudflared tunnel' | head -1)
if [ -z "$PID" ]; then
  echo "隧道未运行，正在尝试启动..."
  launchctl kickstart -k "gui/$(id -u)/com.etf.tunnel" 2>/dev/null
  sleep 8
fi
URL=$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOG" 2>/dev/null | tail -1)
echo "=============================="
echo " T+0 ETF 公网地址"
echo "=============================="
if [ -n "$URL" ]; then
  echo "  地址: $URL"
  echo "  账号: etf"
  echo "  密码: wnGNNB3HkPZJv5y-"
  echo "=============================="
  echo "  iPhone/iPad 用 Safari 打开上面的地址"
  echo "  弹出窗口输入账号密码即可"
  echo "  (可添加到主屏幕像 App 一样用)"
else
  echo "  未检测到地址，请稍等几秒后重试"
fi
