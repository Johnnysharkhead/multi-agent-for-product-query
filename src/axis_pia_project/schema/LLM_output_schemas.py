# Pydantic schemas for LLMs structured outputs

from pydantic import BaseModel, Field
from typing import Literal, Optional


class Task(BaseModel):

    task_id: int = Field(description="current task id, start from 1")

    agent_choose: Literal["itemId_agent", "property_agent", "relation_agent", "children_agent", "filtering_property_agent", "partNum_agent"] = Field(
        description="The worker agent chosen by the orchestrator agent to execute this task. It can be one of the following: itemId_agent, property_agent, relation_agent, children_agent, filtering_property_agent, partNum_agent."
    )
    
    input: str = Field(description="the input for the worker agent to execute this task.")

    depends_on: list[int] = Field(default=[], description="the list of task ids that this task depends on.")
    
    status: Literal["pending", "completed", "failed"] = Field(default="pending", description="the status of this task, which can be pending, completed, or failed.")

    result: Optional[str] = Field(default=None, description="the output result of this task, which can be used as input for other tasks that depend on it.")




class PlanningDecision(BaseModel):
    """
    Used only in the planning phase to avoid serialization warnings.
    Contains only the fields needed for task planning.
    """
    
    reasoning: str = Field(
        description="Detailed reasoning process for task planning"
    )
    
    tasks_needed: list[Task] = Field(
        description="List of tasks to execute, with agent assignments and dependencies"
    )

