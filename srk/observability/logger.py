"""
srk/observability/logger.py

对应 RFC-011 §4.4。结构化JSON Lines日志，便于按字段过滤查询，
而非自由文本日志（避免排查问题时要写正则去解析日志）。
"""

import json
import time
import sys


class EntropyLogger:
    def __init__(self, stream=None):
        self.stream = stream or sys.stdout

    def _emit(self, level: str, event: str, trace_id: str, **kwargs):
        record = {"ts": time.time(), "level": level, "event": event, "trace_id": trace_id, **kwargs}
        # 旁路原则（RFC-011 §4.4）：日志写入失败不应影响主流程，这里用try/except兜底
        try:
            self.stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def info(self, event: str, trace_id: str = "", **kwargs):
        self._emit("INFO", event, trace_id, **kwargs)

    def warning(self, event: str, trace_id: str = "", **kwargs):
        self._emit("WARNING", event, trace_id, **kwargs)

    def error(self, event: str, trace_id: str = "", **kwargs):
        self._emit("ERROR", event, trace_id, **kwargs)


srk_logger = EntropyLogger()
