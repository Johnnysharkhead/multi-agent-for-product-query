# LangGraph workflow construction

from langchain_core.messages import HumanMessage
from langgraph.graph import StateGraph, START, END

from ..memory_LLMs_schema import AgentState
from ..agents import router_node, email_agent, itemId_extraction_agent, property_query_agent, route_to_agent

from ..config import get_langfuse_handler # import the get_langfuse_handler function to create LangFuse callback handlers for monitoring the workflow execution in LangFuse dashboard.


# This is where LangGraph workflow comes in
def create_agent_graph(enable_langfuse: bool = True):

    
    # instance a StateGraph with AgentState
    workflow = StateGraph(AgentState)
    
    # add nodes to the graph
    workflow.add_node("router", router_node)

    workflow.add_node("email_agent", email_agent) 

    workflow.add_node("itemId_extraction_agent", itemId_extraction_agent)
    workflow.add_node("property_query_agent", property_query_agent) 
    
    # Set the router node as START node
    workflow.add_edge(START, "router") # the itemId_extraction_agent is set before the router, which is like a pre-processing step for the user input, to extract the itemId if there is a product query, and put it into the agent state for the router to make better decision.
    
    # add conditional edges from the router to the two agents 
    workflow.add_conditional_edges(
        "router",
        route_to_agent,  # Routing function that decides which agent to call
        {
            "itemId_extraction_agent": "itemId_extraction_agent",
            "email_agent": "email_agent"
        }
    )

    workflow.add_edge("email_agent", END)
    

    workflow.add_edge("itemId_extraction_agent", "property_query_agent") 
    workflow.add_edge("property_query_agent", END)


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
