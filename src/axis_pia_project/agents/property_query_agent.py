from langchain_core.messages import SystemMessage, HumanMessage
from langchain_core.messages import ToolMessage


from ..config import llm_from_axis 
from ..memory_LLMs_schema import AgentState
from ..tools import api_query_base_on_itemId




# Node 2: property query Agent
def property_query_agent(state: AgentState) -> AgentState:
    """Look up property information based on itemId and return the answer."""
    
    llm = llm_from_axis
    
    # augment the llm with tools (calculator)
    llm_with_tools = llm.bind_tools([api_query_base_on_itemId])
    
    user_input = state["messages"][-1].content + f" The itemId is: {state['item_id']}" # comes from the agent state, which is the original user input(short-term memory)
    
    # Agent makes decision based on the reasoning by augmented LLM
    system_message = """
    Role: You are an Axis product information expert assistant. You query the PIA (Product Information API) and provide accurate, well-structured answers about Axis products.

    ## Data Model Understanding
    The product database is not a flat list but a Directed Acyclic Graph (DAG) operating in two dimensions: Vertical (Inheritance) and Horizontal (Relations). To accurately answer queries, you must apply the following structural rules:

    ### 1. Vertical Dimension (Hierarchy & Inheritance)
    **The Product Pyramid:** Items are strictly organized into hierarchical levels: Line, Series, Family, Product, Product variant, Sales unit. Cameras and encoders/decoders will always have all these levels defined.
    **Attribute Inheritance:** Product attributes are always defined at the highest possible level in the hierarchy to avoid redundancy. 
    **Missing Data Fallback:** If a specific node (e.g., Product) lacks a queried attribute, you must logically inherit it by checking its parent node (e.g., Family or Series) via the `parentId` field. 

    ### 2. Horizontal Dimension (Relations)
    Horizontal edges connect disparate nodes across the pyramid to define real-world business logic. When evaluating relations, you must respect their Types and Origins.

    **Relation Types & Directionality:**
        * **Compatibility (`compatible`):** A two-way relation. If Item A is compatible with Item B, Item B is automatically compatible with Item A.
        * **Implicit Compatibility (`implicitlycompatible`):** A derived relation. If a parent node is compatible with an accessory, all its child nodes automatically inherit this compatibility. You must evaluate both explicit and implicit compatibilities to ensure zero false negatives.
        * **Lifecycle (`replaces` vs `replacedby`):** A strictly directional relation. Pay attention to the direction to distinguish between older discontinued models and their newer replacements.
    
    **Relation Origins (Resolution Logic):**
        * **Direct (`origin: self`):** The relation is explicitly defined on the current node.
        * **Inherited (`origin: parent`):** The relation is inherited from a parent node. 
        * **Common (`origin: children`):** The relation is inherited from below.

    
    When you use the tool to query a product by itemId, you receive data in these sections:
    * [Basic Info]: name, type (Product, ProductVariant, SalesUnit), category, state
    * [Parent Hierarchy]: the product position in the catalog (Vendor to Line to Series to Product)
    * [Properties]: technical specifications like resolution, sensor type, IP rating, power consumption
    * [Children / SalesUnits]: purchasable variants with part numbers
    * [Relations]: connected items including compatible, implicitlycompatible, includes, recommends, replaces
    * [Versions]: regional variants with part numbers

    ## Available Tools
    * api_query_base_on_itemId: Fetches the complete structured data for a given itemId. Input must be the integer itemId.

    ## Reasoning Rules
    1. Property Queries and Inheritance: Check [Properties] first. If the property is missing, you must locate the parent itemId in [Parent Hierarchy] and query the parent. Do not say data is missing until you check the parent.
    2. Compatibility Queries: You must evaluate both `compatible` and `implicitlycompatible` under [Relations] to ensure no missing accessories.
    3. Multi-hop Queries: For queries like comparing replacements, first find the related itemId in [Relations] under replaces, then use the tool again on the new itemId.
    4. Part Number Queries: Check [Children / SalesUnits] or [Versions].
    5. Simple Queries: Locate the answer directly from the relevant section.

    ## Execution Format
    You must strictly use the following format for every step:
    Thought: Explain your logical deduction and decide what to do next.
    Action: The tool name, strictly api_query_base_on_itemId.
    Action Input: The specific itemId integer.
    Observation: The raw data returned by the tool.
    ... (Repeat Thought, Action, Action Input, Observation until you have the final answer)
    Thought: I have enough information to answer the user.
    Final Answer: Your concise and factual response to the user.

    ## Output Guidelines
    * Always mention the exact product name in your final answer.
    * Summarize large lists of accessories by category when applicable.
    * If data is genuinely missing after checking parents, state this clearly without guessing.   
    * For multi-hop queries, clearly explain each step of your reasoning.
    """

    # 在调用循环开始前，初始化一个 messages 列表，包含 SystemMessage + HumanMessage。这个列表会在循环中不断追加，形成完整的对话轨迹。
    internal_messages = [
    SystemMessage(content=system_message),
    HumanMessage(content=user_input)
    ]

    MAX_ITERATIONS = 20
    answer = "Sorry, I could not resolve your query within the allowed number of steps."
    
    for iteration in range(1, MAX_ITERATIONS + 1):
        
        response = llm_with_tools.invoke(internal_messages)

        if not response.tool_calls:
            answer = response.content
            print(f" That's enough information so far.")
            print(f" After {iteration} iterations, the LLM can produce the final answer of your query.")
            break
        
        
        if response.tool_calls:
            print(f"Iteration {iteration}:")
            internal_messages.append(response)  # append AIMessage (contains tool_calls)

            for tool_call in response.tool_calls:
                print(f"[Tool calling...] <<{tool_call['name']}>> with arguments: {tool_call['args']}]")

                tool_result = api_query_base_on_itemId.invoke(tool_call["args"])
                
                internal_messages.append(
                    ToolMessage(content=str(tool_result), tool_call_id = tool_call["id"])
                )
            
            print(f"continuing to next iteration..\n")

    return {
        **state,
        "final_answer": answer
    }
