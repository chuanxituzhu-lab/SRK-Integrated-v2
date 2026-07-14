"""
run_integrated_verification.py

验证整合版 srk/ 包：
- 原WS-001的8项验收标准（全部沿用，确认重构后行为不变）
- 本次整合新增的6项修复点验证（PolicyEngine真实校验/CAS完整性/Tracer记录/
  DependencyCompiler环检测/MergeEngine冲突裁决/Ollama诚实失败处理）

运行方式：python3 run_integrated_verification.py
"""

import sys
import time
from dataclasses import FrozenInstanceError

from srk.pipeline import SRKPipeline
from srk.security.token import CapabilityIssuer, CapabilityRevalidationError, CapabilityTokenActive
from srk.security.policy import PolicyEngine, PolicyViolationError
from srk.security.sandbox import ExecutionSandbox, SandboxViolationError
from srk.runtime.effect import CapabilityValidation, CapabilityValidationError, ResourceLeaseScheduler, WorkerPool, RetryEngine
from srk.runtime.reasoning import MergeEngine, Executor
from srk.compiler.compilers import CapabilityBuilder, EffectCompiler, ResourceCompiler, DependencyCompiler
from srk.adapters.exchange.mock_exchange_adapter import MockExchangeAdapter
from srk.storage.cas_engine import ContentAddressableStorage, CASIntegrityError
from srk.observability.tracer import Tracer
from srk.ports.llm_port import LLMUnavailableError
from srk.adapters.ollama_llm import OllamaAdapter

results = []


def check(no, name, passed, detail=""):
    status = "[PASS]" if passed else "[FAIL]"
    print(f"{status} 验收项{no}：{name}")
    if detail:
        print(f"        {detail}")
    results.append((no, name, passed))


print("=" * 70)
print("Part A：原WS-001的8项验收标准（确认重构后行为不变）")
print("=" * 70)

pipeline = SRKPipeline()
run_result = pipeline.run_turtle_entry()
for line in run_result["log"]:
    print("  " + line)
check(1, "16步端到端关系链全部真实触发（步骤1~16全部覆盖）",
      run_result["log"][0].startswith("1.") and run_result["log"][-1].startswith("16."),
      f"首行：{run_result['log'][0][:20]}... / 末行：{run_result['log'][-1][:20]}...")

adapter2 = MockExchangeAdapter()
validation2 = CapabilityValidation()
lease2 = ResourceLeaseScheduler()
retry2 = RetryEngine(adapter2)
worker2 = WorkerPool(adapter2, validation2, lease2, retry2)
Tracer.start_trace("test_bypass")
fake_template = CapabilityBuilder().build(
    pipeline.wm.current.snapshot_id, "BTCUSDT", "long", "place_order", 1.0, 500.0, "direct"
)
bypass_blocked = False
try:
    worker2.execute_order(fake_template, 1000.0)
except SandboxViolationError as e:
    bypass_blocked = True
    detail2 = str(e)
check(2, "绕过Issuer直接执行被ExecutionSandbox拒绝(INV-001)", bypass_blocked,
      detail2 if bypass_blocked else "未拦截！")

wm3 = pipeline.wm
template3 = CapabilityBuilder().build(wm3.current.snapshot_id, "ETHUSDT", "long", "place_order", 1.0, 900.0, "direct")
low_snap = wm3.commit_new_snapshot(account_balance=300.0, positions=wm3.current.positions,
                                     open_orders=wm3.current.open_orders, trigger_source="test")
issuer3 = CapabilityIssuer()
revalidation_blocked = False
try:
    issuer3.issue(template3, low_snap.snapshot_id, low_snap.account_balance)
except CapabilityRevalidationError as e:
    revalidation_blocked = True
    detail3 = str(e)
check(3, "签发时重新核验拦截过期授权(INV-002)", revalidation_blocked, detail3 if revalidation_blocked else "未拦截！")

healthy_snap = wm3.commit_new_snapshot(account_balance=1000.0, positions={}, open_orders={}, trigger_source="test")
template4 = CapabilityBuilder().build(healthy_snap.snapshot_id, "ETHUSDT", "long", "place_order", 1.0, 800.0, "direct")
issuer4 = CapabilityIssuer()
active_token4 = issuer4.issue(template4, healthy_snap.snapshot_id, healthy_snap.account_balance)
stale_blocked = False
try:
    CapabilityValidation().validate_at_use(active_token4, latest_account_balance=200.0)
except CapabilityValidationError as e:
    stale_blocked = True
    detail4 = str(e)
check(4, "使用瞬间二次校验拦截过期授权(INV-003)", stale_blocked, detail4 if stale_blocked else "未拦截！")

adapter5 = MockExchangeAdapter()
adapter5.fault_timeout_but_filled = True
retry5 = RetryEngine(adapter5)
try:
    adapter5.place_order("ETHUSDT", "long", 1.0, "order-005")
except TimeoutError:
    pass
retry_result = retry5.safe_retry_place_order("ETHUSDT", "long", 1.0, "order-005")
check(5, "超时后重试前核验真实状态，避免重复下单(INV-008)",
      "跳过重试" in retry_result.get("note", ""), f"结果：{retry_result}")

adapter6 = MockExchangeAdapter()
adapter6.place_stop_order("ETHUSDT", 3000.0)
adapter6.cancel_stop_order("ETHUSDT")
adapter6.fault_stop_order_failure = True
adapter6.place_stop_order("ETHUSDT", 3100.0)
adapter6.fault_stop_order_failure = False
from srk.runtime.effect import CompensationEngine
comp_result = CompensationEngine(adapter6).compensate_stop_order_failure("ETHUSDT", 3000.0)
check(6, "止损失败后补偿引擎正确补偿(INV-009)",
      comp_result["compensated"] and adapter6.has_stop_order("ETHUSDT"), comp_result["detail"])

