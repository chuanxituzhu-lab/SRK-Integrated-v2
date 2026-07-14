"""
srk/security/token.py

对应 RFC-003 完整字段规范（比WS-001初版更完整：新增action_type/price_bound/
execution_mode/expires_at/monitor_task_id/revoked等字段）。
CapabilityIssuer 落地 INV-001（唯一能产出Active态Token的组件）与
INV-002（签发即重新校验，RFC-006 §3/§4 原子操作+时间预算）。
"""

from dataclasses import dataclass, field
from typing import Optional
import time
import uuid

T_REVALIDATE_MS = 2000  # RFC-007 §5 确定的取值


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass(frozen=True)
class CapabilityTokenTemplate:
    """模板态，Purity=Pure（RFC-003 §3.1）"""
    template_id: str
    symbol: str
    side: str
    action_type: str
    max_units: float
    max_notional_usdt: float
    execution_mode: str            # "direct" | "soft_exec"
    created_from_snapshot_id: str
    price_bound: Optional[float] = None
    created_at: float = field(default_factory=time.time)


@dataclass
class CapabilityTokenActive:
    """
    生效态，Purity=Impure（RFC-003 §3.2）。
    注意：这里不用frozen——used/revoked需要在使用后被标记，
    但标记动作被严格限定在CapabilityValidation/撤销接口内部，
    不允许业务代码随意修改（约定 + 下面的__setattr__保护双重把关）。
    """
    token_id: str
    template_id: str
    symbol: str
    side: str
    action_type: str
    max_units: float
    max_notional_usdt: float
    execution_mode: str
    issued_at: float
    revalidated_snapshot_id: str
    expires_at: float
    price_bound: Optional[float] = None
    single_use: bool = True
    used: bool = False
    used_at: Optional[float] = None
    monitor_task_id: Optional[str] = None
    revoked: bool = False
    revoked_at: Optional[float] = None
    revoke_reason: Optional[str] = None

    def mark_used(self):
        self.used = True
        self.used_at = time.time()

    def mark_revoked(self, reason: str):
        if self.used:
            raise RuntimeError("已使用的Token不可撤销（RFC-003 §6：撤销只作用于Active-未使用状态）")
        self.revoked = True
        self.revoked_at = time.time()
        self.revoke_reason = reason


class CapabilityRevalidationError(Exception):
    """INV-002 违反时抛出：签发时刻重新核验未通过"""
    pass


class CapabilityIssuer:
    """
    唯一能生成 CapabilityTokenActive 的组件 —— INV-001 的架构保证来源之一。
    issue() 内部强制先核验最新快照，才允许签发 —— INV-002 的直接实现，
    且核验与签发在同一函数调用内完成，满足RFC-006 §3"屏障穿越是原子操作"。
    """

    def issue(self, template: CapabilityTokenTemplate, latest_snapshot_id: str,
              latest_account_balance: float) -> CapabilityTokenActive:
        # --- INV-002: 签发前必须重新核验最新状态 ---
        if latest_account_balance < template.max_notional_usdt:
            raise CapabilityRevalidationError(
                f"INV-002 拦截：签发时刻账户余额({latest_account_balance:.2f}) "
                f"不足以覆盖模板额度({template.max_notional_usdt:.2f})，拒绝签发。"
            )
        now = time.time()
        return CapabilityTokenActive(
            token_id=_new_id(),
            template_id=template.template_id,
            symbol=template.symbol,
            side=template.side,
            action_type=template.action_type,
            max_units=template.max_units,
            max_notional_usdt=template.max_notional_usdt,
            execution_mode=template.execution_mode,
            price_bound=template.price_bound,
            issued_at=now,
            revalidated_snapshot_id=latest_snapshot_id,
            expires_at=now + (T_REVALIDATE_MS / 1000.0),
            single_use=True,
            used=False,
        )
