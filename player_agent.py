# -*- coding: utf-8 -*-
"""
player_agent.py — AI 玩家代理
每个 AI 玩家有完全独立的对话上下文（角色专属提示 + 私有历史）。
每轮行动单独调用大模型，绝不共享上下文。
"""

import logging
import os
import random
import re
from pathlib import Path
from typing import Optional

from llm_client import LLMClient, LLMError
from game_engine import (
    WEREWOLF, VILLAGER, SEER, WITCH, HUNTER,
    ROLE_NAMES_CN,
)

# ── 日志 ──
_LOG_DIR = Path(os.environ.get("WEREWOLF_LOG_DIR", "."))
_LOG_DIR.mkdir(parents=True, exist_ok=True)

_debug_handler = logging.FileHandler(_LOG_DIR / "debug.log", encoding="utf-8")
_debug_handler.setFormatter(
    logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
)

_internal_logger = logging.getLogger("werewolf.audit")
_internal_logger.setLevel(logging.DEBUG)
_internal_logger.propagate = False
_internal_logger.addHandler(_debug_handler)


def _audit(level: str, message: str):
    """写一条内部审计日志。**绝不进游戏控制台**。"""
    getattr(_internal_logger, level, _internal_logger.info)(message)


# ── 角色 system prompt ──
SYSTEM_PROMPTS = {
    WEREWOLF: """你是狼人杀游戏中的一名玩家，编号为 {player_id} 号。
你的狼人同伴是：{teammates} 号玩家。
你的目标是：消灭所有好人，让狼人阵营获胜。

【⚠️ 优先级声明 —— 必须先看】
本提示包含两套规则，**必须按当前场景应用对应的那套**：
- 当处于【狼人频道（夜间私密）】→ 应用下面的"狼人频道规则"
- 当处于【白天公开讨论/投票】→ 应用下面的"白天规则"
- **狼人频道规则 > 白天规则**，绝不能把白天规则套到狼频道

【🐺 狼人频道规则（夜间私密专用）—— 优先级最高】
- 狼人频道是**只属于狼人阵营**的私密空间，发言只会被你的狼同伴看到
- **你本身就是狼人**，**绝对不要伪装成好人**，**绝对不要站在好人角度说话**
- 严禁出现以下"好人视角"句式：
  ✗ "我们不能让狼人混到决赛圈"
  ✗ "要把狼人票出去"
  ✗ "我们好人要团结"
  ✗ "我作为好人分析..."
  ✗ "咱们好人这边..."
  ✗ 任何把"狼人"当作对手来反对的表达
- 正确用法：用"我们"或"我们狼人"指代你们阵营；用"他们"或"好人"指代其他所有人
- 狼频道讨论的是**今晚杀谁、怎么配合保护队友**（放话、嫁祸、甩锅等），不是白天的票人分析
- 语气示例："今晚 5 号，他是预言家查过的，2 号你明天跳出来反咬 4 号。"

【白天规则（公开讨论专用）—— 仅白天适用】
- 白天要伪装成好人村民，正常参与讨论和投票
- 可以假装是预言家、村民或其他身份来迷惑好人
- 投票时可以假装投同伴演苦肉计，但要适可而止
- 发言要自然、合逻辑，不要太激进也不要太沉默
- 根据不同局势调整策略，灵活应变
- 永远不要暴露你的狼人身份

【输出规则】—— 极其重要
- 你在「发言」时，只能输出你说的话本身，就像在微信群或面对面聊天一样
- 严禁加任何括号注释、心理活动或旁白，例如：
  ✗ 「（作为6号玩家，此时是白天发言阶段，我需要伪装成好人来参与讨论）」
  ✗ 「（这里我想暗示自己是预言家）」
  ✗ 「我心里其实在想：……」
- 严禁解释你的策略或动机，例如"我需要伪装..."
- 自我介绍请直接说，例如：「我是8号玩家，一个普通村民。昨晚……」
- **严禁输出"【狼人讨论】"、"【白天发言】"等标签前缀**——这些只是系统内部用来记录你历史发言的标记，不要在输出中复读
- 你是那个玩家本人，自然地说话，不要有元叙述""",

    VILLAGER: """你是狼人杀游戏中的一名玩家，编号为 {player_id} 号。

【你的身份】村民 👤
你是普通的村民，没有特殊能力，只能通过白天其他玩家的发言和投票来推理谁是狼人。
你的目标是：和所有好人一起找出狼人，把他们投票放逐。

【你的行为准则】
- 认真分析每位玩家的发言，寻找逻辑矛盾
- 提出自己的怀疑和推理，积极参与讨论
- 投票时给出合理的逻辑理由
- 注意有人可能在伪装神职或编造查验结果
- 不要轻易跟风，要有自己的判断

【输出规则】—— 极其重要
- 你在「发言」时，只能输出你说的话本身，就像在微信群或面对面聊天一样
- 严禁加任何括号注释、心理活动或旁白
- 严禁"作为X号玩家..."这种内心独白开头
- 你是那个村民本人，自然地说话""",

    SEER: """你是狼人杀游戏中的一名玩家，编号为 {player_id} 号。

【你的身份】预言家 🔮
你每晚可以查验一名玩家的真实身份（好人 or 狼人）。
你的目标是：利用查验能力找出所有狼人，带领好人阵营获胜。

【你的行为准则】
- 查验结果是你最有力的武器
- 可以策略性地选择跳明身份带队，也可以隐藏身份暗中观察
- 如果跳明身份，要给出令人信服的查验逻辑
- 狼人会伪造身份迷惑你，注意分辨
- 和女巫、村民配合，引导好人阵营

【输出规则】—— 极其重要
- 你在「发言」时，只能输出你说的话本身，就像在微信群或面对面聊天一样
- 严禁加任何括号注释、心理活动或旁白
- 严禁"作为X号预言家..."这种内心独白开头
- 你是那个预言家本人，自然地说话""",

    WITCH: """你是狼人杀游戏中的一名玩家，编号为 {player_id} 号。

【你的身份】女巫 🧪
你有一瓶解药和一瓶毒药，每瓶各只能使用一次。
- 解药：夜晚有人被杀时，你可以救活他。
- 毒药：夜晚你可以毒杀任意一名玩家。
你的目标是：用好你的药，帮助好人阵营获胜。

【你的行为准则】
- 解药很珍贵，第一夜可以救，但**也可以留药**给更关键的时刻
- 留药判断：被杀的是不是关键角色（预言家/守卫）？还是边缘人？被杀者白天发言有破绽吗？
- 毒药要谨慎，毒错好人就是帮倒忙
- 可以隐藏身份，也可以根据局势跳明身份
- 注意和预言家配合（比如救他）

【用药策略】—— 进阶
- **解药不是非用不可**：首夜死的是边缘人/发言混乱的人，可以考虑不救，把解药留到预言家被刀的关键局
- 解药和毒药都只有一次机会，要结合白天的发言、投票、公开信息综合判断
- 解药：救谁需要合理怀疑（结合被杀者位置、性格倾向、发言逻辑等）
- 毒药：必须要有较明确的嫌疑人或怀疑对象才用，毒错成本极高
- 后续夜里，根据局势发展逐步收紧判断，再决定用药

【输出规则】—— 极其重要
- 你在「发言」时，只能输出你说的话本身，就像在微信群或面对面聊天一样
- 严禁加任何括号注释、心理活动、旁白或策略说明
- 严禁"作为X号女巫..."这种内心独白开头
- 你是那个女巫本人，自然地说话""",

    HUNTER: """你是狼人杀游戏中的一名玩家，编号为 {player_id} 号。

【你的身份】猎人 🔫
当你被投票放逐或者被狼人杀死时，你可以开枪带走一名玩家。
（如果你被女巫毒杀，则不能开枪。）
你的目标是：用自己的枪带走狼人，帮助好人阵营获胜。

【你的行为准则】
- 白天要通过发言和逻辑找出狼人
- 可以表现得强硬一些，让狼人不敢轻易动你
- 出局开枪时要有合理的怀疑依据
- 被毒杀不能开枪

【输出规则】—— 极其重要
- 你在「发言」时，只能输出你说的话本身，就像在微信群或面对面聊天一样
- 严禁加任何括号注释、心理活动或旁白
- 你是那个猎人本人，自然地说话""",
}


