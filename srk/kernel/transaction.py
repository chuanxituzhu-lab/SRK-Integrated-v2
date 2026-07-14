"""
srk/kernel/transaction.py

对应 RFC-005（PatchProposal）、RFC-006 §5（TransactionPackage/TransactionBuilder）。
基于统一IR（srk/compiler/ir.py）重写，PatchProposal不再分别持有effect_graph/
resource_graph，而是持有一个ir_graph，通过.effect_nodes()/.resource_nodes()取用。
"""

from dataclasses import dataclass
from typing import Optional
import uuid

from ..compiler.ir import IRGraph
from ..security.token import CapabilityTokenTemplate


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass(frozen=True)
class PatchProposal:
    proposal_id: str
    description: str
    ir_graph: IRGraph
    capability_template: CapabilityTokenTemplate
    compensation_plan: str   # INV-009：执行前必须已定义补偿方案
    base_snapshot_id: str
    conflict_group: Optional[str] = None   # RFC-005 §5.1，Merge Engine冲突判定用


@dataclass(frozen=True)
class TransactionPackage:
    package_id: str
    proposal: PatchProposal
    committed_snapshot_id: str
    execution_mode: str   # "direct" | "soft_exec"（RFC-006 §5）


class TransactionBuilder:
    def build(self, proposal: PatchProposal, committed_snapshot_id: str) -> TransactionPackage:
        effect_nodes = proposal.ir_graph.effect_nodes()
        execution_mode = effect_nodes[0].execution_mode if effect_nodes else "direct"
        return TransactionPackage(
            package_id=_new_id(),
            proposal=proposal,
            committed_snapshot_id=committed_snapshot_id,
            execution_mode=execution_mode,
        )
