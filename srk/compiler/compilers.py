"""
srk/compiler/compilers.py

对应 RFC-002。基于 srk/compiler/ir.py 的统一IR重写 Effect/Resource/Dependency Compiler，
不再各自产出独立的EffectGraph/ResourceGraph类，全部落在同一个IRGraph里（解决OQ-6）。
"""

from .ir import IRNode, _new_id
from ..security.token import CapabilityTokenTemplate


class EffectCompiler:
    """产出EFFECT类型的IRNode。direct/soft_exec判定规则见RFC-002 §3.2"""

    # 风控类持续监控动作，一律标记soft_exec，不因运行时Adapter能力探测结果而改变
    # （RFC-002 §3.2 补充规则；RFC-007 §3 "永久性并行架构"决策的编译期落实）
    SOFT_EXEC_OPCODES = {"register_stop_monitor", "place_stop_order", "cancel_stop_order"}

    def compile(self, action: str, symbol: str, side: str, extra_params: dict = None) -> IRNode:
        execution_mode = "soft_exec" if action in self.SOFT_EXEC_OPCODES else "direct"
        return IRNode(
            id=_new_id(),
            effect_class="EFFECT",
            opcode=action,
            resource_uri=f"api://exchange/{symbol}",
            execution_mode=execution_mode,
            params={"symbol": symbol, "side": side, **(extra_params or {})},
        )


class ResourceCompiler:
    """产出RESOURCE类型的IRNode。不重新计算仓位大小，只如实转译策略层已给出的需求（RFC-002 §4）"""

    def compile(self, symbol: str, units_required: float) -> IRNode:
        return IRNode(
            id=_new_id(),
            effect_class="RESOURCE",
            opcode="position_slot",
            resource_uri=f"resource://position/{symbol}",
            params={"symbol": symbol, "units_required": units_required},
        )


class DependencyCompiler:
    """产出DEPENDENCY_EDGE类型的IRNode，依赖必须显式声明，不自动推断（RFC-002 §5.1）"""

    def declare(self, before_node_id: str, after_node_id: str) -> IRNode:
        return IRNode(
            id=_new_id(),
            effect_class="DEPENDENCY_EDGE",
            opcode="depends_on",
            resource_uri="",
            params={"before": before_node_id, "after": after_node_id},
        )

    def check_no_cycle(self, edges: list) -> bool:
        """最简环检测：基于edges构建有向图，DFS查环（RFC-002 §5.2）"""
        graph = {}
        for e in edges:
            graph.setdefault(e.params["after"], []).append(e.params["before"])
        visited, stack = set(), set()

        def dfs(node):
            if node in stack:
                return False  # 发现环
            if node in visited:
                return True
            visited.add(node)
            stack.add(node)
            for nxt in graph.get(node, []):
                if not dfs(nxt):
                    return False
            stack.remove(node)
            return True

        return all(dfs(n) for n in list(graph.keys()))


class CapabilityBuilder:
    """produces CapabilityTokenTemplate —— Pure侧，模板态（RFC-002 §... / RFC-003 §3.1）"""

    def build(self, snapshot_id: str, symbol: str, side: str, action_type: str,
              max_units: float, max_notional_usdt: float, execution_mode: str,
              price_bound: float = None) -> CapabilityTokenTemplate:
        return CapabilityTokenTemplate(
            template_id=_new_id(),
            symbol=symbol,
            side=side,
            action_type=action_type,
            max_units=max_units,
            max_notional_usdt=max_notional_usdt,
            price_bound=price_bound,
            execution_mode=execution_mode,
            created_from_snapshot_id=snapshot_id,
        )
