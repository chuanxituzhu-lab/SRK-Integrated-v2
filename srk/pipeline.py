"""
srk/pipeline.py

整合版核心编排器 —— 对应 terminology.md §8 的16步端到端关系链，
相对WS-001初版新增：Tracer全程记录、CAS存储引用、ExecutionSandbox+PolicyEngine
真实校验、MergeEngine冲突裁决可选接入。
"""

from .state.workspace import WorkspaceManager
from .compiler.compilers import EffectCompiler, ResourceCompiler, DependencyCompiler, CapabilityBuilder
from .compiler.ir import build_ir_graph
from .runtime.reasoning import Planner, Executor, Reviewer, WorkspaceCommitGate
from .kernel.transaction import TransactionBuilder
from .security.token import CapabilityIssuer
from .runtime.effect import CapabilityValidation, ResourceLeaseScheduler, WorkerPool, RetryEngine
from .adapters.exchange.mock_exchange_adapter import MockExchangeAdapter
from .storage.cas_engine import ContentAddressableStorage
from .observability.tracer import Tracer, step_span
from .observability.logger import srk_logger


class SRKPipeline:
    def __init__(self):
        self.wm = WorkspaceManager()
        self.effect_compiler = EffectCompiler()
        self.resource_compiler = ResourceCompiler()
        self.dependency_compiler = DependencyCompiler()
        self.capability_builder = CapabilityBuilder()
        self.planner = Planner()
        self.executor = Executor()
        self.reviewer = Reviewer()
        self.commit_gate = WorkspaceCommitGate(self.wm, self.reviewer)
        self.tx_builder = TransactionBuilder()
        self.capability_issuer = CapabilityIssuer()
        self.adapter = MockExchangeAdapter()
        self.validation = CapabilityValidation()
        self.lease_scheduler = ResourceLeaseScheduler()
        self.retry_engine = RetryEngine(self.adapter)
        self.worker_pool = WorkerPool(self.adapter, self.validation, self.lease_scheduler, self.retry_engine)
        self.cas = ContentAddressableStorage()

        self.wm.bootstrap(account_balance=1000.0, positions={}, open_orders={})

    def run_turtle_entry(self, symbol="ETHUSDT", side="long",
                          max_units=1.0, max_notional_usdt=500.0,
                          compensation_plan="若挂新止损单失败，重新挂回原止损单") -> dict:
        trace_id = Tracer.start_trace(f"turtle_entry_{symbol}")
        log = []

        with step_span("Planner.plan"):
            plan = self.planner.plan(symbol, side, reason="4H突破20日唐奇安通道上轨，ADX>25")
        log.append(f"1. Planner.plan -> {plan}")

        base_snapshot = self.wm.current
        log.append(f"2. 当前快照 -> {base_snapshot.describe()}")

        with step_span("EffectCompiler.compile"):
            effect_node = self.effect_compiler.compile("place_order", symbol, side)
        log.append(f"3. EffectCompiler.compile -> IRNode({effect_node.id}, {effect_node.execution_mode})")

        with step_span("ResourceCompiler.compile"):
            resource_node = self.resource_compiler.compile(symbol, max_units)
        log.append(f"4. ResourceCompiler.compile -> IRNode({resource_node.id})")

        ir_graph = build_ir_graph([effect_node, resource_node])
        # CAS落地：把这次决策的IR图内容存入CAS，root_hash可用于审计比对（RFC-011新应用）
        import json
        cas_hash = self.cas.put(json.dumps(
            [n.to_dict() for n in ir_graph.nodes.values()], sort_keys=True
        ).encode("utf-8"))
        log.append(f"5. IRGraph构建完成 -> root_hash={ir_graph.root_hash[:12]}... (CAS存证: {cas_hash[:12]}...)")

        with step_span("CapabilityBuilder.build"):
            cap_template = self.capability_builder.build(
                base_snapshot.snapshot_id, symbol, side, "place_order",
                max_units, max_notional_usdt, effect_node.execution_mode,
            )
        log.append(f"6. CapabilityBuilder.build -> Template({cap_template.template_id}) [模板态/Pure]")

        with step_span("Executor.build_patch_proposal"):
            proposal = self.executor.build_patch_proposal(
                base_snapshot, ir_graph, cap_template,
                description=f"{symbol} 海龟系统一入场({side})",
                compensation_plan=compensation_plan,
                conflict_group=f"{symbol}_direction",
            )
        log.append(f"7. Executor.build_patch_proposal -> PatchProposal({proposal.proposal_id})")

        committed_snapshot = self.commit_gate.commit(proposal)
        log.append(f"8-9. Reviewer通过 + WorkspaceCommit -> {committed_snapshot.describe()}")

        with step_span("TransactionBuilder.build"):
            tx_package = self.tx_builder.build(proposal, committed_snapshot.snapshot_id)
        log.append(f"10. TransactionBuilder.build -> TransactionPackage({tx_package.package_id})")

        with step_span("CapabilityIssuer.issue"):
            active_token = self.capability_issuer.issue(
                cap_template, committed_snapshot.snapshot_id, committed_snapshot.account_balance
            )
        log.append(f"11-12. CapabilityIssuer.issue -> ActiveToken({active_token.token_id}) [生效态/Impure]")

        result = self.worker_pool.execute_order(active_token, committed_snapshot.account_balance)
        log.append(f"13-15. WorkerPool.execute_order -> {result}")

        final_snapshot = self.wm.commit_new_snapshot(
            account_balance=committed_snapshot.account_balance,
            positions={**committed_snapshot.positions, symbol: max_units},
            open_orders=committed_snapshot.open_orders,
            trigger_source=f"result_commit:{trace_id}",
        )
        log.append(f"16. 反馈闭环 -> 最终快照 {final_snapshot.describe()}")

        return {
            "trace_id": trace_id, "log": log, "result": result,
            "final_snapshot": final_snapshot,
            "trace_steps": Tracer.steps_for(trace_id),
        }
