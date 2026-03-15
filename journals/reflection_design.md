2026-03-15 upgrade

## No verifier, no production-grade agent.

*“Unveiling Claude Code: Architecture, Governance, and Engineering Practices” - Chapter 9 - https://x.com/hitw93/status/2032091246588518683?s=12&t=KIqYBHuBEYkfrXy_0wijmw*



## 1. Why PIA agent need Reflection?

**The PIA agent system works with very high risk of error propogation.**

Today, when a worker agent fails (API timeout, wrong product itemId retrieve, max iterations hit), it returns an error string. The orchestrator cannot tell the difference between that error string and a valid result. It marks the task completed, passes the error downstream as "context", and the next agent builds on garbage. 

When user receives the answer, the damage is invisible.

**The core problem is not that errors happen. It is that errors are silent.**

Basically there are three main failure modes so far drive the need for reflection:

a. worker agent returns error string -> marked completed, enters AgentState as fact 
b. upstream error poisons downstream input -> downstream agent hallucinates, also marked completed 
c. vague query passes unchecked to planning phase -> wrong task plan executed in full, must be a wrong answer synthesised

Reflection is the mechanism that introduce the evaluation step where the **"verifier"** inspects every result before it becomes state.



## 2. What is Reflection in Multi-Agent Systems?

Reflection is the ability of an agent or multi-agent workflows to observe its output, evaluate it against a critera, and decide whether to **accept, correct, or escalate. (state-aware management)**

In LLM-based multi-agent systems, reflection is implemented as a **layer that sits between an agent's output and the shared state(memory as well)**. It does not just detect failures and it classifies them and **triggers a pre-defined response.**

The key insight is that **not all failures are equal**. API timeout is different from a vague user query. Treating them the same way (either ignoring both or escalating both) wastes resources or frustrates the user. **A well-designed reflection system applies the minimum intervention required to recover.**



## 3. Classification of Reflection Patterns


### Dimension 1 — When does it verify?

**Pre-task**   | Before any agent is dispatched | Need only one-time check (planning phase)| ambiguity and vague intent 
**Post-task**  | After each worker node returns a result | For each single agent | Result quality and error detection
**Continuous** | At each LLM iteration step inside a worker node | Per step in each single agent | Hallucination control(hell-level) 

### Dimension 2 — What scope does it evaluate?

**Query-level** | Tell me about M5 series — too vague (for LLM, maybe it is clear for axis users)
**Task-level** | Error string returned as a property value 
**Chain-level** | Upstream task failure propogate the downstream tasks (espeically for the high-dependency tasks)


### Dimension 3 — What action might it trigger?

**Retry** | Redispatch same task with a corrective hint, or Reacall the api endpoints of PIA
**Skip** | Placeholder added, synthesis informed 
**Escalate** | Jump to synthesis phase with partial data, be honest with final answer 

**Clarify (Human-in-the-loop)** | Pause, ask user to modify or supplement inforamtion, then resume from saved state



## 4. Today's Gap Analysis (2026-03-15, Orchestrator-Worker Mode, without reflection mechanism) 

Mapping failure modes to the reflection dimensions:


Failure 1: Silent Error Acceptance
  When:   Post-task
  Scope:  Task-level
  Cause:  No quality check between worker agent output and AgentState
  Impact: **the error string doesn't enter the "Context Window" directly. It first lands in completed_tasks_id_and_results (AgentState). It only reaches the next worker's context window later, when build_enriched_task_input() prepends it.**


Failure 2: Dependency Chain Corruption
  When:   Post-task
  Scope:  Chain-level
  Cause:  build_enriched_task_input() blindly prepends upstream results
  Impact: **Downstream worker receives garbage current_task_input (assembled from corrupted upstream results) → also 'succeeds'**


### Failure 1 creates the bad record. Failure 2 is what happens when Failure 1 propagates downstream.###

Failure 3: Vague Query
  When:   Pre-task
  Scope:  Query-level
  Cause:  No validation before Planning LLM call
  Impact: All 5 agents may run on a misunderstood question




## 5. Reflection Pattern We Choose

The gaps in Section 4 map directly to two insertion points. Each layer addresses a distinct failure class; neither can substitute for the other.


Layer 1 — Post-Task Reflection
  Fires:    after every worker return
  Scope:    task-level + plan-level (dependency chain awareness)
  Actions:  accept / retry / skip / escalate / clarify

