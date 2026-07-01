# -*- coding: utf-8 -*-
"""
auto_play.py — 模拟人类玩家自动跑 N 局狼人杀

策略：
- monkey-patch GameMaster.ask_input 拦截 prompt 与应答
- 智能应答：基于 prompt 文本判断（"杀谁" "查验" "投谁" "解药" "毒药" "开枪"）
- 所有 stdout 写到独立日志
- 记录所有 [prompt, answer] 供后期分析
"""

import builtins
import os
import random
import re
import sys
import time
from io import StringIO
from collections import defaultdict, Counter

# ── 配置 ──
N_GAMES = 10
LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "auto_play_logs")
os.makedirs(LOG_DIR, exist_ok=True)


STATE = {
    "game_idx": 0,
    "human_id": None,
    "human_role": None,
    "alive": [],
    "dead": [],
    "wolf_teammates": [],
    "day": 0,
    "log_file": None,
    "log_fh": None,
    "real_stdout": None,
    "real_stderr": None,
    "all_prompts": [],          # [(prompt, answer), ...]
    "input_calls": 0,           # 统计总输入次数
    "crash_history": [],        # 异常列表
    "winner": None,
    "days_played": 0,
}


class _TeeWriter:
    def __init__(self, real, log_fh):
        self.real = real
        self.log_fh = log_fh

    def write(self, s):
        try:
            self.real.write(s)
        except Exception:
            pass
        try:
            self.log_fh.write(s)
            self.log_fh.flush()
        except Exception:
            pass
        return len(s)

    def flush(self):
        try:
            self.real.flush()
        except Exception:
            pass


def _patch_io():
    STATE["real_stdout"] = sys.stdout
    STATE["real_stderr"] = sys.stderr
    STATE["log_fh"] = open(STATE["log_file"], "w", encoding="utf-8")
    sys.stdout = _TeeWriter(STATE["real_stdout"], STATE["log_fh"])
    sys.stderr = _TeeWriter(STATE["real_stderr"], STATE["log_fh"])


def _unpatch_io():
    if STATE.get("log_fh"):
        STATE["log_fh"].close()
    sys.stdout = STATE["real_stdout"]
    sys.stderr = STATE["real_stderr"]


# ── 智能应答 ──
def _answer(prompt: str) -> str:
    s = (prompt or "").strip()

    # 1) 按 Enter 类
    if "按 Enter" in s or "按回车" in s or "press enter" in s.lower() or "回车继续" in s:
        return ""

    # 2) 修改/退出 配置菜单
    if "请选择" in s and ("Enter" in s or "m" in s or "q" in s):
        return ""

    # 3) y/n 类
    if re.search(r"\(y/n\)|\[y/n\]|yes/no", s, re.IGNORECASE) or "是否" in s or "要不要" in s:
        if "解药" in s or "救" in s:
            # 女巫解药：50% 救（避免每局都救）
            return random.choice(["y", "n"])
        if "毒" in s:
            return "n"  # 默认不用毒（保守）
        if "开枪" in s or "枪" in s:
            return "y"  # 猎人能开则开
        if "修改" in s:
            return ""
        return "n"

    # 4) 数字选择类
    alive = list(STATE["alive"])
    human = STATE["human_id"]

    # 验人
    if "查验" in s or "查" in s:
        cands = [p for p in alive if p != human]
        return str(random.choice(cands)) if cands else "1"

    # 杀/投/带/毒
    if "杀" in s or "投" in s or "带走" in s or "毒" in s or "放逐" in s:
        cands = [p for p in alive if p != human]
        if not cands:
            return str(alive[0]) if alive else "1"
        # 狼人杀：杀小编号
        if STATE["human_role"] == "werewolf" and "杀" in s:
            return str(sorted(cands)[0])
        # 白天投票：随机
        return str(random.choice(cands))

    # 5) 自由发言
    if "分析" in s or "意见" in s or "发言" in s or "说吧" in s:
        phrases = [
            "我听了一圈，没什么头绪，先观察。",
            "感觉场上信息太少，建议大家保留意见。",
            "我觉得还是要看后面的人怎么分析。",
            "从投票来看，局势还不太明朗。",
            "我倾向于相信直觉，但还需要更多证据。",
        ]
        return random.choice(phrases)

    # 6) 兜底：空
    return ""


def _patch_ask_input():
    """monkey-patch GameMaster.ask_input：把 ask_input 的 prompt 也路由给我们"""
    from game_master import GameMaster
    orig = GameMaster.ask_input

    def new_ask_input(self, prompt, valid_range=None, valid_options=None):
        # 实时同步存活/出局状态，防止阵亡玩家仍被当作有效目标
        STATE["alive"] = self.engine.get_alive_players()
        STATE["dead"] = self.engine.get_dead_players()
        # 用我们的策略回答
        ans = _answer(prompt)
        # 校验
        if valid_options is not None:
            if ans.lower() in [o.lower() for o in valid_options]:
                STATE["all_prompts"].append((prompt, ans))
                STATE["input_calls"] += 1
                return ans
            else:
                # 强制给一个合法值
                ans = valid_options[0]
                STATE["all_prompts"].append((prompt, ans, "[forced]"))
                STATE["input_calls"] += 1
                return ans
        if valid_range is not None:
            try:
                v = int(ans)
                if v in valid_range:
                    STATE["all_prompts"].append((prompt, ans))
                    STATE["input_calls"] += 1
                    return ans
            except Exception:
                pass
            # 强制给一个合法值
            ans = str(valid_range[0])
            STATE["all_prompts"].append((prompt, ans, "[forced]"))
            STATE["input_calls"] += 1
            return ans
        # 自由输入
        STATE["all_prompts"].append((prompt, ans))
        STATE["input_calls"] += 1
        return ans

    GameMaster.ask_input = new_ask_input


