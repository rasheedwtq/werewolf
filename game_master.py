# -*- coding: utf-8 -*-
"""
game_master.py — 游戏主持
负责昼夜流程编排、AI 行动调度、人类交互、信息展示。
"""

import random
import sys
from collections import Counter
from typing import Optional

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich import box

from game_engine import (
    GameEngine, WEREWOLF, VILLAGER, SEER, WITCH, HUNTER,
    ROLE_NAMES_CN, CAMP_GOOD, CAMP_WOLF,
)
from player_agent import PlayerAgent
from llm_client import LLMClient


EMOJI_ROLE = {
    WEREWOLF: "🐺", VILLAGER: "👤", SEER: "🔮",
    WITCH: "🧪", HUNTER: "🔫",
}


class GameMaster:
    """游戏主持者"""

    def __init__(self, config: dict):
        self.config = config
        # 不再使用 legacy_windows=True：它会走 Win32 API 且无法识别 UTF-8 代码页，
        # 导致 emoji 显示为乱码。现代终端（Win10+ / Windows Terminal / 任何 *nix）
        # 都原生支持 ANSI 转义序列，去掉这个标志即可正常显示 emoji。
        self.console = Console(force_terminal=True, soft_wrap=False)

        total = config["game"]["total_players"]
        self.human_id = random.randint(1, total)

        self.engine = GameEngine(config, self.human_id)
        self.llm = LLMClient(config)

        # AI 玩家代理（每个独立上下文）
        self.agents: dict[int, PlayerAgent] = {}
        self._init_agents()

        # 公开讨论历史
        self.public_discussion: list[dict] = []

        # 狼人夜间频道（仅狼人间共享）
        self.wolf_channel: list[str] = []

        # 轮次历史摘要（人读格式，按发生顺序累积，供 AI 推理）
        self.history: list[str] = []

    def _init_agents(self):
        for pid, player in self.engine.players.items():
            if pid == self.human_id:
                continue
            role = player.role
            teammates = []
            if role == WEREWOLF:
                teammates = [p.id for p in self.engine.players.values()
                             if p.role == WEREWOLF and p.id != pid]
            self.agents[pid] = PlayerAgent(pid, role, self.llm, teammates)

    # ── 状态提示构建 ──

    def _build_public_state_note(self) -> str:
        """构建公开游戏状态"""
        alive = self.engine.get_alive_players()
        dead = self.engine.get_dead_players()
        lines = [f"第 {self.engine.day} 天" if self.engine.day > 0 else "游戏开始"]
        lines.append(f"存活玩家编号：{alive}")
        if dead:
            # 强调出局玩家，避免 AI 分析已出局玩家的行为
            lines.append(f"⚠️ 已出局玩家（不要再分析他们的行为）：{dead}")
        return "\n".join(lines)

    def _build_player_state_note(self, player_id: int) -> str:
        """构建某个玩家的完整状态（公开 + 私密 + 轮次历史）"""
        note = self._build_public_state_note()
        role = self.engine.get_role(player_id)
        camp = self.engine.get_camp(player_id)
        note += f"\n你的身份：{ROLE_NAMES_CN[role]}（{camp}阵营）"

        # 轮次历史（按时间顺序；保留最近 history_limit 条）
        # 默认 30 条，配合 1M 上下文的模型可大幅提升 AI 推理质量
        if self.history:
            history_limit = self.config.get("game", {}).get("history_limit", 30)
            note += f"\n\n=== 历史记录（按时间顺序）===\n" + "\n".join(self.history[-history_limit:])

        if role == WEREWOLF:
            note += f"\n你的狼人同伴：{self.engine.get_wolves()} 号"
        elif role == WITCH:
            heal = "已用" if self.engine.witch_heal_used else "未用"
            poison = "已用" if self.engine.witch_poison_used else "未用"
            note += f"\n解药：{heal}，毒药：{poison}"

        return note

    # ── 显示方法 ──

    def show_title(self, text: str, style: str = "bold cyan"):
        self.console.print()
        self.console.rule(Text(text, style=style))
        self.console.print()

    def show_panel(self, title: str, content: str, style: str = "cyan"):
        self.console.print(Panel(content, title=title, border_style=style, box=box.ROUNDED))

    def show_role_card(self):
        """显示玩家的身份牌"""
        role = self.engine.get_human_role()
        emoji = EMOJI_ROLE.get(role, "❓")
        role_cn = ROLE_NAMES_CN[role]
        camp = (CAMP_WOLF if role == WEREWOLF else CAMP_GOOD)

        card = (
            f"╔══════════════════════╗\n"
            f"║                      ║\n"
            f"║    {emoji} 你的身份      ║\n"
            f"║                      ║\n"
            f"║   【{role_cn}】         ║\n"
            f"║   阵营：{camp}        ║\n"
            f"║   编号：{self.human_id} 号       ║\n"
            f"║                      ║\n"
            f"╚══════════════════════╝"
        )
        self.show_panel("🎮 游戏开始", card, "yellow")

        others = [p for p in range(1, self.config["game"]["total_players"] + 1) if p != self.human_id]
        self.console.print(f"\n👥 其他玩家编号：{others}")
        # 显示所有 AI 的 MBTI 性格（公开信息，方便人类解读 AI 行为）
        mbti_map = {pid: ag.mbti for pid, ag in self.agents.items()}
        mbti_str = "  ".join(f"{pid}号:{mbti_map.get(pid, '?')}" for pid in others)
        self.console.print(f"🎭 各玩家性格：{mbti_str}", style="dim")

    def show_player_status(self):
        table = Table(title="👥 玩家状态", box=box.SIMPLE_HEAVY)
        table.add_column("ID", style="dim", width=4)
        table.add_column("状态", width=8)
        table.add_column("说明", width=20)
        for pid in sorted(self.engine.players.keys()):
            p = self.engine.players[pid]
            status = "✅ 存活" if p.alive else "💀 出局"
            note = " ← 你" if pid == self.human_id else ""
            if not p.alive:
                note += f" ({p.role_cn})"
            table.add_row(str(pid), status, note)
        self.console.print(table)

    def show_event(self, message: str, style: str = "bold white"):
        self.console.print(f"  {message}", style=style)

    def show_speech(self, player_id: int, speech: str):
        is_human = (player_id == self.human_id)
        tag = "👤 你" if is_human else f"玩家{player_id}"
        style = "bold green" if is_human else "white"
        self.console.print(f"  {tag}：", style=style)
        self.console.print(f"    「{speech}」", style="italic")

    def show_wolf_speech(self, player_id: int, speech: str):
        """狼人发言——只对'自己'显示身份，其他狼同伴匿名"""
        is_human = (player_id == self.human_id)
        if is_human:
            self.console.print(f"  🐺 👤 你：{speech}", style="red")
        else:
            self.console.print(f"  🐺 狼同伴：{speech}", style="red")

    def _thinking(self, player_id: int = 0):
        """AI 玩家思考中的提示（不显示具体玩家编号，避免泄露身份）"""
        self.console.print(f"  🤔 思考中…", style="dim")

    @property
    def _is_human_alive(self) -> bool:
        return self.engine.is_alive(self.human_id)

    def _show_spectator_banner(self):
        """观战模式横幅（人类已被淘汰时）"""
        if not self._is_human_alive:
            self.console.print(
                "  👁  你已出局，进入观战模式——只能观看 AI 继续游戏。",
                style="bold yellow",
            )

    # ── 人类输入 ──

    def ask_input(self, prompt: str, valid_range: list = None,
                  valid_options: list = None) -> str:
        """获取人类玩家输入"""
        while True:
            print(f"\n  {prompt} ", end="", flush=True)
            try:
                inp = input().strip()
            except (EOFError, KeyboardInterrupt):
                # 游戏结束时遇到 EOF，返回空字符串而不是直接退出
                if "退出" in prompt or "按 Enter" in prompt:
                    return ""
                print("\n\n游戏结束。", flush=True)
                sys.exit(0)
            if not inp:
                # 没有校验约束时，Enter（空输入）即确认（用于"按 Enter 继续"）
                if not valid_range and not valid_options:
                    return ""
                continue
            if valid_options and inp.lower() in valid_options:
                return inp.lower()
            if valid_range:
                try:
                    val = int(inp)
                    if val in valid_range:
                        return inp
                except ValueError:
                    pass
                print(f"  有效编号：{valid_range}", flush=True)
                continue
            return inp

    def run_night_phase(self):
        """夜晚阶段：狼人 → 预言家 → 女巫 → 结算"""
        self.engine.start_new_night()
        self.show_title(f"🌙 第 {self.engine.day + 1} 夜", "bold magenta")
        self._process_wolves()
        self._process_seer()
        self._process_witch()
        self.engine.resolve_night()

    def _process_wolves(self):
        """狼人夜间行动"""
        wolves = self.engine.get_wolves()
        if not wolves:
            return

        human_is_wolf = (self.engine.get_human_role() == WEREWOLF and
                         self.engine.is_alive(self.human_id))
        ai_wolves = [w for w in wolves if w != self.human_id]

        self.show_event("🐺 狼人睁眼，讨论今晚杀谁……", "red")
        self.wolf_channel = []

        if human_is_wolf:
            self.console.print(f"  你是狼人，同伴：{ai_wolves}", style="red")
        else:
            self.show_event("（你听不到狼人在说什么）", "dim")

        # AI 狼人轮流发言
        for wid in ai_wolves:
            if not self.engine.is_alive(wid):
                continue
            agent = self.agents[wid]
            state_note = self._build_player_state_note(wid)
            state_note += "\n狼人频道历史：\n" + "\n".join(self.wolf_channel)

            self._thinking(wid)
            speech = agent.generate_wolf_discuss(
                state_note, "\n".join(self.wolf_channel),
                self.engine.get_alive_players(),
                current_night=self.engine.day + 1)
            self.wolf_channel.append(f"玩家{wid}：{speech}")
            # 狼人频道只对狼人阵营可见，非狼人玩家看不到发言内容
            if human_is_wolf:
                self.show_wolf_speech(wid, speech)

        # 人类狼人发言
        if human_is_wolf:
            self.console.print(f"\n  📢 狼人频道：", style="dim")
            for msg in self.wolf_channel[-3:]:  # 只显示最近3条
                self.console.print(f"    {msg}", style="dim")
            speech = self.ask_input("你的意见：")
            if speech:
                self.wolf_channel.append(f"玩家{self.human_id}（你）：{speech}")

        # 狼人投票
        votes = {}
        discussion = "\n".join(self.wolf_channel)

        for wid in ai_wolves:
            if not self.engine.is_alive(wid):
                continue
            agent = self.agents[wid]
            state_note = self._build_player_state_note(wid)
            self._thinking(wid)
            result = agent.generate_wolf_vote(state_note, discussion)
            vote = result.get("vote") if isinstance(result, dict) else None
            # 狼人可以投任何存活玩家（包括自己或狼同伴）——这是合法策略
            # 经典套路：多狼同投一只狼让女巫白费解药
            if vote and self.engine.is_alive(vote):
                votes[wid] = vote

        if human_is_wolf:
            # 人类狼票：可以投任何存活玩家（包括自己或狼同伴）——这是合法策略
            targets = self.engine.get_alive_players()
            if not targets:
                self.show_event("🐺 没有可击杀的目标，狼人必胜。", "red")
                return
            v = self.ask_input("你要杀谁？", valid_range=targets)
            votes[self.human_id] = int(v)

        # 统计 + 公示（解决 Bug #2：决策过程对人类不可见）
        if votes:
            # 先把每只狼的投票公示出来（仅狼人可见，模拟"私聊频道"）
            if human_is_wolf:
                self.console.print(f"\n  🐺 狼人投票：", style="bold red")
                for voter, target in sorted(votes.items()):
                    voter_name = "你" if voter == self.human_id else f"玩家{voter}"
                    self.console.print(f"    {voter_name} → 击杀 {target} 号",
                                       style="red")
                # 计票
                tally = Counter(votes.values())
                sorted_tally = sorted(tally.items(), key=lambda x: -x[1])
                tally_str = "，".join(f"{p}号({c}票)" for p, c in sorted_tally)
                self.console.print(f"    计票：{tally_str}", style="dim")
            tally = Counter(votes.values())
            max_v = max(tally.values())
            top = [p for p, c in tally.items() if c == max_v]
            target = random.choice(top)
            self.engine.set_wolf_kill(target)
            # 击杀结果只对狼人可见：女巫会在自己的环节看到，其他玩家要在黎明才公布
            if human_is_wolf:
                self.show_event(f"🐺 狼人决定击杀 {target} 号玩家", "red")
        else:
            # 没投票则随机
            non_wolves = [p for p in self.engine.get_alive_players() if p not in wolves]
            if non_wolves:
                target = random.choice(non_wolves)
                self.engine.set_wolf_kill(target)
                if human_is_wolf:
                    self.show_event(f"🐺 狼人决定击杀 {target} 号玩家", "red")
            else:
                self.show_event("🐺 狼人没有行动", "dim")

    def _process_seer(self):
        """预言家夜间行动"""
        seer = self.engine.get_seer()
        if seer is None:
            return

        alive = self.engine.get_alive_players()

        if seer == self.human_id:
            self.show_event("🔮 预言家睁眼……", "blue")
            if len(alive) <= 1:
                return
            targets = [p for p in alive if p != self.human_id]
            v = self.ask_input("你要查验谁？", valid_range=targets)
            target = int(v)
            real_role = self.engine.set_seer_check(target)
            role_cn = ROLE_NAMES_CN[real_role]
            camp = CAMP_WOLF if real_role == WEREWOLF else CAMP_GOOD
            self.show_event(f"🔮 {target} 号的身份是：【{role_cn}】（{camp}阵营）", "bold yellow")
        else:
            agent = self.agents[seer]
            state_note = self._build_player_state_note(seer)
            self._thinking(seer)
            result = agent.generate_seer_check(state_note, alive)
            target = result.get("target") if isinstance(result, dict) else None
            if target and target != seer and self.engine.is_alive(target):
                real_role = self.engine.set_seer_check(target)
                role_cn = ROLE_NAMES_CN[real_role]
                camp = CAMP_WOLF if real_role == WEREWOLF else CAMP_GOOD
                agent.record_checked_role(target, role_cn, camp)
                # 不显示具体查验信息，避免暴露预言家身份

    def _process_witch(self):
        """女巫夜间行动：解药与毒药决策解耦"""
        witch = self.engine.get_witch()
        if witch is None:
            return

        # 不显示"女巫睁眼"，避免暴露女巫身份
        dead_target = self.engine.night_kill_target
        know_who = self.engine.witch_knows_who_died

        if witch == self.human_id:
            # 解药：只有在有人被杀时才需要决策
            if not self.engine.witch_heal_used and dead_target is not None:
                info = f"{dead_target} 号" if know_who else "有人"
                self.console.print(f"\n  今晚被杀的是：{info}", style="yellow")
                use = self.ask_input("是否使用解药？(y/n)", valid_options=["y", "n", "yes", "no"])
                if use in ("y", "yes"):
                    self.engine.set_witch_heal(True)
                    self.show_event("🧪 你使用了解药！", "bold green")
            # 毒药：与狼人是否杀人解耦，即使平安夜也可使用
            if not self.engine.witch_poison_used:
                use = self.ask_input("是否使用毒药？(y/n)", valid_options=["y", "n", "yes", "no"])
                if use in ("y", "yes"):
                    alive = [p for p in self.engine.get_alive_players() if p != self.human_id]
                    if alive:
                        v = self.ask_input("毒谁？", valid_range=alive)
                        self.engine.set_witch_poison(int(v))
                        self.show_event("🧪 你使用了毒药！", "bold green")
        else:
            agent = self.agents[witch]
            state_note = self._build_player_state_note(witch)

            # 解药 - 不显示任何提示，避免暴露女巫身份
            if not self.engine.witch_heal_used and dead_target is not None:
                info = f"今晚被狼人杀死的是 {dead_target} 号玩家。" if know_who else "今晚有人被杀死了。"
                # 留药策略：1/6 概率强制留药
                import random
                if random.random() < 1 / 6:
                    pass
                else:
                    self._thinking(witch)
                    result = agent.generate_witch_heal(state_note, info)
                    action = result.get("action") if isinstance(result, dict) else "heal_no"
                    if action in ("heal_yes", "yes", "y"):
                        self.engine.set_witch_heal(True)
                        # 不显示"女巫使用了解药"，结果通过黎明死讯体现

            # 毒药 - 不显示任何提示，避免暴露女巫身份
            if not self.engine.witch_poison_used:
                alive = self.engine.get_alive_players()
                self._thinking(witch)
                result = agent.generate_witch_poison(state_note, alive)
                action = result.get("action") if isinstance(result, dict) else "skip"
                if action == "poison":
                    target = result.get("target")
                    if target and target != witch and self.engine.is_alive(target):
                        self.engine.set_witch_poison(target)
                        # 不显示"女巫毒杀了X号"，结果通过黎明死讯体现

    # ── 黎明 ──

    def run_dawn_phase(self) -> Optional[str]:
        """黎明阶段：公布死讯 + 写入历史"""
        self.show_title(f"☀️ 第 {self.engine.day} 天 黎明")
        dead = self.engine.night_dead

        if dead:
            # 公布死讯：只公布编号（标准规则：身份在游戏结束时才揭晓）
            names = "、".join(f"{d}号" for d in dead)
            self.show_event(f"💀 昨晚死亡：{names}", "bold red")
            # 写入历史（不记录角色，避免信息泄露给其他玩家）
            parts = "、".join(f"{d}号" for d in dead)
            self.history.append(f"第{self.engine.day}夜死亡：{parts}")
        else:
            self.show_event("🌅 平安夜，无人死亡", "bold green")
            self.history.append(f"第{self.engine.day}夜：平安夜")

        if self.human_id in dead:
            role_cn = self.engine.get_human_role()
            self.show_event(f"\n  😵 你被淘汰了！（{role_cn}）", "bold red")
        # 观战模式横幅：人类被淘汰时持续提示（无论第几夜被淘汰）
        self._show_spectator_banner()

        # 处理夜晚被狼杀死的猎人（被女巫毒则不能开枪）
        for d in list(dead):
            if (self.engine.get_role(d) == HUNTER
                    and self.engine.hunter_can_shoot
                    and d == self.engine.night_kill_target
                    and not self.engine.night_saved
                    and d != self.engine.night_poison_target):
                self.show_event(f"🔫 猎人 {d} 号死前可以开枪！", "bold yellow")
                if d == self.human_id:
                    self._process_human_hunter()
                else:
                    self._process_ai_hunter(d)

        return self.engine.check_winner()

    # ── 白天 ──

    def run_day_phase(self) -> Optional[str]:
        """白天阶段：讨论 + 投票"""
        self.show_title(f"💬 第 {self.engine.day} 天 白天讨论")
        self.show_player_status()
        self._show_spectator_banner()  # 已出局则提示观战

        alive = self.engine.get_alive_players()
        if not alive:
            return self.engine.check_winner()

        # ── 发言阶段 ──
        # 注意：每位玩家发言后立即追加到 public_discussion，
        # 这样后面发言的 AI 能"听到"本轮前面的发言，从而做出有针对性的反驳/附和。
        alive_list = [pid for pid in alive if pid != self.human_id or self._is_human_alive]
        total_speakers = len(alive_list)

        for idx, pid in enumerate(alive_list, 1):
            if pid == self.human_id and not self._is_human_alive:
                # 人类已出局，跳过发言
                continue
            if pid == self.human_id:
                self.console.print(f"\n  👤 轮到你发言（{idx}/{total_speakers}）：", style="bold green")
                speech = self.ask_input("你的分析：")
                if not speech:
                    speech = "我还在思考，暂时不发表意见。"
                self.show_speech(pid, speech)
            else:
                agent = self.agents[pid]
                state_note = self._build_player_state_note(pid)
                # 取最近 12 条发言（避免上下文过长），但保证本轮前面的发言一定包含
                discussion_text = "\n".join(
                    f"玩家{s['player']}：{s['text']}" for s in self.public_discussion[-12:])

                # 添加发言顺序信息
                order_info = f"\n\n【发言顺序】你是第 {idx} 个发言的（共 {total_speakers} 人）"
                if idx > 1:
                    spoken = [str(p) for p in alive_list[:idx-1]]
                    order_info += f"\n已发言：{', '.join(spoken)} 号"
                if idx < total_speakers:
                    remaining = [str(p) for p in alive_list[idx:]]
                    order_info += f"\n待发言：{', '.join(remaining)} 号"
                order_info += '\n【重要】这是唯一一轮发言机会，每人只说一次。不要说"等某人解释"或"让后面的人发言"，因为后面的人不会再有机会反驳你。直接给出你的分析和结论。'

                self._thinking()
                # 显式把 alive/dead 列表传给 LLM，agent 会在 prompt 末尾（紧贴发言指令）重复一次，
                # 防止 LLM 在长上下文里"失忆"而提议投已出局的玩家。
                speech = agent.generate_day_speech(
                    state_note + order_info, discussion_text,
                    self.engine.get_alive_players(), self.engine.get_dead_players())
                self.show_speech(pid, speech)
            # 立即追加到公开讨论，让本轮后面的玩家能"听到"刚才这条发言
            self.public_discussion.append({
                "player": pid, "text": speech, "day": self.engine.day,
            })
            self.console.print()

        # ── 投票阶段 ──
        self.ask_input("按 Enter 进入投票……")
        self.show_title(f"🗳️ 投票")

        votes = {}
        for pid in alive:
            if pid == self.human_id and not self._is_human_alive:
                # 人类已出局，跳过投票
                continue
            if pid == self.human_id:
                targets = [p for p in alive if p != self.human_id]
                v = self.ask_input("你投谁？", valid_range=targets)
                votes[self.human_id] = int(v)
                # 人类只回显一句确认（不算新一轮发言）
                self.show_speech(self.human_id, f"我投 {v} 号。")
            else:
                # 解决 Bug #4：AI 投票阶段不显示发言（避免"发言两轮"的不公平感），
                # 内部仍让 LLM 生成 vote + reason（用于私有上下文和决策可解释性），
                # 但公开只输出"投 X 号"和最终的计票公示。
                agent = self.agents[pid]
                state_note = self._build_player_state_note(pid)
                discussion_text = "\n".join(
                    f"玩家{s['player']}：{s['text']}" for s in self.public_discussion[-12:])
                self._thinking(pid)
                result = agent.generate_vote(state_note, discussion_text, alive)
                vote = result.get("vote") if isinstance(result, dict) else None
                # 排除自投（AI 不可以投自己）
                if vote and vote != pid and vote in alive:
                    votes[pid] = vote
                    # 注意：不再 show_speech 公开显示"投 X 号。{reason}"，
                    # 在最后统一公示计票。reason 仅保留在 agent.private_messages 内。

        # 计票
        # 先公示每位玩家的投票和计票（解决 Bug #4：把"投 X 号。reason"合并到最后统一展示）
        self.console.print(f"\n  📊 投票结果：", style="bold")
        for voter, target in sorted(votes.items()):
            voter_name = "你" if voter == self.human_id else f"玩家{voter}"
            self.console.print(f"    {voter_name} → {target} 号", style="white")
        if votes:
            tally = Counter(votes.values())
            sorted_tally = sorted(tally.items(), key=lambda x: -x[1])
            tally_str = "，".join(f"{p}号({c}票)" for p, c in sorted_tally)
            self.console.print(f"    计票：{tally_str}", style="dim")
        eliminated = self.engine.process_votes(votes)
        self.console.print()

        if eliminated:
            role_cn = ROLE_NAMES_CN[self.engine.get_role(eliminated)]
            self.show_event(f"🗳️ 玩家 {eliminated} 号被放逐！", "bold red")
            self.history.append(f"第{self.engine.day}天放逐：{eliminated}号")

            # 猎人出局
            if self.engine.get_role(eliminated) == HUNTER and self.engine.hunter_can_shoot:
                if eliminated == self.human_id:
                    self._process_human_hunter()
                else:
                    self._process_ai_hunter(eliminated)

            return self.engine.check_winner()
        else:
            self.show_event("🗳️ 平票！无人被放逐。", "bold yellow")
            self.history.append(f"第{self.engine.day}天：平票，无人出局")
            return None

    # ── 猎人 ──

    def _process_human_hunter(self):
        """人类猎人出局"""
        if not self.engine.hunter_can_shoot:
            return
        alive = [p for p in self.engine.get_alive_players() if p != self.human_id]
        if not alive:
            return
        self.console.print(f"\n  🔫 你是猎人！可以带走一人。", style="bold yellow")
        shoot = self.ask_input("是否开枪？(y/n)", valid_options=["y", "n", "yes", "no"])
        if shoot in ("y", "yes"):
            v = self.ask_input("带走谁？", valid_range=alive)
            target = int(v)
            self.engine.hunter_shoot(target)
            self.history.append(f"第{self.engine.day}天：{self.human_id}号开枪带走了{target}号")
            self.show_event(f"🔫 {self.human_id} 号开枪带走了 {target} 号！", "bold red")

    def _process_ai_hunter(self, hunter_id: int):
        """AI 猎人出局"""
        if not self.engine.hunter_can_shoot:
            return
        agent = self.agents.get(hunter_id)
        if not agent:
            return
        alive = [p for p in self.engine.get_alive_players() if p != hunter_id]
        if not alive:
            return
        state_note = self._build_player_state_note(hunter_id)
        self._thinking(hunter_id)
        result = agent.generate_hunter_shoot(state_note, alive)
        action = result.get("action") if isinstance(result, dict) else "no"
        if action in ("shoot", "yes", "y"):
            target = result.get("target") if isinstance(result, dict) else None
            if target and target != hunter_id and self.engine.is_alive(target):
                self.engine.hunter_shoot(target)
                self.history.append(f"第{self.engine.day}天：{hunter_id}号开枪带走了{target}号")
                self.show_event(f"🔫 {hunter_id} 号开枪带走了 {target} 号！", "bold red")

    # ── 结束 ──

    def _show_game_over(self, winner: str):
        self.show_title("🏁 游戏结束", "bold yellow")
        # 文案必须如实反映屠边规则下的真实胜利原因
        if winner == CAMP_GOOD:
            msg = "🎉 好人阵营获胜！所有 3 匹狼人都被放逐！"
        else:
            # 屠边规则：神职全部阵亡 或 平民全部阵亡
            alive_gods = sum(1 for p in self.engine.players.values()
                             if p.role in (SEER, WITCH, HUNTER) and p.alive)
            alive_villagers = sum(1 for p in self.engine.players.values()
                                  if p.role == VILLAGER and p.alive)
            if alive_gods == 0:
                reason = "全部 3 名神职（预言家、女巫、猎人）已被消灭"
            else:
                reason = "全部 3 名平民已被消灭"
            msg = f"🐺 狼人阵营获胜！{reason}！"
        self.show_panel("结果", msg, "green" if winner == CAMP_GOOD else "red")

        table = Table(title="📋 最终身份揭晓", box=box.SIMPLE_HEAVY)
        table.add_column("编号", width=6)
        table.add_column("角色", width=10)
        table.add_column("阵营", width=8)
        table.add_column("状态", width=6)
        table.add_column("玩家", width=8)
        for pid in sorted(self.engine.players.keys()):
            p = self.engine.players[pid]
            status = "💀" if not p.alive else "✅"
            who = "👤 你" if pid == self.human_id else ""
            camp = CAMP_WOLF if p.role == WEREWOLF else CAMP_GOOD
            table.add_row(str(pid), p.role_cn, camp, status, who)
        self.console.print(table)

    # ── 主循环 ──

    def start(self):
        """开始游戏主循环"""
        self.show_title("🐺 狼人杀 · 本地版", "bold cyan")
        self.console.print("  纯文字终端 | AI 扮演所有其他玩家\n", style="dim")

        self.show_role_card()
        self.ask_input("按 Enter 开始游戏……")

        while True:
            self.run_night_phase()
            winner = self.engine.check_winner()
            if winner:
                self._show_game_over(winner)
                self.ask_input("按 Enter 退出……")
                break

            self.engine.start_new_day()
            self.ask_input("按 Enter 进入黎明……")
            winner = self.run_dawn_phase()
            if winner:
                self._show_game_over(winner)
                self.ask_input("按 Enter 退出……")
                break

            self.ask_input("按 Enter 进入白天讨论……")
            winner = self.run_day_phase()
            if winner:
                self._show_game_over(winner)
                self.ask_input("按 Enter 退出……")
                break

            self.ask_input("按 Enter 进入下一夜……")
