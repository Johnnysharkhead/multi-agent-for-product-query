"""LLM configuration for the Axis project."""

import os
from typing import ClassVar, Optional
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
        #"max_completion_tokens": 4096
        # Note: seed parameter removed - not supported by Vertex AI models
    }

    # Cached LLM instances — invalidated when model name changes via set_*_model()
    _reasoning_llm: ClassVar[Optional[ChatOpenAI]] = None
    _reasoning_model_cached: ClassVar[Optional[str]] = None

    _synthesis_llm: ClassVar[Optional[ChatOpenAI]] = None
    _synthesis_model_cached: ClassVar[Optional[str]] = None

    _filtering_item_llm: ClassVar[Optional[ChatOpenAI]] = None
    _filtering_item_model_cached: ClassVar[Optional[str]] = None

    @classmethod
    def get_reasoning_llm(cls) -> ChatOpenAI:
        if cls._reasoning_llm is None or cls._reasoning_model_cached != cls.reasoning_model:
            cls._reasoning_llm = ChatOpenAI(
                model=cls.reasoning_model,
                temperature=0.0,
                **cls.base_config
            )
            cls._reasoning_model_cached = cls.reasoning_model
        return cls._reasoning_llm

    @classmethod
    def get_synthesis_llm(cls) -> ChatOpenAI:
        if cls._synthesis_llm is None or cls._synthesis_model_cached != cls.synthesis_model:
            cls._synthesis_llm = ChatOpenAI(
                model=cls.synthesis_model,
                temperature=0.3,
                **cls.base_config
            )
            cls._synthesis_model_cached = cls.synthesis_model
        return cls._synthesis_llm

    @classmethod
    def get_filtering_item_llm(cls) -> ChatOpenAI:
        if cls._filtering_item_llm is None or cls._filtering_item_model_cached != cls.filtering_item_model:
            cls._filtering_item_llm = ChatOpenAI(
                model=cls.filtering_item_model,
                temperature=0.0,
                **cls.base_config
            )
            cls._filtering_item_model_cached = cls.filtering_item_model
        return cls._filtering_item_llm

    @classmethod
    def resolve_model_alias(cls, model_name):
        return cls.model_aliases.get(model_name, model_name)

    @classmethod
    def set_reasoning_model(cls, model_name):
        cls.reasoning_model = cls.resolve_model_alias(model_name)
        cls._reasoning_llm = None  # invalidate cache

    @classmethod
    def set_synthesis_model(cls, model_name):
        cls.synthesis_model = cls.resolve_model_alias(model_name)
        cls._synthesis_llm = None  # invalidate cache

    @classmethod
    def set_filtering_item_model(cls, model_name):
        cls.filtering_item_model = cls.resolve_model_alias(model_name)
        cls._filtering_item_llm = None  # invalidate cache
