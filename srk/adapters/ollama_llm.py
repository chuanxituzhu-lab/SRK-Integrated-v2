"""
srk/adapters/ollama_llm.py

对应 srk/ports/llm_port.py 的实现。

两处相对参考实现的修正：
1. 参考实现用aiohttp（第三方异步HTTP库），本文件改用Python标准库urllib，
   遵循WS-001以来"最小依赖、减少供应链风险"的原则，且避免强制引入asyncio事件循环
   （核心决策链路本应保持同步、确定性、易测试，见RFC-010的部署讨论）。
2. 参考实现在任何异常时静默返回 {"action": "fallback", ...} 并且外部看起来和正常
   结果一样——本文件改为诚实抛出LLMUnavailableError，调用方（Planner）必须显式
   决定"LLM不可用时怎么办"（比如退回纯规则策略、或直接放弃本轮决策)，
   不允许"看起来像是LLM给出的正常建议，其实是伪装的失败"这种情况发生。
"""

import json
import time
import urllib.request
import urllib.error

from ..ports.llm_port import ILLMPort, LLMResponse, LLMUnavailableError


class OllamaAdapter(ILLMPort):
    def __init__(self, host="http://127.0.0.1:11434", model="qwen2.5:7b", timeout_seconds=30):
        self.host = host
        self.model = model
        self.timeout_seconds = timeout_seconds

    def parse_intent(self, prompt: str, system_rule: str) -> LLMResponse:
        start_time = time.time()
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_rule},
                {"role": "user", "content": prompt},
            ],
            "format": "json",
            "stream": False,
        }
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.host}/api/chat", data=body,
            headers={"Content-Type": "application/json"}, method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                res = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as e:
            # 诚实失败：不返回伪造的"fallback"结果，让调用方明确知道这次没拿到真实建议
            raise LLMUnavailableError(
                f"无法连接到Ollama服务({self.host})：{e.reason}。"
                f"请确认Ollama是否已启动（本地默认端口11434）。"
            )
        except (KeyError, json.JSONDecodeError) as e:
            raise LLMUnavailableError(f"Ollama返回结果解析失败：{e}")

        raw = res.get("message", {}).get("content", "")
        try:
            ast = json.loads(raw)
        except json.JSONDecodeError:
            raise LLMUnavailableError(f"Ollama返回的content不是合法JSON，原始内容：{raw[:200]}")

        latency_ms = (time.time() - start_time) * 1000
        return LLMResponse(
            raw_text=raw, parsed_ast=ast,
            token_usage=res.get("eval_count", 0),
            latency_ms=latency_ms, is_fallback=False,
        )
