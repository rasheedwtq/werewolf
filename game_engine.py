# -*- coding: utf-8 -*-
"""
game_engine.py — 狼人杀规则引擎
职责：角色分配、状态管理、行动校验、胜负判定。
不涉及 LLM 调用，纯规则逻辑。
"""

import random
from typing import Optional


# ── 角色常量 ──
WEREWOLF = "werewolf"
VILLAGER = "villager"
SEER = "seer"
WITCH = "witch"
HUNTER = "hunter"

ROLE_NAMES_CN = {
    WEREWOLF: "狼人",
    VILLAGER: "村民",
    SEER: "预言家",
    WITCH: "女巫",
    HUNTER: "猎人",
}

CAMP_GOOD = "好人"
CAMP_WOLF = "狼人"

ROLE_CAMP = {
    WEREWOLF: CAMP_WOLF,
    VILLAGER: CAMP_GOOD,
    SEER: CAMP_GOOD,
    WITCH: CAMP_GOOD,
    HUNTER: CAMP_GOOD,
}


class Player:
    """单个玩家数据"""

    def __init__(self, player_id: int, role: str):
        self.id = player_id
        self.role = role
        self.alive = True
        self.is_human = False

    @property
    def camp(self) -> str:
        return ROLE_CAMP[self.role]

    @property
    def role_cn(self) -> str:
        return ROLE_NAMES_CN[self.role]

    def __repr__(self):
        return f"P{self.id}({self.role_cn})"


