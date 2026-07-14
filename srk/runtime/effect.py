"""
srk/runtime/effect.py

对应 RFC-007。WorkerPool 现在真正调用 ExecutionSandbox（INV-001类型检查）
和 PolicyEngine（RFC-003 §5作用域校验），而不是只做内联的isinstance检查——
这是本次整合相对WS-001初版的关键加固点。
"""

from dataclasses import dataclass
import time

from ..security.token import CapabilityTokenActive
from ..security.sandbox import ExecutionSandbox
from ..security.policy import PolicyEngine
from ..observability.tracer import step_span, Tracer
from ..observability.logger import srk_logger


class CapabilityValidationError(Exception):
    pass


class CapabilityValidation:
    def validate_at_use(self, token: CapabilityTokenActive, latest_account_balance: float) -> None:
        if token.used:
            raise CapabilityValidationError("Token已被使用，Single-use令牌不可重复使用")
        if time.time() > token.expires_at:
            raise CapabilityValidationError(
                f"INV-003拦截：Token已超过T_revalidate窗口(expires_at={token.expires_at})，判定失效"
            )
        if latest_account_balance < token.max_notional_usdt:
            raise CapabilityValidationError(
                f"INV-003拦截：使用瞬间账户余额({latest_account_balance:.2f})"
                f"已不足以覆盖令牌授权额度({token.max_notional_usdt:.2f})"
            )


@dataclass
class ResourceLease:
    lease_id: str
    symbol: str
    units: float
    granted_at: float


class ResourceLeaseScheduler:
    """RFC-007 §6：单symbol互斥 + 全局仓位上限(GLOBAL_MAX_UNITS)"""

    def __init__(self, global_max_units: float = 12.0):
        self._active_leases = {}
        self.global_max_units = global_max_units

    def acquire(self, symbol: str, units: float) -> ResourceLease:
        if symbol in self._active_leases:
            raise RuntimeError(f"INV-010拦截：symbol={symbol}已存在活跃资源租约，拒绝并发重复占用")
        current_total = sum(l.units for l in self._active_leases.values())
        if current_total + units > self.global_max_units:
            raise RuntimeError(
                f"INV-010拦截：全局仓位({current_total}+{units})将超过上限({self.global_max_units})"
            )
        import uuid
        lease = ResourceLease(lease_id=uuid.uuid4().hex[:12], symbol=symbol,
                                units=units, granted_at=time.time())
        self._active_leases[symbol] = lease
        return lease

    def release(self, symbol: str):
        self._active_leases.pop(symbol, None)


class RetryEngine:
    """INV-008：重试前必须先核验真实执行状态"""

    def __init__(self, adapter):
        self.adapter = adapter

    def safe_retry_place_order(self, symbol, side, units, client_order_id):
        real_status = self.adapter.query_order_status(client_order_id)
        if real_status == "FILLED":
            return {"client_order_id": client_order_id, "status": "FILLED",
                     "note": "INV-008生效：检测到订单实际已成交，跳过重试"}
        return self.adapter.place_order(symbol, side, units, client_order_id)


class CompensationEngine:
    """INV-009：按预定义补偿方案执行，覆盖RFC-008定义的通用Saga逆序执行"""

    def __init__(self, adapter):
        self.adapter = adapter

    def compensate_stop_order_failure(self, symbol, original_stop_price):
        result = self.adapter.place_stop_order(symbol, original_stop_price)
        if result.get("status") == "ACCEPTED":
            return {"compensated": True, "detail": "已按预定义补偿方案重新挂回原止损单"}
        return {"compensated": False, "detail": "补偿动作本身也失败，需人工介入告警"}


class WorkerPool:
    """
    consumes 资源租约 + 已二次校验的Token，triggers Adapter调用。
    集成 ExecutionSandbox（INV-001类型强检查）与 PolicyEngine（RFC-003 §5作用域校验）——
    这是相对WS-001初版最重要的加固：不再是内联的isinstance判断，
    而是委托给两个职责单一、可独立测试的安全组件。
    """

    def __init__(self, adapter, validation: CapabilityValidation,
                 lease_scheduler: ResourceLeaseScheduler, retry_engine: RetryEngine):
        self.adapter = adapter
        self.validation = validation
        self.lease_scheduler = lease_scheduler
        self.retry_engine = retry_engine
        self.sandbox = ExecutionSandbox()
        self.policy = PolicyEngine()

    def execute_order(self, token, latest_account_balance: float) -> dict:
        with step_span("ExecutionSandbox.admit"):
            token = self.sandbox.admit(token)  # INV-001

        with step_span("CapabilityValidation.validate_at_use"):
            self.validation.validate_at_use(token, latest_account_balance)  # INV-003

        with step_span("PolicyEngine.validate_token_scope"):
            self.policy.validate_token_scope(token, {
                "symbol": token.symbol, "side": token.side, "action_type": token.action_type,
                "units": token.max_units, "notional_usdt": token.max_notional_usdt,
            })

        with step_span("ResourceLeaseScheduler.acquire"):
            self.lease_scheduler.acquire(token.symbol, token.max_units)  # INV-010

        import uuid
        client_order_id = uuid.uuid4().hex[:12]
        try:
            with step_span("Adapter.place_order"):
                result = self.adapter.place_order(token.symbol, token.side, token.max_units, client_order_id)
        except TimeoutError:
            with step_span("RetryEngine.safe_retry_place_order"):
                result = self.retry_engine.safe_retry_place_order(
                    token.symbol, token.side, token.max_units, client_order_id
                )
        finally:
            self.lease_scheduler.release(token.symbol)

        token.mark_used()
        srk_logger.info("ORDER_EXECUTED", Tracer.get_current_trace_id(),
                          symbol=token.symbol, result=result)
        return result
