from langchain_core.messages import SystemMessage, HumanMessage
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from axis_pia_project.schema.memory_notes import MemoryNotes
from axis_pia_project.utils import print_agent_state

from ..config.llm_config import LLMConfig
from ..schema import AgentState

from ..tools import get_product_relations, get_parent_hierarchy

from ..prompts import load_prompt

relation_agent_notes = MemoryNotes()

def relation_agent(state: AgentState) -> Command:
    """
    Retrieve relationship information for Axis products.
    Handles: compatible, implicit compatibility, and replacements.
    """
    
    llm = LLMConfig.get_reasoning_llm()
  
    llm_with_tools = llm.bind_tools([get_product_relations, get_parent_hierarchy])
    
    task_input = state.get("current_task_input", "")
    task_id = state.get("current_task_id")
    
    user_input = f"{state['messages'][-1].content}\n\nTask: {task_input}"

    # for monitoring and debugging
    relation_agent_notes.add_note(
        agent_name="relation_agent",
        agent_input=task_input
       
    )

    system_message = load_prompt("relation_query/system.md")

    # Internal memory for this agent's reasoning loop
    internal_messages = [
        SystemMessage(content=system_message),
        HumanMessage(content=user_input),
    ]


    MAX_ITERATIONS = 10  # avoid infinite loop
    final_answer = None

    for iteration in range(1, MAX_ITERATIONS + 1):
        
        response = llm_with_tools.invoke(internal_messages)
        
        # If no tool calls, we have the final answer
        if not response.tool_calls:
            print(f"[Relation Agent] Iteration {iteration}: Final answer generated")
            final_answer = response.content
            break
        
        # Process tool calls
        if response.tool_calls:
            print(f"[Relation Agent] Iteration {iteration}: Processing {len(response.tool_calls)} tool call(s)")
            
            internal_messages.append(response)  # append AIMessage with tool_calls
            
            for tool_call in response.tool_calls:
                print(f"  [Tool calling] {tool_call['name']} with args: {tool_call['args']}")
                
                if tool_call["name"] == "get_product_relations":
                    tool_result = get_product_relations.invoke(tool_call["args"])
                elif tool_call["name"] == "get_parent_hierarchy":
                    tool_result = get_parent_hierarchy.invoke(tool_call["args"])
                else:
                    raise ValueError(f"Unexpected tool name: {tool_call['name']}")
                
                # Append tool result for next iteration
                internal_messages.append(
                    ToolMessage(
                        content=str(tool_result),
                        tool_call_id=tool_call["id"]
                    )
                )
            
            print()

            # for monitoring and debugging
            relation_agent_notes.add_note(
                agent_name="relation_agent",
                tool_call=tool_call["name"],
                tool_results=str(tool_result)
            )



    # Determine error status
    error_type = "none"
    error_details = ""

    if final_answer is None:
        final_answer = "Unable to retrieve relation information after maximum iterations."
        error_type = "reach_max_iterations"
        error_details = f"Reached maximum iterations ({MAX_ITERATIONS})"

    # for monitoring and debugging
    relation_agent_notes.add_note(
        agent_name="relation_agent",
        agent_output=final_answer
    )

    # Update state and monitor changes
    updated_state = {
        **state,
        "completed_tasks_id_and_results": state["completed_tasks_id_and_results"] + [{
            "task_id": task_id,
            "agent": "relation_agent",
            "result": final_answer,
            "error_type": error_type,
            "error_details": error_details
        }],
    }

    print(f"[relation_agent] completed task {task_id} with result: {final_answer}")
    
    return Command(
        goto="orchestrator_agent", 
        update={
            "completed_tasks_id_and_results": updated_state["completed_tasks_id_and_results"]
        }
    )
