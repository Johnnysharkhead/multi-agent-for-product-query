from langchain_core.messages import SystemMessage, HumanMessage
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from axis_pia_project.schema.memory_notes import MemoryNotes
from axis_pia_project.tools import get_child_relations
from axis_pia_project.utils import print_agent_state

from ..config.llm_config import LLMConfig
from ..schema import AgentState

from ..tools import get_product_relations, get_child_relations 
from ..prompts import load_prompt

children_agent_notes = MemoryNotes()

def children_agent(state: AgentState) -> Command:
    """
    Retrieve children information for Axis products.
    Handles: recursively retrieving child IDs and their hierarchy for a given itemId.
    """
    
    llm = LLMConfig.get_reasoning_llm()
  
    llm_with_tools = llm.bind_tools([get_child_relations])
    
    task_input = state.get("current_task_input", "")
    task_id = state.get("current_task_id")
    

    user_input = f"{state['messages'][-1].content}\n\nTask: {task_input}"

    children_agent_notes.add_note(
        agent_name="children_agent",
        agent_input=task_input
       
    )


    system_message = load_prompt("relation_query/system_child.md")

    # Internal memory for this agent's reasoning loop
    internal_messages = [
        SystemMessage(content=system_message),
        HumanMessage(content=user_input),
    ]

    MAX_ITERATIONS = 30  # avoid infinite loop
    final_answer = None

    for iteration in range(1, MAX_ITERATIONS + 1):
        
        response = llm_with_tools.invoke(internal_messages)
        
        # If no tool calls, we have the final answer
        if not response.tool_calls:
            print(f"[Children Agent] Iteration {iteration}: Final answer generated")
            final_answer = response.content
            break
        
        # Process tool calls
        if response.tool_calls:
            print(f"[Children Agent] Iteration {iteration}: Processing {len(response.tool_calls)} tool call(s)")
            
            internal_messages.append(response)  # append AIMessage with tool_calls
            
            for tool_call in response.tool_calls:
                print(f"  [Tool calling] {tool_call['name']} with args: {tool_call['args']}")
                
                if tool_call["name"] == "get_product_relations":
                    tool_result = get_product_relations.invoke(tool_call["args"])
                elif tool_call["name"] == "get_child_relations":
                    tool_result = get_child_relations.invoke(tool_call["args"])
                else:
                    raise ValueError(f"Unexpected tool name: {tool_call['name']}")
                
                # Append tool result for next iteration
                internal_messages.append(
                    ToolMessage(
                        content=str(tool_result),
                        tool_call_id=tool_call["id"]
                    )
                )
            
            children_agent_notes.add_note(
                agent_name="children_agent",
                tool_call=tool_call["name"],
                tool_result=tool_result
            )
            
            print()

    # Determine error status
    error_type = "none"
    error_details = ""

    if final_answer is None:
        final_answer = "Unable to retrieve children information after maximum iterations."
        error_type = "reach_max_iterations"
        error_details = f"Reached maximum iterations ({MAX_ITERATIONS})"

    children_agent_notes.add_note(
        agent_name="children_agent",
        agent_output=final_answer
    )

    # Update state and monitor changes
    updated_state = {
        **state,
        "completed_tasks_id_and_results": state["completed_tasks_id_and_results"] + [{
            "task_id": task_id,
            "agent": "children_agent",
            "result": final_answer,
            "error_type": error_type,
            "error_details": error_details
        }],
    }

    print(f"[children_agent] completed task {task_id} with result: {final_answer}")
    
    return Command(
        goto="orchestrator_agent", 
        update={
            "completed_tasks_id_and_results": updated_state["completed_tasks_id_and_results"]
        }
    )
