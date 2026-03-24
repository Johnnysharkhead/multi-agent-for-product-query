## Reflection Mechanism: Current Capabilities

### Tier 1 — Heuristic Routing (Zero Cost)
Instant first pass based on `error_type`:

| `error_type` | Action |

| `none` | Accept (may still escalate to Tier 2 for critical tasks) |
| `not_found` / `partial_found` / `reach_max_iterations` | Escalate to Tier 2 |
| Error + has downstream dependents | Force synthesis |
| Error + no downstream dependents | Skip gracefully |



### Tier 2 — LLM Semantic Evaluation
Deep diagnosis of task failures. Distinguishes:

| Diagnosis | Meaning |

| `property_not_recognized` | Property name not found — likely misspelled or phrased differently |
| `wrong_category` | Condition routed to the wrong agent type (e.g., software compatibility sent to property filter) |
| `underspecified_concept` | High-level concept (e.g., "dark environments") needs decomposition into specific technical properties |
| `context_misrouted` | Polysemous term interpreted with wrong meaning (e.g., "support" → hardware vs. software) |
| `partial_found` | Some products resolved, others could not be found |
| `ambiguous_input` | User input unclear, needs clarification |



### HITL — Human-in-the-Loop Interrupt
When Tier 2 flags an issue, the graph pauses and the Gradio UI shows a rich diagnosis panel.



**3 user actions available:**

| Action | Behavior |
|---|---|
| **Accept** | Use partial result as-is and continue to synthesis |
| **Supplement** | Correct/clarify input → retry the same task with user's updated context |
| **Replan** | Full re-analysis — injects failed conditions + user feedback into the planning LLM |

---

### Replan Flow
1. Preserves all completed task results
2. Injects context + failed conditions into the re-planning LLM
3. Remaps all new task IDs and `depends_on` chains for clean continuation
4. Capped at **2 attempts** — falls back to partial synthesis if exceeded

---

### Degradation Paths

```
Task fails
│
├─ No downstream dependents?  ──→  Skip (partial synthesis)
├─ Has downstream dependents? ──→  Force synthesis immediately
├─ Tier 2 → supplement        ──→  HITL: user corrects input, retry
├─ Tier 2 → replan            ──→  HITL: re-plan with new strategy
│     └─ attempt > 2?         ──→  Force partial synthesis
```


### Structured Reflection Log
Every verdict is recorded in state with:
- Task ID
- Tier (1 or 2)
- Error type
- Diagnosis
- Reasoning
- Timestamp



## Optimizations

| Area | Change |
|------|--------|
| **Relation agent token cost** | Compatibility query prompts restructured — cut ~50% token cost without losing accuracy |
| **Replan task ID guidance** | New tasks are explicitly told to start from `max_existing_id + 1`, eliminating ID ambiguity |
| **Tier 2 scope** | LLM semantic evaluation only runs on critical-path tasks — skipped for tasks with no downstream dependents that aren't the final task |
| **HITL supplement dependency rewire** | When a failed task is replaced, all downstream tasks depending on it are automatically updated to the new task ID |
