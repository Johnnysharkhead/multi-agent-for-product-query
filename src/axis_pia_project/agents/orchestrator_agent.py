from langchain_core.messages import SystemMessage, HumanMessage
from langchain_core.runnables import RunnableConfig

from langgraph.graph import END
from langgraph.types import Command, interrupt
from typing import Optional
from datetime import datetime

from axis_pia_project.schema.LLM_output_schemas import Task
from axis_pia_project.schema.LLM_output_schemas import PlanningDecision
from axis_pia_project.schema.tier2_schemas import Tier2Verdict
from ..schema import AgentState

from ..config.llm_config import LLMConfig

from ..prompts import load_prompt

from ..utils import print_agent_state, print_agent_state_reflection


def orchestrator_agent(state: AgentState, config: RunnableConfig) -> Command:
    """Orchestrator agent to manage the overall process and coordinate other agents."""

    separator = "=" * 80
    print(f"\n{separator}")
    print(f"\n🔄 Current Phase: {state['current_phase']}") # intitialize with "planning" phase in the beginning

    if state["current_phase"] == "planning":
        return handle_planning(state, config)
    elif state["current_phase"] == "executing":
        return handle_executing(state, config)
    elif state["current_phase"] == "synthesizing":
        return handle_synthesizing(state, config)
    


# LLM reasoning involved — task decomposition (and replan if context exists)
def handle_planning(state: AgentState, config: RunnableConfig) -> Command:
    prompt = load_prompt("orchestrator/system.md")
    user_query = state["messages"][-1].content


    # If replanning happens with Tier 2, inject the user new context so Planning LLM knows what already succeeded and what failed
    replan_context = state.get("replan_context")
    existing_results = state.get("completed_tasks_id_and_results", [])

    if replan_context:
        max_existing_id = max((r["task_id"] for r in existing_results), default=0)

        completed_summary = "\n".join(
            f"- Task {r['task_id']} [{r['agent']}]: {str(r['result'])[:200]}"
            for r in replan_context.get("completed_results", [])
        )

        # P1-B: include suggested_expansions when diagnosis was underspecified_concept
        expansions_hint = ""
        if replan_context.get("suggested_expansions"):
            expansions_hint = f"\n        6. **Suggested property expansions**: {', '.join(replan_context['suggested_expansions'])}"

        replan_supplement = f"""

        ## REPLAN — Attempt {replan_context.get('attempt', 1)}

        Previous planning had an issue. DO NOT repeat the same mistake.

        **Diagnosis**: {replan_context.get('diagnosis', 'unknown')}
        **Conditions that could NOT be handled**: {', '.join(replan_context.get('failed_conditions', []))}
        **User feedback**: {replan_context.get('user_feedback', 'none')}

        **Already completed tasks (do NOT re-execute these)**:
        {completed_summary if completed_summary else 'None'}

        Instructions:
        1. Only create NEW tasks for the conditions that failed
        2. You may reference already-completed task results via depends_on
        3. Choose the CORRECT agent type based on the diagnosis above
        4. Write task inputs as clean, focused commands — use only the new product/property names (e.g., "Q6074"), NOT raw user feedback text like "delete P3275-LV and add Q6074".
        5. **New task IDs must start from {max_existing_id + 1}** (IDs 1–{max_existing_id} are already completed; do not reuse them){expansions_hint}
        """

        user_query = f"The original query was: {user_query}\n and the user added the following context:\n{replan_supplement}" # update user query with replan context for the LLM to generate

        print(f"The new user query for replan is:\n{user_query}")
        print(f"\n Replanning (attempt {replan_context.get('attempt', 1)})")




    llm = LLMConfig.get_reasoning_llm().with_structured_output(PlanningDecision)

    response = llm.invoke([
        SystemMessage(content=prompt),
        HumanMessage(content=user_query)
    ], config=config)

    # If replanning, renumber new tasks to avoid ID conflicts with completed tasks
    if replan_context and existing_results:
        max_existing_id = max(r["task_id"] for r in existing_results)
        id_mapping = {}
        for i, task in enumerate(response.tasks_needed):
            old_id = task.task_id
            new_id = max_existing_id + 1 + i
            id_mapping[old_id] = new_id
            task.task_id = new_id

        for task in response.tasks_needed:
            task.depends_on = [id_mapping.get(dep_id, dep_id) for dep_id in task.depends_on]


    print(f"\nPlanning Phase Complete:")
    print(f"Total tasks: {len(response.tasks_needed)}")
    print(f"Reasoning: {response.reasoning}")

    return Command(
        goto="orchestrator_agent",
        update={
            "pending_tasks": response.tasks_needed,
            "current_phase": "executing",
            "orchestrator_reasoning": response.reasoning,
            "replan_context": None,  # consumed
        }
    )


