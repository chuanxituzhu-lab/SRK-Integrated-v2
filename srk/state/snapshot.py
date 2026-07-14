"""
srk/state/snapshot.py

对应 glossary.md 2.1节 State-class Artifact：WorkspaceSnapshot。
其余此前混在types.py里的Artifact（EffectGraph/ResourceGraph/CapabilityToken/
PatchProposal/TransactionPackage）已按DDD分层拆分到各自归属的模块：
  compiler/ir.py（统一IR）、security/token.py（Token）、kernel/transaction.py（事务）
本文件只保留真正属于"状态"这一层的东西，职责更清晰。

关键实现约束：WorkspaceSnapshot 使用 frozen dataclass，物理上禁止原地修改 —— 对应 INV-004
"""

from dataclasses import dataclass
from typing import Optional
import uuid


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass(frozen=True)
class WorkspaceSnapshot:
    snapshot_id: str
    version: str
    timestamp: float
    account_balance: float
    positions: dict
    open_orders: dict
    parent_snapshot_id: Optional[str] = None
    trigger_source: str = "unknown"   # RFC-001 §3 新增字段：谁触发了这次快照

    def describe(self) -> str:
        return (f"[Snapshot {self.snapshot_id} {self.version}] "
                f"balance={self.account_balance:.2f} positions={self.positions} "
                f"open_orders={list(self.open_orders.keys())}")
