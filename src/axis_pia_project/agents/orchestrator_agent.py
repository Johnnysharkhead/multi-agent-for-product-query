from langchain_core.messages import SystemMessage, HumanMessage

from langgraph.graph import END
from langgraph.types import Command
from typing import Optional

from axis_pia_project.schema.LLM_output_schemas import Task
from axis_pia_project.schema.LLM_output_schemas import OrchestratorDecision
from ..schema import AgentState

from ..config import llm_from_axis 
from ..prompts import load_prompt


def orchestrator_agent(state:AgentState) -> Command:
    """Orchestrator agent to manage the overall process and coordinate other agents."""

    llm = llm_from_axis.with_structured_output(OrchestratorDecision) # the output of the orchestrator agent in the planning phase is defined by the OrchestratorDecision pydantic model, which includes the list of tasks needed to complete the user query and the reasoning for monitoring purposes.
    
    system_message = load_prompt("orchestrator/system.md")
    
    user_input = state["messages"][-1].content

    response = llm.invoke([
        SystemMessage(content=system_message),
        HumanMessage(content=user_input)
    ])

    print(f"Current Phase: {state['current_phase']}") # intitialize with "planning" phase in the beginning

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
                         
    llm = llm_from_axis.with_structured_output(OrchestratorDecision)

    response = llm.invoke([
        SystemMessage(content=prompt),
        HumanMessage(content=user_query)
    ])

    print(f"Tasks needed to complete the query: {response.tasks_needed}") # response.tasks_needed is a list of Task Pydantic models, which includes the agent to execute, the input for the agent, and the dependencies on other tasks.
    print(f"Reasoning for planning: {response.reasoning}")

    return Command(

        goto="orchestrator_agent",

        update={
            "pending_tasks": response.tasks_needed, # a list that store the tasks needed, and each task includes the agent to execute, the input for the agent, and the dependencies on other tasks. This will be used in the executing phase to guide the workflow.
            "current_phase": "executing", # next phase after planning
            "orchestrator_reasoning": response.reasoning
        }
    )



# no LLM resoning invloved in this function
def handle_executing(state: AgentState) -> Command:
    
    tasks = state.get("pending_tasks", []) # comes from the output of the planning phase, which is stored in the AgentState to pass information among nodes. It is a list of tasks needed to complete the user query, and each task includes the agent to execute, the input for the agent, and the dependencies on other tasks.

    # 如果有刚完成的任务，更新其status
    current_task_id = state.get("current_task_id")
    
    if current_task_id is not None:
        for task in tasks:
            if task.task_id == current_task_id:
                task.status = "completed"
                print(f"Task {current_task_id} already completed!")
                break


    # find out the first pending task which has all dependencies met (which means all the tasks in depends_on list are in the completed_tasks_results dict), and return the agent name to execute this task.  
    next_task = get_next_task(tasks, state["completed_tasks_id_and_results"]) 
    
    if next_task is None:
        print("No pending tasks with dependencies met found. Moving to synthesizing phase.")
        return Command(
            goto="orchestrator_agent",  # ✅ 必须与workflow.py中的节点名一致
            update={
                "current_phase": "synthesizing",
                "current_task_id": None,  # 清空当前任务ID
                "pending_tasks": tasks  # 更新任务列表状态
            }
        )

    # Map from LLM output agent names to actual workflow node names
    worker_mapping = {
        "itemId_agent": "itemId_extraction_agent",
        "property_agent": "property_query_agent",
        "relation_agent": "relation_agent"
    }
    
    # 方案A：把依赖任务的结果整合到current_task_input中
    enriched_input = build_enriched_task_input(next_task, state["completed_tasks_id_and_results"])
    
    print(f"Now, we will go to the task: {next_task}")
 
    return Command(
        goto = worker_mapping[next_task.agent_choose],  # Task是Pydantic model，用属性访问
        update={
            "current_task_id": next_task.task_id,
            "current_task_input": enriched_input,
            "pending_tasks": tasks  # 更新任务列表，保存status变化
        }
    )


# pick up the most upcoming task which is ready to execute (the dependencies are all met)
def get_next_task(tasks:list[Task], completed_results:list[dict]) -> Optional[Task]:
    completed_ids = {t["task_id"] for t in completed_results}  # 用set更高效
    for task in tasks:
        if task.status == "pending":  # Task是Pydantic model，用属性访问
            if all(dep_id in completed_ids for dep_id in task.depends_on):
                return task
    return None



# 将依赖任务的结果整合到 current_task_input 中传递给 worker
def build_enriched_task_input(task: Task, completed_results: list[dict]) -> str:

    base_input = task.input  # Task是Pydantic model，用属性访问
    
    # 如果没有依赖，直接返回原始input
    if not task.depends_on:
        return base_input
    
    # 收集所有依赖任务的结果
    dependency_results = []
    for dep_id in task.depends_on:
        for result in completed_results:
            if result["task_id"] == dep_id:
                dependency_results.append(f"[From Task {dep_id} ({result['agent']}): {result['result']}]")
                break
    
    # 将依赖结果附加到input
    if dependency_results:
        enriched = f"{base_input}\n\nDependency Results:\n" + "\n".join(dependency_results)
        return enriched
    
    return base_input



# LLM resoning invloved in this function
def handle_synthesizing(state: AgentState) -> Command:

    # retrieve from the AgentState, gather all task and their results from the completed_tasks_id_and_results, and construct a comprehensive prompt to ask the LLM to synthesize a final answer to the user query based on all the completed task results. 
    already_answered_content = "\n".join([
        f"Task {task['task_id']} : result: {task['result']}" 
        for task in state["completed_tasks_id_and_results"]
    ])

    prompt = f"""
    User Query: {state["messages"][-1].content}
    
    Completed Tasks Results:
    {already_answered_content}
    
    Based on above results, provide a comprehensive answer to the user.
    """
                         
    llm = llm_from_axis
    
    final_response = llm.invoke([
        SystemMessage(content=prompt),
    ])  

    return Command(
        goto = END,
        update={
            "final_answer": final_response.content
        }
    )
    
