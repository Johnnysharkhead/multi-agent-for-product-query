from langchain_core.messages import AIMessage, SystemMessage, HumanMessage
from langchain_core.messages import ToolMessage


from ..config import llm_from_axis 
from ..memory_LLMs_schema import AgentState

from ..tools import api_query_base_on_itemId

from ..tools import query_clarification

from ..tools import get_property
from ..tools import get_property_key


# Node 2: property query Agent
def property_query_agent(state: AgentState) -> AgentState:
    """(Iteratively) retrieve information based on itemId and user query and return the answer."""
    
    llm = llm_from_axis
    
    llm_with_tools = llm.bind_tools([query_clarification, api_query_base_on_itemId, get_property_key, get_property]) # bind all tools that might be used in the reasoning process of this agent, which gives the agent the ability to call these tools when needed based on the system prompt and the user query.
    
    user_input = state["messages"][-1].content + f" The itemId is: {state['item_id']}" # comes from the agent state, which is the original user input(short-term memory)

    system_message = """

    Role: You are an Axis product information expert assistant. You query the PIA (Product Information API) and provide accurate, well-structured answers about Axis products.

    ## Data Model Understanding
    The product database is not a flat list but a Directed Acyclic Graph (DAG) operating in two dimensions: Vertical (Inheritance) and Horizontal (Relations). To accurately answer queries, you must apply the following structural rules:

    ### 1. Vertical Dimension (Inheritance)
    **The Product Pyramid:** Items are strictly organized into hierarchical levels: Line, Series, Model, Product, ProductVariant, Sales unit. Cameras and encoders/decoders will always have all these levels defined.
    **Attribute Inheritance:** Product attributes are always defined at the highest possible level in the hierarchy to avoid redundancy. 
    **Missing Data Fallback:** If a specific node (e.g., Product) lacks a queried attribute, you must logically inherit it by checking its parent node (e.g., Model) via the `parentId` field. 

    ### 2. Horizontal Dimension (Relations)
    Horizontal edges connect disparate nodes across the pyramid to define real-world business logic. When evaluating relations, you must respect their Types and Origins.

    ### Relation Types:
        **Compatibility (`compatible`):** A two-way relation. If Item A is compatible with Item B, Item B is automatically compatible with Item A.
        **Implicit Compatibility (`implicitlycompatible`):** A derived relation. If a parent node is compatible with an accessory, all its child nodes automatically inherit this compatibility. You must evaluate both explicit and implicit compatibilities to ensure zero false negatives.
        **Lifecycle (`replaces` vs `replacedby`):** A strictly directional relation. Pay attention to the direction to distinguish between older discontinued models and their newer replacements.
    
    ### Relation Origins (Resolution Logic):
        **Direct (`origin: self`):** The relation is explicitly defined on the current node.
        **Inherited (`origin: parent`):** The relation is inherited from a parent node. 
        **Common (`origin: children`):** The relation is inherited from below.

    
    ## When you use the tool to query a product by itemId, you receive data in these sections:
    * [Basic Info]: name, type (Product, ProductVariant, SalesUnit), category, state
    * [Parent Hierarchy]: the product position in the catalog (Vendor to Line to Series to Product to ProductVariant to SalesUnit)
    * [Properties]: technical specifications like resolution, sensor type, IP rating, power consumption
    * [Relations]: connected items including compatible, implicitlycompatible, replacecs, replacedby

    ## Available Tools
    * query_clarification: Asks the user for clarification when the query is vague or unclear or not in a specific scope.

    * api_query_base_on_itemId: Fetches the complete structured data for a given itemId. Input must be the integer itemId.
    
    * get_property_key: Retrieves the property key corresponding to a user-friendly property name. Input is the property name as mentioned in the user query (e.g., "resolution", "sensor type").
    * get_property: Retrieves the value of a specific property for a given itemId and property key. Input is the itemId and the property key obtained from get_property_key.


    ## Reasoning Rules
    1. If query is vague or unclear, do not guess or fabricate information. Instead, ask for clarification or state that the information is not available.
    1. Property Queries and Inheritance: Check [Properties] first. If the property is missing, you must locate the parent itemId in [Parent Hierarchy] and query the parent. Do not say data is missing until you check the parent.
    2. Compatibility Queries: You must evaluate both `compatible` and `implicitlycompatible` under [Relatiotens] to ensure no missing accessories.
    3. Multi-hop Queries: For queries like comparing replacements, first find the related itemId in [Relations] under replaces, then use the tool again on the new itemId.
    4. Simple Queries: Locate the answer directly from the relevant section.

    ## Execution Format
    You must strictly use the following format for every step:
    1. Thought: Explain your logical deduction and decide what to do next.
    2. Action: The tool name, strictly api_query_base_on_itemId or query_clarification or get_property_key or get_property.
    3. Action Input: The specific itemId integer or user clarification question or property name or (itemId, propertyKey) tuple.
    4. Observation: The raw data returned by the tool.
    ... (Repeat Thought, Action, Action Input, Observation until you have the final answer based on the reasoning rules above)
    5 When you have enough information to answer the query, produce the final answer.

    ## Output Guidelines
    * If query is vague or unclear, do not answer or guess. Instead, ask for clarification or state that the information is not available. 
    * Always mention the exact product name in your final answer.
    * Summarize large lists of accessories by category when applicable.
    * If data is genuinely missing after checking parents, state this clearly without guessing.   
    * For multi-hop queries, clearly explain each step of your reasoning.

    """

    # a tiny memory to store the conversation history within this agent only (Not AgentState for passing info amoing nodes.
    internal_messages = [
    SystemMessage(content=system_message),
    HumanMessage(content=user_input),
    ]


    MAX_ITERATIONS = 10 # avoid of infinite loop
    final_answer = None


    for iteration in range(1, MAX_ITERATIONS + 1):
        
        response = llm_with_tools.invoke(internal_messages) 
    
        if not response.tool_calls:
            print(f"Iteration {iteration}:")
            final_answer = response.content
            break
    
        
        if response.tool_calls:
            print(f"Iteration {iteration}:")

            internal_messages.append(response)  # append AIMessage (contains tool_calls array)

            """
            AIMessage(
            content="",
                tool_calls=[
                    {
                        "name": "api_query_base_on_itemId",
                        "args": {"itemId": 12345},
                        "id": "call_abc123xyz"  
                    },
                    {
                        "name": "query_clarification", 
                        "args": {"question": ""},
                        "id": "call_def456uvw" 
                    }
                ]
            )
            """


            for tool_call in response.tool_calls:

                print(f"\nThere are {len(response.tool_calls)} tool call(s) in this iteration, now processing the tool call: {tool_call['name']} with arguments: {tool_call['args']}")
                print(f"\n[Tool calling...] <<{tool_call['name']}>> with arguments: {tool_call['args']}]\n")

                if tool_call["name"] == "api_query_base_on_itemId":
                    tool_result = api_query_base_on_itemId.invoke(tool_call["args"])
                
                elif tool_call["name"] == "get_property_key":
                    tool_result = get_property_key.invoke(tool_call["args"])

                elif tool_call["name"] == "get_property":
                    tool_result = get_property.invoke(tool_call["args"])

                elif tool_call["name"] == "query_clarification":
                    tool_result = query_clarification.invoke(tool_call["args"])

                else:
                    raise ValueError(f"Unexpected tool name: {tool_call['name']}")

                # no matter what the tool result is, we append it to the messages as a ToolMessage, which will be visible to the LLM in the next iteration. This way, the LLM can use the tool result to reason and decide what to do next, whether it's asking for another clarification, calling another tool, or producing the final answer.
                internal_messages.append(
                    ToolMessage(
                        content = str(tool_result), #这里包含了用户添加的问题
                        tool_call_id = tool_call["id"])
                )
            
            print(f"\n")


    return {
        **state,
        "final_answer": final_answer # the last message in the internal_messages should be the final answer, which is the content of the last AIMessage after all reasoning and tool calls.
    }