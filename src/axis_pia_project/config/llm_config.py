"""LLM configuration for the Axis project."""

import os
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

# Load environment variables
load_dotenv()
        
class LLMConfig:

    model_aliases = {
        "prisma_qwen_3.5": "prisma_coder",
    }

    reasoning_model = "prisma_g_claude_haiku_4_5"
    synthesis_model = "prisma_g_claude_haiku_4_5"
    filtering_item_model = "prisma_g_claude_sonnet_4_5"  # can be the same as reasoning_model or a different one optimized for structured output

    base_config = {
        "base_url": "https://api-dev.ai.auth.axis.cloud/v1",
        "api_key": os.getenv("AXIS_DEV_API_KEY"),
        "max_completion_tokens": 2048
        # Note: seed parameter removed - not supported by Vertex AI models
    }
    
    @classmethod
    def get_reasoning_llm(cls):
        return ChatOpenAI(
            model=cls.reasoning_model,
            temperature=0.0,  
            **cls.base_config
        )
    
    @classmethod
    def get_synthesis_llm(cls):
        return ChatOpenAI(
            model=cls.synthesis_model,
            temperature=0.3,
            **cls.base_config
        )
    
    @classmethod
    def get_filtering_item_llm(cls):
        return ChatOpenAI(
            model=cls.filtering_item_model,
            temperature=0.0,
            **cls.base_config
        )

    @classmethod
    def resolve_model_alias(cls, model_name):
        return cls.model_aliases.get(model_name, model_name)


    @classmethod
    def set_reasoning_model(cls, model_name):
        cls.reasoning_model = cls.resolve_model_alias(model_name)
    
    @classmethod
    def set_synthesis_model(cls, model_name):
        cls.synthesis_model = cls.resolve_model_alias(model_name)

    @classmethod
    def set_filtering_item_model(cls, model_name):
        cls.filtering_item_model = cls.resolve_model_alias(model_name)
