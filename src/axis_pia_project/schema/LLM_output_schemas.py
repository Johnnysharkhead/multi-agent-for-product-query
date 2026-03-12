# Pydantic schemas for LLMs structured outputs

from pydantic import BaseModel, Field
from typing import Literal
from typing import Annotated, Literal, Optional


# not only used in OrchestratorDecision, but also in the AgentState to keep track of pending tasks and their status
class Task(BaseModel):

    task_id: int = Field(description="current task id, start from 1")

    agent_choose: Literal["itemId_agent", "property_agent", "relation_agent", "children_agent", "filtering_property_agent"] = Field(
        description="The worker agent chosen by the orchestrator agent to execute this task. It can be one of the following: itemId_agent, property_agent, relation_agent, children_agent."
    )
    
    input: str = Field(description="the input for the worker agent to execute this task.")

    depends_on: list[int] = Field(default=[], description="the list of task ids that this task depends on.")
    
    status: Literal["pending", "completed", "failed"] = Field(default="pending", description="the status of this task, which can be pending, completed, or failed.")

    result: Optional[str] = Field(default=None, description="the output result of this task, which can be used as input for other tasks that depend on it.")



class OrchestratorDecision(BaseModel):

    current_phase: Literal["planning", "executing", "synthesizing"] = Field(
        description="the current phase of the orchestrator agent"
    )

    # See what happens in each phase of the orchestrator agent 
    reasoning: str = Field(
        description="monitoring reasoning process of the orchestrator agent in details"
    )

    # Only used in the planning phase
    tasks_needed: list[Task] = Field(
        default=[], 
        description="Anlyze user query and break down into a list of tasks for the agents to execute. Each task includes the agent to execute, the input for the agent, and the dependencies on other tasks."
    )

    # Only used in the executing phase
    next_task_id: Optional[int] = Field(
        default=None,
        description="the task_id of the next task to execute. The orchestrator agent will update this field after each task execution to guide the workflow."
    )

    # Only used in the synthesizing phase
    final_answer: Optional[str] = Field(
        default=None,
        description="the final answer to the user query. The orchestrator agent will generate the final answer based on the results of all completed tasks and return it to the user."
    )


# Phase-specific model to avoid Pydantic serialization warnings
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