def _attach_monitors():
    """monkey-patch 关键方法，跟踪 alive/dead/role/phase 到 STATE"""
    from game_master import GameMaster
    orig_init = GameMaster.__init__

    def new_init(self, config):
        orig_init(self, config)
        STATE["human_id"] = self.human_id
        STATE["human_role"] = self.engine.get_human_role()
        STATE["alive"] = self.engine.get_alive_players()
        STATE["dead"] = self.engine.get_dead_players()
        STATE["wolf_teammates"] = (
            self.engine.get_wolves() if STATE["human_role"] == "werewolf" else []
        )
        STATE["day"] = self.engine.day

    GameMaster.__init__ = new_init

    orig_show = GameMaster.show_speech
    speech_log = []

    def new_show_speech(self, player_id, speech):
        # 记录公开发言
        if player_id != self.human_id:
            speech_log.append({"day": self.engine.day, "pid": player_id, "text": speech})
        return orig_show(self, player_id, speech)

    GameMaster.show_speech = new_show_speech
    STATE["speech_log"] = speech_log


def run_one_game(idx: int) -> dict:
    STATE["game_idx"] = idx
    STATE["log_file"] = os.path.join(LOG_DIR, f"game_{idx:02d}.log")
    STATE["all_prompts"] = []
    STATE["input_calls"] = 0
    STATE["crash_history"] = []

    _patch_io()

    print(f"\n\n========== GAME {idx:02d} START ==========\n", flush=True)

    summary = {
        "idx": idx,
        "error": None,
        "winner": None,
        "days": 0,
        "human_role": None,
        "human_id": None,
        "input_calls": 0,
    }

    try:
        from game_master import GameMaster
        from game_engine import CAMP_GOOD, CAMP_WOLF
        import yaml

        cfg_path = os.path.join(os.path.dirname(__file__), "config.yaml")
        with open(cfg_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
        gm = GameMaster(cfg)
        STATE["human_id"] = gm.human_id
        STATE["human_role"] = gm.engine.get_human_role()
        STATE["alive"] = gm.engine.get_alive_players()
        STATE["dead"] = gm.engine.get_dead_players()
        STATE["wolf_teammates"] = (
            gm.engine.get_wolves() if STATE["human_role"] == "werewolf" else []
        )

        summary["human_role"] = STATE["human_role"]
        summary["human_id"] = STATE["human_id"]

        # 在每局前同步 alive / dead 的回调（通过 attach_monitors 已完成）
        try:
            gm.start()
        except SystemExit:
            pass
        except Exception as e:
            summary["error"] = f"{type(e).__name__}: {e}"
            import traceback
            tb = traceback.format_exc()
            STATE["crash_history"].append(tb)
            print(f"\n[!] GAME {idx} CRASH: {e}\n{tb}\n", flush=True)

        summary["days"] = gm.engine.day
        summary["winner"] = gm.engine.winner
        summary["human_alive_end"] = gm.engine.is_alive(gm.human_id)
        summary["input_calls"] = STATE["input_calls"]
        summary["all_prompts"] = list(STATE["all_prompts"])

        # 把所有 prompt 写到日志
        print("\n--- [INPUT TRACE] ---", flush=True)
        for p in STATE["all_prompts"]:
            if len(p) == 2:
                print(f"  Q: {p[0]!r:60s} | A: {p[1]!r}", flush=True)
            else:
                print(f"  Q: {p[0]!r:60s} | A: {p[1]!r} {p[2]}", flush=True)

    except SystemExit:
        pass
    except Exception as e:
        summary["error"] = f"OUTER {type(e).__name__}: {e}"
        import traceback
        traceback.print_exc()
    finally:
        print(f"\n========== GAME {idx:02d} END ==========", flush=True)
        print(f"[SUMMARY] {summary}\n", flush=True)
        _unpatch_io()

    return summary


def main():
    _attach_monitors()
    _patch_ask_input()

    results = []
    for i in range(1, N_GAMES + 1):
        print(f"\n>>> Starting game {i}/{N_GAMES} ...", flush=True)
        s = run_one_game(i)
        results.append(s)
        print(f">>> Game {i} done. Winner={s.get('winner')} Days={s.get('days')}", flush=True)
        time.sleep(0.3)

    print("\n\n========== ALL GAMES SUMMARY ==========")
    for s in results:
        print(s)
    print("\nLogs in:", LOG_DIR)


if __name__ == "__main__":
    main()
