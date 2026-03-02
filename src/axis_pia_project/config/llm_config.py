"""LLM configuration for the Axis project."""

import os
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

# Load environment variables
load_dotenv()

# Initialize LangChain ChatOpenAI for LangGraph agents
# This wraps the Axis API in a LangChain-compatible interface
llm_from_axis = ChatOpenAI(
    model="prisma_g_claude_haiku_4_5",  
    base_url="https://api-dev.ai.auth.axis.cloud/v1", 
    api_key = os.getenv("AXIS_DEV_API_KEY"),  
    temperature=0.1,
    max_tokens=2048
)


llm_from_axis_for_synthesizing = ChatOpenAI(
    model="prisma_gemini_pro", 
    base_url="https://api-dev.ai.auth.axis.cloud/v1", 
    api_key = os.getenv("AXIS_DEV_API_KEY"),  
    temperature=0.3,  
    max_tokens=2048
) 
