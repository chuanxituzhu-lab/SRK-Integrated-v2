"""
srk/ports/llm_port.py

对应 RFC-010 §9 内核最小化原则：大模型只能出现在Reasoning-class组件的
内部实现细节里，产出"候选方案"这一非结构化中间态，不能绕过
Executor→PatchProposal→Reviewer这条既有链路直接产生Effect。

本接口的方法签名故意只有"parse_intent"一种能力——输入上下文，输出候选建议，
没有任何execute/place_order这类方法，从接口设计上就杜绝了LLM直接产生Effect的可能。
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Dict, Any


@dataclass(frozen=True)
class LLMResponse:
    raw_text: str
    parsed_ast: Dict[str, Any]
    token_usage: int
    latency_ms: float
    is_fallback: bool = False   # 显式标记，见ollama_llm.py的诚实失败处理说明


class LLMUnavailableError(Exception):
    """LLM调用失败时抛出，由调用方（Planner）决定如何处理，不在Adapter层静默伪装成功"""
    pass


class ILLMPort(ABC):
    @abstractmethod
    def parse_intent(self, prompt: str, system_rule: str) -> LLMResponse:
        """
        输入prompt和system_rule，返回候选建议（LLMResponse）。
        实现类若无法完成本次调用（网络失败、解析失败等），
        应抛出LLMUnavailableError，而不是静默返回一个看起来正常的伪造结果——
        这是本文件相对参考实现最重要的一处修正。
        """
        raise NotImplementedError
