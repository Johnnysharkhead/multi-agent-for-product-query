# LangGraph workflow construction

from langchain_core.messages import HumanMessage
from langgraph.graph import StateGraph, START, END

from ..schema import AgentState
from ..agents import orchestrator_agent, itemId_extraction_agent, property_agent, relation_agent, children_agent, filtering_property_agent

from ..config import get_langfuse_handler # import the get_langfuse_handler function to create LangFuse callback handlers for monitoring the workflow execution in LangFuse dashboard.


# This is where LangGraph workflow comes in
def create_agent_graph(enable_langfuse: bool = True):

    
    # instance a StateGraph with AgentState
    workflow = StateGraph(AgentState)
    
    # add all nodes(agent) to the graph
    workflow.add_node("orchestrator_agent", orchestrator_agent)
    workflow.add_node("itemId_extraction_agent", itemId_extraction_agent)
    workflow.add_node("property_query_agent", property_agent)
    workflow.add_node("relation_agent", relation_agent)
    workflow.add_node("children_agent", children_agent)
    workflow.add_node("filtering_property_agent", filtering_property_agent)


    # Set the router node as START node
    workflow.add_edge(START, "orchestrator_agent") # the orchestrator_agent is set as the START node, which is like a pre-processing step for the user input, to extract the itemId if there is a product query, and put it into the agent state for the router to make better decision.

    # compile the workflow
    app = workflow.compile()
    
    # Attach LangFuse handler to the compiled app for workflow-level monitoring
    if enable_langfuse:
        app._langfuse_handler = get_langfuse_handler(
            session_id = "axis-pia-workflow",
            tags = ["langgraph", "axis-pia", "basic-query"],
            user_id = "admin_Jerry"
        )
        print(app._langfuse_handler) # print the handler to see if it's created successfully

    else:
        app._langfuse_handler = None
    
    return app
