# State definitions for LangGraph (Short-term memory of the agents)
# Note: This matters a lot for the workflow design!

from typing_extensions import TypedDict
from langchain_core.messages import BaseMessage, HumanMessage
from typing import Annotated
import operator

# Graph state
class AgentState(TypedDict):
    # operator.add ensures that the messages list can be appended with new messages as the conversation progresses, which is essential for maintaining the context of the dialogue across different nodes in the graph.
    
    """
    BaseMessage
    ├── HumanMessage      # User Input
    ├── SystemMessage     # AI Instruction
    ├── AIMessage         # AI Inference Response
    └── ToolMessage       # Tool Calling Response
    """
    messages: Annotated[list[BaseMessage], operator.add]
    
    item_id: str
    next_agent: str  
    final_answer: str


# for testing use, create a function to generate the initial state with user question only
def create_initial_state(user_question: str) -> AgentState:
    return {
        "messages": [HumanMessage(content=user_question)],
        "next_agent": "",
        "final_answer": "",
        "item_id": ""
    }