Layer 2 — Pre-Task HITL (Proactive) + Reactive HITL
  Fires:    **before Task Planning LLM (proactive) OR as CLARIFY verdict from Layer 1 (reactive)**
  Scope:    query-level + task-level
  Action:   CLARIFY → interrupt() → resume



### Layer 1 — Post-Task Reflection


**Why inside the orchestrator and not a new LangGraph node?**

Adding a new node would require either hardcoded edges (breaking the dynamic `Command` routing design) or a complex multi-hop `Command` chain. The reflection logic is fundamentally part of task lifecycle management, which already belongs to the orchestrator's `handle_executing`. A separate node would distribute this responsibility across two places without benefit.

**Heuristic classifier**

The classifier runs on structured fields (`status`, `error_code`, result length). Known error codes map directly to a verdict; 
structural signals (empty result, missing required field) map to SKIP or ESCALATE. 
Cases the heuristic cannot classify with confidence fall through to ACCEPT by default — the synthesis phase is the last line of defence for ambiguous results.

**Verdict set**

| Verdict  | Meaning | Action |
|----------|---------|--------|
| ACCEPT   | Result is valid | Write to `completed_tasks`, unblock dependents |
| RETRY    | Transient failure (timeout, 5xx) | Re-dispatch with corrective hint, bounded by `max_retries` |
| SKIP     | Task is non-critical or blocked by upstream failure | Write placeholder, inform synthesis |
| ESCALATE | Critical task failed unrecoverably | Jump to synthesis with partial data, honest answer |
**| CLARIFY  | Insufficient input, not detectable at planning time | Trigger reactive HITL (see Layer 2) |**


### Layer 2 — Proactive HITL + Reactive HITL

**Proactive HITL (Pre-Task)**

Fires once, before the Task Planner LLM call. A lightweight query validator checks for ambiguity signals (no product name, contradictory constraints, extremely short input). If ambiguity is detected, `interrupt()` is called immediately — before any worker is dispatched — so no task budget is spent on a misunderstood question. This directly addresses Failure 3 (Vague Query) from Section 4.

**Why LangGraph `interrupt()` and not a custom callback?**

`interrupt()` is a built-in primitive in LangGraph 0.2+ designed exactly for this use case. It pauses the graph durably (state serialised to a checkpointer), returns control to the caller with the question, and resumes exactly where it left off when the answer arrives. A custom callback would require re-implementing all of this and losing the thread-safe state guarantee.

**Reactive HITL (Executing phase)**

A worker can fail with insufficient input even when the query is clear. This happens when the failure is only detectable from the actual API response — not from the query text or the task description. Examples:

- ItemId agent queries a product name, gets 3 ambiguous matches back
- Property agent queries a spec key that does not exist for this specific product
- Relation agent finds the product has been discontinued with no listed replacement

These failures are **not retryable** (same input → same failure) and **not detectable at planning time** (required the actual API response to surface). The heuristic classifier maps their known error codes directly to `CLARIFY`.


**Heuristic classifier routing to CLARIFY**

`resume_hint` is derived from the error type: ambiguous match → `RETRY_TASK` (only the failed task needs new input); scope mismatch → `REPLAN` (the clarification changes the query premise).

**Two resume strategies**

`RETRY_TASK` — clarification only affects the failed task. The plan remains valid.

`REPLAN` — clarification is semantically significant. The existing plan was built on the wrong premise and must be regenerated.


**Edge case: REPLAN after partial execution**

If tasks have already completed before the mid-execution failure, `REPLAN` must not discard them. The planning phase is aware of `state.completed_tasks` and does not re-issue tasks whose results are still valid under the new query. Only tasks downstream of the failed task (or semantically affected by the clarification) are replanned.





**Control flow in `handle_executing`**
> The layered design (heuristic → LLM → HITL) mirrors the escalation principle: apply the cheapest sufficient intervention first. Only pay for an LLM call when the heuristic is uncertain. Only interrupt the user when the LLM cannot resolve the issue alone.


```
worker returns result
        │
        ▼
heuristic classifier
        │
   ┌────┼─────────┬───────┬───────────────────────┬──────────┐
CLARIFY         RETRY    SKIP                  ESCALATE  ACCEPT
   │               │      │                       │         │
   ▼               ▼      ▼                       ▼         ▼
build            re-     write                jump to    write to
clarify       dispatch  placeholder            synthesis completed_tasks
payload          
   │
   ▼
interrupt(payload)    ← LangGraph pauses
   │
[user input]
   │
   ▼
RETRY_TASK → inject clarification, re-dispatch single task
REPLAN     → augment query, Command(goto="planning")
```