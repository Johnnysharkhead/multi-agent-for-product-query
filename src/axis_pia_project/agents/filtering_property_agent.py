from langchain_core.messages import AIMessage, SystemMessage, HumanMessage
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from axis_pia_project.schema.memory_notes import MemoryNotes


from ..config.llm_config import LLMConfig
from ..schema import AgentState


from ..tools import get_property_distinct_values
from ..tools import filter_item_based_on_properties_conditions
from ..tools import filter_item_based_on_properties_with_scope
from ..tools import convert_natural_language_to_property_conditions
from ..tools import resolve_property_key
from ..utils import print_agent_state_reflection


from ..prompts import load_prompt
from ..prompts.property_reference import build_property_reference_prompt_section

filtering_property_agent_notes = MemoryNotes()

def filtering_property_agent(state: AgentState) -> Command:
    """
    Filtering out the Axis products for the given property conditions in natural language.
    """
    
    llm = LLMConfig.get_filtering_item_llm()
        
    llm_with_tools = llm.bind_tools([
        get_property_distinct_values,
        filter_item_based_on_properties_conditions,
        filter_item_based_on_properties_with_scope,
        convert_natural_language_to_property_conditions,
        resolve_property_key,
    ]) # bind all tools. resolve_property_key provides deterministic synonym lookup for Step 2.
    
    task_input = state.get("current_task_input", "")
    task_id = state.get("current_task_id")
    

    # task_input comes from the agent state --- "current_task_input": enriched_input,
    # enriched_input = build_enriched_task_input(next_task, state["completed_tasks_id_and_results"])
    user_input = f"{state['messages'][-1].content}\n\nTask: {task_input}" 

    filtering_property_agent_notes.add_note(
        agent_name="filtering_property_agent",
        agent_input=task_input
    )

    system_message = load_prompt("filtering_item/system.md") + build_property_reference_prompt_section()

    # a tiny memory to store the conversation history within this agent only (Not AgentState for passing info amoing nodes.
    internal_messages = [
    SystemMessage(content=system_message),
    HumanMessage(content=user_input),
    ]


    MAX_ITERATIONS = 20 # avoid of infinite loop
    final_answer = None

    error_type = "none"
    error_details = ""
    last_filter_results = None # to keep track of the last filter results, which can be used for reflection when the agent fails to make progress in the next iteration.


    # --- Property condition tracking ---
    # user_requested_properties: extracted from convert_natural_language_to_property_conditions output
    user_requested_properties = []   # ["outdoor ready", "4K video", ...]

    

    for iteration in range(1, MAX_ITERATIONS + 1):
        
        response = llm_with_tools.invoke(internal_messages) 
    
        # LLM stopped calling tools — treat its response as the final answer.
        # Error determination is deferred to the post-loop checks (last_filter_results / max iterations).
        if not response.tool_calls:
            print(f"Iteration {iteration}:")
            final_answer = response.content
            break

        
        if response.tool_calls:
            print(f"Iteration {iteration}:")

            internal_messages.append(response)  # append AIMessage (contains tool_calls array)

            for tool_call in response.tool_calls:

                print(f"\nThere are {len(response.tool_calls)} tool call(s) in this iteration, now processing the tool call: {tool_call['name']} with arguments: {tool_call['args']}")
                print(f"[Tool calling...] <<{tool_call['name']}>> with arguments: {tool_call['args']}]\n")


                if tool_call["name"] == "convert_natural_language_to_property_conditions":
                    tool_result = convert_natural_language_to_property_conditions.invoke(tool_call["args"])
                    if "error" in str(tool_result):
                        error_type = "parse_error"
                        error_details = f"Error in convert_natural_language_to_property_conditions tool call with arguments {tool_call['args']}: {tool_result}"
                        print(f"✗ {error_details}")
                    else:
                        # Extract user's original property names as the baseline for tracking
                        try:
                            import json as _json
                            parsed_conditions = _json.loads(str(tool_result))
                            user_requested_properties = [
                                c["property_name"] for c in parsed_conditions.get("conditions", [])
                                if c.get("property_name")
                            ]
                            print(f"📋 User requested properties: {user_requested_properties}")
                        except Exception:
                            pass  # non-critical, tracking is best-effort


                elif tool_call["name"] == "resolve_property_key":
                    tool_result = resolve_property_key.invoke(tool_call["args"])

                elif tool_call["name"] == "get_property_distinct_values":
                    tool_result = get_property_distinct_values.invoke(tool_call["args"])

                elif tool_call["name"] == "filter_item_based_on_properties_conditions":
                    tool_result = filter_item_based_on_properties_conditions.invoke(tool_call["args"])
                    last_filter_results = str(tool_result)

                elif tool_call["name"] == "filter_item_based_on_properties_with_scope":
                    tool_result = filter_item_based_on_properties_with_scope.invoke(tool_call["args"])
                    last_filter_results = str(tool_result)
             

  
                # no matter what the tool result is, we append it to the messages as a ToolMessage, which will be visible to the LLM in the next iteration. This way, the LLM can use the tool result to reason and decide what to do next, whether it's asking for another clarification, calling another tool, or producing the final answer.
                internal_messages.append(
                    ToolMessage(
                        content = str(tool_result), #here we include the tool result into the message content
                        tool_call_id = tool_call["id"])
                )

                # for monitoring and debugging
                filtering_property_agent_notes.add_note(
                    agent_name="filtering_property_agent",
                    tool_call=tool_call["name"],
                    tool_results=str(tool_result)
                )
            
            print(f"\n")


        # for monitoring and debugging
        filtering_property_agent_notes.add_note(
            agent_name="filtering_property_agent",
            tool_results=tool_result
        )



    # --- Post-loop error determination ---

    # 1. Max iterations exhausted
    if final_answer is None:
        final_answer = "Sorry, I am not able to retrieve property information after maximum iterations."
        error_type = "reach_max_iterations"
        error_details = f"Reached maximum iterations ({MAX_ITERATIONS}) without generating a final answer."
        

    # 2. Filter API returned error(No item founded based on the current property conditions)
    elif error_type == "none" and last_filter_results is not None and "Error" in last_filter_results:
        error_type = "not_found"
        error_details = f"Filtering results might be ambiguous or incorrect based on the last filter results: {last_filter_results}"
        print(f"✗ {error_details}")


    # 3. Property key resolution is now handled by the LLM via the Property Reference Table
    #    injected into the system prompt. If the LLM couldn't resolve a property, it will
    #    mention it in the final_answer. The filter API error check (#2 above) catches
    #    cases where an incorrect key was used.


    print_agent_state_reflection(state) # print the agent state for reflection after the agent finishes the task, which includes the completed tasks, pending tasks, and reflection log. This can help us understand the agent's behavior and identify any issues for further improvement.

    # Update state and monitor changes
    updated_state = {
        **state,
        "completed_tasks_id_and_results": state["completed_tasks_id_and_results"] + [{
            "task_id": task_id,
            "agent": "filtering_property_agent",
            "result": final_answer,
            "error_type": error_type,
            "error_details": error_details
        }],
    }
    print(f"[filtering_property_agent] completed task {task_id} with result: {final_answer}")

    return Command(
        goto="orchestrator_agent",  
        update={
            "completed_tasks_id_and_results": updated_state["completed_tasks_id_and_results"],
        }
    )