class GameEngine:
    """游戏规则引擎"""

    def __init__(self, config: dict, human_player_id: int):
        self.config = config
        self.human_player_id = human_player_id
        self.players: dict[int, Player] = {}
        self.day = 0
        self.phase = "setup"
        self.winner: Optional[str] = None

        # 女巫状态
        self.witch_heal_used = False
        self.witch_poison_used = False
        self.witch_saved_target: Optional[int] = None
        self.witch_knows_who_died = True

        # 本轮死亡信息
        self.night_kill_target: Optional[int] = None
        self.night_poison_target: Optional[int] = None
        self.night_saved = False
        self.night_dead: list[int] = []

        # 白天放逐
        self.day_eliminated: Optional[int] = None
        self.day_eliminated_by_vote = False

        # 猎人
        self.hunter_can_shoot = True

        # 游戏日志
        self.log: list[dict] = []

        self._assign_roles()

    def _assign_roles(self):
        role_counts = self.config["game"]["roles"]
        roles = []
        for role, count in role_counts.items():
            roles.extend([role] * count)
        random.shuffle(roles)
        for pid in range(1, self.config["game"]["total_players"] + 1):
            self.players[pid] = Player(pid, roles[pid - 1])
        self.players[self.human_player_id].is_human = True

    # ── 查询 ──

    def get_alive_players(self) -> list[int]:
        return sorted([p.id for p in self.players.values() if p.alive])

    def get_dead_players(self) -> list[int]:
        return sorted([p.id for p in self.players.values() if not p.alive])

    def get_role(self, player_id: int) -> str:
        return self.players[player_id].role

    def get_role_cn(self, player_id: int) -> str:
        return self.players[player_id].role_cn

    def get_camp(self, player_id: int) -> str:
        return self.players[player_id].camp

    def is_alive(self, player_id: int) -> bool:
        return self.players[player_id].alive

    def is_human(self, player_id: int) -> bool:
        return self.players[player_id].is_human

    def get_wolves(self) -> list[int]:
        return sorted([p.id for p in self.players.values() if p.role == WEREWOLF and p.alive])

    def get_seer(self) -> Optional[int]:
        seers = [p.id for p in self.players.values() if p.role == SEER and p.alive]
        return seers[0] if seers else None

    def get_witch(self) -> Optional[int]:
        witches = [p.id for p in self.players.values() if p.role == WITCH and p.alive]
        return witches[0] if witches else None

    def get_hunter(self) -> Optional[int]:
        hunters = [p.id for p in self.players.values() if p.role == HUNTER and p.alive]
        return hunters[0] if hunters else None

    def get_human_role(self) -> str:
        return self.players[self.human_player_id].role

    # ── 夜间行动 ──

    def set_wolf_kill(self, target: int):
        """设置狼人击杀目标
        注意：狼人投票可以选任何存活玩家，包括狼同伴或自己
        （多狼同投一只狼 → 那只狼"被杀" → 骗女巫用解药，是合法策略）"""
        self.night_kill_target = target

    def set_seer_check(self, target: int) -> str:
        return self.players[target].role

    def set_witch_heal(self, use: bool):
        if use and not self.witch_heal_used:
            self.witch_heal_used = True
            self.night_saved = True
            self.witch_saved_target = self.night_kill_target

    def set_witch_poison(self, target: Optional[int]):
        if target is not None and not self.witch_poison_used:
            self.witch_poison_used = True
            self.night_poison_target = target

    def resolve_night(self) -> list[int]:
        """结算夜晚，返回实际死亡玩家列表"""
        dead = set()
        if self.night_kill_target is not None:
            if not self.night_saved:
                dead.add(self.night_kill_target)
        if self.night_poison_target is not None:
            dead.add(self.night_poison_target)
            # 女巫毒杀的人（无论是否为猎人）都不能开枪
            if self.players[self.night_poison_target].role == HUNTER:
                self.hunter_can_shoot = False
        self.night_dead = sorted(dead)
        self.eliminate_players(self.night_dead)  # 实际把玩家标记为出局
        self.log.append({
            "phase": "night", "day": self.day,
            "wolf_kill": self.night_kill_target,
            "saved": self.night_saved,
            "poison": self.night_poison_target,
            "dead": self.night_dead,
        })
        return self.night_dead

    def eliminate_players(self, player_ids: list[int]):
        for pid in player_ids:
            self.players[pid].alive = False

    # ── 白天投票 ──

    def process_votes(self, votes: dict[int, int]) -> Optional[int]:
        tally: dict[int, int] = {}
        for target in votes.values():
            if target is not None and self.is_alive(target):
                tally[target] = tally.get(target, 0) + 1
        if not tally:
            self.day_eliminated = None
            self.day_eliminated_by_vote = False
            return None
        max_votes = max(tally.values())
        candidates = [pid for pid, v in tally.items() if v == max_votes]
        if len(candidates) > 1:
            self.day_eliminated = None
            self.day_eliminated_by_vote = False
            return None
        eliminated = candidates[0]
        self.day_eliminated = eliminated
        self.day_eliminated_by_vote = True
        self.players[eliminated].alive = False
        self.log.append({
            "phase": "vote", "day": self.day,
            "votes": dict(votes), "eliminated": eliminated,
        })
        return eliminated

    # ── 猎人 ──

    def hunter_shoot(self, target: int):
        if not self.hunter_can_shoot:
            return
        self.players[target].alive = False
        self.log.append({
            "phase": "hunter_shot", "day": self.day,
            "target": target,
        })

    # ── 胜负判定 ──
    # 手游通用屠边规则：
    #   好人胜利：放逐全部 3 匹狼人
    #   狼人胜利（二选一）：杀光全部 3 个神职；或杀光全部 3 个平民
    #   神职或平民任一边全军覆没，狼人直接赢，不用杀光所有人
    def check_winner(self) -> Optional[str]:
        alive_wolves = sum(1 for p in self.players.values() if p.role == WEREWOLF and p.alive)
        alive_gods = sum(1 for p in self.players.values()
                         if p.role in (SEER, WITCH, HUNTER) and p.alive)
        alive_villagers = sum(1 for p in self.players.values()
                              if p.role == VILLAGER and p.alive)

        # 好人胜利：所有狼人都被放逐
        if alive_wolves == 0:
            self.winner = CAMP_GOOD
            return CAMP_GOOD

        # 狼人胜利：神职全部阵亡 或 平民全部阵亡（屠边）
        if alive_gods == 0 or alive_villagers == 0:
            self.winner = CAMP_WOLF
            return CAMP_WOLF

        return None

    # ── 状态重置 ──

    def start_new_day(self):
        self.day += 1
        self.phase = "dawn"
        self.day_eliminated = None
        self.day_eliminated_by_vote = False

    def start_new_night(self):
        self.phase = "night"
        self.night_kill_target = None
        self.night_poison_target = None
        self.night_saved = False
        self.night_dead = []
        self.witch_knows_who_died = True  # 女巫每晚都知道被谁杀