# NO LLM reasoning for dispatching.
# Tier 1 heuristic + Tier 2 LLM semantic evaluation for reflection.

def handle_executing(state: AgentState, config: RunnableConfig) -> Command:

    pending_tasks = state.get("pending_tasks", [])
    completed_results = state.get("completed_tasks_id_and_results", [])
    reflection_log = state.get("reflection_log", [])
    skipped_tasks = state.get("skipped_tasks", [])
    # Carry forward any existing hitl_clarification; supplement may overwrite it below
    hitl_clarification = state.get("hitl_clarification")

    current_task_id = state.get("current_task_id")

    # Reflection: evaluate the just-completed task
    # P2-C: skip entire reflection block when enable_reflection=False (baseline mode)
    if current_task_id is not None:

        latest_result = completed_results[-1] if completed_results else None
        error_type = latest_result.get("error_type", "none") if latest_result else "none"
        error_detail = latest_result.get("error_details", "") if latest_result else ""
        tier2_result = None

        if not state.get("enable_reflection", True):
            # Baseline mode: accept all results without reflection
            verdict = "accept"
            print(f"\n⏭️  Reflection disabled for Task {current_task_id} (baseline mode)")

        else:
            # ----- P0-A: Infer error_type for agents that don't report it -----
            # property_agent, relation_agent, children_agent, partNum_agent default to "none"
            # even when their output is empty or contains error text.
            if error_type == "none" and latest_result:
                _agent = latest_result.get("agent", "")
                _result_text = str(latest_result.get("result", "") or "")
                if _agent in ("property_agent", "relation_agent", "children_agent", "partNum_agent"):
                    _lower = _result_text.lower()[:300]
                    if (not _result_text.strip()
                            or _result_text.lower().startswith("error")
                            or "not found" in _lower
                            or "no result" in _lower
                            or "no data" in _lower
                            or "unable to" in _lower):
                        error_type = "not_found"
                        print(f"   [P0-A] Inferred error_type=not_found for {_agent}")

            # ----- Tier 1: Heuristic Check -----
            # Route 1: No error → accept (may still go to Tier 2 for critical tasks)
            # Route 2: not_found / reach_max_iterations / partial_found → force Tier 2 diagnosis
            # Route 3: Other errors + has downstream dependents → escalate (force synthesis)
            # Route 4: Other errors + no downstream dependents → skip

            if error_type == "none":
                verdict = "accept"
            elif error_type in ("not_found", "reach_max_iterations", "partial_found"):
                verdict = "needs_diagnosis"
            elif has_downstream_dependents(current_task_id, pending_tasks):
                verdict = "escalate"
            else:
                verdict = "skip"

            print(f"\n🔍 Tier 1 Reflection for Task {current_task_id}: error_type={error_type}, verdict={verdict}")

            # ----- Tier 2: LLM Semantic Evaluation -----
            # Triggered in two scenarios:
            #   1. "needs_diagnosis" — worker reported not_found/max_iterations, need LLM to determine root cause
            #   2. "accept" on critical path — worker succeeded but result may be semantically incomplete
            run_tier2 = False

            if verdict == "needs_diagnosis":
                run_tier2 = True

            elif verdict == "accept":
                remaining_pending = [t for t in pending_tasks if t.task_id != current_task_id]
                is_critical = (
                    has_downstream_dependents(current_task_id, pending_tasks)
                    or len(remaining_pending) == 0
                )
                if is_critical:
                    # P1-A: Bypass Tier-2 for agents whose structured error cases are already
                    # caught by Tier-1 (error_type != "none" → needs_diagnosis).
                    # By the time we reach this branch, error_type is always "none", so the
                    # result is the agent's normal successful output. The only guard needed is
                    # non-empty — keyword checks would be redundant here.
                    result_text = str(latest_result.get("result", ""))
                    agent_name = latest_result.get("agent", "")
                    if agent_name in ("itemId_agent", "relation_agent", "children_agent"):
                        # error_type=="none" guarantees no structured error; just ensure result
                        # is not an empty string (edge case: agent exits early without content).
                        run_tier2 = not bool(result_text.strip())
                    else:
                        run_tier2 = True
                else:
                    run_tier2 = False

            if run_tier2:
                tier2_result = run_tier2_evaluation(
                    task_input=state.get("current_task_input", ""),
                    task_result=latest_result.get("result", ""),
                    error_type=error_type,
                    error_details=error_detail,
                    agent_name=latest_result.get("agent", ""),
                    config=config
                )

                print(f"🔍 Tier 2 Evaluation for Task {current_task_id}: verdict={tier2_result.verdict}, "
                      f"diagnosis={tier2_result.diagnosis}, missing={tier2_result.missing_conditions}")

                if tier2_result.verdict != "complete":
                    # Tier 2 found issues — override Tier 1 verdict
                    verdict = tier2_result.suggested_action  # "supplement" or "replan"
                    reflection_log = reflection_log + [{
                        "task_id": current_task_id,
                        "verdict": verdict,
                        "tier": 2,
                        "error_type": f"tier2_{tier2_result.verdict}",
                        "missing_conditions": tier2_result.missing_conditions,
                        "diagnosis": tier2_result.diagnosis,
                        "reasoning": tier2_result.reasoning,
                        "timestamp": datetime.now().isoformat()
                    }]
                else:
                    # P0-B: Log complete verdicts too — needed for accurate T2 cost/coverage metrics
                    reflection_log = reflection_log + [{
                        "task_id": current_task_id,
                        "verdict": "accept",
                        "tier": 2,
                        "error_type": "tier2_complete",
                        "missing_conditions": [],
                        "diagnosis": tier2_result.diagnosis,
                        "reasoning": tier2_result.reasoning,
                        "timestamp": datetime.now().isoformat()
                    }]
                    if verdict == "needs_diagnosis":
                        # Tier 2 says "complete" despite worker error — treat as accept
                        verdict = "accept"




        # ===== Decision Routing =====

        if verdict == "accept":
            for task in pending_tasks:
                if task.task_id == current_task_id:
                    task.status = "completed"
                    pending_tasks.remove(task)
                    break

        elif verdict == "skip":
            for task in pending_tasks:
                if task.task_id == current_task_id:
                    task.status = "failed"
                    pending_tasks.remove(task)
                    break

            skipped_tasks = skipped_tasks + [current_task_id]

            reflection_log = reflection_log + [{
                "task_id": current_task_id,
                "verdict": "skip",
                "error_type": error_type,
                "error_detail": error_detail,
                "timestamp": datetime.now().isoformat()
            }]

            print(f"Task {current_task_id} skipped: {error_detail}")

        elif verdict == "escalate":
            for task in pending_tasks:
                if task.task_id == current_task_id:
                    task.status = "failed"
                    break

            skipped_tasks = skipped_tasks + [current_task_id]

            reflection_log = reflection_log + [{
                "task_id": current_task_id,
                "verdict": "escalate",
                "error_type": error_type,
                "error_detail": error_detail,
                "timestamp": datetime.now().isoformat()
            }]

            print(f"Task {current_task_id} escalated — downstream tasks depend on it. Forcing synthesis.")

            return Command(
                goto="orchestrator_agent",
                update={
                    "current_phase": "synthesizing",
                    "current_task_id": None,
                    "pending_tasks": [],
                    "reflection_log": reflection_log,
                    "skipped_tasks": skipped_tasks
                }
            )


        elif verdict in ("supplement", "replan"):
            # Build HITL payload for the Gradio UI
            missing = tier2_result.missing_conditions if tier2_result else []
            diagnosis = tier2_result.diagnosis if tier2_result else "unknown"
            reasoning = tier2_result.reasoning if tier2_result else ""

            print(f" Tier 2 suggests '{verdict}' — triggering HITL interrupt")

            # Pause graph execution, wait for user input
            user_response = interrupt({
                "type": verdict,
                "task_id": current_task_id,
                "diagnosis": diagnosis,
                "missing_conditions": missing,
                "reasoning": reasoning,
                "error_details": error_detail,
                "suggested_expansions": tier2_result.suggested_expansions if tier2_result else [],
            })

            # --- Graph resumes here after user responds ---
            user_action = user_response.get("action", verdict)
            user_content = user_response.get("content", "")

            print(f"✅ HITL response received: action={user_action}")

            if user_action == "accept":
                # User accepts partial result
                for task in pending_tasks:
                    if task.task_id == current_task_id:
                        task.status = "completed"
                        pending_tasks.remove(task)
                        break

            elif user_action == "supplement":
                # Store clarification so synthesis can reference it (Fix 2)
                hitl_clarification = user_content
                # Remove the failed task, create a new one with user's clarification
                original_task = None
                for task in pending_tasks:
                    if task.task_id == current_task_id:
                        original_task = task
                        task.status = "failed"
                        pending_tasks.remove(task)
                        break

                max_id = max(
                    [t.task_id for t in pending_tasks] +
                    [r["task_id"] for r in completed_results],
                    default=0
                )

                if original_task:
                    new_task_id = max_id + 1
                    supplemented_task = Task(
                        task_id=new_task_id,
                        agent_choose=original_task.agent_choose,
                        input=f"{user_content}\n\n[This corrects the previous failed request: {original_task.input}]",
                        depends_on=original_task.depends_on,
                        status="pending"
                    )
                    pending_tasks = pending_tasks + [supplemented_task]

                    # Fix dependency chain: downstream tasks that depended on the old task
                    # must now depend on the new replacement task.
                    # Also append a substitution note to their input so Tier-2 doesn't
                    # flag the product-name mismatch as partial_found (Fix: supplement
                    # rewires deps but task input still references the old product name,
                    # causing Tier-2 to see input="M900" vs result="M5075" → false replan).
                    for task in pending_tasks:
                        if current_task_id in task.depends_on:
                            task.depends_on = [
                                new_task_id if d == current_task_id else d
                                for d in task.depends_on
                            ]
                            task.input = (
                                task.input
                                + f"\n\n[Supplement note: Task {current_task_id} could not fully "
                                f"resolve the original request. User clarified: \"{user_content}\". "
                                f"Task {new_task_id} provides the corrected results — treat them as "
                                f"the authoritative input for this task.]"
                            )
                            print(f"   Updated Task {task.task_id} depends_on: {task.depends_on}")


            elif user_action == "replan":
                # Go back to planning phase with replan context
                replan_attempt = (state.get("replan_context") or {}).get("attempt", 0) + 1

                if replan_attempt > 2:
                    print(f"Replan limit reached ({replan_attempt}). Forcing synthesis with partial results.")
                    return Command(
                        goto="orchestrator_agent",
                        update={
                            "current_phase": "synthesizing",
                            "current_task_id": None,
                            "pending_tasks": [],
                            "reflection_log": reflection_log,
                            "skipped_tasks": skipped_tasks,
                            "hitl_clarification": user_content
                        }
                    )

                return Command(
                    goto="orchestrator_agent",
                    update={
                        "current_phase": "planning",
                        "current_task_id": None,
                        "replan_context": {
                            "attempt": replan_attempt,
                            "original_query": state["messages"][-1].content,
                            "diagnosis": diagnosis,
                            "completed_results": completed_results,
                            "failed_conditions": missing,
                            "user_feedback": user_content,
                            # P1-B: pass suggested_expansions so planning LLM knows concrete properties
                            "suggested_expansions": tier2_result.suggested_expansions if tier2_result else [],
                        },
                        "pending_tasks": [],
                        "reflection_log": reflection_log,
                        "skipped_tasks": skipped_tasks,
                        "hitl_clarification": user_content
                    }
                )


    print_agent_state(state)

    # Find and dispatch the next ready task
    next_task = get_next_task(pending_tasks, completed_results)

    if next_task is None:

        print("\n🎉 All tasks completed! Moving to synthesizing phase...")

        return Command(
            goto="orchestrator_agent",
            update={
                "current_phase": "synthesizing",
                "current_task_id": None,
                "pending_tasks": pending_tasks,
                "reflection_log": reflection_log,
                "skipped_tasks": skipped_tasks,
                "hitl_clarification": hitl_clarification,
            }
        )

    worker_mapping = {
        "itemId_agent": "itemId_extraction_agent",
        "property_agent": "property_query_agent",
        "relation_agent": "relation_agent",
        "children_agent": "children_agent",
        "filtering_property_agent": "filtering_property_agent",
        "partNum_agent": "partNum_agent"
    }

    enriched_input = build_enriched_task_input(next_task, completed_results, skipped_tasks)

    print(f"\n🚀 Giving Task {next_task.task_id} to [{next_task.agent_choose}]")
    print(f"   Input: {enriched_input[:1000]}..." if len(enriched_input) > 1000 else f"   Input: {enriched_input}")

    return Command(
        goto=worker_mapping[next_task.agent_choose],
        update={
            "current_task_id": next_task.task_id,
            "current_task_input": enriched_input,
            "pending_tasks": pending_tasks,
            "reflection_log": reflection_log,
            "skipped_tasks": skipped_tasks,
            "hitl_clarification": hitl_clarification,
        }
    )



