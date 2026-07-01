"""
llm_client.py — 统一 LLM 调用层
"""
import base64
import json
import os
import re
import time
import httpx
from typing import Optional

class LLMError(Exception):
    pass


def _resolve_api_key(raw: str) -> str:
    """
    解析 API Key，优先级：
      1) 环境变量 WEREWOLF_API_KEY（最高优先级，便于打包分发）
      2) 配置中的明文（不推荐）
      3) 配置中的 base64 编码值（基本混淆，避免明文存放在仓库中）
    """
    env_key = os.environ.get("WEREWOLF_API_KEY", "").strip()
    if env_key:
        return env_key

    raw = (raw or "").strip()
    if not raw:
        return ""

    # 自动识别：带 `b64:` 前缀视为 base64 编码（推荐），无前缀视为明文（向后兼容）
    if raw.startswith("b64:"):
        try:
            return base64.b64decode(raw[4:].strip(), validate=True).decode("utf-8")
        except Exception as e:
            raise LLMError(f"config.yaml 中 api_key 的 base64 解码失败：{e}")
    return raw


class LLMClient:
    def __init__(self, config: dict):
        llm_cfg = config["llm"]
        self.provider = llm_cfg.get("provider", "openai-compatible")
        self.api_key = _resolve_api_key(llm_cfg.get("api_key", ""))
        self.api_base = llm_cfg.get("api_base", "https://api.deepseek.com/v1").rstrip("/")
        self.model = llm_cfg.get("model", "deepseek-chat")
        self.temperature = llm_cfg.get("temperature", 0.8)
        self.max_tokens = llm_cfg.get("max_tokens", 512)
        self.timeout = llm_cfg.get("timeout", 30)
        # 网络错误最大重试次数（瞬时网络错误会自动重试，HTTP 4xx / JSON 解析失败不重试）
        self.max_retries = llm_cfg.get("max_retries", 3)

    def chat(self, messages: list, temperature=None, max_tokens=None) -> str:
        temp = temperature or self.temperature
        # max_tokens = 0 表示"不限制输出长度"——直接从 config 取
        mt = max_tokens if max_tokens else self.max_tokens
        if isinstance(mt, int) and mt <= 0:
            mt = None  # OpenAI 协议：传 None 或省略表示由模型自定（用完剩余 context）

        # 网络 / 超时错误自动重试（指数退避：1s、2s、4s...）
        # LLMError（HTTP 4xx、JSON 解析失败）属于客户端/模型问题，不重试
        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries):
            try:
                if self.provider == "anthropic":
                    return self._chat_anthropic(messages, temp, mt)
                return self._chat_openai(messages, temp, mt)
            except (httpx.NetworkError, httpx.TimeoutException) as e:
                last_err = e
                if attempt < self.max_retries - 1:
                    time.sleep(1 * (2 ** attempt))  # 1s, 2s, 4s ...

        # 重试耗尽：转换为 LLMError，让上层走 fallback 文本/随机
        raise LLMError(f"网络错误，重试 {self.max_retries} 次仍失败：{last_err}")

    def chat_json(self, messages: list, temperature=None, max_tokens=None) -> dict:
        instr = '\n\n请严格按照以下 JSON 格式输出，不要包含其他文字：\n{ ... }\n只输出 JSON。'
        msgs = [dict(m) for m in messages]
        if msgs and msgs[-1]["role"] == "user":
            msgs[-1]["content"] = msgs[-1]["content"].rstrip() + instr
        else:
            msgs.append({"role": "user", "content": instr.strip()})
        text = self.chat(msgs, temperature, max_tokens)
        return self._parse_json(text)

    def _chat_openai(self, messages: list, temperature: float, max_tokens: Optional[int]) -> str:
        url = f"{self.api_base}/chat/completions"
        body = {"model": self.model, "messages": messages, "temperature": temperature}
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        if "dashscope" in self.api_base:
            body["enable_thinking"] = False
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url,
                    headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                    json=body)
                resp.raise_for_status()
                return resp.json()["choices"][0]["message"]["content"].strip()
        except httpx.HTTPStatusError as e:
            raise LLMError(f"HTTP {e.response.status_code}: {e.response.text[:200]}")
        except (KeyError, IndexError, json.JSONDecodeError) as e:
            raise LLMError(f"返回格式异常: {e}")
        # 注意：httpx.NetworkError / TimeoutException 故意不捕获，让外层 chat() 重试

    def _chat_anthropic(self, messages: list, temperature: float, max_tokens: Optional[int]) -> str:
        system = ""
        converted = []
        for msg in messages:
            if msg["role"] == "system":
                system = msg["content"]
            else:
                converted.append({"role": msg["role"], "content": msg["content"]})
        body = {"model": self.model, "messages": converted, "temperature": temperature}
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        if system:
            body["system"] = system
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post("https://api.anthropic.com/v1/messages",
                    headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                    json=body)
                resp.raise_for_status()
                return resp.json()["content"][0]["text"].strip()
        except httpx.HTTPStatusError as e:
            raise LLMError(f"Anthropic HTTP {e.response.status_code}: {e.response.text[:200]}")
        except (KeyError, IndexError, json.JSONDecodeError) as e:
            raise LLMError(f"Anthropic 返回格式异常: {e}")
        # 注意：网络错误（httpx.NetworkError / TimeoutException）故意不捕获，
        # 让外层 chat() 的重试逻辑接管

    @staticmethod
    def _parse_json(text: str) -> dict:
        text = text.strip()
        # 1. 直接尝试（最理想情况）
        try:
            return json.loads(text)
        except Exception:
            pass
        # 2. 提取 ```json ... ``` 代码块
        m = re.search(r"```(?:json)?\s*\n?(.*?)```", text, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(1).strip())
            except Exception:
                pass
        # 3. 智能提取最外层 JSON 对象（避免贪婪匹配到多余文本）
        #    通过括号配对定位 { 和匹配的 }，处理嵌套
        start = text.find("{")
        if start != -1:
            depth = 0
            in_str = False
            esc = False
            for i in range(start, len(text)):
                c = text[i]
                if in_str:
                    if esc:
                        esc = False
                    elif c == "\\":
                        esc = True
                    elif c == '"':
                        in_str = False
                else:
                    if c == '"':
                        in_str = True
                    elif c == "{":
                        depth += 1
                    elif c == "}":
                        depth -= 1
                        if depth == 0:
                            candidate = text[start:i + 1]
                            try:
                                return json.loads(candidate)
                            except Exception:
                                break
        raise LLMError(f"无法解析JSON: {text[:150]}")