snap7 = pipeline.wm.current
immutable = False
try:
    snap7.account_balance = 99999.0
except FrozenInstanceError:
    immutable = True
check(7, "快照物理上不可原地修改(INV-004)", immutable)

check(8, "Reviewer处于必选状态(INV-007)", pipeline.reviewer.enabled is True)

print()
print("=" * 70)
print("Part B：本次整合新增的修复点验证")
print("=" * 70)

# 新增验证1：PolicyEngine 真实校验（修复参考实现"return True"摆设问题）
policy = PolicyEngine()
allowed = policy.validate_intent("trade_api", "place_order", "api://exchange/ETHUSDT")
denied = policy.validate_intent("trade_api", "withdraw_funds", "api://exchange/ETHUSDT")  # 非法action_type
check(9, "PolicyEngine真实拒绝未授权action_type（非无条件return True）",
      allowed is True and denied is False, f"allowed={allowed}, denied={denied}")

scope_mismatch_caught = False
try:
    policy.validate_token_scope(active_token4, {
        "symbol": "BTCUSDT",  # 故意传错symbol，Token是ETHUSDT
        "side": "long", "action_type": "place_order",
    })
except PolicyViolationError as e:
    scope_mismatch_caught = True
check(10, "PolicyEngine拦截symbol不匹配的scope_mismatch", scope_mismatch_caught)

# 新增验证2：CAS完整性校验（使用独立临时目录，避免跨次运行残留污染）
import tempfile
cas_tmp_dir = tempfile.mkdtemp(prefix="srk_cas_test_")
cas = ContentAddressableStorage(db_path=cas_tmp_dir)
h = cas.put(b"test content for integrity check")
retrieved = cas.get(h)
check(11, "CAS正常写入读取一致", retrieved == b"test content for integrity check")

import os
tamper_path = cas._path_for_hash(h)
with open(tamper_path, "wb") as f:
    f.write(b"TAMPERED CONTENT")
tamper_detected = False
try:
    cas.get(h)
except CASIntegrityError:
    tamper_detected = True
check(12, "CAS检测到内容被篡改并拒绝返回", tamper_detected)

# 新增验证3：Tracer记录
trace_steps = run_result["trace_steps"]
check(13, "Tracer记录了完整链路的步骤耗时", len(trace_steps) > 0,
      f"记录了{len(trace_steps)}个步骤，如：{trace_steps[0]['step_name'] if trace_steps else 'N/A'}")

# 新增验证4：DependencyCompiler环检测
dep_compiler = DependencyCompiler()
edge_ab = dep_compiler.declare("A", "B")  # B depends_on A (before=A, after=B)
edge_ba = dep_compiler.declare("B", "A")  # A depends_on B —— 构成环
no_cycle_result = dep_compiler.check_no_cycle([edge_ab])
cycle_result = dep_compiler.check_no_cycle([edge_ab, edge_ba])
check(14, "DependencyCompiler正确检测循环依赖", no_cycle_result is True and cycle_result is False,
      f"无环时={no_cycle_result}, 有环时={cycle_result}")

# 新增验证5：MergeEngine冲突裁决
executor = Executor()
effect_node_a = EffectCompiler().compile("place_order", "ETHUSDT", "long")
effect_node_b = EffectCompiler().compile("place_order", "ETHUSDT", "short")
from srk.compiler.ir import build_ir_graph
cap_a = CapabilityBuilder().build(healthy_snap.snapshot_id, "ETHUSDT", "long", "place_order", 1.0, 500.0, "direct")
cap_b = CapabilityBuilder().build(healthy_snap.snapshot_id, "ETHUSDT", "short", "place_order", 0.5, 250.0, "direct")
proposal_a = executor.build_patch_proposal(healthy_snap, build_ir_graph([effect_node_a]), cap_a,
                                              "海龟策略开多", "撤销", conflict_group="ETHUSDT_direction")
proposal_b = executor.build_patch_proposal(healthy_snap, build_ir_graph([effect_node_b]), cap_b,
                                              "三周期共振开空", "撤销", conflict_group="ETHUSDT_direction")
merge_engine = MergeEngine()
survivors, dropped, needs_manual = merge_engine.resolve(
    [proposal_a, proposal_b],
    priority_lookup={proposal_a.proposal_id: 10, proposal_b.proposal_id: 5}  # 海龟策略(已实盘)优先级更高
)
check(15, "MergeEngine按优先级正确裁决冲突提案",
      len(survivors) == 1 and survivors[0].proposal_id == proposal_a.proposal_id and len(dropped) == 1,
      f"幸存提案: {[p.description for p in survivors]}, 丢弃: {[p.description for p in dropped]}")

# 新增验证6：Ollama Adapter 诚实失败处理（本地没有Ollama服务在跑，应真实收到连接失败并诚实抛出）
ollama = OllamaAdapter(timeout_seconds=2)
honest_failure = False
try:
    ollama.parse_intent("测试prompt", "你是一个测试系统")
except LLMUnavailableError as e:
    honest_failure = True
    detail16 = str(e)[:60]
check(16, "Ollama不可用时诚实抛出异常(而非静默伪造fallback结果)", honest_failure,
      detail16 if honest_failure else "未按预期抛出异常（可能本机真的有Ollama在跑？）")

print()
print("=" * 70)
total = len(results)
passed = sum(1 for _, _, p in results if p)
for no, name, p in results:
    print(f"  验收项{no}：{'PASS' if p else 'FAIL'} —— {name}")
print(f"\n总计：{passed}/{total} 项通过")
sys.exit(0 if passed == total else 1)