# Check if any remaining pending task depends on the given task_id
def has_downstream_dependents(task_id: int, pending_tasks: list[Task]) -> bool:
    for task in pending_tasks:
        if task_id in task.depends_on and task.status == "pending":
            return True
    return False


# LLM as a verifier for task results, providing detailed diagnosis and suggested actions for reflection and potential HITL intervention.
def run_tier2_evaluation(task_input: str, task_result: str, error_type: str, agent_name: str, error_details: str = "", config: RunnableConfig = None) -> Tier2Verdict:
    """Run Tier 2 LLM semantic evaluation: compare task_input vs task_result for completeness."""

    prompt = load_prompt("orchestrator/tier2_evaluation.md")

    evaluation_input = f"""
    ## Evaluation Input

    **Worker Agent**: {agent_name}
    **Error Type (Tier 1)**: {error_type}
    **Error Details (Tier 1)**: {error_details or 'none'}

    **Task Input** (what the worker was asked to do):
    {task_input}

    **Task Result** (what the worker returned):
    {task_result[:3000]}
    """

    llm = LLMConfig.get_reasoning_llm().with_structured_output(Tier2Verdict)

    try:
        result = llm.invoke([
            SystemMessage(content=prompt),
            HumanMessage(content=evaluation_input)
        ], config=config)
        return result
    

    # bypass handling of Tier 2 evaluation failure to avoid blocking the workflow
    except Exception as e:
        print(f"Tier 2 evaluation failed: {e}. Defaulting to COMPLETE.")
        return Tier2Verdict(
            verdict="complete",
            missing_conditions=[],
            diagnosis="none",
            suggested_action="accept",
            reasoning=f"Tier 2 evaluation failed with error: {str(e)}, defaulting to accept"
        )



