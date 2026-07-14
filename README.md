# SRK 整合版（v2）—— 取其精华，去其糟粕

本目录是把 **16份规范文档（glossary~RFC-011）+ WS-001已验证代码** 与
**参考实现（forge_srk，采用DDD风格目录）** 两条线合并后的成果。
不是简单复制任何一边，而是逐个组件比对后，取真正验证过的逻辑，
弃掉占位/摆设/破坏性的部分。

## 一句话总结

**目录分层学参考实现（更清晰、更接近未来大鹏/工程agent接入时的模块划分），
内部逻辑用WS-001已验证的（真正实现了16步链条和10条不变量），
两边都不合格的地方（安全摆设、静默失败、目录自毁脚本）一律不采用，重新实现。**

## 从参考实现吸收的部分（精华）

| 来源 | 吸收内容 | 落地位置 |
|------|---------|---------|
| `storage/cas_engine.py`的思路 | 内容寻址存储 | `srk/storage/cas_engine.py`（**真实实现**put/get/完整性校验，参考实现只有空的`__init__`） |
| `observability/{logger,tracer}.py`的思路 | trace_id贯穿链路 | `srk/observability/tracer.py`（**真实记录**每步耗时，参考实现只生成ID不记录内容） |
| `compiler/ir.py`的思路 | 统一中间表示 | `srk/compiler/ir.py`（解决了RFC-011遗留的OQ-6，Effect/Resource/Dependency统一为IRNode） |
| `ports/llm_port.py` + `adapters/ollama_llm.py`的分层思路 | LLM必须走Port/Adapter，不进内核 | `srk/ports/llm_port.py` + `srk/adapters/ollama_llm.py`（**改用标准库urllib**，去掉aiohttp依赖；**失败时诚实抛异常**，不是静默fallback） |
| DDD目录分层本身 | kernel/runtime/security/state/storage/observability/ports/adapters/interfaces | 完整采用，作为最终目录结构 |

## 从参考实现拒绝采用的部分（糟粕，及具体原因）

| 问题 | 参考实现的做法 | 本次的处理 |
|------|---------------|-----------|
| **`GHOST_DIRS`包含"specs"** | 一个脚本，运行即删除规范文档目录 | **完全不采用这类自毁式脚本**，本整合版没有任何删除用户文件的自动化脚本 |
| **`patch_rfc.py`用追加方式"修补"RFC** | 不看文件是否存在就写占位内容，之后無视冻结规则直接`open(...,'a')`追加"勘误" | **完全不采用**，规范文件的修改仍然遵循"冻结后只能版本升级"的规则，不用脚本绕过 |
| **`PolicyEngine.validate_intent()` 无条件`return True`** | 名字叫策略引擎，实际什么都不拦截 | `srk/security/policy.py`**真正做校验**：未授权的action_type会被拒绝，Token与实际请求参数不匹配（scope_mismatch）会被拦截 |
| **`CapabilityToken`字段被精简到只剩4个字段** | 没有金额上限/过期时间/使用状态/撤销状态 | `srk/security/token.py`**完整保留RFC-003定义的全部字段**，INV-002/003有实际字段可供校验 |
| **`ExecutionSandbox`是空类** | `def __init__(self): pass`，没有任何方法 | `srk/security/sandbox.py`**真正做INV-001类型检查**，拒绝模板态Token、拒绝非法类型、拒绝已撤销/已使用的Token |
| **`ReasoningRuntime`/`EffectRuntime`是空壳** | 只有`__init__`，没有Planner/Reviewer/CapabilityIssuer/WorkerPool的任何实际逻辑 | 完整移植WS-001已验证的Planner/Executor/Reviewer/CapabilityIssuer/WorkerPool/RetryEngine/CompensationEngine逻辑 |
| **OllamaAdapter失败时静默返回`{"action": "fallback", ...}`** | 看起来像正常结果，实际是掩盖了失败 | 诚实抛出`LLMUnavailableError`，调用方必须显式处理 |
| **`requirements.txt`要求fastapi/uvicorn/pydantic/aiohttp** | 只为了一个只读查询端点，引入4个第三方依赖 | `srk/interfaces/http_api.py`**改用标准库`http.server`**，零第三方依赖 |

## 目录结构

```
srk_v2/
├── requirements.txt          （核心功能零第三方依赖，本文件说明了为什么）
├── run_integrated_verification.py   （16项验收测试，见下方运行方式）
└── srk/
    ├── state/          snapshot.py（WorkspaceSnapshot） + workspace.py（四个Manager）
    ├── compiler/       ir.py（统一IR） + compilers.py（Effect/Resource/Dependency/CapabilityBuilder）
    ├── kernel/         transaction.py（PatchProposal/TransactionPackage/TransactionBuilder） + bus.py（旁路通知用，非核心链路）
    ├── runtime/        reasoning.py（Planner/Executor/Reviewer/MergeEngine/CommitGate） + effect.py（WorkerPool等）
    ├── security/       token.py（Token+Issuer） + policy.py（真实策略引擎） + sandbox.py（真实沙盒）
    ├── storage/        cas_engine.py（真实CAS）
    ├── observability/  tracer.py（真实trace记录） + logger.py
    ├── ports/          llm_port.py（LLM抽象接口）
    ├── adapters/       ollama_llm.py + exchange/{mock_exchange_adapter.py, binance_futures_adapter.py}
    └── interfaces/     cli_entry.py（只读CLI） + http_api.py（只读HTTP，零依赖）
```

## 运行验证（复制粘贴即可，零编程基础可用）

```bash
cd srk_v2
python3 run_integrated_verification.py
```
预期看到 `总计：16/16 项通过`。

跑一次演示（看16步链条+每步耗时）：
```bash
python3 -m srk.interfaces.cli_entry demo --symbol ETHUSDT --side long
```

启动只读HTTP查询（可选）：
```bash
python3 -m srk.interfaces.http_api
# 另开一个终端： curl http://127.0.0.1:8080/v1/status
```

## 诚实说明：本次整合版仍未覆盖的部分

- LLM（Ollama）目前只是Port/Adapter层的独立实现，**尚未接入`Planner`内部**——
  Planner仍是WS-001的"接收已算好信号"占位实现，接入LLM生成候选方案是下一步工作。
- `http_api.py`只实现了只读端点，提交决策意图的POST端点按RFC-010 §5.3的
  保守设计要求暂缓实现（避免仓促开放一个能改变真实状态的网络入口）。
- `KernelBus`目前没有被`pipeline.py`实际使用（核心链路保持同步直接调用，
  见`srk/kernel/bus.py`文件头的说明），仅作为未来"旁路通知"场景预留。
- 真实币安API对接（`binance_futures_adapter.py`）沿用此前版本，尚未在
  真实网络环境下测试（本沙盒环境无法连接币安服务器）。
