## Reflection Mechanism: Current Capabilities (vs `reflection` branch)

### Tier 1 — Heuristic Routing (Zero LLM Cost)
Instant first pass based on worker `error_type`:

| `error_type` | Action |
|---|---|
| `none` | Accept (may still escalate to Tier 2 on critical path) |
| `not_found` / `partial_found` / `reach_max_iterations` | Escalate to Tier 2 semantic diagnosis |
| Error + has downstream dependents | Force synthesis (to avoid blocking chain) |
| Error + no downstream dependents | Skip gracefully |

### Tier 2 — LLM Semantic Evaluation
Used when Tier 1 marks a task as diagnosis-needed, or when critical-path validation is still necessary.

| Diagnosis | Meaning |
|---|---|
| `property_not_recognized` | Property name likely wrong/misspelled or not present |
| `wrong_category` | Query routed to wrong agent type |
| `underspecified_concept` | High-level concept needs decomposition into technical properties |
| `context_misrouted` | Polysemous term interpreted with wrong meaning |
| `partial_found` | Some targets resolved, others not found |
| `ambiguous_input` | User intent is unclear and needs clarification |

### HITL — Human-in-the-Loop Interrupt
When Tier 2 returns non-complete verdict, workflow pauses and UI asks user to choose:

| Action | Behavior |
|---|---|
| **Accept** | Continue synthesis with current partial result |
| **Supplement** | Retry same intent with user clarification (adds a replacement task) |
| **Replan** | Re-enter planning with diagnosis + failed conditions + user feedback |

### Replan Flow
1. Keep previously completed results
2. Inject diagnosis, failed conditions, and user feedback into planning prompt
3. Require new tasks to start from `max_existing_id + 1`
4. Remap new `task_id` and `depends_on` links to avoid collisions
5. Cap replanning at **2 attempts**; over limit falls back to partial synthesis

### Degradation Paths

```text
Task fails
│
├─ No downstream dependents?  ──→  Skip (partial synthesis)
├─ Has downstream dependents? ──→  Force synthesis immediately
├─ Tier 2 → supplement        ──→  HITL: user clarifies, retry current intent
├─ Tier 2 → replan            ──→  HITL: regenerate task plan
│     └─ attempt > 2?         ──→  Force partial synthesis
```

### Structured Reflection Log
Each reflection verdict is appended to state with:
- `task_id`
- `tier` (1 or 2)
- `error_type`
- `diagnosis`
- `reasoning`
- `missing_conditions` (if any)
- `timestamp`

## What Changed vs `reflection` Branch

| Area | Current Branch Update |
|---|---|
| **Tier 2 trigger refinement** | Even on critical path, Tier 2 is skipped for obviously complete outputs (notably clear `itemId_agent`, `relation_agent`, `children_agent` results), reducing unnecessary verifier calls |
| **HITL supplement rewiring** | On supplement, downstream tasks that depended on failed task are automatically rewired to the new replacement task ID |
| **Replan ID discipline** | Replan prompt now explicitly instructs ID start at `max_existing_id + 1`, then code remaps `depends_on` consistently |
| **Synthesis input assembly** | Final synthesis now uses a cleaner direct `HumanMessage` payload assembly (less brittle prompt slicing) |
| **Memory note cleanup** | `memory_notes` module and per-request clearing in UI were removed; reflection relies on explicit workflow state fields |
| **New routed worker** | Added `partNum_agent` into orchestrator/schema/workflow routing (not reflection logic itself, but impacts planning/routing outcomes) |

---



## 反思机制：当前能力（相对 `reflection` 分支）

### Tier 1 — 启发式路由（零 LLM 成本）
基于 worker 的 `error_type` 做即时首轮判断：

| `error_type` | 动作 |
|---|---|
| `none` | 直接接受（关键路径上仍可能进入 Tier 2） |
| `not_found` / `partial_found` / `reach_max_iterations` | 升级到 Tier 2 语义诊断 |
| 报错 + 存在下游依赖 | 立即进入 synthesis（避免阻塞链路） |
| 报错 + 无下游依赖 | 安全跳过 |

### Tier 2 — LLM 语义评估
当 Tier 1 判定“需要诊断”，或关键路径仍需语义兜底验证时触发。

| Diagnosis | 含义 |
|---|---|
| `property_not_recognized` | 属性名可能错误/拼写不准，或库中不存在 |
| `wrong_category` | 任务被路由到了错误的 agent 类型 |
| `underspecified_concept` | 高层概念需要拆解为具体技术属性 |
| `context_misrouted` | 多义词被错误语义解释 |
| `partial_found` | 部分目标解析成功，部分未找到 |
| `ambiguous_input` | 用户意图不明确，需要补充信息 |

### HITL — 人在环中断
当 Tier 2 给出非 complete 结论时，工作流暂停，由 UI 提供用户选择：

| 操作 | 行为 |
|---|---|
| **Accept** | 基于当前部分结果继续 synthesis |
| **Supplement** | 用户补充澄清后，按同一意图重试（新增替换任务） |
| **Replan** | 带诊断信息、失败条件和用户反馈重新规划 |

### Replan 流程
1. 保留已完成任务结果
2. 将诊断、失败条件、用户反馈注入规划提示
3. 要求新任务 ID 从 `max_existing_id + 1` 开始
4. 统一重映射新任务 `task_id` 与 `depends_on`
5. 最多 **2 次** 重规划；超过后降级为部分 synthesis

### 降级路径

```text
任务失败
│
├─ 无下游依赖？         ──→  跳过（部分 synthesis）
├─ 有下游依赖？         ──→  立即进入 synthesis
├─ Tier 2 → supplement ──→  HITL：用户澄清后重试当前意图
├─ Tier 2 → replan     ──→  HITL：重新生成任务计划
│     └─ attempt > 2?  ──→  强制部分 synthesis
```

### 结构化反思日志
每次反思结论都会记录到 state，包含：
- `task_id`
- `tier`（1 或 2）
- `error_type`
- `diagnosis`
- `reasoning`
- `missing_conditions`（若有）
- `timestamp`

## 相对 `reflection` 分支的主要变化

| 领域 | 当前分支更新 |
|---|---|
| **Tier 2 触发策略细化** | 即使在关键路径上，对“明显完整”的结果（尤其 `itemId_agent`、`relation_agent`、`children_agent`）也会跳过 Tier 2，减少不必要的 verifier 调用 |
| **HITL supplement 依赖重连** | 发生 supplement 时，所有依赖失败任务的下游任务会自动改为依赖新替换任务 ID |
| **Replan ID 约束** | Replan 提示词明确要求从 `max_existing_id + 1` 开始，代码侧再统一重写 `depends_on`，避免 ID 冲突 |
| **Synthesis 输入组装** | 改为更直接的 `HumanMessage` 内容拼装，减少脆弱的 prompt 片段切分逻辑 |
| **Memory note 清理** | 移除了 `memory_notes` 模块及 UI 中每轮清理逻辑，反思状态统一依赖 workflow state 字段 |
| **新增路由 worker** | 新增 `partNum_agent` 并接入 orchestrator/schema/workflow（不直接改变反思逻辑，但会影响规划与路由结果） |
