from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langgraph.types import Command

from ..config.llm_config import LLMConfig
from ..schema import AgentState
from ..tools import api_query_base_on_name, filter_salesunit_based_on_parent
from ..prompts import load_prompt


def partNum_agent(state: AgentState) -> Command:
    """Retrieve SalesUnit part numbers for a product/product-variant scope."""

    llm = LLMConfig.get_reasoning_llm()
    llm_with_tools = llm.bind_tools([api_query_base_on_name, filter_salesunit_based_on_parent])

    task_input = state.get("current_task_input", "")
    task_id = state.get("current_task_id")

    user_input = f"{state['messages'][-1].content}\n\nTask: {task_input}"
    system_message = load_prompt("partNum_query/system.md")

    internal_messages = [
        SystemMessage(content=system_message),
        HumanMessage(content=user_input),
    ]

    max_iterations = 10
    final_answer = None

    for iteration in range(1, max_iterations + 1):
        response = llm_with_tools.invoke(internal_messages)

        if not response.tool_calls:
            print(f"Iteration {iteration}:")
            final_answer = response.content
            break

        print(f"Iteration {iteration}:")
        internal_messages.append(response)

        for tool_call in response.tool_calls:
            print(
                f"\nThere are {len(response.tool_calls)} tool call(s) in this iteration, "
                f"now processing the tool call: {tool_call['name']} with arguments: {tool_call['args']}"
            )
            print(f"[Tool calling...] <<{tool_call['name']}>> with arguments: {tool_call['args']}]\n")

            if tool_call["name"] == "api_query_base_on_name":
                tool_result = api_query_base_on_name.invoke(tool_call["args"])
            elif tool_call["name"] == "filter_salesunit_based_on_parent":
                tool_result = filter_salesunit_based_on_parent.invoke(tool_call["args"])
            else:
                raise ValueError(f"Unexpected tool name: {tool_call['name']}")

            internal_messages.append(
                ToolMessage(content=str(tool_result), tool_call_id=tool_call["id"])
            )

        print("\n")

    error_type = "none"
    error_details = ""

    if final_answer is None:
        final_answer = "Sorry, I am not able to retrieve part number information after maximum iterations."
        error_type = "reach_max_iterations"
        error_details = f"Reached maximum iterations ({max_iterations})"

    updated_state = {
        **state,
        "completed_tasks_id_and_results": state["completed_tasks_id_and_results"]
        + [
            {
                "task_id": task_id,
                "agent": "partNum_agent",
                "result": final_answer,
                "error_type": error_type,
                "error_details": error_details,
            }
        ],
    }
    print(f"[partNum_agent] completed task {task_id} with result: {final_answer}")

    return Command(
        goto="orchestrator_agent",
        update={
            "completed_tasks_id_and_results": updated_state["completed_tasks_id_and_results"],
        },
    )
