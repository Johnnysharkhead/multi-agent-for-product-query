import json
import logging
import os
import time
from typing import Any, Dict, Optional
from dataclasses import dataclass
from datetime import datetime

from dotenv import load_dotenv
from langchain_community.tools import tool
import requests

load_dotenv()


@tool
def query_clarification() -> str:
    """
    You MUST use this tool if the user's query matches any of these patterns:
    - Generic requests like "tell me about [product]" or "I want to know [product]"
    - Questions without specific property mentioned (e.g., "what about [product]?")
    - Queries asking for "everything" or "all information" about a product
    - Ambiguous comparisons without clear criteria
    
    DO NOT attempt to provide general product overviews. Instead, ask the user to specify:
    - Which specific aspect they want to know (resolution, price, compatibility, etc.)
    - What use case or problem they are trying to solve
    - Whether they want technical specs, comparisons, or recommendations

    Output:
        User's clarified response that narrows down the query scope.
    """

    while True:
        user_question_added = input("Please narrow your question: ").strip()
        
        # Check exit conditions
        if user_question_added.lower() in ['quit', 'exit', 'q', '']:
            break
    
        return user_question_added