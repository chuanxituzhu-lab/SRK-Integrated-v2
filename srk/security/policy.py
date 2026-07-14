"""
srk/security/policy.py

对应 RFC-003 §5（Token作用域语义）。

修复说明：参考实现中的PolicyEngine.validate_intent()无条件`return True`，
注释写着"贯通测试阶段默认放行"——这和大鹏止损逻辑被发现"纯属摆设"是同一类问题：
一个名字叫PolicyEngine、看起来在做安全校验的组件，实际上什么都没拦截。
本文件的PolicyEngine是真正执行校验的实现，不是占位符。
"""

from dataclasses import dataclass
from typing import Set
from ..security.token import CapabilityTokenActive


class PolicyViolationError(Exception):
    """请求参数与Token作用域不匹配时抛出（RFC-003 §5，"scope_mismatch"类错误）"""
    pass


@dataclass(frozen=True)
class AccessPolicy:
    allowed_action_types: Set[str]
    allowed_symbol_prefixes: Set[str]   # 如 {"api://exchange/"}，防止Token被用到非预期的资源域


class PolicyEngine:
    """
    真正执行两层校验：
    1. 全局策略层：这个action_type/resource_uri前缀是否属于本策略引擎允许的范围
       （对应forge_srk原意图——按trade_api/system_log这类策略分组做粗粒度限制）
    2. Token作用域层：实际请求参数是否与Token字段逐一匹配（RFC-003 §5的核心校验）
    任一层不满足，validate_intent()必须返回False并附带明确原因，不允许无条件放行。
    """

    def __init__(self):
        self._policies = {
            "trade_api": AccessPolicy(
                allowed_action_types={"place_order", "cancel_order", "place_stop_order", "cancel_stop_order"},
                allowed_symbol_prefixes={"api://exchange/"},
            ),
        }

    def validate_intent(self, policy_group: str, action_type: str, resource_uri: str) -> bool:
        policy = self._policies.get(policy_group)
        if policy is None:
            return False  # 未知策略分组，默认拒绝（安全默认值：拒绝优于误放行）
        if action_type not in policy.allowed_action_types:
            return False
        if not any(resource_uri.startswith(p) for p in policy.allowed_symbol_prefixes):
            return False
        return True

    def validate_token_scope(self, token: CapabilityTokenActive, request_params: dict) -> None:
        """
        RFC-003 §5：Worker Pool调用Adapter前，实际请求参数必须与Token字段逐一匹配。
        不匹配则抛出PolicyViolationError（scope_mismatch类错误），而非静默放行或静默拦截。
        """
        checks = [
            ("symbol", token.symbol, request_params.get("symbol")),
            ("side", token.side, request_params.get("side")),
            ("action_type", token.action_type, request_params.get("action_type")),
        ]
        for field_name, expected, actual in checks:
            if expected != actual:
                raise PolicyViolationError(
                    f"scope_mismatch: 字段'{field_name}'期望值={expected}，实际请求值={actual}，"
                    f"Token(id={token.token_id})与实际请求不匹配，拒绝执行"
                )
        req_units = request_params.get("units", 0)
        if req_units > token.max_units:
            raise PolicyViolationError(
                f"scope_mismatch: 请求units({req_units})超过Token授权上限({token.max_units})"
            )
        req_notional = request_params.get("notional_usdt", 0)
        if req_notional > token.max_notional_usdt:
            raise PolicyViolationError(
                f"scope_mismatch: 请求名义金额({req_notional})超过Token授权上限({token.max_notional_usdt})"
            )
        if token.price_bound is not None:
            req_price = request_params.get("price")
            if req_price is not None and req_price > token.price_bound:
                raise PolicyViolationError(
                    f"scope_mismatch: 请求价格({req_price})超过Token价格边界({token.price_bound})"
                )
