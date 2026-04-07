"""
Prompt Management Module

This module provides centralized prompt management for all agents.
Following industry best practices:
1. Separation of prompts from code logic
2. Version control friendly (easy to diff prompt changes)
3. Easy A/B testing and prompt iteration
4. Support for template variables
5. Modular prompt composition (base + role-specific)
"""

from .loader import PromptLoader, load_prompt, get_prompt_registry
from .property_reference import build_property_reference_prompt_section, build_property_reference_prompt_section_slim

__all__ = ["PromptLoader", "load_prompt", "get_prompt_registry", "build_property_reference_prompt_section", "build_property_reference_prompt_section_slim"]
