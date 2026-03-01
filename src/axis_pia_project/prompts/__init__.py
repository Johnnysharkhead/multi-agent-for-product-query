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

__all__ = ["PromptLoader", "load_prompt", "get_prompt_registry"]
