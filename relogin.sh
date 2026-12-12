#!/usr/bin/env bash
# 强制重新扫码获取京东登录态（macOS / Linux）
set -u
cd "$(dirname "$0")" || exit 1

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  echo "[x] 未找到 python3"
  exit 1
fi

echo "=========================================================="
echo "  强制刷新京东登录态"
echo "  将打开浏览器，请扫码登录"
echo "=========================================================="
echo

if "$PY" autologin.py --force; then
  echo
  echo "[ok] 登录态已更新，重启服务后生效"
else
  echo
  echo "[x] 失败。也可到 http://127.0.0.1:8899/admin 手动粘贴 Cookie"
  exit 1
fi