# pick up the most upcoming task which is ready to execute (the dependencies are all met)
def get_next_task(tasks:list[Task], completed_results:list[dict]) -> Optional[Task]:

    completed_ids = {t["task_id"] for t in completed_results}  
    for task in tasks:
        if task.status == "pending":  
            # for all dep_id in the depends_on list of this task, check if it is in the completed_ids set, if all dep_id are in the completed_ids, which means all dependencies are met, then return this task to execute. 
            if all(dep_id in completed_ids for dep_id in task.depends_on):
                return task
    return None



# put all the dependency results into the current_task_input for the worker agent
# this can provide more context information for the worker to perform better
def build_enriched_task_input(task: Task, completed_results: list[dict], skipped_tasks: list[int] = None) -> str:

    if skipped_tasks is None:
        skipped_tasks = []

    base_input = task.input

    # if the task has no dependencies, directly return the original input
    if not task.depends_on:
        return base_input

    # collect all the results from the dependent task that this task needs
    dependency_results = []

    for dep_id in task.depends_on:
        if dep_id in skipped_tasks:
            dependency_results.append(f"[SKIPPED] Task {dep_id} failed and was skipped — its result is unavailable.")
            continue
        for result in completed_results:
            if result["task_id"] == dep_id:
                dependency_results.append(f"{result['agent']}: {result['result']}")
                break

    if dependency_results:
        enriched = f"{base_input}\n\nDependency Results are:\n" + "\n".join(dependency_results)
        print(f"Enriched Input: {enriched}")
        return enriched

    return base_input






