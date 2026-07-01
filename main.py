"""
main.py — 狼人杀 · 本地单机版入口
"""
import base64
import os
import sys
import io

# 强制使用 UTF-8 编码（解决 Windows 中文系统 GBK 编码问题）
if sys.platform == 'win32':
    # 设置 Python 强制 UTF-8 模式（PEP 540）
    os.environ['PYTHONUTF8'] = '1'
    # 设置 IO 编码
    sys.stdin = io.TextIOWrapper(sys.stdin.buffer, encoding='utf-8')
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')


# ── 自愈：清理所有文本文件的 UTF-8 BOM ──
# Trae / VSCode 等 IDE 保存 UTF-8 文件时会自动添加 BOM (\xef\xbb\xbf)，
# 这会导致：
#   - Python 解析时抛 SyntaxError: invalid non-printable character U+FEFF
#   - cmd 读取 .bat 时把第一行当命令执行（"不是内部或外部命令"）
#   - pip 解析 requirements.txt 时报 Invalid requirement: '\ufeffpyyaml'
# 这里在 import 任何模块前先清理一遍，让程序自愈。
_BOM_EXTS = (".py", ".bat", ".yaml", ".yml", ".txt", ".cfg", ".toml", ".md", ".spec")


def _strip_bom_from_all():
    _HERE = os.path.dirname(os.path.abspath(__file__))
    for _name in os.listdir(_HERE):
        if not _name.endswith(_BOM_EXTS):
            continue
        _p = os.path.join(_HERE, _name)
        try:
            with open(_p, "rb") as _f:
                _data = _f.read()
        except Exception:
            continue
        _n = 0
        while _data.startswith(b"\xef\xbb\xbf"):
            _data = _data[3:]
            _n += 1
        if _n:
            try:
                with open(_p, "wb") as _f:
                    _f.write(_data)
                # 静默清理；下次启动不会再加 BOM（除非 IDE 再次添加）
            except Exception:
                pass


_strip_bom_from_all()


# Windows 下 cmd / PowerShell 默认 GBK 编码，无法显示 emoji。
# 打包后的绿色包需要直接在 cmd 中双击运行，这里强制切到 UTF-8。
def _ensure_utf8_console():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except Exception:
            pass
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass


_ensure_utf8_console()


import yaml  # noqa: E402


# ── YAML 强制引号支持 ──
# `api_key` 的 base64 编码值形如 `b64:xxxxx`，中间的冒号会被 yaml 解析器
# 误判为 mapping（key:value），导致 ScannerError。这里用标记类强制双引号输出。
class _YamlQuoted(str):
    """标记类：让 yaml.dump 强制对此字符串使用双引号风格。"""


_yaml_dumper = yaml.SafeDumper
_yaml_dumper.add_representer(
    _YamlQuoted,
    lambda dumper, data: dumper.represent_scalar(
        "tag:yaml.org,2002:str", str(data), style='"'
    ),
)


# ── 国内常用 LLM 快捷选项 ──
LLM_PRESETS = [
    ("DeepSeek",        "https://api.deepseek.com/v1",                            "deepseek-chat"),
    ("月之暗面 Moonshot", "https://api.moonshot.cn/v1",                            "moonshot-v1-8k"),
    ("阿里通义 Qwen",    "https://dashscope.aliyuncs.com/compatible-mode/v1",     "qwen-plus"),
    ("SiliconFlow",     "https://api.siliconflow.cn/v1",                          "Qwen/Qwen2.5-7B-Instruct"),
    ("智谱 GLM",        "https://open.bigmodel.cn/api/paas/v4",                   "glm-4-flash"),
    ("自定义 Custom",   None,                                                    None),
]


def _resolve_api_key(raw: str) -> str:
    """与 llm_client 中的解析逻辑保持一致"""
    env_key = os.environ.get("WEREWOLF_API_KEY", "").strip()
    if env_key:
        return env_key
    raw = (raw or "").strip()
    if raw.startswith("b64:"):
        try:
            return base64.b64decode(raw[4:].strip(), validate=True).decode("utf-8")
        except Exception:
            return ""
    return raw


