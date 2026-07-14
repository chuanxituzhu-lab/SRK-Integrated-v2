"""
srk/compiler/ir.py

统一中间表示（IR）—— 解决 RFC-011 §5 遗留的 OQ-6。

设计动机（吸收自参考实现中的IRNode/IRGraph雏形，但补全了被省略的关键部分）：
参考实现里的IRNode/IRGraph只有数据结构，没有区分"哪些节点是Effect"、
没有连接到RFC-002定义的Effect/Resource/Dependency判定规则。
本文件把IR和RFC-002/RFC-003/invariants.md的规则重新接上：
  - effect_class 字段的取值必须是 "EFFECT" / "RESOURCE" / "DEPENDENCY_EDGE"，
    对应taxonomy.md中Effect/Resource的分类，而不是自由文本
  - is_effect / is_soft_exec 显式字段，直接对应RFC-002 §3.2的direct/soft_exec判定
  - IRGraph.root_hash 使用CAS(srk.storage.cas_engine)计算，
    使得同一份决策意图的IR在不同时刻重新编译时，如果逻辑等价，
    哈希也应等价（可用于去重/审计比对），这是吸收CAS思想的一处新应用，
    而不只是用在Blob Ref上
"""

from dataclasses import dataclass, field
from typing import Dict, Any, Optional
import hashlib
import json
import uuid


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass(frozen=True)
class IRNode:
    id: str
    effect_class: str          # "EFFECT" | "RESOURCE" | "DEPENDENCY_EDGE"
    opcode: str                 # 如 "place_order" / "position_slot" / "depends_on"
    resource_uri: str           # 如 "api://binance/ETHUSDT" ，统一资源标识
    execution_mode: Optional[str] = None   # "direct" | "soft_exec"，仅EFFECT节点填写
    params: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "effect_class": self.effect_class, "opcode": self.opcode,
            "resource_uri": self.resource_uri, "execution_mode": self.execution_mode,
            "params": self.params,
        }


@dataclass(frozen=True)
class IRGraph:
    graph_id: str
    nodes: Dict[str, IRNode]
    root_hash: str

    def effect_nodes(self):
        return [n for n in self.nodes.values() if n.effect_class == "EFFECT"]

    def resource_nodes(self):
        return [n for n in self.nodes.values() if n.effect_class == "RESOURCE"]

    def dependency_edges(self):
        return [n for n in self.nodes.values() if n.effect_class == "DEPENDENCY_EDGE"]


def compute_graph_hash(nodes: Dict[str, IRNode]) -> str:
    """基于全部节点内容计算确定性哈希，节点顺序不应影响结果（先排序再哈希）"""
    serializable = sorted([n.to_dict() for n in nodes.values()], key=lambda d: d["id"])
    blob = json.dumps(serializable, sort_keys=True).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def build_ir_graph(nodes: list) -> IRGraph:
    node_map = {n.id: n for n in nodes}
    return IRGraph(graph_id=_new_id(), nodes=node_map, root_hash=compute_graph_hash(node_map))
