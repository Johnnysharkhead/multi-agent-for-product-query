"""
Prompt Loader Utilities

Provides utilities for loading and managing prompts from files.
Supports:
- Loading from .md or .txt files
- Template variable substitution
- Prompt registry for easy access
- Prompt versioning support
"""

from pathlib import Path
from typing import Dict, Optional
from functools import lru_cache


# Base directory for all prompts
PROMPTS_DIR = Path(__file__).parent


class PromptLoader:
    """
    A class to load and manage prompts from files.
    
    Usage:
        loader = PromptLoader()
        prompt = loader.load("router/system.md", variables={"agent_list": "..."})
    """
    
    def __init__(self, base_dir: Optional[Path] = None):
        self.base_dir = base_dir or PROMPTS_DIR
        self._cache: Dict[str, tuple[str, float]] = {}
    
    def load(self, prompt_path: str, variables: Optional[Dict[str, str]] = None) -> str:
        """
        Load a prompt from file and optionally substitute variables.
        
        Args:
            prompt_path: Relative path to the prompt file (e.g., "router/system.md")
            variables: Dictionary of variables to substitute in the prompt
            
        Returns:
            The prompt string with variables substituted
        """
        full_path = self.base_dir / prompt_path
        
        if not full_path.exists():
            raise FileNotFoundError(f"Prompt file not found: {full_path}")
        
        # Use cache for frequently loaded prompts
        cache_key = str(full_path)
        current_mtime = full_path.stat().st_mtime

        cached = self._cache.get(cache_key)
        if cached is None or cached[1] != current_mtime:
            prompt_text = full_path.read_text(encoding="utf-8")
            self._cache[cache_key] = (prompt_text, current_mtime)
            prompt = prompt_text
        else:
            prompt = cached[0]
        
        # Substitute variables if provided
        if variables:
            for key, value in variables.items():
                prompt = prompt.replace(f"{{{key}}}", str(value))
        
        return prompt
    
    def clear_cache(self):
        """Clear the prompt cache."""
        self._cache.clear()


# Global loader instance
_loader = PromptLoader()


def load_prompt(prompt_path: str, variables: Optional[Dict[str, str]] = None) -> str:
    """
    Convenience function to load a prompt using the global loader.
    
    Args:
        prompt_path: Relative path to the prompt file
        variables: Dictionary of variables to substitute
        
    Returns:
        The prompt string
    """
    return _loader.load(prompt_path, variables)


@lru_cache(maxsize=1)
def get_prompt_registry() -> Dict[str, str]:
    """
    Returns a registry of all available prompts and their paths.
    Useful for debugging and documentation.
    """
    registry = {}
    for prompt_file in PROMPTS_DIR.rglob("*.md"):
        rel_path = prompt_file.relative_to(PROMPTS_DIR)
        agent_name = rel_path.parent.name
        prompt_type = rel_path.stem
        key = f"{agent_name}.{prompt_type}"
        registry[key] = str(rel_path)
    return registry
