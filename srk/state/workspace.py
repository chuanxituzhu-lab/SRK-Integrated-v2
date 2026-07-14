"""
srk/state/workspace.py

对应 glossary.md 第2节 Control Plane。Manager-class四个组件：
Workspace Manager / Snapshot Manager / Version Manager / History Manager
关系（terminology.md 第2节）：
    Snapshot Manager   produces   Workspace Snapshot
    Version Manager    depends_on Snapshot Manager
    History Manager    consumes   Workspace Snapshot
"""

from .snapshot import WorkspaceSnapshot, _new_id
import time


class SnapshotManager:
    """负责生成新的 Workspace Snapshot —— INV-004: 只产出新快照，绝不修改旧快照"""

    def produce(self, account_balance, positions, open_orders, parent: WorkspaceSnapshot = None,
                trigger_source: str = "unknown") -> WorkspaceSnapshot:
        version = self._next_version(parent)
        return WorkspaceSnapshot(
            snapshot_id=_new_id(),
            version=version,
            timestamp=time.time(),
            account_balance=account_balance,
            positions=dict(positions),
            open_orders=dict(open_orders),
            parent_snapshot_id=parent.snapshot_id if parent else None,
            trigger_source=trigger_source,
        )

    def _next_version(self, parent: WorkspaceSnapshot):
        if parent is None:
            return "v1.0"
        major, minor = parent.version[1:].split(".")
        return f"v{major}.{int(minor) + 1}"


class VersionManager:
    """depends_on SnapshotManager：只记录版本演进关系，不生成快照本身"""

    def __init__(self):
        self.version_chain = []

    def register(self, snap: WorkspaceSnapshot):
        self.version_chain.append((snap.version, snap.snapshot_id))

    def version_at(self, version: str):
        for v, sid in self.version_chain:
            if v == version:
                return sid
        return None


class HistoryManager:
    """consumes Workspace Snapshot：维护完整历史轨迹，只读，不修改"""

    def __init__(self):
        self._store = {}
        self._rejection_events = []   # RFC-001 §4：拒绝事件记录

    def consume(self, snap: WorkspaceSnapshot):
        self._store[snap.snapshot_id] = snap

    def get(self, snapshot_id: str) -> WorkspaceSnapshot:
        return self._store.get(snapshot_id)

    def full_chain(self, snapshot_id: str):
        chain = []
        cur = self.get(snapshot_id)
        while cur is not None:
            chain.append(cur)
            cur = self.get(cur.parent_snapshot_id) if cur.parent_snapshot_id else None
        return list(reversed(chain))

    def record_rejection(self, based_on_snapshot_id: str, reason_code: str, detail: str):
        self._rejection_events.append({
            "event_id": _new_id(), "based_on_snapshot_id": based_on_snapshot_id,
            "rejected_at": time.time(), "reason_code": reason_code, "detail": detail,
        })

    def rejection_events_for(self, snapshot_id: str):
        return [e for e in self._rejection_events if e["based_on_snapshot_id"] == snapshot_id]


class WorkspaceManager:
    """wraps SnapshotManager/VersionManager/HistoryManager，对外提供统一入口"""

    def __init__(self):
        self.snapshot_manager = SnapshotManager()
        self.version_manager = VersionManager()
        self.history_manager = HistoryManager()
        self.current: WorkspaceSnapshot = None

    def bootstrap(self, account_balance, positions, open_orders) -> WorkspaceSnapshot:
        snap = self.snapshot_manager.produce(account_balance, positions, open_orders,
                                              parent=None, trigger_source="system_boot")
        self.version_manager.register(snap)
        self.history_manager.consume(snap)
        self.current = snap
        return snap

    def commit_new_snapshot(self, account_balance, positions, open_orders,
                              trigger_source: str = "unknown") -> WorkspaceSnapshot:
        new_snap = self.snapshot_manager.produce(account_balance, positions, open_orders,
                                                   parent=self.current, trigger_source=trigger_source)
        self.version_manager.register(new_snap)
        self.history_manager.consume(new_snap)
        self.current = new_snap
        return new_snap
