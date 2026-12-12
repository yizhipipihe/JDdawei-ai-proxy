#!/usr/bin/env bash
# 京东 AI 医生 · 本地反代 —— macOS / Linux 启动脚本
set -u
cd "$(dirname "$0")" || exit 1

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  echo "[x] 未找到 python3，请先安装 Python 3.8+"
  exit 1
fi

echo "=========================================================="
echo "  京东 AI 医生  /  本地反代"
echo "=========================================================="
echo

echo "[1/2] 检查京东登录态 ..."
echo
if ! "$PY" autologin.py; then
  echo
  echo "[x] 登录态获取失败。"
  echo "    可到 http://127.0.0.1:8899/admin 手动粘贴 Cookie"
  exit 1
fi

echo
echo "[2/2] 启动服务 ..."
URL="http://127.0.0.1:8899/chat"

(
  sleep 2
  if command -v open >/dev/null 2>&1; then
    open "$URL"
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$URL" >/dev/null 2>&1
  else
    echo "请手动打开：$URL"
  fi
) &

echo
echo "=========================================================="
echo " 就绪"
echo "   聊天页      $URL"
echo "   京东页面    http://127.0.0.1:8899/"
echo "   配置页      http://127.0.0.1:8899/admin"
echo "   OpenAI      http://127.0.0.1:8899/v1/chat/completions"
echo "   Anthropic   http://127.0.0.1:8899/v1/messages"
echo
echo " 按 Ctrl+C 停止服务"
echo "=========================================================="
echo

exec "$PY" jd_doctor_proxy.py
