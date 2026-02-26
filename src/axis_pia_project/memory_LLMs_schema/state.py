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
    
    item_id: list[str] # a list of item_ids that are retrieved from the itemId_extraction_agent
    
    next_agent: str  
    final_answer: str

    need_clarification: bool # a flag to indicate whether the agent needs to ask for clarification from the user, which can be set to True when the agent finds the query is vague or unclear, and then the router can route it back to the email_agent to ask for clarification.


# for testing use, create a function to generate the initial state with user question only
def create_initial_state(user_question: str) -> AgentState:
    return {
        "messages": [HumanMessage(content=user_question)],
        "next_agent": "",
        "final_answer": "",
        "item_id": []
    }