# LLM reasoning involved in this function - synthesize final answer for user
def handle_synthesizing(state: AgentState, config: RunnableConfig) -> Command:
    """
    Final phase: Synthesize all task results into a user-friendly answer.
    Uses a different LLM configuration optimized for natural language generation.
    """
    
    # Load synthesis-specific prompt
    synthesis_prompt = load_prompt("orchestrator/synthesis.md")

    print_agent_state_reflection(state)
    
    # Gather all completed task results
    task_results = "\n".join([
        f"- Task {task['task_id']} [{task['agent']}]: {task['result']}"
        for task in state["completed_tasks_id_and_results"]
    ])

    # Build skipped tasks warning for synthesis LLM
    skipped_tasks = state.get("skipped_tasks", [])
    skipped_warning = ""
    if skipped_tasks:
        reflection_log = state.get("reflection_log", [])
        skipped_details = []
        for entry in reflection_log:
            if entry["task_id"] in skipped_tasks:
                skipped_details.append(f"- Task {entry['task_id']}: {entry['error_detail']}")
        skipped_warning = f"""
    **Incomplete Information Warning:**
    The following tasks failed and were skipped. Your answer may be missing information.
    Honestly acknowledge what could NOT be determined:
    {chr(10).join(skipped_details)}
    """

    # Construct the prompt with context
    user_query = state["messages"][-1].content
    hitl_clarification = state.get("hitl_clarification")
    if hitl_clarification:
        user_query = f"{user_query}\n\n[User clarification during workflow]: {hitl_clarification}"

    human_content = f"""**User Query:** {user_query}

**Task Results:**
{task_results}
{skipped_warning}
**Your Response:** (Provide a clear, professional answer following the guidelines above)
"""

    llm = LLMConfig.get_synthesis_llm()

    final_response = llm.invoke([
        SystemMessage(content=synthesis_prompt),
        HumanMessage(content=human_content)
    ], config=config)
    
    final_answer = final_response.content.strip()

    
    return Command(
        goto=END,
        update={
            "final_answer": final_answer,
            "current_phase": "completed"
        }
    )
    
