# Pydantic schemas for LLMs structured outputs

from pydantic import BaseModel, Field
from typing import Literal
from typing import Annotated, Literal, Optional


# not only used in OrchestratorDecision, but also in the AgentState to keep track of pending tasks and their status
class Task(BaseModel):

    task_id: int = Field(description="current task id, start from 1")

    agent_choose: Literal["itemId_agent", "property_agent", "relation_agent"] = Field(
        description="负责执行此任务的worker agent"
    )
    
    input: str = Field(description="传递给worker agent的输入描述")

    depends_on: list[int] = Field(default=[], description="依赖的task_id列表")
    
    status: Literal["pending", "completed", "failed"] = Field(default="pending", description="任务状态")

    result: Optional[str] = Field(default=None, description="任务的输出结果，可作为其他依赖此任务的任务的输入")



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
