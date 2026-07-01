#!/usr/bin/env bash
# ==========================================================
#   狼人杀 · 打包脚本（Linux / macOS）
# ==========================================================

set -e
cd "$(dirname "$0")"

echo "[1/4] 检查 Python 环境..."
if ! command -v python3 >/dev/null 2>&1; then
    echo "[!] 未检测到 python3，请先安装 Python 3.9+。"
    exit 1
fi

echo "[2/4] 安装依赖..."
python3 -m pip install -r requirements.txt

echo "[3/4] 清理旧产物..."
rm -rf build dist werewolf.spec

echo "[4/4] 打包中..."
python3 -m PyInstaller \
    --name werewolf \
    --console \
    --onedir \
    --noconfirm \
    --clean \
    --add-data "config.yaml:." \
    --collect-all rich \
    --collect-all httpx \
    main.py

echo ""
echo "=========================================================="
echo "  打包完成！"
echo "  产物目录：dist/werewolf/"
echo ""
echo "  分发方式："
echo "    1. 压缩 dist/werewolf/ 整个目录"
echo "    2. 用户解压后运行 ./werewolf/werewolf 即可"
echo ""
echo "  API Key 配置："
echo "    - 推荐：export WEREWOLF_API_KEY=你的key"
echo "    - 或解压后运行 python3 setup_key.py"
echo "=========================================================="
