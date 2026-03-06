"""LLM configuration for the Axis project."""

import os
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

# Load environment variables
load_dotenv()
        
class LLMConfig:

    reasoning_model = "prisma_gemini_pro"
    synthesis_model = "prisma_gemini_pro"

    seed = 7

    base_config = {
        "base_url": "https://api-dev.ai.auth.axis.cloud/v1",
        "api_key": os.getenv("AXIS_DEV_API_KEY"),
        "max_tokens": 2048
    }
    
    @classmethod
    def get_reasoning_llm(cls):
        return ChatOpenAI(
            model=cls.reasoning_model,
            temperature=0.1,
            seed = cls.seed,
            **cls.base_config
        )
    
    @classmethod
    def get_synthesis_llm(cls):
        return ChatOpenAI(
            model=cls.synthesis_model,
            temperature=0.3,
            seed = cls.seed,
            **cls.base_config
        )
    
    @classmethod
    def set_reasoning_model(cls, model_name):
        cls.reasoning_model = model_name
    
    @classmethod
    def set_synthesis_model(cls, model_name):
        cls.synthesis_model = model_name
