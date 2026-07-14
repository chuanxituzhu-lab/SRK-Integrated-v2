"""
srk/kernel/bus.py

对应 forge_srk 的 KernelBus 思路，但做了关键限定（RFC-010 §9精神的延伸）：
本总线只用于"通知/可观测性"这类旁路场景（比如把ORDER_EXECUTED事件转发给
Webhook通知模块），核心决策链路（Planner→Reviewer→CapabilityIssuer→WorkerPool）
不通过事件总线传递，而是在 srk/pipeline.py 中直接同步调用——
原因：核心链路需要确定性的顺序保证和易于测试的同步调用栈，
异步事件总线的"发布后不保证何时被处理"这一特性，与INV-002/003要求的
"时间窗口内完成核验"这类强时序保证是冲突的，不应该混用。
"""

from typing import Callable, Dict, List, Any
from dataclasses import dataclass


@dataclass(frozen=True)
class KernelEvent:
    type: str
    payload: Any


class KernelBus:
    """同步发布订阅总线，仅用于旁路通知，不用于核心控制流"""

    def __init__(self):
        self._subscribers: Dict[str, List[Callable]] = {}

    def subscribe(self, event_type: str, callback: Callable):
        self._subscribers.setdefault(event_type, []).append(callback)

    def publish(self, event_type: str, payload: Any):
        event = KernelEvent(type=event_type, payload=payload)
        for cb in self._subscribers.get(event_type, []):
            cb(event)
