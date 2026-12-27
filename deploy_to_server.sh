#!/bin/bash
# =============================================================================
# 一键部署股票行情站点到云服务器（Ubuntu / Debian）
#
# 用法：
#   1. 填好下面 5 个变量（服务器信息 + 公网访问密码）
#   2. 在本机项目根目录执行：bash deploy_to_server.sh
#   3. 按提示输入服务器 SSH 密码（或提前配好 ssh 免密）
#
# 前提：服务器是 Ubuntu/Debian，且本机已能 ssh 登录。
# 部署后访问：http://<SERVER_HOST>:8000  （浏览器会弹框输入 AUTH 账号密码）
# =============================================================================
set -euo pipefail

# ====== 请填写以下变量 ======
SERVER_HOST=""            # 服务器公网 IP，例如 123.45.67.89
SERVER_USER="root"        # SSH 登录用户
REMOTE_DIR="/opt/stock-quote"   # 服务器上的部署目录
AUTH_USERNAME=""          # 公网访问用户名（留空则不启用认证，不建议公网裸奔）
AUTH_PASSWORD=""          # 公网访问密码
# ============================

# 本机项目根目录（脚本所在目录）
LOCAL_DIR="$(cd "$(dirname "$0")" && pwd)"

if [[ -z "$SERVER_HOST" || -z "$AUTH_USERNAME" || -z "$AUTH_PASSWORD" ]]; then
  echo "❌ 请先编辑脚本顶部的 SERVER_HOST / AUTH_USERNAME / AUTH_PASSWORD"
  exit 1
fi

SSH_TARGET="${SERVER_USER}@${SERVER_HOST}"
echo "==> 目标服务器：${SSH_TARGET}"
echo "==> 部署目录：${REMOTE_DIR}"
echo "==> 公网访问账号：${AUTH_USERNAME}"
read -p "确认开始部署？(y/N) " confirm
[[ "$confirm" =~ ^[Yy]$ ]] || { echo "已取消"; exit 0; }

echo
echo "==> [1/4] 同步代码到服务器（rsync）..."
rsync -avz --delete \
  --exclude 'venv' \
  --exclude '__pycache__' \
  --exclude '.git' \
  --exclude 'poc_static' \
  --exclude 'stock_tracker.xlsx' \
  --exclude '*.pyc' \
  "${LOCAL_DIR}/" "${SSH_TARGET}:${REMOTE_DIR}/"

echo
echo "==> [2/4] 安装系统依赖（python3 / venv）..."
ssh "$SSH_TARGET" "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq python3 python3-venv python3-pip >/dev/null 2>&1 || true"

echo
echo "==> [3/4] 创建虚拟环境并安装 Python 依赖..."
ssh "$SSH_TARGET" "cd '${REMOTE_DIR}' && python3 -m venv venv && ./venv/bin/pip install --quiet --upgrade pip && ./venv/bin/pip install --quiet -r requirements.txt"

echo
echo "==> [4/4] 配置 systemd 服务并启动（开机自启）..."
ssh "$SSH_TARGET" "cat > /etc/systemd/system/stock-quote.service <<'UNIT'
[Unit]
Description=Stock Quote FastAPI Service
After=network.target

[Service]
Type=simple
WorkingDirectory=${REMOTE_DIR}/backend
Environment=AUTH_USERNAME=${AUTH_USERNAME}
Environment=AUTH_PASSWORD=${AUTH_PASSWORD}
ExecStart=${REMOTE_DIR}/venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload && systemctl enable --now stock-quote"

# 放行防火墙（ufw 存在才执行）
ssh "$SSH_TARGET" "command -v ufw >/dev/null 2>&1 && ufw allow 8000/tcp || true"

echo
echo "==> 等待服务启动并探测健康..."
sleep 4
ssh "$SSH_TARGET" "systemctl is-active stock-quote && curl -s --max-time 5 http://127.0.0.1:8000/health"

echo
echo "✅ 部署完成！"
echo "   公网访问地址：http://${SERVER_HOST}:8000"
echo "   浏览器会弹框，输入账号：${AUTH_USERNAME}  /  密码：${AUTH_PASSWORD}"
echo
echo "   常用远程命令："
echo "     查看状态： ssh ${SSH_TARGET} 'systemctl status stock-quote'"
echo "     查看日志： ssh ${SSH_TARGET} 'journalctl -u stock-quote -f'"
echo "     重启服务： ssh ${SSH_TARGET} 'systemctl restart stock-quote'"
