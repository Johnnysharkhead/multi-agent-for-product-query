import json
from typing import Dict, Any
from langchain_core.messages import SystemMessage, HumanMessage
from langchain_community.tools import tool

from axis_pia_project.config.llm_config import LLMConfig

@tool
def convert_natural_language_to_property_conditions(natural_language_conditions: str) -> str:
    """
    Parses natural language property conditions into structured intermediate format.
    
    This tool ONLY extracts the user's intent from natural language. It does NOT:
    - Resolve property names to API keys (use get_property_key for that in Step 2)
    - Validate whether values exist in the API (use get_property_distinct_values for that in Step 3)
    - Execute any filtering (use filter_item_based_on_properties_conditions for that in Step 4)

    Input:
        natural_language_conditions (str): The user's raw natural language describing property filters.
        Examples:
            - "hwId should be 7E7.1 or 7E7.2"
            - "resolution is 1920x1080"
            - "price greater than 500 and less than 1000"
            - "products without warranty property"
           
    Output:
        A JSON string with the following structure:
        {
          "conditions": [
            {
              "property_name": "<user's original wording, NOT the API key>",
              "operator": "=" | ">" | "<" | "~=" | "!" | "--" | null,
              "value": "<user-specified value>" | null (when operator is "--"),
              "logic": "AND" | "OR" | null (null = last/only condition for this property)
            }
          ]
        }

    After calling this tool, you MUST:
        1. Use get_property_key to resolve each property_name → exact API property key
        2. Use get_property_distinct_values to validate each value against real API data
        3. Build the final filter JSON and call filter_item_based_on_properties_conditions
    """
    
    llm = LLMConfig.get_reasoning_llm()
    
    system_prompt = """You are an expert at parsing natural language property conditions into structured format.

Your task: Extract the user's filtering intent from natural language. Output a JSON with parsed conditions.

For each condition, extract:
- property_name: the property name as the user described it (keep original wording, e.g., "resolution", "hwId", "price")
- operator: the comparison operator the user intends:
  - "=" for equality / "is" / "equals"
  - ">" for greater than / "above" / "more than" / "higher than"
  - "<" for less than / "below" / "under" / "lower than"
  - "~=" for contains / "includes" / "has"
  - "!" for negation / "not" / "is not" / "exclude"
  - "--" for missing / "without" / "lacks" / "doesn't have"
  - null if the user just states a value without explicit comparison (let the agent decide later)
- value: the value the user mentioned (null if operator is "--")
- logic: "OR" if this condition is OR-connected to the next condition on the same property, "AND" if AND-connected, null if it's the last/only condition for this property

IMPORTANT:
- Do NOT attempt to resolve property keys. Keep the property names as the user stated them.
- Do NOT validate whether values are correct. Just extract what the user said.
- Group conditions by property when the user mentions multiple conditions for the same property.
- If the user mentions multiple properties, list all conditions.

Examples:

Input: "hwId should be 7E7.1 or 7E7.2"
Output:
{
  "conditions": [
    {"property_name": "hwId", "operator": "=", "value": "7E7.1", "logic": "OR"},
    {"property_name": "hwId", "operator": "=", "value": "7E7.2", "logic": null}
  ]
}

Input: "resolution is 1920x1080"
Output:
{
  "conditions": [
    {"property_name": "resolution", "operator": "=", "value": "1920x1080", "logic": null}
  ]
}

Input: "price greater than 500 and less than 1000"
Output:
{
  "conditions": [
    {"property_name": "price", "operator": ">", "value": "500", "logic": "AND"},
    {"property_name": "price", "operator": "<", "value": "1000", "logic": null}
  ]
}

Input: "products without warranty property"
Output:
{
  "conditions": [
    {"property_name": "warranty", "operator": "--", "value": null, "logic": null}
  ]
}

Input: "status is not discontinued"
Output:
{
  "conditions": [
    {"property_name": "status", "operator": "!", "value": "discontinued", "logic": null}
  ]
}

Input: "description contains thermal and resolution above 1080"
Output:
{
  "conditions": [
    {"property_name": "description", "operator": "~=", "value": "thermal", "logic": null},
    {"property_name": "resolution", "operator": ">", "value": "1080", "logic": null}
  ]
}

Return ONLY valid JSON, no explanations."""

    user_message = f"Parse this natural language property condition:\n\n{natural_language_conditions}"
    
    messages = [
        SystemMessage(content=system_prompt),
        HumanMessage(content=user_message)
    ]
    
    try:
        response = llm.invoke(messages)
        result_content = response.content.strip()
        print(f"LLM for filtering out the item, its raw output:\n{result_content}\n")
        
        # Try to extract JSON from the response if it contains markdown code blocks
        if "```json" in result_content:
            result_content = result_content.split("```json")[1].split("```")[0].strip()
        elif "```" in result_content:
            result_content = result_content.split("```")[1].split("```")[0].strip()
        
        # Validate it's proper JSON
        parsed = json.loads(result_content)
        
        # Ensure it has the expected structure
        if "conditions" not in parsed:
            parsed = {"conditions": parsed if isinstance(parsed, list) else [parsed]}
        
        return json.dumps(parsed)
        
    except json.JSONDecodeError as e:
        return json.dumps({
            "error": f"Failed to parse LLM output as JSON: {str(e)}",
            "raw_output": result_content
        })
    except Exception as e:
        return json.dumps({
            "error": f"Error during conversion: {str(e)}"
        })

