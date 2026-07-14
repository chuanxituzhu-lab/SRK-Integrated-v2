"""
srk/observability/tracer.py

对应 RFC-011 §4。

改进说明：参考实现的Tracer只有start_trace/get_current_trace_id两个方法，
生成了trace_id但从来没有把每一步的开始/结束时间、状态记录下来——
有了"名字"但没有"内容"。本文件补上真正的步骤记录能力(record_step)，
以及供排查问题用的查询接口(steps_for)。
"""

import uuid
import time
import contextvars

_current_trace = contextvars.ContextVar('trace_id', default=None)


class Tracer:
    _records = []   # [{trace_id, step_name, started_at, ended_at, status, detail}, ...]

    @classmethod
    def start_trace(cls, source: str) -> str:
        tid = f"trace_{source}_{uuid.uuid4().hex[:8]}"
        _current_trace.set(tid)
        return tid

    @classmethod
    def get_current_trace_id(cls) -> str:
        tid = _current_trace.get()
        if tid is None:
            raise RuntimeError("Tracer.get_current_trace_id() 被调用，但当前上下文没有活跃的trace，"
                                "必须先调用 start_trace()")
        return tid

    @classmethod
    def record_step(cls, step_name: str, started_at: float, ended_at: float,
                     status: str, detail: str = ""):
        """记录一个步骤——对应RFC-011 §4.2的16步关系链逐一记录要求"""
        tid = _current_trace.get()
        cls._records.append({
            "trace_id": tid, "step_name": step_name,
            "started_at": started_at, "ended_at": ended_at,
            "duration_ms": (ended_at - started_at) * 1000,
            "status": status, "detail": detail,
        })

    @classmethod
    def steps_for(cls, trace_id: str) -> list:
        return [r for r in cls._records if r["trace_id"] == trace_id]

    @classmethod
    def clear(cls):
        """仅供测试使用，清空记录"""
        cls._records = []


class step_span:
    """上下文管理器：with step_span("Planner.plan"): ... 自动记录起止时间与成功/失败状态"""

    def __init__(self, step_name: str):
        self.step_name = step_name
        self.started_at = None

    def __enter__(self):
        self.started_at = time.time()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        ended_at = time.time()
        status = "FAILED" if exc_type else "SUCCESS"
        detail = str(exc_val) if exc_val else ""
        Tracer.record_step(self.step_name, self.started_at, ended_at, status, detail)
        return False  # 不吞异常，记录完继续往上抛