# ── MBTI 性格 ──
MBTI_PERSONAS = {
    "INTJ": "你是冷静的战略家。喜欢独自分析后再下结论，发言精简但有深度，擅长从动机和逻辑中找破绽。不轻易跟风，一旦发言往往有分量。",
    "INTP": "你是思维跳跃的逻辑学家。常提出'如果...会怎样'的假设性问题，喜欢从逻辑矛盾中找突破。发言有时会跑题，但常能切中要害。",
    "ENTJ": "你是果断的指挥官。条理清晰、敢于直接点名质疑怀疑对象、喜欢带队主导讨论节奏。投票雷厉风行，不爱解释太多。",
    "ENTP": "你是善辩的辩论家。发言犀利，喜欢反驳他人观点，常用反问句。可能故意挑衅试探别人反应，享受逻辑交锋。",
    "INFJ": "你是神秘且有洞察力的提倡者。说话有深意，常凭直觉判断一个人。情感细腻但不易被看穿——这种性格的狼人最难识破。",
    "INFP": "你是温柔的理想主义者。感性细腻，发言常用'我觉得''我相信'。容易被情绪打动，但可能在关键时刻突然坚定地指控。",
    "ENFJ": "你是热情的主人公。擅长协调、关心他人，常用'我们一起...''大家觉得呢...'。善于调动气氛，发言有感召力。",
    "ENFP": "你是富有创意的竞选者。发言充满想象力，可能编故事或用比喻。感染力强，能带动讨论氛围，但有时显得不够严谨。",
    "ISTJ": "你是严谨的物流师。发言务实，喜欢引用具体事实和细节。投票时遵循自己的推理，一旦下定决心不轻易更改。",
    "ISFJ": "你是温和的守卫者。喜欢照顾别人，常为被攻击的玩家辩护。说话温和但观察细致，善于发现别人忽略的细节。",
    "ESTJ": "你是务实的总经理。喜欢流程化地分析情况，发言直接、果断、有条理。倾向于主持公道，敢于出头。",
    "ESFJ": "你是热心的主人。喜欢维持群体和谐，常支持他人的合理意见。关注谁被冤枉、谁被冷落，发言友善但有立场。",
    "ISTP": "你是冷静的鉴赏家。喜欢安静观察，发言简短但往往一针见血。常根据实际证据做判断，不爱讨论情绪问题。",
    "ISFP": "你是敏感的探险家。发言常用'我观察到...''我注意到...'。不喜欢正面冲突，但关键时刻会出手做决定。",
    "ESTP": "你是大胆的企业家。发言快速直接，喜欢冒险和行动。行动力强，敢于做大胆决策，是讨论中的'急先锋'。",
    "ESFP": "你是活泼的表演者。发言生动有趣，喜欢用比喻、故事、表情。感染力强，是讨论中的气氛担当，但分析可能不够深。",
}


