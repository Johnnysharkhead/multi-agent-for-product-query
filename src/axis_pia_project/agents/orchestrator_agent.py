from langchain_core.messages import SystemMessage, HumanMessage

from langgraph.graph import END
from langgraph.types import Command
from typing import Optional

from axis_pia_project.schema.LLM_output_schemas import Task
from axis_pia_project.schema.LLM_output_schemas import OrchestratorDecision
from axis_pia_project.schema.LLM_output_schemas import PlanningDecision
from ..schema import AgentState

from ..config.llm_config import LLMConfig

from ..prompts import load_prompt

from ..utils import print_agent_state


def orchestrator_agent(state:AgentState) -> Command:
    """Orchestrator agent to manage the overall process and coordinate other agents."""

    separator = "=" * 80
    print(f"\n{separator}")
    print(f"\n🔄 Current Phase: {state['current_phase']}") # intitialize with "planning" phase in the beginning

    if state["current_phase"] == "planning":
        return handle_planning(state)
    elif state["current_phase"] == "executing":
        return handle_executing(state)
    elif state["current_phase"] == "synthesizing":
        return handle_synthesizing(state)
    

# LLM resoning invloved in this function
def handle_planning(state: AgentState) -> Command:
    prompt = load_prompt("orchestrator/system.md")

    user_query = state["messages"][-1].content
                         
    llm = LLMConfig.get_reasoning_llm().with_structured_output(PlanningDecision)

    response = llm.invoke([
        SystemMessage(content=prompt),
        HumanMessage(content=user_query)
    ])

    print(f"\nPlanning Phase Complete:")
    print(f"Total tasks: {len(response.tasks_needed)}")
    print(f"Reasoning: {response.reasoning}")

    return Command(

        goto="orchestrator_agent",


        # only manage the workflow state in the orchestrator
        update={
            "pending_tasks": response.tasks_needed, # a list that store the tasks needed, and each task includes the agent to execute, the input for the agent, and the dependencies on other tasks. This will be used in the executing phase to guide the workflow.
            "current_phase": "executing", # next phase after planning
            "orchestrator_reasoning": response.reasoning
        }
    )




# NO LLM resoning invloved in this function
# ONLY manage the workflow state, and decide which agent to execute next, and gather the enough information as an input for this agent.

def handle_executing(state: AgentState) -> Command:
    
    pending_tasks = state.get("pending_tasks", []) # comes from the output of the planning phase, which is stored in the AgentState to pass information among nodes. It is a list of tasks needed to complete the user query, and each task includes the agent to execute, the input for the agent, and the dependencies on other tasks.

    # if a task is completed, mark it as completed
    # current_task_id would be None for the first executing phase
    current_task_id = state.get("current_task_id")


    if current_task_id is not None:
        for task in pending_tasks:
            if task.task_id == current_task_id:
                task.status = "completed"
                pending_tasks.remove(task)  # remove the completed task from the pending_tasks list
                break
    
    
    print_agent_state(state) # print the current state of the orchestrator agent for monitoring

    # find out the first pending task which has all dependencies met (which means all the tasks in depends_on list are in the completed_tasks_results dict), and return the agent name to execute this task.  
    next_task = get_next_task(pending_tasks, state["completed_tasks_id_and_results"]) 
    
    # all pending tasks are done.
    if next_task is None:

        print("\n🎉 All tasks completed! Moving to synthesizing phase...")
        
        return Command(
            goto="orchestrator_agent", 
            update={
                "current_phase": "synthesizing",
                "current_task_id": None,  # empty this list
                "pending_tasks": pending_tasks  # it should be zero
            }
        )

    # Map from LLM output agent names to actual workflow node names
    worker_mapping = {
        "itemId_agent": "itemId_extraction_agent",
        "property_agent": "property_query_agent",
        "relation_agent": "relation_agent",
        "children_agent": "children_agent",
        "filtering_property_agent": "filtering_property_agent"
    }
    
   
    enriched_input = build_enriched_task_input(next_task, state["completed_tasks_id_and_results"])
    
    print(f"\n🚀 Giving Task {next_task.task_id} to [{next_task.agent_choose}]")
    print(f"   Input: {enriched_input[:1000]}..." if len(enriched_input) > 1000 else f"   Input: {enriched_input}")
 
    
    return Command(
        goto = worker_mapping[next_task.agent_choose],  

        update={
            "current_task_id": next_task.task_id,
            "current_task_input": enriched_input,
            "pending_tasks": pending_tasks  # update this list and now the completed task is deleted
        }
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
def build_enriched_task_input(task: Task, completed_results: list[dict]) -> str:

    base_input = task.input  
    
    # if the task has no dependencies, directly return the original input
    if not task.depends_on:
        return base_input
    
    # collect all the results from the dependent task that this task needs
    dependency_results = []

    for dep_id in task.depends_on:
        for result in completed_results:
            if result["task_id"] == dep_id:
                # completed_tasks_id_and_results: list[dict]
                dependency_results.append(f"{result['agent']}: {result['result']}")
                break
    
    # gather all dependency results and append to the original input, and pass to the worker agent. 
    # This can provide more context information for the worker to generate better answer.
    if dependency_results:
        enriched = f"{base_input}\n\nDependency Results are:\n" + "\n".join(dependency_results)
        print(f"Enriched Input: {enriched}")
        return enriched
    
    return base_input




# LLM reasoning involved in this function - synthesize final answer for user
def handle_synthesizing(state: AgentState) -> Command:
    """
    Final phase: Synthesize all task results into a user-friendly answer.
    Uses a different LLM configuration optimized for natural language generation.
    """
    
    # Load synthesis-specific prompt
    synthesis_prompt = load_prompt("orchestrator/synthesis.md")
    
    # Gather all completed task results
    task_results = "\n".join([
        f"- Task {task['task_id']} [{task['agent']}]: {task['result']}" 
        for task in state["completed_tasks_id_and_results"]
    ])
    
    # Construct the prompt with context
    user_query = state["messages"][-1].content
    
    full_prompt = f"""
    {synthesis_prompt}

    ---

    ## Your Task Now

    **User Query:** {user_query}

    **Task Results:**
    {task_results}

    **Your Response:** (Provide a clear, professional answer following the guidelines above)
    """
        
    llm = LLMConfig.get_synthesis_llm()
    
    final_response = llm.invoke([
        SystemMessage(content=full_prompt)
    ])
    
    final_answer = final_response.content.strip()

    
    return Command(
        goto=END,
        update={
            "final_answer": final_answer,
            "current_phase": "completed"
        }
    )
    
