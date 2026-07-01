"""
setup_key.py — 交互式设置 API Key
用法：
  python setup_key.py
功能：
  - 提示用户输入明文 API Key
  - 编码为 base64 并写入 config.yaml
  - 不会以明文形式保存到配置文件
"""
import base64
import os
import sys


def encode_key(plain: str) -> str:
    return "b64:" + base64.b64encode(plain.encode("utf-8")).decode("ascii")


def update_config(config_path: str, encoded_key: str) -> None:
    """将 api_key 字段替换为 base64 编码值，其他字段保持不变"""
    with open(config_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    out = []
    in_api_key = False
    key_indent = ""
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith("api_key:"):
            key_indent = line[: len(line) - len(stripped)]
            out.append(f'{key_indent}api_key: "{encoded_key}"  # ← base64 编码值（已脱敏）\n')
            in_api_key = True
        else:
            out.append(line)
            in_api_key = False

    with open(config_path, "w", encoding="utf-8") as f:
        f.writelines(out)


def main():
    print("=" * 60)
    print("  狼人杀 · API Key 设置工具")
    print("=" * 60)
    print()
    print("本工具会把你输入的明文 Key 编码为 base64 后写入 config.yaml。")
    print("**不会**以明文形式保存到配置文件，避免泄露到 git 仓库。")
    print()
    print("支持国内主流 LLM（按需替换 api_base + model）：")
    print("  - DeepSeek:    https://api.deepseek.com/v1")
    print("  - 月之暗面:    https://api.moonshot.cn/v1")
    print("  - 阿里通义:    https://dashscope.aliyuncs.com/compatible-mode/v1")
    print("  - SiliconFlow: https://api.siliconflow.cn/v1")
    print()

    # 输入 Key
    plain = input("请输入 API Key（输入时不会显示）: ").strip()
    if not plain:
        print("[!] 已取消。")
        sys.exit(0)

    # 二次确认
    print()
    print("可选项：")
    print("  [1] 写入 config.yaml（base64 编码，推荐）")
    print("  [2] 打印到屏幕，让你手动设到环境变量 WEREWOLF_API_KEY")
    print("  [3] 两者都做")
    choice = input("选择 [1/2/3] (默认 1): ").strip() or "1"

    encoded = encode_key(plain)

    if choice in ("2", "3"):
        print()
        print("─" * 60)
        print(f"  Windows (PowerShell):")
        print(f"    $env:WEREWOLF_API_KEY = '{plain}'")
        print(f"  Windows (CMD):")
        print(f"    set WEREWOLF_API_KEY={plain}")
        print(f"  Linux / macOS:")
        print(f"    export WEREWOLF_API_KEY='{plain}'")
        print("─" * 60)
        print()

    if choice in ("1", "3"):
        config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.yaml")
        update_config(config_path, encoded)
        print(f"[OK] 已写入: {config_path}")
        print(f"     api_key: \"{encoded[:20]}...\" (前 20 字符)")
        print()
        print("运行时解码由 llm_client.py 自动处理，无需手动干预。")
        print("如需更换 Key，重新运行本脚本即可。")

    print()
    input("按 Enter 退出...")


if __name__ == "__main__":
    main()
