from langchain_core.messages import AIMessage, SystemMessage, HumanMessage
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from axis_pia_project.schema.memory_notes import MemoryNotes
from axis_pia_project.schema.memory_notes import MemoryNotes
from axis_pia_project.tools.get_property_distinct_value import get_property_distinct_values

from ..config.llm_config import LLMConfig
from ..schema import AgentState

from ..tools import get_parent_hierarchy
from ..tools import get_property
from ..tools import get_property_key
from ..tools import get_property_distinct_values
from ..tools import get_all_properties

from ..prompts import load_prompt

property_agent_notes = MemoryNotes()


def property_agent(state: AgentState) -> Command:
    """
    Retrieve property information for Axis products.
    
    Capabilities:
    - Query specific property values for a given itemId and property key
    - Get the full list of properties and their values for a given itemId
    - Retrieve all possible values for a property (e.g., all available resolutions)

    """
    
    llm = LLMConfig.get_reasoning_llm()
        
    llm_with_tools = llm.bind_tools([get_parent_hierarchy, get_property_key, get_property, get_property_distinct_values, get_all_properties]) # bind all tools that might be used in the reasoning process of this agent, which gives the agent the ability to call these tools when needed based on the system prompt and the user query.
    
    task_input = state.get("current_task_input", "")
    task_id = state.get("current_task_id")
    

    # task_input comes from the agent state --- "current_task_input": enriched_input,
    # enriched_input = build_enriched_task_input(next_task, state["completed_tasks_id_and_results"])
    user_input = f"{state['messages'][-1].content} \n\n Task: {task_input}"  

    property_agent_notes.add_note(
        agent_name="property_agent",
        agent_input=task_input
    )

    system_message = load_prompt("property_query/system.md")

    # a tiny memory to store the conversation history within this agent only (Not AgentState for passing info amoing nodes.
    internal_messages = [
    SystemMessage(content=system_message),
    HumanMessage(content=user_input),
    ]


    MAX_ITERATIONS = 10 # avoid of infinite loop
    final_answer = None


    for iteration in range(1, MAX_ITERATIONS + 1):
        
        response = llm_with_tools.invoke(internal_messages) 
    
        if not response.tool_calls:
            print(f"Iteration {iteration}:")
            final_answer = response.content
            break
    
        
        if response.tool_calls:
            print(f"Iteration {iteration}:")

            internal_messages.append(response)  # append AIMessage (contains tool_calls array)

            """
            AIMessage(
            content="",
                tool_calls=[
                    {
                        "name": "api_query_base_on_itemId",
                        "args": {"itemId": 12345},
                        "id": "call_abc123xyz"  
                    },
                ]
            )
            """


            for tool_call in response.tool_calls:

                print(f"\nThere are {len(response.tool_calls)} tool call(s) in this iteration, now processing the tool call: {tool_call['name']} with arguments: {tool_call['args']}")
                print(f"[Tool calling...] <<{tool_call['name']}>> with arguments: {tool_call['args']}]\n")

                #if tool_call["name"] == "get_basic_product_info":
                   # tool_result = get_basic_product_info.invoke(tool_call["args"])
                
                if tool_call["name"] == "get_parent_hierarchy":
                    tool_result = get_parent_hierarchy.invoke(tool_call["args"])
                
                elif tool_call["name"] == "get_all_properties":
                    tool_result = get_all_properties.invoke(tool_call["args"])
                
                elif tool_call["name"] == "get_property_key":
                    tool_result = get_property_key.invoke(tool_call["args"])

                elif tool_call["name"] == "get_property":
                    tool_result = get_property.invoke(tool_call["args"])

                elif tool_call["name"] == "get_property_distinct_values":
                    tool_result = get_property_distinct_values.invoke(tool_call["args"])

                else:
                    raise ValueError(f"Unexpected tool name: {tool_call['name']}")

                # no matter what the tool result is, we append it to the messages as a ToolMessage, which will be visible to the LLM in the next iteration. This way, the LLM can use the tool result to reason and decide what to do next, whether it's asking for another clarification, calling another tool, or producing the final answer.
                internal_messages.append(
                    ToolMessage(
                        content = str(tool_result), #here we include the tool result into the message content
                        tool_call_id = tool_call["id"])
                )
            
                # for monitoring and debugging
                property_agent_notes.add_note(
                    agent_name="property_agent",
                    tool_call=tool_call["name"],
                    tool_results=str(tool_result)
                )

            print(f"\n")


    # Determine error status
    error_type = "none"
    error_details = ""

    if final_answer is None:
        final_answer = "Sorry, I am not able to retrieve property information after maximum iterations."
        error_type = "reach_max_iterations"
        error_details = f"Reached maximum iterations ({MAX_ITERATIONS})"

    # for monitoring and debugging
    property_agent_notes.add_note(
        agent_name="property_agent",
        agent_output=final_answer
    )

    # Update state and monitor changes
    updated_state = {
        **state,
        "completed_tasks_id_and_results": state["completed_tasks_id_and_results"] + [{
            "task_id": task_id,
            "agent": "property_agent",
            "result": final_answer,
            "error_type": error_type,
            "error_details": error_details
        }],
    }
    print(f"[property_agent] completed task {task_id} with result: {final_answer}")

    return Command(
        goto="orchestrator_agent",  
        update={
            "completed_tasks_id_and_results": updated_state["completed_tasks_id_and_results"],
        }
    )