def _save_config(path: str, llm_cfg: dict) -> None:
    """把 llm 配置写回 yaml（保留其他字段：game 等）

    关键：api_key 值形如 `b64:xxxxx` 含冒号，必须用双引号包裹，
    否则 yaml.dump 输出 `api_key: b64:xxxxx` 会在下次 yaml.safe_load 时报 ScannerError。
    history_limit 实际是 game 段的配置（game_master 读 self.config["game"]["history_limit"]），
    如果用户在 llm 段临时传入了 history_limit，这里把它移到 game 段。
    """
    with open(path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    cfg["llm"] = dict(llm_cfg)
    if cfg["llm"].get("api_key"):
        cfg["llm"]["api_key"] = _YamlQuoted(cfg["llm"]["api_key"])
    if "history_limit" in cfg["llm"]:
        cfg.setdefault("game", {})
        cfg["game"]["history_limit"] = cfg["llm"].pop("history_limit")
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(
            cfg, f, Dumper=_yaml_dumper,
            allow_unicode=True, sort_keys=False, default_flow_style=False,
        )


def _migrate_unquoted_b64_key(path: str) -> bool:
    """迁移修复：旧版 config.yaml 中 api_key 是 `b64:xxxx` 无引号，会被 yaml 解析失败。
    自动给这类值加双引号，使其可被正常解析。
    """
    import re
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
    except Exception:
        return False
    new_content, n = re.subn(
        r'^(?P<indent>[ \t]*api_key:[ \t]*)(?P<val>b64:[A-Za-z0-9+/=]+)(?P<tail>[ \t]*(?:#.*)?$)',
        lambda m: f'{m.group("indent")}"{m.group("val")}"{m.group("tail")}',
        content,
        flags=re.MULTILINE,
    )
    if n == 0:
        return False
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(new_content)
        return True
    except Exception:
        return False


def _normalize_api_key_quotes(path: str) -> bool:
    """主动标准化：无论是否抛错，都把无引号的 api_key 改成带引号。

    解决：宽松 PyYAML 不抛错时，_migrate_unquoted_b64_key 不会触发，
    文件永远带病。在每次 load_config 末尾调用，确保文件始终是"健壮格式"。
    """
    return _migrate_unquoted_b64_key(path)


def _encode_key(plain: str) -> str:
    return "b64:" + base64.b64encode(plain.encode("utf-8")).decode("ascii")


def _select_preset() -> tuple[str, str, str]:
    """让用户从预设里选一个，得到 (provider_name, api_base, model)"""
    print()
    print("  ── 请选择 LLM 服务商 ──")
    for i, (name, _, _) in enumerate(LLM_PRESETS, 1):
        marker = "（自定义，自行填入地址/模型）" if name.startswith("自定义") else ""
        print(f"    [{i}] {name} {marker}")
    print()
    while True:
        choice = input(f"  选择 [1-{len(LLM_PRESETS)}] (默认 1): ").strip() or "1"
        if choice.isdigit() and 1 <= int(choice) <= len(LLM_PRESETS):
            break
        print(f"  [!] 请输入 1-{len(LLM_PRESETS)} 之间的数字")
    name, base, model = LLM_PRESETS[int(choice) - 1]
    if name.startswith("自定义"):
        print()
        print("  ── 自定义配置 ──")
        print("  国内常用：")
        print("    DeepSeek:    https://api.deepseek.com/v1")
        print("    月之暗面:    https://api.moonshot.cn/v1")
        print("    阿里通义:    https://dashscope.aliyuncs.com/compatible-mode/v1")
        print("    SiliconFlow: https://api.siliconflow.cn/v1")
        print()
        base = input("  API Base URL: ").strip()
        model = input("  模型名 (model): ").strip()
    return name, base, model


def _interactive_setup(llm_cfg: dict, game_cfg: dict, mode: str) -> tuple[dict, dict]:
    """
    交互式配置 LLM。
    mode: "full"   - 强制让用户输入全部（首次启动 / 无 key 时）
          "modify" - 已存在 key 时让用户选择是否修改
    返回更新后的 (llm_cfg, game_cfg)
    """
    print()
    print("=" * 64)
    if mode == "full":
        print("  首次启动 · LLM 配置向导")
    else:
        print("  LLM 配置 · 修改模式")
    print("=" * 64)
    print()
    if mode == "modify":
        cur_base = llm_cfg.get("api_base", "")
        cur_model = llm_cfg.get("model", "")
        print(f"  当前 API Base : {cur_base}")
        print(f"  当前 Model    : {cur_model}")
        print("  API Key       : （已配置，明文不会显示）")
        print()
        print("  ── 操作选项 ──")
        print("    [Enter] 继续使用当前配置启动游戏（默认）")
        print("    [m]     修改 API Base / Model / Key")
        print("    [q]     退出")
        print()
        op = input("  请选择 [Enter/m/q]: ").strip().lower()
        if op in ("q", "quit", "exit"):
            print("  已退出。")
            try:
                input("\n  按 Enter 关闭窗口……")
            except (EOFError, KeyboardInterrupt):
                pass
            sys.exit(0)
        if op not in ("m", "modify", "修改"):
            return llm_cfg, game_cfg

    # 进入完整配置流程
    name, base, model = _select_preset()
    print()
    print(f"  已选择：{name}")
    print(f"  API Base : {base}")
    print(f"  Model    : {model}")
    print()
    print("  现在请输入 API Key（输入时不会显示，回车确认）：")
    key = input("  API Key: ").strip()
    if not key:
        print("  [!] API Key 不能为空，已退出。")
        try:
            input("\n  按 Enter 关闭窗口……")
        except (EOFError, KeyboardInterrupt):
            pass
        sys.exit(1)

    # 编码并保存
    encoded = _encode_key(key)
    new_llm = dict(llm_cfg)
    new_llm["api_base"] = base
    new_llm["model"] = model
    new_llm["api_key"] = encoded
    new_llm.setdefault("provider", "openai-compatible")
    new_llm.setdefault("temperature", 0.8)
    new_llm.setdefault("max_tokens", 1024)
    new_llm.setdefault("timeout", 30)
    new_llm.setdefault("max_retries", 3)

    new_game = dict(game_cfg)

    # 询问 max_tokens 和 history_limit
    print()
    print("  ── 高级参数（可回车跳过用默认值） ──")
    print("  max_tokens = 单次回复的 token 上限（注意：不是上下文窗口！）。")
    print("             短发言 1024 够用；长分析/复盘建议 2048-4096。")
    print("             设为 0 = 不限制（让模型用完剩余上下文）。")
    cur_mt = new_llm.get("max_tokens", 1024)
    s = input(f"  max_tokens [{cur_mt}]: ").strip()
    if s:
        try:
            new_llm["max_tokens"] = int(s)
        except ValueError:
            print(f"  [!] 无效输入，保持 {cur_mt}")

    print()
    print("  history_limit = 注入到 prompt 的历史条数。")
    print("                 模型上下文大（128K/1M）可调高（30-100），")
    print("                 短上下文（8K）请调小（8-15）避免爆。")
    cur_hl = new_game.get("history_limit", 30)
    s = input(f"  history_limit [{cur_hl}]: ").strip()
    if s:
        try:
            new_game["history_limit"] = int(s)
        except ValueError:
            print(f"  [!] 无效输入，保持 {cur_hl}")

    print()
    print(f"  [OK] API Key 已 base64 编码并准备写入 config.yaml")
    print(f"       编码前缀：{encoded[:10]}...（共 {len(encoded)} 字符）")
    return new_llm, new_game


def load_config(path: str) -> dict:
    if not os.path.exists(path):
        print(f"[!] 配置文件不存在：{path}")
        print("    请把 config.yaml 放到程序同目录。")
        try:
            input("\n  按 Enter 关闭窗口……")
        except (EOFError, KeyboardInterrupt):
            pass
        sys.exit(1)

    try:
        return _load_config_inner(path)
    finally:
        # ── finally 保证：无论用户选 q 退出、改完配置继续、还是异常退出 ──
        #    都主动把 api_key 标准化为带引号格式（兼容不同 PyYAML 严格度）
        try:
            if _normalize_api_key_quotes(path):
                print("[i] 主动标准化：api_key 已加引号（兼容所有 PyYAML 版本）")
        except Exception:
            pass


def _load_config_inner(path: str) -> dict:
    # ── 加载配置：若解析失败，尝试自动迁移修复旧版无引号的 b64:key ──
    try:
        with open(path, "r", encoding="utf-8") as f:
            config = yaml.safe_load(f) or {}
    except yaml.YAMLError as e:
        if _migrate_unquoted_b64_key(path):
            print(f"[!] 检测到旧版未加引号的 api_key，已自动修复。")
            with open(path, "r", encoding="utf-8") as f:
                config = yaml.safe_load(f) or {}
        else:
            print(f"[!] config.yaml 解析失败：{e}")
            print("    请检查文件格式或重新运行 setup_key.py。")
            try:
                input("\n  按 Enter 关闭窗口……")
            except (EOFError, KeyboardInterrupt):
                pass
            sys.exit(1)

    llm_cfg = config.get("llm", {}) or {}
    game_cfg = config.get("game", {}) or {}
    raw_key = llm_cfg.get("api_key", "") or ""
    actual_key = _resolve_api_key(raw_key)

    if not actual_key:
        # ── 无 key 模式：强制走配置向导 ──
        new_llm, new_game = _interactive_setup(llm_cfg, game_cfg, mode="full")
        os.environ.pop("WEREWOLF_API_KEY", None)
        new_llm_for_runtime = dict(new_llm)
        new_llm_for_runtime["api_key"] = base64.b64decode(
            new_llm["api_key"][4:].strip(), validate=True
        ).decode("utf-8")
        try:
            _save_config(path, new_llm)
            # 单独把 game 段（history_limit）也写入（_save_config 只写 llm）
            with open(path, "r", encoding="utf-8") as f:
                cfg2 = yaml.safe_load(f) or {}
            cfg2["game"] = new_game
            with open(path, "w", encoding="utf-8") as f:
                yaml.dump(cfg2, f, Dumper=_yaml_dumper, allow_unicode=True,
                          sort_keys=False, default_flow_style=False)
            print(f"  [OK] 配置已保存：{path}")
        except Exception as e:
            print(f"  [!] 配置保存失败（仅本次生效）：{e}")
        config["llm"] = new_llm_for_runtime
        config["game"] = new_game
        print()
        input("  按 Enter 开始游戏……")
    else:
        # ── 有 key 模式：让用户选择是否修改 ──
        new_llm, new_game = _interactive_setup(llm_cfg, game_cfg, mode="modify")
        if new_llm is not llm_cfg:
            # 用户修改了配置 → 写回磁盘
            os.environ.pop("WEREWOLF_API_KEY", None)
            new_llm_for_runtime = dict(new_llm)
            new_llm_for_runtime["api_key"] = base64.b64decode(
                new_llm["api_key"][4:].strip(), validate=True
            ).decode("utf-8")
            try:
                _save_config(path, new_llm)
                with open(path, "r", encoding="utf-8") as f:
                    cfg2 = yaml.safe_load(f) or {}
                cfg2["game"] = new_game
                with open(path, "w", encoding="utf-8") as f:
                    yaml.dump(cfg2, f, Dumper=_yaml_dumper, allow_unicode=True,
                              sort_keys=False, default_flow_style=False)
                print(f"  [OK] 配置已更新：{path}")
            except Exception as e:
                print(f"  [!] 配置保存失败（仅本次生效）：{e}")
            config["llm"] = new_llm_for_runtime
            config["game"] = new_game

    return config


def main():
    config_dir = os.path.dirname(os.path.abspath(__file__))
    config_path = os.path.join(config_dir, "config.yaml")
    config = load_config(config_path)
    try:
        from game_master import GameMaster
        gm = GameMaster(config)
        gm.start()
    except Exception as e:
        print(f"\n  [!] 游戏异常退出：{e}")
    # 无论正常结束还是异常，都等待用户按 Enter（防止 exe 窗口立即关闭）
    try:
        input("\n  按 Enter 退出……")
    except (EOFError, KeyboardInterrupt):
        pass


if __name__ == "__main__":
    main()
