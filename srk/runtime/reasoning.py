"""
srk/runtime/reasoning.py

对应 RFC-004（Planner/Executor/Reviewer）+ RFC-005（WorkspaceCommitGate/MergeEngine）。
Planner目前是"接收已算好的信号"的占位实现（RFC-004现状说明：SRK不负责"决策怎么想出来的"，
只负责"决策要不要被批准执行"）——若要接入LLM，应在Planner内部调用srk.ports.llm_port，
产出候选方案后仍必须走Executor→Reviewer这条不变的链路，见RFC-010 §9。
"""

from ..state.workspace import WorkspaceManager, WorkspaceSnapshot
from ..kernel.transaction import PatchProposal, _new_id
from ..observability.tracer import step_span


class Planner:
    def plan(self, symbol: str, side: str, reason: str) -> dict:
        return {"symbol": symbol, "side": side, "reason": reason}


class Executor:
    def build_patch_proposal(self, base_snapshot: WorkspaceSnapshot, ir_graph, capability_template,
                               description: str, compensation_plan: str,
                               conflict_group: str = None) -> PatchProposal:
        if not compensation_plan:
            raise ValueError("INV-009 违反：补偿方案未定义，拒绝生成 PatchProposal")
        return PatchProposal(
            proposal_id=_new_id(),
            description=description,
            ir_graph=ir_graph,
            capability_template=capability_template,
            compensation_plan=compensation_plan,
            base_snapshot_id=base_snapshot.snapshot_id,
            conflict_group=conflict_group,
        )


class ReviewerRejected(Exception):
    pass


class Reviewer:
    """validates PatchProposal —— 试点阶段必选（INV-007）"""
    enabled: bool = True

    def validate(self, proposal: PatchProposal) -> bool:
        if not self.enabled:
            raise RuntimeError("Reviewer被禁用状态未显式记录，违反 INV-007 附加条款")
        if proposal.capability_template.max_notional_usdt <= 0:
            raise ReviewerRejected("审核未通过：授权额度非法")
        return True


class MergeEngine:
    """RFC-005 §5：多个并发PatchProposal的冲突裁决"""

    def resolve(self, proposals: list, priority_lookup: dict = None) -> tuple:
        """
        返回 (幸存的proposal, 被丢弃的proposal列表, 是否需要人工裁决)
        priority_lookup: {conflict_group_value: priority_score}，分数越高优先级越高
        """
        groups = {}
        for p in proposals:
            if p.conflict_group:
                groups.setdefault(p.conflict_group, []).append(p)

        survivors, dropped = [], []
        needs_manual = False
        for group, plist in groups.items():
            if len(plist) == 1:
                survivors.append(plist[0])
                continue
            if priority_lookup:
                ranked = sorted(plist, key=lambda p: priority_lookup.get(p.proposal_id, 0), reverse=True)
                if priority_lookup.get(ranked[0].proposal_id, 0) > priority_lookup.get(ranked[1].proposal_id, 0):
                    survivors.append(ranked[0])
                    dropped.extend(ranked[1:])
                    continue
            needs_manual = True
            survivors.extend(plist)  # 无法自动裁决，全部交给Reviewer人工判断

        non_conflicting = [p for p in proposals if not p.conflict_group]
        return survivors + non_conflicting, dropped, needs_manual


class WorkspaceCommitGate:
    def __init__(self, workspace_manager: WorkspaceManager, reviewer: Reviewer):
        self.wm = workspace_manager
        self.reviewer = reviewer

    def commit(self, proposal: PatchProposal) -> WorkspaceSnapshot:
        with step_span("Reviewer.validate"):
            self.reviewer.validate(proposal)
        base = self.wm.history_manager.get(proposal.base_snapshot_id)
        with step_span("WorkspaceCommitGate.commit"):
            new_snap = self.wm.commit_new_snapshot(
                account_balance=base.account_balance,
                positions=base.positions,
                open_orders=base.open_orders,
                trigger_source="intent_commit",
            )
        return new_snap
