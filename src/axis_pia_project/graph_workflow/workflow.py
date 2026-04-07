# LangGraph workflow construction

from langchain_core.messages import HumanMessage
from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import MemorySaver

from ..schema import AgentState
from ..agents import orchestrator_agent, itemId_extraction_agent, property_agent, relation_agent, children_agent, filtering_property_agent, partNum_agent

from ..config import get_langfuse_handler


def create_agent_graph(enable_langfuse: bool = True):

    workflow = StateGraph(AgentState)

    workflow.add_node("orchestrator_agent", orchestrator_agent)
    workflow.add_node("itemId_extraction_agent", itemId_extraction_agent)
    workflow.add_node("property_query_agent", property_agent)
    workflow.add_node("relation_agent", relation_agent)
    workflow.add_node("children_agent", children_agent)
    workflow.add_node("filtering_property_agent", filtering_property_agent)
    workflow.add_node("partNum_agent", partNum_agent)

    workflow.add_edge(START, "orchestrator_agent")

    # Checkpointer enables interrupt/resume for HITL (Human-in-the-Loop).
    # MemorySaver is in-process — sufficient for CLI usage.
    # For production/multi-session persistence, swap to SqliteSaver or PostgresSaver.
    checkpointer = MemorySaver()
    app = workflow.compile(checkpointer=checkpointer)

    if enable_langfuse:
        app._langfuse_handler = get_langfuse_handler(
            session_id = "axis-pia-workflow",
            tags = ["langgraph", "axis-pia", "basic-query"],
            user_id = "admin_Jerry"
        )
        print(app._langfuse_handler)
    else:
        app._langfuse_handler = None

    return app