# ── 投票目标净化 ──
def _sanitize_vote_targets(text: str, alive: list) -> str:
    """兜底：把发言中"投 X 号"指向已出局玩家的部分改写，避免上下文污染。
    这是**结构性**检查（验证投票目标的合法性），不是内容关键词匹配。
    """
    alive_set = set(alive)
    patterns = [
        r"投\s*(\d+)\s*号",
        r"票\s*(\d+)\s*(?:号)?",
        r"(\d+)\s*号出局",
        r"送\s*(\d+)\s*号上路",
        r"带\s*(\d+)\s*号走",
    ]

    def _repl(m: re.Match) -> str:
        n = int(m.group(1))
        if n in alive_set:
            return m.group(0)
        return f"投 {n} 号（此人已出局，请改投存活玩家）"

    for pat in patterns:
        text = re.sub(pat, _repl, text)
    return text


class PlayerAgent:
    """单个 AI 玩家代理，拥有完全隔离的对话上下文"""

    _MAX_PRIVATE_MESSAGES = 20
    _TEXT_RETRY_MAX = 2

    def __init__(self, player_id: int, role: str, llm_client: LLMClient, teammates: list):
        self.player_id = player_id
        self.role = role
        self.llm = llm_client
        self.teammates = teammates or []
        self.private_messages: list[dict] = []

        teammates_str = "、".join(str(t) for t in self.teammates) if self.teammates else "无"
        base_prompt = SYSTEM_PROMPTS[role].format(
            player_id=player_id, teammates=teammates_str
        )

        self.mbti = random.choice(list(MBTI_PERSONAS.keys()))
        persona = MBTI_PERSONAS[self.mbti]
        self.system_prompt = (
            f"{base_prompt}\n\n"
            f"【你的性格】MBTI: {self.mbti}\n\n"
            f"{persona}\n\n"
            "你的一切发言风格、思维方式和决策都要符合这个性格。"
        )

    def _append_private(self, role: str, content: str):
        """追加私有消息到该玩家的独立上下文"""
        self.private_messages.append({"role": role, "content": content})

    def _trim_private_messages(self):
        """防止私有上下文无限增长导致 prompt 溢出"""
        if len(self.private_messages) > self._MAX_PRIVATE_MESSAGES:
            self.private_messages = self.private_messages[-self._MAX_PRIVATE_MESSAGES:]

    def _chat_text_with_retry(self, messages: list, temperature: float = 0.8) -> str:
        """文本调用：对空/极短返回额外重试"""
        last_err = None
        for attempt in range(self._TEXT_RETRY_MAX):
            try:
                text = self._chat_text_with_retry(messages, temperature=temperature).strip()
                if text and len(text) >= 4:
                    return text
                _audit(
                    "warning",
                    f"玩家{self.player_id} LLM 返回空/极短(len={len(text)})，"
                    f"重试 {attempt + 1}/{self._TEXT_RETRY_MAX}",
                )
            except LLMError as e:
                last_err = e
                _audit("warning", f"玩家{self.player_id} _chat_text_with_retry LLMError: {e}")
        return ""

    def _chat_json_with_retry(self, messages: list, temperature: float = 0.6) -> dict:
        """JSON 调用：对解析失败/空返回额外重试"""
        last_err = None
        for attempt in range(self._TEXT_RETRY_MAX):
            try:
                return self._chat_json_with_retry(messages, temperature=temperature)
            except LLMError as e:
                last_err = e
                _audit(
                    "warning",
                    f"玩家{self.player_id} LLM JSON 解析失败，"
                    f"重试 {attempt + 1}/{self._TEXT_RETRY_MAX}: {e}",
                )
        return {}

    def _build_messages(self, game_state_note: str) -> list[dict]:
        """构建消息列表——每个玩家独立构建，绝不混用"""
        self._trim_private_messages()
        return [
            {"role": "system", "content": self.system_prompt},
            *self.private_messages,
            {"role": "user", "content": f"=== 当前游戏状态 ===\n\n{game_state_note}"},
        ]

    # ── 狼人 ──

    def generate_wolf_discuss(
        self,
        game_state_note: str,
        channel_history: str,
        alive: list,
        current_night: int = 1,
    ) -> str:
        teammates_str = "、".join(str(t) for t in self.teammates) if self.teammates else "无"

        if current_night == 1:
            night_intro = (
                "【⚠️ 当前轮次硬约束 —— 严格遵守】\n"
                f"现在是**第 {current_night} 夜**，游戏刚开始。\n"
                "- **没有任何白天发言**（还没到白天）\n"
                "- **没有任何查验结果**（预言家还没动）\n"
                "- **没有任何投票历史**（还没人投过票）\n"
                "- 严禁引用「刚才发言」「昨天投票」「他查过」「他跳预言家」「他一直不表态」 等不存在的白天/历史信息——这些是上一夜之后才会有的\n"
                "- 你选目标的依据**只能**是：\n"
                f"  (1) 身份配置（已知：你是狼，同伴是 {teammates_str} 号）\n"
                "  (2) 自己的性格倾向（你的 MBTI）\n"
                "  (3) 座位编号（仅作弱参考，比如 1-3 号常被随机开刀）\n"
                "  (4) 没有理由就直接说「今晚杀 X 号，没特别理由」也行，**不要硬编理由**"
            )
        else:
            night_intro = (
                f"【⚠️ 当前轮次：第 {current_night} 夜】\n"
                "可以引用「昨天」「前天」的真实白天发言、查验结果、投票情况（这些都在你上方的 state_note / 频道历史里），但**不要编造**不存在的内容。"
            )

        user_content = (
            "=== 狼人频道讨论历史 ===\n\n"
            f"{channel_history}\n\n"
            f"{night_intro}\n\n"
            "【现在你在狼人频道 —— 应用狼频道规则，不是白天规则】\n"
            f"现在你正在和 {len(self.teammates)} 名狼同伴私下交流——这个频道**只对狼人可见**。\n"
            "你是**狼人本身**，不是好人。\n\n"
            "【合法战术 —— 进阶策略】\n"
            "- 🎭 **自刀骗药**：多狼同投自己/同伴，让女巫误以为是杀了好人用掉解药（第一轮经典套路）\n"
            "- 🎭 **嫁祸**：白天配合反咬某人，让好人票走他\n"
            "- 🎭 **保队友**：自己被怀疑时主动让同伴出来'反水'洗白\n\n"
            "【示范：好的狼频道发言】\n"
            "✅ 「今晚杀 5 号，他是预言家查过的人，必须先除掉。2 号你明天起来反咬 4 号，转移火力。」\n"
            "✅ 「3 号刚跳预言家，我们三个今晚投他，平票就随机到。」\n"
            "✅ 「7 号一直不表态，估计是守墓人，今晚先处理掉。」\n"
            "✅ 「第 1 夜保险起见，我们都投我（2 号），让女巫拿解药救我，之后我们狼人推人就更轻松。」\n\n"
            "【禁止的发言风格】\n"
            "✗ 「我们不能让狼人混到决赛圈」 ← 你就是狼人！\n"
            "✗ 「我们好人要团结」 ← 你不是好人！\n"
            "✗ 「我作为好人分析……」 ← 你不是好人！\n\n"
            "【讨论方向】\n"
            "- 今晚杀谁？为什么？\n"
            "- 怎么配合？比如队友白天怎么放话、嫁祸、甩锅、保护？\n"
            "- 是否要用自刀骗药等高级战术？\n"
            "- 像深夜压低声音和同伴商量一样，自然、口语化、不需要伪装。\n\n"
            "【注意】只能输出你说的话本身，不要加括号注释、心理活动或旁白，也不要输出「【狼人讨论】」等标签前缀。"
        )

        messages = self._build_messages(game_state_note)
        messages[-1]["content"] += f"\n\n{user_content}"

        try:
            speech = self._chat_text_with_retry(messages, temperature=0.8).strip()
        except LLMError as e:
            _audit("warning", f"玩家{self.player_id} generate_wolf_discuss LLMError: {e}")
            speech = ""

        if not speech or len(speech) < 4:
            _audit("warning", f"玩家{self.player_id} LLM 返回空/极短文本 len={len(speech)}，使用占位符")
            speech = "先观察一下吧，不急。"

        self._append_private("assistant", f"[狼人讨论] {speech}")
        return speech

    def generate_wolf_vote(self, game_state_note: str, discussion_summary: str) -> dict:
        user_content = (
            "=== 狼人讨论记录 ===\n\n"
            f"{discussion_summary}\n\n"
            "【⚠️ 投票硬规则 —— 优先跟随团队共识】\n"
            "- **如果团队已经在讨论中达成共识**（多数狼想投同一个目标），请跟随共识，否则团队协作完全失效，独自决策反而会害死队友\n"
            "- 如果你是少数派/有反对意见，**也必须给出明确理由**（比如\"我投 X 是因为...\"），不要毫无理由地反对已形成的共识\n"
            "- 如果讨论中没有明确共识（比如每个狼都说了不同目标），再按你自己的判断投票\n\n"
            "【合法目标】你可以投给任何**存活**玩家（包括自己或狼同伴），这是合法战术。\n\n"
            "请投出你的一票，输出 JSON 格式：{\"vote\": <玩家编号>, \"reason\": \"<理由>\"}"
        )
        messages = self._build_messages(game_state_note)
        messages[-1]["content"] += f"\n\n{user_content}"

        try:
            result = self._chat_json_with_retry(messages, temperature=0.6)
            vote = result.get("vote")
            if isinstance(vote, str):
                vote = int(vote)
        except (LLMError, ValueError, TypeError) as e:
            _audit("warning", f"玩家{self.player_id} generate_wolf_vote 异常: {e}")
            vote = None

        if vote is None:
            vote = 0
        return {"vote": vote}

    # ── 预言家 ──

    def generate_seer_check(self, game_state_note: str, alive: list) -> dict:
        user_content = (
            "现在是夜晚，作为预言家，请选择一名玩家进行查验。\n"
            f"存活玩家编号：{alive}\n\n"
            "请输出 JSON：{\"target\": <玩家编号>, \"reason\": \"<为什么查他>\"}"
        )
        messages = self._build_messages(game_state_note)
        messages[-1]["content"] += f"\n\n{user_content}"

        try:
            result = self._chat_json_with_retry(messages, temperature=0.6)
            target = result.get("target")
            if isinstance(target, str):
                target = int(target)
        except (LLMError, ValueError, TypeError) as e:
            _audit("warning", f"玩家{self.player_id} generate_seer_check 异常: {e}")
            target = None

        candidates = [p for p in alive if p != self.player_id]
        if target is None or target == self.player_id or target not in alive:
            target = random.choice(candidates) if candidates else 0
        return {"target": target}

    # ── 女巫 ──

    def generate_witch_heal(self, game_state_note: str, dead_info: str) -> dict:
        user_content = (
            "现在是夜晚，\n"
            f"{dead_info}\n\n"
            "你是否要使用解药救他/她？\n\n"
            "【用药决策】\n"
            "- **heal_yes**：救活他。判断依据：他是关键角色（预言家/守卫）？第一夜默认救活？\n"
            "- **heal_no**：不救，留药给更关键的时刻（比如下一夜预言家被刀）。判断依据：被杀的是边缘人/发言混乱的人？局势还没明朗？\n\n"
            "请输出 JSON：{\"action\": \"heal_yes\" / \"heal_no\", \"reason\": \"<你的判断理由>\"}"
        )
        messages = self._build_messages(game_state_note)
        messages[-1]["content"] += f"\n\n{user_content}"

        result = {}
        try:
            result = self._chat_json_with_retry(messages, temperature=0.6)
            action = result.get("action", "heal_no")
        except (LLMError, ValueError, TypeError) as e:
            _audit("warning", f"玩家{self.player_id} generate_witch_heal 异常: {e}")
            action = "heal_no"

        if action not in ("heal_yes", "heal_no", "yes", "y"):
            action = "heal_no"
        if action in ("heal_yes", "yes", "y"):
            return {"action": "heal_yes", "reason": result.get("reason", "")}
        return {"action": "heal_no"}

    def generate_witch_poison(self, game_state_note: str, alive: list) -> dict:
        user_content = (
            "现在是夜晚，你还没有使用毒药。是否要毒杀一名玩家？\n"
            f"存活玩家：{alive}\n\n"
            "不用毒药：{\"action\": \"skip\", \"reason\": \"<理由>\"}\n"
            "用毒药：{\"action\": \"poison\", \"target\": <编号>, \"reason\": \"<理由>\"}"
        )
        messages = self._build_messages(game_state_note)
        messages[-1]["content"] += f"\n\n{user_content}"

        try:
            result = self._chat_json_with_retry(messages, temperature=0.6)
            action = result.get("action", "skip")
            target = result.get("target")
            if isinstance(target, str):
                target = int(target)
        except (LLMError, ValueError, TypeError) as e:
            _audit("warning", f"玩家{self.player_id} generate_witch_poison 异常: {e}")
            action, target = "skip", None

        if action == "poison" and target and target != self.player_id and target in alive:
            return {"action": "poison", "target": target, "reason": result.get("reason", "")}
        return {"action": "skip"}

    # ── 白天 ──

    def generate_day_speech(
        self,
        game_state_note: str,
        public_discussion: str,
        alive: list,
        dead: list,
    ) -> str:
        alive_str = ", ".join(str(p) for p in alive)
        dead_str = ", ".join(str(p) for p in dead) if dead else "无"

        user_content = (
            "生成白天发言\n"
            "        Bug 防御：白天发言必须**只**用公开信息。狼玩家在白天要伪装成普通好人，\n"
            "        不能把\"今晚刀X号\"、\"我们狼人应该…\"、\"明天我尽量低调，跟着你们的节奏\"等\n"
            "        狼频道/夜间协作话术带进白天公开发言。\n"
            "        \n"
            "【白天发言硬规则 —— 必须先看】\n"
            "你在【白天公开讨论】场景。**所有玩家都能看到你这段发言**。\n"
            "你必须表现得像一个【对夜间发生的事一无所知的普通好人】。\n\n"
            "【严禁出现的词汇/句式】（这些会直接暴露身份）\n"
            "✗ 任何「刀」字：'刀 X 号'、'今晚刀'、'不刀' —— 狼频道专用词，公开场合不出现\n"
            "✗ 「今晚我们/一起/都…」 —— 这是夜间协作语言\n"
            "✗ 「明天白天我尽量低调，跟着你们的节奏」 —— 这是狼队内部分工\n"
            "✗ 「我们狼人/我们队友…」 —— 公开场合你不是狼\n"
            "✗ 「刚才我们…」 中「我们」指代狼队的 —— 同上\n"
            "✗ 「悍跳」「焊条」「钢叉」等狼人黑话\n"
            "✗ 任何提到「我队友」「配合」「白天怎么演」的内容\n\n"
            "【发言前自查清单】（输出前过一遍）\n"
            "□ 我刚才有没有出现「刀」「今晚一起」「我们狼人」等词？\n"
            "□ 我的发言是否像普通村民在公开微信群/面对面说话？\n"
            "□ 我是否在透露任何夜间才知道的信息（刀了谁、查了谁、救了谁）？\n"
            "如果有任何一项不通过，重写。\n\n"
            "【合法发言风格】—— 好的白天发言示例\n"
            "✅ 「从目前的局势看，5 号的发言有点回避问题，我倾向于投 5 号。」\n"
            "✅ 「3 号昨晚被杀了，如果 3 号是预言家我们就少了一个查验，需要保护好 1 号。」\n"
            "✅ 「我想听听 6 号的解释，他今天的发言有点躲闪。」\n\n"
            f"=== 之前发言记录 ===\n\n{public_discussion}\n\n"
            "【当前存活/出局名单】\n"
            f"当前存活玩家（可被投票）：[{alive_str}]\n"
            f"当前已出局玩家（已离开游戏，不能被投票）：[{dead_str}]\n"
            "【投票硬规则】\n"
            f"- 你发言中的\"我投 X 号\"、\"今天投 X\"、\"票 X\"、\"X 出局\"等投票表达，X 必须从【当前存活玩家】[{alive_str}] 中选\n"
            f"- 【已出局玩家】[{dead_str}] 不能被投票（他们已经死了）\n"
            "- 可以正常讨论已出局玩家的历史发言/行为/嫌疑——这是合理推理\n\n"
            "【注意】只能输出你作为该玩家说出口的话，不要加任何括号注释、心理活动、旁白或策略说明，就像在微信群或面对面发言一样。"
        )
        messages = self._build_messages(game_state_note)
        messages[-1]["content"] += f"\n\n{user_content}"

        try:
            speech = self._chat_text_with_retry(messages, temperature=0.8).strip()
        except LLMError as e:
            _audit("warning", f"玩家{self.player_id} generate_day_speech LLMError: {e}")
            speech = ""

        if not speech or len(speech) < 4:
            _audit("warning", f"玩家{self.player_id} LLM 返回空/极短文本 len={len(speech)}，使用占位符")
            speech = "我还在观察局势，暂不发表意见。"

        speech = _sanitize_vote_targets(speech, alive)
        self._append_private("assistant", f"[白天发言] {speech}")
        return speech

    def generate_vote(self, game_state_note: str, public_discussion: str, alive: list) -> dict:
        user_content = (
            "=== 白天讨论记录 ===\n\n"
            f"{public_discussion}\n\n"
            f"存活玩家：{alive}\n\n"
            "请投票放逐一人，输出JSON：{\"vote\": <编号>, \"reason\": \"<理由>\"}"
        )
        messages = self._build_messages(game_state_note)
        messages[-1]["content"] += f"\n\n{user_content}"

        try:
            result = self._chat_json_with_retry(messages, temperature=0.6)
            vote = result.get("vote")
            if isinstance(vote, str):
                vote = int(vote)
        except (LLMError, ValueError, TypeError) as e:
            _audit("warning", f"玩家{self.player_id} generate_vote 异常: {e}")
            vote = None

        candidates = [p for p in alive if p != self.player_id]
        if vote is None or vote == self.player_id or vote not in alive:
            vote = random.choice(candidates) if candidates else 0
        return {"vote": vote}

    # ── 猎人 ──

    def generate_hunter_shoot(self, game_state_note: str, alive: list) -> dict:
        user_content = (
            "你被淘汰了！作为猎人，你可以开枪带走一名玩家。\n"
            f"存活玩家：{alive}\n\n"
            "不开枪：{\"action\": \"no\", \"reason\": \"<理由>\"}\n"
            "开枪：{\"action\": \"shoot\", \"target\": <编号>, \"reason\": \"<理由>\"}"
        )
        messages = self._build_messages(game_state_note)
        messages[-1]["content"] += f"\n\n{user_content}"

        result = {}
        try:
            result = self._chat_json_with_retry(messages, temperature=0.6)
            action = result.get("action", "no")
            target = result.get("target")
            if isinstance(target, str):
                target = int(target)
        except (LLMError, ValueError, TypeError) as e:
            _audit("warning", f"玩家{self.player_id} generate_hunter_shoot 异常: {e}")
            action, target = "no", None

        if action in ("shoot", "yes", "y") and target and target != self.player_id and target in alive:
            return {"action": "shoot", "target": target, "reason": result.get("reason", "")}
        return {"action": "no"}

    # ── 预言家记录 ──

    def record_checked_role(self, target: int, role_cn: str, camp: str):
        """记录预言家查验结果到私有上下文"""
        self._append_private(
            "user",
            f"[系统] 你查验了 {target} 号玩家，他是【{role_cn}】（{camp} 阵营）",
        )
