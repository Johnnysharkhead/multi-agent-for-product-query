# State definitions for LangGraph (Short-term memory of the agents)

from typing_extensions import TypedDict
from langchain_core.messages import BaseMessage, HumanMessage
from typing import Annotated, Optional
import operator

from .LLM_output_schemas import Task


class AgentState(TypedDict):
    """
    BaseMessage
    ├── HumanMessage      # User Input
    ├── SystemMessage     # AI Instruction
    ├── AIMessage         # AI Inference Response
    └── ToolMessage       # Tool Calling Response
    """
    messages: Annotated[list[BaseMessage], operator.add]
    item_id: Optional[str]

    # Orchestrator fields
    pending_tasks: list[Task]
    current_phase: str
    current_task_id: Optional[int]
    current_task_input: Optional[str]
    orchestrator_reasoning: Optional[str]
    completed_tasks_id_and_results: list[dict]

    # Reflection & HITL
    reflection_log: list[dict]
    skipped_tasks: list[int]
    replan_context: Optional[dict]
    hitl_clarification: Optional[str]   # user's clarification from HITL replan
    enable_reflection: Optional[bool]   # P2-C: set False to bypass Tier-1/Tier-2/HITL for baseline comparison

    final_answer: Optional[str]


def create_initial_state(user_query: str) -> AgentState:
    """Create a clean initial state for a new user query."""
    return AgentState(
        messages=[HumanMessage(content=user_query)],
        item_id=None,
        pending_tasks=[],
        current_phase="planning",
        current_task_id=None,
        current_task_input=None,
        orchestrator_reasoning=None,
        completed_tasks_id_and_results=[],
        reflection_log=[],
        skipped_tasks=[],
        replan_context=None,
        hitl_clarification=None,
        enable_reflection=True,
        final_answer=None
    )
